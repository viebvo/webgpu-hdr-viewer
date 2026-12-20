"""Overview page of a folder of web packages (thumbnails + links), with groups and a page template.

    python overview.py PANOS_DIR [--template my-template.html] [--out index.html] [--thumbs-dir DIR]
    python overview.py --print-default-template > my-template.html

Every package folder (with pano.json) becomes a card. A package can belong to one or several GROUPS (`"groups": ["Name", ...]`
in its pano.json; set them in the converter). The page shows the pictures without a group first, then one section per group
(sections are ordered by `order` in `PANOS_DIR/groups.json`, then by name; the same file can give a group an intro `text`):

    { "Cement Works, May 2012": { "text": "Photographed in May 2012 ...", "order": 1 } }

Inside a section the pictures are in the order of `PANOS_DIR/order.json` ({"panoramas": ["folder name", ...]}, written by the
converter when rows are moved); pictures that are not in it come last. Without that file: by folder name.

TEMPLATE = an ordinary HTML file. Rules (the built-in default shows all of them, print it with --print-default-template):

  {{CONTENT}}                      where the generated sections go (required)
  <!-- hdrpano: url="..." ... -->  settings, removed from the output:
        url           link of a card,    {name} = folder name           default  {name}/view.html
        thumb         image of a card,   {name}                         default  thumbs/{name}.jpg
        thumb_width   make <thumbs-dir>/<name>.jpg this wide (0 = no)   default  480
                      (thumbs-dir = "thumbs" next to the page unless --thumbs-dir is given; thumb = "{name}/base.webp" + 0 uses the big picture)
        hdr_thumb     1 = also make <thumbs-dir>/<name>.avif, a real HDR thumbnail (10 bit AVIF, PQ). Needs the Python package
                      "imagecodecs" (pip install imagecodecs) - without it only the JPEGs are made.   default  0
                      Use it in the card as  <picture>{{#THUMB_HDR}}<source srcset="{{THUMB_HDR}}" type="image/avif">{{/THUMB_HDR}}<img src="{{THUMB}}"></picture>
        encoding      encoding of the written file                      default  utf-8
        newline       lf | crlf                                         default  lf
  <template id="hdrpano-top">    block for the pictures without a group:   {{CARDS}}
  <template id="hdrpano-group">  block of one group:   {{GROUP_TITLE}} {{GROUP_TEXT}} {{CARDS}}
  <template id="hdrpano-group-card">  (optional) the picture inside a group; default = hdrpano-card
  <template id="hdrpano-card">   one picture:   {{URL}} {{THUMB}} {{TITLE}} {{SHORT_TITLE}} {{INFO}} {{DATE}} (pano.json "date", else from a YYYYMMDD folder name) {{NAME}}
                                 {{WIDTH}} {{HEIGHT}} {{THUMB_W}} {{THUMB_H}} {{THUMB_HDR}} (HDR thumbnail, empty when there is none) {{EV}} {{GROUPS}}
  {{#KEY}} ... {{/KEY}}            only when KEY is not empty (e.g. {{#DATE}}<span>{{DATE}}</span>{{/DATE}})
  {{COUNT}}                        number of pictures, usable anywhere
Snippets the template does not define are taken from the built-in default.
"""
import argparse
import html
import json
import os
import re
import sys
import urllib.parse

