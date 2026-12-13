"""HDR Pano Viewer - the local viewer app (HDRPano-View.exe): look at pictures, panoramas and packages, convert nothing.

    HDRPano-View.exe                 window with the quick preview (thumbnails), File -> Open, drag & drop
    HDRPano-View.exe FILE [FILE ...] show the files (also: drop them onto the exe icon, or Windows "Open with -> another app")

Shown in Chrome / Edge (app window; WebGPU + HDR) through a small server on 127.0.0.1 that ends with the window.
.hdr / .pic / .jpg / .png / .webp / .avif and packages (a folder with pano.json) are shown directly;
.exr / .tif are first turned into a temporary package (in %TEMP%\\HDRPano-View, reused while the file is unchanged),
one at a time; the window shows what is being converted.  The temporary packages are a cache: kept for 14 days after
their last use and at most TEMP_MAX bytes, half-done ones are removed; File -> Delete temporary files empties it.
A second start while the app runs hands its files to the running one.
No registry entries, no file associations: nothing is installed.
"""
import ctypes
import hashlib
import http.server
import json
import os
import queue
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

FROZEN = getattr(sys, "frozen", False)
HERE = os.path.dirname(os.path.abspath(__file__))
RES_DIR = getattr(sys, "_MEIPASS", None) or os.path.dirname(HERE)          # viewer.html
if not FROZEN:
    sys.path.insert(0, os.path.dirname(HERE))
    sys.path.insert(0, HERE)

import convert  # noqa: E402
import tkinter as tk  # noqa: E402
from tkinter import filedialog, messagebox, ttk  # noqa: E402
from tkinterdnd2 import DND_FILES, TkinterDnD  # noqa: E402

import quickbrowse  # noqa: E402

DIRECT = (".hdr", ".pic", ".jpg", ".jpeg", ".png", ".webp", ".avif")
CONVERT = (".exr", ".tif", ".tiff")
STATE_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "HDRPano")
INSTANCE = os.path.join(STATE_DIR, "viewer-instance.json")
SETTINGS = os.path.join(STATE_DIR, "viewer-settings.json")
TEMP_PKGS = os.path.join(tempfile.gettempdir(), "HDRPano-View")
TEMP_MAX, TEMP_DAYS = 3e9, 14


# ------------------------------------------------------------------ browser
def find_browser():
    """Chrome or Edge (WebGPU + HDR), else None"""
    cands = []
    for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")):
        if base:
            cands += [os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
                      os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")]
    return next((c for c in cands if os.path.isfile(c)), None)


def show_url(url):
    if os.environ.get("HDRPANO_VIEW_TEST"):           # tests: only note the address
        with open(os.environ["HDRPANO_VIEW_TEST"], "a", encoding="utf-8") as f:
            f.write(url + "\n")
        return
    b = find_browser()
    if b:
        subprocess.Popen([b, f"--app={url}"], close_fds=True)
    else:
        webbrowser.open(url)


# ------------------------------------------------------------------ server
class Server:
    def __init__(self, on_open):
        self.on_open = on_open           # called (in the server thread) with a list of paths from a second start
        self.entries = {}                # token -> folder (package) or file
        self.secret = secrets.token_hex(16)
        self.lock = threading.Lock()

    def add(self, path):
        tok = secrets.token_hex(8)
        with self.lock:
            self.entries[tok] = path
        return tok

    def url(self, path):
        """viewer address for a package folder or a directly shown file"""
        tok = self.add(path)
        name = "pano.json" if os.path.isdir(path) else urllib.parse.quote(os.path.basename(path))
        return f"http://127.0.0.1:{self.port}/viewer.html?src=" + urllib.parse.quote(f"/o/{tok}/{name}", safe="")

    def pair_url(self, a, b):
        """two pictures side by side with one camera (viewer.html ?src=&src2=)"""
        src2 = self.url(b).split("?src=", 1)[1]
        return self.url(a) + "&src2=" + src2

    def start(self):
        owner = self

        class H(http.server.SimpleHTTPRequestHandler):
            extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".webp": "image/webp",
                              ".json": "application/json", ".hdr": "application/octet-stream",
                              ".pic": "application/octet-stream", ".avif": "image/avif", ".html": "text/html"}

            def translate_path(self, path):
                p = urllib.parse.unquote(urllib.parse.urlsplit(path).path)
                if p == "/viewer.html":
                    return os.path.join(RES_DIR, "viewer.html")
                parts = p.split("/")                          # ['', 'o', token, file]
                if len(parts) == 4 and parts[1] == "o":
                    with owner.lock:
                        root = owner.entries.get(parts[2])
                    if root and os.path.isdir(root):
                        try:
                            meta = json.load(open(os.path.join(root, "pano.json"), encoding="utf-8"))
                        except (OSError, ValueError):
                            meta = {}
                        ok = {"pano.json", meta.get("base") or "base.webp", meta.get("gain") or "gain.webp"}
                        if parts[3] in ok and "/" not in parts[3] and "\\" not in parts[3]:
                            return os.path.join(root, parts[3])
                    elif root and parts[3] == os.path.basename(root):
                        return root
                return os.path.join(RES_DIR, "__not_found__")

            def list_directory(self, path):
                self.send_error(404)

            def do_POST(self):
                if self.path != "/api/open" or self.headers.get("X-Secret") != owner.secret:
                    self.send_error(403)
                    return
                n = int(self.headers.get("Content-Length") or 0)
                paths = json.loads(self.rfile.read(min(n, 1 << 20)) or b"[]")
                owner.on_open([str(p) for p in paths][:50])
                self.send_response(204)
                self.end_headers()

            def end_headers(self):
                self.send_header("Cache-Control", "no-store")
                super().end_headers()

            def log_message(self, *a):
                pass

        self.httpd = serve_local(H, 47811)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(INSTANCE, "w", encoding="utf-8") as f:
            json.dump(dict(port=self.port, secret=self.secret, pid=os.getpid()), f)

    def stop(self):
        try:
            with open(INSTANCE, encoding="utf-8") as f:
                if json.load(f).get("pid") == os.getpid():
                    os.remove(INSTANCE)
        except (OSError, ValueError):
            pass
        self.httpd.shutdown()


