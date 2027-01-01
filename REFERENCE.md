# Reference

**New here? Start with [QUICKSTART.md](QUICKSTART.md).**

- **Viewer** (`viewer.html`): WebGPU, extended-range canvas → real HDR on HDR displays
  (Chrome / Edge / Brave). Other browsers and SDR displays get a tone-mapped SDR view automatically.
- **Web format**: SDR base image + RGB log2 gain map (both WebP) + `pano.json`.
  About 9 MB for 8000×4000 (original .hdr: 128 MB). Measured error ≈ 0.03–0.05 stops on average.
- **Converter window** (`portable/converter_gui.py` or the released programs): drag & drop, merge brackets, nadir patch, preview, batch.

## Setup

See [QUICKSTART.md](QUICKSTART.md): released program, or `./start-converter.sh` / `start-converter.bat` (creates a virtual environment and installs `requirements.txt`).
The SFTP upload additionally needs `pip install -r requirements-upload.txt`; copy `upload_config.example.json` to `upload_config.json` (it holds a password and is git-ignored). Run `python upload.py --trust-host` once: it shows the server's key fingerprint to compare with the one your web hoster gives, and remembers it. Unknown servers are refused.

## Command line

```bash
python convert.py my_pano.hdr --reference --ev 2.5
python upload.py --trust-host
python upload.py web/my_pano --dry-run
python upload.py web/my_pano
python upload.py web/my_pano --update-meta
```

## On the server

```
<remote_root>/viewer.html
<remote_root>/panos/<name>/index.html     → link to share:  <base_url>panos/<name>/
<remote_root>/panos/<name>/pano.json, base.webp, gain.webp
```

Direct viewer links: `viewer.html?src=panos/<name>/pano.json`. Add `&ev=1.5` to override the exposure.
Embedded in an iframe the panel starts collapsed; `&panel=open` / `&panel=closed` decides it either way. The short link
`panos/<name>/` passes its own parameters on to the viewer (`panos/<name>/?panel=closed&yaw=90`).
The page needs **https** because WebGPU only runs in a secure context.

## Safety rules

- Nothing is overwritten: new package folders get `_2`, `_3`, … locally, and an existing
  `panos/<name>/` on the server stops the upload.
- `viewer.html` on the server is only replaced with the explicit option. The old one is kept as `viewer_<timestamp>.html`.
- `reference.hdr` (A/B comparison copy) is never uploaded.
- Every upload is logged in `upload_log.jsonl`.
- `pano.json` edits keep `pano.json.bak` locally and `pano_<timestamp>.json` on the server.

## pano.json fields

| field | meaning |
|---|---|
| `exposure` | internal encoding exposure (automatic, best precision) |
| `viewExposure` | exposure the viewer starts with (EV as on the slider), `null` = automatic |
| `gainMin`, `gainMax`, `gamma`, `offset` | gain map decoding: `hdr = ((sdr + offset) · 2^(gainMin + gain^gamma · (gainMax − gainMin)) − offset) / 2^exposure` |
| `stats` | measured reconstruction error (stops, viewer display domain at peak 12×) |

## Viewer keys

drag: look · wheel / pinch: zoom · double-click / `F`: fullscreen · `H`: hide panel · `B` / space: A/B ·
arrow keys: look around. **Peak** = display headroom in multiples of SDR white (stored per browser).

## Tools

- `hdrtest.html`: HDR display test page.
- `serve.py`: plain static server on port 8000.

## Merging bracketed panoramas (merge.py)

For panoramas that exist as one stitched image per exposure (no EXIF needed, any file names, 2-20 images, 8/16 bit):

```bash
python merge.py low.jpg med.jpg hi.jpg --out merged.hdr
```

