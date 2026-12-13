"""Builds the converter for the system this runs on (PyInstaller cannot cross-compile), tests the result and packs it.

    pip install -r requirements-build.txt
    python portable/build.py                      -> release/HDRPano-Converter...  (+ release/HDRPano-View...exe on Windows)
The release builds for all systems are made the same way on GitHub (.github/workflows/release.yml).
"""
import argparse
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "build")
RELEASE = os.path.join(ROOT, "release")
NAME = "HDRPano-Converter"
MAC, WINDOWS = sys.platform == "darwin", sys.platform == "win32"


def run(cmd, **kw):
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, **kw).returncode


def test(program):
    """The built program itself converts a test panorama (self test) and brings up its window."""
    pano = os.path.join(BUILD, "test_pano.hdr")
    if run([sys.executable, os.path.join(ROOT, "ci", "make_test_pano.py"), pano]):
        sys.exit("no test panorama")
    screen = ["xvfb-run", "-a"] if sys.platform.startswith("linux") and shutil.which("xvfb-run") else []
    failed = []
    for name, cmd in (("selftest", [program, "--selftest", pano]), ("guicheck", screen + [program, "--guicheck"])):
        log = os.path.join(tempfile.gettempdir(), f"{NAME}-{name}.log")
        if os.path.exists(log):
            os.remove(log)
        code = run(cmd, timeout=600)
        if os.path.exists(log):
            sys.stdout.buffer.write(open(log, "rb").read())
            sys.stdout.flush()
        if code or not os.path.exists(log):
            failed.append(f"{name} (exit code {code})")
    if failed:
        sys.exit("the built program failed: " + ", ".join(failed))


def main():
    default = NAME + (".exe" if WINDOWS else "-macos.zip" if MAC else "-linux.tar.gz")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--asset", default=default, help="file name of the result in release/")
    ap.add_argument("--viewer-asset", default="HDRPano-View.exe", help="Windows: file name of the viewer app in release/")
    ap.add_argument("--no-test", action="store_true")
    a = ap.parse_args()

    shutil.rmtree(BUILD, ignore_errors=True)
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--name", NAME, "--windowed",
           "--paths", ROOT, "--add-data", os.path.join(ROOT, "viewer.html") + os.pathsep + ".",
           *icon_args("converter_icon"),
           "--collect-all", "tkinterdnd2", "--collect-all", "OpenEXR", "--collect-all", "imagecodecs",
           "--distpath", os.path.join(BUILD, "dist"), "--workpath", os.path.join(BUILD, "work"), "--specpath", BUILD]
    if not MAC:
        cmd.append("--onefile")                      # macOS gets an .app folder instead
    if run(cmd + [os.path.join(ROOT, "portable", "converter_gui.py")]):
        sys.exit("PyInstaller failed")

    dist = os.path.join(BUILD, "dist")
    app = os.path.join(dist, NAME + ".app")
    program = os.path.join(app, "Contents", "MacOS", NAME) if MAC else os.path.join(dist, NAME + (".exe" if WINDOWS else ""))
    if not a.no_test:
        test(program)

    os.makedirs(RELEASE, exist_ok=True)
    out = os.path.join(RELEASE, a.asset)
    if MAC:                                          # ditto keeps the links and permissions inside the .app
        if run(["ditto", "-c", "-k", "--keepParent", app, out]):
            sys.exit("could not pack the app")
    elif WINDOWS:
        shutil.copy2(program, out)
    else:                                            # tar keeps the "executable" permission
        with tarfile.open(out, "w:gz") as tar:
            tar.add(program, arcname=NAME)
    print(f"OK: {out} ({os.path.getsize(out) / 1e6:.0f} MB)")
    if WINDOWS:
        build_viewer(a)


def icon_args(name):
    """the program icon: in the file (Windows) and next to the code for the window (all systems)"""
    base = os.path.join(ROOT, "portable", name)
    args = ["--add-data", base + ".png" + os.pathsep + "."]
    if WINDOWS:
        args += ["--icon", base + ".ico", "--add-data", base + ".ico" + os.pathsep + "."]
    return args


def build_viewer(a):
    """HDRPano-View.exe: the local viewer app (Windows; it opens Chrome / Edge as an app window)."""
    name = "HDRPano-View"
    work = os.path.join(BUILD, "viewer")
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed", "--name", name,
           "--paths", ROOT, "--paths", os.path.join(ROOT, "portable"),
           "--add-data", os.path.join(ROOT, "viewer.html") + os.pathsep + ".",
           *icon_args("viewer_icon"),
           "--collect-all", "tkinterdnd2", "--collect-all", "OpenEXR", "--collect-all", "imagecodecs",
           "--distpath", os.path.join(work, "dist"), "--workpath", os.path.join(work, "work"), "--specpath", work]
    if run(cmd + [os.path.join(ROOT, "portable", "viewer_app.py")]):
        sys.exit("PyInstaller failed (viewer)")
    program = os.path.join(work, "dist", name + ".exe")
    if not a.no_test:
        log = os.path.join(tempfile.gettempdir(), f"{name}-selftest.log")
        if os.path.exists(log):
            os.remove(log)
        code = run([program, "--selftest", os.path.join(BUILD, "test_pano.hdr")], timeout=600)
        if os.path.exists(log):
            sys.stdout.buffer.write(open(log, "rb").read())
            sys.stdout.flush()
        if code or not os.path.exists(log):
            sys.exit(f"the built viewer failed its self test (exit code {code})")
    out = os.path.join(RELEASE, a.viewer_asset)
    shutil.copy2(program, out)
    print(f"OK: {out} ({os.path.getsize(out) / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
