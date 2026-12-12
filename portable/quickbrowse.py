"""Quick preview: a folder browser with thumbnails, for HDR pictures too (.hdr / .exr, which Explorer cannot show).

Shared by the viewer app (HDRPano-View) and the converter.  ThumbBrowser is a ttk.Frame:
    ThumbBrowser(parent, on_open=callback(list_of_paths), exts=(...), start_dir=..., multi=True, open_text="Open")
Double-click / Enter on a picture or a package folder = on_open([path]); on a plain folder = go into it.
Thumbnails are made in background threads and cached in %LOCALAPPDATA%/HDRPano/thumbcache (keyed by path, size, date).
"""
import concurrent.futures as cf
import hashlib
import os
import queue
import string
import sys
import threading
import tkinter as tk
from tkinter import filedialog, ttk

import numpy as np
from PIL import Image, ImageDraw, ImageTk

import convert

HDR_EXTS = (".hdr", ".pic", ".exr")
VIEW_EXTS = HDR_EXTS + convert.LDR_EXTS + (".avif",)
CACHE = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "HDRPano", "thumbcache")
TW = 240                                   # thumbnail box: TW x TW/2 (panoramas fill it)


def is_package(path):
    return os.path.isdir(path) and os.path.isfile(os.path.join(path, "pano.json"))


def _cache_file(path):
    st = os.stat(os.path.join(path, "pano.json") if os.path.isdir(path) else path)
    key = f"{os.path.abspath(path).lower()}|{st.st_size}|{int(st.st_mtime)}|{TW}"
    return os.path.join(CACHE, hashlib.sha1(key.encode()).hexdigest() + ".jpg")


