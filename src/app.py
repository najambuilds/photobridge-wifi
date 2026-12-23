"""PhotoBridge Wifi - move photos between your iPhone and your Windows PC over Wi-Fi.

Run:  pythonw app.py              (opens the dashboard window)
      pythonw app.py --background (starts quietly, e.g. with Windows)
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from server import APP_VERSION, PhotoServer, Store


def running_version(port):
    """Version string of a PhotoBridge Wifi already running on this port, '' for an old one, None if none."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/pc-ping", timeout=1.5) as r:
            data = json.loads(r.read())
            if data.get("app") == "PhotoBridge":
                return data.get("version", "")
    except Exception:
        pass
    return None


def stop_old(port):
    """Ask an older PhotoBridge Wifi that is still running in the background to quit."""
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/pc/api/quit", data=b"{}", method="POST",
                                     headers={"X-PB": "1", "Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=3).read()
    except Exception:
        pass
    for _ in range(20):          # wait up to 5 s for it to close
        time.sleep(0.25)
        if running_version(port) is None:
            return


def find_edge():
    candidates = [
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return shutil.which("msedge") or shutil.which("chrome")


def open_window(url):
    """Open the dashboard as an app-style window (no browser tabs or address bar)."""
    browser = find_edge()
    if browser:
        try:
            subprocess.Popen([browser, f"--app={url}", "--window-size=1440,920"])
            return
        except OSError:
            pass
    webbrowser.open(url)


def main():
    background = "--background" in sys.argv
    store = Store()
    for p in dict.fromkeys([store.cfg.get("last_port"), store.cfg.get("port", 8765)]):
        if not p:
            continue
        v = running_version(p)
        if v is None:
            continue
        if v == APP_VERSION:          # this same version is already running: just show its window
            if not background:
                open_window(f"http://127.0.0.1:{p}/desk")
            return
        stop_old(p)                   # an older version is running in the background: replace it

    quit_event = threading.Event()
    srv = PhotoServer(store, on_quit=quit_event.set)
    srv.start()
    store.cfg["last_port"] = srv.port
    store.save_cfg()
    if not background:
        open_window(f"http://127.0.0.1:{srv.port}/desk")
    try:
        while not quit_event.wait(1):
            pass
    except KeyboardInterrupt:
        pass
    srv.stop()


if __name__ == "__main__":
    main()