DEFAULT_TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>HDR panoramas</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<!-- hdrpano: url="{name}/view.html" thumb="thumbs/{name}.jpg" thumb_width="480" -->
<style>
body{margin:0;background:#222;color:#ddd;font:14px system-ui,sans-serif;padding:18px}
h1{font-size:20px;margin:0 0 4px} h2{font-size:17px;margin:26px 0 2px} p{color:#888;margin:0 0 14px;font-size:12px}
.g{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:12px}
.c{display:flex;flex-direction:column;gap:4px;background:#2c2c2c;border:1px solid #444;border-radius:8px;
   padding:8px;text-decoration:none;color:#ddd}.c:hover{border-color:#c9a227}
.c img{width:100%;aspect-ratio:2/1;object-fit:cover;border-radius:4px;background:#111}
.c b{font-weight:600}.c span{color:#888;font-size:12px}
</style></head><body>
<h1>HDR panoramas</h1>
<p>Click a panorama to open it. Needs Chrome / Edge / Brave (HDR display with HDR switched on for the real HDR look).</p>
{{CONTENT}}
</body></html>

<template id="hdrpano-top">
<div class="g">
  {{CARDS}}
</div>
</template>

<template id="hdrpano-group">
<h2>{{GROUP_TITLE}}</h2>
{{#GROUP_TEXT}}<p>{{GROUP_TEXT}}</p>{{/GROUP_TEXT}}
<div class="g">
  {{CARDS}}
</div>
</template>

<template id="hdrpano-card">
<a class="c" href="{{URL}}"><img src="{{THUMB}}" loading="lazy" alt="{{TITLE}}"><b>{{TITLE}}</b><span>{{INFO}}</span></a>
</template>
"""

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


# ------------------------------------------------------------------ packages
def scan(panos_dir):
    """[(name, folder, meta)] of every sub folder with a pano.json, in page order (order.json, else by name)."""
    res = []
    for name in page_order(os.listdir(panos_dir), load_order(panos_dir)):
        d = os.path.join(panos_dir, name)
        pj = os.path.join(d, "pano.json")
        if os.path.isfile(pj):
            try:
                with open(pj, encoding="utf-8") as f:
                    res.append((name, d, json.load(f)))
            except (OSError, ValueError):
                continue
    return res


def groups_of(meta):
    g = meta.get("groups") or []
    return [str(x).strip() for x in g if str(x).strip()] if isinstance(g, list) else []


def load_groups_file(panos_dir):
    try:
        with open(os.path.join(panos_dir, "groups.json"), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def sort_groups(names, gmeta):
    """Group names in the order of the page: `order` in groups.json, then by name."""
    def key(g):
        n = gmeta[g].get("order", 1e9) if isinstance(gmeta.get(g), dict) else 1e9
        return (n if isinstance(n, (int, float)) else 1e9, g.lower())
    return sorted(set(names), key=key)


ORDER_FILE = "order.json"


def load_order(panos_dir):
    """Folder names in the order the user gave them ([] = none saved)."""
    try:
        with open(os.path.join(panos_dir, ORDER_FILE), encoding="utf-8") as f:
            d = json.load(f)
        return [str(n) for n in d["panoramas"]]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def page_order(names, order):
    """names sorted by the saved order; names that are not in it come last, by name."""
    pos = {}
    for i, n in enumerate(order):
        pos.setdefault(n.lower(), i)
    return sorted(names, key=lambda n: (pos.get(n.lower(), len(order)), n.lower()))


def _write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)                                    # never a half written file


def save_order(panos_dir, names):
    """Save the order; [] = back to the folder names (removes the file)."""
    path = os.path.join(panos_dir, ORDER_FILE)
    if names:
        _write_json(path, {"panoramas": list(names)})
    elif os.path.isfile(path):
        os.remove(path)


def save_group_order(panos_dir, names):
    """Number the groups in groups.json in this order; texts and everything else in the file stay."""
    path = os.path.join(panos_dir, "groups.json")
    data = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)                              # unreadable: ValueError, the file is left alone
        if not isinstance(data, dict):
            raise ValueError("groups.json is not a list of groups")
    for i, g in enumerate(names):
        data[g] = {**(data[g] if isinstance(data.get(g), dict) else {}), "order": i}
    _write_json(path, data)


def move_in_order(order, shown, section, moved, gap):
    """New order after `moved` was dropped at position `gap` of the list `shown` (all names as listed, section by section;
    section[name] = its section). A picture never leaves its section: dropped outside, it goes to the near end of it.
    Only the moved names change their place in `order`."""
    order, moved = list(order), set(moved)
    for sec in dict.fromkeys(section[n] for n in shown if n in moved):
        block = [n for n in shown if n in moved and section[n] == sec]
        rest = [(i, n) for i, n in enumerate(shown) if section[n] == sec and n not in moved]
        if not rest:
            continue
        after = [n for i, n in rest if i >= gap]
        order = [n for n in order if n not in block]
        at = order.index(after[0]) if after else order.index(rest[-1][1]) + 1
        order[at:at] = block
    return order


def make_thumb(pkg_dir, dest, width):
    """Thumbnail `dest` (JPEG, `width` px wide) of the package's start view (360 deg) or whole picture; reused while it is
    newer than base.webp and pano.json (the start view lives there). -> (w, h)"""
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None                # our own, trusted pictures (an 11000 x 5500 panorama is over PIL's warning limit)
    src = os.path.join(pkg_dir, "base.webp")
    if os.path.isfile(dest) and os.path.getmtime(dest) >= max(os.path.getmtime(src), os.path.getmtime(os.path.join(pkg_dir, "pano.json"))):
        with Image.open(dest) as t:
            if t.width == width:
                return t.size
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    import convert
    im = convert.start_view_preview(pkg_dir, width * 2)     # 360 deg packages: the start view; others: the whole picture
    im = im.resize((width, max(1, round(width * im.height / im.width))), Image.LANCZOS)
    im.save(dest, quality=84, optimize=True)
    return im.size


def _pq(nits):
    import numpy as np
    m1, m2, c1, c2, c3 = 2610 / 16384, 2523 / 4096 * 128, 3424 / 4096, 2413 / 4096 * 32, 2392 / 4096 * 32
    y = np.power(np.clip(nits / 10000.0, 0, 1), m1)
    return np.power((c1 + c2 * y) / (1 + c3 * y), m2)


def hdr_thumb_available():
    try:
        import imagecodecs  # noqa: F401
        import convert  # noqa: F401
        return True
    except ImportError:
        return False


def make_thumb_hdr(pkg_dir, dest, width, white_nits=203.0):
    """HDR thumbnail `dest` (AVIF, 10 bit, PQ / BT.2020, `width` px wide): the HDR picture rebuilt from base.webp + gain.webp,
    exposed like the viewer's start view, the highlights end in the viewer's shoulder (peak 6x). Reused while newer than base.webp.
    imagecodecs cannot label the colour space, so the 'colr' box of the file is patched afterwards (same size). -> True when written."""
    import numpy as np
    from PIL import Image
    import imagecodecs
    import convert
    Image.MAX_IMAGE_PIXELS = None
    src = os.path.join(pkg_dir, "base.webp")
    if os.path.isfile(dest) and os.path.getmtime(dest) >= max(os.path.getmtime(src), os.path.getmtime(os.path.join(pkg_dir, "pano.json"))):
        return True
    img, m = convert.decode_package(pkg_dir)
    if m.get("projection") in ("angular", "mirror"):     # light probe: unrolled to the usual 2:1 picture
        import cubemap
        img = cubemap.probe_to_equi(img, m["projection"], min(4 * width, 2 * img.shape[1]))
    if convert._is_full_sphere(m):                       # 360 deg: the start view, like the JPEG thumbnail
        if img.shape[1] > 8 * width:
            f = 8 * width / img.shape[1]
            img = np.stack([np.asarray(Image.fromarray(np.ascontiguousarray(img[..., c]), "F").resize(
                (8 * width, max(1, round(img.shape[0] * f))), Image.BOX), np.float32) for c in range(3)], axis=-1)
        img = convert.start_view(img, m.get("view"), 2 * width)
    ev = m["viewExposure"] if isinstance(m.get("viewExposure"), (int, float)) else m["exposure"]
    h = max(1, round(img.shape[0] * width / img.shape[1]))
    img = np.stack([np.asarray(Image.fromarray(np.ascontiguousarray(img[..., c]), "F").resize((width, h), Image.BOX), np.float32)
                    for c in range(3)], axis=-1)
    img = convert.shoulder(np.maximum(img * np.float32(2.0 ** ev), 0), 6.0)
    m709_2020 = np.array([[0.6274, 0.3293, 0.0433], [0.0691, 0.9195, 0.0114], [0.0164, 0.0880, 0.8956]], np.float32)
    sig = _pq(np.clip(img @ m709_2020.T, 0, None) * white_nits)
    data = bytearray(imagecodecs.avif_encode(np.round(np.clip(sig, 0, 1) * 1023).astype(np.uint16), level=85, speed=6, bitspersample=10))
    i = bytes(data).find(b"colrnclx")
    if i < 0 or tuple(data[i + 8:i + 14]) != (0, 2, 0, 2, 0, 6):            # primaries 2, transfer 2, matrix 6 = what imagecodecs writes
        return False                                                         # unexpected file layout: no HDR thumbnail rather than a wrong one
    data[i + 8:i + 12] = bytes([0, 9, 0, 16])                                # primaries BT.2020, transfer PQ (matrix stays as encoded)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as f:
        f.write(bytes(data))
    return True


# ------------------------------------------------------------------ template
_DIRECTIVE = re.compile(r"<!--\s*hdrpano:(.*?)-->\s*?\n?", re.S)
_SNIPPET = re.compile(r'<template\s+id="hdrpano-(top|group|group-card|card)"\s*>\n?(.*?)</template>\s*?\n?', re.S)
_COND = re.compile(r"\{\{#(\w+)\}\}(.*?)\{\{/\1\}\}", re.S)


def parse_template(text):
    """-> (page text, settings dict, snippets dict)"""
    cfg = {}
    for m in _DIRECTIVE.finditer(text):
        cfg.update(dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', m.group(1))))
    text = _DIRECTIVE.sub("", text)
    snippets = {m.group(1): m.group(2) for m in _SNIPPET.finditer(text)}
    text = _SNIPPET.sub("", text)
    return text.rstrip("\n") + "\n", cfg, snippets


def fill(tpl, values):
    """Replace {{#K}}..{{/K}} blocks and {{K}} placeholders; a multi-line value keeps the indentation of its placeholder."""
    tpl = _COND.sub(lambda m: m.group(2) if values.get(m.group(1)) else "", tpl)

    def one(m):
        key = m.group(2)
        if key not in values:
            return m.group(0)
        val = str(values[key])
        indent = m.group(1)
        return indent + val.replace("\n", "\n" + indent) if "\n" in val and indent.strip() == "" else indent + val

    # the (?m)^ keeps the leading whitespace of a line so that multi-line values can be indented the same way
    out = re.sub(r"((?m:^[ \t]*)|)\{\{(\w+)\}\}", one, tpl)
    return out


def _esc(text, ascii_only):
    s = html.escape(str(text))
    return s.encode("ascii", "xmlcharrefreplace").decode("ascii") if ascii_only else s


def _date_of(name):
    m = re.match(r"(\d{4})(\d{2})\d{2}", name)
    return f"{MONTHS[int(m.group(2)) - 1]} {m.group(1)}" if m and 1 <= int(m.group(2)) <= 12 else ""


def build(panos_dir, out_file=None, template=None, thumbs_dir=None, log=print):
    """Write the overview page of `panos_dir` (default `<panos_dir>/index.html`) and return the number of pictures.
    `template` = path of a template file (None = built-in). Raises ValueError for an unusable template."""
    panos_dir = os.path.abspath(panos_dir)
    out_file = out_file or os.path.join(panos_dir, "index.html")
    text = DEFAULT_TEMPLATE
    if template:
        with open(template, encoding="utf-8") as f:
            text = f.read()
    page, cfg, snips = parse_template(text)
    dpage, dcfg, dsnips = parse_template(DEFAULT_TEMPLATE)
    if "{{CONTENT}}" not in page:
        raise ValueError(f"the template {os.path.basename(template or '')} has no {{{{CONTENT}}}} placeholder")
    for k, v in dsnips.items():
        snips.setdefault(k, v)
    if not template or not cfg:
        cfg = {**dcfg, **cfg}
    url_pat, thumb_pat = cfg.get("url", dcfg["url"]), cfg.get("thumb", dcfg["thumb"])
    # a template that sets its own thumb path gets no thumbnails unless it says thumb_width
    thumb_w = int(cfg.get("thumb_width", "0" if "thumb" in cfg else dcfg["thumb_width"]) or 0)
    hdr_thumb = (cfg.get("hdr_thumb", "0") == "1" and thumb_w and thumb_pat.endswith(".jpg") and hdr_thumb_available())
    own_thumbs = not thumbs_dir
    thumbs_dir = thumbs_dir or os.path.join(os.path.dirname(os.path.abspath(out_file)), "thumbs")
    enc = cfg.get("encoding", "utf-8")
    ascii_only = enc.lower().replace("-", "").replace("_", "") not in ("utf8",)

    pk = scan(panos_dir)
    gmeta = load_groups_file(panos_dir)

    def card(name, d, meta):
        title = meta.get("title") or name
        tw = th = ""
        if thumb_w and thumbs_dir:
            tw, th = make_thumb(d, os.path.join(thumbs_dir, name + ".jpg"), thumb_w)
        hdr_url = ""
        if hdr_thumb:
            try:
                if make_thumb_hdr(d, os.path.join(thumbs_dir, name + ".avif"), thumb_w):
                    hdr_url = thumb_pat[:-4].format(name=urllib.parse.quote(name)) + ".avif"
            except Exception as e:  # noqa: BLE001  - the JPEG is always there
                log(f"  no HDR thumbnail for {name}: {e}")
        mb = ((meta.get("sizes") or {}).get("base", 0) + (meta.get("sizes") or {}).get("gain", 0)) / 1e6
        ev = meta.get("viewExposure")
        vals = dict(URL=_esc(url_pat.format(name=urllib.parse.quote(name)), ascii_only), THUMB=_esc(thumb_pat.format(name=urllib.parse.quote(name)), ascii_only),
                    TITLE=_esc(title, ascii_only), SHORT_TITLE=_esc(title.split(" - ", 1)[-1] if " - " in title else title, ascii_only),
                    NAME=_esc(name, ascii_only), DATE=_esc(str(meta.get("date") or _date_of(name)), ascii_only),
                    WIDTH=meta.get("width", ""), HEIGHT=meta.get("height", ""), THUMB_W=tw, THUMB_H=th, THUMB_HDR=_esc(hdr_url, ascii_only),
                    EV="auto" if ev is None else f"{ev:g}", GROUPS=_esc(", ".join(groups_of(meta)), ascii_only),
                    INFO=_esc(f"{meta.get('width', '?')}×{meta.get('height', '?')} · {mb:.1f} MB · start EV "
                              f"{'auto' if ev is None else f'{ev:g}'}", ascii_only), COUNT=len(pk))
        return fill(snips["card"].strip("\n"), vals), fill(snips.get("group-card", snips["card"]).strip("\n"), vals)

    both = {name: card(name, d, meta) for name, d, meta in pk}
    cards = {n: c[0] for n, c in both.items()}
    gcards = {n: c[1] for n, c in both.items()}
    ungrouped = [n for n, _d, m in pk if not groups_of(m)]
    names = sort_groups({g for _n, _d, m in pk for g in groups_of(m)}, gmeta)
    blocks = []
    if ungrouped:
        blocks.append(fill(snips["top"].strip("\n"), dict(CARDS="\n".join(cards[n] for n in ungrouped), COUNT=len(pk))))
    for g in names:
        members = [n for n, _d, m in pk if g in groups_of(m)]
        info = gmeta.get(g) if isinstance(gmeta.get(g), dict) else {}
        blocks.append(fill(snips["group"].strip("\n"), dict(
            GROUP_TITLE=_esc(g, ascii_only), GROUP_TEXT=_esc(info.get("text", ""), ascii_only),
            CARDS="\n".join(gcards[n] for n in members), COUNT=len(pk))))
    if own_thumbs and thumb_w and os.path.isdir(thumbs_dir):         # drop thumbnails of pictures that are gone
        keep = {n + ext for n, _d, _m in pk for ext in (".jpg", ".avif")}
        for f in os.listdir(thumbs_dir):
            if f.lower().endswith((".jpg", ".avif")) and f not in keep:
                try:
                    os.remove(os.path.join(thumbs_dir, f))
                except OSError:
                    pass
    result = fill(page, dict(CONTENT="\n".join(blocks), COUNT=len(pk)))
    if cfg.get("newline", "lf").lower() == "crlf":
        result = result.replace("\r\n", "\n").replace("\n", "\r\n")
    os.makedirs(os.path.dirname(os.path.abspath(out_file)), exist_ok=True)
    with open(out_file, "wb") as f:
        f.write(result.encode(enc, "xmlcharrefreplace"))
    return len(pk)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("panos_dir", nargs="?")
    ap.add_argument("--template", default=None)
    ap.add_argument("--out", default=None, help="default: <panos_dir>/index.html")
    ap.add_argument("--thumbs-dir", default=None, help="where the thumbnail .jpg files are written (needs thumb_width in the template)")
    ap.add_argument("--print-default-template", action="store_true")
    a = ap.parse_args()
    if a.print_default_template:
        sys.stdout.write(DEFAULT_TEMPLATE)
        return
    if not a.panos_dir:
        ap.error("PANOS_DIR is needed")
    n = build(a.panos_dir, a.out, a.template, a.thumbs_dir)
    print(f"{n} picture(s) -> {a.out or os.path.join(a.panos_dir, 'index.html')}")


if __name__ == "__main__":
    main()
