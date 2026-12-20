"""Builds viewer.html (project folder) = viewer/hdr_page.html + the viewer core viewer/panoview.js, in ONE file.

One file, because viewer.html is also opened straight from disk, is copied next to the local viewer app and is the base of
the converter's self-contained view.html (portable/converter_gui.py, make_view_html: needs "</head>" and
'<script type="module">' to occur where they are meant).

Usage: python viewer/build_hdr.py          build
       python viewer/build_hdr.py --check  only say whether viewer.html is up to date (exit code 1 = no)
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "viewer.html")


def read(name):
    with open(os.path.join(HERE, name), encoding="utf-8", newline="") as f:
        return f.read().replace("\r\n", "\n")


def build():
    page, core = read("hdr_page.html"), read("panoview.js")
    for mark in ("<!-- PANOVIEW -->", "<!-- BUILT-NOTE -->", '<script type="module">', "</head>", "<!doctype html>"):
        if page.count(mark) != 1:
            raise SystemExit(f"hdr_page.html: {mark} must occur exactly once")
    core = core.replace("</script", "<\\/script").replace("<!--", "<\\!--")      # would end / upset the script element
    if '<script type="module">' in core or "</head>" in core:
        raise SystemExit("panoview.js contains a marker the converter looks for")
    page = page.replace("<!-- BUILT-NOTE -->", "<!-- built by viewer/build_hdr.py from viewer/hdr_page.html + viewer/panoview.js: edit those, not this file -->")
    return page.replace("<!-- PANOVIEW -->", "<script>\n" + core + "</script>")


if __name__ == "__main__":
    html = build()
    if "--check" in sys.argv:
        with open(OUT, encoding="utf-8", newline="") as f:
            same = f.read().replace("\r\n", "\n") == html
        print("viewer.html is up to date" if same else "viewer.html is OLD: run python viewer/build_hdr.py")
        sys.exit(0 if same else 1)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    print(f"OK: {OUT} ({len(html.encode('utf-8')) / 1000:.0f} kB)")
