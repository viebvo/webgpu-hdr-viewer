"""Quick preview: a folder browser with thumbnails, for HDR pictures too (.hdr / .exr, which Explorer cannot show).

Shared by the viewer app (HDRPano-View) and the converter.  ThumbBrowser is a ttk.Frame:
    ThumbBrowser(parent, on_open=callback(list_of_paths), exts=(...), start_dir=..., multi=True, open_text="Open",
                 badge=callback(path) -> (text, colour) or None,   # an extra line under the name, refresh_badges()
                 size=TW,                                          # thumbnail width, set_size(px) changes it
                 view="grid",                                      # "grid" or "list" (rows: name / status / size / date)
                 pair_text=None, on_pair=callback([a, b]))         # a 2nd button, active when exactly two are selected
The name filter (above the pictures) takes * and ? like Explorer ("*_hdr.hdr"), without them it means "contains".
In the list view a click on a column heading sorts by it (again: the other way round).
Double-click / Enter on a picture or a package folder = on_open([path]); on a plain folder = go into it.
Thumbnails are made in background threads and cached in %LOCALAPPDATA%/HDRPano/thumbcache (keyed by path, size, date).
The grid is drawn on one canvas and only where it is visible (+ a screen around it): folders with thousands of pictures
open at once.  The thumbnail makers always take the next picture that is ON SCREEN (top to bottom), then the screen
above / below: after scrolling, the new view comes first, the old one is not finished first.
"""
import collections
import fnmatch
import time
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
TW = 240                                   # default thumbnail box: TW x TW/2 (panoramas fill it)
SIZES = (160, 200, 240, 320, 400)          # the choices offered under Options


def is_package(path):
    return os.path.isdir(path) and os.path.isfile(os.path.join(path, "pano.json"))


def _cache_file(path, tw=TW):
    st = os.stat(os.path.join(path, "pano.json") if os.path.isdir(path) else path)
    if os.path.isdir(path):                  # a package: also its picture (the start view lives in pano.json)
        st2 = os.stat(os.path.join(path, "base.webp")) if os.path.isfile(os.path.join(path, "base.webp")) else st
        st = os.stat_result((0,) * 6 + (st.st_size + st2.st_size, 0, max(st.st_mtime, st2.st_mtime), 0))
    key = f"{os.path.abspath(path).lower()}|{st.st_size}|{int(st.st_mtime)}|{tw}" + ("|sv1" if os.path.isdir(path) else "")
    return os.path.join(CACHE, hashlib.sha1(key.encode()).hexdigest() + ".jpg")


