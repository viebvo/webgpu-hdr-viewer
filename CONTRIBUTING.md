# Contributing

Reports, ideas and corrections are welcome, in English or German. This is a spare-time project of one photographer, so an
answer can take a while, and not every wish can come true.

## Something does not work

Open an [issue](https://github.com/viebvo/webgpu-hdr-viewer/issues/new/choose); the form asks for what is needed. Reports from
**macOS, Linux and phones** are especially useful: those versions have seen little use on real devices so far.
Security problems: please see [SECURITY.md](SECURITY.md) instead.

Issues are public. Do not post passwords, your `upload_config.json` or pictures you are not allowed to share.

## Changing the code

For anything bigger than a small correction please open an issue first, so that nobody works in vain.

| To change | edit | then |
|---|---|---|
| the viewer | `viewer/panoview.js` (viewer), `viewer/hdr_page.html` (page around it) | `python viewer/build_hdr.py` - it writes `viewer.html` |
| the converter window | `portable/converter_gui.py` | `python portable/converter_gui.py --selftest some.hdr` |
| conversion, bracket merge, overview page | `convert.py`, `merge.py`, `overview.py` | the same self test covers them |

Running from source is described in [QUICKSTART.md](QUICKSTART.md#2-install-and-start). The self test prints nothing; its result is in
`HDRPano-Converter-selftest.log` in the temp folder, with `SELFTEST PASSED` as the last line.

- Two things are measured by eye: whether it looks right on a real HDR screen, and whether ordinary screens still get a good picture.
  Say in the pull request what you could check.
- The viewer stays free of dependencies and works as a single file opened from disk.
- Pull requests are reviewed by the maintainer and may reach the repository as part of the next release instead of being merged directly,
  because the release files are put together from a working folder. You will be credited.

Contributions are published under the [MIT licence](LICENSE) of the project. Much of the code was written by Claude (Anthropic); help from
AI tools is fine, as long as you have tested the result and can say what it does.
