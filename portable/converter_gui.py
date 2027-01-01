"""HDR Pano Converter - portable drag & drop window around convert.py.

Drop .hdr / .exr files (or folders with them) into the window, or drop them onto the .exe icon.
Ordinary pictures (.jpg / .png / .tif / .webp) become LDR packages (no gain map).
Each file becomes a web package  <output>/<name>/{pano.json, base.webp, gain.webp, view.html}.

* view.html     self-contained viewer of that package: double-click it in the file explorer, no server needed.
* index.html    overview of all packages in the output folder (thumbnails + links to the view.html files).
* The list shows everything already converted in the output folder; select a row to preview it.
* Images that are not 2:1 get a 2:1 frame editor: move / scale the frame to decide what is cut off and,
  above all, where extra area is added to reach 2:1.
* "Preview in viewer" uses a small hidden server on 127.0.0.1 (random port, ends with the window).

Run from source:   .venv/Scripts/python portable/converter_gui.py [files...]
Self test:         converter_gui.py --selftest FILE [FILE ...]     (no window; log in %TEMP%)
Window check:      converter_gui.py --guicheck                     (opens and closes the window; for the build machines)
"""
import base64
import ctypes
import hashlib
import http.server
import json
import math
import os
import pathlib
import queue
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import webbrowser

FROZEN = getattr(sys, "frozen", False)
APP_DIR = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.abspath(__file__))
RES_DIR = getattr(sys, "_MEIPASS", None) or os.path.dirname(APP_DIR)       # where viewer.html lives
if not FROZEN:
    sys.path.insert(0, os.path.dirname(APP_DIR))                            # project root: convert.py
    sys.path.insert(0, APP_DIR)                                             # portable/: quickbrowse.py
elif sys.platform == "darwin":       # nothing may be written into an .app bundle: settings and results go to Documents
    APP_DIR = os.path.join(os.path.expanduser("~"), "Documents", "HDR Pano Converter")
    os.makedirs(APP_DIR, exist_ok=True)

import convert  # noqa: E402
import merge  # noqa: E402
import nadir  # noqa: E402,F401  (nadir / logo patch, used by convert.convert)
import overview  # noqa: E402  (overview page: groups + template)
import cv2  # noqa: E402
import numpy as np  # noqa: E402
import tkinter as tk  # noqa: E402
from PIL import Image, ImageTk  # noqa: E402
from tkinter import filedialog, messagebox, ttk  # noqa: E402
from tkinter.scrolledtext import ScrolledText  # noqa: E402
from tkinterdnd2 import DND_FILES, TkinterDnD  # noqa: E402

