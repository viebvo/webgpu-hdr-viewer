**What the programs do**
- **HDR Pano Converter**: drop `.hdr` / `.exr` panoramas (or ordinary pictures) into the window and get small web packages
  for the WebGPU HDR viewer - real HDR on HDR screens, a good picture on all others. It also **merges exposure brackets
  into HDR by drag & drop**, with micro-alignment (*Merge brackets…*).
- **HDRPano-View** (Windows): look at `.hdr` / `.exr` / `.tif` pictures and packages without converting, with a
  thumbnail browser.
- **WebGPU HDR viewer** (`viewer.html`): shows panoramas, partial panoramas and flat pictures in true HDR in the browser.

**New in v1.2.1**
- Merging brackets: series shot in **half-stop** steps (0.5 EV) are now merged correctly. v1.2.0 rounded every EXIF
  bracket step to thirds of a stop, so a 0.5 EV series was taken as 1/3 EV (result too flat, dull windows) or as 2/3 EV
  (result too hard). If you merged half-stop brackets with v1.2.0, merge them again.

**New in v1.2.0**
- Viewer: **Dynamic range** slider for screens without HDR - move it left until faint clouds show in a bright sky. It is
  remembered in the browser (nothing is sent anywhere).
- HDRPano-View: **list view** with sortable columns and a **filter** (e.g. `*_hdr.hdr`), and **View linked**: select two
  pictures and look at them side by side, turning together.
- Thumbnails jump to the pictures you are looking at - no waiting while a big folder is worked through from the top.
  Packages show their start view instead of the flat panorama.
- Merging brackets: exposure steps are now read from the **EXIF data** (PTGui keeps it in its exported layers), which fixes
  the too-strong contrast of earlier versions; default mode is *blend*. The result is our own flavour - a little more
  sparkle in bright light than PTGui - compare it with your brackets, not with other programs.
- Settings are in an **Options** menu in both programs, with a thumbnail size; the converter window can be made small
  (scroll bars appear when needed); own icons for both programs.
- Built with Pillow 13 (fixes a long list of security issues in image file parsing).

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