def hand_over(paths):
    """a viewer app is already running: give it the files. True if that worked."""
    try:
        with open(INSTANCE, encoding="utf-8") as f:
            inst = json.load(f)
        req = urllib.request.Request(f"http://127.0.0.1:{int(inst['port'])}/api/open", data=json.dumps(paths).encode(),
                                     headers={"X-Secret": inst["secret"], "Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status == 204
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ temporary packages (.exr / .tif)
def temp_dir(path):
    st = os.stat(path)
    key = hashlib.sha1(f"{os.path.abspath(path).lower()}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:16]
    return os.path.join(TEMP_PKGS, key)


def is_converted(path):
    try:
        return os.path.isfile(os.path.join(temp_dir(path), "pano.json"))
    except OSError:
        return False


def _dir_size(d):
    return sum(os.path.getsize(os.path.join(r, f)) for r, _ds, fs in os.walk(d) for f in fs)


def temp_size():
    return _dir_size(TEMP_PKGS) if os.path.isdir(TEMP_PKGS) else 0


def prune_temp(keep=(), everything=False):
    """remove half-done conversions, packages unused for TEMP_DAYS and the oldest beyond TEMP_MAX (not those in keep)"""
    if not os.path.isdir(TEMP_PKGS):
        return
    keep = {os.path.normcase(k) for k in keep}
    pkgs = []
    for n in os.listdir(TEMP_PKGS):
        d = os.path.join(TEMP_PKGS, n)
        if os.path.normcase(d) in keep or os.path.normcase(d[:-5]) in keep:
            continue
        if everything or n.endswith(".work") or not os.path.isfile(os.path.join(d, "pano.json")):
            shutil.rmtree(d, ignore_errors=True)
            continue
        pkgs.append((os.path.getmtime(os.path.join(d, "pano.json")), _dir_size(d), d))
    total = sum(sz for _t, sz, _d in pkgs)
    for t, sz, d in sorted(pkgs):                        # oldest use first
        if t < time.time() - TEMP_DAYS * 86400 or total > TEMP_MAX:
            shutil.rmtree(d, ignore_errors=True)
            total -= sz


def temp_package(path, log):
    dst = temp_dir(path)
    if os.path.isfile(os.path.join(dst, "pano.json")):
        os.utime(os.path.join(dst, "pano.json"))         # last use, for the clean-up
        return dst
    work = dst + ".work"
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    w, h = convert.peek_size(path)
    full = abs(w - 2 * h) <= 2
    pkg = convert.convert(path, work, max_width=16383, view_ev=None, name="p", layout="equirect",
                          projection="spherical" if full else "flat", log=log)
    shutil.rmtree(dst, ignore_errors=True)
    os.replace(pkg, dst)
    shutil.rmtree(work, ignore_errors=True)
    return dst


# ------------------------------------------------------------------ window

class _Server(http.server.ThreadingHTTPServer):
    allow_reuse_address = False          # Windows: with reuse, a port another program listens on would be "free"
    daemon_threads = True


def serve_local(handler, preferred):
    """HTTP server on 127.0.0.1: the same port every time if it is free (the browser keeps this program's viewer
    settings - screen fit, peak - per address), otherwise any free port"""
    try:
        return _Server(("127.0.0.1", preferred), handler)
    except OSError:
        return _Server(("127.0.0.1", 0), handler)


def set_window_icon(root, name):
    """the program's own icon for this window and every dialog it opens (name.ico on Windows, name.png elsewhere)"""
    for d in (getattr(sys, "_MEIPASS", None), os.path.dirname(os.path.abspath(__file__))):
        if not d:
            continue
        try:
            if sys.platform == "win32" and os.path.isfile(os.path.join(d, name + ".ico")):
                root.iconbitmap(default=os.path.join(d, name + ".ico"))
                return
            if os.path.isfile(os.path.join(d, name + ".png")):
                root.iconphoto(True, tk.PhotoImage(master=root, file=os.path.join(d, name + ".png")))
                return
        except tk.TclError:
            pass

class App:
    def __init__(self, root):
        self.root = root
        set_window_icon(root, "viewer_icon")
        self.events = queue.Queue()
        self.settings = self._load()
        root.title("HDR Pano Viewer")
        root.geometry(self.settings.get("geometry") or "1100x720")
        self.server = Server(on_open=lambda ps: self.events.put(("open", ps)))
        self.server.start()

        mb = tk.Menu(root)
        fm = tk.Menu(mb, tearoff=0)
        fm.add_command(label="Open file…", accelerator="Ctrl+O", command=self.open_dialog)
        fm.add_command(label="Open package folder…", command=self.open_folder_dialog)
        fm.add_separator()
        fm.add_command(label="Delete temporary files…", command=self.clear_temp)
        fm.add_separator()
        fm.add_command(label="Exit", command=self.close)
        mb.add_cascade(label="File", menu=fm)
        om = tk.Menu(mb, tearoff=0)                      # style: every setting under "Options"
        self.v_size = tk.StringVar(value=str(self.settings.get("thumb", quickbrowse.TW)))
        sm = tk.Menu(om, tearoff=0)
        for px in quickbrowse.SIZES:
            sm.add_radiobutton(label=f"{px} px", value=str(px), variable=self.v_size,
                               command=lambda: self.browser.set_size(int(self.v_size.get())))
        om.add_cascade(label="Thumbnail size", menu=sm)
        self.v_view = tk.StringVar(value=self.settings.get("view", "grid"))
        vm = tk.Menu(om, tearoff=0)
        vm.add_radiobutton(label="Grid (big pictures)", value="grid", variable=self.v_view,
                           command=lambda: self.browser.set_view(self.v_view.get()))
        vm.add_radiobutton(label="List (name, status, size, date)", value="list", variable=self.v_view,
                           command=lambda: self.browser.set_view(self.v_view.get()))
        om.add_cascade(label="View", menu=vm)
        mb.add_cascade(label="Options", menu=om)
        hm = tk.Menu(mb, tearoff=0)
        hm.add_command(label="How this works", command=self.how)
        mb.add_cascade(label="Help", menu=hm)
        root.configure(menu=mb)
        root.bind("<Control-o>", lambda _e: self.open_dialog())

        top = ttk.Frame(root, padding=(10, 8, 10, 0))
        top.pack(fill="x")
        hint = ttk.Label(top, justify="left", foreground="#444", text=(
            "Double-click a picture (or drop pictures / package folders here): it opens in its own Chrome / Edge window, in HDR.\n"
            ".hdr, .jpg, .png and packages open at once.  .exr and .tif are converted first into a temporary package "
            "(big panoramas: a minute or more) - the line below shows it.  Two selected (Ctrl+click): View linked shows "
            "them side by side.  Your files are not changed."))
        ttk.Button(top, text="Open file…", command=self.open_dialog).pack(side="right", anchor="n")
        hint.pack(side="left", fill="x", expand=True)
        hint.bind("<Configure>", lambda e: hint.configure(wraplength=max(200, e.width - 4)))

        self.jobs = {}                   # path -> {"state": waiting / converting, "phase", "t0"} (UI thread only)
        self.work = queue.Queue()        # conversions, one at a time
        prune_temp()                     # before any conversion starts: leftovers of an earlier run
        threading.Thread(target=self._worker, daemon=True).start()

        self.browser = quickbrowse.ThumbBrowser(root, on_open=self.open, start_dir=self.settings.get("dir"), open_text="View",
                                                badge=self._badge, size=int(self.v_size.get()),
                                                view=self.v_view.get(), pair_text="View linked", on_pair=self.open_pair)
        self.pairs = []                  # linked views waiting for a conversion: [a, b]
        self.browser.pack(fill="both", expand=True, padx=10, pady=8)
        act = ttk.Frame(root, padding=(10, 0, 10, 2))
        act.pack(fill="x")
        self.bar = ttk.Progressbar(act, mode="indeterminate", length=140)
        self.activity = ttk.Label(act, text="", foreground="#1a5fb4")
        self.activity.pack(side="left")
        self.status = ttk.Label(root, text="", padding=(10, 0, 10, 6), foreground="#555")
        self.status.pack(fill="x")
        self._say("Ready.")
        self._activity()

        root.drop_target_register(DND_FILES)
        root.dnd_bind("<<Drop>>", lambda e: self.open(list(root.tk.splitlist(e.data))))
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self._poll)

    # ---------------------------------------------------------------- settings
    def _load(self):
        try:
            with open(SETTINGS, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def close(self):
        if self.jobs:
            names = ", ".join(os.path.basename(p) for p in self.jobs)
            if not messagebox.askyesno("HDR Pano Viewer", f"Still converting: {names}\n\nQuit anyway? The conversion is "
                                       "lost and starts again the next time you open the file.", parent=self.root):
                return
        try:
            os.makedirs(STATE_DIR, exist_ok=True)
            with open(SETTINGS, "w", encoding="utf-8") as f:
                json.dump(dict(dir=self.browser.dir, geometry=self.root.geometry(), thumb=self.browser.tw, view=self.browser.view), f)
        except OSError:
            pass
        self.server.stop()
        prune_temp()                     # also removes a conversion cut off by quitting
        self.root.destroy()

    def _say(self, text):
        self.status.configure(text=text)

    # ---------------------------------------------------------------- opening
    def open_dialog(self):
        ps = filedialog.askopenfilenames(parent=self.root, initialdir=self.browser.dir, title="Open pictures / panoramas",
                                         filetypes=[("Pictures and panoramas", " ".join("*" + e for e in DIRECT + CONVERT) + " pano.json"),
                                                    ("All files", "*.*")])
        if ps:
            self.open(list(ps))

    def open_folder_dialog(self):
        d = filedialog.askdirectory(parent=self.root, initialdir=self.browser.dir, title="Package folder (with pano.json)")
        if d:
            self.open([d])

    def open(self, paths):
        shown = 0
        for p in paths:
            p = os.path.abspath(p)
            if os.path.isfile(p) and os.path.basename(p).lower() == "pano.json":
                p = os.path.dirname(p)
            low = p.lower()
            if os.path.isdir(p):
                if quickbrowse.is_package(p):
                    show_url(self.server.url(p))
                    shown += 1
                else:
                    self.browser.go(p)                   # a plain folder: show its pictures here
            elif low.endswith(DIRECT):
                show_url(self.server.url(p))
                shown += 1
            elif low.endswith(CONVERT):
                if is_converted(p) and p not in self.jobs:          # converted before: at once
                    show_url(self.server.url(temp_package(p, log=lambda m: None)))
                    shown += 1
                elif p not in self.jobs:
                    self.jobs[p] = dict(state="waiting", phase="", t0=None)
                    self.work.put(p)
            elif os.path.exists(p):
                self._say(f"Cannot show {os.path.basename(p)} (not a picture or package)")
            if shown >= 8:
                break
        if shown:
            self._say(f"Sent {shown} to Chrome / Edge - it opens in its own window.  Keep this window open while you look "
                      "(it serves the picture).")
        self._activity()
        self.browser.refresh_badges()
        self.root.deiconify()

    def _ready(self, p):
        """what the browser gets for p (a package folder or a file it can show), or None while it still has to be converted"""
        p = os.path.abspath(p)
        if os.path.isdir(p) or p.lower().endswith(DIRECT):
            return p
        if p.lower().endswith(CONVERT) and is_converted(p) and p not in self.jobs:
            return temp_package(p, log=lambda m: None)
        return None

    def open_pair(self, paths):
        """View linked: the two pictures side by side in one window, turning and zooming together"""
        a, b = paths
        for p in (a, b):
            if self._ready(p) is None and p not in self.jobs:
                self.jobs[p] = dict(state="waiting", phase="", t0=None)
                self.work.put(p)
        self.pairs.append([a, b])
        self._pairs_check()
        self._activity()
        self.browser.refresh_badges()

    def _pairs_check(self):
        for pair in list(self.pairs):
            ra, rb = self._ready(pair[0]), self._ready(pair[1])
            if ra and rb:
                self.pairs.remove(pair)
                show_url(self.server.pair_url(ra, rb))
                self._say(f"Sent {os.path.basename(pair[0])} | {os.path.basename(pair[1])} side by side to Chrome / Edge.  "
                          "Keep this window open while you look (it serves the pictures).")

    def _in_pair(self, p):
        return any(p in pair for pair in self.pairs)

    def _worker(self):
        while True:
            p = self.work.get()
            self.events.put(("phase", p, "reading the file"))

            def log(m, p=p):             # convert() reports "p: WxH, ..." once the picture is read
                if m.strip().startswith("p: "):
                    self.events.put(("phase", p, "encoding"))
            try:
                pkg = temp_package(p, log=log)
                self.events.put(("show", pkg, p))
            except Exception as e:  # noqa: BLE001
                self.events.put(("error", f"{os.path.basename(p)}: {e}", p))

    # ---------------------------------------------------------------- what is going on
    def _badge(self, p):
        if not p.lower().endswith(CONVERT):
            return None
        j = self.jobs.get(p)
        if j and j["state"] == "converting":
            return ("converting now…", "#4aa3ff")
        if j:
            return ("waiting to be converted", "#4aa3ff")
        if is_converted(p):
            return ("converted - opens at once", "#5cb85c")
        return ("will be converted first (temporary)", "#e0a030")

    def _activity(self):
        if not self.jobs:
            self.bar.pack_forget()
            self.bar.stop()
            self.activity.configure(text="")
            return
        run = [(p, j) for p, j in self.jobs.items() if j["state"] == "converting"]
        wait = sum(1 for j in self.jobs.values() if j["state"] == "waiting")
        if run:
            p, j = run[0]
            secs = int(time.time() - j["t0"])
            text = f"Converting {os.path.basename(p)} ({j['phase']}, {secs // 60}:{secs % 60:02d})"
        else:
            text = "Starting conversion"
        if wait:
            text += f"  ·  {wait} more waiting"
        text += "  -  opens in Chrome / Edge when ready"
        self.activity.configure(text=text)
        if not self.bar.winfo_ismapped():
            self.bar.pack(side="left", padx=(0, 10), before=self.activity)
            self.bar.start(15)

    # ---------------------------------------------------------------- menu
    def how(self):
        messagebox.showinfo("How this works", (
            "This window is a picture browser.  Double-click a picture, a panorama or a package folder (or drop it here): "
            "it opens in its own Chrome / Edge window, which shows it in HDR.\n\n"
            "- .hdr, .jpg, .png, .webp, .avif and packages (folders with pano.json) open at once.\n"
            "- .exr and .tif files cannot be shown directly: they are converted first into a temporary package, one after "
            "the other.  That takes a while for big panoramas.  The line at the bottom shows what is being converted; the "
            "thumbnails say \"will be converted first\", \"converting now\" or \"converted - opens at once\".\n\n"
            "The temporary packages are kept for 14 days so that a file opens at once the next time (at most 3 GB; "
            "File -> Delete temporary files empties them).  Your own files are never changed.\n\n"
            "View linked: select two pictures (Ctrl+click) and click View linked - they open side by side in one window and "
            "turn, zoom and change exposure together (good for comparing two versions).\n\n"
            "Filter: the field above the pictures keeps only matching names - * and ? like in Explorer (*_hdr.hdr), "
            "without them: names containing the text.  Options -> View: big pictures or a list (click a heading to sort).\n\n"
            "Keep this window open while you look at pictures: it serves them to the browser."), parent=self.root)

    def clear_temp(self):
        if self.jobs:
            messagebox.showinfo("HDR Pano Viewer", "Please wait until the conversions are done.", parent=self.root)
            return
        mb = temp_size() / 1e6
        if messagebox.askyesno("HDR Pano Viewer", f"Delete the temporary packages ({mb:.0f} MB)?\n\n.exr / .tif files are "
                               "then converted again the next time you open them.", parent=self.root):
            prune_temp(everything=True)
            self._say(f"Temporary files deleted ({mb:.0f} MB).")
            self.browser.refresh_badges()

    def _poll(self):
        try:
            while True:
                ev = self.events.get_nowait()
                if ev[0] == "open":
                    self.open(ev[1])
                    self.root.lift()
                elif ev[0] == "phase":
                    j = self.jobs.get(ev[1])
                    if j:
                        if j["state"] == "waiting":
                            j.update(state="converting", t0=time.time())
                        j["phase"] = ev[2]
                        self.browser.refresh_badges()
                elif ev[0] == "show":
                    self.jobs.pop(ev[2], None)
                    if self._in_pair(ev[2]):                 # part of a linked view: opens when both are ready
                        self._say(f"{os.path.basename(ev[2])} is converted.")
                        self._pairs_check()
                    else:
                        show_url(self.server.url(ev[1]))
                        self._say(f"{os.path.basename(ev[2])} is converted and was sent to Chrome / Edge - it opens in its own window.")
                    self.browser.refresh_badges()
                elif ev[0] == "error":
                    self.jobs.pop(ev[2], None)
                    self.pairs = [x for x in self.pairs if ev[2] not in x]
                    self._say("Error: " + ev[1])
                    self.browser.refresh_badges()
                    messagebox.showerror("HDR Pano Viewer", ev[1], parent=self.root)
        except queue.Empty:
            pass
        self.tick = getattr(self, "tick", 0) + 1
        if self.jobs and self.tick % 5 == 0:
            self._activity()
        elif not self.jobs and self.bar.winfo_ismapped():
            self._activity()
        self.root.after(100, self._poll)


def selftest(pic):
    """--selftest PICTURE: the built program checks itself without a browser (log: HDRPano-View-selftest.log in the temp
    folder). Serves viewer.html and the picture, turns it into a temporary package and serves that, opens the window."""
    log_path = os.path.join(tempfile.gettempdir(), "HDRPano-View-selftest.log")
    with open(log_path, "w", encoding="utf-8") as log:
        def say(m):
            log.write(m + "\n")
            log.flush()
        try:
            srv = Server(lambda paths: None)
            srv.start()

            def get(url):
                with urllib.request.urlopen(url, timeout=30) as r:
                    return r.read()
            base = f"http://127.0.0.1:{srv.port}"
            page = get(base + "/viewer.html")
            assert b"WebGPU" in page, "viewer.html not served"
            src = urllib.parse.unquote(srv.url(os.path.abspath(pic)).split("src=", 1)[1])
            assert len(get(base + src)) == os.path.getsize(pic), "picture not served whole"
            say(f"served viewer.html ({len(page)} bytes) and {os.path.basename(pic)}")
            pkg = temp_package(os.path.abspath(pic), log=say)
            src = urllib.parse.unquote(srv.url(pkg).split("src=", 1)[1])
            meta = json.loads(get(base + src))
            assert get(base + src.replace("pano.json", meta["base"])), "package not served"
            say(f"temporary package {meta['width']}x{meta['height']} served")
            try:
                get(base + "/o/x/../../viewer_app.py")
                raise AssertionError("path outside the served files was answered")
            except urllib.error.HTTPError:
                pass
            root = TkinterDnD.Tk()
            App(root)
            root.update()
            root.destroy()
            say("window OK")
            srv.stop()
            say("SELFTEST PASSED")
            return 0
        except Exception:  # noqa: BLE001
            import traceback
            say(traceback.format_exc())
            say("SELFTEST FAILED")
            return 1


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--selftest":
        sys.exit(selftest(sys.argv[2]))
    files = [a for a in sys.argv[1:] if not a.startswith("--")]
    if files and hand_over([os.path.abspath(f) for f in files]):
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        pass
    root = TkinterDnD.Tk()
    app = App(root)
    try:                                             # the exe's start picture (pyinstaller --splash) goes away
        import pyi_splash
        pyi_splash.close()
    except ImportError:
        pass
    if files:
        root.after(200, lambda: app.open(files))
    root.mainloop()
    # The window is closed and the settings are saved (App.close).  End now: a thumbnail still being made, a conversion
    # or the little web server must not keep the process alive in the background.
    os._exit(0)


if __name__ == "__main__":
    main()
