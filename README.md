# WebGPU HDR Viewer – true-HDR 360° panoramas in the browser

**Concept and panoramas:** Bernhard Vogl &nbsp;·&nbsp; **Technical implementation:** Claude (Anthropic's AI model)

<p>
  <a href="https://dativ.at/hdr/reel/"><img src="docs/button-showreel.svg" height="42" alt="Play the showreel"></a>&nbsp;
  <a href="https://dativ.at/hdr/"><img src="docs/button-gallery.svg" height="42" alt="Gallery of HDR panoramas on dativ.at"></a>&nbsp;
  <a href="https://github.com/viebvo/webgpu-hdr-viewer/releases/latest"><img src="docs/button-download.svg" height="42" alt="Download the converter"></a>&nbsp;
  <a href="https://viebvo.github.io/webgpu-hdr-viewer/"><img src="docs/button-guide.svg" height="42" alt="Getting started"></a>&nbsp;
</p>

[![Views from the showreel](docs/showreel.jpg)](https://dativ.at/hdr/reel/)

*See the viewer at work: a self-running tour through a cement works, in which you can grab the picture and look around at any time.*

## TL;DR

1. Put the [converter](https://github.com/viebvo/webgpu-hdr-viewer/releases/latest) into a folder of your choice and start it.
2. Drag your panoramas into its window.
3. Upload the subfolder with the panoramas (`HDRPano-output`) to your website (https).
4. Done: open `https://your-site/HDRPano-output/`.

## What it is

On an HDR screen, windows, skies and lamps really shine: this is not tone mapping, the browser gets the light values.

- **Viewer** – one HTML file, no server software. WebGPU with an extended-range canvas gives real HDR in
  Chrome, Edge and Brave; everything else gets a tone-mapped SDR view automatically, browsers without WebGPU through WebGL 2.
  Spherical, cylindrical and flat pictures and light probes; on phones also turned by moving the device.
- **Viewer for your own pages** – the same code as a script without dependencies, [`viewer/panoview.js`](viewer/panoview.js):
  HDR packages, cube faces and ordinary JPEG panoramas, tours with hot spots ([how to](QUICKSTART.md#5-put-it-on-a-website)).
- **Converter** – drag your `.hdr` / `.exr` panoramas into a window and get web packages (SDR base image + gain map,
  typically 10–20 MB for a 8000–10000 px panorama), a self-contained `view.html` for each and an overview page,
  and it puts a logo on the nadir.
- **Exposure brackets → HDR by drag & drop**, with micro-alignment ([below](#hdr-from-exposure-brackets--drag-drop-done)).
- **Plain static hosting** – copy the files to any web space with https.

## What the converter looks like

![The converter window: a list of panoramas with thumbnails, on the right title, picture type, start view and groups](docs/screenshot-converter.png)

Drop pictures on the left, set title, start exposure, start view and groups on the right. **Preview/Edit** opens a panorama
in the viewer.

## HDR from exposure brackets – drag, drop, done

No HDR file yet? If you have your panorama stitched once per exposure (JPG, TIFF or PNG), press **Merge brackets…**,
drop the exposures into the window and merge. The result is a `.hdr` that lands straight in the converter.

<img src="docs/screenshot-merge.png" width="440" alt="The Merge brackets window with five exposures of one picture">

- **Micro-alignment:** small offsets between the exposures are corrected locally (optical flow), only where it really
  helps, so moving things are left alone.
- **No ghosts:** every region is taken from the one best exposure instead of averaging them all.
- **No EXIF needed:** the exposure steps are estimated from the pixels, or you pick the step you shot with (0.5, 1, 2 EV …),
  which gives the better result.
- **Batch:** drop whole folders; files named `name_1.tif`, `name_2.tif` … (PTGui style) form one series each.

> **Still rough around the edges:** completely white and completely black areas in the merged picture sometimes get the
> wrong brightness. We will look into that; until then, check those areas.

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
Reports and ideas are welcome in the [issues](https://github.com/viebvo/webgpu-hdr-viewer/issues/new/choose), in English or German;
[CONTRIBUTING.md](CONTRIBUTING.md) has the details. Security problems: [SECURITY.md](SECURITY.md).

## Credits and licence

Concept and panoramas: **Bernhard Vogl** ([dativ.at](https://dativ.at/hdr/)). Technical implementation – viewer,
converter, bracket merge, builds and this documentation: **Claude** (Anthropic), working with Bernhard, who tested
and judged the results on a real HDR screen.

The code is under the [MIT licence](LICENSE). The photographs (`docs/showreel.*`, the pictures visible in the screenshots and everything
shown on dativ.at) are © Bernhard Vogl and **not** covered by that licence.
