"""Nadir / logo patch: lay an ordinary FLAT picture with transparency over the bottom of an HDR panorama.

The patch is a normal picture (PNG / PSD / TIFF with an alpha channel) as seen when you look straight down
at the ground - no equirectangular re-projection needed. It is put onto the nadir of the panorama:

    size      how many degrees the picture's LONGER side covers (default 40: a round logo that fills its picture
              then covers 40 degrees across; bigger number = bigger logo)
    rotation  turn the logo, degrees clockwise as seen from above (0 = the top of the picture points to the
              middle of the panorama, i.e. the direction the viewer looks at first)
    level     brightness of the patch white relative to the picture's 'diffuse white' (what the automatic exposure
              shows as white); the patch is an ordinary sRGB picture (LDR)

The mapping is rectilinear (a flat picture on the ground, seen from the camera), soft edges stay soft.

    nadir.apply_patch(hdr, "logo.tif", level=1.0, size=40, rotation=0)  ->  new float32 HDR array
"""
import math
import os

import cv2
import numpy as np

import convert as C

DEFAULT_SIZE = 40.0
MAX_SIZE = 140.0


def load_patch(path):
    """Return (rgb, alpha): rgb float32 encoded (sRGB) 0..1 (h, w, 3), alpha float32 0..1 (h, w)."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".psd", ".psb"):
        from PIL import Image                                   # flattened composite of the PSD
        Image.MAX_IMAGE_PIXELS = None
        im = Image.open(path)
        im.load()
        if im.mode not in ("RGBA", "LA"):
            raise ValueError("the PSD has no transparency - flatten it onto a transparent background "
                             "(or save a PNG / TIFF with alpha)")
        a = np.asarray(im.convert("RGBA"))
        return a[..., :3].astype(np.float32) / 255.0, a[..., 3].astype(np.float32) / 255.0
    im = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if im is None:
        raise ValueError(f"cannot read {path}")
    if im.ndim != 3 or im.shape[2] != 4:
        raise ValueError("the patch needs an alpha channel (transparent where the panorama stays visible): "
                         "use a PNG, TIFF or PSD with transparency")
    scale = 255.0 if im.dtype == np.uint8 else 65535.0
    return im[..., 2::-1].astype(np.float32) / scale, im[..., 3].astype(np.float32) / scale     # BGRA -> RGB, A


def reference_white(hdr):
    """Scene value that the automatic exposure would show as display white."""
    return float(2.0 ** (-C.auto_ev(hdr)))


def apply_patch(hdr, path, level=1.0, size=DEFAULT_SIZE, rotation=0.0, log=print):
    """Return a copy of `hdr` (float32 RGB, H x W x 3, full 360x180 equirectangular) with the flat patch on the nadir."""
    size, rotation, level = float(size), float(rotation), float(level)
    if not 1.0 <= size <= MAX_SIZE:
        raise ValueError(f"the nadir patch size must be between 1 and {MAX_SIZE:g} degrees")
    H, W = hdr.shape[:2]
    rgb, alpha = load_patch(path)
    ph, pw = alpha.shape
    pre = np.dstack([C.srgb_dec(rgb) * alpha[..., None], alpha]).astype(np.float32)   # premultiplied linear light
    t_half = math.tan(math.radians(size) / 2)                   # tan(angle) at half of the longer side
    # pre-shrink a big patch to about the pixel density of the panorama (H/180 px per degree): no aliasing
    centre_px_per_deg = (max(pw, ph) / 2) / t_half * math.pi / 180
    shrink = (H / 180.0) / centre_px_per_deg
    if shrink < 1.0:
        pw, ph = max(2, round(pw * shrink)), max(2, round(ph * shrink))
        pre = cv2.resize(pre, (pw, ph), interpolation=cv2.INTER_AREA)
    f = (max(pw, ph) / 2) / t_half                              # focal length in patch pixels
    theta_max = min(math.atan(t_half * math.hypot(pw, ph) / max(pw, ph)), math.radians(85))   # corners of the picture
    y0 = max(0, int(math.floor(H * (1 - math.degrees(theta_max) / 180))) - 1)
    rows = np.arange(y0, H, dtype=np.float32)
    theta = np.radians(180.0 - (rows + 0.5) / H * 180.0)[:, None]                              # angle from the nadir
    lam = np.radians(((np.arange(W, dtype=np.float32) + 0.5) / W - 0.5) * 360.0 - rotation)[None, :]
    r = f * np.tan(theta)
    mapx = ((pw - 1) / 2 + r * np.sin(lam)).astype(np.float32)
    mapy = ((ph - 1) / 2 - r * np.cos(lam)).astype(np.float32)                                 # picture 'up' = forward
    out = cv2.remap(pre, mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    del mapx, mapy
    a2 = np.clip(out[..., 3], 0, 1)
    if not float(a2.max()) > 0.002:
        log("  nadir patch is completely transparent / outside the picture - nothing to do")
        return hdr
    col = out[..., :3] / np.maximum(a2, 1e-6)[..., None]
    white = reference_white(hdr) * level
    res = hdr.copy()
    res[y0:] = res[y0:] * (1 - a2[..., None]) + col * np.float32(white) * a2[..., None]
    log(f"  nadir patch: {size:g} deg wide, rotation {rotation:g}, rows {y0}-{H} of {H}, "
        f"white at {white:.2f} (x{level:g} of the picture's diffuse white)")
    return res.astype(np.float32)


def main():
    import argparse
    ap = argparse.ArgumentParser(description="lay a flat nadir / logo patch (PNG / TIFF / PSD with alpha) over an equirectangular .hdr")
    ap.add_argument("hdr")
    ap.add_argument("patch")
    ap.add_argument("--out", default=None, help="default: <hdr>_patched.hdr")
    ap.add_argument("--size", type=float, default=DEFAULT_SIZE, help="degrees covered by the longer side of the patch (default 40)")
    ap.add_argument("--rotation", type=float, default=0.0, help="degrees clockwise seen from above (default 0)")
    ap.add_argument("--level", type=float, default=1.0, help="brightness of the patch white relative to the picture's diffuse white")
    a = ap.parse_args()
    img = C.load_hdr_image(a.hdr)
    img = apply_patch(img, a.patch, a.level, a.size, a.rotation)
    out = a.out or os.path.splitext(a.hdr)[0] + "_patched.hdr"
    C.save_reference_hdr(img, out)
    print("written", out)


if __name__ == "__main__":
    main()
