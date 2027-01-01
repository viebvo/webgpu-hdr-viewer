"""Convert an HDR panorama (.hdr / .exr) into a compact web package (RGB gain map).
Ordinary pictures (.jpg / .png / .tif / .webp, taken as sRGB) become an LDR package: base.webp only, "gain": null.
Full 360x180 panoramas are stored as a cube map by default (pano.json "cube": {...}, see cubemap.py); --layout equirect
keeps the equirectangular picture.

Package layout (one folder per panorama, never overwritten):
    <out>/<name>/pano.json   metadata (gain range, exposure, viewExposure, sizes, source)
    <out>/<name>/base.webp   SDR base image (viewer's SDR tone map) - also a normal preview
    <out>/<name>/gain.webp   RGB log2 gain map, same resolution

Reconstruction (done in the viewer's shader):
    sdr = srgb_decode(base)
    g   = gainMin + gain^gamma * (gainMax - gainMin)
    hdr = ((sdr + offset) * 2^g - offset) / 2^exposure

Usage:
    .venv/Scripts/python convert.py INPUT [INPUT ...] [--out web] [--max-width 8192]
                                     [--reference] [--ev 0] [--dry-run]

"exposure" in pano.json is the internal encoding exposure (automatic, best precision);
"viewExposure" is the EV the viewer starts with (default 0; null = automatic). It can be changed later
without re-encoding (Studio, or edit pano.json).
"""
import argparse
import datetime
import io
import json
import os
import re
import sys
import time

os.environ.setdefault("OPENCV_IO_ENABLE_OPENEXR", "1")
import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import cubemap  # noqa: E402

LUM = np.array([0.2126, 0.7152, 0.0722], np.float32)
FORMAT = "hdrpano-gainmap"
VERSION = 1

# Defaults chosen by measurement (dev/formatcompare.py, 2026-12-01)
DEFAULTS = dict(base_quality=90, gain_quality=97, gamma=2.0, offset=1 / 64, gain_floor=-0.5,
                webp_method=4)      # libwebp effort 0-6: 4 is ~2x faster than 6 for +1-2.5 % file size (measured 2026-12-03)


LDR_EXTS = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp")


def is_ldr(path):
    return path.lower().endswith(LDR_EXTS)


# ----------------------------------------------------------------- image I/O
def load_hdr_image(path):
    """Return float32 RGB (H, W, 3), linear, non-negative.  Ordinary pictures: sRGB decoded, 1.0 = white."""
    if is_ldr(path):
        img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED | cv2.IMREAD_IGNORE_ORIENTATION)
        if img is None:
            raise RuntimeError(f"cannot read {path}")
        if img.ndim == 2:
            img = np.repeat(img[..., None], 3, axis=-1)
        scale = 65535.0 if img.dtype == np.uint16 else 1.0 if img.dtype.kind == "f" else 255.0
        img = img[..., :3][..., ::-1].astype(np.float32) / np.float32(scale)
        return srgb_dec(np.clip(img, 0, 1)).astype(np.float32)
    if path.lower().endswith(".exr"):
        import OpenEXR
        with OpenEXR.File(path) as f:
            ch = f.channels()
            if "RGB" in ch:
                img = ch["RGB"].pixels
            elif "RGBA" in ch:
                img = ch["RGBA"].pixels[..., :3]
            elif all(c in ch for c in "RGB"):
                img = np.stack([ch[c].pixels for c in "RGB"], axis=-1)
            elif "Y" in ch:
                img = np.repeat(ch["Y"].pixels[..., None], 3, axis=-1)
            else:
                raise RuntimeError(f"{path}: no RGB channels (found {list(ch)})")
        img = np.asarray(img, np.float32)
    else:
        img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)     # cv2.imread fails on non-ASCII paths
        if img is None:
            raise RuntimeError(f"cannot read {path}")
        img = img[..., :3][..., ::-1].astype(np.float32)  # BGR -> RGB
    return np.nan_to_num(np.maximum(img, 0), nan=0, posinf=65000).astype(np.float32)


