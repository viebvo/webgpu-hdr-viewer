The HDR Pano Converter: drop `.hdr` / `.exr` panoramas into the window and get web packages for the WebGPU HDR viewer.

It also **merges exposure brackets into HDR by drag & drop**, with micro-alignment (*Merge brackets…*). Still rough around
the edges: completely white and completely black areas sometimes get the wrong brightness.

Concept: Bernhard Vogl · Technical implementation: Claude (Anthropic)

See the viewer at work: [showreel](https://dativ.at/hdr/reel/) · [gallery](https://dativ.at/hdr/) ·
[getting started](https://viebvo.github.io/webgpu-hdr-viewer/)

| System | File | First start |
|---|---|---|
| Windows | `HDRPano-Converter-windows-x64.exe` | SmartScreen: *More info → Run anyway* |
| macOS (Apple silicon) | `HDRPano-Converter-macos-apple-silicon.zip` | unzip, open; then *System Settings → Privacy & Security → Open Anyway* |
| macOS (Intel) | `HDRPano-Converter-macos-intel.zip` | same as above |
| Linux | `HDRPano-Converter-linux-x64.tar.gz` | `tar xzf …` and run `./HDRPano-Converter` |

The programs are not code-signed. Every build passed the built-in self test on its system; the macOS and Linux versions
have seen little use on real machines so far.
