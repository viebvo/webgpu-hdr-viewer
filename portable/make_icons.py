"""Draws the two program icons (run once; the .ico files are used by the PyInstaller builds and the windows).
converter_icon.ico: a feather over a wide panorama frame        viewer_icon.ico: an eye with a panorama in the iris"""
import math
import os
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
S = 1024                                  # drawn large, scaled down (smooth edges)


def pano_strip(w, h):
    """a little sunset panorama: sky gradient, sun, a hill line"""
    im = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(im)
    for y in range(h):
        t = y / max(1, h - 1)
        d.line((0, y, w, y), fill=(int(40 + 215 * t), int(90 + 90 * t), int(190 - 110 * t)))
    r = h * 0.18
    d.ellipse((w * 0.62 - r, h * 0.55 - r, w * 0.62 + r, h * 0.55 + r), fill=(255, 240, 190))
    pts = [(x, h * (0.72 + 0.08 * math.sin(x / w * 9) + 0.05 * math.sin(x / w * 23))) for x in range(0, w + 1, 8)]
    d.polygon(pts + [(w, h), (0, h)], fill=(30, 35, 55))
    return im


def converter_icon():
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    # the panorama frame (2:1), lower left
    x0, y0, x1, y1 = 60, 430, 900, 850
    im.paste(pano_strip(x1 - x0, y1 - y0), (x0, y0))
    d.rounded_rectangle((x0, y0, x1, y1), radius=40, outline=(245, 245, 245), width=36)
    # the feather: a curved vane along a diagonal quill, upper right
    def along(t, off):                    # point on the quill (t 0..1, tip -> top) shifted sideways by off
        ax, ay = 300 + t * 640, 980 - t * 900
        bend = math.sin(t * math.pi) * 60
        nx, ny = 0.814, 0.581              # normal of the diagonal
        return ax + nx * (off + bend), ay + ny * (off + bend)
    left = [along(t / 40, -(math.sin(t / 40 * math.pi) ** 0.8) * 150 * (0.25 + 0.75 * t / 40)) for t in range(4, 41)]
    right = [along(t / 40, (math.sin(t / 40 * math.pi) ** 0.8) * 130 * (0.25 + 0.75 * t / 40)) for t in range(40, 3, -1)]
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).polygon([(x + 18, y + 18) for x, y in left + right], fill=(0, 0, 0, 120))
    im.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(14)))
    d.polygon(left + right, fill=(250, 250, 250), outline=(120, 130, 150))
    for t in range(8, 38, 4):             # barbs
        a, b = along(t / 40, 0), along(t / 40 + 0.05, -(math.sin(t / 40 * math.pi) ** 0.8) * 140 * (0.25 + 0.75 * t / 40))
        d.line((a, b), fill=(170, 180, 200), width=8)
    d.line([along(t / 40, 0) for t in range(0, 41)], fill=(90, 95, 110), width=18)
    return im


def viewer_icon():
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    cx, cy = S / 2, S / 2
    eye = [(cx + 470 * math.cos(a), cy - 290 * math.sin(a) * abs(math.sin(a)) ** 0.15) for a in
           [i / 200 * 2 * math.pi for i in range(200)]]
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).polygon(eye, fill=255)
    white = Image.new("RGBA", (S, S), (248, 248, 250, 255))
    im.paste(white, (0, 0), mask)
    # iris = a round panorama, pupil, highlight
    r = 230
    iris = pano_strip(2 * r, 2 * r).convert("RGBA")
    im_mask = Image.new("L", (2 * r, 2 * r), 0)
    ImageDraw.Draw(im_mask).ellipse((0, 0, 2 * r - 1, 2 * r - 1), fill=255)
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    layer.paste(iris, (int(cx - r), int(cy - r)), im_mask)
    clip = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    clip.paste(layer, (0, 0), mask)
    im.alpha_composite(clip)
    d = ImageDraw.Draw(im)
    d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(30, 40, 70), width=22)
    p = 88
    d.ellipse((cx - p, cy - p, cx + p, cy + p), fill=(15, 15, 25))
    d.ellipse((cx + 60, cy - 120, cx + 130, cy - 50), fill=(255, 255, 255, 230))
    d.line(eye + [eye[0]], fill=(40, 50, 80), width=34, joint="curve")
    return im


def save(im, name):
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    big = im.resize((256, 256), Image.LANCZOS)
    big.save(os.path.join(HERE, name + ".ico"), sizes=sizes)
    big.save(os.path.join(HERE, name + ".png"))


if __name__ == "__main__":
    save(converter_icon(), "converter_icon")
    save(viewer_icon(), "viewer_icon")
    print("ok")