def peek_size(path):
    """(width, height) from the file header only - fast, no pixel decoding."""
    if is_ldr(path):
        Image.MAX_IMAGE_PIXELS = None
        with Image.open(path) as im:
            return im.size
    if path.lower().endswith(".exr"):
        import OpenEXR
        with OpenEXR.File(path, header_only=True) as f:
            (x0, y0), (x1, y1) = f.header()["dataWindow"]
            return int(x1 - x0 + 1), int(y1 - y0 + 1)
    with open(path, "rb") as f:
        head = f.read(4096).split(b"\n")
    for line in head:
        parts = line.split()
        if len(parts) == 4 and parts[0] in (b"-Y", b"+Y") and parts[2] in (b"+X", b"-X"):
            return int(parts[3]), int(parts[1])
    raise RuntimeError(f"cannot read the image size of {path}")


FILL_MODES = ("black", "edge", "mirror", "fade")


def _pad_vertical(a, n, side, mode):
    """Rows to add at 'top' or 'bottom' of float image a (H,W,3); mode in FILL_MODES."""
    if n <= 0:
        return a
    if mode == "black":
        rows = np.zeros((n, a.shape[1], 3), np.float32)
    elif mode == "edge":
        rows = np.repeat((a[:1] if side == "top" else a[-1:]), n, axis=0)
    elif mode == "mirror":
        p = np.pad(a, ((n, n), (0, 0), (0, 0)), mode="reflect")
        rows = p[:n] if side == "top" else p[-n:]
    else:   # "fade": from the edge row to its average colour towards the pole
        edge = (a[:1] if side == "top" else a[-1:]).astype(np.float32)
        mean = edge.mean(axis=1, keepdims=True)
        t = (np.arange(1, n + 1, dtype=np.float32) / n)
        t = t * t * (3 - 2 * t)                                   # smoothstep
        t = t[:, None, None]
        rows = edge * (1 - t) + mean * t
        if side == "top":
            rows = rows[::-1]                                      # nearest the image = first row of the edge
    return np.concatenate([rows, a] if side == "top" else [a, rows], axis=0)


def _pad_horizontal(a, n, side, mode):
    if n <= 0:
        return a
    mode = "edge" if mode == "fade" else mode
    if mode == "black":
        cols = np.zeros((a.shape[0], n, 3), np.float32)
    elif mode == "edge":
        cols = np.repeat((a[:, :1] if side == "left" else a[:, -1:]), n, axis=1)
    else:
        p = np.pad(a, ((0, 0), (n, n), (0, 0)), mode="reflect")
        cols = p[:, :n] if side == "left" else p[:, -n:]
    return np.concatenate([cols, a] if side == "left" else [a, cols], axis=1)


def apply_frame(img, frame):
    """Cut / extend a float RGB image to the frame rectangle (source pixel coordinates).

    frame = dict(x, y, w, h, top, bottom, sides)   x,y = top-left of the frame relative to the image
    (negative = outside), w,h = size; top/bottom/sides = fill mode for the added area.
    The part of the frame that lies outside the image is added, the part of the image outside the
    frame is cut off.  Result is exactly (h, w)."""
    H, W = img.shape[:2]
    x, y, w, h = (int(round(frame[k])) for k in ("x", "y", "w", "h"))
    if w < 2 or h < 2:
        raise ValueError("frame is too small")
    sx0, sy0, sx1, sy1 = max(x, 0), max(y, 0), min(x + w, W), min(y + h, H)
    if sx1 <= sx0 or sy1 <= sy0:
        raise ValueError("the frame does not overlap the image")
    a = np.ascontiguousarray(img[sy0:sy1, sx0:sx1], dtype=np.float32)
    mt, mb, ms = (frame.get(k, d) for k, d in (("top", "fade"), ("bottom", "fade"), ("sides", "edge")))
    a = _pad_vertical(a, sy0 - y, "top", mt)
    a = _pad_vertical(a, (y + h) - sy1, "bottom", mb)
    a = _pad_horizontal(a, sx0 - x, "left", ms)
    a = _pad_horizontal(a, (x + w) - sx1, "right", ms)
    assert a.shape[:2] == (h, w), (a.shape, h, w)
    return a


def save_reference_hdr(img, path):
    """Radiance .hdr reference copy (for A/B comparison in the viewer)."""
    ok, buf = cv2.imencode(".hdr", np.ascontiguousarray(img[..., ::-1]))                # cv2.imwrite silently fails on non-ASCII paths
    if not ok:
        raise RuntimeError(f"cannot encode {path}")
    buf.tofile(path)


# ----------------------------------------------------------------- tone math
def auto_ev(img):
    L = img[::7, ::7] @ LUM
    L = L[L > 0]
    if L.size == 0:
        return 0.0
    return float(np.log2(0.18 / np.exp2(np.mean(np.log2(np.maximum(L, 1e-6))))))