Exposure steps come from the EXIF data (exposure time, f-number, ISO; PTGui keeps them in its exported layers), else from `--step` / `--ev`, else they are estimated from the pixels, images are aligned with optical flow (only where it
helps), all exposures are averaged with weights (like PTGui; `--mode single` takes every region from the best exposed image instead: no ghosts from waves / leaves, but visible seams), regions burnt out even in the darkest exposure keep that exposure's value (`--fill-clipped` turns them into a neutral white plateau instead - off by default, it made pane edges and glints visible);
sunlit coloured glass, which only has one or two channels at the limit, keeps the structure the exposures delivered. The `.hdr` goes straight into the converter.
**In the converter:** button **Merge brackets…** (top bar, next to Add images): drop / add the exposures, optionally choose the
exposure step, tick alignment / auto white balance, Merge. The `.hdr` is saved next to the sources and appears in the list.
`--step 2` (known, equal EV step between the shots): with JPEGs the camera curve is flatter than sRGB, so the automatically estimated
step comes out ~1.4x too large (highlights too bright, yellow cast); a known step fixes the curve exponent accordingly.
When the steps are known (EXIF or typed), the whole camera curve is measured from the series (Debevec & Malik 1997), green
measured and used for all channels; EXIF steps that are nearly equal are taken as one equal step (snapped to 1/3 or
1/2 EV, whichever is nearer - the stored times are rounded; a 0.5 EV series reads 1/20, 1/15, 1/10, 1/8 ...): shadows,
highlights and grey areas then match PTGui's HDR. Pixels alone cannot decide the curve's
steepness (a flatter curve and bigger steps explain the pixels equally well), so without EXIF choose the step if you know it.
**Batch:** `--batch` (command line) or the **Batch: several pictures** tick in the dialog: give files and / or folders (sub folders included);
files named `<name>_<number>.<ext>` (PTGui style, e.g. `DSC_8422 Panorama_b_0.tif` ... `_4.tif`) form one series per folder and name and every series
becomes `<name>_merged.hdr` next to its sources (existing results are skipped unless `--replace` / 'Replace results that already exist'; a failing series does not stop the others).
`python merge.py --batch incoming --step 0.5`. Known exposure steps (0.5 / 0.7 / 1 / 2 EV ...) bring the result very close to PTGui's HDR; the automatic estimate gives the more contrasty look.
Options: `--mode single|blend`, `--align flow|none`, `--curve rb|srgb`, `--step EV`, `--fill-clipped`, `--clip-margin 1.25`, `--highlight-desat 1` (0 = off).
A clipped pixel (255,255,255) stays neutral: the fitted red/blue camera curve is tapered back to sRGB near white (otherwise it came out magenta).
Very bright light (glare around the sun, glints) fades to white because JPEG cameras tint the highlights (e.g. a yellow glow).
White balance: the cast of the camera is kept by default. `--wb auto` neutralises the near-neutral parts (walls, ceilings; a plain
gray-world would be fooled by a big green floor), `--wb-strength 0.5` applies it half, `--wb 1.2,1,0.8` = manual R,G,B multipliers.
Large pure-white areas at the top / bottom edge that are white in every exposure (empty zenith / nadir) count as 'no data' and become black.
The red / blue camera curve is only estimated with enough data (200000 pixel pairs), otherwise plain sRGB is used (the log says so). 12 images of 6000x3000 take about 30 s.

## Nadir / logo patch (nadir.py)

An ordinary **flat** picture (PNG / TIFF / PSD **with transparency**, any size, e.g. a round logo) as you would see it looking straight down at the
ground - no re-projection to equirectangular needed. It is put on the nadir of full 360x180 panoramas as an LDR picture (rectilinear: like a flat
picture lying on the ground; soft edges stay soft). Settings:

| setting | meaning |
|---|---|
| **size** (deg, default 40) | angle covered by the picture's LONGER side. Bigger number = bigger logo (a round logo that fills its picture covers that many degrees across) |
| **rotation** (deg, default 0) | turns the logo, clockwise as seen from above; 0 = the top of the picture points to where the viewer looks first |
| **brightness** (default 1) | white of the logo relative to the picture's 'diffuse white' (what the automatic exposure shows as white) |

Converter: **Options -> Defaults for new images -> Nadir / logo patch** (file, size, rotation, brightness; applies to every picture added afterwards, stored in pano.json);
for converted pictures **More -> Add nadir patch...** (re-encodes, original files kept in `before-nadir/`, **More -> Remove nadir patch** restores them).
Command line: `convert.py pano.hdr --nadir logo.tif --nadir-size 50 --nadir-rotation 30 --nadir-level 1.5`, or burn it into an .hdr:
`nadir.py pano.hdr logo.tif --size 50`. Partial / cylindrical / flat pictures are left alone.

## Overview page, groups and templates (overview.py)

The output folder of the converter gets an `index.html`: one card (thumbnail + title) per package. A picture can belong to **one or several
groups** (`"groups": ["Name", ...]` in its pano.json; converter: **Groups** field in the inspector, column *Group* in the list). The page shows the
pictures without a group first, then one section per group. Optional `groups.json` in the same folder gives a group a text and a position:

```json
{ "Cement Works, May 2012": { "text": "Photographed in May 2012 ...", "order": 1 } }
```

The order inside a section comes from `order.json` in the same folder (`{"panoramas": ["folder name", ...]}`), written by the converter when rows are
moved (see `portable/README.md`); pictures that are not in it come last, without the file the folder names decide.

