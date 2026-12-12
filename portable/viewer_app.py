"""HDR Pano Viewer - the local viewer app (HDRPano-View.exe): look at pictures, panoramas and packages, convert nothing.

    HDRPano-View.exe                 window with the quick preview (thumbnails), File -> Open, drag & drop
    HDRPano-View.exe FILE [FILE ...] show the files (also: drop them onto the exe icon, or Windows "Open with -> another app")

Shown in Chrome / Edge (app window; WebGPU + HDR) through a small server on 127.0.0.1 that ends with the window.
.hdr / .pic / .jpg / .png / .webp / .avif and packages (a folder with pano.json) are shown directly;
.exr / .tif are first turned into a temporary package (in %TEMP%\\HDRPano-View, reused while the file is unchanged).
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

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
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
def temp_package(path, log):
    st = os.stat(path)
    key = hashlib.sha1(f"{os.path.abspath(path).lower()}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:16]
    dst = os.path.join(TEMP_PKGS, key)
    if os.path.isfile(os.path.join(dst, "pano.json")):
        return dst
    work = os.path.join(TEMP_PKGS, key + ".work")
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
class App:
    def __init__(self, root):
        self.root = root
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
        fm.add_command(label="Exit", command=self.close)
        mb.add_cascade(label="File", menu=fm)
        root.configure(menu=mb)
        root.bind("<Control-o>", lambda _e: self.open_dialog())

        top = ttk.Frame(root, padding=(10, 8, 10, 0))
        top.pack(fill="x")
        ttk.Label(top, text="Double-click a picture to view it  ·  or drop pictures / package folders anywhere into this window",
                  foreground="#555").pack(side="left")
        ttk.Button(top, text="Open file…", command=self.open_dialog).pack(side="right")

        self.browser = quickbrowse.ThumbBrowser(root, on_open=self.open, start_dir=self.settings.get("dir"), open_text="View")
        self.browser.pack(fill="both", expand=True, padx=10, pady=8)
        self.status = ttk.Label(root, text="", padding=(10, 0, 10, 6), foreground="#555")
        self.status.pack(fill="x")
        self._say("Ready. The panorama opens in its own Chrome / Edge window.")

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
        try:
            os.makedirs(STATE_DIR, exist_ok=True)
            with open(SETTINGS, "w", encoding="utf-8") as f:
                json.dump(dict(dir=self.browser.dir, geometry=self.root.geometry()), f)
        except OSError:
            pass
        self.server.stop()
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
                self._say(f"Preparing {os.path.basename(p)} for the viewer…")
                threading.Thread(target=self._convert, args=(p,), daemon=True).start()
                shown += 1
            elif os.path.exists(p):
                self._say(f"Cannot show {os.path.basename(p)} (not a picture or package)")
            if shown >= 8:
                break
        if shown:
            self._say(f"Opened {shown} in the browser. Keep this window open while a picture is still loading.")
        self.root.deiconify()

    def _convert(self, p):
        try:
            pkg = temp_package(p, log=lambda m: None)
            self.events.put(("show", pkg, os.path.basename(p)))
        except Exception as e:  # noqa: BLE001
            self.events.put(("error", f"{os.path.basename(p)}: {e}"))

    def _poll(self):
        try:
            while True:
                ev = self.events.get_nowait()
                if ev[0] == "open":
                    self.open(ev[1])
                    self.root.lift()
                elif ev[0] == "show":
                    show_url(self.server.url(ev[1]))
                    self._say(f"Opened {ev[2]} in the browser.")
                elif ev[0] == "error":
                    self._say("Error: " + ev[1])
                    messagebox.showerror("HDR Pano Viewer", ev[1], parent=self.root)
        except queue.Empty:
            pass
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
    if files:
        root.after(200, lambda: app.open(files))
    root.mainloop()


if __name__ == "__main__":
    main()
