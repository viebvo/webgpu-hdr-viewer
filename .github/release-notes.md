**What the programs do**
- **HDR Pano Converter**: drop `.hdr` / `.exr` panoramas (or ordinary pictures) into the window and get small web packages
  for the WebGPU HDR viewer - real HDR on HDR screens, a good picture on all others. It also **merges exposure brackets
  into HDR by drag & drop**, with micro-alignment (*Merge brackets…*).
- **HDRPano-View** (Windows): look at `.hdr` / `.exr` / `.tif` pictures and packages without converting, with a
  thumbnail browser.
- **WebGPU HDR viewer** (`viewer.html`): shows panoramas, partial panoramas and flat pictures in true HDR in the browser.

**New in v1.4.0**
- **Fixed: panoramas stayed black or did not appear at all in Firefox.** All earlier versions are affected, also pages that are
  already online. Firefox now shows them like any browser without HDR: a good picture in normal brightness.
  **Please renew what you have online:** open your output folder in the new converter, choose *More → Rebuild overview page* (it puts the new
  viewer into every `view.html`) and upload the folder again. If you use `viewer.html` or `viewer/panoview.js` on your own pages,
  replace that file. The pictures themselves stay as they are, nothing has to be converted again.
- **Panoramas can turn slowly at the start** until the visitor takes over: *Turn slowly at the start* in the converter (also for
  several pictures at once; *Options* has a default for new ones).
- Viewer: after a panorama was replaced on the server, browsers could mix its old pictures with the new settings (black stripes).
  The viewer now always asks the server for the current files.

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