def shoulder(c, peak):
    """Luminance shoulder (knee at peak/2) + clamp. Must match the viewer's WGSL."""
    k = peak * 0.5
    L = c @ LUM
    t = np.maximum(L - k, 0) / (peak - k)
    L2 = np.where(L > k, k + (peak - k) * t / (1 + t), L)
    scale = np.where(L > 0, L2 / np.maximum(L, 1e-12), 1.0)
    return np.clip(c * scale[..., None], 0, peak)


def srgb_enc(x):
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(np.maximum(x, 0), 1 / 2.4) - 0.055)


def srgb_dec(v):
    return np.where(v <= 0.04045, v / 12.92, np.power((v + 0.055) / 1.055, 2.4))


def webp_bytes(arr, quality, method=None):
    buf = io.BytesIO()
    Image.fromarray(arr, "RGB").save(buf, "WEBP", quality=quality, method=DEFAULTS["webp_method"] if method is None else method)
    data = buf.getvalue()
    return data, np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))


# ----------------------------------------------------------------- converter
def encode_gainmap(img, ev, p=DEFAULTS):
    x = img * np.float32(2.0 ** ev)
    sdr = shoulder(x, 1.0)
    base_data, base_dec = webp_bytes((srgb_enc(sdr) * 255 + 0.5).astype(np.uint8), p["base_quality"])
    sd = srgb_dec(base_dec.astype(np.float32) / 255)            # compensate base compression
    o = p["offset"]
    g = np.log2((x + o) / (sd + o))
    lo = max(float(np.percentile(g, 0.01)), p["gain_floor"])
    hi = max(float(g.max()), lo + 1e-3)
    gn = np.clip((g - lo) / (hi - lo), 0, 1) ** (1 / p["gamma"])
    gain_data, gain_dec = webp_bytes((gn * 255 + 0.5).astype(np.uint8), p["gain_quality"])
    # measured reconstruction error (viewer display domain, peak 12x, floor 1 %)
    gd = lo + (gain_dec.astype(np.float32) / 255) ** p["gamma"] * (hi - lo)
    rec = np.maximum((sd + o) * np.exp2(gd) - o, 0)
    a, b = shoulder(x, 12.0), shoulder(rec, 12.0)
    err = np.abs(np.log2(a + 0.01) - np.log2(b + 0.01)).max(axis=2)
    stats = dict(errMeanStops=round(float(err.mean()), 4), errP99Stops=round(float(np.percentile(err, 99)), 4))
    return base_data, gain_data, lo, hi, stats


def encode_ldr(img, p=DEFAULTS):
    """LDR package: the picture itself as base.webp (linear in, sRGB coded), no gain map"""
    data, _ = webp_bytes((srgb_enc(np.clip(img, 0, 1)) * 255 + 0.5).astype(np.uint8), p["base_quality"])
    return data


def decode_package(pkg):
    """Rebuild the HDR image (float32 RGB, scene values) from a web package: base.webp + gain.webp (+ pano.json).
    LDR package (gain null): the base picture, linear."""
    with open(os.path.join(pkg, "pano.json"), encoding="utf-8") as f:
        m = json.load(f)
    Image.MAX_IMAGE_PIXELS = None
    base = np.asarray(Image.open(os.path.join(pkg, m["base"])).convert("RGB"), np.float32) / 255
    if not m.get("gain"):
        return _unpack(srgb_dec(base).astype(np.float32), m), m
    gain = np.asarray(Image.open(os.path.join(pkg, m["gain"])).convert("RGB"), np.float32) / 255
    gd = m["gainMin"] + gain ** m["gamma"] * (m["gainMax"] - m["gainMin"])
    rec = np.maximum((srgb_dec(base) + m["offset"]) * np.exp2(gd) - m["offset"], 0)
    return _unpack((rec / np.float32(2.0 ** m["exposure"])).astype(np.float32), m), m


def _unpack(img, m):
    """the stored picture -> equirectangular (cube map packages are turned back)"""
    c = m.get("cube")
    return cubemap.cube_to_equi(img, c["face"], m["width"], m["height"], c.get("pad", cubemap.PAD)) if c else img


def _pack(img, m):
    """equirectangular -> the stored picture of package m"""
    c = m.get("cube")
    return cubemap.equi_to_cube(img, c["face"], c.get("pad", cubemap.PAD)) if c else img


