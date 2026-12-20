**What the programs do**
- **HDR Pano Converter**: drop `.hdr` / `.exr` panoramas (or ordinary pictures) into the window and get small web packages
  for the WebGPU HDR viewer - real HDR on HDR screens, a good picture on all others. It also **merges exposure brackets
  into HDR by drag & drop**, with micro-alignment (*Merge brackets…*).
- **HDRPano-View** (Windows): look at `.hdr` / `.exr` / `.tif` pictures and packages without converting, with a
  thumbnail browser.
- **WebGPU HDR viewer** (`viewer.html`): shows panoramas, partial panoramas and flat pictures in true HDR in the browser.

**New in v1.3.0**
- **The viewer also runs without WebGPU** (through WebGL 2, then without HDR), e.g. on phones that showed nothing so far.
- Viewer: four buttons at the top left - zoom, full screen, and one that swaps the two ways of dragging (grab the picture /
  turn towards the pointer) for devices without a right mouse button. On phones a fifth one: **turn the picture by moving the
  phone**. *H* hides buttons and panel.
- Viewer: no more dark box around the mouse pointer over bright HDR areas (Windows); the picture glides to a stop after dragging;
  ordinary pictures are no longer slightly dimmed on screens without HDR.
- **The viewer for your own pages:** `viewer/panoview.js`, one script without dependencies - HDR packages, cube faces, JPEG
  panoramas, tours with hot spots. `viewer.html` is now built from it.
- Converter: **the order of the overview page is yours** - drag the rows (or Alt + Up / Down, Ctrl+Z = undo), take over a sorting,
  put the groups in order. Until you move something, everything stays as it was.
- `upload.py` (optional SFTP helper): servers it does not know are refused before a password is sent. Run
  `python upload.py --trust-host` once, compare the fingerprint, confirm.

**New in v1.2.1**
- Merging brackets: series shot in **half-stop** steps (0.5 EV) are now merged correctly. v1.2.0 rounded every EXIF
  bracket step to thirds of a stop, so a 0.5 EV series was taken as 1/3 EV (result too flat, dull windows) or as 2/3 EV
  (result too hard). If you merged half-stop brackets with v1.2.0, merge them again.

Older versions: [all releases](https://github.com/viebvo/webgpu-hdr-viewer/releases)

Concept: Bernhard Vogl · Technical implementation: Claude (Anthropic)

See the viewer at work: [showreel](https://dativ.at/hdr/reel/) · [gallery](https://dativ.at/hdr/) ·
[getting started](https://viebvo.github.io/webgpu-hdr-viewer/)

| System | File | First start |
|---|---|---|
| Windows | `HDRPano-Converter-windows-x64.exe` | SmartScreen: *More info → Run anyway* |
| macOS (Apple silicon) | `HDRPano-Converter-macos-apple-silicon.zip` | unzip, open; then *System Settings → Privacy & Security → Open Anyway* |
| macOS (Intel) | `HDRPano-Converter-macos-intel.zip` | same as above |
| Linux | `HDRPano-Converter-linux-x64.tar.gz` | `tar xzf …` and run `./HDRPano-Converter` |
| Windows, viewer only | `HDRPano-View-windows-x64.exe` | SmartScreen as above; needs Chrome or Edge |

The programs are not code-signed. Every build passed the built-in self test on its system; the macOS and Linux versions
have seen little use on real machines so far.
