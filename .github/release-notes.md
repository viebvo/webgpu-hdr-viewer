**What the programs do**
- **HDR Pano Converter**: drop `.hdr` / `.exr` panoramas (or ordinary pictures) into the window and get small web packages
  for the WebGPU HDR viewer - real HDR on HDR screens, a good picture on all others. It also **merges exposure brackets
  into HDR by drag & drop**, with micro-alignment (*Merge brackets…*); still rough around the edges: completely white and
  completely black areas sometimes get the wrong brightness.
- **WebGPU HDR viewer** (`viewer.html`): shows panoramas, partial panoramas and flat pictures in true HDR in the browser.

**New in v1.1.0**
- Full 360° panoramas are stored as a **cube map**: about 20 % smaller, sharper at zenith and nadir, works on phones.
- **HDRPano-View** (Windows): look at pictures without converting - quick preview with thumbnails, File → Open, drag & drop
  onto the window or the program icon; `.exr` / `.tif` are prepared on the fly.
- **Light probes**: angular maps and mirror-ball photos can be converted and looked around in; the viewer's projection
  button (or `P`) switches by hand.
- Viewer: right-drag pans, plain `.jpg` / `.png` / `.webp` (LDR) pictures and packages, large `.hdr` files dropped into the
  page, clearer messages.
- Converter: *Browse with preview…* to pick pictures by thumbnail.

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
