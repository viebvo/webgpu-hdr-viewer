"""Merge a bracketed series of equirectangular panoramas (already stitched, one image per exposure) into one HDR.

Usage:  .venv/Scripts/python merge.py a.jpg b.jpg c.jpg ... --out merged.hdr
            [--mode single|blend] [--align flow|none] [--curve rb|srgb] [--step EV] [--ev e1,e2,...] [--clip-margin 1.25] [--highlight-desat 1] [--wb none|auto|r,g,b]

Steps
  1. load (8 / 16 bit JPG, PNG, TIFF; 2..20 images, any file names), sort by brightness
  2. linearise: green is taken as sRGB; the red and blue curves are estimated from the series relative to green
     (--curve rb, default; removes the colour shifts that JPEG curves cause between exposures, e.g. a yellow
     glow around the sun). --curve srgb = plain sRGB for all channels
  3. exposure steps: typed with --ev, otherwise estimated from the pixels (stitchers usually drop EXIF)
  4. optional local alignment (optical flow, neighbour to neighbour from the middle exposure outwards;
     the flow is only kept where it really reduces the difference, so moving things are left alone)
  5. merge
       blend   weighted average of all exposures (classic; double contours where things moved)
       single  per region ONE exposure (the best exposed one, soft transitions): no averaging of
               misaligned / moving content, so no double contours / ghosts
  6. burnt-out regions (clipped even in the darkest exposure) become a neutral white that is at least as
     bright as the brightest valid pixel (and the glare around the region) times --clip-margin;
  6b. optional white balance (--wb auto = neutral walls / ceilings, --wb 1.2,1,0.8 = manual gains)
  7. the colour of very bright light (glare, glints) fades to white (--highlight-desat), because JPEG cameras tint it
Output: Radiance .hdr that the converter takes directly.
"""
import argparse
import os
import re
import sys
import time

os.environ.setdefault("OPENCV_IO_ENABLE_OPENEXR", "1")
import cv2  # noqa: E402
import numpy as np  # noqa: E402

import convert as C  # noqa: E402  (tone helpers, HDR writer)

RAMP = 12.0                    # px (at 6000 px width): how far the burnt-out plateau fades in from its edge
CLIP_MAX, CLIP_MIN = 0.97, 0.95   # 'burnt out' = white light: the strongest channel >= CLIP_MAX AND the weakest >= CLIP_MIN (coloured glass keeps its texture)
HI, LO = 0.95, 0.02            # encoded value above / below which a pixel is treated as clipped / too dark
                               # (JPEGs roll the highlights off before 255; near-clipped pixels of all exposures
                               #  would otherwise get similar tiny weights and be averaged to a too dark value)
SRGB8 = C.srgb_dec(np.arange(256, dtype=np.float32) / 255).astype(np.float32)


def read_image(path):
    """RGB, uint8 or uint16 (kept small in memory)."""
    im = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)       # also works with non-ASCII paths
    if im is None:
        raise RuntimeError(f"cannot read {path}")
    if im.ndim == 2:
        im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGR)
    im = im[..., :3][..., ::-1]
    if im.dtype not in (np.uint8, np.uint16):
        raise RuntimeError(f"{path}: only 8 / 16 bit integer images are supported")
    return np.ascontiguousarray(im)


def full_scale(img):
    return 255.0 if img.dtype == np.uint8 else 65535.0


def encoded(img):
    return img.astype(np.float32) / np.float32(full_scale(img))


class Lin:
    """encoded image -> linear values (relative); sRGB or a per-channel camera curve."""

    def __init__(self, lut=None, power=1.0):
        self.power = float(power)                        # exponent on the decoded values (flatter / steeper camera curve)
        base = lut
        if base is None and self.power != 1.0:
            base = np.repeat(SRGB8[:, None], 3, axis=1)
        if base is not None and self.power != 1.0:
            base = base.astype(np.float64) ** self.power
        self.lut = None if base is None else base.astype(np.float32)   # float32 (256, 3) or None = plain sRGB

    def __call__(self, img):
        if img.dtype == np.uint8:
            if self.lut is None:
                return SRGB8[img]
            return cv2.LUT(img, self.lut.reshape(256, 1, 3))
        out = C.srgb_dec(encoded(img))
        return out ** np.float32(self.power) if self.power != 1.0 else out