EXTS = (".hdr", ".pic", ".exr") + convert.LDR_EXTS
SETTINGS = os.path.join(APP_DIR, "HDRPano-Converter-settings.json")
BRACKET_EXTS = (".jpg", ".jpeg", ".tif", ".tiff", ".png")
WIDTHS = ["original", "10000", "8192", "6000", "4096", "2048"]
def default_workers():
    """Conversions that run at the same time: one WebP encode uses a single core, so more help a lot on a big CPU
    (each running conversion needs roughly 3-4 GB for a 10000 px panorama)."""
    return max(1, min(3, (os.cpu_count() or 4) // 8))


FILL_V = {"Fade to average (pole)": "fade", "Edge color (smear)": "edge", "Mirror": "mirror", "Black": "black"}
FILL_H = {"Edge color (smear)": "edge", "Mirror": "mirror", "Black": "black"}


# ------------------------------------------------------------------ packages on disk
def scan_packages(out):
    res = []
    if os.path.isdir(out):
        for n in sorted(os.listdir(out), key=str.lower):
            d = os.path.join(out, n)
            if os.path.isfile(os.path.join(d, "pano.json")) and os.path.isfile(os.path.join(d, "base.webp")):
                res.append(d)
    return res


def read_meta(pkg):
    with open(os.path.join(pkg, "pano.json"), encoding="utf-8") as f:
        return json.load(f)


def type_label(m):
    """Short text for the picture type of a package (pano.json fields projection / hfov / vfov)."""
    k = m.get("projection", "spherical")
    if k == "flat":
        return "Flat"
    if k == "angular":
        return "Light probe (angular map)"
    if k == "mirror":
        return "Light probe (mirror ball)"
    h = m.get("hfov") or 360
    if k == "cylindrical":
        return f"Cylinder {h:g}°"
    v = m.get("vfov") or 180
    return "Sphere 360°×180°" if h >= 359.99 and v >= 179.99 else f"Sphere {h:g}°×{v:g}°"


KEEP = object()            # "leave this property of the package as it is" (apply_meta)
FOV_MIN, FOV_MAX, PITCH_MAX = 15.0, 120.0, 88.8      # the limits of viewer.html
FOV_MAX_PERSP = 170.0                                 # ... with Panini / Piranesi
PERSPECTIVES = ("piranesi", "panini", "fisheye", "planet")
FOV_MAX_WIDE = {"fisheye": 270.0, "planet": 330.0}    # the viewer's fisheye / little planet


def persp_part(data):
    """The optional perspective part of a start view (viewer: perspective, strength, shift, Piranesi middle / soft)."""
    out = {}
    def num(k):
        try:
            x = float(data[k])
        except (KeyError, TypeError, ValueError):
            return None
        return round(min(1.0, max(0.0, x)), 3) if x == x else None
    p = data.get("persp")
    if p in PERSPECTIVES:
        out["persp"] = p
        if num("strength") is not None:
            out["strength"] = num("strength")
        if p == "piranesi":
            for k in ("middle", "soft"):
                if num(k) is not None:
                    out[k] = num(k)
    if num("shift"):
        out["shift"] = num("shift")
    return out


def default_fov(m):
    """The field of view viewer.html starts with when a package has no stored start view (not for flat pictures)."""
    W, H = m.get("width") or 2, m.get("height") or 1
    hs = min(360.0, max(5.0, float(m.get("hfov") or 360.0)))
    if m.get("projection", "spherical") == "cylindrical":
        cover = math.degrees(2 * math.atan((H / W) * math.radians(hs) / 2))
    else:
        cover = min(180.0, max(5.0, float(m.get("vfov") or (m["hfov"] * H / W if m.get("hfov") else 180.0))))
    return min(FOV_MAX, max(FOV_MIN, min(90.0, cover)))


def view_values(m):
    """(yaw, tilt, fov) in degrees that the viewer starts with; None for flat pictures (their view is zoom / centre)."""
    if m.get("projection", "spherical") == "flat":
        return None
    v = m.get("view")
    if isinstance(v, dict) and "yaw" in v:
        try:
            return float(v["yaw"]), float(v.get("pitch") or 0), float(v.get("fov") or default_fov(m))
        except (TypeError, ValueError):
            pass
    return 0.0, 0.0, default_fov(m)


def fmt_deg(x):
    return f"{round(x, 1):g}"


def parse_view_field(text, what, lo=None, hi=None):
    """'' -> None (leave as it is), else a float (checked against lo..hi)."""
    t = (text or "").strip().replace(",", ".")
    if not t:
        return None
    try:
        v = float(t)
    except ValueError:
        raise ValueError(f"{what}: '{text.strip()}' is not a number") from None
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        raise ValueError(f"{what} must be between {lo:g} and {hi:g}")
    return v


def groups_of(m):
    g = m.get("groups")
    return [str(x).strip() for x in g if str(x).strip()] if isinstance(g, list) else []


def group_states(selected, all_names):
    """The group list of a selection: {key: (name, state)}, state 1 = the group is in EVERY selected picture, 0 = in none,
    2 = in some. `selected` = the group lists of the selected pictures, `all_names` = every group that exists anywhere
    (so a name that no picture uses any more is simply not listed)."""
    names = {}
    for g in [n for lst in selected for n in lst] + list(all_names):
        names.setdefault(g.lower(), g)
    out = {}
    for key, name in names.items():
        c = sum(1 for lst in selected if any(x.lower() == key for x in lst))
        out[key] = (name, 1 if selected and c == len(selected) else 0 if c == 0 else 2)
    return out


def edit_groups(current, add, remove):
    """Groups of one picture after adding / removing names (case ignored, no duplicates, order kept)."""
    low = {r.lower() for r in remove}
    out = [g for g in current if g.lower() not in low]
    have = {g.lower() for g in out}
    for a in add:
        if a.lower() not in have:
            out.append(a)
            have.add(a.lower())
    return out


def expand_title(template, name):
    """Title text for one package: {name} = folder name, {nr} = the first number in the folder name (DSC_4093_... -> 4093)."""
    m = re.search(r"\d+", name)
    return template.replace("{name}", name).replace("{nr}", m.group(0) if m else "")


def _natural(text):
    return [int(t) if i % 2 else t for i, t in enumerate(re.split(r"(\d+)", text.lower()))]


def sort_key(col, text):
    """Sort key of a list cell: numbers for yaw / tilt / FOV (empty and '–' last), natural order (DSC_9 < DSC_10) for the rest."""
    if col in ("yaw", "tilt", "fov"):
        try:
            return (0, float(text))
        except ValueError:
            return (1, 0.0)
    return (0, _natural(text))


def row_matches(filters, cells):
    """Live search: every non-empty filter text must be part of the cell text of its column (upper / lower case ignored)."""
    return all(t.strip().lower() in cells.get(c, "").lower() for c, t in filters.items() if t.strip())


def list_thumb(pkg, width):
    """Small picture of a package for the list: PIL RGBA image of exactly width x width/2 (picture fitted, transparent rest).
    The 480 px JPEG behind it is cached in <output>/.thumbcache and redone when base.webp is newer."""
    cache = os.path.join(os.path.dirname(os.path.abspath(pkg)), ".thumbcache", os.path.basename(os.path.abspath(pkg)) + ".jpg")
    overview.make_thumb(pkg, cache, 480)
    with Image.open(cache) as im:
        im = im.convert("RGBA")
    h = max(1, width // 2)
    im.thumbnail((width, h), Image.LANCZOS)
    canvas = Image.new("RGBA", (width, h), (0, 0, 0, 0))
    canvas.paste(im, ((width - im.width) // 2, (h - im.height) // 2))
    return canvas


TURN = dict(autoRotate=-3)                  # deg/s, negative = to the right; until the visitor takes over


def can_turn(m):
    """All around the horizon: only such pictures can turn."""
    return m.get("projection", "spherical") != "flat" and (m.get("hfov") or 360) >= 359.99


def turns(m):
    return bool(m.get("autoRotate")) and can_turn(m)


def apply_meta(pkg, proj=KEEP, hfov=KEEP, vfov=KEEP, ev=KEEP, view=None, groups=KEEP, title=KEEP, date=KEEP, turn=KEEP):
    """Change a converted package (pano.json only, no re-encoding): picture type, start exposure, start view, groups, title, date.
    Everything not given stays as it is. `view` = dict with any of yaw / pitch / fov (degrees; flat pictures ignore it),
    `groups` = the new list of groups. A stored start view is dropped when the type changes (its numbers would mean
    something else). `turn` = the panorama turns slowly until the visitor takes over. Returns True if a start view was dropped."""
    m = read_meta(pkg)
    dropped = False
    if proj is not KEEP:
        kind, hf, vf = convert.normalize_projection(proj, hfov, vfov, m["width"], m["height"])
        if m.get("cube") and not (kind == "spherical" and hf >= 359.99 and vf >= 179.99):
            raise ValueError("this package is a cube map (a full 360x180 sphere) - convert the picture again to give it another type")
        old = m.get("projection", "spherical")
        m["projection"] = kind
        m.pop("hfov", None)
        m.pop("vfov", None)
        if kind not in convert.NO_ANGLES:
            m["hfov"] = hf
        if kind == "spherical":
            m["vfov"] = vf
        if kind != old and m.get("view") is not None:
            m.pop("view")
            dropped = True
    if ev is not KEEP:
        m["viewExposure"] = ev
    cur = view_values(m)
    if view and cur is not None:
        c = dict(zip(("yaw", "pitch", "fov"), cur))
        c.update({k: v for k, v in view.items() if v is not None})
        pp = persp_part(m.get("view") or {})            # a perspective saved from the viewer stays
        fmax = FOV_MAX_WIDE.get(pp.get("persp"), FOV_MAX_PERSP if pp.get("persp") else FOV_MAX)
        m["view"] = dict(yaw=round(((c["yaw"] + 180) % 360) - 180, 2), pitch=round(max(-PITCH_MAX, min(PITCH_MAX, c["pitch"])), 2),
                         fov=round(max(FOV_MIN, min(fmax, c["fov"])), 2), **pp)
    if groups is not KEEP:
        if groups:
            m["groups"] = list(groups)
        else:
            m.pop("groups", None)
    if title is not KEEP:                      # empty title = the folder name
        m["title"] = str(title).strip() or os.path.basename(os.path.abspath(pkg))
    if date is not KEEP:                       # free text for the overview page, e.g. "May 2012"; empty = remove
        if str(date).strip():
            m["date"] = str(date).strip()
        else:
            m.pop("date", None)
    if turn is not KEEP:
        if not turn:
            for k in ("autoRotate", "autoRotateInactivityDelay"):
                m.pop(k, None)
        elif can_turn(m) and not m.get("autoRotate"):       # a speed somebody wrote into the file stays
            m.update(TURN)
    with open(os.path.join(pkg, "pano.json"), "w", encoding="utf-8") as f:
        json.dump(m, f, indent=2, ensure_ascii=False)
    if os.path.exists(os.path.join(pkg, "view.html")):
        make_view_html(pkg)
    return dropped


def describe(pkg, seconds=None):
    m = read_meta(pkg)
    mb = (m["sizes"]["base"] + m["sizes"].get("gain", 0)) / 1e6
    st = m.get("stats") or {}
    ev = m.get("viewExposure")
    v = m.get("view")
    view = ""
    if isinstance(v, dict) and "yaw" in v:
        view = f" · view {v['yaw']:g}°/{v['pitch']:g}°/{v['fov']:g}°"
        if v.get("persp"):
            view += f" {v['persp'].capitalize()} {v.get('strength', 1):g}"
        if v.get("shift"):
            view += f" shift {round(100 * v['shift'])} %"
    elif isinstance(v, dict) and "zoom" in v:
        view = f" · view zoom {v['zoom']:g}"
    quality = (f"error {st.get('errMeanStops', 0):.3f}/{st.get('errP99Stops', 0):.3f} stops" if m.get("gain")
               else "LDR (no gain map)")
    s = (f"{m['width']}x{m['height']} · {type_label(m)} · {mb:.1f} MB · {quality}"
         f" · start EV {'auto' if ev is None else f'{ev:g}'}{view}{' · turns' if turns(m) else ''}")
    return s + (f" · {seconds:.0f} s" if seconds is not None else "")


def viewer_tag():
    """Short fingerprint of the bundled viewer.html - view.html files remember which viewer they contain."""
    with open(os.path.join(RES_DIR, "viewer.html"), "rb") as f:
        return "viewer-" + hashlib.sha1(f.read()).hexdigest()[:10]


def make_view_html(pkg):
    """Self-contained view.html: viewer + the package as data: URLs (opens from file:// without a server)."""
    with open(os.path.join(RES_DIR, "viewer.html"), encoding="utf-8") as f:
        v = f.read()
    marker, head_end = '<script type="module">', "</head>"
    if marker not in v or head_end not in v:
        raise RuntimeError("viewer.html has an unexpected structure")

    def data_url(name):
        with open(os.path.join(pkg, name), "rb") as f:
            return "data:image/webp;base64," + base64.b64encode(f.read()).decode("ascii")

    meta = read_meta(pkg)
    payload = json.dumps(dict(meta=meta, base=data_url(meta.get("base") or "base.webp"),
                              gain=data_url(meta["gain"]) if meta.get("gain") else None),
                         ensure_ascii=False).replace("</", "<\\/")
    v = v.replace("<!doctype html>", "<!doctype html>\n<!-- " + viewer_tag() + " -->", 1)
    v = v.replace(head_end, "<script>document.documentElement.classList.add('loading-src');</script>\n" + head_end, 1)
    v = v.replace(marker, "<script>window.__PANO__ = " + payload + ";</script>\n" + marker, 1)
    path = os.path.join(pkg, "view.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(v)
    return path


def view_html_current(pkg):
    p = os.path.join(pkg, "view.html")
    if not (os.path.exists(p) and os.path.getmtime(p) >= os.path.getmtime(os.path.join(pkg, "pano.json"))):
        return False
    with open(p, "rb") as f:                                   # made with the viewer that is bundled now?
        return ("<!-- " + viewer_tag() + " -->").encode() in f.read(200)


OVERVIEW_TEMPLATE = ""      # path of the overview page template ("" = the simple built-in page); set from the settings


_OVERVIEW_LOCK = threading.Lock()


def write_overview(out, template=None):
    """index.html in the output folder: thumbnails + links to every package's view.html, grouped by the packages' groups,
    made from the template (overview.py). Raises ValueError for an unusable template."""
    for d in scan_packages(out):
        try:
            if not view_html_current(d):
                make_view_html(d)
        except Exception:  # noqa: BLE001
            continue
    tpl = OVERVIEW_TEMPLATE if template is None else template
    if tpl and not os.path.isfile(tpl):
        raise ValueError(f"the overview template does not exist: {tpl}")
    with _OVERVIEW_LOCK:                                       # moves and conversions may ask for it at the same time
        return overview.build(out, template=tpl or None)


# ------------------------------------------------------------------ deleting a package (Recycle Bin)
PACKAGE_FILES = {"pano.json", "base.webp", "gain.webp", "reference.hdr", "view.html"}


def package_info(pkg, out):
    """Safety check before deleting. Returns (problem_or_None, n_files, total_bytes, unexpected_names).

    Only a real folder that lies DIRECTLY inside the output folder and contains a pano.json qualifies."""
    pkg_abs, out_abs = os.path.abspath(pkg), os.path.abspath(out)
    if os.path.normcase(os.path.dirname(pkg_abs)) != os.path.normcase(out_abs):
        return "the folder is not directly inside the output folder", 0, 0, []
    if os.path.islink(pkg_abs) or not os.path.isdir(pkg_abs):
        return "it is not a plain folder", 0, 0, []
    if not os.path.isfile(os.path.join(pkg_abs, "pano.json")):
        return "it contains no pano.json (not a converter package)", 0, 0, []
    n = size = 0
    extra = []
    for root, dirs, files in os.walk(pkg_abs):
        for d in dirs:
            if os.path.islink(os.path.join(root, d)):
                return "it contains a link / junction", 0, 0, []
        for f in files:
            fp = os.path.join(root, f)
            n += 1
            size += os.path.getsize(fp)
            rel = os.path.relpath(fp, pkg_abs)
            if rel not in PACKAGE_FILES and not (rel.startswith("pano_") and rel.endswith(".json")):
                extra.append(rel)
    return None, n, size, extra


def move_to_recycle_bin(path):
    """Move a file or folder to the Recycle Bin / Trash (undoable). True on success."""
    if sys.platform != "win32":
        try:
            from send2trash import send2trash                     # pip package, works on macOS and Linux
            send2trash(os.path.abspath(path))
            return True
        except Exception:  # noqa: BLE001
            return False
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
    op = SHFILEOPSTRUCTW(None, FO_DELETE, os.path.abspath(path) + "\0", None,
                         FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT, False, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not op.fAnyOperationsAborted


def open_path(path):
    """Open a folder or file with the system's default program (Explorer / Finder / xdg-open)."""
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


# ------------------------------------------------------------------ preview server
class PreviewServer:
    """Serves viewer.html and the converted packages on 127.0.0.1 (random port)."""

    def __init__(self, on_saved=None):
        self.packages = {}      # token -> package folder
        self.secrets = {}       # token -> secret that the viewer must send to save (X-Save-Token)
        self.on_saved = on_saved
        self.lock = threading.Lock()
        self.httpd = None
        self.port = None

    @staticmethod
    def _num(v, lo, hi):
        v = float(v)
        if not (lo <= v <= hi) or v != v:
            raise ValueError("value out of range")
        return round(v, 2)

    def save_view(self, pkg, data):
        """Write the start view (yaw / tilt / fov in degrees, optional perspective / shift) and start exposure into pano.json."""
        ev = self._num(data["viewExposure"], -20, 20)
        with self.lock:
            m = read_meta(pkg)
            if m.get("projection") == "flat":
                view = dict(zoom=self._num(data["zoom"], 0.05, 64), cx=self._num(data["cx"], 0, 1), cy=self._num(data["cy"], 0, 1))
            else:
                pp = persp_part(data)
                view = dict(yaw=self._num(data["yaw"], -360, 360), pitch=self._num(data["pitch"], -90, 90),
                            fov=self._num(data["fov"], 15, FOV_MAX_WIDE.get(pp.get("persp"), FOV_MAX_PERSP if pp.get("persp") else FOV_MAX)), **pp)
            m["view"] = view
            m["viewExposure"] = ev
            with open(os.path.join(pkg, "pano.json"), "w", encoding="utf-8") as f:
                json.dump(m, f, indent=2)
            if os.path.exists(os.path.join(pkg, "view.html")):
                make_view_html(pkg)
        if self.on_saved:
            self.on_saved(pkg)
        return view, ev

    def start(self):
        if self.httpd:
            return
        owner = self

        class Handler(http.server.SimpleHTTPRequestHandler):
            extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                              ".webp": "image/webp", ".json": "application/json",
                              ".hdr": "application/octet-stream", ".html": "text/html"}

            def translate_path(self, path):
                p = urllib.parse.unquote(urllib.parse.urlsplit(path).path)
                if p == "/viewer.html":
                    return os.path.join(RES_DIR, "viewer.html")
                parts = p.split("/")                       # ['', 'pkg', token, file]
                if len(parts) == 4 and parts[1] == "pkg" and parts[3] in ("pano.json", "base.webp", "gain.webp", "reference.hdr"):
                    root = owner.packages.get(parts[2])
                    if root:
                        return os.path.join(root, parts[3])
                return os.path.join(RES_DIR, "__not_found__")

            def list_directory(self, path):
                self.send_error(404)

            def _reply(self, code, obj):
                body = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                parts = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path).split("/")   # ['', 'pkg', token, 'save']
                if len(parts) != 4 or parts[1] != "pkg" or parts[3] != "save":
                    return self._reply(404, dict(ok=False))
                pkg, secret = owner.packages.get(parts[2]), owner.secrets.get(parts[2])
                if not pkg or not secret or not secrets.compare_digest(self.headers.get("X-Save-Token", ""), secret):
                    return self._reply(403, dict(ok=False, error="forbidden"))
                try:
                    n = int(self.headers.get("Content-Length", 0))
                    if not 0 < n <= 4096:
                        raise ValueError("bad length")
                    view, ev = owner.save_view(pkg, json.loads(self.rfile.read(n)))
                except (ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
                    return self._reply(400, dict(ok=False, error=str(e)))
                self._reply(200, dict(ok=True, view=view, viewExposure=ev))

            def end_headers(self):
                self.send_header("Cache-Control", "no-store")
                super().end_headers()

            def log_message(self, *a):
                pass

        self.httpd = serve_local(Handler, 47812)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, pkg_dir, with_ref):
        self.start()
        token = str(abs(hash(pkg_dir)))
        self.packages[token] = pkg_dir
        secret = self.secrets.setdefault(token, secrets.token_urlsafe(16))
        u = f"http://127.0.0.1:{self.port}/viewer.html?src=pkg/{token}/pano.json&save={secret}"
        return u + ("&ref" if with_ref else "")


# ------------------------------------------------------------------ small helpers
def parse_ev(text):
    t = (text or "").strip().replace(",", ".")
    if not t or t.lower() == "auto":
        return None                      # automatic
    v = float(t)
    if not -20 <= v <= 20:
        raise ValueError("EV must be between -20 and +20")
    return round(v, 2)


def expand_inputs(paths):
    """Files and folders -> list of image files; second list = ignored names."""
    files, ignored = [], []
    for p in paths:
        if os.path.isdir(p):
            for n in sorted(os.listdir(p)):
                fp = os.path.join(p, n)
                (files if os.path.isfile(fp) and n.lower().endswith(EXTS) else ignored).append(fp)
        elif os.path.isfile(p) and p.lower().endswith(EXTS):
            files.append(p)
        else:
            ignored.append(p)
    return files, ignored


def is_2to1(w, h):
    return abs(w - 2 * h) <= 2


def enclosing_frame(W, H, anchor="bottom"):
    """Smallest 2:1 frame that contains the whole image (adds area, cuts nothing).
    Wide images (too low): anchor = 'bottom' (area is added below), 'top' (above) or 'center' (both).
    Tall images (too narrow): area is added left and right, centred."""
    if W >= 2 * H:
        w = float(W)
        h = w / 2
        y = {"bottom": 0.0, "top": float(H - h)}.get(anchor, (H - h) / 2)
        return dict(x=0.0, y=y, w=w)
    w = 2.0 * H
    return dict(x=(W - w) / 2, y=0.0, w=w)


def inside_frame(W, H):
    """Largest 2:1 frame inside the image (cuts, adds nothing), centred."""
    w = float(min(W, 2 * H))
    h = w / 2
    return dict(x=(W - w) / 2, y=(H - h) / 2, w=w)


def tone8(rgb, ev):
    """float linear RGB -> uint8 preview with the converter's own SDR tone map."""
    x = rgb * np.float32(2.0 ** ev)
    return (convert.srgb_enc(convert.shoulder(x, 1.0)) * 255 + 0.5).astype(np.uint8)


# ------------------------------------------------------------------ 2:1 frame editor
class FrameEditor(tk.Toplevel):
    """Move / scale a 2:1 frame over the picture. Parts of the frame outside the picture are ADDED,
    parts of the picture outside the frame are CUT."""

    PREVIEW_W = 1600

    def __init__(self, app, src, size, on_ok):
        super().__init__(app.root)
        self.src, self.W, self.H, self.on_ok = src, size[0], size[1], on_ok
        self.title(f"2:1 frame - {os.path.basename(src)}")
        self.geometry("1220x800")
        self.minsize(1000, 640)
        self.transient(app.root)
        self.f = enclosing_frame(self.W, self.H, "bottom")
        self.prev = None
        self.ps = 1.0
        self.ev = 0.0
        self.k, self.ox, self.oy = 1.0, 0.0, 0.0
        self.pil = None
        self.photo = None
        self.thumb = None
        self.mode = None
        self.events = queue.Queue()
        self.lock_x = tk.BooleanVar(value=self.W >= 2 * self.H)
        self._build()
        self.bind("<Key>", self._key)
        threading.Thread(target=self._load, daemon=True).start()
        self.after(100, self._poll)
        self.focus_set()

    # ---- layout
    def _build(self):
        top = ttk.Frame(self)
        top.pack(fill="x", padx=10, pady=(8, 2))
        self.info = ttk.Label(top, text="Loading preview…", justify="left")
        self.info.pack(side="left")
        self.canvas = tk.Canvas(self, bg="#1c1c1c", highlightthickness=0, cursor="fleur")
        self.canvas.pack(fill="both", expand=True, padx=10, pady=4)
        self.canvas.bind("<Configure>", lambda e: self._refit())
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<Motion>", self._hover)

        bot = ttk.Frame(self)
        bot.pack(fill="x", padx=10, pady=(0, 8))
        right = ttk.Frame(bot)
        right.pack(side="right", anchor="s", padx=(10, 0))
        ttk.Label(right, text="Result (2:1)").pack(anchor="w")
        self.result = tk.Label(right, bg="#111")
        self.result.pack()
        left = ttk.Frame(bot)
        left.pack(side="left", fill="x", expand=True, anchor="s")
        r1 = ttk.Frame(left)
        r1.pack(fill="x", pady=2)
        for text, anchor in (("Add at bottom", "bottom"), ("Add at top", "top"), ("Split top / bottom", "center")):
            ttk.Button(r1, text=text, command=lambda a=anchor: self._set(enclosing_frame(self.W, self.H, a))).pack(side="left", padx=(0, 6))
        ttk.Button(r1, text="Cut only (frame inside image)", command=lambda: self._set(inside_frame(self.W, self.H))).pack(side="left", padx=6)
        ttk.Checkbutton(r1, text="move up/down only", variable=self.lock_x).pack(side="left", padx=10)
        r2 = ttk.Frame(left)
        r2.pack(fill="x", pady=2)
        self.v_top = tk.StringVar(value="Fade to average (pole)")
        self.v_bot = tk.StringVar(value="Fade to average (pole)")
        self.v_sides = tk.StringVar(value="Edge color (smear)")
        for label, var, vals in (("Add at top:", self.v_top, list(FILL_V)), ("bottom:", self.v_bot, list(FILL_V)),
                                 ("left/right:", self.v_sides, list(FILL_H))):
            ttk.Label(r2, text=label).pack(side="left", padx=(8, 2))
            cb = ttk.Combobox(r2, textvariable=var, values=vals, width=20, state="readonly")
            cb.pack(side="left")
            cb.bind("<<ComboboxSelected>>", lambda e: self._update_result())
        r3 = ttk.Frame(left)
        r3.pack(fill="x", pady=2)
        self.v_x, self.v_y, self.v_w = tk.StringVar(), tk.StringVar(), tk.StringVar()
        for label, var in (("x", self.v_x), ("y", self.v_y), ("width", self.v_w)):
            ttk.Label(r3, text=label).pack(side="left", padx=(8, 2))
            e = ttk.Entry(r3, textvariable=var, width=7)
            e.pack(side="left")
            e.bind("<Return>", lambda ev: self._from_entries())
        ttk.Label(r3, text="pixels of the source (negative = outside) - drag, wheel, arrows also work",
                  foreground="#777").pack(side="left", padx=8)
        r4 = ttk.Frame(left)
        r4.pack(fill="x", pady=(8, 0))
        self.btn_ok = ttk.Button(r4, text="Convert with this frame", command=self._ok)
        self.btn_ok.pack(side="left")
        ttk.Button(r4, text="Cancel", command=self.destroy).pack(side="left", padx=6)

    # ---- loading
    def _load(self):
        try:
            img = convert.load_hdr_image(self.src)
            self.W, self.H = img.shape[1], img.shape[0]
            ps = min(1.0, self.PREVIEW_W / self.W)
            prev = cv2.resize(img, (max(2, round(self.W * ps)), max(2, round(self.H * ps))), interpolation=cv2.INTER_AREA) if ps < 1 else img
            del img
            self.events.put(("ready", prev, ps))
        except Exception as e:  # noqa: BLE001
            self.events.put(("error", str(e), None))

    def _poll(self):
        try:
            while True:
                kind, a, b = self.events.get_nowait()
                if kind == "error":
                    self.info.config(text=f"Could not load the image: {a}")
                else:
                    self.prev, self.ps = a, b
                    self.ev = convert.auto_ev(self.prev)
                    self.pil = Image.fromarray(tone8(self.prev, self.ev))
                    self.f = enclosing_frame(self.W, self.H, "bottom")
                    self.lock_x.set(self.W >= 2 * self.H)
                    self._refit()
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(100, self._poll)

    # ---- geometry
    def _frame_h(self):
        return self.f["w"] / 2

    def _refit(self):
        """Choose the canvas scale so that image and frame (plus margin) are fully visible."""
        cw, ch = max(self.canvas.winfo_width(), 50), max(self.canvas.winfo_height(), 50)
        x0, y0 = min(0, self.f["x"]), min(0, self.f["y"])
        x1, y1 = max(self.W, self.f["x"] + self.f["w"]), max(self.H, self.f["y"] + self._frame_h())
        bw, bh = (x1 - x0) * 1.08, (y1 - y0) * 1.08
        k = min(cw / bw, ch / bh)
        self.ox = (cw - (x1 - x0) * k) / 2 - x0 * k
        self.oy = (ch - (y1 - y0) * k) / 2 - y0 * k
        if self.pil is not None and abs(k - self.k) > 1e-9 or self.photo is None and self.pil is not None:
            self.k = k
            self.photo = ImageTk.PhotoImage(self.pil.resize((max(1, int(self.W * k)), max(1, int(self.H * k))), Image.BILINEAR))
        self.k = k
        self._draw()
        self._update_result()

    def _c(self, sx, sy):
        return self.ox + sx * self.k, self.oy + sy * self.k

    def _s(self, cx, cy):
        return (cx - self.ox) / self.k, (cy - self.oy) / self.k

    def _draw(self):
        c = self.canvas
        c.delete("all")
        if self.photo is None:
            return
        c.create_image(self.ox, self.oy, image=self.photo, anchor="nw")
        fx0, fy0 = self._c(self.f["x"], self.f["y"])
        fx1, fy1 = self._c(self.f["x"] + self.f["w"], self.f["y"] + self._frame_h())
        ix0, iy0 = self._c(0, 0)
        ix1, iy1 = self._c(self.W, self.H)
        # picture outside the frame = will be CUT (dimmed)
        for r in self._minus((ix0, iy0, ix1, iy1), (fx0, fy0, fx1, fy1)):
            c.create_rectangle(*r, fill="black", stipple="gray50", outline="")
        # frame outside the picture = will be ADDED (blue)
        for r in self._minus((fx0, fy0, fx1, fy1), (ix0, iy0, ix1, iy1)):
            c.create_rectangle(*r, fill="#2f6db5", stipple="gray50", outline="")
        c.create_rectangle(ix0, iy0, ix1, iy1, outline="#888", dash=(3, 3))
        c.create_rectangle(fx0, fy0, fx1, fy1, outline="#c9a227", width=2)
        for gx in (1 / 3, 2 / 3):
            c.create_line(fx0 + (fx1 - fx0) * gx, fy0, fx0 + (fx1 - fx0) * gx, fy1, fill="#c9a227", dash=(2, 6))
            c.create_line(fx0, fy0 + (fy1 - fy0) * gx, fx1, fy0 + (fy1 - fy0) * gx, fill="#c9a227", dash=(2, 6))
        for hx, hy in ((fx0, fy0), (fx1, fy0), (fx0, fy1), (fx1, fy1)):
            c.create_rectangle(hx - 6, hy - 6, hx + 6, hy + 6, fill="#c9a227", outline="#000")
        self._update_info()

    @staticmethod
    def _minus(outer, inner):
        """Up to four rectangles covering outer minus inner (both x0,y0,x1,y1)."""
        ox0, oy0, ox1, oy1 = outer
        ix0, iy0 = max(inner[0], ox0), max(inner[1], oy0)
        ix1, iy1 = min(inner[2], ox1), min(inner[3], oy1)
        if ix1 <= ix0 or iy1 <= iy0:
            return [outer]
        rects = [(ox0, oy0, ox1, iy0), (ox0, iy1, ox1, oy1), (ox0, iy0, ix0, iy1), (ix1, iy0, ox1, iy1)]
        return [r for r in rects if r[2] - r[0] > 0.5 and r[3] - r[1] > 0.5]

    def _final(self):
        w = int(round(self.f["w"] / 2)) * 2
        return dict(x=int(round(self.f["x"])), y=int(round(self.f["y"])), w=w, h=w // 2)

    def _update_info(self):
        fr = self._final()
        x, y, w, h = fr["x"], fr["y"], fr["w"], fr["h"]
        add = {"top": max(0, -y), "bottom": max(0, y + h - self.H), "left": max(0, -x), "right": max(0, x + w - self.W)}
        cut = {"top": max(0, y), "bottom": max(0, self.H - (y + h)), "left": max(0, x), "right": max(0, self.W - (x + w))}
        fmt = lambda d: ", ".join(f"{k} {v}" for k, v in d.items() if v) or "nothing"  # noqa: E731
        self.info.config(text=f"Source {self.W}×{self.H} ({self.W / self.H:.2f}:1)   ->   result {w}×{h} (2:1)\n"
                              f"adds: {fmt(add)}     cuts: {fmt(cut)}")
        for var, val in ((self.v_x, x), (self.v_y, y), (self.v_w, w)):
            var.set(str(val))
        overlap = x < self.W and x + w > 0 and y < self.H and y + h > 0
        self.btn_ok.config(state="normal" if overlap else "disabled")

    # ---- result thumbnail
    def _update_result(self):
        if self.prev is None:
            return
        try:
            fr = self._final()
            wp = max(4, int(round(fr["w"] * self.ps / 2)) * 2)
            out = convert.apply_frame(self.prev, dict(x=fr["x"] * self.ps, y=fr["y"] * self.ps, w=wp, h=wp // 2,
                                                       top=FILL_V[self.v_top.get()], bottom=FILL_V[self.v_bot.get()],
                                                       sides=FILL_H[self.v_sides.get()]))
            im = Image.fromarray(tone8(out, self.ev)).resize((340, 170), Image.BILINEAR)
            self.thumb = ImageTk.PhotoImage(im)
            self.result.config(image=self.thumb, text="")
        except Exception:  # noqa: BLE001
            self.result.config(image="", text="(frame does not overlap the image)")

    # ---- interaction
    def _hit(self, cx, cy):
        fx0, fy0 = self._c(self.f["x"], self.f["y"])
        fx1, fy1 = self._c(self.f["x"] + self.f["w"], self.f["y"] + self._frame_h())
        for name, (hx, hy) in {"nw": (fx0, fy0), "ne": (fx1, fy0), "sw": (fx0, fy1), "se": (fx1, fy1)}.items():
            if abs(cx - hx) <= 12 and abs(cy - hy) <= 12:
                return name
        if fx0 <= cx <= fx1 and fy0 <= cy <= fy1:
            return "move"
        return None

    def _hover(self, e):
        self.canvas.config(cursor={"nw": "size_nw_se", "se": "size_nw_se", "ne": "size_ne_sw", "sw": "size_ne_sw",
                                   "move": "fleur"}.get(self._hit(e.x, e.y), "arrow"))

    def _press(self, e):
        self.mode = self._hit(e.x, e.y)
        sx, sy = self._s(e.x, e.y)
        self.grab = (sx - self.f["x"], sy - self.f["y"])
        w, h = self.f["w"], self._frame_h()
        x, y = self.f["x"], self.f["y"]
        self.anchor = {"nw": (x + w, y + h), "ne": (x, y + h), "sw": (x + w, y), "se": (x, y)}.get(self.mode)

    def _drag(self, e):
        if not self.mode or self.prev is None:
            return
        sx, sy = self._s(e.x, e.y)
        if self.mode == "move":
            if not self.lock_x.get():
                self.f["x"] = sx - self.grab[0]
            self.f["y"] = sy - self.grab[1]
        else:
            ax, ay = self.anchor
            w = max(abs(sx - ax), 2 * abs(sy - ay), 100.0)
            w = min(w, 4.0 * max(self.W, 2 * self.H))
            h = w / 2
            self.f["w"] = w
            self.f["x"] = ax - w if sx < ax else ax
            self.f["y"] = ay - h if sy < ay else ay
        self._draw()

    def _release(self, _e):
        if self.mode:
            self.mode = None
            self._refit()

    def _wheel(self, e):
        if self.prev is None:
            return
        factor = 1.04 ** (e.delta / 120)
        cx, cy = self.f["x"] + self.f["w"] / 2, self.f["y"] + self._frame_h() / 2
        w = min(max(self.f["w"] * factor, 100.0), 4.0 * max(self.W, 2 * self.H))
        self.f.update(w=w, x=cx - w / 2, y=cy - w / 4)
        self._refit()

    def _key(self, e):
        if self.prev is None or isinstance(self.focus_get(), (ttk.Entry, tk.Entry, ttk.Combobox)):
            return
        step = 10 if (e.state & 0x1) else 1
        d = {"Left": (-step, 0), "Right": (step, 0), "Up": (0, -step), "Down": (0, step)}.get(e.keysym)
        if d and self.lock_x.get():
            d = (0, d[1])
        if d:
            self.f["x"] += d[0]
            self.f["y"] += d[1]
            self._refit()

    def _set(self, f):
        self.f = dict(f)
        self._refit()

    def _from_entries(self):
        try:
            w = max(100.0, float(self.v_w.get().replace(",", ".")))
            self.f.update(x=float(self.v_x.get().replace(",", ".")), y=float(self.v_y.get().replace(",", ".")), w=w)
            self._refit()
        except ValueError:
            self._update_info()

    def _ok(self):
        fr = self._final()
        fr.update(top=FILL_V[self.v_top.get()], bottom=FILL_V[self.v_bot.get()], sides=FILL_H[self.v_sides.get()])
        self.destroy()
        self.on_ok(fr)


# ------------------------------------------------------------------ the main window
def parse_nadir(size, rotation, level):
    """Validate the nadir patch fields (strings) -> (size deg, rotation deg, brightness)."""
    def num(t, default):
        t = (t or "").strip().replace(",", ".")
        return float(t) if t else default
    sz, rot, lv = num(size, nadir.DEFAULT_SIZE), num(rotation, 0.0), num(level, 1.0)
    if not 1 <= sz <= nadir.MAX_SIZE:
        raise ValueError(f"the size must be between 1 and {nadir.MAX_SIZE:g} degrees")
    if lv <= 0:
        raise ValueError("the brightness must be above 0")
    return sz, rot, lv


def nadir_option_row(parent, v_size, v_rot, v_level):
    """Size / rotation / brightness entry fields for the nadir patch (one row)."""
    fr = ttk.Frame(parent)
    for text, var, hint in (("Size", v_size, "°"), ("Rotation", v_rot, "°"), ("Brightness", v_level, "")):
        ttk.Label(fr, text=text).pack(side="left", padx=(0 if text == "Size" else 14, 0))
        ttk.Entry(fr, textvariable=var, width=6).pack(side="left", padx=(6, 0))
        if hint:
            ttk.Label(fr, text=hint).pack(side="left")
    return fr


NADIR_HELP = ("An ordinary flat picture (PNG / TIFF / PSD with transparency) as seen from above, e.g. a round logo. "
              "Size = degrees across its longer side (bigger = bigger logo); Rotation = degrees clockwise seen from above "
              "(0: the top of the picture points to where the viewer looks first); Brightness 1 = the white of the logo "
              "looks like white of the picture.")


class NadirDialog(tk.Toplevel):
    """Lay a nadir / logo patch over the selected, already converted pictures."""

    def __init__(self, app, count, on_ok):
        super().__init__(app.root)
        self.title("Add nadir patch")
        self.transient(app.root)
        self.resizable(False, False)
        self.v_file = tk.StringVar(value=app.v_nadir.get())
        self.v_level = tk.StringVar(value=app.v_nadir_level.get() or "1.0")
        self.v_size = tk.StringVar(value=app.v_nadir_size.get() or "40")
        self.v_rot = tk.StringVar(value=app.v_nadir_rot.get() or "0")
        f = ttk.Frame(self, padding=16)
        f.pack()
        ttk.Label(f, text=f"Patch for {count} picture(s)", style="Head.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Entry(f, textvariable=self.v_file, width=52).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Button(f, text="Choose…", command=lambda: DefaultsDialog._pick_nadir(self)).grid(row=1, column=2, padx=(6, 0), pady=(8, 0))
        self.v_nadir = self.v_file                                  # _pick_nadir writes to .v_nadir
        ttk.Label(f, text=NADIR_HELP, style="Hint.TLabel", wraplength=470, justify="left").grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(4, 0))
        nadir_option_row(f, self.v_size, self.v_rot, self.v_level).grid(row=3, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Label(f, text="The pictures are re-encoded; the first version of the changed files is kept in the sub folder "
                          "'before-nadir' of each package (More ▸ Remove nadir patch brings it back). "
                          "Pictures that are already online need to be uploaded again.",
                  style="Hint.TLabel", wraplength=470, justify="left").grid(row=4, column=0, columnspan=3, sticky="w", pady=(10, 0))
        bb = ttk.Frame(f)
        bb.grid(row=5, column=0, columnspan=3, sticky="e", pady=(12, 0))
        ttk.Button(bb, text="Cancel", command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(bb, text="Add patch", style="Primary.TButton", command=lambda: self._ok(on_ok)).pack(side="right")
        self.grab_set()

    def _ok(self, on_ok):
        fn = self.v_file.get().strip()
        try:
            size, rot, level = parse_nadir(self.v_size.get(), self.v_rot.get(), self.v_level.get())
            if not fn or not os.path.isfile(fn):
                raise ValueError("please choose an existing patch file (PNG / TIFF / PSD with transparency)")
        except ValueError as e:
            messagebox.showerror("Nadir patch", str(e), parent=self)
            return
        self.destroy()
        on_ok(fn, level, size, rot)


class DefaultsDialog(tk.Toplevel):
    """Rarely used basic settings for new images - kept out of the main window."""

    @staticmethod
    def _pick_nadir(app):
        p = filedialog.askopenfilename(title="Nadir / logo patch (PNG / TIFF / PSD with transparency)",
                                       filetypes=[("Pictures with transparency", "*.png *.psd *.tif *.tiff"), ("All files", "*.*")])
        if p:
            app.v_nadir.set(os.path.normpath(p))

    def __init__(self, app):
        super().__init__(app.root)
        self.title("Defaults for new images")
        self.transient(app.root)
        self.resizable(False, False)
        f = ttk.Frame(self, padding=16)
        f.pack()
        self.app = app
        self._t0 = app.v_template.get().strip()
        ttk.Label(f, text="Start exposure (EV)").grid(row=0, column=0, sticky="w", pady=5)
        ttk.Entry(f, textvariable=app.v_ev, width=8).grid(row=0, column=1, sticky="w", padx=10)
        ttk.Label(f, text="0 = scene values as they are, empty = automatic", style="Hint.TLabel").grid(row=0, column=2, sticky="w")
        ttk.Label(f, text="Maximum width (px)").grid(row=1, column=0, sticky="w", pady=5)
        ttk.Combobox(f, textvariable=app.v_width, values=WIDTHS, width=9).grid(row=1, column=1, sticky="w", padx=10)
        ttk.Label(f, text="larger images are scaled down", style="Hint.TLabel").grid(row=1, column=2, sticky="w")
        ttk.Checkbutton(f, text="Keep reference.hdr for the A/B preview (large file)", variable=app.v_ref).grid(
            row=2, column=0, columnspan=3, sticky="w", pady=5)
        ttk.Checkbutton(f, text="Store full 360° panoramas as a cube map (about 25 % smaller, also fits phones)",
                        variable=app.v_cube).grid(row=99, column=0, columnspan=3, sticky="w", pady=5)
        ttk.Checkbutton(f, text="New panoramas turn slowly at the start (until the visitor takes over)",
                        variable=app.v_turn_new).grid(row=100, column=0, columnspan=3, sticky="w", pady=5)
        wk = ttk.Frame(f)
        wk.grid(row=2, column=2, sticky="e")
        ttk.Label(wk, text="Parallel conversions").pack(side="left")
        ttk.Spinbox(wk, from_=1, to=6, textvariable=app.v_workers, width=3).pack(side="left", padx=6)
        nb = ttk.LabelFrame(f, text="Nadir / logo patch", padding=8)
        nb.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        nb.columnconfigure(0, weight=1)
        ttk.Entry(nb, textvariable=app.v_nadir, width=46).grid(row=0, column=0, sticky="ew")
        ttk.Button(nb, text="Choose…", command=lambda: self._pick_nadir(app)).grid(row=0, column=1, padx=(6, 0))
        ttk.Button(nb, text="None", command=lambda: app.v_nadir.set("")).grid(row=0, column=2, padx=(4, 0))
        ttk.Label(nb, text=NADIR_HELP + " Laid over every NEW picture you add.",
                  style="Hint.TLabel", wraplength=470, justify="left").grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        nadir_option_row(nb, app.v_nadir_size, app.v_nadir_rot, app.v_nadir_level).grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))
        tb = ttk.LabelFrame(f, text="Overview page (index.html)", padding=8)
        tb.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        tb.columnconfigure(0, weight=1)
        ttk.Entry(tb, textvariable=app.v_template, width=46).grid(row=0, column=0, sticky="ew")
        ttk.Button(tb, text="Choose…", command=self._pick_template).grid(row=0, column=1, padx=(6, 0))
        ttk.Button(tb, text="Standard", command=lambda: app.v_template.set("")).grid(row=0, column=2, padx=(4, 0))
        ttk.Label(tb, text="Template = an HTML file with {{CONTENT}} where the groups and thumbnails go. Empty = the simple built-in page. "
                  "Pictures are grouped by their Groups.", style="Hint.TLabel", wraplength=470, justify="left").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        ttk.Button(tb, text="Save the standard template as…", command=self._save_default_template).grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Button(f, text="OK", style="Primary.TButton", command=self._ok).grid(row=6, column=2, sticky="e", pady=(12, 0))
        self.bind("<Return>", lambda e: self._ok())
        self.grab_set()

    def _pick_template(self):
        fn = filedialog.askopenfilename(parent=self, title="Overview page template",
                                        filetypes=[("HTML template", "*.html *.htm"), ("All files", "*.*")])
        if fn:
            self.app.v_template.set(os.path.normpath(fn))

    def _save_default_template(self):
        fn = filedialog.asksaveasfilename(parent=self, title="Save the standard template", defaultextension=".html",
                                          initialfile="overview-template.html", filetypes=[("HTML template", "*.html")])
        if fn:
            with open(fn, "w", encoding="utf-8", newline="\n") as f:
                f.write(overview.DEFAULT_TEMPLATE)
            self.app.v_template.set(os.path.normpath(fn))
            messagebox.showinfo("Template", "Saved and selected. Edit it with any text editor; the README section "
                                "'Overview page' describes the placeholders.", parent=self)

    def _ok(self):
        t = self.app.v_template.get().strip()
        if t and not os.path.isfile(t):
            messagebox.showerror("Overview template", f"The file does not exist:\n{t}", parent=self)
            return
        changed = t != self._t0
        self.app._save_settings()
        self.destroy()
        if changed:
            self.app.rebuild_overview()


class MergeDialog(tk.Toplevel):
    """Merge a bracketed series (JPG / TIFF / PNG) into one HDR; the result goes into the main list."""
    STEPS = {"automatic (EXIF, else estimated)": None, "0.5 EV": 0.5, "0.7 EV (2/3 stop)": 2 / 3, "1 EV": 1.0, "1.5 EV": 1.5, "2 EV": 2.0, "3 EV": 3.0}

    def __init__(self, app, files=(), replace_iid=None):
        super().__init__(app.root)
        self.app = app
        self.replace_iid = replace_iid               # merge, then the result becomes the new picture of this package
        self.title("Merge brackets" if not replace_iid else "Merge brackets - new picture for a package")
        self.transient(app.root)
        self.geometry("600x660")
        self.minsize(560, 600)
        self.running = False
        self.result = None
        self.q = queue.Queue()
        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        f.columnconfigure(0, weight=1)
        f.rowconfigure(1, weight=1)
        self.v_batch = tk.BooleanVar(value=False)
        hd = ttk.Frame(f)
        hd.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.l_head = ttk.Label(hd, text="", style="Head.TLabel")
        self.l_head.pack(anchor="w")
        self.c_batch = ttk.Checkbutton(hd, text="Batch: several pictures", variable=self.v_batch, command=self._mode_changed)
        if not replace_iid:
            self.c_batch.pack(anchor="w", pady=(4, 0))
        self.lb = tk.Listbox(f, selectmode="extended", height=6, activestyle="none")
        self.lb.grid(row=1, column=0, sticky="nsew", pady=6)
        side = ttk.Frame(f)
        side.grid(row=1, column=1, sticky="n", padx=(8, 0), pady=6)
        ttk.Button(side, text="Add…", command=self.add_dialog).pack(fill="x")
        ttk.Button(side, text="Remove", command=self.remove).pack(fill="x", pady=(4, 0))
        ttk.Button(side, text="Clear", command=self.clear).pack(fill="x", pady=(4, 0))
        self.lb.drop_target_register(DND_FILES)
        self.lb.dnd_bind("<<Drop>>", lambda e: self.add(list(self.tk.splitlist(e.data))))
        self.l_count = ttk.Label(f, text="", style="Hint.TLabel")
        self.l_count.grid(row=2, column=0, columnspan=2, sticky="w")

        opt = ttk.LabelFrame(f, text="Options", padding=8)
        opt.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        opt.columnconfigure(1, weight=1)
        self.v_step = tk.StringVar(value="automatic (EXIF, else estimated)")
        ttk.Label(opt, text="Exposure step").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Combobox(opt, textvariable=self.v_step, values=list(self.STEPS), width=22, state="readonly").grid(row=0, column=1, sticky="w", padx=8)
        ttk.Label(opt, text="If you know it (e.g. a +-2 EV bracket) choose it: the highlights and colours get noticeably better.",
                  style="Hint.TLabel", wraplength=480, justify="left").grid(row=1, column=0, columnspan=2, sticky="w")
        self.v_align = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt, text="Align the images (handheld shots, moving clouds / leaves)", variable=self.v_align).grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.v_wb = tk.BooleanVar(value=False)
        ttk.Checkbutton(opt, text="Neutralise a colour cast (automatic white balance)", variable=self.v_wb).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(2, 0))

        self.v_replace = tk.BooleanVar(value=False)
        self.c_replace = ttk.Checkbutton(opt, text="Replace results that already exist (otherwise those series are skipped)",
                                         variable=self.v_replace)
        self.c_replace.grid(row=4, column=0, columnspan=2, sticky="w", pady=(2, 0))
        self.c_addlist = ttk.Checkbutton(opt, text="Add the result to the list (convert it into a package)",
                                         variable=app.v_merge_add, command=app._save_settings)
        if not replace_iid:
            self.c_addlist.grid(row=5, column=0, columnspan=2, sticky="w", pady=(2, 0))

        self.v_out = tk.StringVar()
        self.l_out = ttk.Label(f, text="Save HDR as")
        self.l_out.grid(row=4, column=0, columnspan=2, sticky="w", pady=(10, 0))
        row = ttk.Frame(f)
        row.grid(row=5, column=0, columnspan=2, sticky="ew")
        row.columnconfigure(0, weight=1)
        self.e_out = ttk.Entry(row, textvariable=self.v_out)
        self.e_out.grid(row=0, column=0, sticky="ew")
        self.b_out = ttk.Button(row, text="Change…", command=self.pick_out)
        self.b_out.grid(row=0, column=1, padx=(6, 0))

        self.l_state = ttk.Label(f, text="", wraplength=520, justify="left")
        self.l_state.grid(row=6, column=0, columnspan=2, sticky="w", pady=(10, 0))
        bot = ttk.Frame(f)
        bot.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.prog = ttk.Progressbar(bot, mode="indeterminate", length=160)
        self.b_go = ttk.Button(bot, text="Merge", style="Primary.TButton", command=self.start)
        self.b_go.pack(side="right")
        self.b_close = ttk.Button(bot, text="Close", command=self._close)
        self.b_close.pack(side="right", padx=(0, 8))
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.paths = []
        self._mode_changed()
        self.add(list(files))
        self.after(150, self._poll)

    # ---- list
    def _mode_changed(self):
        b = self.v_batch.get()
        self.l_head.config(text="Exposures of SEVERAL pictures (grouped by file name)" if b
                           else "Exposures of ONE picture (2 or more, any order)")
        if self.replace_iid:
            name = os.path.basename(self.app.jobs.get(self.replace_iid, {}).get("pkg") or "")
            self.l_head.config(text=f"Exposures for a new picture of '{name}' (title, start view, groups … stay)")
        if b:
            self.c_replace.grid()
            self.l_out.config(text="Results are saved next to the sources as <name>_merged.hdr")
            self.e_out.state(["disabled"])
            self.b_out.state(["disabled"])
        else:
            self.c_replace.grid_remove()
            self.l_out.config(text="Save HDR as")
            self.e_out.state(["!disabled"])
            self.b_out.state(["!disabled"])
        if hasattr(self, "paths"):
            self._changed()

    def add_dialog(self):
        ps = filedialog.askopenfilenames(parent=self, title="Choose the exposures",
                                         filetypes=[("Images", "*.jpg *.jpeg *.tif *.tiff *.png"), ("All files", "*.*")])
        if ps:
            self.add(list(ps))

    def add(self, paths):
        files = []
        for p in paths:
            if os.path.isdir(p) and self.v_batch.get():                 # batch: sub folders too
                for root, _d, names in os.walk(p):
                    files += [os.path.join(root, n) for n in sorted(names) if n.lower().endswith(BRACKET_EXTS)]
            elif os.path.isdir(p):
                files += [os.path.join(p, n) for n in sorted(os.listdir(p)) if n.lower().endswith(BRACKET_EXTS)]
            elif p.lower().endswith(BRACKET_EXTS):
                files.append(p)
        for p in files:
            p = os.path.abspath(p)
            if p not in self.paths:
                self.paths.append(p)
                self.lb.insert("end", os.path.basename(p))
        self._changed()

    def remove(self):
        for i in reversed(self.lb.curselection()):
            self.lb.delete(i)
            del self.paths[i]
        self._changed()

    def clear(self):
        self.lb.delete(0, "end")
        self.paths.clear()
        self._changed()

    def default_out(self):
        d = os.path.dirname(self.paths[0])          # named after the series like in batch mode, not after the folder
        return os.path.join(d, f"{merge.series_name(self.paths)}_merged.hdr")

    def _changed(self):
        n = len(self.paths)
        if self.v_batch.get():
            if not n:
                self.l_count.config(text="Drop the exposures (or whole folders) here. Series are recognised by a name ending in _1, _2, …")
                return
            groups, skipped = merge.group_series(self.paths)
            txt = f"{n} image(s) → {len(groups)} series: " + ", ".join(f"{g[1]} ({len(g[2])})" for g in groups[:6])
            txt += " …" if len(groups) > 6 else ""
            if skipped:
                txt += f"   |   {len(skipped)} file(s) not part of a series (ignored)"
            self.l_count.config(text=txt, wraplength=520, justify="left")
            return
        self.l_count.config(text=f"{n} image(s)" + ("" if n >= 2 else " - at least 2 are needed") if n else "Drop the exposures here or use Add…")
        if n and (not self.v_out.get() or getattr(self, "_auto_out", None) == self.v_out.get()):
            self._auto_out = self.default_out()
            self.v_out.set(self._auto_out)

    def pick_out(self):
        p = filedialog.asksaveasfilename(parent=self, title="Save HDR as", defaultextension=".hdr",
                                         filetypes=[("Radiance HDR", "*.hdr")], initialfile=os.path.basename(self.v_out.get()),
                                         initialdir=os.path.dirname(self.v_out.get()) or None)
        if p:
            self.v_out.set(os.path.normpath(p))

    # ---- run
    def start(self):
        if self.v_batch.get():
            groups, _skipped = merge.group_series(self.paths)
            if not groups:
                messagebox.showinfo("Merge brackets", "No series found: the files need a name ending in _1, _2, … "
                                    "(at least two files with the same name before the number).", parent=self)
                return
            opts = dict(step=self.STEPS.get(self.v_step.get()), align="flow" if self.v_align.get() else "none",
                        wb="auto" if self.v_wb.get() else "none")
            self.running = True
            self.b_go.state(["disabled"])
            self.prog.pack(side="left")
            self.prog.start(12)
            self.l_state.config(text=f"Merging {len(groups)} series - this takes a minute or so per series…")
            threading.Thread(target=self._work_batch, args=(list(self.paths), self.v_replace.get(), opts), daemon=True).start()
            return
        if len(self.paths) < 2:
            messagebox.showinfo("Merge brackets", "Please add at least two exposures of the same picture.", parent=self)
            return
        out = self.v_out.get().strip()
        if not out:
            messagebox.showinfo("Merge brackets", "Please choose where to save the HDR.", parent=self)
            return
        if not out.lower().endswith(".hdr"):
            out += ".hdr"
            self.v_out.set(out)
        if os.path.exists(out) and not messagebox.askyesno("Merge brackets", f"{os.path.basename(out)} exists. Replace it?", parent=self):
            return
        opts = dict(step=self.STEPS.get(self.v_step.get()), align="flow" if self.v_align.get() else "none",
                    wb="auto" if self.v_wb.get() else "none")
        self.running = True
        self.b_go.state(["disabled"])
        self.prog.pack(side="left")
        self.prog.start(12)
        self.l_state.config(text="Merging - this takes a minute or two for large images…")
        threading.Thread(target=self._work, args=(list(self.paths), out, opts), daemon=True).start()

    def _work_batch(self, paths, replace, opts):
        try:
            res = merge.run_batch(paths, replace, step=opts["step"], align=opts["align"], wb=opts["wb"],
                                  log=lambda m: self.q.put(("log", m)),
                                  progress=lambda i, n, name: self.q.put(("log", f"series {i + 1} of {n}: {name}")))
            done = [r[1] for r in res if r[2] == "done"]
            failed = [r[0] for r in res if r[2].startswith("FAILED")]
            skipped = [r[0] for r in res if r[2].startswith("skipped")]
            self.q.put(("batchdone", (done, failed, skipped)))
        except Exception as e:  # noqa: BLE001
            self.q.put(("log", traceback.format_exc()))
            self.q.put(("fail", str(e)))

    def _work(self, paths, out, opts):
        try:
            hdr = merge.run(paths, step=opts["step"], align=opts["align"], wb=opts["wb"],
                            log=lambda m: self.q.put(("log", m)))
            os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
            merge.C.save_reference_hdr(hdr, out)
            self.q.put(("done", out))
        except Exception as e:  # noqa: BLE001
            self.q.put(("log", traceback.format_exc()))
            self.q.put(("fail", str(e)))

    def _poll(self):
        try:
            while True:
                kind, msg = self.q.get_nowait()
                if kind == "log":
                    self.app.events.put(("log", None, msg, ""))
                    if not msg.startswith("Traceback") and "\n" not in msg.strip():
                        self.l_state.config(text=msg[:200])
                else:
                    self.running = False
                    self.prog.stop()
                    self.prog.pack_forget()
                    self.b_go.state(["!disabled"])
                    if kind == "batchdone":
                        done, failed, skipped = msg
                        if done and self.app.v_merge_add.get():
                            self.app.add_files(done)
                        note = f"batch: {len(done)} merged HDR(s) written" + (f", {len(skipped)} skipped (already there)" if skipped else "") \
                            + (f", FAILED: {', '.join(failed)}" if failed else "")
                        self.app.say(note)
                        if failed:
                            self.l_state.config(text=note)
                            self.app.v_showlog.set(True)
                            self.app._toggle_log()
                            continue
                        self.destroy()
                        return
                    if kind == "done":
                        self.result = msg
                        self.app.say(f"merged HDR written: {msg}")
                        if self.replace_iid:
                            self.app.replace_picture(self.replace_iid, msg)
                        elif self.app.v_merge_add.get():
                            self.app.add_files([msg])
                        self.destroy()
                        return
                    self.l_state.config(text="Failed: " + msg)
                    self.app.v_showlog.set(True)
                    self.app._toggle_log()
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(150, self._poll)

    def _close(self):
        if self.running:
            messagebox.showinfo("Merge brackets", "The merge is still running - please wait until it is finished.", parent=self)
            return
        self.destroy()


# list columns: (id, heading, width at 125 % display scaling, anchor)
COLS = (("#0", "Panorama", 270, "w"), ("title", "Title", 190, "w"), ("type", "Type", 132, "w"), ("yaw", "Yaw", 50, "e"),
        ("tilt", "Tilt", 48, "e"), ("fov", "FOV", 52, "e"), ("ev", "EV", 48, "e"), ("group", "Group", 120, "w"), ("date", "Date", 74, "w"),
        ("status", "Status", 76, "center"))


class ScrollHost(ttk.Frame):
    """The whole window content in a scrollable area: the window can be made as small as you like; when the content
    no longer fits, scroll bars appear (only then).  Bigger than needed: the content stretches as before."""

    def __init__(self, parent):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.hsb = ttk.Scrollbar(self, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=self.vsb.set, xscrollcommand=self.hsb.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.inner = ttk.Frame(self.canvas)
        self.win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self._pending = False
        self.canvas.bind("<Configure>", lambda _e: self._later())
        self.inner.bind("<Configure>", lambda _e: self._later())

    def _later(self):
        if not self._pending:
            self._pending = True
            self.after_idle(self._fit)

    def _fit(self):
        self._pending = False
        need_w, need_h = self.inner.winfo_reqwidth(), self.inner.winfo_reqheight()
        cw, ch = self.winfo_width(), self.winfo_height()          # the whole area (scroll bars may take some of it)
        sbw = self.vsb.winfo_reqwidth()
        need_v = need_h > ch
        need_h_bar = need_w > cw - (sbw if need_v else 0)
        need_v = need_h > ch - (self.hsb.winfo_reqheight() if need_h_bar else 0)
        for bar, on, kw in ((self.vsb, need_v, dict(row=0, column=1, sticky="ns")),
                            (self.hsb, need_h_bar, dict(row=1, column=0, sticky="ew"))):
            if on and not bar.winfo_ismapped():
                bar.grid(**kw)
            elif not on and bar.winfo_ismapped():
                bar.grid_remove()
        vw = max(1, cw - (sbw if need_v else 0))
        vh = max(1, ch - (self.hsb.winfo_reqheight() if need_h_bar else 0))
        w, h = max(vw, need_w), max(vh, need_h)
        self.canvas.itemconfigure(self.win, width=w, height=h)
        self.canvas.configure(scrollregion=(0, 0, w, h))
        if not need_v:
            self.canvas.yview_moveto(0)
        if not need_h_bar:
            self.canvas.xview_moveto(0)


class GroupOrderDialog(tk.Toplevel):
    """The order of the groups on the overview page (groups.json)."""

    def __init__(self, app, out, names):
        super().__init__(app.root)
        self.title("Order of the groups")
        self.transient(app.root)
        self.app, self.out = app, out
        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="Sections of the overview page, from top to bottom.\nPictures without a group always come first.",
                  style="Hint.TLabel", justify="left").pack(anchor="w", pady=(0, 8))
        row = ttk.Frame(f)
        row.pack(fill="both", expand=True)
        self.lb = tk.Listbox(row, height=min(16, max(6, len(names))), width=52, exportselection=False, activestyle="none")
        self.lb.pack(side="left", fill="both", expand=True)
        for n in names:
            self.lb.insert("end", n)
        side = ttk.Frame(row)
        side.pack(side="left", fill="y", padx=(8, 0))
        ttk.Button(side, text="Up", command=lambda: self.move(-1)).pack(fill="x")
        ttk.Button(side, text="Down", command=lambda: self.move(1)).pack(fill="x", pady=(4, 0))
        self.lb.bind("<B1-Motion>", self._drag)
        self.lb.bind("<Alt-Up>", lambda e: self.move(-1))
        self.lb.bind("<Alt-Down>", lambda e: self.move(1))
        if names:
            self.lb.selection_set(0)
        bb = ttk.Frame(f)
        bb.pack(fill="x", pady=(12, 0))
        ttk.Button(bb, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(bb, text="Save", command=self.save).pack(side="right", padx=(0, 6))
        self.bind("<Escape>", lambda e: self.destroy())
        self.lb.focus_set()

    def _put(self, i, j):
        if i != j and 0 <= j < self.lb.size():
            t = self.lb.get(i)
            self.lb.delete(i)
            self.lb.insert(j, t)
            self.lb.selection_clear(0, "end")
            self.lb.selection_set(j)
            self.lb.see(j)

    def move(self, d):
        sel = self.lb.curselection()
        if sel:
            self._put(sel[0], sel[0] + d)
        return "break"

    def _drag(self, e):
        sel = self.lb.curselection()
        if sel:
            self._put(sel[0], self.lb.nearest(e.y))
        return "break"

    def save(self):
        try:
            overview.save_group_order(self.out, list(self.lb.get(0, "end")))
        except (OSError, ValueError) as e:
            messagebox.showerror("Order of the groups", f"groups.json could not be saved:\n{e}", parent=self)
            return
        self.destroy()
        self.app._reorder()
        self.app._overview_later()


class ColumnBar(tk.Frame):
    """The list's own heading row (click = sort) with a small search field under every heading, aligned with the Treeview columns.
    Typing in a field filters the list live (the typed text is searched anywhere in that column)."""

    EDGE = 6                                   # px around a heading border that grab it (drag = column width)

    def __init__(self, parent, cols, on_sort, on_filter, sc=1.0, on_resize=None):
        super().__init__(parent)
        self.cols, self.on_sort, self.on_filter, self.tree = cols, on_sort, on_filter, None
        self.on_resize, self._drag = on_resize, None
        self.hh, self.eh = int(24 * sc), int(22 * sc)
        self.configure(height=self.hh + self.eh + 3)
        self.pack_propagate(False)
        self.heads, self.entries, self.vars = {}, {}, {}
        for col, text, _w, _a in cols:
            lab = ttk.Label(self, text=text, anchor="center", relief="groove", cursor="hand2")
            lab.bind("<Motion>", lambda e, c=col: self._hover(e, c))
            lab.bind("<ButtonPress-1>", lambda e, c=col: self._press(e, c))
            lab.bind("<B1-Motion>", self._move)
            lab.bind("<ButtonRelease-1>", lambda e, c=col: self._release(e, c))
            var = tk.StringVar()
            var.trace_add("write", lambda *a: self.on_filter())
            ent = ttk.Entry(self, textvariable=var, font=("Segoe UI", 8))
            ent.bind("<Escape>", lambda e, v=var: v.set(""))
            self.heads[col], self.entries[col], self.vars[col] = lab, ent, var

    def _edge_col(self, e, col):
        """The column whose right border is under the mouse (the left border of a heading = the column before it)."""
        ids = [c[0] for c in self.cols]
        w = e.widget.winfo_width()
        if e.x >= w - self.EDGE:
            return col
        if e.x <= self.EDGE and ids.index(col) > 0:
            return ids[ids.index(col) - 1]
        return None

    def _hover(self, e, col):
        if not self._drag:
            e.widget.config(cursor="sb_h_double_arrow" if self._edge_col(e, col) else "hand2")

    def _press(self, e, col):
        c = self._edge_col(e, col)
        self._drag = (c, e.x_root, int(self.tree.column(c, "width"))) if c and self.tree else None

    def _move(self, e):
        if self._drag:
            c, x0, w0 = self._drag
            self.tree.column(c, width=max(30, w0 + e.x_root - x0), stretch=False)
            self.relayout()

    def _release(self, e, col):
        if self._drag:
            c = self._drag[0]
            self._drag = None
            if self.on_resize:
                self.on_resize(c, int(self.tree.column(c, "width")))
            return
        if 0 <= e.x <= e.widget.winfo_width() and 0 <= e.y <= e.widget.winfo_height():
            self.on_sort(col)

    def attach(self, tree):
        self.tree = tree
        tree.bind("<Configure>", self._later, add="+")
        self.relayout()
        self._watch()

    def _later(self, _e=None):
        self.after_idle(self.relayout)

    def _watch(self):
        """The Treeview widens its stretch columns only when it draws (no event): follow it."""
        sig = (tuple(int(self.tree.column(c[0], "width")) for c in self.cols), round(self.tree.xview()[0], 3))
        if sig != getattr(self, "_sig", None):
            self._sig = sig
            self.relayout()
        self.after(200, self._watch)

    def relayout(self):
        if not self.tree:
            return
        total = sum(int(self.tree.column(c[0], "width")) for c in self.cols)
        x = -int(self.tree.xview()[0] * total + 0.5)
        for col, _t, _w, _a in self.cols:
            w = int(self.tree.column(col, "width"))
            self.heads[col].place(x=x, y=0, width=w, height=self.hh)
            self.entries[col].place(x=x + 1, y=self.hh + 1, width=max(4, w - 2), height=self.eh)
            x += w

    def filters(self):
        return {c: v.get() for c, v in self.vars.items() if v.get().strip()}

    def mark(self, col, reverse):
        for c, text, _w, _a in self.cols:
            self.heads[c].config(text=text + (("  ▼" if reverse else "  ▲") if c == col else ""))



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
    """Layout: toolbar (add / save to / defaults) - list on the left (it is also the drop area) - inspector on the right
    that only shows what matters for the selected picture (type, start exposure, ONE main button, preview) -
    rare actions under 'More', the log folded away."""

    def __init__(self, root):
        self.root = root
        set_window_icon(root, "converter_icon")
        self.jobs = {}                   # tree item id -> dict(src, pkg, out, ev, width, ref, frame, proj, hfov, vfov, state, details)
        self.todo = queue.Queue()
        self.events = queue.Queue()
        self.preview = PreviewServer(on_saved=lambda pkg: self.events.put(("saved", pkg, "", "")))
        self.busy = 0
        self.v_ev = tk.StringVar(value="0")
        self.v_width = tk.StringVar(value="8192")
        self.v_ref = tk.BooleanVar(value=False)
        self.v_cube = tk.BooleanVar(value=True)
        self.v_turn_new = tk.BooleanVar(value=False)    # new pictures: turn slowly at the start
        self.v_merge_add = tk.BooleanVar(value=True)     # Merge brackets: put the result into the list (convert it)
        self.colw = {}                                  # column widths dragged by the user (at 100 % zoom)
        self.v_nadir = tk.StringVar(value="")
        self.v_workers = tk.StringVar(value=str(default_workers()))
        self.v_thumb = tk.StringVar(value="96")          # width of the little picture in the list (0 = none)
        self._thumbs, self._blank = {}, None
        self._thumb_q, self._thumb_thread = queue.Queue(), None
        self.sort_col, self.sort_rev, self._reorder_pending = None, False, False      # sort_col None = page order
        self._drag, self._order_undo, self._ov_after = None, [], None
        self.v_template = tk.StringVar(value="")
        self._nworkers = 0
        self.v_nadir_level = tk.StringVar(value="1.0")
        self.v_nadir_size = tk.StringVar(value="40")
        self.v_nadir_rot = tk.StringVar(value="0")
        self.v_out = tk.StringVar(value=os.path.join(APP_DIR, "HDRPano-output"))
        root.title("HDR Pano Converter")
        self.sc = max(1.0, root.winfo_fpixels("1i") / 96.0)          # display scaling (1.25 = 125 %)
        self.v_template.trace_add("write", lambda *a: self._sync_template())
        self._build()
        self._size_window()
        self._load_settings()
        self.scan_existing()
        self._ensure_workers()
        root.after(100, self._pump)
        root.protocol("WM_DELETE_WINDOW", self._close)

    # ------------------------------------------------------------------ menu bar (style: every setting under "Options")
    LIST_SIZES = ((0, "None"), (64, "Small (64 px)"), (96, "Medium (96 px)"), (160, "Large (160 px)"), (240, "Very large (240 px)"))

    def _build_menu(self):
        import quickbrowse
        mb = tk.Menu(self.root)
        fm = tk.Menu(mb, tearoff=0)
        fm.add_command(label="Add images…", command=self.choose_files)
        fm.add_command(label="Browse with preview…", command=self.browse_preview)
        fm.add_command(label="Merge brackets…", command=lambda: MergeDialog(self))
        fm.add_separator()
        fm.add_command(label="Change the output folder…", command=self.pick_out)
        fm.add_separator()
        fm.add_command(label="Exit", command=self._close)
        mb.add_cascade(label="File", menu=fm)
        om = tk.Menu(mb, tearoff=0)
        om.add_command(label="Defaults for new images…", command=lambda: DefaultsDialog(self))
        om.add_separator()
        self.v_thumb_menu = tk.StringVar(value=self.v_thumb.get())
        lm = tk.Menu(om, tearoff=0)
        for px, name in self.LIST_SIZES:
            lm.add_radiobutton(label=name, value=str(px), variable=self.v_thumb_menu, command=self._thumb_from_menu)
        om.add_cascade(label="Thumbnail size in the list", menu=lm)
        self.v_qb_size = tk.StringVar(value=str(getattr(self, "_qb_size", quickbrowse.TW)))
        qm = tk.Menu(om, tearoff=0)
        for px in quickbrowse.SIZES:
            qm.add_radiobutton(label=f"{px} px", value=str(px), variable=self.v_qb_size, command=self._qb_size_from_menu)
        om.add_cascade(label="Thumbnail size in the preview browser", menu=qm)
        mb.add_cascade(label="Options", menu=om)
        pm = self._order_menu = tk.Menu(mb, tearoff=0, postcommand=self._order_menu_state)
        pm.add_command(label="Show the page order", command=self.show_page_order)
        pm.add_command(label="Move up", accelerator="Alt+Up", command=lambda: self.move_rows(-1))
        pm.add_command(label="Move down", accelerator="Alt+Down", command=lambda: self.move_rows(1))
        pm.add_command(label="Undo the last move", accelerator="Ctrl+Z", command=self.undo_order)
        pm.add_separator()
        pm.add_command(label="Use this sorting for the page", command=self.use_sorting)
        pm.add_command(label="Back to the order of the folder names", command=self.reset_order)
        pm.add_separator()
        pm.add_command(label="Order of the groups…", command=self.group_order)
        mb.add_cascade(label="Page order", menu=pm)
        self.root.configure(menu=mb)

    def _thumb_from_menu(self):
        self.v_thumb.set(self.v_thumb_menu.get())
        self._save_settings()
        self.apply_thumb_size()

    def _qb_size_from_menu(self):
        self._qb_size = int(self.v_qb_size.get())
        self._save_settings()
        if getattr(self, "_qb", None) is not None and self._qb.winfo_exists():
            self._qb_browser.set_size(self._qb_size)

    # ------------------------------------------------------------------ layout
    def _build(self):
        self.host = ScrollHost(self.root)        # scroll bars when the window is made smaller than the content
        self.host.pack(fill="both", expand=True)
        r = self.host.inner
        st = ttk.Style()
        st.configure("Primary.TButton", font=("Segoe UI", 10, "bold"), padding=(14, 6))
        st.configure("Hint.TLabel", foreground="#777777")
        st.configure("Head.TLabel", font=("Segoe UI", 11, "bold"))
        st.configure("Warn.TLabel", foreground="#9a5b00")

        top = self._top = ttk.Frame(r, padding=(10, 10, 10, 4))
        top.pack(fill="x")
        ttk.Button(top, text="＋  Add images…", style="Primary.TButton", command=self.choose_files).pack(side="left")
        ttk.Button(top, text="Browse with preview…", command=self.browse_preview).pack(side="left", padx=(6, 0))
        ttk.Button(top, text="Merge brackets…", command=lambda: MergeDialog(self)).pack(side="left", padx=(6, 0))
        ttk.Label(top, text="    Save to").pack(side="left")
        ent = ttk.Entry(top, textvariable=self.v_out)
        ent.pack(side="left", fill="x", expand=True, padx=6)
        ent.bind("<Return>", lambda e: self.scan_existing())
        ent.bind("<FocusOut>", lambda e: self.scan_existing())
        ttk.Button(top, text="Change…", command=self.pick_out).pack(side="left")
        self._build_menu()

        bar = self._bar = ttk.Frame(r, padding=(10, 2, 10, 8))
        bar.pack(fill="x", side="bottom")
        self.status = ttk.Label(bar, text="Ready.")
        self.status.pack(side="left")
        self.v_showlog = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Show log", variable=self.v_showlog, command=self._toggle_log).pack(side="right", padx=(12, 0))
        self.progress = ttk.Progressbar(bar, mode="indeterminate", length=140)     # shown only while something runs
        self.log = ScrolledText(r, height=7, state="disabled", font=("Consolas", 9), wrap="word")

        self.main = ttk.Frame(r)
        self.main.pack(fill="both", expand=True, padx=10, pady=4)
        self.main.columnconfigure(0, weight=1)
        self.main.rowconfigure(0, weight=1)

        # ---- left: the list (also the drop area)
        left = ttk.Frame(self.main)
        left.grid(row=0, column=0, sticky="nsew")
        self.bar = ColumnBar(left, COLS, self.sort_by, self._reorder_later, self.sc, on_resize=self._col_resized)
        self.bar.pack(side="top", fill="x")
        of = ttk.Frame(left)                                 # under the list: the order of the overview page
        of.pack(side="bottom", fill="x", pady=(4, 0))
        self.b_groups = ttk.Button(of, text="Order of the groups…", command=self.group_order)
        self.b_groups.pack(side="right")
        self.b_usesort = ttk.Button(of, text="Use this sorting for the page", command=self.use_sorting)
        self.b_pageorder = ttk.Button(of, text="Show the page order", command=self.show_page_order)
        self.l_order = ttk.Label(of, text="", style="Hint.TLabel", width=10)
        self.l_order.pack(side="left", fill="x", expand=True)
        tl = ttk.Frame(left)
        tl.pack(side="top", fill="both", expand=True)
        self.tree = ttk.Treeview(tl, columns=[c[0] for c in COLS[1:]], selectmode="extended", show="tree",   # headings = ColumnBar
                                 height=3)                                  # asks for little room: the list shrinks first
        zoom = max(1.0, self.sc / 1.25)
        for col, _text, width, anchor in COLS:
            self.tree.column(col, width=int(width * zoom), anchor=anchor, stretch=col in ("#0", "title", "group"))
        sb = ttk.Scrollbar(tl, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.bar.attach(self.tree)
        self.empty_text = "Drop images here\n.hdr · .exr · folders\n.jpg · .png · .tif as LDR (no gain map)\n\nor use  ＋ Add images…"
        self.empty = tk.Label(self.tree, text=self.empty_text,
                              font=("Segoe UI", 13), fg="#888888", bg="white", justify="center")
        self.empty.place(relx=0.5, rely=0.45, anchor="center")
        for w in (r, self.tree, self.empty):
            w.drop_target_register(DND_FILES)
            w.dnd_bind("<<Drop>>", self._on_drop)
        self.tree.dnd_bind("<<DropEnter>>", lambda e: self.empty.config(fg="#c08a00"))
        self.tree.dnd_bind("<<DropLeave>>", lambda e: self.empty.config(fg="#888888"))
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", self._on_double)
        self.tree.bind("<Delete>", lambda e: self.delete_selected())
        self.tree.bind("<Configure>", self._tree_fit)
        self.dropline = tk.Frame(self.tree, bg="#c08a00", height=max(2, int(2 * self.sc)))
        self.tree.bind("<ButtonPress-1>", self._drag_press)
        self.tree.bind("<B1-Motion>", self._drag_move)
        self.tree.bind("<ButtonRelease-1>", self._drag_release)
        self.tree.bind("<Escape>", lambda e: self._drag_end())
        self.tree.bind("<Alt-Up>", lambda e: self.move_rows(-1))
        self.tree.bind("<Alt-Down>", lambda e: self.move_rows(1))
        self.tree.bind("<Control-z>", lambda e: self.undo_order())

        # ---- right: inspector for the selected picture
        right = ttk.Frame(self.main, width=int(340 * self.sc))
        right.grid(row=0, column=1, sticky="ns", padx=(12, 0))
        right.pack_propagate(False)
        self.l_title = ttk.Label(right, text="", style="Head.TLabel", wraplength=int(330 * self.sc))
        self.l_title.pack(anchor="w")
        nf = self._nf = ttk.Frame(right, height=int(46 * self.sc))                         # fixed height: nothing below jumps when the note appears
        nf.pack(fill="x")
        nf.pack_propagate(False)
        self.l_note = ttk.Label(nf, text="", style="Warn.TLabel", wraplength=int(330 * self.sc), justify="left")
        self.l_note.pack(anchor="nw", pady=(2, 0))
        self.body = ttk.Frame(right)
        self.body.pack(fill="x")
        self._right = right
        self.root.after(300, self._watch_layout)
        self.root.bind_all("<MouseWheel>", self._wheel_page, add="+")

        tf = ttk.LabelFrame(self.body, text="Title and date", padding=8)
        tf.pack(fill="x", pady=(0, 8))
        tf.columnconfigure(1, weight=1)
        self.v_title, self.v_date = tk.StringVar(), tk.StringVar()
        ttk.Label(tf, text="Title").grid(row=0, column=0, sticky="w")
        self.e_title = ttk.Entry(tf, textvariable=self.v_title)
        self.e_title.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        ttk.Label(tf, text="Date").grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.e_date = ttk.Entry(tf, textvariable=self.v_date, width=18)
        self.e_date.grid(row=1, column=1, sticky="w", padx=(8, 0), pady=(4, 0))
        self.l_titlehint = ttk.Label(tf, text="", style="Hint.TLabel", wraplength=int(310 * self.sc), justify="left")
        self.l_titlehint.grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))

        pt = ttk.LabelFrame(self.body, text="Picture type", padding=8)
        pt.pack(fill="x")
        self.v_proj = tk.StringVar(value="spherical")
        rowt = ttk.Frame(pt)
        rowt.pack(fill="x")
        self.rb = []
        for text, val in (("Sphere", "spherical"), ("Cylinder", "cylindrical"), ("Flat", "flat")):
            b = ttk.Radiobutton(rowt, text=text, value=val, variable=self.v_proj, command=self._type_changed)
            b.pack(side="left", padx=(0, 14))
            self.rb.append(b)
        rowp = ttk.Frame(pt)
        rowp.pack(fill="x", pady=(4, 0))
        ttk.Label(rowp, text="Light probe:").pack(side="left", padx=(0, 8))
        for text, val in (("Angular map", "angular"), ("Mirror ball", "mirror")):
            b = ttk.Radiobutton(rowp, text=text, value=val, variable=self.v_proj, command=self._type_changed)
            b.pack(side="left", padx=(0, 14))
            self.rb.append(b)
        self.f_ang = ttk.Frame(pt)
        self.v_h, self.v_v = tk.StringVar(), tk.StringVar()
        ttk.Label(self.f_ang, text="Horizontal").grid(row=0, column=0, sticky="w")
        self.e_h = ttk.Entry(self.f_ang, textvariable=self.v_h, width=7)
        self.e_h.grid(row=0, column=1, padx=6)
        ttk.Label(self.f_ang, text="°").grid(row=0, column=2, sticky="w")
        self.l_v = ttk.Label(self.f_ang, text="Vertical")
        self.l_v.grid(row=0, column=3, sticky="w", padx=(14, 0))
        self.e_v = ttk.Entry(self.f_ang, textvariable=self.v_v, width=7)
        self.e_v.grid(row=0, column=4, padx=6)
        self.l_v2 = ttk.Label(self.f_ang, text="°")
        self.l_v2.grid(row=0, column=5, sticky="w")
        self.l_hint = ttk.Label(pt, text="", style="Hint.TLabel", wraplength=int(310 * self.sc), justify="left")
        self.v_h.trace_add("write", lambda *a: self._hint())
        self.v_v.trace_add("write", lambda *a: self._hint())

        lk = ttk.LabelFrame(self.body, text="Look", padding=8)
        lk.pack(fill="x", pady=(8, 0))
        self.v_sel_ev = tk.StringVar()
        ttk.Label(lk, text="Start exposure (EV)").grid(row=0, column=0, sticky="w")
        self.e_ev = ttk.Entry(lk, textvariable=self.v_sel_ev, width=7)
        self.e_ev.grid(row=0, column=1, padx=8)
        self.l_evhint = ttk.Label(lk, text="", style="Hint.TLabel", wraplength=int(310 * self.sc), justify="left")
        self.l_evhint.grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))

        sv = ttk.LabelFrame(self.body, text="Start view", padding=8)
        sv.pack(fill="x", pady=(8, 0))
        self.v_yaw, self.v_tilt, self.v_fov = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.e_view = []
        for i, (text, var, unit) in enumerate((("Yaw", self.v_yaw, "°"), ("Tilt", self.v_tilt, "°"), ("FOV", self.v_fov, "°"))):
            ttk.Label(sv, text=text).grid(row=0, column=3 * i, sticky="w", padx=(0 if i == 0 else 10, 0))
            e = ttk.Entry(sv, textvariable=var, width=6)
            e.grid(row=0, column=3 * i + 1, padx=(4, 0))
            ttk.Label(sv, text=unit).grid(row=0, column=3 * i + 2, sticky="w")
            self.e_view.append(e)
        self.l_viewhint = ttk.Label(sv, text="", style="Hint.TLabel", wraplength=int(310 * self.sc), justify="left")
        self.l_viewhint.grid(row=1, column=0, columnspan=9, sticky="w", pady=(4, 0))
        self.v_turn = tk.StringVar(value="0")                # "1" / "0", "" = different in the selection
        self.c_turn = ttk.Checkbutton(sv, text="Turn slowly at the start", variable=self.v_turn, onvalue="1", offvalue="0",
                                      command=lambda: self.c_turn.state(["!alternate"]))
        self.c_turn.grid(row=2, column=0, columnspan=9, sticky="w", pady=(6, 0))

        gf = ttk.LabelFrame(self.body, text="Groups (overview page)", padding=8)
        gf.pack(fill="x", pady=(8, 0))
        self._gstate, self._gbase, self._groups_on = {}, {}, False
        ttk.Style().configure("Groups.Treeview", rowheight=int(20 * self.sc))
        gl = ttk.Frame(gf)
        gl.pack(fill="x")
        self.t_groups = ttk.Treeview(gl, show="tree", selectmode="none", height=5, style="Groups.Treeview")
        self.t_groups.column("#0", width=int(280 * self.sc), stretch=True)
        gsb = ttk.Scrollbar(gl, command=self.t_groups.yview)
        self.t_groups.configure(yscrollcommand=gsb.set)
        self.t_groups.pack(side="left", fill="x", expand=True)
        gsb.pack(side="right", fill="y")
        self.t_groups.bind("<Button-1>", self._group_click)
        ar = ttk.Frame(gf)
        ar.pack(fill="x", pady=(6, 0))
        self.v_newgroup = tk.StringVar()
        self.e_newgroup = ttk.Entry(ar, textvariable=self.v_newgroup)
        self.e_newgroup.pack(side="left", fill="x", expand=True)
        self.b_newgroup = ttk.Button(ar, text="Add", command=self._group_add)
        self.b_newgroup.pack(side="left", padx=(6, 0))
        self.e_newgroup.bind("<Return>", lambda e: self._group_add())
        self.l_grouphint = ttk.Label(gf, text="", style="Hint.TLabel", wraplength=int(310 * self.sc), justify="left")
        self.l_grouphint.pack(anchor="w", pady=(4, 0))

        self.b_apply = ttk.Button(self.body, text="Convert", style="Primary.TButton", command=self.apply_selected)
        self.b_apply.pack(fill="x", pady=(14, 4))
        rowb = ttk.Frame(self.body)
        rowb.pack(fill="x")
        self.b_prev = ttk.Button(rowb, text="Preview/Edit", command=self.open_preview)
        self.b_prev.pack(side="left", expand=True, fill="x", padx=(0, 3))
        self.b_vfile = ttk.Button(rowb, text="Viewer file", command=self.open_viewer_file)
        self.b_vfile.pack(side="left", expand=True, fill="x", padx=(3, 0))
        self.b_more = ttk.Button(self.body, text="More  ▾", command=self._more_menu)
        self.b_more.pack(fill="x", pady=(4, 0))
        self.l_info = ttk.Label(self.body, text="", style="Hint.TLabel", wraplength=int(330 * self.sc), justify="left")
        self.l_info.pack(anchor="w", pady=(12, 0))
        self.menu = tk.Menu(r, tearoff=0)
        self._on_select()

    def _size_window(self):
        """Window big enough for the whole inspector (text grows with the display scaling), but never bigger than the screen."""
        r = self.root
        r.update_idletasks()
        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        need = (self._top.winfo_reqheight() + self._bar.winfo_reqheight() + self.l_title.winfo_reqheight()
                + self._nf.winfo_reqheight() + self.body.winfo_reqheight() + int(190 * self.sc))     # room for the hints that appear with a selection
        h = min(sh - 140, max(int(780 * self.sc / 1.25), need))
        w = min(sw - 40, int(1570 * max(1.0, self.sc / 1.25)))
        r.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
        r.minsize(320, 240)                  # smaller than the content: scroll bars (ScrollHost)

    def _col_zoom(self):
        return max(1.0, self.sc / 1.25)

    def apply_col_widths(self):
        """Column widths the user dragged before (they stay fixed; the other wide columns take up the rest)."""
        for col, w in self.colw.items():
            self.tree.column(col, width=max(30, int(w * self._col_zoom())), stretch=False)
        self.bar.relayout()

    def _col_resized(self, col, width):
        self.colw[col] = round(width / self._col_zoom())
        self._save_settings()

    def _watch_layout(self):
        """The inspector has a fixed width, so it does not tell its height by itself: give it the height of what it shows
        now (it changes with the selection), so that the window gets a scroll bar when it does not fit."""
        try:
            h = self.l_title.winfo_reqheight() + self._nf.winfo_reqheight() + self.body.winfo_reqheight() + 8
            if int(str(self._right.cget("height"))) != h:
                self._right.configure(height=h)
                self.host._later()
        except tk.TclError:
            return
        self.root.after(300, self._watch_layout)

    def _wheel_page(self, e):
        """mouse wheel over the inspector (not over a list in it): scrolls the window when it is too small for it"""
        w = e.widget
        if not isinstance(w, tk.Misc) or isinstance(w, (ttk.Treeview, tk.Text, tk.Listbox)) or not self.host.vsb.winfo_ismapped():
            return
        while w is not None and w is not self._right:
            w = w.master
        if w is self._right:
            self.host.canvas.yview_scroll(int(-e.delta / 40), "units")

    def _tree_fit(self, _e=None):
        """No stale horizontal scroll offset when all columns fit (the window was smaller at first)."""
        cols = ["#0"] + list(self.tree.cget("columns"))
        if self.tree.winfo_width() >= sum(int(self.tree.column(c, "width")) for c in cols):
            self.tree.xview_moveto(0)

    def _on_double(self, e):
        """Double-click on a picture = Preview/Edit (not on the column headings)."""
        if self.tree.identify_row(e.y) and self.tree.identify_region(e.x, e.y) in ("cell", "tree"):
            self.open_preview()

    # ---- groups: a list with a check mark per group (☑ all selected pictures, ▣ some of them, ☐ none)
    GROUP_MARK = "☐☑▣"

    def _group_text(self, key):
        name, st = self._gstate[key]
        return f"{self.GROUP_MARK[st]}  {name}"

    def _render_groups(self):
        t = self.t_groups
        t.delete(*t.get_children())
        for key in sorted(self._gstate, key=str.lower):
            t.insert("", "end", iid=key, text=self._group_text(key))

    def _group_click(self, e):
        key = self.t_groups.identify_row(e.y)
        if key and self._groups_on and key in self._gstate:
            name, st = self._gstate[key]
            self._gstate[key] = (name, 0 if st == 1 else 1)          # on -> off; off or 'some' -> on for all
            self.t_groups.item(key, text=self._group_text(key))
        return "break"

    def _group_add(self):
        """A name that does not exist yet becomes a new group of the selected pictures (applied with Apply changes)."""
        name = self.v_newgroup.get().strip()
        if not name or not self._groups_on:
            return
        key = name.lower()
        self._gstate[key] = (self._gstate[key][0] if key in self._gstate else name, 1)
        self.v_newgroup.set("")
        self._render_groups()
        self.t_groups.see(key)

    def _group_op(self):
        """(names to add, names to remove) for every selected picture - only what the user changed; None = no change."""
        add = [n for k, (n, st) in self._gstate.items() if st == 1 and self._gbase.get(k, 0) != 1]
        rem = [n for k, (n, st) in self._gstate.items() if st == 0 and self._gbase.get(k, 0) != 0]
        return (add, rem) if add or rem else None

    def _busy_on(self):
        if not self.progress.winfo_ismapped():
            self.progress.pack(side="right", padx=(0, 10))
        self.progress.start(12)

    def _busy_off(self):
        self.progress.stop()
        self.progress.pack_forget()

    def _toggle_log(self):
        if self.v_showlog.get():
            self.log.pack(side="bottom", fill="x", padx=10, pady=(0, 4), before=self.main)
        else:
            self.log.pack_forget()

    # ------------------------------------------------------------------ settings
    def _load_settings(self):
        try:
            with open(SETTINGS, encoding="utf-8") as f:
                s = json.load(f)
            self.v_ev.set(s.get("ev", "0")); self.v_width.set(s.get("width", "8192"))
            self.v_ref.set(bool(s.get("reference", False)))
            self.v_cube.set(bool(s.get("cube", True)))
            self.v_turn_new.set(bool(s.get("turn", False)))
            self.v_merge_add.set(bool(s.get("merge_add", True)))
            self.colw = {k: int(v) for k, v in (s.get("colw") or {}).items() if k in {c[0] for c in COLS}}
            self.v_nadir.set(s.get("nadir", "") or "")
            self.v_workers.set(str(s.get("workers", self.v_workers.get())))
            self.v_thumb.set(str(s.get("thumb", self.v_thumb.get())))
            self._qb_size = int(s.get("browse_thumb", 240))
            if hasattr(self, "v_thumb_menu"):
                self.v_thumb_menu.set(self.v_thumb.get()); self.v_qb_size.set(str(self._qb_size))
            t = s.get("template") or ""
            self.v_template.set(os.path.normpath(t if os.path.isabs(t) or not t else os.path.join(APP_DIR, t)) if t else "")
            self.v_nadir_level.set(str(s.get("nadir_level", "1.0")))
            self.v_nadir_size.set(str(s.get("nadir_size", "40")))
            self.v_nadir_rot.set(str(s.get("nadir_rotation", "0")))
            out = s.get("out") or self.v_out.get()
            self.v_out.set(os.path.normpath(out if os.path.isabs(out) else os.path.join(APP_DIR, out)))     # relative = next to the exe
        except Exception:
            pass
        self.apply_col_widths()
        self.apply_thumb_size()
        self.scan_existing()

    def _save_settings(self):
        try:
            with open(SETTINGS, "w", encoding="utf-8") as f:
                json.dump(dict(ev=self.v_ev.get(), width=self.v_width.get(), reference=self.v_ref.get(), cube=self.v_cube.get(),
                               turn=self.v_turn_new.get(),
                               nadir=self.v_nadir.get().strip(), nadir_level=self.v_nadir_level.get().strip(),
                               nadir_size=self.v_nadir_size.get().strip(), nadir_rotation=self.v_nadir_rot.get().strip(),
                               workers=self.v_workers.get().strip(), template=self._template_for_settings(),
                               thumb=self.v_thumb.get().strip(), browse_thumb=getattr(self, "_qb_size", 240),
                               merge_add=self.v_merge_add.get(), colw=self.colw,
                               out=self._out_for_settings()), f, indent=2)
        except Exception:
            pass                           # read-only location: simply do not remember

    def _sync_template(self):
        global OVERVIEW_TEMPLATE
        OVERVIEW_TEMPLATE = self.v_template.get().strip()

    def _template_for_settings(self):
        t = self.v_template.get().strip()
        if not t:
            return ""
        try:
            rel = os.path.relpath(os.path.normpath(t), APP_DIR)
            if not rel.startswith("..") and not os.path.isabs(rel):
                return rel
        except ValueError:
            pass
        return os.path.normpath(t)

    def open_overview(self):
        idx = os.path.join(self.v_out.get().strip(), "index.html")
        if os.path.isfile(idx):
            webbrowser.open(pathlib.Path(os.path.abspath(idx)).as_uri())
        else:
            messagebox.showinfo("Overview page", "There is no index.html yet - use More -> Rebuild overview page.")

    def rebuild_overview(self, then_open=False):
        """Write index.html of the output folder again (new template / new groups) in the background.
        It is also written automatically after every conversion, change and delete."""
        out = self.v_out.get().strip()
        if not out or not os.path.isdir(out):
            return

        def go():
            try:
                n = write_overview(out)
                self.events.put(("log", None, f"index.html rewritten ({n} picture(s))", ""))
                if then_open:
                    webbrowser.open(pathlib.Path(os.path.abspath(os.path.join(out, "index.html"))).as_uri())
            except Exception as e:  # noqa: BLE001
                self.events.put(("log", None, f"index.html not written: {e}", ""))
        threading.Thread(target=go, daemon=True).start()

    def _out_for_settings(self):
        """Folders below the exe are stored relative, so the whole folder can be moved or copied."""
        out = os.path.normpath(self.v_out.get())
        try:
            rel = os.path.relpath(out, APP_DIR)
            if not rel.startswith("..") and not os.path.isabs(rel):
                return rel
        except ValueError:                  # other drive
            pass
        return out

    def say(self, msg):
        self.log.config(state="normal"); self.log.insert("end", msg + "\n"); self.log.see("end")
        self.log.config(state="disabled")

    # ------------------------------------------------------------------ list
    def _refresh_empty(self):
        if self.jobs:
            self.empty.config(text="")                 # shrink it first: a big label that is only unmapped can leave a white ghost
            self.empty.update_idletasks()
            self.empty.place_forget()
        else:
            self.empty.config(text=self.empty_text)
            self.empty.place(relx=0.5, rely=0.45, anchor="center")

    def _add_row(self, name, typ, status, job):
        vals = {c[0]: "" for c in COLS[1:]}
        vals.update(type=typ, status=status)
        iid = self.tree.insert("", "end", text=name, values=[vals[c[0]] for c in COLS[1:]])
        self.jobs[iid] = job
        if self._blank is not None:
            self.tree.item(iid, image=self._blank)
        self._refresh_row(iid)
        self._refresh_empty()
        self._reorder_later()
        return iid

    def _refresh_row(self, iid):
        """Type / start view / groups columns of a converted package, read from its pano.json."""
        job = self.jobs.get(iid)
        if not job or not job.get("pkg"):
            return
        try:
            m = read_meta(job["pkg"])
        except Exception:  # noqa: BLE001
            return
        vv = view_values(m)
        job["groups"] = groups_of(m)
        for col, val in (("title", str(m.get("title") or "")), ("type", type_label(m)),
                         ("yaw", "–" if vv is None else fmt_deg(vv[0])),
                         ("tilt", "–" if vv is None else fmt_deg(vv[1])), ("fov", "–" if vv is None else fmt_deg(vv[2])),
                         ("ev", "auto" if m.get("viewExposure") is None else f"{m['viewExposure']:+g}".replace("+0", "0")),
                         ("group", ", ".join(job["groups"])), ("date", str(m.get("date") or ""))):
            self.tree.set(iid, col, val)
        self._queue_thumb(iid)
        self._reorder_later()

    # ---- sorting, live search
    def sort_by(self, col):
        self.sort_rev = (not self.sort_rev) if col == self.sort_col else False
        self.sort_col = col
        self.bar.mark(col, self.sort_rev)
        self._reorder()

    def _cell(self, iid, col):
        return str(self.tree.item(iid, "text")) if col == "#0" else str(self.tree.set(iid, col))

    def _reorder_later(self):
        if not self._reorder_pending:
            self._reorder_pending = True
            self.root.after(120, self._reorder)

    def _reorder(self):
        """Show the rows that match the search fields, in the chosen sort order (hidden rows are detached, not deleted)."""
        self._reorder_pending = False
        ids = list(self.jobs)
        filt = self.bar.filters()
        vis = [i for i in ids if row_matches(filt, {c: self._cell(i, c) for c in filt})]
        if self.sort_col:
            vis.sort(key=lambda i: sort_key(self.sort_col, self._cell(i, self.sort_col)), reverse=self.sort_rev)
        else:
            place = {n: i for i, n in enumerate(self._page_rows()[1])}
            vis.sort(key=lambda i: place.get(self._page_name(i), len(place)))           # pictures not converted yet: last
        self._order_note()
        shown = set(vis)
        hidden = [i for i in ids if i not in shown]
        gone = [i for i in hidden if i in self.tree.selection()]
        if gone:                                                    # a hidden row must not stay selected (Apply / Delete would still reach it)
            self.tree.selection_remove(*gone)
        for iid in hidden:
            self.tree.detach(iid)
        for n, iid in enumerate(vis):
            self.tree.move(iid, "", n)
        self.status_filter_note(len(vis), len(ids))

    # ---- order of the overview page (order.json): rows are moved with the mouse or Alt + arrow keys
    def _page_name(self, iid):
        """Folder name of a converted picture in the current output folder, else None."""
        pkg = self.jobs[iid].get("pkg")
        if not pkg or os.path.normcase(os.path.dirname(os.path.abspath(pkg))) != os.path.normcase(os.path.abspath(self.v_out.get().strip())):
            return None
        return os.path.basename(pkg)

    def _page_rows(self):
        """(saved order, names as the page shows them, {name: section}); section 0 = without a group, then the groups.
        A picture in several groups is listed in the first of them."""
        out = self.v_out.get().strip()
        groups = {}
        for iid, job in self.jobs.items():
            n = self._page_name(iid)
            if n:
                groups[n] = job.get("groups") or []
        order = overview.page_order(groups, overview.load_order(out))
        rank = {g: i + 1 for i, g in enumerate(overview.sort_groups([g for gs in groups.values() for g in gs], overview.load_groups_file(out)))}
        section = {n: min((rank[g] for g in gs), default=0) for n, gs in groups.items()}
        return order, sorted(order, key=lambda n: section[n]), section

    def _order_note(self):
        if self.sort_col:
            name = next(c[1] for c in COLS if c[0] == self.sort_col)
            self.l_order.config(text=f"Sorted by {name} (this list only)")
            self.b_usesort.pack(side="right", padx=(0, 6))
            self.b_pageorder.pack(side="right", padx=(0, 6))
        else:
            self.b_usesort.pack_forget()
            self.b_pageorder.pack_forget()
            self.l_order.config(text="Order of the overview page: drag rows, or Alt + ↑ / ↓")

    def _order_menu_state(self):
        m, rows = self._order_menu, any(self._page_name(i) for i in self.jobs)
        can = "normal" if rows and not self.sort_col and self._movable() else "disabled"
        for i, st in ((0, "normal" if self.sort_col else "disabled"), (1, can), (2, can),
                      (3, "normal" if self._order_undo else "disabled"),
                      (5, "normal" if self.sort_col and rows else "disabled"),
                      (6, "normal" if overview.load_order(self.v_out.get().strip()) else "disabled")):
            m.entryconfigure(i, state=st)

    def show_page_order(self):
        self.sort_col, self.sort_rev = None, False
        self.bar.mark(None, False)
        self._reorder()

    def _save_order(self, names, undo=True):
        out = self.v_out.get().strip()
        old = overview.load_order(out)
        try:
            overview.save_order(out, names)
        except OSError as e:
            messagebox.showerror("Page order", f"The order could not be saved:\n{e}")
            return False
        if undo:
            self._order_undo = self._order_undo[-49:] + [(out, old)]
        self._reorder()
        self._overview_later()
        return True

    def _overview_later(self):
        """index.html is written once, shortly after the last of several moves."""
        if self._ov_after:
            self.root.after_cancel(self._ov_after)

        def go():
            self._ov_after = None
            self.rebuild_overview()
        self._ov_after = self.root.after(800, go)

    def undo_order(self):
        while self._order_undo:
            out, old = self._order_undo.pop()
            if os.path.normcase(out) == os.path.normcase(self.v_out.get().strip()):
                if self._save_order(old, undo=False):
                    self.status.config(text="Last move undone.")
                break
        return "break"

    def use_sorting(self):
        """The order the list has now (all pictures, also those hidden by a search) becomes the order of the page."""
        if not self.sort_col:
            return
        rows = sorted(self.jobs, key=lambda i: sort_key(self.sort_col, self._cell(i, self.sort_col)), reverse=self.sort_rev)
        names = list(dict.fromkeys(n for n in map(self._page_name, rows) if n))
        if names and self._save_order(names):
            self.show_page_order()
            self.status.config(text="The page now uses this sorting (Ctrl+Z = undo).")

    def reset_order(self):
        if self._save_order([]):
            self.show_page_order()
            self.status.config(text="The page is in the order of the folder names (Ctrl+Z = undo).")

    def group_order(self):
        out = self.v_out.get().strip()
        names = overview.sort_groups([g for i, j in self.jobs.items() if self._page_name(i) for g in j.get("groups") or []],
                                     overview.load_groups_file(out))
        if names:
            GroupOrderDialog(self, out, names)
        else:
            messagebox.showinfo("Order of the groups", "No picture is in a group yet.")

    def _movable(self):
        return [n for n in (self._page_name(i) for i in self.tree.get_children() if i in self.tree.selection()) if n]

    def _drop(self, names, iid, below):
        """Move the pictures `names` above (or below) the row iid."""
        order, shown, section = self._page_rows()
        target = self._page_name(iid)
        gap = shown.index(target) + int(below) if target else len(shown)                # a row that is not converted yet: the end
        new = overview.move_in_order(order, shown, section, names, gap)
        if new == order:
            if len(set(section.values())) > 1:
                self.status.config(text="Not moved: a picture stays inside its group (Order of the groups… moves whole groups).")
            return
        if self._save_order(new):
            self.status.config(text=f"{len(names)} picture(s) moved (Ctrl+Z = undo).")
            for i in self.tree.selection():
                self.tree.see(i)
                break

    def move_rows(self, step):
        """Alt + arrow key: the selected rows one place up / down."""
        names = self._movable()
        if self.sort_col or not names:
            self.status.config(text="Rows can be moved in the page order (button “Show the page order”)." if self.sort_col
                               else "Select converted pictures to move them.")
            return "break"
        rows = list(self.tree.get_children())
        idx = [k for k, i in enumerate(rows) if self._page_name(i) in names]
        k = idx[0] - 1 if step < 0 else idx[-1] + 1
        if 0 <= k < len(rows) and self._page_name(rows[k]):
            self._drop(names, rows[k], step > 0)
        return "break"

    def _drag_press(self, e):
        self._drag_end()
        iid = self.tree.identify_row(e.y)
        if not iid or e.state & 0x0005:                                                 # Shift / Ctrl: ordinary selecting
            return None
        self._drag = dict(iid=iid, y0=e.y, y=e.y, on=False, many=iid in self.tree.selection() and len(self.tree.selection()) > 1)
        if self._drag["many"]:                                                          # keep the selection: it may be dragged
            self.tree.focus_set()
            self.tree.focus(iid)
            return "break"
        return None

    def _drag_move(self, e):
        d = self._drag
        if not d:
            return None
        d["y"] = e.y
        if not d["on"]:
            if abs(e.y - d["y0"]) < 6 * self.sc:
                return "break"
            if self.sort_col or not self._movable():
                self.move_rows(0)                                                       # only says why
                self._drag = None
                return "break"
            d["on"] = True
            self.tree.config(cursor="fleur")
            self._drag_scroll()
        self._drag_line()
        return "break"

    def _drag_target(self):
        """(row, below?) under the mouse."""
        rows = self.tree.get_children()
        y = max(0, min(self._drag["y"], self.tree.winfo_height() - 1))
        iid = self.tree.identify_row(y)
        if not iid:
            return rows[-1], True
        x, y0, w, h = self.tree.bbox(iid)
        return iid, y > y0 + h / 2

    def _drag_line(self):
        iid, below = self._drag_target()
        box = self.tree.bbox(iid)
        if box:
            self.dropline.place(x=0, y=max(0, box[1] + (box[3] if below else 0) - 1), relwidth=1)
        else:
            self.dropline.place_forget()

    def _drag_scroll(self):
        """Scroll while the mouse is held at the upper / lower edge of the list."""
        d = self._drag
        if not d or not d["on"]:
            return
        edge, h = 24 * self.sc, self.tree.winfo_height()
        step = -1 if d["y"] < edge else 1 if d["y"] > h - edge else 0
        if step:
            self.tree.yview_scroll(step, "units")
            self._drag_line()
        self.root.after(90, self._drag_scroll)

    def _drag_release(self, e):
        d = self._drag
        if not d:
            return None
        if d["on"]:
            d["y"] = e.y
            target, names = self._drag_target(), self._movable()
            self._drag_end()
            self._drop(names, *target)
            return "break"
        self._drag_end()
        if d["many"]:                                                                   # a plain click on one of several rows
            self.tree.selection_set(d["iid"])
        return None

    def _drag_end(self):
        self._drag = None
        self.dropline.place_forget()
        self.tree.config(cursor="")

    def status_filter_note(self, shown, total):
        if shown != total and not self.busy:
            self.status.config(text=f"{shown} of {total} shown (search fields under the headings)")
        elif shown == total and self.status.cget("text").endswith("(search fields under the headings)"):
            self.status.config(text="Ready.")

    # ---- thumbnails in the list
    def _thumb_w(self):
        try:
            return max(0, min(480, int(self.v_thumb.get())))
        except ValueError:
            return 0

    def apply_thumb_size(self):
        """Row height and little pictures after the size changed (0 = no pictures)."""
        w = self._thumb_w()
        self._thumbs.clear()
        self._blank = tk.PhotoImage(width=w, height=max(1, w // 2)) if w else None
        ttk.Style().configure("Treeview", rowheight=max(int(20 * self.sc), w // 2 + 4) if w else int(20 * self.sc))
        for iid in self.jobs:
            self.tree.item(iid, image=self._blank if w else "")
            self._queue_thumb(iid)

    def _queue_thumb(self, iid):
        w, job = self._thumb_w(), self.jobs.get(iid)
        if not w or not job or not job.get("pkg"):
            return
        self._thumb_q.put((iid, job["pkg"], w))
        if self._thumb_thread is None:
            self._thumb_thread = threading.Thread(target=self._thumb_worker, daemon=True)
            self._thumb_thread.start()

    def _thumb_worker(self):
        while True:
            iid, pkg, w = self._thumb_q.get()
            try:
                im = list_thumb(pkg, w)
            except Exception:  # noqa: BLE001
                continue
            self.events.put(("thumb", iid, (im, w), ""))

    def scan_existing(self, verbose=False):
        """List the packages that are already in the output folder (rows with status 'existing')."""
        out = self.v_out.get().strip()
        for iid in [i for i, j in self.jobs.items() if j.get("state") == "existing"]:
            self.tree.delete(iid); del self.jobs[iid]
        known = {os.path.normcase(j["pkg"]) for j in self.jobs.values() if j.get("pkg")}
        n = 0
        for pkg in scan_packages(out):
            if os.path.normcase(pkg) in known:
                continue
            try:
                m = read_meta(pkg)
                details = describe(pkg)
            except Exception:  # noqa: BLE001
                continue
            self._add_row(os.path.basename(pkg), type_label(m), "existing",
                          dict(src=None, pkg=pkg, out=out, state="existing", details=details))
            n += 1
        self._refresh_empty()
        if verbose:
            self.say(f"{n} existing package(s) listed from {out}")
        self._on_select()

    def choose_files(self):
        paths = filedialog.askopenfilenames(title="Choose panoramas (HDR, or ordinary pictures as LDR)",
                                            filetypes=[("Panoramas and pictures", "*.hdr *.pic *.exr *.jpg *.jpeg *.png *.tif *.tiff *.webp"),
                                                       ("HDR images", "*.hdr *.pic *.exr"), ("All files", "*.*")])
        if paths:
            self.add_files(list(paths))

    def browse_preview(self):
        """quick preview: pick pictures by their thumbnails (HDR files too), then add them to the list"""
        import quickbrowse
        if getattr(self, "_qb", None) is not None and self._qb.winfo_exists():
            self._qb.lift()
            return
        w = self._qb = tk.Toplevel(self.root)
        w.title("Add images – quick preview")
        w.geometry("1000x680")
        start = getattr(self, "_qb_dir", None) or os.path.expanduser("~")

        def take(paths):
            self._qb_dir = b.dir
            self.add_files(paths)
            self.say(f"{len(paths)} picture(s) added from the quick preview")

        b = self._qb_browser = quickbrowse.ThumbBrowser(w, on_open=take, exts=EXTS, start_dir=start, packages=False,
                                                        open_text="Add selected to the list",
                                                        size=getattr(self, "_qb_size", quickbrowse.TW))
        b.pack(fill="both", expand=True, padx=10, pady=10)
        ttk.Label(w, text="Click = select (Ctrl / Shift for several) · double-click = add one · folders: double-click to open",
                  style="Hint.TLabel").pack(anchor="w", padx=10, pady=(0, 8))
        w.protocol("WM_DELETE_WINDOW", lambda: (setattr(self, "_qb_dir", b.dir), w.destroy()))

    def pick_out(self):
        d = filedialog.askdirectory(title="Save to", initialdir=self.v_out.get() if os.path.isdir(self.v_out.get()) else APP_DIR)
        if d:
            self.v_out.set(os.path.normpath(d))
            self.scan_existing()

    def _on_drop(self, event):
        self.empty.config(fg="#888888")
        self.add_files(list(self.root.tk.splitlist(event.data)))

    def _defaults(self):
        """The conversion defaults (Options menu) as a dict, or None after telling the user what is wrong."""
        try:
            ev = parse_ev(self.v_ev.get())
            width = 10 ** 9 if self.v_width.get().strip().lower() == "original" else int(self.v_width.get())
            if width < 256:
                raise ValueError("max width is too small")
        except ValueError as e:
            messagebox.showerror("Defaults", f"Please check the defaults (Options → Defaults for new images): {e}")
            return None
        nadir = self.v_nadir.get().strip() or None
        try:
            nadir_size, nadir_rot, nadir_level = parse_nadir(self.v_nadir_size.get(), self.v_nadir_rot.get(), self.v_nadir_level.get())
            if nadir and not os.path.isfile(nadir):
                raise ValueError(f"the nadir patch file does not exist: {nadir}")
        except ValueError as e:
            messagebox.showerror("Defaults", f"Please check the nadir patch (Options → Defaults for new images): {e}")
            return None
        return dict(ev=ev, width=width, ref=self.v_ref.get(), nadir=nadir, nadir_level=nadir_level,
                    nadir_size=nadir_size, nadir_rotation=nadir_rot)

    def _row_of_pkg(self, pkg):
        """The list row of a package folder (a new 'existing' row if it is not listed)."""
        for iid, j in self.jobs.items():
            if j.get("pkg") and os.path.normcase(os.path.abspath(j["pkg"])) == os.path.normcase(os.path.abspath(pkg)):
                return iid
        m = read_meta(pkg)
        return self._add_row(os.path.basename(pkg), type_label(m), "existing",
                             dict(src=None, pkg=pkg, out=os.path.dirname(pkg), state="existing", details=describe(pkg)))

    def replace_picture(self, iid, src):
        """Convert `src` as the new picture of the package in row `iid` (its title, start view, groups … stay)."""
        job = self.jobs.get(iid)
        d = self._defaults()
        if not job or not job.get("pkg") or d is None:
            return
        if job.get("state") in ("queued", "working"):
            messagebox.showinfo("Replace picture", "This picture is being converted right now - please wait.")
            return
        job.update(src=src, replace=job["pkg"], width=d["width"], ref=d["ref"], frame=None, nadir=d["nadir"],
                   nadir_level=d["nadir_level"], nadir_size=d["nadir_size"], nadir_rotation=d["nadir_rotation"])
        self.say(f"{os.path.basename(job['pkg'])}: new picture from {os.path.basename(src)}")
        self._enqueue(iid)

    def replace_dialog(self):
        """More ▸ Replace picture…: one HDR / EXR, or the exposures of a bracket series (merged first)."""
        sel = self._selected_all()
        if len(sel) != 1 or not sel[0][1].get("pkg"):
            return
        iid, job = sel[0]
        ps = filedialog.askopenfilenames(title=f"New picture for {os.path.basename(job['pkg'])} - one HDR, or the exposures of a bracket series",
                                         filetypes=[("HDR or exposures", "*.hdr *.pic *.exr *.jpg *.jpeg *.tif *.tiff *.png"),
                                                    ("All files", "*.*")])
        if not ps:
            return
        ps = [os.path.abspath(p) for p in ps]
        hdr = [p for p in ps if not p.lower().endswith(BRACKET_EXTS)]
        if len(ps) == 1:
            self.replace_picture(iid, ps[0])
        elif hdr:
            messagebox.showinfo("Replace picture", "Please choose either one HDR / EXR file or the exposures of one bracket series.")
        else:
            MergeDialog(self, ps, replace_iid=iid)

    def add_files(self, paths):
        try:
            ev = parse_ev(self.v_ev.get())
            width = 10 ** 9 if self.v_width.get().strip().lower() == "original" else int(self.v_width.get())
            if width < 256:
                raise ValueError("max width is too small")
        except ValueError as e:
            messagebox.showerror("Defaults", f"Please check the defaults (Options → Defaults for new images): {e}")
            return
        out = self.v_out.get().strip()
        if not out:
            messagebox.showerror("Save to", "Please choose where to save the packages.")
            return
        nadir = self.v_nadir.get().strip() or None
        try:
            nadir_size, nadir_rot, nadir_level = parse_nadir(self.v_nadir_size.get(), self.v_nadir_rot.get(), self.v_nadir_level.get())
            if nadir and not os.path.isfile(nadir):
                raise ValueError(f"the nadir patch file does not exist: {nadir}")
        except ValueError as e:
            messagebox.showerror("Defaults", f"Please check the nadir patch (Options → Defaults for new images): {e}")
            return
        files, ignored = expand_inputs(paths)
        for p in ignored:
            self.say(f"ignored (not a picture): {p}")
        # a picture that already has a package (same name): give that package the new picture instead of a copy
        dups = [(p, os.path.join(out, convert.safe_name(os.path.splitext(os.path.basename(p))[0]))) for p in files]
        dups = [(p, d) for p, d in dups if os.path.isfile(os.path.join(d, "pano.json"))]
        if dups:
            names = ", ".join(os.path.basename(d) for _p, d in dups[:6]) + (" …" if len(dups) > 6 else "")
            ans = messagebox.askyesnocancel(
                "Already in the list",
                f"{len(dups)} picture(s) already have a package: {names}\n\n"
                "Yes = replace their pictures (title, start view, groups … stay)\n"
                "No = add them as new packages (name_2 …)\n"
                "Cancel = leave them out")
            if ans is None or ans:
                files = [p for p in files if p not in {q for q, _d in dups}]
            if ans:
                for p, d in dups:
                    self.replace_picture(self._row_of_pkg(d), p)
        self._save_settings()
        undecided = []
        for p in files:
            try:
                size = convert.peek_size(p)
            except Exception:  # noqa: BLE001
                size = None
            job = dict(src=p, out=out, ev=ev, width=width, ref=self.v_ref.get(), frame=None, pkg=None, size=size,
                       layout="cube" if self.v_cube.get() else "equirect", turn=self.v_turn_new.get(),
                       state="queued", proj="spherical", hfov=None, vfov=None, details="",
                       nadir=nadir, nadir_level=nadir_level, nadir_size=nadir_size, nadir_rotation=nadir_rot)
            if size and not is_2to1(*size):                 # not a plain 2:1 sphere: the user says what it is
                job["state"], job["proj"] = "needs_type", "flat"
                iid = self._add_row(os.path.basename(p), "?", "choose type", job)
                undecided.append(iid)
            else:
                iid = self._add_row(os.path.basename(p), "Sphere 360°×180°", "waiting", job)
                self._enqueue(iid)
        if undecided:
            self.tree.selection_set(undecided)
            self.say(f"{len(undecided)} image(s) are not 2:1 - choose the picture type on the right, then Convert.")

    def _ensure_workers(self):
        """Start as many conversion threads as configured (raising the number takes effect at once, lowering it at the next start)."""
        try:
            want = max(1, min(6, int(self.v_workers.get())))
        except ValueError:
            want = default_workers()
        while self._nworkers < want:
            self._nworkers += 1
            threading.Thread(target=self._worker, daemon=True).start()

    def _enqueue(self, iid):
        self._ensure_workers()
        self.jobs[iid]["state"] = "queued"
        self.tree.set(iid, "status", "waiting")
        self.busy += 1
        self.todo.put(iid)
        self._busy_on()
        self.status.config(text=f"{self.busy} file(s) in the queue…")

    # ------------------------------------------------------------------ selection / inspector
    def _selected_all(self):
        return [(i, self.jobs[i]) for i in self.tree.selection() if i in self.jobs]

    def _selected(self):
        sel = self._selected_all()
        return sel[0] if sel else (None, None)

    def _job_meta(self, job):
        """(projection, hfov, vfov, start EV, (width, height)) of a list entry."""
        if job.get("pkg"):
            try:
                m = read_meta(job["pkg"])
                return m.get("projection", "spherical"), m.get("hfov"), m.get("vfov"), m.get("viewExposure"), (m["width"], m["height"])
            except Exception:  # noqa: BLE001
                pass
        return job.get("proj", "spherical"), job.get("hfov"), job.get("vfov"), job.get("ev"), job.get("size")

    def _on_select(self, _e=None):
        sel = self._selected_all()
        busy = False
        self._n_pkg = self._n_view = self._n_turn = 0
        if not sel:
            self.body.pack_forget()
            self.l_title.config(text="Nothing selected")
            self.l_note.config(text="Add images, or select an entry of the list.")
            self.l_info.config(text="")
            self.v_proj.set("spherical"); self.v_h.set(""); self.v_v.set(""); self.v_sel_ev.set("")
            for var in (self.v_yaw, self.v_tilt, self.v_fov, self.v_title, self.v_date):
                var.set("")
            self._gstate, self._gbase = {}, {}
            self._render_groups()
            self._type_changed()
            self._enable(False, False, False)
            return
        self.body.pack(fill="x")
        iid, job = sel[0]
        proj, h, v, ev, size = self._job_meta(job)
        self.cur_size = size
        self.v_proj.set(proj)
        if proj == "spherical":
            h = h or 360
            v = v or (180 if h >= 359.99 else None)
        elif proj == "cylindrical":
            h, v = h or 360, None
        self.v_h.set("" if h is None else f"{h:g}")
        self.v_v.set("" if v is None else f"{v:g}")
        self.v_sel_ev.set("" if ev is None else f"{ev:g}")
        self._type_changed()
        self._fill_view_groups(sel)
        n = len(sel)
        self.l_title.config(text=self.tree.item(iid, "text") if n == 1 else f"{n} pictures selected")
        busy = any(j.get("state") in ("queued", "working") for _, j in sel)
        state = job.get("state")
        note = ""
        if state == "needs_type" and size:
            note = (f"This image is {size[0]}×{size[1]} ({size[0] / size[1]:.2f}:1), not a 2:1 sphere. "
                    "Tell the viewer what it is, then Convert.")
        elif state == "failed":
            note = "Conversion failed - see the log."
        self.l_note.config(text=note)
        self.l_info.config(text=job.get("details") or "")
        has_pkg = bool(job.get("pkg")) and n == 1
        self.b_apply.config(text="Apply changes" if job.get("pkg") else "Convert" if n == 1 else f"Convert {n}")
        self._enable(not busy, has_pkg, n == 1)

    def _fill_view_groups(self, sel):
        """Start view and groups of the selected packages: a value shown when all agree, empty (= unchanged) when they differ.
        The shown values are remembered (self._base): only what the user changes is applied to the whole selection."""
        metas = []
        for _i, j in sel:
            if j.get("pkg"):
                try:
                    metas.append(read_meta(j["pkg"]))
                except Exception:  # noqa: BLE001
                    pass
        self._n_pkg = len(metas)
        evs = {m.get("viewExposure") for m in metas}
        if len(evs) > 1:                       # different start exposures: empty = unchanged, "auto" = set automatic
            self.v_sel_ev.set("")
            self.l_evhint.config(text="Different in the selection (empty = unchanged, 'auto' = automatic).")
        else:
            self.l_evhint.config(text="0 = as shot · empty = automatic")
        views = [vv for vv in (view_values(m) for m in metas) if vv is not None]
        self._n_view = len(views)
        turn = {turns(m) for m in metas if can_turn(m)}
        self._n_turn = len(turn)
        mixed_turn = len(turn) > 1
        self.v_turn.set("" if mixed_turn else str(int(turn.pop())) if turn else "0")
        self.c_turn.state(["alternate" if mixed_turn else "!alternate"])                # a filled box: different in the selection
        for k, var in enumerate((self.v_yaw, self.v_tilt, self.v_fov)):
            vals = {fmt_deg(v[k]) for v in views}
            var.set(vals.pop() if len(vals) == 1 else "")
        titles, dates = {str(m.get("title") or "") for m in metas}, {str(m.get("date") or "") for m in metas}
        self.v_title.set(titles.pop() if len(titles) == 1 else "")
        self.v_date.set(dates.pop() if len(dates) == 1 else "")
        mixed_td = len({str(m.get("title") or "") for m in metas}) > 1 or len({str(m.get("date") or "") for m in metas}) > 1
        self.l_titlehint.config(text=("Different values in the selection are shown empty (= unchanged). " if mixed_td else "")
                                + "{nr} = number in the folder name (DSC_4093 -> 4093), {name} = folder name. Date: free text, e.g. May 2012."
                                if metas else "")
        every = set()                                           # groups that exist anywhere in this folder: unused names drop out of the list
        for j in self.jobs.values():
            if j.get("pkg"):
                try:
                    every.update(groups_of(read_meta(j["pkg"])))
                except Exception:  # noqa: BLE001
                    pass
        self._gstate = group_states([groups_of(m) for m in metas], every) if metas else {}
        self._gbase = {k: v[1] for k, v in self._gstate.items()}
        self._render_groups()
        self.l_grouphint.config(text="Click = on / off for all selected pictures (▣ = only some have it). "
                                     "A new name: type it, Add." if metas else "")
        mixed = any(len({fmt_deg(v[k]) for v in views}) > 1 for k in range(3))
        if not views:
            self.l_viewhint.config(text="Not for flat pictures." if metas else "")
        elif mixed:
            self.l_viewhint.config(text="Different values in the selection are shown empty (= unchanged). FOV 15–120°.")
        else:
            self.l_viewhint.config(text="Yaw: 0 = middle of the picture, positive = to the right. FOV 15–120°.")
        self._base = dict(proj=self.v_proj.get(), h=self.v_h.get().strip(), v=self.v_v.get().strip(),
                          ev=self.v_sel_ev.get().strip(), yaw=self.v_yaw.get().strip(), tilt=self.v_tilt.get().strip(),
                          fov=self.v_fov.get().strip(), turn=self.v_turn.get(),
                          title=self.v_title.get().strip(), date=self.v_date.get().strip())

    def _enable(self, edit, has_pkg, single):
        for b in self.rb:
            b.config(state="normal" if edit else "disabled")
        for e in (self.e_h, self.e_v, self.e_ev):
            e.config(state="normal" if edit else "disabled")
        for e in self.e_view:
            e.config(state="normal" if edit and self._n_view else "disabled")
        self.c_turn.state(["!disabled" if edit and self._n_turn else "disabled"])      # (config(state=) would clear "different")
        self._groups_on = bool(edit and self._n_pkg)
        self.e_newgroup.config(state="normal" if self._groups_on else "disabled")
        self.b_newgroup.config(state="normal" if self._groups_on else "disabled")
        for e in (self.e_title, self.e_date):
            e.config(state="normal" if edit and self._n_pkg else "disabled")
        self.b_apply.config(state="normal" if edit else "disabled")
        self.b_prev.config(state="normal" if has_pkg else "disabled")
        self.b_vfile.config(state="normal" if has_pkg else "disabled")
        self.b_more.config(state="normal" if single or edit else "disabled")

    def _type_changed(self):
        p = self.v_proj.get()
        self.f_ang.pack_forget()
        self.l_hint.pack_forget()
        if p not in convert.NO_ANGLES:
            self.f_ang.pack(fill="x", pady=(8, 0))
        sph = p == "spherical"
        for w in (self.l_v, self.e_v, self.l_v2):
            (w.grid if sph else w.grid_remove)()
        self.l_hint.pack(anchor="w", pady=(6, 0))
        self._hint()

    def _hint(self):
        p = self.v_proj.get()
        if p == "flat":
            t = "An ordinary picture, shown as it is (zoom and pan). No angles needed."
        elif p == "angular":
            t = ("Light probe as angular map (e.g. from HDRShop): the whole sphere in a round picture, the middle is straight "
                 "ahead, the rim is straight behind. Shown as a panorama to look around in.")
        elif p == "mirror":
            t = ("Light probe as a photo of a mirror ball: the whole sphere, the back is squeezed into the rim (blurry there). "
                 "Shown as a panorama to look around in.")
        else:
            try:
                h = float(self.v_h.get().replace(",", ".")) if self.v_h.get().strip() else 360.0
            except ValueError:
                h = None
            size = getattr(self, "cur_size", None)
            if p == "cylindrical":
                t = "All around the horizon, the height follows from the aspect ratio."
                if h and size:
                    cover = math.degrees(math.atan(size[1] / size[0] * math.radians(h) / 2))
                    t = f"Vertical coverage ±{cover:.1f}° (from the aspect ratio). Straight lines stay vertical."
            elif h and h >= 359.99 and self._vfov_full():
                t = "Full panorama 360°×180° (the image should be 2:1)."
            else:
                t = "Partial panorama. Leave Vertical empty if the pixels are square - it then follows from the aspect ratio."
        self.l_hint.config(text=t)

    def _vfov_full(self):
        """Vertical field empty (= follows from 360 deg) or at least 180 deg."""
        t = self.v_v.get().strip().replace(",", ".")
        try:
            return not t or float(t) >= 179.99
        except ValueError:
            return False

    def _read_inspector(self):
        proj = self.v_proj.get()
        def num(s):
            s = s.strip().replace(",", ".")
            return float(s) if s else None
        h, v = num(self.v_h.get()), num(self.v_v.get())
        if proj not in convert.NO_ANGLES and h is None:
            h = 360.0
        if proj == "cylindrical":
            v = None
        if proj in convert.NO_ANGLES:
            h = v = None
        return proj, h, v, parse_ev(self.v_sel_ev.get())

    def apply_selected(self):
        """Not converted yet: start the conversion with the chosen type.  Converted: change what the user edited - type,
        start EV, start view (yaw / tilt / FOV), groups - on ALL selected pictures (pano.json only, in the background with
        the progress bar; the self-contained view.html of every package is rewritten, which takes a moment for large pictures).
        Fields the user did not touch stay as they are in each picture."""
        try:
            proj, h, v, ev = self._read_inspector()
            view_in = dict(yaw=parse_view_field(self.v_yaw.get(), "Yaw"), pitch=parse_view_field(self.v_tilt.get(), "Tilt", -PITCH_MAX, PITCH_MAX),
                           fov=parse_view_field(self.v_fov.get(), "FOV", FOV_MIN, FOV_MAX))
        except ValueError as e:
            messagebox.showerror("Picture type / start EV / view / groups", str(e))
            return
        b = getattr(self, "_base", None) or {}
        type_dirty = (self.v_proj.get(), self.v_h.get().strip(), self.v_v.get().strip()) != (b.get("proj"), b.get("h"), b.get("v"))
        ev_dirty = self.v_sel_ev.get().strip() != b.get("ev")
        view = {}
        for key, var, field in (("yaw", self.v_yaw, "yaw"), ("pitch", self.v_tilt, "tilt"), ("fov", self.v_fov, "fov")):
            if view_in[key] is not None and var.get().strip() != b.get(field):
                view[key] = view_in[key]
        gop = self._group_op()
        groups_dirty = gop is not None
        title_dirty = self.v_title.get().strip() != b.get("title")
        date_dirty = self.v_date.get().strip() != b.get("date")
        turn_dirty = self.v_turn.get() in ("0", "1") and self.v_turn.get() != b.get("turn")
        chg = dict(type=type_dirty, ev=ev_dirty, view=view, gop=gop if groups_dirty else None,
                   turn=self.v_turn.get() == "1" if turn_dirty else KEEP,
                   title=self.v_title.get().strip() if title_dirty else KEEP, date=self.v_date.get().strip() if date_dirty else KEEP)
        todo, meta_jobs = [], []
        for iid, job in self._selected_all():                   # validate everything first: all or nothing
            if job.get("state") in ("queued", "working"):
                continue
            try:
                if job.get("pkg"):
                    m = read_meta(job["pkg"])
                    if type_dirty:
                        convert.normalize_projection(proj, h, v, m["width"], m["height"])
                    meta_jobs.append((iid, job))
                else:
                    w, hh = job.get("size") or (2, 1)
                    convert.normalize_projection(proj, h, v, w, hh)
                    todo.append((iid, job))
            except ValueError as e:
                messagebox.showerror("Picture type", f"{self.tree.item(iid, 'text')}: {e}")
                return
        for iid, job in todo:                                   # not converted yet: queue the conversion
            job.update(proj=proj, hfov=h, vfov=v, ev=ev)
            self.tree.set(iid, "type", type_label(dict(projection=proj, hfov=h, vfov=v)))
            self._enqueue(iid)
        if meta_jobs and not (type_dirty or ev_dirty or view or groups_dirty or title_dirty or date_dirty or turn_dirty):
            self.status.config(text="Nothing changed - edit a field first.")
            meta_jobs = []
        if meta_jobs:
            for iid, job in meta_jobs:
                job["state"] = "working"
                self.tree.set(iid, "status", "applying…")
                self.busy += 1
            self._busy_on()
            self.status.config(text=f"applying to {len(meta_jobs)} picture(s)…")
            threading.Thread(target=self._apply_worker, args=(meta_jobs, (proj, h, v, ev), chg), daemon=True).start()
        self._on_select()

    def _apply_worker(self, items, typ, chg):
        proj, h, v, ev = typ
        outs = set()
        for iid, job in items:
            try:
                kw = {}
                if chg["type"]:
                    kw.update(proj=proj, hfov=h, vfov=v)
                if chg["ev"]:
                    kw["ev"] = ev
                if chg["view"]:
                    kw["view"] = chg["view"]
                if chg["gop"] is not None:
                    kw["groups"] = edit_groups(groups_of(read_meta(job["pkg"])), *chg["gop"])
                if chg["title"] is not KEEP:
                    kw["title"] = expand_title(chg["title"], os.path.basename(job["pkg"]))
                if chg["date"] is not KEEP:
                    kw["date"] = chg["date"]
                if chg["turn"] is not KEEP:
                    kw["turn"] = chg["turn"]
                dropped = apply_meta(job["pkg"], **kw)
                m = read_meta(job["pkg"])
                vv = view_values(m)
                what = [type_label(m)] if chg["type"] else []
                if chg["ev"]:
                    what.append(f"start EV {'auto' if ev is None else ev}")
                if chg["view"]:
                    what.append("start view " + ("(flat: unchanged)" if vv is None else "/".join(fmt_deg(x) for x in vv)))
                if chg["gop"] is not None:
                    what.append("groups: " + (", ".join(groups_of(m)) or "none"))
                if chg["title"] is not KEEP:
                    what.append(f"title: {m.get('title')}")
                if chg["turn"] is not KEEP:
                    what.append("turns slowly at the start" if turns(m) else "does not turn")
                if chg["date"] is not KEEP:
                    what.append(f"date: {m.get('date') or 'none'}")
                self.events.put(("log", iid, f"{os.path.basename(job['pkg'])}: " + ", ".join(what)
                                 + " (pano.json only, no re-encoding)"
                                 + (" - the stored start view was reset" if dropped else ""), ""))
                outs.add(job.get("out"))
                job["state"] = "done"
                self.events.put(("status", iid, "done", describe(job["pkg"])))
            except Exception as e:  # noqa: BLE001
                job["state"] = "failed"
                self.events.put(("log", iid, traceback.format_exc(), ""))
                self.events.put(("status", iid, "FAILED", str(e)))
        for o in outs:
            try:
                if o:
                    write_overview(o)
            except Exception as e:  # noqa: BLE001
                self.events.put(("log", None, f"  (index.html not written: {e})", ""))

    def _more_menu(self):
        sel = self._selected_all()
        m = self.menu
        m.delete(0, "end")
        pk = [j for _, j in sel if j.get("pkg")]
        busy = any(j.get("state") in ("queued", "working") for _, j in sel)
        multi = len(sel) > 1
        m.add_command(label="Open package folder" + ("s" if multi else ""), command=self.open_folder,
                      state="normal" if pk else "disabled")
        can_frame = len(sel) == 1 and bool(sel[0][1].get("src")) and not busy and self.v_proj.get() == "spherical"
        m.add_command(label="Edit 2:1 frame…", command=self.edit_frame, state="normal" if can_frame else "disabled")
        m.add_command(label="Replace picture… (HDR or brackets)", command=self.replace_dialog,
                      state="normal" if len(sel) == 1 and pk and not busy else "disabled")
        m.add_command(label=f"Delete {len(pk)} pictures…" if len(pk) > 1 else "Delete…", command=self.delete_selected,
                      state="normal" if pk and not busy else "disabled")
        m.add_command(label="Add nadir patch…", command=self.add_nadir, state="normal" if pk and not busy else "disabled")
        has_bak = any(os.path.isdir(os.path.join(j["pkg"], convert.NADIR_BACKUP)) for j in pk)
        m.add_command(label="Remove nadir patch", command=self.remove_nadir, state="normal" if has_bak and not busy else "disabled")
        m.add_separator()
        m.add_command(label="Rebuild overview page (index.html)", command=lambda: self.rebuild_overview(True))
        m.add_command(label="Open overview page", command=self.open_overview)
        m.add_separator()
        m.add_command(label="Refresh list", command=lambda: self.scan_existing(True))
        m.add_command(label="Clear finished", command=self.clear_done)
        m.tk_popup(self.b_more.winfo_rootx(), self.b_more.winfo_rooty() + self.b_more.winfo_height())

    # ------------------------------------------------------------------ actions
    def open_preview(self):
        iid, job = self._selected()
        if job and job.get("pkg"):
            ref = os.path.exists(os.path.join(job["pkg"], "reference.hdr"))
            webbrowser.open(self.preview.url(job["pkg"], ref))

    def open_viewer_file(self):
        iid, job = self._selected()
        if job and job.get("pkg"):
            try:
                path = make_view_html(job["pkg"])          # always fresh (picks up changes)
                webbrowser.open(pathlib.Path(path).as_uri())
            except Exception as e:  # noqa: BLE001
                messagebox.showerror("view.html", str(e))

    def open_folder(self):
        pkgs = [j["pkg"] for _, j in self._selected_all() if j.get("pkg")]
        if len(pkgs) > 6:
            messagebox.showinfo("Open package folders", f"{len(pkgs)} folders are selected - that would open too many windows. "
                                "Select up to 6, or open the output folder.")
            return
        for p in pkgs:
            open_path(p)

    def edit_frame(self):
        iid, job = self._selected()
        if not (job and job.get("src")):
            return
        size = job.get("size")
        if not size:
            try:
                size = convert.peek_size(job["src"])
            except Exception as e:  # noqa: BLE001
                messagebox.showerror("Frame", str(e))
                return
        FrameEditor(self, job["src"], size, lambda fr, i=iid: self._frame_chosen(i, fr))

    def _start_pkg_job(self, items, label, func):
        """Run func(job, log) for the given (iid, job) list in the background; progress bar + per-row status."""
        for iid, job in items:
            job["state"] = "working"
            self.tree.set(iid, "status", label)
            self.busy += 1
        self._busy_on()
        self.status.config(text=f"{label} {len(items)} picture(s)…")
        threading.Thread(target=self._pkg_worker, args=(items, func), daemon=True).start()
        self._on_select()

    def _pkg_worker(self, items, func):
        outs = set()
        for iid, job in items:
            try:
                func(job, lambda m, i=iid: self.events.put(("log", i, m, "")))
                make_view_html(job["pkg"])
                outs.add(job.get("out"))
                job["state"] = "done"
                self.events.put(("status", iid, "done", describe(job["pkg"])))
            except Exception as e:  # noqa: BLE001
                job["state"] = "failed"
                self.events.put(("log", iid, f"{os.path.basename(job['pkg'])}: {e}\n" + traceback.format_exc(), ""))
                self.events.put(("status", iid, "FAILED", str(e)))
        for o in outs:
            try:
                if o:
                    write_overview(o)
            except Exception as e:  # noqa: BLE001
                self.events.put(("log", None, f"  (index.html not written: {e})", ""))

    def _pkg_items(self):
        return [(i, j) for i, j in self._selected_all() if j.get("pkg") and j.get("state") not in ("queued", "working")]

    def add_nadir(self):
        items = self._pkg_items()
        if not items:
            return

        def go(fn, level, size, rot):
            def one(job, log):
                log(f"{os.path.basename(job['pkg'])}: adding the nadir patch…")
                convert.add_nadir_to_package(job["pkg"], fn, level, size, rot, log=log)
            self._start_pkg_job(items, "patching…", one)
        NadirDialog(self, len(items), go)

    def remove_nadir(self):
        items = [(i, j) for i, j in self._pkg_items() if os.path.isdir(os.path.join(j["pkg"], convert.NADIR_BACKUP))]
        if not items:
            return
        if not messagebox.askyesno("Remove nadir patch", f"Bring back the pictures from before the nadir patch ({len(items)})?\n"
                                   "Title, start exposure and start view stay as they are now."):
            return

        def one(job, log):
            convert.restore_nadir_backup(job["pkg"])
            log(f"{os.path.basename(job['pkg'])}: nadir patch removed (backup restored)")
        self._start_pkg_job(items, "restoring…", one)

    def _frame_chosen(self, iid, frame):
        job = self.jobs[iid]
        full = dict(proj="spherical", hfov=None, vfov=None)
        if job.get("state") == "needs_type":
            job.update(frame=frame, **full)
            self.say(f"{os.path.basename(job['src'])}: frame {frame['w']}x{frame['h']} at ({frame['x']}, {frame['y']})")
            self.tree.set(iid, "type", "Sphere 360°×180°")
            self._enqueue(iid)
        else:                                               # already converted: make a new package
            new = self._add_row(os.path.basename(job["src"]), "Sphere 360°×180°", "waiting",
                                dict(job, frame=frame, pkg=None, state="queued", details="", **full))
            self._enqueue(new)
        self._on_select()

    def delete_selected(self, ask=True):
        """Move the selected package folders to the Recycle Bin, drop them from the list and from index.html."""
        items = [(i, j) for i, j in self._selected_all() if j.get("pkg")]
        if not items or any(j.get("state") in ("queued", "working") for _, j in self._selected_all()):
            return
        ok_items, bad, extras, total_n, total_size = [], [], [], 0, 0
        for iid, job in items:
            pkg, out = job["pkg"], job.get("out") or self.v_out.get()
            problem, n, size, extra = package_info(pkg, out)
            if problem:
                bad.append(f"{os.path.basename(pkg)}: {problem}")
                continue
            ok_items.append((iid, job, pkg, out, n, size))
            total_n += n
            total_size += size
            extras += [f"{os.path.basename(pkg)}/{x}" for x in extra]
        if bad:
            messagebox.showerror("Delete", "Refusing to delete:\n" + "\n".join(bad) + ("\n\nThe others are not deleted either." if ok_items else ""))
            return
        names = [os.path.basename(x[2]) for x in ok_items]
        if ask:
            warn = (f"\n\nNote: it also contains {len(extras)} file(s) that the converter did not create:\n  "
                    + "\n  ".join(extras[:8]) + ("\n  …" if len(extras) > 8 else "")) if extras else ""
            listing = "\n".join(names[:12]) + (f"\n… and {len(names) - 12} more" if len(names) > 12 else "")
            what = "this panorama" if len(names) == 1 else f"these {len(names)} panoramas"
            if not messagebox.askyesno(
                    "Delete panorama" + ("s" if len(names) > 1 else ""),
                    f"Move {what} to the Recycle Bin?\n\n{listing}\n\n"
                    f"{total_n} file(s), {total_size / 1e6:.1f} MB{warn}\n\n"
                    "They are removed from the list and from the overview index.html.\n"
                    "The original .hdr/.exr files and anything already uploaded to a server are NOT touched.\n"
                    "You can restore the folders from the Recycle Bin.", icon="warning", default="no"):
                return
        outs, deleted, failed = set(), 0, []
        for iid, job, pkg, out, n, size in ok_items:
            name = os.path.basename(pkg)
            if not move_to_recycle_bin(pkg) or os.path.exists(pkg):
                failed.append(name)
                continue
            for token, folder in list(self.preview.packages.items()):
                if os.path.normcase(folder) == os.path.normcase(pkg):
                    self.preview.packages.pop(token, None)
                    self.preview.secrets.pop(token, None)
            self.tree.delete(iid)
            del self.jobs[iid]
            outs.add(out)
            deleted += 1
            self.say(f"{name}: moved to the Recycle Bin ({n} files, {size / 1e6:.1f} MB)")
        self._refresh_empty()
        if failed:
            messagebox.showerror("Delete", "Could not move to the Recycle Bin (is a file open in another program?):\n"
                                 + "\n".join(failed) + (f"\n\n{deleted} other picture(s) were deleted." if deleted else "\nNothing was deleted."))
        if outs:
            self.say(f"{deleted} picture(s) deleted; index.html updated")
            threading.Thread(target=lambda: [write_overview(o) for o in outs], daemon=True).start()
        self._on_select()

    def clear_done(self):
        for iid in list(self.jobs):
            if self.jobs[iid].get("state") in ("done", "failed"):
                self.tree.delete(iid); del self.jobs[iid]
        self.scan_existing()

    def _close(self):
        if self.busy and not messagebox.askyesno("Quit", "A conversion is still running. Quit anyway?"):
            return
        if self._ov_after:                                   # moved just now: the page is not written yet
            self.root.after_cancel(self._ov_after)
            self._ov_after = None
            try:
                write_overview(self.v_out.get().strip())
            except Exception:  # noqa: BLE001
                pass
        self.root.destroy()

    # ------------------------------------------------------------------ background work
    def _worker(self):
        while True:
            iid = self.todo.get()
            job = self.jobs.get(iid)
            if not job:
                continue
            job["state"] = "working"
            self.events.put(("status", iid, "working…", ""))
            t0 = time.time()
            try:
                log = lambda m, i=iid: self.events.put(("log", i, m, ""))  # noqa: E731
                common = dict(max_width=job["width"], reference=job["ref"], nadir=job.get("nadir"),
                              nadir_level=job.get("nadir_level", 1.0), nadir_size=job.get("nadir_size", 40.0),
                              nadir_rotation=job.get("nadir_rotation", 0.0), log=log)
                if job.get("replace"):                     # a new picture for an existing package (type, layout, settings stay)
                    pkg = convert.replace_picture(job.pop("replace"), job["src"], **common)
                else:
                    pkg = convert.convert(job["src"], job["out"], view_ev=job["ev"], frame=job.get("frame"),
                                          projection=job.get("proj", "spherical"), hfov=job.get("hfov"), vfov=job.get("vfov"),
                                          layout=job.get("layout", "cube"), **common)
                    if job.get("turn"):
                        apply_meta(pkg, turn=True)
                job["pkg"] = pkg
                details = describe(pkg, time.time() - t0)
                try:
                    make_view_html(pkg)
                    write_overview(job["out"])
                except Exception as e:  # noqa: BLE001
                    self.events.put(("log", iid, f"  (view.html / index.html not written: {e})", ""))
                job["state"] = "done"
                self.events.put(("status", iid, "done", details))
            except Exception as e:  # noqa: BLE001
                job["state"] = "failed"
                self.events.put(("log", iid, traceback.format_exc(), ""))
                self.events.put(("status", iid, "FAILED", str(e)))

    def _pump(self):
        try:
            while True:
                kind, iid, a, b = self.events.get_nowait()
                if kind == "log":
                    self.say(a.rstrip())
                elif kind == "thumb":
                    im, w = a
                    if iid in self.jobs and w == self._thumb_w():
                        self._thumbs[iid] = ImageTk.PhotoImage(im)
                        self.tree.item(iid, image=self._thumbs[iid])
                elif kind == "saved":                                   # start view saved from the browser preview
                    for row, job in self.jobs.items():
                        if job.get("pkg") and os.path.normcase(job["pkg"]) == os.path.normcase(iid):
                            job["details"] = describe(iid)
                            self._refresh_row(row)
                    tail = describe(iid).split(" · ", 3)[-1]
                    self.say(f"{os.path.basename(iid)}: start view saved from the preview - {tail}")
                    self._on_select()
                elif iid in self.jobs:
                    self.tree.set(iid, "status", a)
                    job = self.jobs[iid]
                    job["details"] = b
                    if a in ("done", "FAILED"):
                        if a == "done":
                            self._refresh_row(iid)
                            self._queue_thumb(iid)                 # a replaced picture: new little picture
                        else:
                            self.v_showlog.set(True)
                            self._toggle_log()
                        self.busy -= 1
                        if not self.busy:
                            self._busy_off()
                            self.status.config(text="All done." if a == "done" else "Finished (with errors).")
                        else:
                            self.status.config(text=f"{self.busy} file(s) left…")
                        if a == "done" and len(self.tree.selection()) <= 1:
                            self.tree.selection_set(iid)
                    if iid in self.tree.selection():
                        self._on_select()
        except queue.Empty:
            pass
        self.root.after(100, self._pump)


# ------------------------------------------------------------------ self test (no window)
def selftest(files):
    log_path = os.path.join(tempfile.gettempdir(), "HDRPano-Converter-selftest.log")
    lines = []
    ok = True

    def check(cond, msg):
        nonlocal ok
        lines.append(("OK   " if cond else "FAIL ") + msg)
        ok = ok and bool(cond)

    out = tempfile.mkdtemp(prefix="hdrpano-selftest-")
    try:
        import urllib.request
        lines.append(f"frozen={FROZEN} app_dir={APP_DIR} res_dir={RES_DIR} out={out}")
        check(os.path.exists(os.path.join(RES_DIR, "viewer.html")), "viewer.html present")
        srv = PreviewServer()
        pkgs = []
        for f in files:
            t0 = time.time()
            w, h = convert.peek_size(f)
            pkg = convert.convert(f, out, max_width=2048, reference=False, view_ev=0.0, log=lambda m: lines.append(m))
            pkgs.append(pkg)
            check(True, f"convert {os.path.basename(f)} ({w}x{h}) -> {os.path.basename(pkg)}: {describe(pkg, time.time() - t0)}")
            u = srv.url(pkg, False)
            base, tok = u.split("/viewer.html")[0], u.split("pkg/")[1].split("/")[0]
            for what, path in (("viewer.html", "/viewer.html"), ("pano.json", f"/pkg/{tok}/pano.json"), ("base.webp", f"/pkg/{tok}/base.webp")):
                check(len(urllib.request.urlopen(base + path, timeout=10).read()) > 100, f"http {what}")      # no address with its token in the log
            try:
                urllib.request.urlopen(base + "/../../etc/passwd", timeout=5)
                check(False, "path escape served")
            except Exception:
                check(True, "path escape refused")
            # "Save start view" endpoint: valid request, wrong token, out-of-range values
            import urllib.error
            sec = u.split("save=")[1].split("&")[0]

            def post(body, token=sec):
                req = urllib.request.Request(base + f"/pkg/{tok}/save", data=json.dumps(body).encode(), method="POST",
                                             headers={"Content-Type": "application/json", "X-Save-Token": token})
                try:
                    return urllib.request.urlopen(req, timeout=5).status
                except urllib.error.HTTPError as e:
                    return e.code
            check(post(dict(yaw=33.3, pitch=-5, fov=70, viewExposure=1.25)) == 200, "save start view accepted")
            mm = read_meta(pkg)
            check(mm.get("view") == dict(yaw=33.3, pitch=-5.0, fov=70.0) and mm["viewExposure"] == 1.25,
                  f"pano.json now has view {mm.get('view')} and viewExposure {mm['viewExposure']}")
            check(post(dict(yaw=1, pitch=0, fov=70, viewExposure=0), "wrong") == 403, "wrong token refused (403)")
            check(post(dict(yaw=1, pitch=0, fov=500, viewExposure=0)) == 400, "out-of-range fov refused (400)")
            check(post(dict(yaw="x")) == 400, "garbage refused (400)")
            check(post(dict(yaw=10, pitch=20, fov=150, persp="panini", strength=0.75, shift=0.8, viewExposure=0.5)) == 200,
                  "start view with Panini + shift accepted (fov up to 170)")
            mm = read_meta(pkg)
            check(mm.get("view") == dict(yaw=10.0, pitch=20.0, fov=150.0, persp="panini", strength=0.75, shift=0.8),
                  f"pano.json now has view {mm.get('view')}")
            check(post(dict(yaw=1, pitch=0, fov=150, viewExposure=0)) == 400, "fov 150 without Panini / Piranesi refused (400)")
            check(post(dict(yaw=33.3, pitch=-5, fov=70, viewExposure=1.25)) == 200, "plain start view saved again")
            # a new picture for the package: title / start view / groups stay, the picture files are new
            apply_meta(pkg, title="Replace test", groups=["G1"])
            before = os.path.getmtime(os.path.join(pkg, "base.webp"))
            time.sleep(0.05)
            convert.replace_picture(pkg, f, max_width=1024, log=lambda m: lines.append(m))
            mr = read_meta(pkg)
            check(mr.get("title") == "Replace test" and mr.get("groups") == ["G1"] and mr.get("viewExposure") == 1.25
                  and mr.get("view", {}).get("yaw") == 33.3 and mr["width"] <= 1024
                  and os.path.getmtime(os.path.join(pkg, "base.webp")) > before
                  and not os.path.exists(os.path.join(os.path.dirname(pkg), ".replacing")),
                  f"replace picture: new picture ({mr['width']} px), title / groups / start view kept, no temp folder left")
            vp = make_view_html(pkg)
            v = open(vp, encoding="utf-8").read()
            check("window.__PANO__" in v and "data:image/webp;base64," in v and v.count("<script type=\"module\">") == 1,
                  f"view.html written ({os.path.getsize(vp) / 1e6:.1f} MB, self-contained)")
            check(view_html_current(pkg), "view.html knows its viewer version (current)")
            with open(vp, "r+", encoding="utf-8") as fh:
                old = fh.read().replace("<!-- " + viewer_tag() + " -->", "<!-- viewer-old -->", 1)
                fh.seek(0); fh.write(old); fh.truncate()
            check(not view_html_current(pkg), "view.html from an older viewer is detected (rebuilt with the overview page)")
            make_view_html(pkg)
        n = write_overview(out)
        check(n == len(pkgs) and os.path.exists(os.path.join(out, "index.html")), f"overview index.html with {n} package(s)")
        check(len(scan_packages(out)) == len(pkgs), "scan_packages finds the converted packages")
        # frame editor logic on a cropped, non-2:1 test image
        img = convert.load_hdr_image(files[0])
        H0, W0 = img.shape[:2]
        crop = img[int(H0 * 0.1): int(H0 * 0.1) + int(H0 * 0.85)]
        cp = os.path.join(out, "cropped.hdr")
        convert.save_reference_hdr(crop, cp)
        cw, ch = convert.peek_size(cp)
        check(not is_2to1(cw, ch), f"cropped test image {cw}x{ch} is not 2:1")
        fr = enclosing_frame(cw, ch)
        frame = dict(x=int(round(fr["x"])), y=int(round(fr["y"])), w=int(round(fr["w"] / 2)) * 2, top="fade", bottom="black", sides="edge")
        frame["h"] = frame["w"] // 2
        pkg = convert.convert(cp, out, max_width=2048, view_ev=0.0, frame=frame, log=lambda m: lines.append(m))
        m = read_meta(pkg)
        check(is_2to1(m["width"], m["height"]) and "frame" in m, f"framed package is 2:1 ({m['width']}x{m['height']}) and records the frame")
        # picture types: partial sphere, cylinder, flat - metadata, type labels, change without re-encoding, start views
        for kind, kw, label in (("spherical", dict(hfov=180), "Sphere 180°×76.5°"),   # 180 deg wide, 2000x850 -> 76.5 deg high (square pixels)
                                ("cylindrical", dict(hfov=216), "Cylinder 216°"), ("flat", {}, "Flat")):
            pk = convert.convert(cp, out, max_width=1024, view_ev=0.0, projection=kind, log=lambda m: None, **kw)
            mm = read_meta(pk)
            if kind == "spherical":                                   # expected height follows from the test picture's own aspect
                label = f"Sphere 180°×{mm['vfov']:g}°" if abs(mm["vfov"] - 180 * mm["height"] / mm["width"]) < 0.3 else "?"
            check(mm["projection"] == kind and type_label(mm) == label, f"{kind}: pano.json says {mm['projection']} hfov {mm.get('hfov')} vfov {mm.get('vfov')} -> '{type_label(mm)}'")
        flat_pkg = pk
        for bad in (dict(projection="cylindrical", hfov=400), dict(projection="spherical", hfov=360, vfov=500), dict(projection="cube")):
            try:
                convert.normalize_projection(bad["projection"], bad.get("hfov"), bad.get("vfov"), 2000, 1000)
                check(False, f"invalid {bad} accepted")
            except ValueError:
                check(True, f"invalid {bad} refused")
        sz0 = os.path.getsize(os.path.join(flat_pkg, "base.webp"))
        dropped = apply_meta(flat_pkg, "cylindrical", 200, None, 1.5)
        mm = read_meta(flat_pkg)
        check(mm["projection"] == "cylindrical" and mm["hfov"] == 200 and mm["viewExposure"] == 1.5 and "vfov" not in mm
              and os.path.getsize(os.path.join(flat_pkg, "base.webp")) == sz0, "apply_meta changes type + EV without touching the images")
        srv2 = PreviewServer()
        u2 = srv2.url(flat_pkg, False); b2 = u2.split("/viewer.html")[0]; t2 = u2.split("pkg/")[1].split("/")[0]; s2 = u2.split("save=")[1].split("&")[0]
        apply_meta(flat_pkg, "flat", None, None, 0.0)
        def post2(body):
            req = urllib.request.Request(b2 + f"/pkg/{t2}/save", data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json", "X-Save-Token": s2})
            try:
                return urllib.request.urlopen(req, timeout=5).status
            except urllib.error.HTTPError as e:
                return e.code
        check(post2(dict(zoom=2.5, cx=0.4, cy=0.6, viewExposure=0.5)) == 200 and read_meta(flat_pkg)["view"] == dict(zoom=2.5, cx=0.4, cy=0.6),
              "flat start view (zoom, x, y) is saved")
        check(post2(dict(zoom=999, cx=0.4, cy=0.6, viewExposure=0.5)) == 400, "flat start view out of range refused")
        dropped = apply_meta(flat_pkg, "spherical", 360, None, 0.0)
        check(dropped and "view" not in read_meta(flat_pkg), "changing the type resets a start view that would mean something else")
        # start view (yaw / tilt / FOV), groups: partial changes, bulk helpers
        check(view_values(read_meta(flat_pkg)) == (0.0, 0.0, 90.0), "start view of a package without one = 0 / 0 / 90 (what the viewer starts with)")
        apply_meta(flat_pkg, view=dict(fov=60.0))
        mm = read_meta(flat_pkg)
        check(view_values(mm) == (0.0, 0.0, 60.0) and mm["projection"] == "spherical" and mm["viewExposure"] == 0.0,
              "apply_meta(view=fov) changes only the FOV (type and start EV stay)")
        apply_meta(flat_pkg, view=dict(yaw=190.0, pitch=10.0))
        check(view_values(read_meta(flat_pkg)) == (-170.0, 10.0, 60.0), "yaw wraps to -180..180, FOV kept")
        apply_meta(flat_pkg, groups=["Alpha", "Beta"])
        check(groups_of(read_meta(flat_pkg)) == ["Alpha", "Beta"], "groups stored in pano.json")
        apply_meta(flat_pkg, ev=1.0)
        check(groups_of(read_meta(flat_pkg)) == ["Alpha", "Beta"] and view_values(read_meta(flat_pkg))[2] == 60.0,
              "changing only the start EV keeps groups and start view")
        check(edit_groups(["Alpha", "Beta"], ["Gamma"], ["alpha"]) == ["Beta", "Gamma"] and edit_groups(["A"], ["a", "B"], []) == ["A", "B"],
              "group edit: add / remove, case ignored, no duplicates")
        st_ = group_states([["A", "B"], ["A"]], ["C"])
        check(st_["a"] == ("A", 1) and st_["b"] == ("B", 2) and st_["c"] == ("C", 0) and group_states([], ["X"])["x"][1] == 0,
              "group list of a selection: in all / in some / in none; names come from every picture")
        check(group_states([["Gruppe, mit Komma"]], [])["gruppe, mit komma"][1] == 1 and edit_groups([], ["x, y"], []) == ["x, y"],
              "group names may contain commas (stored as a list, nothing is split)")
        apply_meta(flat_pkg, groups=[])
        check("groups" not in read_meta(flat_pkg), "empty group list removes the entry")
        apply_meta(flat_pkg, "flat", None, None, 0.0)
        apply_meta(flat_pkg, view=dict(fov=40.0))
        check(view_values(read_meta(flat_pkg)) is None and "view" not in read_meta(flat_pkg), "flat pictures have no yaw/tilt/FOV (ignored)")
        apply_meta(flat_pkg, "cylindrical", 216, None, 0.0)
        check(15 <= view_values(read_meta(flat_pkg))[2] <= 90, f"cylinder default FOV {view_values(read_meta(flat_pkg))[2]:.1f}")
        # title / date, list helpers (search, sort, thumbnails)
        apply_meta(flat_pkg, title="Cement Works, Kaltenleutgeben (ID: 4093)", date="May 2012")
        mm = read_meta(flat_pkg)
        check(mm["title"] == "Cement Works, Kaltenleutgeben (ID: 4093)" and mm["date"] == "May 2012" and mm["projection"] == "cylindrical",
              "apply_meta changes title and date only")
        apply_meta(flat_pkg, turn=True)
        check(not turns(read_meta(flat_pkg)) and "autoRotate" not in read_meta(flat_pkg), "turning: not for a partial panorama")
        tm0 = read_meta(pkg)
        apply_meta(pkg, turn=True)
        tm1 = read_meta(pkg)
        apply_meta(pkg, title=tm1["title"])
        check(turns(tm1) and tm1["autoRotate"] == -3 and turns(read_meta(pkg)) and "turns" in describe(pkg), "turning: saved in pano.json, other changes keep it")
        apply_meta(pkg, turn=False)
        check(read_meta(pkg) == tm0, "turning: switched off again, nothing left behind")
        apply_meta(flat_pkg, title="  ", date="")
        mm = read_meta(flat_pkg)
        check(mm["title"] == os.path.basename(flat_pkg) and "date" not in mm, "empty title = folder name, empty date removes it")
        check(merge.series_name([os.path.join("x", "DSC_8578 Panorama_b_1.tif"), os.path.join("x", "DSC_8578 Panorama_b_2.tif")])
              == "DSC_8578 Panorama_b", "single merge is named after the series (DSC_8578 Panorama_b_merged.hdr), not the folder")
        check(expand_title("Zementwerk (ID: {nr}) {name}", "DSC_4093_Panorama_b_merged") == "Zementwerk (ID: 4093) DSC_4093_Panorama_b_merged"
              and expand_title("x{nr}", "tunnel") == "x", "title placeholders {nr} / {name}")
        check(sorted(["DSC_10", "DSC_9", "dsc_100", "DSC_2"], key=lambda t: sort_key("#0", t)) == ["DSC_2", "DSC_9", "DSC_10", "dsc_100"]
              and sorted(["90", "–", "-5", "12.5"], key=lambda t: sort_key("fov", t)) == ["-5", "12.5", "90", "–"],
              "list sort: natural order for names, numbers for yaw / tilt / FOV (– last)")
        check(row_matches({"group": "cem", "title": " ID: 40"}, {"group": "Cement Works", "title": "x (ID: 4093)"})
              and not row_matches({"group": "hall"}, {"group": "Cement"}) and row_matches({}, {"group": "x"}), "list search: text part, any case, all fields")
        lt = list_thumb(flat_pkg, 96)
        check(lt.size == (96, 48) and lt.mode == "RGBA" and os.path.isfile(os.path.join(out, ".thumbcache", os.path.basename(flat_pkg) + ".jpg")),
              "list thumbnail: 96 x 48, cached in .thumbcache")
        # overview page: groups, sections, thumbnails, template
        allp = scan_packages(out)
        apply_meta(allp[0], groups=["Zeta", "Alpha"])
        with open(os.path.join(out, "groups.json"), "w", encoding="utf-8") as gf:
            json.dump({"Zeta": {"text": "Zeta <intro> & more", "order": 1}}, gf)
        n = write_overview(out)
        page = open(os.path.join(out, "index.html"), encoding="utf-8").read()
        nm = urllib.parse.quote(os.path.basename(allp[0]))
        check(page.index(">Zeta<") < page.index(">Alpha<") and "Zeta &lt;intro&gt; &amp; more" in page and page.count(f'href="{nm}/view.html"') == 2
              and page.count('class="c"') == n + 1, f"overview: {n} picture(s), groups in order (Zeta before Alpha), first picture in both, text escaped")
        check(os.path.isfile(os.path.join(out, "thumbs", os.path.basename(allp[0]) + ".jpg")), "overview: thumbnails made")
        # page order: order.json, groups
        names = [os.path.basename(d) for d in allp]
        overview.save_order(out, names[::-1])
        check([x[0] for x in overview.scan(out)] == names[::-1], "page order: order.json turns the pictures around")
        overview.save_group_order(out, ["Alpha", "Zeta"])
        write_overview(out)
        page = open(os.path.join(out, "index.html"), encoding="utf-8").read()
        check(page.index(">Alpha<") < page.index(">Zeta<") and "Zeta &lt;intro&gt;" in page, "page order: groups changed, their text stays")
        overview.save_group_order(out, ["Zeta", "Alpha"])
        overview.save_order(out, [])
        check([x[0] for x in overview.scan(out)] == names and overview.page_order(["x", "B", "a"], ["X"]) == ["x", "a", "B"],
              "page order: without order.json by name, new pictures last")
        sec = dict(a=0, c=0, b=1, d=1, e=1, f=1)
        mv = lambda m, g: "".join(overview.move_in_order("abcdef", "acbdef", sec, m, g))  # noqa: E731
        check([mv("f", 2), mv("f", 0), mv("b", 6), mv("be", 5), mv("c", 0), mv("d", 3)]
              == ["afbcde", "afbcde", "acdefb", "acdbef", "cabdef", "abcdef"], "page order: moved rows stay inside their group")
        tpl = os.path.join(out, "Vorlage ü.html")
        with open(tpl, "w", encoding="utf-8") as tf:
            tf.write('<!-- hdrpano: url="x/{name}/" thumb="t/{name}.png" encoding="cp1252" newline="crlf" -->\n<h1>{{COUNT}} pictures ä</h1>\n'
                     '{{CONTENT}}\n<template id="hdrpano-card"><i>{{TITLE}}|{{URL}}|{{THUMB}}{{#DATE}}|{{DATE}}{{/DATE}}</i></template>\n')
        o2 = os.path.join(out, "o2.html")
        n2 = overview.build(out, o2, tpl)
        raw = open(o2, "rb").read()
        check(n2 == n and b"\r\n" in raw and b"x/" + os.path.basename(allp[0]).encode() + b"/|t/" in raw and b"\xe4" in raw and b"\xc3" not in raw
              and raw.count(b"<i>") == n + 1, "overview: own template (url / thumb patterns, cp1252, CRLF, own card)")
        with open(tpl, "w", encoding="utf-8") as tf:
            tf.write("<h1>no placeholder</h1>")
        try:
            overview.build(out, o2, tpl)
            check(False, "template without {{CONTENT}} accepted")
        except ValueError:
            check(True, "template without {{CONTENT}} refused")
        # bracket merge: synthetic 3-shot series (+-2 EV steps, sRGB-like curve) in a folder with a non-ASCII name
        rng = np.random.default_rng(1)
        H_, W_ = 420, 840
        yy, xx = np.mgrid[0:H_, 0:W_].astype(np.float32)
        scene = 0.02 + 6.0 * (xx / W_) ** 2 * (0.3 + 0.7 * (yy / H_))                 # dark left .. bright right (scene values)
        scene = np.repeat(scene[..., None], 3, axis=2) * np.array([1.0, 0.95, 0.9], np.float32)
        scene *= 1 + 0.15 * rng.random((H_, W_, 1), dtype=np.float32)
        bdir = os.path.join(out, "Brückentest ä")
        os.makedirs(bdir, exist_ok=True)
        shots = []
        for k, ev_ in enumerate((-2, 0, 2)):
            im8 = (convert.srgb_enc(np.clip(scene * 2.0 ** ev_ * 0.5, 0, 1)) * 255 + 0.5).astype(np.uint8)
            fp = os.path.join(bdir, f"shot{k}.png")
            ok_, buf = cv2.imencode(".png", im8[..., ::-1])
            buf.tofile(fp)
            shots.append(fp)
        hdr_out = os.path.join(bdir, "merged.hdr")
        hd = merge.run(shots, step=2.0, align="none", log=lambda m: None)
        merge.C.save_reference_hdr(hd, hdr_out)
        lum_in = scene @ convert.LUM
        lum_out = hd @ convert.LUM
        sel = (lum_in > 0.05) & (lum_in < 3.0)
        ratio = float(np.median(lum_out[sel] / lum_in[sel]))
        check(os.path.exists(hdr_out) and hd.shape == scene.shape, f"merge: 3 shots (non-ASCII folder) -> {hd.shape[1]}x{hd.shape[0]} HDR written")
        scatter = float(np.std(np.log2(np.maximum(lum_out[sel], 1e-6) / (ratio * lum_in[sel]))))
        check(scatter < 0.25, f"merge: scene recovered up to one scale factor (scatter {scatter:.3f} stops)")
        hf = merge.run(shots, step=2.0, align="flow", log=lambda m: None)
        moved = float(np.median(np.abs(np.log2(np.maximum(hf @ convert.LUM, 1e-6)[sel] / np.maximum(lum_out[sel], 1e-6)))))
        check(hf.shape == scene.shape and bool(np.isfinite(hf).all()) and moved < 0.1,
              f"merge with micro-alignment: aligned series stays as it is (median difference {moved:.3f} stops)")
        # batch: two series (named <name>_<number>) + one stray file in a non-ASCII folder
        sdir = os.path.join(out, "Serien ö")
        os.makedirs(sdir, exist_ok=True)
        for name_ in ("Halle A_b", "Halle B_b"):
            for k, fp in enumerate(shots):
                with open(fp, "rb") as src_, open(os.path.join(sdir, f"{name_}_{k}.png"), "wb") as dst_:
                    dst_.write(src_.read())
        with open(shots[0], "rb") as src_, open(os.path.join(sdir, "lonely.png"), "wb") as dst_:
            dst_.write(src_.read())
        groups, skipped = merge.group_series([out])
        names = sorted(g[1] for g in groups if g[0].endswith("Serien ö"))
        check(names == ["Halle A_b", "Halle B_b"] and any(s.endswith("lonely.png") for s in skipped),
              f"batch: series recognised by name_number: {names}, stray file ignored")
        res = merge.run_batch([sdir], step=2.0, align="none", log=lambda m: None)
        check([r[2] for r in res] == ["done", "done"] and all(os.path.exists(r[1]) for r in res),
              "batch: both series merged to <name>_merged.hdr next to the sources")
        res2 = merge.run_batch([sdir], step=2.0, align="none", log=lambda m: None)
        check([r[2] for r in res2] == ["skipped (exists)"] * 2, "batch: existing results are skipped, not overwritten")
        # nadir patch: a FLAT picture (white disc, 400x400 with alpha, non-ASCII path) on the nadir of a 2:1 panorama
        import nadir
        py_, px_ = np.mgrid[0:400, 0:400]
        patch = np.zeros((400, 400, 4), np.uint8)
        patch[((py_ - 199.5) ** 2 + (px_ - 199.5) ** 2) < 200 ** 2] = 255
        pp_ = os.path.join(sdir, "Logo ü.png")
        ok_, buf = cv2.imencode(".png", patch)
        buf.tofile(pp_)
        half = np.zeros((400, 400, 4), np.uint8)
        half[:200] = 255                                              # only the upper half of the picture is opaque
        hp_ = os.path.join(sdir, "Halb.png")
        ok_, buf = cv2.imencode(".png", half)
        buf.tofile(hp_)
        base_ = np.full((H_, W_, 3), 0.5, np.float32)
        white_ = nadir.reference_white(base_)
        pat = nadir.apply_patch(base_, pp_, 1.0, 40, 0, log=lambda m: None)
        check(float(pat[-1, :, 1].min()) / white_ > 0.98 and float(np.abs(pat[:345] - base_[:345]).max()) == 0,
              f"nadir patch (flat, 40 deg): disc on the nadir ({pat[-1, :, 1].min():.3f} vs {white_:.3f}), picture above 30 deg untouched")
        big = nadir.apply_patch(base_, pp_, 1.0, 80, 0, log=lambda m: None)
        check(int((big[:, 0, 1] != 0.5).sum()) > 2 * int((pat[:, 0, 1] != 0.5).sum()) - 3,
              "nadir patch: a larger size covers more of the picture")
        h0 = nadir.apply_patch(base_, hp_, 1.0, 40, 0, log=lambda m: None)
        h180 = nadir.apply_patch(base_, hp_, 1.0, 40, 180, log=lambda m: None)
        y_, mid_ = H_ - 12, W_ // 2
        check(h0[y_, mid_, 1] > 0.9 * white_ and h0[y_, 0, 1] == 0.5 and h180[y_, mid_, 1] == 0.5 and h180[y_, 0, 1] > 0.9 * white_,
              "nadir patch: top of the picture points forward (rotation 0), rotation 180 turns it around")
        pk_ = convert.convert(os.path.join(sdir, "Halle A_b_merged.hdr"), os.path.join(out, "patched"), max_width=800,
                              nadir=pp_, nadir_level=1.0, log=lambda m: None)
        check(read_meta(pk_).get("nadir", {}).get("file") == "Logo ü.png", "nadir patch: convert records it in pano.json")
        pk2_ = convert.convert(os.path.join(sdir, "Halle B_b_merged.hdr"), os.path.join(out, "patched2"), max_width=800,
                               reference=True, log=lambda m: None)
        before_, _m = convert.decode_package(pk2_)
        convert.add_nadir_to_package(pk2_, pp_, 1.0, log=lambda m: None)
        after_, _m = convert.decode_package(pk2_)
        check(read_meta(pk2_).get("nadir", {}).get("file") == "Logo ü.png" and float(after_[-8:, after_.shape[1] // 2 - 3:after_.shape[1] // 2 + 3].mean())
              > float(before_[-8:, before_.shape[1] // 2 - 3:before_.shape[1] // 2 + 3].mean()) * 1.5,
              "nadir patch added to an already converted package (re-encoded, backup kept)")
        convert.restore_nadir_backup(pk2_)
        check("nadir" not in read_meta(pk2_) and not os.path.isdir(os.path.join(pk2_, convert.NADIR_BACKUP)),
              "nadir patch removed again from the package (backup restored)")
    except Exception:  # noqa: BLE001
        ok = False
        lines.append(traceback.format_exc())
    lines.append("SELFTEST " + ("PASSED" if ok else "FAILED"))
    with open(log_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return 0 if ok else 1


def guicheck():
    """The window comes up, drag & drop library included, and closes again; errors end up in a log, not in a dialog."""
    log_path = os.path.join(tempfile.gettempdir(), "HDRPano-Converter-guicheck.log")
    errors = []
    try:
        root = TkinterDnD.Tk()
        root.report_callback_exception = lambda *e: errors.append("".join(traceback.format_exception(*e)))
        App(root)
        root.after(3000, root.destroy)
        root.mainloop()
    except Exception:  # noqa: BLE001
        errors.append(traceback.format_exc())
    with open(log_path, "w", encoding="utf-8") as f:
        print(*errors, "GUICHECK FAILED" if errors else "GUICHECK PASSED", sep="\n", file=f)
    return 1 if errors else 0


def main():
    if "--guicheck" in sys.argv:
        sys.exit(guicheck())
    if "--selftest" in sys.argv:
        sys.exit(selftest([a for a in sys.argv[1:] if a != "--selftest"]))
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)      # crisp text on high-DPI screens
    except Exception:
        pass
    root = TkinterDnD.Tk()
    app = App(root)
    files = [a for a in sys.argv[1:] if not a.startswith("--")]
    if files:                                               # files dropped onto the .exe icon
        root.after(300, lambda: app.add_files(files))
    root.mainloop()


if __name__ == "__main__":
    main()
