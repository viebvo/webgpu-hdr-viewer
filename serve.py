"""Minimal local web server for testing the HDR viewer.

Serves the folder this script lives in on http://localhost:8000 (localhost only).
localhost counts as a secure context, so WebGPU works without HTTPS.

Usage:  python serve.py [port]
"""
import functools
import http.server
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8000


class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      ".hdr": "application/octet-stream",
                      ".exr": "application/octet-stream",
                      ".wgsl": "text/plain",
                      ".js": "text/javascript"}

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")  # always reload during development
        super().end_headers()


if __name__ == "__main__":
    handler = functools.partial(Handler, directory=str(ROOT))
    with http.server.ThreadingHTTPServer(("127.0.0.1", PORT), handler) as httpd:
        print(f"Serving {ROOT} at http://localhost:{PORT}/  (Ctrl+C to stop)")
        print(f"HDR test page: http://localhost:{PORT}/hdrtest.html")
        httpd.serve_forever()