def luminance(a):
    return a @ C.LUM


def estimate_ev(imgs, lin):
    """EV of every image relative to the first one (images sorted dark -> bright); returns (ev, spreads)."""
    ev, spreads = [0.0], []
    for k in range(1, len(imgs)):
        a, b = imgs[k - 1][::4, ::4], imgs[k][::4, ::4]
        ea, eb = encoded(a), encoded(b)
        la, lb = luminance(lin(a)), luminance(lin(b))
        for lo, hi in ((0.03, 0.93), (0.01, 0.97)):
            ok = (ea.min(2) > lo) & (ea.max(2) < hi) & (eb.min(2) > lo) & (eb.max(2) < hi) & (la > 0) & (lb > 0)
            if ok.sum() >= 1500:
                break
        if ok.sum() < 300:
            raise RuntimeError(f"images {k} and {k + 1} (sorted by brightness) barely share well-exposed pixels - "
                               "give the exposure steps with --ev")
        r = np.log2(lb[ok] / la[ok])
        ev.append(ev[-1] + float(np.median(r)))
        spreads.append(float(np.std(r)))
    return ev, spreads


def calibrate_rb(imgs, smooth=8.0, step=6, log=print):
    """Per-channel camera curves for red and blue RELATIVE TO GREEN (green is taken as sRGB). uint8 only.

    The same scene point must have the same R/G and B/G in every exposure. Written for two consecutive exposures
    a, b and one pixel:  h_c(z_c,b) - h_c(z_c,a) = h_G(z_G,b) - h_G(z_G,a)   (h = log of the decoded value),
    which needs no exposure times at all. Solved as a smooth least-squares problem per channel; the mid tones are
    pinned to sRGB so the camera's white balance is kept. Returns a (256, 3) float32 table, or None."""
    if imgs[0].dtype != np.uint8 or len(imgs) < 2:
        return None
    hs = np.log(np.maximum(SRGB8, 1e-8)).astype(np.float64)
    z = np.arange(256)
    hat = lambda v: np.clip(1 - np.abs(2 * v / 255.0 - 1), 0.02, 1)
    D2 = np.zeros((254, 256))
    for i in range(254):
        D2[i, i], D2[i, i + 1], D2[i, i + 2] = 1, -2, 1
    lut = np.stack([SRGB8, SRGB8, SRGB8], axis=1).astype(np.float64)
    used = {}
    for c in (0, 2):
        AtA = np.zeros((256, 256))
        Atb = np.zeros(256)
        n_eq = 0
        for k in range(len(imgs) - 1):
            a, b = imgs[k][::step, ::step].astype(np.int32), imgs[k + 1][::step, ::step].astype(np.int32)
            ok = np.ones(a.shape[:2], bool)
            for ch in (c, 1):
                for im in (a, b):
                    ok &= (im[..., ch] > 8) & (im[..., ch] < 245)
            if ok.sum() < 200:
                continue
            ia, ib = a[..., c][ok], b[..., c][ok]
            d = hs[b[..., 1][ok]] - hs[a[..., 1][ok]]
            w = np.minimum.reduce([hat(ia), hat(ib), hat(a[..., 1][ok]), hat(b[..., 1][ok])])
            n_eq += int(ok.sum())
            aa = np.bincount(ia * 256 + ia, w, 65536).reshape(256, 256)
            bb = np.bincount(ib * 256 + ib, w, 65536).reshape(256, 256)
            ab = np.bincount(ib * 256 + ia, w, 65536).reshape(256, 256)
            AtA += aa + bb - ab - ab.T
            Atb += np.bincount(ib, w * d, 256) - np.bincount(ia, w * d, 256)
        if n_eq < 200000:
            log(f"curve rb: only {n_eq} usable pixel pairs for channel {'RB'[c // 2]} (needs 200000) - keeping sRGB")
            continue
        AtA /= n_eq
        Atb /= n_eq
        AtA += smooth * 1e-3 * (D2.T @ D2) + 1e-9 * np.eye(256)
        pin = np.zeros(256)
        pin[100:157] = 5.0                                   # mid tones = sRGB: keeps the white balance of the camera
        AtA += np.diag(pin)
        Atb += pin * hs
        h = np.linalg.solve(AtA, Atb)
        h = np.maximum.accumulate(h + np.arange(256) * 1e-6)   # monotonic
        ratio = np.exp(h) / np.maximum(SRGB8.astype(np.float64), 1e-8)
        ratio[0] = ratio[1]
        ratio = np.clip(ratio, 0.7, 1.4)                        # never far from sRGB
        low = np.arange(256) < 16                               # towards black: back to sRGB, so black stays black
        ratio[low] = 1 + (ratio[16] - 1) * (np.arange(256)[low] / 16.0)
        t = np.clip((np.arange(256) - 225) / 30.0, 0, 1)         # towards white: back to sRGB, so a clipped pixel (255,255,255)
        ratio = ratio * (1 - t) + t                              # is neutral and not magenta (the fitted tail there is unconstrained)
        lut[:, c] = SRGB8 * ratio
        used[c] = n_eq
    log(f"camera curve for R/B relative to G estimated from {used.get(0, 0)}/{used.get(2, 0)} pixel pairs")
    return lut.astype(np.float32)


