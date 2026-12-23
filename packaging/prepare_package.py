"""Prepares packaging/build/package: everything the Microsoft Store package contains.

    python packaging/prepare_package.py

It downloads a private copy of Python for Windows (python-build-standalone) and the
Windows builds of Pillow, pillow-heif and segno, then copies in the app from src/,
the icons from packaging/Assets and AppxManifest.xml. After that, run build_msix.py.
Works on Windows, macOS and Linux. Needs Python 3.9+ with pip, and internet.
"""
import fnmatch
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

PY_TAG = "20241016"
PY_VER = "3.12.7"
PY_URL = ("https://github.com/astral-sh/python-build-standalone/releases/download/"
          f"{PY_TAG}/cpython-{PY_VER}%2B{PY_TAG}-x86_64-pc-windows-msvc-install_only.tar.gz")
WHEELS = ["segno", "Pillow", "pillow-heif"]

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = HERE / "build" / "package"
CACHE = HERE / "build" / "cache"

SKIP_DIRS = {"tcl", "include", "libs", "Scripts", "__pycache__"}
SKIP_LIB = {"test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "pydoc_data", "site-packages"}
SKIP_FILES = ["*.pdb", "_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "turtle.py"]
APP_FILES = ["app.py", "server.py", "winutils.py", "desktop.html", "phone.html", "ask.html",
             "icon.svg", "icon.png", "icon.ico", "apple-touch-icon.png", "developer.jpg"]


def download_python():
    CACHE.mkdir(parents=True, exist_ok=True)
    tgz = CACHE / f"python-{PY_VER}-windows.tar.gz"
    if not tgz.exists():
        print("Downloading Python", PY_VER, "for Windows ...")
        tmp = tgz.with_suffix(".part")
        with urllib.request.urlopen(PY_URL) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        tmp.rename(tgz)
    src = CACHE / "python"
    if not (src / "python.exe").exists():
        with tarfile.open(tgz) as t:
            if hasattr(tarfile, "data_filter"):
                t.extractall(CACHE, filter="data")    # creates CACHE/python
            else:
                t.extractall(CACHE)
    return src


def copy_python(src, dst):
    def ignore(d, names):
        d = Path(d)
        out = set()
        for n in names:
            if n in SKIP_DIRS or any(fnmatch.fnmatch(n, p) for p in SKIP_FILES):
                out.add(n)
            if d == src / "Lib" and n in SKIP_LIB:
                out.add(n)
        return out
    shutil.copytree(src, dst, ignore=ignore)


def add_wheels(site):
    wheel_dir = CACHE / "wheels"
    wheel_dir.mkdir(parents=True, exist_ok=True)
    print("Downloading Windows wheels:", ", ".join(WHEELS))
    subprocess.check_call([sys.executable, "-m", "pip", "download", "--quiet", "--only-binary=:all:",
                           "--platform", "win_amd64", "--python-version", "3.12", "--implementation", "cp",
                           "-d", str(wheel_dir)] + WHEELS)
    site.mkdir(parents=True, exist_ok=True)
    for whl in sorted(wheel_dir.glob("*.whl")):
        with zipfile.ZipFile(whl) as z:
            z.extractall(site)
    # files that pip would put in site-packages from <name>.data/platlib
    for data in site.glob("*.data"):
        plat = data / "platlib"
        if plat.is_dir():
            for f in plat.iterdir():
                shutil.move(str(f), str(site / f.name))


def precompile(pkg):
    """Ship .pyc files: the Store install folder is read-only, so Python can't write them later."""
    win_py = pkg / "python" / "python.exe"
    cmd = None
    if os.name == "nt":
        cmd = [str(win_py)]
    elif sys.version_info[:2] == (3, 12):
        cmd = [sys.executable]
    if not cmd:
        print("Skipping .pyc precompile (needs Windows or Python 3.12). The app still works, it just starts slower.")
        return
    subprocess.check_call(cmd + ["-m", "compileall", "-q", "--invalidation-mode", "checked-hash",
                                 str(pkg / "python" / "Lib"), str(pkg / "app")])


def main():
    if OUT.exists():
        sys.exit(f"{OUT} already exists. Delete the build folder to start fresh.")
    src = download_python()
    OUT.mkdir(parents=True)
    copy_python(src, OUT / "python")
    add_wheels(OUT / "python" / "Lib" / "site-packages")
    (OUT / "app").mkdir()
    for n in APP_FILES:
        shutil.copy2(ROOT / "src" / n, OUT / "app" / n)
    shutil.copytree(HERE / "Assets", OUT / "Assets")
    shutil.copy2(HERE / "AppxManifest.xml", OUT / "AppxManifest.xml")
    precompile(OUT)
    size = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
    print(f"\nReady: {OUT}  ({size / 1e6:.0f} MB)")
    print("Next:  python packaging/build_msix.py")


if __name__ == "__main__":
    main()