def make_thumb(path):
    """PIL RGB thumbnail (fits TW x TW/2) of a picture, an HDR file or a package folder; cached on disk"""
    cf_ = _cache_file(path)
    if os.path.isfile(cf_):
        try:
            with Image.open(cf_) as t:
                return t.convert("RGB")
        except OSError:
            pass
    Image.MAX_IMAGE_PIXELS = None
    if os.path.isdir(path):
        im = convert.base_preview(path, 1024)
    elif path.lower().endswith(HDR_EXTS):
        img = convert.load_hdr_image(path)
        step = max(1, img.shape[1] // (TW * 4))
        img = img[::step, ::step]
        img = img * np.float32(2.0 ** convert.auto_ev(img))
        im = Image.fromarray((np.clip(convert.srgb_enc(np.clip(img, 0, 1)), 0, 1) * 255 + 0.5).astype(np.uint8))
    else:
        im = Image.open(path)
        im.draft("RGB", (TW * 2, TW))
        if im.mode in ("I;16", "I;16B", "I", "F"):
            im = im.point(lambda v: v / 256).convert("L")
        im = im.convert("RGB")
    im.thumbnail((TW, TW // 2), Image.LANCZOS)
    try:
        os.makedirs(CACHE, exist_ok=True)
        im.save(cf_, quality=85)
    except OSError:
        pass
    return im


def drives():
    if sys.platform != "win32":
        return ["/"]
    return [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]


class ThumbBrowser(ttk.Frame):
    def __init__(self, parent, on_open, exts=VIEW_EXTS, start_dir=None, multi=True, open_text="Open", packages=True):
        super().__init__(parent)
        self.on_open, self.exts, self.multi, self.packages = on_open, tuple(exts), multi, packages
        self.dir = start_dir if start_dir and os.path.isdir(start_dir) else os.path.expanduser("~")
        self.items = []          # (path, kind)  kind: dir | pkg | file
        self.cells = []          # tk widgets per item
        self.photos = {}         # path -> PhotoImage (keep references)
        self.sel = set()
        self.anchor = None
        self.gen = 0             # folder generation: results of an older folder are dropped
        self.pool = cf.ThreadPoolExecutor(max(2, min(6, (os.cpu_count() or 4) // 2)))
        self.results = queue.Queue()

        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Button(bar, text="↑", width=3, command=self.up).pack(side="left")
        self.v_dir = tk.StringVar(value=self.dir)
        e = ttk.Entry(bar, textvariable=self.v_dir)
        e.pack(side="left", fill="x", expand=True, padx=4)
        e.bind("<Return>", lambda _e: self.go(self.v_dir.get().strip('" ')))
        ttk.Button(bar, text="Folder…", command=self.pick_dir).pack(side="left")
        self.v_drive = tk.StringVar()
        dl = drives()
        if len(dl) > 1:
            cb = ttk.Combobox(bar, textvariable=self.v_drive, values=dl, width=5, state="readonly")
            cb.pack(side="left", padx=(4, 0))
            cb.bind("<<ComboboxSelected>>", lambda _e: self.go(self.v_drive.get()))

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, pady=(6, 0))
        self.canvas = tk.Canvas(body, background="#1e1e1e", highlightthickness=0)
        sb = ttk.Scrollbar(body, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, background="#1e1e1e")
        self.win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: (self.canvas.itemconfigure(self.win, width=e.width), self._layout()))
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        for w in (self.canvas, self.inner):
            w.bind("<MouseWheel>", self._wheel)

        low = ttk.Frame(self)
        low.pack(fill="x", pady=(6, 0))
        self.l_info = ttk.Label(low, text="")
        self.l_info.pack(side="left")
        self.b_open = ttk.Button(low, text=open_text, command=self.open_selected, state="disabled")
        self.b_open.pack(side="right")
        self.after(80, self._poll)
        self.go(self.dir)

    # ---------------------------------------------------------------- navigation
    def pick_dir(self):
        d = filedialog.askdirectory(initialdir=self.dir, parent=self)
        if d:
            self.go(d)

    def up(self):
        p = os.path.dirname(os.path.abspath(self.dir).rstrip("\\/")) or self.dir
        if os.path.splitdrive(self.dir)[1] in ("\\", "/", ""):
            return
        self.go(p)

    def go(self, d):
        d = os.path.abspath(d)
        if not os.path.isdir(d):
            self.bell()
            return
        try:
            names = os.listdir(d)
        except OSError as e:
            self.l_info.configure(text=str(e))
            return
        self.dir = d
        self.v_dir.set(d)
        self.gen += 1
        dirs, files = [], []
        for n in sorted(names, key=lambda s: s.lower()):
            p = os.path.join(d, n)
            if n.startswith(".") or n.startswith("$"):
                continue
            if os.path.isdir(p):
                dirs.append((p, "pkg" if self.packages and is_package(p) else "dir"))
            elif n.lower().endswith(self.exts):
                files.append((p, "file"))
        self.items = [x for x in dirs if x[1] == "pkg"] + [x for x in dirs if x[1] == "dir"] + files
        self.sel.clear()
        self.anchor = None
        self._build()
        n_pic = sum(1 for _p, k in self.items if k != "dir")
        self.l_info.configure(text=f"{n_pic} pictures / packages, {len(self.items) - n_pic} folders")
        self._update_sel()
        self.canvas.yview_moveto(0)

    # ---------------------------------------------------------------- grid
    def _build(self):
        for c in self.cells:
            c.destroy()
        self.cells = []
        self.photos = {}
        ph = self._placeholder()
        for i, (p, kind) in enumerate(self.items):
            cell = tk.Frame(self.inner, background="#1e1e1e", padx=3, pady=3)
            img = tk.Label(cell, image=ph if kind != "dir" else self._folder_icon(), background="#1e1e1e")
            img.pack()
            name = os.path.basename(p) + ("  [package]" if kind == "pkg" else "")
            txt = tk.Label(cell, text=name, background="#1e1e1e", foreground="#ddd", wraplength=TW, width=TW // 8)
            txt.pack()
            for w in (cell, img, txt):
                w.bind("<Button-1>", lambda e, i=i: self._click(i, e))
                w.bind("<Double-Button-1>", lambda e, i=i: self._activate(i))
                w.bind("<MouseWheel>", self._wheel)
            self.cells.append(cell)
            if kind != "dir":
                self.pool.submit(self._work, self.gen, p)
        self._layout()

    def _layout(self):
        w = max(1, self.canvas.winfo_width())
        cols = max(1, w // (TW + 10))
        for i, c in enumerate(self.cells):
            c.grid(row=i // cols, column=i % cols, sticky="n")

    def _placeholder(self):
        if not hasattr(self, "_ph"):
            im = Image.new("RGB", (TW, TW // 2), (45, 45, 45))
            self._ph = ImageTk.PhotoImage(im)
        return self._ph

    def _folder_icon(self):
        if not hasattr(self, "_fi"):
            im = Image.new("RGB", (TW, TW // 2), (30, 30, 30))
            d = ImageDraw.Draw(im)
            x0, y0 = TW // 2 - 40, TW // 4 - 26
            d.rectangle((x0, y0 + 8, x0 + 80, y0 + 56), fill=(201, 162, 39))
            d.rectangle((x0, y0, x0 + 32, y0 + 12), fill=(201, 162, 39))
            self._fi = ImageTk.PhotoImage(im)
        return self._fi

    def _work(self, gen, p):
        if gen != self.gen:
            return
        try:
            im = make_thumb(p)
        except Exception:  # noqa: BLE001  (unreadable file: grey box with a cross)
            im = Image.new("RGB", (TW, TW // 2), (60, 30, 30))
            d = ImageDraw.Draw(im)
            d.line((0, 0, TW, TW // 2), fill=(120, 60, 60), width=2)
            d.line((0, TW // 2, TW, 0), fill=(120, 60, 60), width=2)
        self.results.put((gen, p, im))

    def _poll(self):
        try:
            for _ in range(20):
                gen, p, im = self.results.get_nowait()
                if gen != self.gen:
                    continue
                box = Image.new("RGB", (TW, TW // 2), (30, 30, 30))
                box.paste(im, ((TW - im.width) // 2, (TW // 2 - im.height) // 2))
                ph = ImageTk.PhotoImage(box)
                self.photos[p] = ph
                for i, (q, _k) in enumerate(self.items):
                    if q == p:
                        self.cells[i].winfo_children()[0].configure(image=ph)
                        break
        except queue.Empty:
            pass
        except tk.TclError:
            return
        self.after(80, self._poll)

    def _wheel(self, e):
        self.canvas.yview_scroll(int(-e.delta / 40), "units")

    # ---------------------------------------------------------------- selection
    def _click(self, i, e):
        if self.items[i][1] == "dir":
            self.sel = set()
        elif self.multi and e.state & 0x0004 and True:             # Ctrl
            self.sel ^= {i}
        elif self.multi and e.state & 0x0001 and self.anchor is not None:   # Shift
            a, b = sorted((self.anchor, i))
            self.sel = {j for j in range(a, b + 1) if self.items[j][1] != "dir"}
        else:
            self.sel = {i}
        self.anchor = i
        self._update_sel()

    def _update_sel(self):
        for j, c in enumerate(self.cells):
            col = "#4a6fa5" if j in self.sel else "#1e1e1e"
            c.configure(background=col)
        self.b_open.configure(state="normal" if self.sel else "disabled")

    def _activate(self, i):
        p, kind = self.items[i]
        if kind == "dir":
            self.after(1, lambda: self.go(p))
        else:
            self.on_open([p])

    def open_selected(self):
        ps = [self.items[j][0] for j in sorted(self.sel)]
        if ps:
            self.on_open(ps)

    def destroy(self):
        self.gen += 1
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().destroy()