def find_blank(imgs, min_frac=0.002):
    """Large pure-white areas that touch the top / bottom edge and are white in the darkest AND the brightest
    exposure: the empty part of a panorama (missing zenith / nadir), not a burnt-out highlight."""
    if len(imgs) < 2:
        return None
    white = (imgs[0].min(axis=2) >= 253 * (full_scale(imgs[0]) / 255)) & (imgs[-1].min(axis=2) >= 253 * (full_scale(imgs[-1]) / 255))
    if not white.any():
        return None
    n, lab, st, _ = cv2.connectedComponentsWithStats(white.astype(np.uint8), connectivity=8)
    H = white.shape[0]
    keep = [i for i in range(1, n) if st[i, cv2.CC_STAT_AREA] >= min_frac * white.size
            and (st[i, cv2.CC_STAT_TOP] == 0 or st[i, cv2.CC_STAT_TOP] + st[i, cv2.CC_STAT_HEIGHT] >= H)]
    if not keep:
        return None
    blank = np.isin(lab, keep).astype(np.uint8)
    return cv2.dilate(blank, np.ones((5, 5), np.uint8)) > 0


def weights(img):
    """Per-pixel quality of one exposure: best in the mid tones, 0 where clipped or too dark."""
    sc = np.float32(full_scale(img))
    y = img.astype(np.float32).mean(axis=2) / sc
    valid = (img.max(axis=2) / sc < HI) & (y > LO)
    w = np.clip(1 - np.abs(2 * y - 1), 0, 1) * valid
    return w.astype(np.float32), valid