def base_preview(pkg, max_width=4096):
    """the package's base picture as an ordinary (equirectangular / flat) PIL image, for thumbnails"""
    Image.MAX_IMAGE_PIXELS = None
    with open(os.path.join(pkg, "pano.json"), encoding="utf-8") as f:
        m = json.load(f)
    im = Image.open(os.path.join(pkg, m.get("base") or "base.webp")).convert("RGB")
    c = m.get("cube")
    if m.get("projection") in ("angular", "mirror"):     # light probe: unrolled to the usual 2:1 picture
        w = min(max_width, 2 * max(im.width, im.height))
        if im.width > w:
            im = im.resize((w, round(im.height * w / im.width)), Image.BILINEAR)
        return Image.fromarray(cubemap.probe_to_equi(np.asarray(im), m["projection"], w))
    if not c:
        return im
    if max_width < 2048:                      # small: shrink the atlas first (much faster)
        f = max_width / (4 * c["face"])
        im = im.resize((round(im.width * f), round(im.height * f)), Image.BILINEAR)
        c = dict(c, face=c["face"] * f, pad=c.get("pad", cubemap.PAD) * f)
    w = min(m["width"], max(64, round(4 * c["face"])), max_width)
    return Image.fromarray(cubemap.cube_to_equi(np.asarray(im), c["face"], w, w // 2, c.get("pad", cubemap.PAD)))


def _is_full_sphere(m):
    return bool(m.get("cube")) or m.get("projection") in ("angular", "mirror") or (
        m.get("projection", "spherical") == "spherical" and float(m.get("hfov", 360)) >= 359.9 and float(m.get("vfov", 180)) >= 179.9)


def start_view(equi, view, out_w, out_h=None, max_hfov=140.0):
    """The package's start view (yaw / pitch / vertical fov in degrees, as pano.json "view") cut out of a full 2:1
    equirectangular array (H, W, C; uint8 or float) as a flat rectilinear picture out_w x out_h (default 2:1), bilinear.
    The horizontal angle is what a 16:9 browser window shows at that fov (capped at max_hfov), so a wider thumbnail
    only loses a little at the top and bottom.  Same camera conventions as viewer.html."""
    out_h = out_h or max(1, out_w // 2)
    view = view or {}
    yaw, pitch = np.radians(float(view.get("yaw", 0) or 0)), np.radians(float(view.get("pitch", 0) or 0))
    fov = np.radians(min(float(view.get("fov", 90) or 90), 150.0))
    th = min(np.tan(fov / 2) * 16 / 9, np.tan(np.radians(max_hfov) / 2))      # tan of half the horizontal angle
    x = ((np.arange(out_w, dtype=np.float32) + 0.5) / out_w * 2 - 1) * th
    y = (1 - (np.arange(out_h, dtype=np.float32) + 0.5) / out_h * 2) * th * out_h / out_w
    x, y = np.meshgrid(x, y)
    z = -np.ones_like(x)
    cp, sp, cy, sy = np.cos(pitch), np.sin(pitch), np.cos(yaw), np.sin(yaw)
    y, z = y * cp - z * sp, y * sp + z * cp
    x, z = x * cy - z * sy, x * sy + z * cy
    n = np.sqrt(x * x + y * y + z * z)
    H, W = equi.shape[:2]
    u = (np.arctan2(x, -z) / (2 * np.pi) + 0.5) * W - 0.5
    v = (0.5 - np.arcsin(np.clip(y / n, -1, 1)) / np.pi) * H - 0.5
    src = cv2.copyMakeBorder(np.ascontiguousarray(equi), 0, 0, 1, 1, cv2.BORDER_WRAP)       # seamless at the 180 deg seam
    return cv2.remap(src, (u + 1).astype(np.float32), v.astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def start_view_preview(pkg, out_w):
    """PIL RGB thumbnail (out_w x out_w/2) of a package: its start view; pictures that are not a full sphere
    (flat, partial panoramas): the whole picture as before"""
    with open(os.path.join(pkg, "pano.json"), encoding="utf-8") as f:
        m = json.load(f)
    if not _is_full_sphere(m):
        return base_preview(pkg, max(1024, out_w * 2))
    equi = base_preview(pkg, min(2047, max(1024, out_w * 4)))
    return Image.fromarray(start_view(np.asarray(equi), m.get("view"), out_w))


NADIR_BACKUP = "before-nadir"
_PKG_FILES = ("pano.json", "base.webp", "gain.webp", "reference.hdr")


def add_nadir_to_package(pkg, nadir, level=1.0, size=40.0, rotation=0.0, log=print):
    """Lay a nadir / logo patch over an already converted full-sphere package (re-encodes base / gain, keeps title,
    start exposure and start view). The first version of the changed files is kept in <pkg>/before-nadir/
    (never overwritten, so restore_nadir_backup always returns to the picture without any patch of this kind)."""
    import shutil
    import nadir as nadir_mod
    with open(os.path.join(pkg, "pano.json"), encoding="utf-8") as f:
        m = json.load(f)
    if (m.get("projection", "spherical") != "spherical" or (m.get("hfov") or 360) < 359.99
            or (m.get("vfov") or 180) < 179.99):
        raise ValueError("a nadir patch only makes sense for a full 360x180 sphere")
    ref = os.path.join(pkg, m.get("reference") or "reference.hdr")
    img = None
    if os.path.exists(ref):                                     # the reference is the better source (no second compression)
        img = load_hdr_image(ref)
        if img.shape[:2] != (m["height"], m["width"]):
            img = None
    if img is None:
        img, _ = decode_package(pkg)
        log("  source: decoded from the package (one more compression step)")
    else:
        log("  source: reference.hdr")
    img = nadir_mod.apply_patch(img, nadir, level, size, rotation, log=log)
    bdir = os.path.join(pkg, NADIR_BACKUP)
    if not os.path.isdir(bdir):
        os.makedirs(bdir)
        for n in _PKG_FILES:
            if os.path.exists(os.path.join(pkg, n)):
                shutil.copy2(os.path.join(pkg, n), os.path.join(bdir, n))
    stored = _pack(img, m)
    if not m.get("gain"):                                       # LDR package: only the picture
        base, gain, lo, hi, ev, stats = encode_ldr(stored), b"", 0.0, 0.0, 0.0, None
    else:
        ev = auto_ev(img)
        base, gain, lo, hi, stats = encode_gainmap(stored, ev)
    with open(os.path.join(pkg, m["base"]), "wb") as f:
        f.write(base)
    if m.get("gain"):
        with open(os.path.join(pkg, m["gain"]), "wb") as f:
            f.write(gain)
    m.update(gainMin=round(lo, 6), gainMax=round(hi, 6), exposure=round(ev, 4), stats=stats,
             sizes=dict(base=len(base), gain=len(gain)),
             nadir=dict(file=os.path.basename(nadir), level=level, size=size, rotation=rotation), modified=datetime.datetime.now().isoformat(timespec="seconds"))
    if stats is None:
        m.pop("stats", None)
    if os.path.exists(ref):
        save_reference_hdr(img, ref)
    with open(os.path.join(pkg, "pano.json"), "w", encoding="utf-8") as f:
        json.dump(m, f, indent=2)
    log(f"  -> {pkg}  base {len(base)/1e6:.2f} MB + gain {len(gain)/1e6:.2f} MB"
        + (f"  error mean {stats['errMeanStops']:.3f} stops" if stats else "  (LDR)"))
    return m


# kept when a package gets a new picture: what the user set, not what describes the picture
KEEP_ON_REPLACE = ("title", "date", "groups", "viewExposure", "view", "description")
_PICTURE_KEYS = ("nadir", "cube", "stats", "sizes", "reference", "sourceSize", "created", "source")


def replace_picture(pkg, src, log=print, **kw):
    """Give an existing package a new picture (e.g. a better merge): `src` is converted like a new file (same picture
    type and layout as before unless given in kw), then its files take the place of the old ones. Title, date, groups,
    start exposure / view, description and any other settings of the package stay; the backup from before a nadir
    patch is dropped (it belongs to the old picture). Returns the package folder."""
    import shutil
    pkg = os.path.abspath(pkg)
    with open(os.path.join(pkg, "pano.json"), encoding="utf-8") as f:
        old = json.load(f)
    kw.setdefault("projection", old.get("projection", "spherical"))
    if kw["projection"] == old.get("projection", "spherical"):
        kw.setdefault("hfov", old.get("hfov"))
        kw.setdefault("vfov", old.get("vfov"))
    kw.setdefault("layout", "cube" if old.get("cube") else "equirect")
    tmp_root = os.path.join(os.path.dirname(pkg), ".replacing")
    os.makedirs(tmp_root, exist_ok=True)
    new_dir = convert(src, tmp_root, name=os.path.basename(pkg), log=log, **kw)
    try:
        with open(os.path.join(new_dir, "pano.json"), encoding="utf-8") as f:
            new = json.load(f)
        for k, v in old.items():
            if k in KEEP_ON_REPLACE or (k not in new and k not in _PICTURE_KEYS):
                new[k] = v
        for n in os.listdir(pkg):                      # the old picture goes (pano.json is written new below)
            p = os.path.join(pkg, n)
            if n == NADIR_BACKUP and os.path.isdir(p):
                shutil.rmtree(p)
            elif n in _PKG_FILES or n == "view.html":
                os.remove(p)
        for n in os.listdir(new_dir):
            if n != "pano.json":
                shutil.move(os.path.join(new_dir, n), os.path.join(pkg, n))
        with open(os.path.join(pkg, "pano.json"), "w", encoding="utf-8") as f:
            json.dump(new, f, indent=2, ensure_ascii=False)
        log(f"{os.path.basename(pkg)}: new picture from {os.path.basename(src)} (title, start view, groups … kept)")
    finally:
        shutil.rmtree(new_dir, ignore_errors=True)
        try:
            os.rmdir(tmp_root)
        except OSError:
            pass
    return pkg


def restore_nadir_backup(pkg):
    """Put the files from <pkg>/before-nadir/ back (pano.json: the current start exposure / view / title are kept)."""
    import shutil
    bdir = os.path.join(pkg, NADIR_BACKUP)
    if not os.path.isdir(bdir):
        raise ValueError("there is no backup from before the nadir patch")
    with open(os.path.join(pkg, "pano.json"), encoding="utf-8") as f:
        cur = json.load(f)
    with open(os.path.join(bdir, "pano.json"), encoding="utf-8") as f:
        old = json.load(f)
    for n in _PKG_FILES:
        if n != "pano.json" and os.path.exists(os.path.join(bdir, n)):
            shutil.copy2(os.path.join(bdir, n), os.path.join(pkg, n))
    for k in ("title", "viewExposure", "view", "projection", "hfov", "vfov", "groups", "date",
              "autoRotate", "autoRotateInactivityDelay"):    # edits made since then survive
        if k in cur:
            old[k] = cur[k]
        else:
            old.pop(k, None)
    with open(os.path.join(pkg, "pano.json"), "w", encoding="utf-8") as f:
        json.dump(old, f, indent=2)
    shutil.rmtree(bdir)
    return old


def unique_dir(path):
    """Never overwrite: append _2, _3, ... if the folder exists."""
    cand, n = path, 2
    while os.path.exists(cand):
        cand = f"{path}_{n}"
        n += 1
    return cand


def reserve_dir(path):
    """Like unique_dir, but creates the folder right away (safe when several conversions run at the same time)."""
    cand, n = path, 2
    while True:
        try:
            os.makedirs(cand)
            return cand
        except FileExistsError:
            cand = f"{path}_{n}"
            n += 1


PROJECTIONS = ("spherical", "cylindrical", "flat", "angular", "mirror")
NO_ANGLES = ("flat", "angular", "mirror")      # types without hfov / vfov (light probes cover the whole sphere by definition)


def normalize_projection(projection, hfov, vfov, W, H):
    """Check / complete the picture type.  spherical: equirectangular, hfov x vfov degrees covered (default 360 x 180,
    a partial panorama gives hfov and, if the pixels are square, vfov follows from the aspect ratio);
    cylindrical: hfov degrees all around, the height follows from the aspect (height ~ tan(latitude));
    flat: an ordinary picture, no angles;  angular / mirror: a light probe (angular map / photo of a mirror ball), the
    whole sphere in a round picture, no angles."""
    kind = (projection or "spherical").lower()
    if kind not in PROJECTIONS:
        raise ValueError(f"projection must be one of {PROJECTIONS}")
    if kind in NO_ANGLES:
        return kind, None, None
    hfov = 360.0 if hfov is None else float(hfov)
    if not 5 <= hfov <= 360:
        raise ValueError("hfov must be between 5 and 360 degrees")
    if kind == "cylindrical":
        return kind, round(hfov, 3), None
    if vfov is None:
        vfov = 180.0 if hfov >= 359.99 else hfov * H / W
    vfov = float(vfov)
    if not 5 <= vfov <= 180:
        raise ValueError("vfov must be between 5 and 180 degrees")
    return kind, round(hfov, 3), round(vfov, 3)


def safe_name(stem):
    """Folder/URL-safe package name: letters, digits, - _ . only (spaces etc. -> _)."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("_.") or "pano"


def convert(src, out_root, max_width=8192, reference=False, dry_run=False, log=print, view_ev=None,
            name=None, title=None, frame=None, projection="spherical", hfov=None, vfov=None,
            nadir=None, nadir_level=1.0, nadir_size=40.0, nadir_rotation=0.0, layout="cube"):
    """Convert one HDR file into a web package folder below out_root (thread safe: the folder is reserved first;
    it is removed again when the conversion fails)."""
    import shutil
    stem = os.path.splitext(os.path.basename(src))[0]
    name = name or safe_name(stem)
    target = unique_dir(os.path.join(out_root, name)) if dry_run else reserve_dir(os.path.join(out_root, name))
    try:
        return _convert_into(target, src, name, stem, max_width, reference, dry_run, log, view_ev, title, frame,
                             projection, hfov, vfov, nadir, nadir_level, nadir_size, nadir_rotation, layout)
    except BaseException:
        if not dry_run:
            shutil.rmtree(target, ignore_errors=True)
        raise


def _convert_into(target, src, name, stem, max_width, reference, dry_run, log, view_ev, title, frame,
                  projection, hfov, vfov, nadir, nadir_level, nadir_size, nadir_rotation, layout="cube"):
    t0 = time.time()
    img = load_hdr_image(src)
    H, W = img.shape[:2]
    kind, hfov, vfov = normalize_projection(projection, hfov, vfov, W, H)
    full_sphere = kind == "spherical" and hfov >= 359.99 and vfov >= 179.99
    if frame:                                   # cut / extend to the 2:1 frame chosen in the editor
        img = apply_frame(img, frame)
        log(f"  frame applied: {W}x{H} -> {img.shape[1]}x{img.shape[0]}")
        H, W = img.shape[:2]
    if full_sphere and abs(W - 2 * H) > 2:
        log(f"  warning: {W}x{H} is not 2:1 - will be shown stretched as equirectangular (use the frame editor, or "
            "mark it as partial / cylindrical / flat)")
    if W > max_width:
        nh = round(H * max_width / W)
        img = cv2.resize(img, (max_width, nh), interpolation=cv2.INTER_AREA)
        log(f"  resized {W}x{H} -> {max_width}x{nh}")
    if nadir and not full_sphere:
        log("  nadir patch skipped: it only makes sense for full 360x180 panoramas")
        nadir = None
    if nadir:                                   # flat logo / nadir patch (LDR with alpha) at the final size
        import nadir as nadir_mod
        img = nadir_mod.apply_patch(img, nadir, nadir_level, nadir_size, nadir_rotation, log=log)
    h, w = img.shape[:2]
    ldr = is_ldr(src)
    if ldr and max(w, h) > 16383:                # the WebP limit
        k = 16383 / max(w, h)
        img = cv2.resize(img, (round(w * k), round(h * k)), interpolation=cv2.INTER_AREA)
        log(f"  resized {w}x{h} -> {img.shape[1]}x{img.shape[0]} (WebP limit)")
        h, w = img.shape[:2]
    reference = reference and not ldr            # an ordinary picture is its own reference
    cube = cubemap.info(cubemap.face_size(w)) if layout == "cube" and full_sphere and abs(w - 2 * h) <= 2 else None
    ev = 0.0 if ldr else auto_ev(img)
    log(f"  {name}: {w}x{h}, " + ("LDR picture (no gain map)" if ldr else f"auto exposure {ev:+.2f} EV, max {img.max():.2f}")
        + (f", cube map 6 x {cube['face']} px" if cube else ""))
    if dry_run:
        log(f"  [dry-run] would write {target}/ (pano.json, base.webp" + ("" if ldr else ", gain.webp")
            + f"{', reference.hdr' if reference else ''})")
        return target
    stored = cubemap.equi_to_cube(img, cube["face"], cube["pad"]) if cube else img
    if ldr:
        base, gain, lo, hi, stats = encode_ldr(stored), b"", 0.0, 0.0, None
    else:
        base, gain, lo, hi, stats = encode_gainmap(stored, ev)
    del stored
    with open(os.path.join(target, "base.webp"), "wb") as f:
        f.write(base)
    if not ldr:
        with open(os.path.join(target, "gain.webp"), "wb") as f:
            f.write(gain)
    meta = dict(format=FORMAT, version=VERSION, width=w, height=h,
                base="base.webp", gain=None if ldr else "gain.webp",
                gainMin=round(lo, 6), gainMax=round(hi, 6),
                gamma=DEFAULTS["gamma"], offset=DEFAULTS["offset"], exposure=round(ev, 4),
                viewExposure=None if view_ev is None else round(float(view_ev), 2),
                projection=kind, **({} if kind in NO_ANGLES else dict(hfov=hfov)), **(dict(vfov=vfov) if kind == "spherical" else {}),
                **(dict(cube=cube) if cube else {}),
                title=title or stem, source=os.path.basename(src), sourceSize=[W, H],
                **({'frame': {k: frame[k] for k in frame}} if frame else {}),
                **({'nadir': dict(file=os.path.basename(nadir), level=nadir_level, size=nadir_size, rotation=nadir_rotation)} if nadir else {}),
                created=datetime.datetime.now().isoformat(timespec="seconds"),
                **({} if ldr else dict(stats=stats)), sizes=dict(base=len(base), gain=len(gain)))
    if reference:
        save_reference_hdr(img, os.path.join(target, "reference.hdr"))
        meta["reference"] = "reference.hdr"
    with open(os.path.join(target, "pano.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    log(f"  -> {target}  base {len(base)/1e6:.2f} MB" + ("  (LDR)" if ldr else
        f" + gain {len(gain)/1e6:.2f} MB  error mean {stats['errMeanStops']:.3f} / p99 {stats['errP99Stops']:.3f} stops")
        + f"  ({time.time()-t0:.0f} s)")
    return target


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+")
    ap.add_argument("--out", default="web", help="output root folder (default: web)")
    ap.add_argument("--max-width", type=int, default=8192)
    ap.add_argument("--reference", action="store_true", help="also write reference.hdr for A/B comparison")
    ap.add_argument("--ev", type=float, default=0.0,
                    help="default viewer exposure (EV, as shown on the viewer slider); default: 0 = the "
                         "scene values as they are (best match to the live impression)")
    ap.add_argument("--projection", choices=PROJECTIONS, default="spherical",
                    help="spherical = equirectangular (full 360x180 or partial), cylindrical, flat = ordinary picture, "
                         "angular = light probe as angular map, mirror = light probe as photo of a mirror ball")
    ap.add_argument("--hfov", type=float, default=None, help="horizontal angle covered in degrees (spherical default 360)")
    ap.add_argument("--vfov", type=float, default=None, help="vertical angle covered (partial spherical; default from the aspect)")
    ap.add_argument("--name", default=None, help="package folder name (single input only; default: file name made URL-safe)")
    ap.add_argument("--title", default=None, help="title stored in pano.json (single input only)")
    ap.add_argument("--nadir", default=None, help="logo / nadir patch: an ordinary flat picture (PNG / TIFF / PSD with transparency) as seen from above")
    ap.add_argument("--nadir-size", type=float, default=40.0, help="degrees covered by the longer side of the patch (default 40)")
    ap.add_argument("--nadir-rotation", type=float, default=0.0, help="turn the patch, degrees clockwise seen from above (default 0)")
    ap.add_argument("--nadir-level", type=float, default=1.0,
                    help="brightness of the patch white relative to the picture's diffuse white (default 1)")
    ap.add_argument("--layout", choices=("cube", "equirect"), default="cube",
                    help="full 360x180 panoramas: cube map (default: smaller, works on phones) or equirectangular")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if (a.name or a.title) and len(a.inputs) != 1:
        ap.error("--name/--title work with exactly one input file")
    ok = True
    for src in a.inputs:
        print(src)
        try:
            convert(src, a.out, a.max_width, a.reference, a.dry_run, view_ev=a.ev, name=a.name, title=a.title,
                    projection=a.projection, hfov=a.hfov, vfov=a.vfov, nadir=a.nadir, nadir_level=a.nadir_level,
                    nadir_size=a.nadir_size, nadir_rotation=a.nadir_rotation, layout=a.layout)
        except Exception as e:  # keep going with the next file
            ok = False
            print(f"  ERROR: {e}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
