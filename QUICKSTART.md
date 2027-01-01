# Quickstart

Details of the formats and tools are in [REFERENCE.md](REFERENCE.md). See the viewer at work:
[showreel](https://dativ.at/hdr/reel/) · [gallery](https://dativ.at/hdr/).

**TL;DR**

1. Put the [converter](https://github.com/viebvo/webgpu-hdr-viewer/releases/latest) into a folder of your choice and start it.
2. Drag your panoramas into its window.
3. Upload the subfolder with the panoramas (`HDRPano-output`) to your website (https).
4. Done: open `https://your-site/HDRPano-output/`.

**What this is:** a true-HDR panorama viewer for the browser (`viewer.html`, WebGPU) plus a converter that turns
`.hdr` / `.exr` panoramas into a small web format (SDR base image + gain map, ~9 MB for 8192 px) and merges
bracketed series into HDR.

## 1. Requirements

| | |
|---|---|
| **Viewing HDR** | Chrome, Edge or Brave, an HDR display **and HDR switched on in the OS**. Other setups get a tone-mapped SDR view automatically. The page must be served over **https** (WebGPU) - `view.html` files also work from `file://`. Check yours with `hdrtest.html`. |
| **Converting** | Python 3.10+ **with tkinter** (or the Windows `.exe`, no Python needed). About 3-4 GB RAM per running conversion of a 10000 px panorama. |

## 2. Install and start

**Without Python:** download the program for Windows, macOS or Linux from the
[Releases page](https://github.com/viebvo/webgpu-hdr-viewer/releases/latest) and start it. The programs are unsigned:
Windows SmartScreen *More info -> Run anyway*; macOS *System Settings -> Privacy & Security -> Open Anyway*.
Settings and results are kept next to the program (macOS: in `Documents/HDR Pano Converter`).

**From source (Windows / macOS / Linux):**

```bash
git clone https://github.com/viebvo/webgpu-hdr-viewer.git && cd webgpu-hdr-viewer
./start-converter.sh            # macOS/Linux; Windows: start-converter.bat
```

The launcher creates `.venv`, installs `requirements.txt` on the first run (and again when it changes), then opens the
converter. By hand it is:

```bash
python3 -m venv .venv
source .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python portable/converter_gui.py
```

Missing `tkinter`? Debian/Ubuntu `sudo apt install python3-tk`, Fedora `sudo dnf install python3-tkinter`,
macOS `brew install python-tk` (or the installer from python.org). tkinter cannot be installed with pip.
macOS Finder: `chmod +x start-converter.*` once, then double-click `start-converter.command`.

## 3. First five minutes (window)

1. Drop `.hdr` / `.exr` files (or folders) into the list. Each becomes a package `<output>/<name>/` with
   `pano.json`, `base.webp`, `gain.webp` and a self-contained `view.html`. Output folder: *Save to* (default `HDRPano-output`
   next to the converter), the folder also gets an `index.html` overview.
2. Select a row (double-click = **Preview/Edit**: viewer in your browser, you can *Save start view* there): title and date (`{nr}` = number
   in the folder name), type of picture (sphere / cylinder / flat), start exposure, start view (Yaw / Tilt / FOV, *Turn slowly at the start*), **Groups**, then **Apply changes**. Several rows can be selected -
   apply (only the fields you edited), delete and nadir patch work on all of them; the list shows a thumbnail, title, type, Yaw / Tilt / FOV, Group and date; click a heading to sort, type in the small field under it to search live. Drag rows (or Alt + Up / Down) to change the order on the overview page.
3. **Merge brackets...** turns a series of exposures (JPG/TIFF/PNG, no EXIF needed) into one `.hdr`. Tick *Batch* to merge
   many series at once: files named `<name>_1.tif`, `<name>_2.tif` ... (PTGui style) form one series each and give
   `<name>_merged.hdr`. If you know the exposure step choose it (0.5 / 1 / 2 EV ...), otherwise it is estimated
   (that gives a more contrasty, slightly too steep result with JPEG-like files).
4. **Options → Defaults for new images:** start exposure, maximum width, keep `reference.hdr` (for the A/B view), parallel conversions
   (default scales with your CPU), **nadir / logo patch** (an ordinary flat PNG/TIFF/PSD with alpha, e.g. a round logo,
   with size in degrees, rotation and brightness; laid over new pictures; *More -> Add nadir patch* for converted ones, a backup stays in `before-nadir/`)
   and the **overview page template** (the `index.html` of the output folder lists the pictures by group; the built-in page is simple,
   *Save the standard template as...* gives you a file to adapt; placeholders in README, section "Overview page"). It is rebuilt automatically after every
   change; *More -> Rebuild overview page* does it on demand.

## 4. Command line

```bash
python convert.py pano.hdr --out web --max-width 8192 --ev 0     # -> web/pano/ (never overwrites: _2, _3 ...)
python convert.py pano.hdr --nadir logo.png --nadir-size 50      # flat logo on the nadir, 50 deg wide
python convert.py strip.hdr --projection cylindrical --hfov 216  # partial / cylindrical / flat
python merge.py low.jpg mid.jpg high.jpg --out merged.hdr --step 2
python merge.py --batch folder_with_series --step 0.5            # <name>_<number>.<ext> series -> <name>_merged.hdr
python nadir.py pano.hdr logo.png --size 50 --out patched.hdr    # burn a patch into an .hdr
```

`python <script> --help` lists all options. Speed: ~50 s for a 10000x5000 panorama (almost all of it libwebp encoding on one core),
the window converts up to 3 at a time.

## 5. Put it on a website

Needs only static hosting over https:

```
<site>/viewer.html
<site>/panos/<name>/pano.json  base.webp  gain.webp
```

Link to `viewer.html?src=panos/<name>/pano.json` (add `&ev=1.5` to override the start exposure).

**Inside a page of your own:** `viewer/panoview.js` is the viewer without the page around it (one script, no dependencies, WebGPU with
WebGL 2 as fallback):

```html
<div id="pano" style="width: 800px; height: 500px"></div>
<script src="panoview.js" charset="utf-8"></script>
<script>
  const viewer = panoview.viewer('pano', { src: 'panos/my_pano/pano.json' });      // or { panorama: 'equirect.jpg' }
</script>
```

All options, methods and events (start view, tours with hot spots, auto rotation ...) are listed at the top of the file.

Optional `viewer-config.json` next to `viewer.html` adds a credit line in the corner and, if you want, makes the viewer refuse to be embedded in
other sites: `{"credit": {"text": "© You", "url": "https://example.com/"}, "frameProtection": {"enabled": true, "siteName": "example.com"}}`
(without the file: no credit, embedding allowed).
Optional SFTP helper: `pip install -r requirements-upload.txt`, copy `upload_config.example.json` to `upload_config.json`
(it holds your password, it is git-ignored), run `python upload.py --trust-host` once (shows the fingerprint of the server's key to compare
with the one your web hoster gives, and remembers it; unknown servers are refused), then `python upload.py web/<name> --dry-run` and without `--dry-run`.
It never overwrites an existing package on the server.

## 6. Troubleshooting

| Symptom | Fix |
|---|---|
| Viewer shows SDR only | HDR is off in the OS / display, or not Chrome / Edge / Brave. Open `hdrtest.html`. |
| Black or no picture in Firefox | The page was made with v1.3.0 or older. Open the output folder in the current converter, choose *More → Rebuild overview page* (renews every `view.html`) and upload again. |
| Picture, but never HDR ("WebGL 2" in the info line) | Page is not on https (or `localhost`), or the GPU / driver lacks WebGPU. `view.html` from the file explorer works. |
| The phone does not turn the picture | Tap the phone symbol (top left) and allow the motion sensor; needs https. |
| `ModuleNotFoundError` | You are not using the venv: `source .venv/bin/activate` or run `.venv/bin/python ...`. |
| `No module named '_tkinter'` | Install tkinter (see section 2). |
| Out of memory while converting | Lower *Parallel conversions* in Defaults, or the maximum width. |
| `.exr` fails | `pip install OpenEXR` (needs a wheel for your platform); `.hdr` always works. |

## 7. Files

| | |
|---|---|
| `portable/converter_gui.py` | the converter window |
| `convert.py` · `merge.py` · `nadir.py` · `overview.py` | conversion, bracket merge, nadir patch, overview page (also usable as scripts) |
| `viewer.html` | the viewer, one ready-made file. It is built from the next three: change those, then `python viewer/build_hdr.py` |
| `viewer/panoview.js` | the viewer itself, also for your own pages |
| `viewer/hdr_page.html` · `viewer/build_hdr.py` | the page around it · puts both together |
| `hdrtest.html` | HDR display check page |
| `LICENSE` | MIT |
| `upload.py` | optional SFTP upload |
| `portable/build.py` | builds the program for your system with PyInstaller |