def align_flow(imgs, ev, lin, ref, max_shift=24.0, f=0.5):
    """Warp every exposure onto the reference one, neighbour to neighbour (middle -> outwards), with dense
    optical flow at half resolution. The flow is dropped where it does not reduce the local difference."""
    n = len(imgs)
    H, W = imgs[0].shape[:2]
    sm = [cv2.resize(i, None, fx=f, fy=f, interpolation=cv2.INTER_AREA) for i in imgs]
    h, w = sm[0].shape[:2]
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    GX, GY = np.meshgrid(np.arange(W, dtype=np.float32), np.arange(H, dtype=np.float32))

    def matched(k):                                   # gray picture of image k brought to the reference exposure
        m = lin(sm[k]) / np.float32(2.0 ** (ev[k] - ev[ref]))
        g = C.srgb_enc(np.clip(m, 0, 1)).mean(axis=2).astype(np.float32)
        sc = np.float32(full_scale(sm[k]))
        y = sm[k].astype(np.float32).mean(axis=2) / sc
        return g, (sm[k].max(axis=2) / sc < HI) & (y > LO)

    dis = cv2.DISOpticalFlow.create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    out = list(imgs)
    cur = {ref: matched(ref)}
    kept, shifts = {ref: 1.0}, {ref: 0.0}
    for k in list(range(ref + 1, n)) + list(range(ref - 1, -1, -1)):
        prev = k - 1 if k > ref else k + 1
        ga, va = cur[prev]
        gb, vb = matched(k)
        ok = va & vb
        a8 = np.where(ok, ga * 255, 128).astype(np.uint8)
        b8 = np.where(ok, gb * 255, 128).astype(np.uint8)
        flow = dis.calc(a8, b8, None)
        flow = np.clip(cv2.GaussianBlur(flow, (0, 0), 2), -max_shift * f, max_shift * f)
        wb = cv2.remap(gb, gx + flow[..., 0], gy + flow[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        e0 = cv2.GaussianBlur(np.abs(ga - gb) * ok, (0, 0), 6)
        e1 = cv2.GaussianBlur(np.abs(ga - wb) * ok, (0, 0), 6)
        keep = cv2.GaussianBlur((e1 <= e0).astype(np.float32), (0, 0), 6)           # 1 = flow helps here
        evidence = cv2.GaussianBlur(ok.astype(np.float32), (0, 0), 6)               # both images show content here
        keep *= np.clip(evidence * 2.5 - 0.25, 0, 1)                                 # no content -> no flow (it would be noise)
        flow *= keep[..., None]
        kept[k], shifts[k] = float(keep.mean()), float(np.median(np.abs(flow)) / f)
        full = cv2.resize(flow, (W, H), interpolation=cv2.INTER_LINEAR) / f
        out[k] = cv2.remap(imgs[k], GX + full[..., 0], GY + full[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        cur[k] = (cv2.remap(gb, gx + flow[..., 0], gy + flow[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE),
                  cv2.remap(vb.astype(np.uint8), gx + flow[..., 0], gy + flow[..., 1], cv2.INTER_NEAREST) > 0)
    return out, [shifts[k] for k in range(n)], [kept[k] for k in range(n)]


def merge(imgs, ev, lin, mode="single", sigma=None, power=8.0):
    H, W = imgs[0].shape[:2]
    raw, valids = [], []
    for im in imgs:
        w, v = weights(im)
        raw.append(w); valids.append(v)
    ws = raw
    if mode == "single":              # soft winner-take-all: smooth the weights, sharpen relative to the best, keep validity
        sigma = sigma or max(3.0, W / 300)
        sm = [cv2.GaussianBlur(w, (0, 0), sigma) for w in raw]
        top = np.maximum.reduce(sm)
        ws = [((s / np.maximum(top, 1e-12)) ** np.float32(power)) * v + np.float32(1e-9) * r
              for s, v, r in zip(sm, valids, raw)]
        del sm, top
    num = np.zeros((H, W, 3), np.float32)
    den = np.zeros((H, W), np.float32)
    for im, w, e in zip(imgs, ws, ev):
        num += w[..., None] * lin(im) / np.float32(2.0 ** e)
        den += w
    hdr = num / np.maximum(den, 1e-30)[..., None]
    anyvalid = np.logical_or.reduce(valids)
    dark = int(np.argmin(ev))                  # nothing usable anywhere: darkest exposure (a lower bound)
    nodata = ~anyvalid
    hdr[nodata] = (lin(imgs[dark]) / np.float32(2.0 ** ev[dark]))[nodata]
    return hdr.astype(np.float32)


def parse_wb(text):
    """'none' | 'auto' | 'r,g,b' (multipliers) -> ('none'|'auto'|'manual', gains or None)"""
    t = (text or "none").strip().lower()
    if t in ("none", "off", ""):
        return "none", None
    if t == "auto":
        return "auto", None
    g = [float(x) for x in t.replace(";", ",").split(",")]
    if len(g) != 3 or min(g) <= 0:
        raise ValueError("--wb needs 'none', 'auto' or three positive multipliers like 1.2,1,0.8")
    return "manual", np.array(g, np.float64)


def estimate_white_balance(hdr, nodata=None, iters=10):
    """Gains (R, G, B) that make the near-neutral parts of the picture neutral.
    Plain gray-world fails when a big coloured area dominates (green floor, red trucks), so it starts with
    gray-world and then repeatedly uses only the pixels that are close to neutral under the current gains
    (walls, ceilings, concrete); the acceptance radius shrinks every round."""
    sub = hdr[::4, ::4].astype(np.float64)
    L = sub @ C.LUM
    ok = L > 0
    if nodata is not None:
        ok &= ~nodata[::4, ::4]
    if ok.sum() < 1000:
        return np.ones(3)
    lo, hi = np.percentile(L[ok], [15, 97])               # not the noisy darks, not the lamps / sky
    mid = ok & (L >= lo) & (L <= hi)
    gains = np.ones(3)
    tau = 0.30
    for _ in range(iters):
        x = sub * gains
        sx = x.sum(axis=2) + 1e-12
        dist = np.hypot(x[..., 0] / sx - 1 / 3, x[..., 2] / sx - 1 / 3)
        near = mid & (dist < tau)
        if near.sum() < 0.003 * mid.sum():
            break
        mean = np.array([x[..., c][near].mean() for c in range(3)])
        gains *= np.clip(mean[1] / np.maximum(mean, 1e-12), 0.6, 1.6)
        tau = max(0.06, tau * 0.8)
    gains = np.clip(gains / gains[1], 0.35, 2.8)
    return gains


def apply_white_balance(hdr, gains, strength=1.0):
    """Multiply the channels; the luminance of the picture stays the same (a pure colour shift)."""
    g = np.asarray(gains, np.float64) ** float(strength)
    g = g / np.dot(C.LUM, g)                              # luminance weights stay at 1 -> brightness unchanged
    return (hdr * g.astype(np.float32)).astype(np.float32)


def desaturate_highlights(hdr, start=4.0, end=8.5, strength=1.0):
    """The brighter, the whiter: colours of very bright light (glare around the sun, glints) fade to neutral.
    start / end are in stops above diffuse white after an automatic exposure (mid grey = 0.18); between them the
    colour is faded out smoothly. JPEG cameras tint the shoulder of the highlights (e.g. a yellow glow around the
    sun) and that colour is not reliable. Luminance is kept exactly."""
    if strength <= 0:
        return hdr
    L = luminance(hdr)
    stops = np.log2(np.maximum(L * 2.0 ** C.auto_ev(hdr), 1e-9))
    t = np.clip((stops - start) / (end - start), 0, 1)
    keep = 1 - strength * (t * t * (3 - 2 * t))                 # 1 = original colour, 0 = neutral
    return (L[..., None] + (hdr - L[..., None]) * keep[..., None].astype(np.float32)).astype(np.float32)


def fix_clipped(hdr, dark_img, margin=1.25, grow=6, min_hole=250, nodata=None):
    k = max(dark_img.shape[1], 1) / 6000.0                  # all sizes below are tuned for 6000 px wide pictures
    grow = max(2, round(grow * k))
    min_hole = max(6, int(min_hole * k * k))
    ksz = max(3, int(round(7 * k)) | 1)
    rsig = max(1.0, 4 * k)
    lsig = max(6.0, 25 * k)
    """Regions clipped even in the darkest exposure: neutral white that is at least as bright as
    (a) the brightest valid pixel of the picture and (b) the glare right around the region, times margin.
    The region is consolidated (closing, small holes filled) and covered completely, so nothing of other
    exposures shines through it; only the OUTER edge is feathered. Never darkens anything."""
    sc = np.float32(full_scale(dark_img))
    # only pixels that are white in ALL channels are treated as burnt out (sun, lamps, glints). A sunlit coloured window has R / G at
    # the limit but still shows structure in the darkest exposure: it must keep what the exposures delivered.
    clip = (dark_img.max(axis=2) / sc >= CLIP_MAX) & (dark_img.min(axis=2) / sc >= CLIP_MIN)
    if nodata is not None:
        clip &= ~nodata
    clip = clip.astype(np.uint8)
    if not clip.any():
        return hdr, 0.0, 0.0
    clip = cv2.morphologyEx(clip, cv2.MORPH_CLOSE, np.ones((ksz, ksz), np.uint8))   # close specks / fringes of the mask
    holes = (1 - clip).astype(np.uint8)                                          # fill small unclipped holes inside it
    n, lab, stats, _ = cv2.connectedComponentsWithStats(holes, connectivity=4)
    small = np.isin(lab, [i for i in range(1, n) if stats[i, cv2.CC_STAT_AREA] < min_hole])
    clip[small] = 1
    clip = (cv2.GaussianBlur(clip.astype(np.float32), (0, 0), rsig) > 0.45).astype(np.uint8)   # round the blocky JPEG edges
    near =cv2.dilate(clip, np.ones((2 * grow + 1, 2 * grow + 1), np.uint8)) > 0
    good = ~near if nodata is None else (~near & ~nodata)
    top = hdr.max(axis=2)
    peak = float(np.percentile(top[good], 99.999))                               # brightest valid pixels (incl. the glare)
    # never invent more than the data shows: the plateau may exceed the level the darkest exposure recorded in the burnt-out
    # region by at most nothing (it is flat at that level, but at least as bright as the brightest valid pixel). Lifting it
    # further produced a visible terrace around big panes / windows.
    c0 = float(np.percentile(top[clip > 0], 99))
    target = max(peak, min(peak * margin, c0))
    gf = good.astype(np.float32)
    local = cv2.GaussianBlur(top * gf, (0, 0), lsig) / np.maximum(cv2.GaussianBlur(gf, (0, 0), lsig), 1e-3)
    core = clip.astype(np.float32)
    dist = cv2.distanceTransform(clip, cv2.DIST_L2, 5)                           # px inside the region, 0 at its edge
    # fade length grows with the size of each burnt-out region: a thin streak fades in a few pixels, a big pane / sun disc
    # as a smooth dome over about half its radius (no visible 'terrace' between data level and plateau)
    n_c, lab_c = cv2.connectedComponents(clip, connectivity=8)
    rmax = np.zeros(n_c, np.float32)
    np.maximum.at(rmax, lab_c[clip > 0], dist[clip > 0])
    ramp = np.maximum(max(4.0, RAMP * k), 0.6 * rmax[lab_c]).astype(np.float32)
    w = np.clip(dist / ramp, 0, 1)
    w = w * w * (3 - 2 * w)
    plateau = (1 - w) * np.maximum(local, 1e-6) + w * target                     # edge = the glare around, core = white
    cover = np.maximum(cv2.GaussianBlur(core, (0, 0), max(2.0, 9 * k)), core)    # 1 inside, a wide feather outwards
    pc = plateau * cover
    ratio = pc / np.maximum(hdr.max(axis=2), 1e-6)                               # plateau relative to what is there now
    m = np.clip((ratio - 0.7) / 0.6, 0, 1)
    m = (m * m * (3 - 2 * m))[..., None]                                         # 0 = keep the picture, 1 = neutral white
    out = hdr * (1 - m) + pc[..., None] * m                                      # fade to neutral (no tinted rim)
    return out.astype(np.float32), peak, target


def run(paths, mode="single", align="flow", ev=None, margin=1.25, curve="rb", desat=1.0, wb="none", wb_strength=1.0, step=None, log=print):
    t0 = time.time()
    imgs = [read_image(p) for p in paths]
    if len({(i.shape, i.dtype) for i in imgs}) != 1:
        raise RuntimeError("the images have different sizes or bit depths")
    order = np.argsort([float(i[::8, ::8].mean()) for i in imgs])                # dark -> bright
    imgs = [imgs[i] for i in order]
    names = [os.path.basename(paths[i]) for i in order]
    ref = len(imgs) // 2
    lin = Lin()
    if curve == "rb":                                  # R / B curves relative to G: removes colour shifts between exposures
        lut = calibrate_rb(imgs, log=log)
        if lut is not None:
            lin = Lin(lut)
    if ev is None:
        ev, spreads = estimate_ev(imgs, lin)
        if step:                                       # steps known: fix the curve exponent so that they come out right
            est = float(np.median(np.abs(np.diff(ev))))
            k = float(step) / est
            lin = Lin(lin.lut, k)
            ev = [(i - ref) * float(step) for i in range(len(imgs))]
            log(f"exposure step {step:g} EV given: the estimated {est:.2f} EV was too large for a flatter camera curve "
                f"-> curve exponent {k:.2f}")
    else:
        ev = list(ev)
    ev = [e - ev[ref] for e in ev]
    log(f"order (dark -> bright): {names}")
    log(f"EV relative to the middle one: {[round(e, 2) for e in ev]}")
    if align == "flow":
        imgs, shifts, kept = align_flow(imgs, ev, lin, ref)
        log(f"aligned (optical flow, neighbour to neighbour); typical shift px {[round(s, 1) for s in shifts]}; "
            f"flow kept on {[round(k * 100) for k in kept]} % of the picture")
    blank = find_blank(imgs)
    if blank is not None:
        log(f"empty white area at the picture edge ({blank.mean() * 100:.1f} % of the picture) is treated as 'no data' and made black")
    hdr = merge(imgs, ev, lin, mode)
    wb_mode, wb_gains = parse_wb(wb)
    if wb_mode == "auto":
        wb_gains = estimate_white_balance(hdr, blank)
    if wb_mode != "none":
        hdr = apply_white_balance(hdr, wb_gains, wb_strength if wb_mode == "auto" else 1.0)
        log(f"white balance ({wb_mode}): channel gains R {wb_gains[0]:.3f}  G {wb_gains[1]:.3f}  B {wb_gains[2]:.3f}"
            + (f" at strength {wb_strength:g}" if wb_mode == "auto" and wb_strength != 1 else ""))
    hdr = desaturate_highlights(hdr, strength=desat)
    hdr, peak, target = fix_clipped(hdr, imgs[int(np.argmin(ev))], margin, nodata=blank)
    if blank is not None:
        hdr[blank] = 0
    if target:
        log(f"burnt-out regions: brightest valid pixel {peak:.2f} -> clipped areas set to {target:.2f} (x{margin})")
    log(f"merged {len(imgs)} images in {time.time() - t0:.1f} s")
    return hdr


BRACKET_EXTS = (".jpg", ".jpeg", ".tif", ".tiff", ".png")


def group_series(paths):
    """Sort exposures into series by file name: '<name>_<number>.<ext>' -> series '<name>' (PTGui style).

    Folders are searched including sub folders. Series are kept per folder. Returns
    (groups, skipped): groups = [(folder, name, [files in number order])] with at least 2 files each,
    skipped = files that are not part of a series (no '_<number>' at the end, or alone)."""
    files = []
    for p in paths:
        if os.path.isdir(p):
            for root, _dirs, names in os.walk(p):
                files += [os.path.join(root, n) for n in sorted(names)]
        else:
            files.append(p)
    series, skipped = {}, []
    for p in files:
        stem, ext = os.path.splitext(os.path.basename(p))
        if ext.lower() not in BRACKET_EXTS:
            continue
        m = re.match(r"^(.+)_(\d+)$", stem)
        if not m:
            skipped.append(p)
            continue
        series.setdefault((os.path.dirname(os.path.abspath(p)), m.group(1)), []).append((int(m.group(2)), p))
    groups = []
    for (folder, name), items in sorted(series.items()):
        items.sort()
        if len(items) < 2:
            skipped.append(items[0][1])
            continue
        groups.append((folder, name, [p for _n, p in items]))
    return groups, skipped


def batch_output(folder, name):
    return os.path.join(folder, f"{name}_merged.hdr")


def run_batch(paths, overwrite=False, log=print, progress=None, **opts):
    """Merge every series found in `paths` (files and / or folders); result '<name>_merged.hdr' next to the sources.

    progress(i, n, name) is called before each series. A series that fails does not stop the others.
    Returns [(name, out_path or None, 'done' | 'skipped (exists)' | 'FAILED: ...')]."""
    groups, skipped = group_series(paths)
    for p in skipped:
        log(f"not part of a series (needs '<name>_<number>' and 2 or more files): {os.path.basename(p)}")
    results = []
    for i, (folder, name, files) in enumerate(groups):
        out = batch_output(folder, name)
        if progress:
            progress(i, len(groups), name)
        if os.path.exists(out) and not overwrite:
            log(f"[{name}] {os.path.basename(out)} exists - skipped (use 'replace existing' to merge again)")
            results.append((name, out, "skipped (exists)"))
            continue
        log(f"[{name}] merging {len(files)} images ...")
        try:
            hdr = run(files, log=lambda m, n=name: log(f"[{n}] {m}"), **opts)
            C.save_reference_hdr(hdr, out)
            del hdr
            log(f"[{name}] written {out}")
            results.append((name, out, "done"))
        except Exception as e:  # noqa: BLE001
            log(f"[{name}] FAILED: {e}")
            results.append((name, None, f"FAILED: {e}"))
    return results


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("images", nargs="+")
    ap.add_argument("--batch", action="store_true",
                    help="the inputs are files and / or folders with several series named '<name>_<number>.jpg'; "
                         "every series becomes '<name>_merged.hdr' next to its sources")
    ap.add_argument("--replace", action="store_true", help="batch: merge again even if '<name>_merged.hdr' exists")
    ap.add_argument("--out", default="merged.hdr")
    ap.add_argument("--mode", choices=("single", "blend"), default="single")
    ap.add_argument("--align", choices=("none", "flow"), default="flow")
    ap.add_argument("--curve", choices=("rb", "srgb"), default="rb")
    ap.add_argument("--step", type=float, default=None,
                    help="EV step between the exposures if you know it and it is equal (e.g. 2): fixes the highlights; "
                         "without it the step is estimated and tends to come out ~1.4x too large for JPEGs")
    ap.add_argument("--ev", default=None, help="comma separated EVs in the order given on the command line (optional)")
    ap.add_argument("--clip-margin", type=float, default=1.25)
    ap.add_argument("--wb", default="none", help="white balance: none | auto | r,g,b multipliers")
    ap.add_argument("--wb-strength", type=float, default=1.0, help="auto white balance: 0 = none .. 1 = full")
    ap.add_argument("--highlight-desat", type=float, default=1.0, help="0 = off .. 1 = fade the colour of very bright light to white")
    a = ap.parse_args()
    if a.batch:
        res = run_batch(a.images, a.replace, mode=a.mode, align=a.align, margin=a.clip_margin, curve=a.curve,
                        desat=a.highlight_desat, wb=a.wb, wb_strength=a.wb_strength, step=a.step)
        print("\n".join(f"{n}: {s}" for n, _o, s in res) or "no series found")
        sys.exit(0 if all(not s.startswith("FAILED") for _n, _o, s in res) else 1)
    ev = None
    if a.ev:
        ev = [float(x) for x in a.ev.replace(";", ",").split(",")]
        if len(ev) != len(a.images):
            sys.exit("--ev needs one value per image")
        order = np.argsort([float(read_image(p)[::8, ::8].mean()) for p in a.images])
        ev = [ev[i] for i in order]
    hdr = run(a.images, a.mode, a.align, ev, a.clip_margin, a.curve, a.highlight_desat, a.wb, a.wb_strength, a.step)
    C.save_reference_hdr(hdr, a.out)
    print("written", a.out)


if __name__ == "__main__":
    main()
