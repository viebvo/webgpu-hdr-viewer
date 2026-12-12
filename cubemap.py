"""Cube maps for full 360x180 panoramas: equirectangular <-> one atlas picture with the six faces.

Atlas: 3 columns x 2 rows of cells, each cell = face + `pad` pixels on every side (the picture simply continues
into the neighbouring face, so lossy compression and filtering never mix two faces).  Order of the cells:
    row 0:  +X  -X  +Y
    row 1:  -Y  +Z  -Z
Face orientation is the cube map convention of WebGPU / Vulkan / D3D (the viewer samples it with a direction).
The direction <-> equirectangular mapping is the viewer's: lon = atan2(x, -z), lat = asin(y).

Why: every pixel is worth about the same (no wasted poles: ~25 % fewer pixels for the same sharpness at the
horizon), and the faces are small enough for the texture limits of phones.
"""
import cv2
import numpy as np

ORDER = "+x -x +y -y +z -z"
PAD = 8
MAX_FACE = 5440           # 3 cells side by side must stay within the WebP limit of 16383 px


def face_size(width):
    """face edge for an equirectangular picture `width` px wide: same sharpness at the horizon, multiple of 16"""
    return int(min(MAX_FACE, max(64, round(width / 4 / 16) * 16)))


def _direction(face, s, t):
    one = np.ones_like(s)
    return [(one, -t, -s), (-one, -t, s), (s, one, t), (s, -one, -t), (s, -t, one), (-s, -t, -one)][face]


def equi_to_cube(img, face, pad=PAD, ss=2, band=512):
    """equirectangular float image (H, W, C) -> atlas (2 cells high, 3 wide); supersampled ss x ss, in bands"""
    H, W = img.shape[:2]
    cell = face + 2 * pad
    out = np.zeros((2 * cell, 3 * cell) + img.shape[2:], img.dtype)
    big = cell * ss
    coord = ((np.arange(big, dtype=np.float32) + 0.5) / ss - pad) / face * 2 - 1      # -1..1 inside the face
    for f in range(6):
        r0, c0 = (f // 3) * cell, (f % 3) * cell
        for y0 in range(0, big, band * ss):
            ys = coord[y0:y0 + band * ss]
            s, t = np.meshgrid(coord, ys)
            dx, dy, dz = _direction(f, s, t)
            lon = np.arctan2(dx, -dz)
            lat = np.arctan2(dy, np.sqrt(dx * dx + dz * dz))
            mx = ((lon / (2 * np.pi) + 0.5) * W - 0.5).astype(np.float32)
            my = np.clip((0.5 - lat / np.pi) * H - 0.5, 0, H - 1).astype(np.float32)
            part = cv2.remap(img, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
            rows = len(ys) // ss
            out[r0 + y0 // ss: r0 + y0 // ss + rows, c0:c0 + cell] = cv2.resize(part, (cell, rows), interpolation=cv2.INTER_AREA)
    return out


def cube_to_equi(atlas, face, width, height, pad=PAD, band=1024):
    """atlas -> equirectangular picture width x height (bilinear)"""
    cell = face + 2 * pad
    out = np.zeros((height, width) + atlas.shape[2:], atlas.dtype)
    lon = ((np.arange(width, dtype=np.float32) + 0.5) / width * 2 - 1) * np.pi
    for y0 in range(0, height, band):
        lat = (0.5 - (np.arange(y0, min(height, y0 + band), dtype=np.float32) + 0.5) / height) * np.pi
        lo, la = np.meshgrid(lon, lat)
        dx, dy, dz = np.cos(la) * np.sin(lo), np.sin(la), -np.cos(la) * np.cos(lo)
        ax, ay, az = np.abs(dx), np.abs(dy), np.abs(dz)
        f = np.where((ax >= ay) & (ax >= az), np.where(dx > 0, 0, 1), np.where(ay >= az, np.where(dy > 0, 2, 3), np.where(dz > 0, 4, 5)))
        m = np.maximum(np.maximum(ax, ay), az)
        s = np.select([f == 0, f == 1, f == 2, f == 3, f == 4], [-dz, dz, dx, dx, dx], -dx) / m
        t = np.select([f == 0, f == 1, f == 2, f == 3, f == 4], [-dy, -dy, dz, -dz, -dy], -dy) / m
        mx = ((f % 3) * cell + pad + (s + 1) / 2 * face - 0.5).astype(np.float32)
        my = ((f // 3) * cell + pad + (t + 1) / 2 * face - 0.5).astype(np.float32)
        out[y0:y0 + len(lat)] = cv2.remap(atlas, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return out


def probe_to_equi(img, kind, width):
    """light probe (kind 'angular' = angular map, 'mirror' = mirror ball; middle = straight ahead) -> equirectangular
    picture width x width/2 (bilinear).  Same mapping as the viewer's shader."""
    H, W = img.shape[:2]
    height = width // 2
    lon = ((np.arange(width, dtype=np.float32) + 0.5) / width * 2 - 1) * np.pi
    lat = (0.5 - (np.arange(height, dtype=np.float32) + 0.5) / height) * np.pi
    lo, la = np.meshgrid(lon, lat)
    qx, qy, qz = np.cos(la) * np.sin(lo), np.sin(la), np.cos(la) * np.cos(lo)
    if kind == "angular":
        r = np.maximum(np.sqrt(qx * qx + qy * qy), 1e-6)
        k = np.arccos(np.clip(qz, -1, 1)) / np.pi / r
        px, py = qx * k, qy * k
    else:
        nz = qz + 1
        n = np.maximum(np.sqrt(qx * qx + qy * qy + nz * nz), 1e-6)
        px, py = qx / n, qy / n
    mx = ((0.5 + 0.5 * px) * W - 0.5).astype(np.float32)
    my = ((0.5 - 0.5 * py) * H - 0.5).astype(np.float32)
    return cv2.remap(img, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def info(face, pad=PAD):
    return dict(face=face, pad=pad, cols=3, order=ORDER)