Groups in the inspector (works on all selected pictures): a **list with check boxes**, one line per group that exists in the output folder.
Click = switch the group on / off for every selected picture (`☑` all of them have it, `▣` only some, `☐` none). A new name: type it, **Add**.
A group that no picture uses any more disappears from the list by itself. Only what you changed is applied; the groups are stored as a list in
pano.json, so a name may contain commas (the comma only appears in the list column and in `{{GROUPS}}`).

The page is written **automatically** into the output folder (`index.html`) after every conversion, change and delete, and when you pick another template; by hand: **More -> Rebuild overview page** (and **Open overview page**), or `python overview.py PANOS_DIR`.

The page is made from a **template**: an ordinary HTML file. Without one the simple built-in page is used (**Defaults -> Overview page ->
Save the standard template as...** writes it to a file you can edit, `python overview.py --print-default-template` prints it).
The rules:

| in the template | meaning |
|---|---|
| `{{CONTENT}}` | where the generated sections go (required) |
| `<!-- hdrpano: url="..." thumb="..." thumb_width="480" encoding="utf-8" newline="lf" -->` | settings, removed from the output: link of a card (`{name}` = folder name, default `{name}/view.html`), thumbnail path (default `thumbs/{name}.jpg`), thumbnail width (the thumbnails are written next to the page), encoding / line ends of the written file |
| `hdr_thumb="1"` (same comment) | also write `<thumbs>/<name>.avif`, a real **HDR thumbnail** (10 bit AVIF, PQ / BT.2020, exposed like the start view). Needs `pip install imagecodecs`, otherwise only the JPEGs are made. In the card: `<picture>{{#THUMB_HDR}}<source srcset="{{THUMB_HDR}}" type="image/avif">{{/THUMB_HDR}}<img src="{{THUMB}}"></picture>`; browsers without AVIF use the JPEG. The server must send `.avif` as `image/avif` (`AddType`) |
| `<template id="hdrpano-top">` | block for the pictures without a group: `{{CARDS}}` |
| `<template id="hdrpano-group">` | block of one group: `{{GROUP_TITLE}}` `{{GROUP_TEXT}}` `{{CARDS}}` |
| `<template id="hdrpano-card">` | one picture: `{{URL}}` `{{THUMB}}` `{{TITLE}}` `{{SHORT_TITLE}}` (text after " - ") `{{INFO}}` `{{DATE}}` (`"date"` in pano.json, else from a YYYYMMDD folder name) `{{NAME}}` `{{WIDTH}}` `{{HEIGHT}}` `{{THUMB_W}}` `{{THUMB_H}}` `{{EV}}` `{{GROUPS}}` |
| `<template id="hdrpano-group-card">` | optional: the picture inside a group (default: the card above) |
| `{{#DATE}}...{{/DATE}}` | only when that value is not empty (works for any placeholder) |

A snippet that the template leaves out comes from the built-in page. Command line: `python overview.py PANOS_DIR --template my.html --out index.html`.

## Picture types: sphere, cylinder, flat (viewer + converter)

`pano.json` has `projection` (`spherical` default, `cylindrical`, `flat`) and, where it applies, `hfov` / `vfov` (degrees covered):

| type | fields | notes |
|---|---|---|
| spherical | `hfov` 360, `vfov` 180 (default) | full 360x180 panorama = equirectangular, 2:1. Partial: give `hfov`; `vfov` follows from the aspect ratio for square pixels (or give it) |
| cylindrical | `hfov` | the vertical coverage follows from the aspect ratio (height ~ tan latitude); full 360 or partial |
| flat | - | an ordinary picture, shown with zoom and pan |

Converter: `convert.py image.hdr --projection cylindrical --hfov 216` (also `--vfov`). The viewer limits the camera to what the
picture covers and shows black outside. The three view fields of the panel mean yaw / tilt / fov for sphere and cylinder and
x / y / zoom (percent) for flat pictures; `?yaw=&pitch=&fov=` (flat: `?zoom=&cx=&cy=`) override the start view.

**Turning at the start:** `"autoRotate": -3` in pano.json (deg/s, negative = to the right) lets a panorama turn slowly until the
visitor takes over; `"autoRotateInactivityDelay": 6000` (ms) would start it again. In the converter: *Turn slowly at the start*
(inspector, also for several pictures) and a default for new ones (Options > Defaults for new images). Only for pictures that go all the way round.
A page that sets `autoRotate` itself wins; `?rotate=0` / `?rotate=1` switch it off / on in viewer.html.

In the converter window the type is chosen per picture in the inspector on the right (and can be changed later without
re-encoding: only pano.json changes).

## License

MIT - see [LICENSE](LICENSE).
