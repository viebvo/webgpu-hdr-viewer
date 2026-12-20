# Security

## Reporting a problem

Please do **not** open a public issue. Use **Report a vulnerability** on the
[Security page](https://github.com/viebvo/webgpu-hdr-viewer/security) of this repository; only the maintainer sees it. If the button is not
there, write through the [contact page](https://dativ.at/kontakt.html) of dativ.at.

Useful: which file or program, what an attacker could do, and how to reproduce it. This is a spare-time project without a guaranteed
response time, but security reports come first.

## Versions

Only the [latest release](https://github.com/viebvo/webgpu-hdr-viewer/releases/latest) gets corrections.

## Good to know

- The programs are **not code-signed**. Windows and macOS warn at the first start, and virus scanners sometimes flag programs packed with
  PyInstaller by mistake. Download them only from the releases of this repository, or run them from source.
- The preview of the converter and HDRPano-View use a small web server that only your own computer can reach (`127.0.0.1`).
- Pictures dropped into the viewer stay on your computer.
- `upload_config.json` (optional SFTP upload) holds your password as plain text. It is git-ignored; never publish it.
