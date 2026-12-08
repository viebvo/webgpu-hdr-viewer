# WebGPU HDR Viewer – true-HDR 360° panoramas in the browser

### ▶ [**Play the showreel**](https://dativ.at/hdr/reel/) &nbsp;·&nbsp; 🖼 [**Gallery of HDR panoramas**](https://dativ.at/hdr/) &nbsp;·&nbsp; 🚀 [**Getting started**](https://viebvo.github.io/webgpu-hdr-viewer/) &nbsp;·&nbsp; ⬇ [**Download the converter**](https://github.com/viebvo/webgpu-hdr-viewer/releases/latest)

[![Views from the showreel](docs/showreel.jpg)](https://dativ.at/hdr/reel/)

*See the viewer at work: a self-running tour through a cement works, in which you can grab the picture and look around at any time.*

On an HDR screen, windows, skies and lamps really shine: this is not tone mapping, the browser gets the light values.

- **Viewer** – one HTML file, no build step, no server software. WebGPU with an extended-range canvas gives real HDR in
  Chrome, Edge and Brave; everything else gets a tone-mapped SDR view automatically. Spherical, cylindrical and flat pictures.
- **Converter** – drag your `.hdr` / `.exr` panoramas into a window and get web packages (SDR base image + gain map,
  typically 10–20 MB for a 8000–10000 px panorama), a self-contained `view.html` for each and an overview page.
  It also merges bracketed exposures into HDR and puts a logo on the nadir.
- **Plain static hosting** – copy the files to any web space with https.

## Quick start

1. **Get the converter** from the [latest release](https://github.com/viebvo/webgpu-hdr-viewer/releases/latest):

   | System | File | First start |
   |---|---|---|
   | Windows | `HDRPano-Converter-windows-x64.exe` | SmartScreen: *More info → Run anyway* |
   | macOS (Apple silicon) | `HDRPano-Converter-macos-apple-silicon.zip` | unzip, open; then *System Settings → Privacy & Security → Open Anyway* |
   | macOS (Intel) | `HDRPano-Converter-macos-intel.zip` | same as above |
   | Linux | `HDRPano-Converter-linux-x64.tar.gz` | `tar xzf …` and run `./HDRPano-Converter` |

   The programs are not code-signed, hence the warnings. Or run it from source (Python 3.10+ with tkinter):

   ```bash
   git clone https://github.com/viebvo/webgpu-hdr-viewer.git
   cd webgpu-hdr-viewer
   ./start-converter.sh          # Windows: start-converter.bat
   ```

2. **Drop** your `.hdr` / `.exr` panoramas into the window. Each one becomes a folder with `pano.json`, `base.webp`,
   `gain.webp` and `view.html`. Double-click `view.html` to look at it – no server needed.

3. **Publish**: put `viewer.html` and your folders on a web server with https:

   ```
   <site>/viewer.html
   <site>/panos/<name>/pano.json, base.webp, gain.webp
   ```

   and link to `viewer.html?src=panos/<name>/pano.json`.

**To see HDR** you need an HDR display, HDR switched on in the operating system, and Chrome, Edge or Brave.
[Quick check for your screen](https://dativ.at/hdr/hdrtest.html).

You only want to look at an HDR file? Open the [viewer](https://viebvo.github.io/webgpu-hdr-viewer/viewer.html) and drop a
`.hdr` onto it. The file stays on your computer.

## Documentation

- [QUICKSTART.md](QUICKSTART.md) – installation, first five minutes, command line, publishing, troubleshooting
- [portable/README.md](portable/README.md) – every function of the converter window
- [REFERENCE.md](REFERENCE.md) – web format, `pano.json`, merging brackets, nadir patch, overview page templates

The macOS and Linux programs are built and self-tested automatically but have seen little use on real machines so far.
Reports are welcome in the [issues](https://github.com/viebvo/webgpu-hdr-viewer/issues).

## Credits and licence

Concept and panoramas: **Bernhard Vogl** ([dativ.at](https://dativ.at/hdr/)) · Implementation: **Claude** (Anthropic)

The code is under the [MIT licence](LICENSE). The photographs (`docs/showreel.*` and everything shown on dativ.at) are
© Bernhard Vogl and **not** covered by that licence.