def make_thumb(path, tw=TW):
    """PIL RGB thumbnail (fits tw x tw/2) of a picture, an HDR file or a package folder (its start view); cached on disk"""
    cf_ = _cache_file(path, tw)
    if os.path.isfile(cf_):
        try:
            with Image.open(cf_) as t:
                return t.convert("RGB")
        except OSError:
            pass
    Image.MAX_IMAGE_PIXELS = None
    if os.path.isdir(path):
        im = convert.start_view_preview(path, tw * 2)
    elif path.lower().endswith(HDR_EXTS):
        img = convert.load_hdr_image(path)
        step = max(1, img.shape[1] // (tw * 4))
        img = img[::step, ::step]
        img = img * np.float32(2.0 ** convert.auto_ev(img))
        im = Image.fromarray((np.clip(convert.srgb_enc(np.clip(img, 0, 1)), 0, 1) * 255 + 0.5).astype(np.uint8))
    else:
        im = Image.open(path)
        im.draft("RGB", (tw * 2, tw))
        if im.mode in ("I;16", "I;16B", "I", "F"):
            im = im.point(lambda v: v / 256).convert("L")
        im = im.convert("RGB")
    im.thumbnail((tw, tw // 2), Image.LANCZOS)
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
    MAX_PHOTOS = 600
    LIST_COLS = (("status", "Status", 230), ("size", "Size", 90), ("date", "Date", 130))   # right of the name, fixed width

    def __init__(self, parent, on_open, exts=VIEW_EXTS, start_dir=None, multi=True, open_text="Open", packages=True, badge=None,
                 size=TW, view="grid", pair_text=None, on_pair=None):
        super().__init__(parent)
        self.on_open, self.exts, self.multi, self.packages, self.badge = on_open, tuple(exts), multi, packages, badge
        self.on_pair = on_pair
        self.tw = int(size)
        self.view = view if view in ("grid", "list") else "grid"
        self.sort_key, self.sort_rev = "name", False
        self.dir = start_dir if start_dir and os.path.isdir(start_dir) else os.path.expanduser("~")
        self.all = []            # every entry of the folder: (path, kind, size, mtime)   kind: dir | pkg | file
        self.items = []          # what is shown (filtered, sorted): (path, kind, size, mtime)
        self.index = {}          # path -> item number
        self.drawn = {}          # item number -> canvas item ids (bg, img, name, badge, ...)
        self.photos = collections.OrderedDict()   # path -> PhotoImage, the most recent MAX_PHOTOS
        self.sel = set()         # selected paths (they survive filtering and sorting)
        self.anchor = None
        self.cols = 1
        self.gen = 0             # folder / size generation: results of an older one are dropped
        self.info = ""
        # the thumbnail makers: they take jobs from `need` (on screen first), never in the order they were asked for
        self.cv = threading.Condition()
        self.need = []
        self.busy = set()
        self.made = set()
        self.closing = False
        self.results = queue.Queue()
        for _ in range(max(2, min(4, (os.cpu_count() or 4) // 2))):
            threading.Thread(target=self._maker, daemon=True).start()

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

        # headings + name filter: a little canvas, so the columns line up with the rows below
        self.head = tk.Canvas(self, height=50, background="#2a2a2a", highlightthickness=0)
        self.head.pack(fill="x", pady=(6, 0))
        self.v_filter = tk.StringVar()
        self.e_filter = ttk.Entry(self.head, textvariable=self.v_filter)
        self.v_filter.trace_add("write", lambda *_a: self._refilter())
        self.e_filter.bind("<Escape>", lambda _e: self.v_filter.set(""))
        self.head.bind("<Configure>", lambda _e: self._draw_head())

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(body, background="#1e1e1e", highlightthickness=0, yscrollincrement=24)
        sb = ttk.Scrollbar(body, orient="vertical", command=self._yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _e: self._layout())
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<Button-1>", self._click)
        self.canvas.bind("<Double-Button-1>", self._double)

        low = ttk.Frame(self)
        low.pack(fill="x", pady=(6, 0))
        self.l_info = ttk.Label(low, text="")
        self.l_info.pack(side="left")
        self.b_open = ttk.Button(low, text=open_text, command=self.open_selected, state="disabled")
        self.b_open.pack(side="right")
        self.b_pair = None
        if pair_text and on_pair:
            self.b_pair = ttk.Button(low, text=pair_text, command=self.open_pair, state="disabled")
            self.b_pair.pack(side="right", padx=(0, 6))
        self.after(80, self._poll)
        self.after(1, lambda: self.go(self.dir))      # the window shows first, then the folder is read

    # ---------------------------------------------------------------- geometry of the two views
    @property
    def thumb_w(self):
        return self.tw if self.view == "grid" else max(64, self.tw // 2)

    @property
    def CW(self):
        return self.tw + 14 if self.view == "grid" else max(1, self.canvas.winfo_width() - 8)

    @property
    def CH(self):
        return self.tw // 2 + 62 if self.view == "grid" else self.thumb_w // 2 + 8

    def _reset_pictures(self):
        for a in ("_ph", "_fi"):
            if hasattr(self, a):
                delattr(self, a)
        with self.cv:
            self.gen += 1
            self.made, self.need = set(), []
        self.photos.clear()

    def set_size(self, tw):
        """another thumbnail size: everything is drawn and made again (the disk cache keeps each size)"""
        tw = int(tw)
        if tw == self.tw:
            return
        self.tw = tw
        self._reset_pictures()
        self._layout(force=True)

    def set_view(self, view):
        """"grid" (big pictures) or "list" (one row each: small picture, name, status, size, date)"""
        if view == self.view or view not in ("grid", "list"):
            return
        self.view = view
        self._reset_pictures()
        self._draw_head()
        self.canvas.yview_moveto(0)
        self._layout(force=True)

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
            entries = list(os.scandir(d))
        except OSError as e:
            self.l_info.configure(text=str(e))
            return
        self.dir = d
        self.v_dir.set(d)
        allx = []
        for en in entries:
            n = en.name
            if n.startswith(".") or n.startswith("$"):
                continue
            try:
                isdir = en.is_dir()
                st = en.stat()
            except OSError:
                continue
            if isdir:
                allx.append((en.path, "pkg" if self.packages and is_package(en.path) else "dir", 0, st.st_mtime))
            elif n.lower().endswith(self.exts):
                allx.append((en.path, "file", st.st_size, st.st_mtime))
        self.all = allx
        self.sel.clear()
        self.anchor = None
        self._reset_pictures()
        self._apply(scroll_top=True)

    # ---------------------------------------------------------------- filter and sort
    def _matches(self, name):
        f = self.v_filter.get().strip().lower()
        if not f:
            return True
        n = name.lower()
        if "*" in f or "?" in f:
            return any(fnmatch.fnmatchcase(n, part.strip()) for part in f.split(";") if part.strip())
        return f in n

    def _key(self, it):
        p, kind, size, mt = it
        if self.sort_key == "size":
            return size
        if self.sort_key == "date":
            return mt
        if self.sort_key == "status":
            b = self.badge(p) if self.badge and kind == "file" else None
            return (b[0] if b else "").lower()
        return os.path.basename(p).lower()

    def _apply(self, scroll_top=False):
        """the shown list from self.all: plain folders always (to go somewhere), the rest when it matches the filter"""
        rank = {"pkg": 0, "dir": 1, "file": 2}
        folders = sorted((x for x in self.all if x[1] == "dir"), key=lambda x: os.path.basename(x[0]).lower())
        rest = [x for x in self.all if x[1] != "dir" and self._matches(os.path.basename(x[0]))]
        rest.sort(key=lambda x: os.path.basename(x[0]).lower())
        rest.sort(key=self._key, reverse=self.sort_rev)
        if self.sort_key == "name":
            rest.sort(key=lambda x: rank[x[1]])                    # packages first, as before
        self.items = [x for x in rest if x[1] == "pkg"] + folders + [x for x in rest if x[1] != "pkg"] \
            if self.sort_key == "name" else folders + rest
        self.index = {x[0]: i for i, x in enumerate(self.items)}
        self.sel &= set(self.index)
        n_pic = sum(1 for x in self.all if x[1] != "dir")
        shown = sum(1 for x in self.items if x[1] != "dir")
        self.info = (f"{shown} of {n_pic} pictures / packages (filter)" if shown != n_pic else f"{n_pic} pictures / packages") \
            + f", {len(folders)} folders"
        if scroll_top:
            self.canvas.yview_moveto(0)
        self._draw_head()
        self._layout(force=True)
        self._update_sel()

    def _refilter(self):
        if getattr(self, "_rf", None):
            self.after_cancel(self._rf)
        self._rf = self.after(150, lambda: self._apply(scroll_top=True))

    def sort_by(self, key):
        if key == self.sort_key:
            self.sort_rev = not self.sort_rev
        else:
            self.sort_key, self.sort_rev = key, key in ("size", "date")      # newest / biggest first
        self._apply()

    def _col_x(self):
        """list view: x of the columns (name, then LIST_COLS) in the canvas"""
        w = max(300, self.canvas.winfo_width())
        x = {"name": 4 + 5 + self.thumb_w + 12}
        right = w - 10
        for key, _t, cw in reversed(self.LIST_COLS):
            right -= cw
            x[key] = right
        return x

    def _draw_head(self):
        h = self.head
        h.delete("all")
        w = max(300, h.winfo_width())
        arrow = lambda k: (" ▼" if self.sort_rev else " ▲") if k == self.sort_key else ""   # noqa: E731
        if self.view == "list":
            x = self._col_x()
            cols = [("name", "Name", x["name"])] + [(k, t, x[k]) for k, t, _w in self.LIST_COLS]
            for key, title, cx in cols:
                tag = "h_" + key
                h.create_text(cx, 4, text=title + arrow(key), anchor="nw", fill="#ddd", font=("Segoe UI", 9, "bold"), tags=tag)
                h.tag_bind(tag, "<Button-1>", lambda _e, k=key: self.sort_by(k))
                h.tag_bind(tag, "<Enter>", lambda _e: h.configure(cursor="hand2"))
                h.tag_bind(tag, "<Leave>", lambda _e: h.configure(cursor=""))
            fx, fw = x["name"], max(120, x[self.LIST_COLS[0][0]] - x["name"] - 16)
        else:
            h.create_text(8, 27, text="Filter", anchor="w", fill="#aaa", font=("Segoe UI", 9))
            fx, fw = 52, min(360, w - 60)
        h.create_window(fx, 24, window=self.e_filter, anchor="nw", width=fw, height=22)
        h.create_text(fx + fw + 8, 35, text="e.g.  *_hdr.hdr   (Esc = clear)", anchor="w", fill="#777", font=("Segoe UI", 8))

    # ---------------------------------------------------------------- the pictures (drawn only where visible)
    def _layout(self, force=False):
        w = max(1, self.canvas.winfo_width())
        cols = max(1, (w - 4) // self.CW) if self.view == "grid" else 1
        rows = -(-len(self.items) // cols)
        self.canvas.configure(scrollregion=(0, 0, w, max(rows * self.CH + 8, 1)))
        if force or cols != self.cols or self.view == "list" and getattr(self, "_lw", 0) != w:
            self.cols, self._lw = cols, w
            self.canvas.delete("cell")
            self.drawn = {}
            if self.view == "list":
                self._draw_head()
        self._render()

    def _xy(self, i):
        return 4 + (i % self.cols) * self.CW, 4 + (i // self.cols) * self.CH

    def _cell(self, i):
        """canvas items of entry i: (background, picture, name, status, ...)"""
        p, kind, size, mt = self.items[i]
        x, y = self._xy(i)
        tw, c = self.thumb_w, self.canvas
        bg = c.create_rectangle(x, y, x + self.CW - 4, y + self.CH - 4, width=0, tags="cell",
                                fill="#4a6fa5" if p in self.sel else "#1e1e1e")
        ph = self._folder_icon() if kind == "dir" else self.photos.get(p) or self._placeholder()
        img = c.create_image(x + 5, y + 2 if self.view == "list" else y + 4, image=ph, anchor="nw", tags="cell")
        name = os.path.basename(p) + ("  [package]" if kind == "pkg" else "")
        b = self.badge(p) if self.badge and kind != "dir" else None
        if self.view == "grid":
            if len(name) > tw // 4:
                k = tw // 8 - 1
                name = name[:k] + "…" + name[-k:]
            txt = c.create_text(x + 5 + tw // 2, y + tw // 2 + 8, text=name, width=tw, anchor="n", fill="#ddd",
                                justify="center", font=("Segoe UI", 9), tags="cell")
            bd = c.create_text(x + 5 + tw // 2, y + self.CH - 20, text=b[0] if b else "", anchor="n",
                               fill=b[1] if b else "#999", font=("Segoe UI", 8), tags="cell")
            return bg, img, txt, bd
        cx = self._col_x()
        ym = y + (self.CH - 4) // 2
        room = max(10, (cx["status"] - cx["name"] - 12) // 7)              # about 7 px a character
        if len(name) > room:
            name = name[:room // 2 - 1] + "…" + name[-(room - room // 2):]
        txt = c.create_text(cx["name"], ym, text=name, anchor="w", fill="#ddd", font=("Segoe UI", 9), tags="cell")
        bd = c.create_text(cx["status"], ym, text=b[0] if b else ("folder" if kind == "dir" else ""), anchor="w",
                           fill=b[1] if b else "#999", font=("Segoe UI", 8), tags="cell")
        sz = c.create_text(cx["size"], ym, text=_fmt_size(size) if kind == "file" else "", anchor="w", fill="#aaa",
                           font=("Segoe UI", 9), tags="cell")
        dt = c.create_text(cx["date"], ym, text=time.strftime("%Y-%m-%d %H:%M", time.localtime(mt)) if mt else "",
                           anchor="w", fill="#aaa", font=("Segoe UI", 9), tags="cell")
        return bg, img, txt, bd, sz, dt

    def _render(self):
        if not self.items:
            self.canvas.delete("cell")
            self.drawn = {}
            self._show_info()
            return
        n = len(self.items)
        y0 = self.canvas.canvasy(0)
        hgt = max(1, self.canvas.winfo_height())
        row = lambda y: int(y // self.CH)                                   # noqa: E731
        vis = (max(0, row(y0)) * self.cols, min(n, (row(y0 + hgt) + 1) * self.cols))        # on screen
        first = max(0, row(y0 - hgt)) * self.cols                                            # + a screen above
        last = min(n, (row(y0 + 2 * hgt) + 1) * self.cols)                                   # + a screen below
        for i in [i for i in self.drawn if i < first or i >= last]:
            for item in self.drawn.pop(i):
                self.canvas.delete(item)
        for i in range(first, last):
            if i not in self.drawn:
                self.drawn[i] = self._cell(i)
        # what the makers should do now: the screen top to bottom, then below, then above
        order = list(range(*vis)) + list(range(vis[1], last)) + list(range(vis[0] - 1, first - 1, -1))
        want = [self.items[i][0] for i in order if self.items[i][1] != "dir" and self.items[i][0] not in self.photos]
        with self.cv:
            self.need = [p for p in want if p not in self.made]
            self.cv.notify_all()
        self._show_info()

    def _maker(self):
        while True:
            with self.cv:
                while not self.closing:
                    p = next((q for q in self.need if q not in self.busy), None)
                    if p is not None:
                        break
                    self.cv.wait()
                if self.closing:
                    return
                self.need.remove(p)
                self.busy.add(p)
                gen, tw = self.gen, self.thumb_w
            try:
                im = make_thumb(p, tw)
            except Exception:  # noqa: BLE001  (unreadable file: grey box with a cross)
                im = Image.new("RGB", (tw, tw // 2), (60, 30, 30))
                d = ImageDraw.Draw(im)
                d.line((0, 0, tw, tw // 2), fill=(120, 60, 60), width=2)
                d.line((0, tw // 2, tw, 0), fill=(120, 60, 60), width=2)
            with self.cv:
                self.busy.discard(p)
                if gen == self.gen:
                    self.made.add(p)
            self.results.put((gen, p, im))

    def refresh_badges(self):
        """ask badge() again for every picture on screen (e.g. a conversion started or finished)"""
        if not self.badge:
            return
        for i, ids in self.drawn.items():
            p, kind = self.items[i][:2]
            if kind == "dir":
                continue
            b = self.badge(p)
            self.canvas.itemconfigure(ids[3], text=b[0] if b else "", fill=b[1] if b else "#999")

    def _show_info(self):
        more = "  ·  making thumbnails…" if (self.need or self.busy) else ""
        self.l_info.configure(text=self.info + more)

    def _placeholder(self):
        if not hasattr(self, "_ph"):
            self._ph = ImageTk.PhotoImage(Image.new("RGB", (self.thumb_w, self.thumb_w // 2), (45, 45, 45)))
        return self._ph

    def _folder_icon(self):
        if not hasattr(self, "_fi"):
            tw = self.thumb_w
            im = Image.new("RGB", (tw, tw // 2), (30, 30, 30))
            d = ImageDraw.Draw(im)
            s = tw / 240
            x0, y0 = tw // 2 - 40 * s, tw // 4 - 26 * s
            d.rectangle((x0, y0 + 8 * s, x0 + 80 * s, y0 + 56 * s), fill=(201, 162, 39))
            d.rectangle((x0, y0, x0 + 32 * s, y0 + 12 * s), fill=(201, 162, 39))
            self._fi = ImageTk.PhotoImage(im)
        return self._fi

    def _poll(self):
        try:
            for _ in range(30):
                gen, p, im = self.results.get_nowait()
                if gen != self.gen:
                    continue
                tw = self.thumb_w
                box = Image.new("RGB", (tw, tw // 2), (30, 30, 30))
                box.paste(im, ((tw - im.width) // 2, (tw // 2 - im.height) // 2))
                self.photos[p] = ImageTk.PhotoImage(box)
                while len(self.photos) > self.MAX_PHOTOS:
                    q, _ph = self.photos.popitem(last=False)
                    with self.cv:
                        self.made.discard(q)                 # dropped: made again (from the disk cache) when needed
                i = self.index.get(p)
                if i in self.drawn:
                    self.canvas.itemconfigure(self.drawn[i][1], image=self.photos[p])
        except queue.Empty:
            pass
        except tk.TclError:
            return
        self._show_info()
        self.after(80, self._poll)

    def _yview(self, *a):
        self.canvas.yview(*a)
        self._render()

    def _wheel(self, e):
        self.canvas.yview_scroll(int(-e.delta / 40), "units")
        self._render()

    # ---------------------------------------------------------------- selection
    def _hit(self, e):
        x, y = self.canvas.canvasx(e.x), self.canvas.canvasy(e.y)
        c, r = int((x - 4) // self.CW), int((y - 4) // self.CH)
        if x < 4 or c >= self.cols or r < 0:
            return None
        i = r * self.cols + c
        return i if i < len(self.items) else None

    def _click(self, e):
        i = self._hit(e)
        if i is None:
            return
        p = self.items[i][0]
        if self.items[i][1] == "dir":
            self.sel = set()
        elif self.multi and e.state & 0x0004:                               # Ctrl
            self.sel ^= {p}
        elif self.multi and e.state & 0x0001 and self.anchor is not None:   # Shift
            a, b = sorted((self.anchor, i))
            self.sel = {self.items[j][0] for j in range(a, b + 1) if self.items[j][1] != "dir"}
        else:
            self.sel = {p}
        self.anchor = i
        self._update_sel()

    def _double(self, e):
        i = self._hit(e)
        if i is not None:
            self._activate(i)

    def selected(self):
        """the selected paths in the order they are shown"""
        return [x[0] for x in self.items if x[0] in self.sel]

    def _update_sel(self):
        for j, ids in self.drawn.items():
            self.canvas.itemconfigure(ids[0], fill="#4a6fa5" if self.items[j][0] in self.sel else "#1e1e1e")
        self.b_open.configure(state="normal" if self.sel else "disabled")
        if self.b_pair is not None:
            self.b_pair.configure(state="normal" if len(self.sel) == 2 else "disabled")

    def _activate(self, i):
        p, kind = self.items[i][:2]
        if kind == "dir":
            self.after(1, lambda: self.go(p))
        else:
            self.on_open([p])

    def open_selected(self):
        ps = self.selected()
        if ps:
            self.on_open(ps)

    def open_pair(self):
        ps = self.selected()
        if len(ps) == 2 and self.on_pair:
            self.on_pair(ps)

    def destroy(self):
        with self.cv:
            self.closing = True
            self.gen += 1
            self.cv.notify_all()
        super().destroy()


def _fmt_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
