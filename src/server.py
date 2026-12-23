"""PhotoBridge Wifi server.

- The iPhone opens  http://<pc-ip>:<port>/?k=<secret>   (phone.html)
- The PC opens      http://127.0.0.1:<port>/desk         (desktop.html, this PC only)

Nothing is sent to the internet. Photos move only over your own Wi-Fi.
"""
import hashlib
import json
import mimetypes
import os
import secrets
import shutil
import socket
import sys
import threading
import time
import urllib.parse
import zipfile
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import winutils

try:
    from PIL import Image, ImageOps
except Exception:  # Pillow is optional
    Image = None
try:
    import segno
except Exception:
    segno = None
HEIF_OK = False
if Image is not None:
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()      # lets Pillow open iPhone HEIC photos
        HEIF_OK = True
    except Exception:
        HEIF_OK = False

APP = "PhotoBridge"
APP_VERSION = "3.0"
APP_NAME = "PhotoBridge Wifi"
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".dng"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".3gp", ".avi", ".mkv"}
MEDIA_EXT = IMAGE_EXT | VIDEO_EXT
CHUNK = 512 * 1024
THUMB_SIZE = 420
MAX_LIST = 5000

for ext, mt in ((".heic", "image/heic"), (".heif", "image/heif"), (".mov", "video/quicktime"),
                (".webp", "image/webp"), (".m4v", "video/x-m4v"), (".dng", "image/x-adobe-dng")):
    mimetypes.add_type(mt, ext)


# ------------------------------------------------------------------ helpers
def resource_path(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def app_data_dir():
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home())
    p = Path(base) / APP
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


_BAD = set('<>:"/\\|?*')


def safe_name(name):
    name = os.path.basename(str(name).replace("\\", "/"))
    name = "".join("_" if (c in _BAD or ord(c) < 32) else c for c in name).strip(" .")
    return name[:200] or "file"


def unique_path(folder, name):
    p = Path(folder) / name
    if not p.exists():
        return p
    stem, suffix = os.path.splitext(name)
    i = 1
    while True:
        p = Path(folder) / f"{stem} ({i}){suffix}"
        if not p.exists():
            return p
        i += 1


def media_type(name):
    ext = os.path.splitext(name)[1].lower()
    if ext in VIDEO_EXT:
        return "video"
    if ext in IMAGE_EXT:
        return "image"
    return "file"


def guess_ext(head, ctype=None):
    """File extension from the first bytes (files sent by iPhone Shortcuts may have no name)."""
    h = head or b""
    if h[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if h[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if h[:4] == b"%PDF":
        return ".pdf"
    if h[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if h[4:8] == b"ftyp":
        brand = h[8:12]
        if brand in (b"heic", b"heix", b"mif1", b"msf1", b"hevc"):
            return ".heic"
        if brand == b"qt  ":
            return ".mov"
        return ".mp4"
    if h[:2] == b"PK":
        return ".zip"
    ext = mimetypes.guess_extension((ctype or "").split(";")[0].strip()) if ctype else None
    return ext or ".bin"


def _exif_date(exif):
    raw = None
    try:
        raw = exif.get_ifd(0x8769).get(0x9003)     # DateTimeOriginal
    except Exception:
        pass
    raw = raw or exif.get(0x0132)                   # DateTime
    if raw:
        return datetime.strptime(str(raw).strip("\x00 ")[:19], "%Y:%m:%d %H:%M:%S")
    return None


def photo_date(path):
    """Date the photo was taken (EXIF), for JPG, PNG and - with HEIC support - HEIC files."""
    if Image is None:
        return None
    path = Path(path)
    if path.suffix.lower() in IMAGE_EXT:
        try:
            with Image.open(path) as im:
                d = _exif_date(im.getexif())
                if d:
                    return d
        except Exception:
            pass
    try:   # fallback: look for the EXIF block directly (works for HEIC even without HEIC support)
        with open(path, "rb") as f:
            head = f.read(512 * 1024)
        i = head.find(b"Exif\x00\x00")
        if i < 0:
            return None
        exif = Image.Exif()
        exif.load(head[i:])
        return _exif_date(exif)
    except Exception:
        return None


def walk_media(root, limit=MAX_LIST, everything=False):
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            if fn.startswith((".", "~$")) or fn.endswith(".part"):
                continue
            if everything or os.path.splitext(fn)[1].lower() in MEDIA_EXT:
                p = Path(dirpath) / fn
                try:
                    st = p.stat()
                except OSError:
                    continue
                out.append((p, st))
    out.sort(key=lambda x: x[1].st_mtime, reverse=True)
    return out[:limit]


# ------------------------------------------------------------------ settings + history
class Store:
    def __init__(self):
        self.dir = app_data_dir()
        self.cfg_path = self.dir / "config.json"
        self.hist_path = self.dir / "history.json"
        self.lock = threading.Lock()
        pics = Path.home() / "Pictures"
        self.cfg = {
            "share_dir": str(pics / "PhotoBridge Wifi" / "To iPhone"),
            "receive_dir": str(pics / "PhotoBridge Wifi" / "From iPhone"),
            "port": 8765,
            "token": secrets.token_urlsafe(9),
            "sort_by_month": True,
            "skip_duplicates": True,
            "auto_import": True,
            "heic_mode": "keep",
            "wifi_auto": "ask",          # when the iPhone joins Wi-Fi: ask / always / off
        }
        try:
            self.cfg.update(json.loads(self.cfg_path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        try:
            self.history = json.loads(self.hist_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.history = []
        self.devices = self._load("devices.json", {})      # id -> {name, model, first, last, pinned, blocked}
        self.clips = self._load("clips.json", [])          # newest first: {t, text, from}
        self._converted = self._load("converted.json", [])  # [name, size] of HEICs replaced by JPG
        self._dev_saved = 0
        self.save_cfg()

    # ---- small JSON files in the app folder
    def _load(self, name, default):
        try:
            return json.loads((self.dir / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    def _save(self, name, data):
        try:
            (self.dir / name).write_text(json.dumps(data), encoding="utf-8")
        except OSError:
            pass

    # ---- HEIC files that were replaced by JPG (so the cable import does not copy them again)
    def converted_set(self):
        return {(n.lower(), sz) for n, sz in self._converted}

    def add_converted(self, name, size):
        with self.lock:
            self._converted.append([name, size])
            self._save("converted.json", self._converted)

    # ---- clipboard
    def add_clip(self, text, source):
        with self.lock:
            text = str(text)[:20000]
            self.clips = [c for c in self.clips if c["text"] != text]
            self.clips.insert(0, {"t": time.time(), "text": text, "from": source})
            del self.clips[20:]
            self._save("clips.json", self.clips)

    # ---- devices
    def seen_device(self, dev_id, model, ip):
        now = time.time()
        with self.lock:
            d = self.devices.get(dev_id)
            if not d:
                d = self.devices[dev_id] = {"name": model, "model": model, "first": now, "last": now,
                                            "pinned": False, "blocked": False, "ip": ip}
                self._save("devices.json", self.devices)
            d["last"] = now
            d["ip"] = ip
            if now - self._dev_saved > 60:
                self._dev_saved = now
                self._save("devices.json", self.devices)
            return d

    def update_device(self, dev_id, **changes):
        with self.lock:
            if changes.get("remove"):
                self.devices.pop(dev_id, None)
            elif dev_id in self.devices:
                for k in ("name", "pinned", "blocked"):
                    if k in changes:
                        v = changes[k]
                        self.devices[dev_id][k] = str(v)[:40].strip() or self.devices[dev_id]["model"] if k == "name" else bool(v)
            self._save("devices.json", self.devices)

    def save_cfg(self):
        with self.lock:
            try:
                self.cfg_path.write_text(json.dumps(self.cfg, indent=2), encoding="utf-8")
            except OSError:
                pass

    def add_history(self, direction, name, size, path="", device=""):
        with self.lock:
            self.history.insert(0, {"t": time.time(), "dir": direction, "name": name, "size": size,
                                    "path": str(path), "device": device, "type": media_type(name)})
            del self.history[1000:]
            try:
                self.hist_path.write_text(json.dumps(self.history), encoding="utf-8")
            except OSError:
                pass

    def clear_history(self):
        with self.lock:
            self.history = []
            try:
                self.hist_path.write_text("[]", encoding="utf-8")
            except OSError:
                pass

    def stats(self):
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        s = {"in_total": 0, "out_total": 0, "in_today": 0, "out_today": 0, "in_bytes": 0, "out_bytes": 0}
        for h in self.history:
            k = "in" if h["dir"] == "in" else "out"
            s[f"{k}_total"] += 1
            s[f"{k}_bytes"] += h.get("size") or 0
            if h["t"] >= today:
                s[f"{k}_today"] += 1
        return s


# ------------------------------------------------------------------ server
class PhotoServer:
    def __init__(self, store, on_quit=None):
        self.store = store
        self.on_quit = on_quit or (lambda: None)
        self.port = int(store.cfg.get("port", 8765))
        self.ip = get_local_ip()
        self.httpd = None
        self.devices = {}          # ip -> {"seen": t, "name": "iPhone"}
        self.active = {}           # id -> transfer in progress
        self.usb = winutils.UsbImporter(log_dir=app_data_dir())
        self.usb_watch = None
        self._index = None         # (time, set of (name, size)) for duplicate checks
        self._index_lock = threading.Lock()
        self._thumb_dir = app_data_dir() / "thumbs"
        self.asks = {}                 # Wi-Fi auto-copy questions: id -> dict
        self.asks_lock = threading.Lock()

    # ---- properties
    @property
    def share_dir(self):
        return Path(self.store.cfg["share_dir"])

    @property
    def receive_dir(self):
        return Path(self.store.cfg["receive_dir"])

    @property
    def token(self):
        return self.store.cfg["token"]

    @property
    def url(self):
        return f"http://{self.ip}:{self.port}/?k={self.token}"

    # ---- lifecycle
    def start(self):
        self.ip = get_local_ip()
        self.share_dir.mkdir(parents=True, exist_ok=True)
        self.receive_dir.mkdir(parents=True, exist_ok=True)
        handler = _make_handler(self)
        last = None
        for port in range(self.port, self.port + 20):
            try:
                self.httpd = ThreadingHTTPServer(("0.0.0.0", port), handler)
                self.port = port
                break
            except OSError as e:
                last = e
        else:
            raise last
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        if self.usb_watch is None:
            self.usb_watch = winutils.UsbWatcher(self.usb, lambda: self.start_usb(auto=True),
                                                 lambda: bool(self.store.cfg.get("auto_import", True)))

    # ---- cable import
    def start_usb(self, auto=False, full=False):
        idx = self.received_index(fresh=True)
        lines = []
        for name, size in idx:
            lines.append(f"{name}|{size}")
            lines.append(name)
        return self.usb.start(self.receive_dir, lines, self._usb_file, auto=auto, full=full)

    def _usb_file(self, staged):
        """A file finished copying from the iPhone into the staging folder."""
        staged = Path(staged)
        if not staged.exists():
            return "failed"
        size = staged.stat().st_size
        if (staged.name.lower(), size) in self.received_index():
            staged.unlink()
            return "skipped"
        target = unique_path(self.receive_dir, staged.name)
        shutil.move(str(staged), str(target))
        final = self.place_received(target)
        self._index_add(staged.name, size)
        self.store.add_history("in", final.name, size, final, "iPhone (cable)")
        return "copied"

    def stop(self):
        self.usb.stop()
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None

    # ---- paths
    def resolve(self, root, rel):
        root = Path(root).resolve()
        try:
            p = (root / (rel or "")).resolve()
        except (OSError, ValueError):
            return None
        if p == root or root in p.parents:
            return p
        return None

    def root_for(self, which):
        return self.receive_dir if which == "recv" else self.share_dir

    # ---- duplicate index of received files
    def received_index(self, fresh=False):
        with self._index_lock:
            if fresh or not self._index or time.time() - self._index[0] > 20:
                idx = set()
                for p, st in walk_media(self.receive_dir, limit=10 ** 9, everything=True):
                    idx.add((p.name.lower(), st.st_size))
                idx |= self.store.converted_set()
                self._index = (time.time(), idx)
            return self._index[1]

    def _index_add(self, name, size):
        with self._index_lock:
            if self._index:
                self._index[1].add((name.lower(), size))

    # ---- received file placement
    def place_received(self, path, client_mtime=None):
        """Move a just-received file into its month folder (if enabled) and fix its date.
        Documents and other non-photo files go into a "Files" folder."""
        path = Path(path)
        if media_type(path.name) == "file":
            folder = self.receive_dir / "Files"
            if path.parent != folder:
                folder.mkdir(parents=True, exist_ok=True)
                target = unique_path(folder, path.name)
                try:
                    os.replace(path, target)
                    path = target
                except OSError:
                    pass
            return path
        path = self._place_photo(path, client_mtime)
        return self.convert_heic(path)

    def convert_heic(self, path):
        """HEIC -> JPG, depending on the setting: keep (do nothing), both, or jpg (replace)."""
        mode = self.store.cfg.get("heic_mode", "keep")
        if mode == "keep" or not HEIF_OK or path.suffix.lower() not in (".heic", ".heif"):
            return path
        try:
            st = path.stat()
            with Image.open(path) as im:
                exif = im.info.get("exif")
                rgb = ImageOps.exif_transpose(im).convert("RGB")
                out = unique_path(path.parent, path.stem + ".jpg")
                kw = {"quality": 92}
                if exif:
                    try:
                        ex = Image.Exif()
                        ex.load(exif)
                        ex[0x0112] = 1          # already rotated
                        kw["exif"] = ex.tobytes()
                    except Exception:
                        pass
                rgb.save(out, "JPEG", **kw)
            os.utime(out, (st.st_mtime, st.st_mtime))
            if mode == "jpg":
                self.store.add_converted(path.name, st.st_size)   # so the HEIC is not copied again
                path.unlink()
            return out
        except Exception:
            return path

    def _place_photo(self, path, client_mtime=None):
        taken = photo_date(path)
        if not taken and client_mtime and client_mtime < time.time() - 120:
            taken = datetime.fromtimestamp(client_mtime)
        if taken:
            ts = taken.timestamp()
            try:
                os.utime(path, (ts, ts))
            except OSError:
                pass
        if self.store.cfg.get("sort_by_month"):
            month = (taken or datetime.now()).strftime("%Y-%m")
            folder = self.receive_dir / month
            if path.parent != folder:
                folder.mkdir(parents=True, exist_ok=True)
                target = unique_path(folder, path.name)
                try:
                    os.replace(path, target)
                    path = target
                except OSError:
                    pass
        return path

    def thumbnail(self, path):
        skip = {".gif", ".dng"} | (set() if HEIF_OK else {".heic", ".heif"})
        if Image is None or path.suffix.lower() not in IMAGE_EXT - skip:
            return None
        st = path.stat()
        key = hashlib.sha1(f"{path}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()
        self._thumb_dir.mkdir(parents=True, exist_ok=True)
        out = self._thumb_dir / f"{key}.jpg"
        if not out.exists():
            try:
                with Image.open(path) as im:
                    im = ImageOps.exif_transpose(im)
                    im.thumbnail((THUMB_SIZE, THUMB_SIZE))
                    im.convert("RGB").save(out, "JPEG", quality=78)
            except Exception:
                return None
        return out

    # ---- Wi-Fi auto-copy
    def received_stems(self):
        """Names (without extension) of everything already received, e.g. 'img_1234'."""
        stems = set()
        for name, _ in self.received_index(fresh=True):
            stems.add(os.path.splitext(name)[0].lower())
        return stems

    def new_ask(self, names, device):
        have = self.received_stems()
        new, seen = [], set()
        for n in names:
            n = n.strip()
            if not n:
                continue
            stem = os.path.splitext(n)[0].lower()
            if stem in have or stem in seen:
                continue
            seen.add(stem)
            new.append(n)
        ask = {"id": secrets.token_hex(5), "t": time.time(), "device": device, "names": new,
               "stems": seen, "count": len(new), "decision": None, "event": threading.Event(),
               "copied": 0, "skipped": 0, "last_upload": 0}
        with self.asks_lock:
            # keep only recent questions
            for k in [k for k, a in self.asks.items() if time.time() - a["t"] > 3600]:
                self.asks.pop(k, None)
            self.asks[ask["id"]] = ask
        return ask

    def active_ask_for(self, stem):
        with self.asks_lock:
            for a in self.asks.values():
                if a["decision"] == "yes" and stem in a["stems"] and time.time() - a["t"] < 7200:
                    return a
        return None

    def ask_public(self, a):
        return {k: a[k] for k in ("id", "t", "device", "count", "decision", "copied", "skipped")} | \
               {"sample": a["names"][:6], "busy": bool(a["decision"] == "yes" and time.time() - a["last_upload"] < 20)}

    def connected(self):
        now = time.time()
        return [{"id": i, "ip": d.get("ip"), "name": d["name"], "ago": int(now - d["last"])}
                for i, d in list(self.store.devices.items()) if now - d["last"] < 45 and not d.get("blocked")]

    def device_list(self):
        now = time.time()
        out = [dict(d, id=i, online=(now - d["last"] < 45)) for i, d in list(self.store.devices.items())]
        out.sort(key=lambda d: (not d.get("pinned"), -d["last"]))
        return out

    def share_counts(self):
        photos = videos = files = 0
        newest = 0
        for p, st in walk_media(self.share_dir, everything=True):
            t = media_type(p.name)
            if t == "video":
                videos += 1
            elif t == "image":
                photos += 1
            else:
                files += 1
            newest = max(newest, st.st_mtime)
        self._files_count = files
        return photos, videos, newest

    def qr_svg(self):
        if segno is None:
            return None
        import io
        buf = io.BytesIO()
        segno.make(self.url, error="m").save(buf, kind="svg", scale=6, border=2, dark="#0f172a",
                                             light=None, xmldecl=False, svgns=True)
        return buf.getvalue()


# ------------------------------------------------------------------ HTTP handler
def _make_handler(srv):
    class Handler(BaseHTTPRequestHandler):
        server_version = APP

        def log_message(self, *a):
            pass

        # ---------- auth ----------
        def _cookie(self, key):
            c = SimpleCookie(self.headers.get("Cookie", ""))
            return c[key].value if key in c else None

        def _dev_id(self):
            dev = self._cookie("pbd") or self.headers.get("X-PB-Device")
            if dev and len(dev) <= 40:
                return dev
            return "ip-" + self.client_address[0]

        def _phone_ok(self, qs):
            given = qs.get("k", [None])[0] or self._cookie("pb")
            if not (bool(given) and secrets.compare_digest(given, srv.token)):
                return False
            d = srv.store.devices.get(self._dev_id())
            return not (d and d.get("blocked"))

        def _local_ok(self):
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
            return self.client_address[0] in ("127.0.0.1", "::1") and host in ("127.0.0.1", "localhost")

        # ---------- responses ----------
        def _json(self, obj, code=200):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _html(self, name, cookie=False):
            with open(resource_path(name), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if cookie:
                self.send_header("Set-Cookie", f"pb={srv.token}; Path=/; Max-Age=31536000; SameSite=Lax")
                if not self._cookie("pbd"):
                    self._new_dev = "d" + secrets.token_hex(6)
                    self.send_header("Set-Cookie", f"pbd={self._new_dev}; Path=/; Max-Age=315360000; SameSite=Lax")
            self.end_headers()
            self.wfile.write(body)

        def _static(self, name):
            fp = resource_path(name)
            if not os.path.isfile(fp):
                return self.send_error(404)
            with open(fp, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self.wfile.write(body)

        def _deny(self):
            body = ("<meta name=viewport content='width=device-width'>"
                    "<body style='font-family:-apple-system,sans-serif;padding:30px;text-align:center'>"
                    "<h2>Link expired</h2><p>Open PhotoBridge Wifi on your PC and scan the QR code again.</p>").encode()
            self.send_response(403)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self, limit=5_000_000):
            n = int(self.headers.get("Content-Length") or 0)
            if n > limit:
                raise ValueError("too large")
            return self.rfile.read(n)

        def _body_json(self):
            try:
                return json.loads(self._body() or b"{}")
            except ValueError:
                return {}

        def _note_device(self):
            ua = self.headers.get("User-Agent", "")
            if "Shortcuts" in ua or "BackgroundShortcutRunner" in ua or "WorkflowKit" in ua:
                model = "iPhone Shortcuts"
            elif "iPhone" in ua:
                model = "iPhone"
            elif "iPad" in ua:
                model = "iPad"
            elif "Android" in ua:
                model = "Android phone"
            else:
                model = "Phone"
            dev_id = getattr(self, "_new_dev", None) or self._dev_id()
            if dev_id.startswith("ip-") and model == "iPhone Shortcuts":
                dev_id = "shortcuts-" + self.client_address[0]
            return srv.store.seen_device(dev_id, model, self.client_address[0])["name"]

        # ---------- routing ----------
        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            self._route("POST")

        def _route(self, method):
            u = urllib.parse.urlsplit(self.path)
            qs = urllib.parse.parse_qs(u.query)
            path = u.path
            try:
                if path in ("/desk", "/ask") or path.startswith("/pc/"):
                    if not self._local_ok():
                        return self.send_error(403)
                    if method == "POST" and self.headers.get("X-PB") != "1":
                        return self.send_error(403)
                    if path == "/desk":
                        return self._html("desktop.html")
                    if path == "/ask":
                        return self._html("ask.html")
                    fn = PC_ROUTES.get((method, path))
                else:
                    if path == "/pc-ping":
                        return self._json({"app": APP, "name": APP_NAME, "version": APP_VERSION})
                    if path in PUBLIC_FILES:
                        return self._static(PUBLIC_FILES[path])
                    if not self._phone_ok(qs):
                        return self._deny()
                    if path == "/":
                        self._note_device()
                        return self._html("phone.html", cookie=True)
                    fn = PHONE_ROUTES.get((method, path))
                if not fn:
                    return self.send_error(404)
                return fn(self, qs)
            except (ConnectionError, BrokenPipeError):
                return

        # ================= shared helpers =================
        def _send_file(self, p, download=False, track=None):
            size = p.stat().st_size
            ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            start, end, code = 0, size - 1, 200
            rng = self.headers.get("Range", "")
            if rng.startswith("bytes=") and size > 0:
                s, _, e = rng[6:].split(",")[0].strip().partition("-")
                try:
                    if s == "":
                        start = max(0, size - int(e))
                    else:
                        start = int(s)
                        end = min(int(e), size - 1) if e else size - 1
                    if start > end:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.end_headers()
                        return
                    code = 206
                except ValueError:
                    start, end = 0, size - 1
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(end - start + 1 if size else 0))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "private, max-age=3600")
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            if download:
                ascii_name = p.name.encode("ascii", "replace").decode().replace('"', "_")
                self.send_header("Content-Disposition", f"attachment; filename=\"{ascii_name}\"; "
                                                        f"filename*=UTF-8''{urllib.parse.quote(p.name)}")
            self.end_headers()
            remaining = end - start + 1 if size else 0
            tid = None
            if track:
                tid = secrets.token_hex(4)
                srv.active[tid] = {"dir": "out", "name": p.name, "size": size, "done": 0, "t": time.time()}
            try:
                with open(p, "rb") as f:
                    f.seek(start)
                    while remaining > 0:
                        chunk = f.read(min(CHUNK, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
                        if tid:
                            srv.active[tid]["done"] += len(chunk)
            finally:
                if tid:
                    srv.active.pop(tid, None)
            if download and start == 0 and remaining == 0:
                srv.store.add_history("out", p.name, size, p, self._note_device())

        def _stream_zip(self, files, label):
            name = time.strftime(f"PhotoBridge-Wifi-{label}-%Y%m%d-%H%M.zip")
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.end_headers()
            total = sum(p.stat().st_size for p in files)
            tid = secrets.token_hex(4)
            srv.active[tid] = {"dir": "out", "name": f"{len(files)} files (ZIP)", "size": total, "done": 0,
                               "t": time.time()}
            used = set()
            device = self._note_device()
            try:
                with zipfile.ZipFile(self.wfile, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
                    for p in files:
                        arc, i = p.name, 1
                        while arc.lower() in used:
                            stem, suf = os.path.splitext(p.name)
                            arc, i = f"{stem} ({i}){suf}", i + 1
                        used.add(arc.lower())
                        zf.write(p, arc)
                        srv.active[tid]["done"] += p.stat().st_size
                        srv.store.add_history("out", p.name, p.stat().st_size, p, device)
            finally:
                srv.active.pop(tid, None)
            self.close_connection = True

        def _item(self, root, p, st):
            return {"name": p.name, "path": p.relative_to(root).as_posix(), "size": st.st_size,
                    "mtime": st.st_mtime, "type": media_type(p.name)}

        # ================= PHONE =================
        def ph_info(self, qs):
            name = self._note_device()
            photos, videos, newest = srv.share_counts()
            try:
                du = shutil.disk_usage(srv.receive_dir)
                disk = {"total": du.total, "free": du.free}
            except OSError:
                disk = None
            self._json({"pc": socket.gethostname(), "device": name,
                        "receive": srv.receive_dir.name, "share": srv.share_dir.name,
                        "photos": photos, "videos": videos, "files": getattr(srv, "_files_count", 0),
                        "newest": newest, "disk": disk,
                        "sort_by_month": srv.store.cfg.get("sort_by_month"),
                        "device_name": srv.store.devices.get(self._dev_id(), {}).get("name", name),
                        "upload_url": f"http://{srv.ip}:{srv.port}/api/upload?k={srv.token}",
                        "check_url": f"http://{srv.ip}:{srv.port}/api/auto/check?k={srv.token}"})

        def ph_list(self, qs):
            root = srv.share_dir.resolve()
            d = srv.resolve(root, qs.get("dir", [""])[0])
            if not d or not d.is_dir():
                return self._json({"error": "Folder not found"}, 404)
            folders, items = [], []
            for e in os.scandir(d):
                if e.name.startswith((".", "~$")):
                    continue
                try:
                    p = d / e.name
                    if e.is_dir():
                        n = sum(1 for _ in walk_media(p, 9999, everything=True))
                        folders.append({"name": e.name, "path": p.relative_to(root).as_posix(), "count": n})
                    elif not e.name.endswith(".part"):
                        items.append(self._item(root, p, e.stat()))
                except OSError:
                    continue
            folders.sort(key=lambda x: x["name"].lower())
            items.sort(key=lambda x: x["mtime"], reverse=True)
            self._json({"dir": "" if d == root else d.relative_to(root).as_posix(),
                        "folders": folders, "items": items})

        def ph_listall(self, qs):
            root = srv.share_dir.resolve()
            self._json({"items": [self._item(root, p, st) for p, st in walk_media(root, everything=True)]})

        def ph_media(self, qs):
            p = srv.resolve(srv.share_dir, qs.get("path", [""])[0])
            if not p or not p.is_file():
                return self.send_error(404)
            dl = qs.get("dl", ["0"])[0] == "1"
            self._send_file(p, download=dl, track=dl)

        def ph_thumb(self, qs):
            p = srv.resolve(srv.share_dir, qs.get("path", [""])[0])
            if not p or not p.is_file():
                return self.send_error(404)
            self._send_file(srv.thumbnail(p) or p)

        def ph_zip(self, qs):
            form = urllib.parse.parse_qs(self._body().decode("utf-8", "replace"))
            try:
                rels = json.loads(form.get("paths", ["[]"])[0])
            except ValueError:
                rels = []
            files = [p for p in (srv.resolve(srv.share_dir, r) for r in rels) if p and p.is_file()]
            if not files:
                return self.send_error(400, "No files selected")
            self._stream_zip(files, "selected")

        def ph_zipall(self, qs):
            d = srv.resolve(srv.share_dir, qs.get("dir", [""])[0])
            if not d or not d.is_dir():
                return self.send_error(404)
            since = float(qs.get("since", ["0"])[0] or 0)
            files = [p for p, st in walk_media(d, everything=True) if st.st_mtime > since]
            if not files:
                return self.send_error(404, "Nothing to download")
            self._stream_zip(files, "new" if since else "all")

        def ph_check(self, qs):
            try:
                files = json.loads(self._body() or b"[]")
            except ValueError:
                files = []
            idx = srv.received_index(fresh=True) if srv.store.cfg.get("skip_duplicates", True) else set()
            exists = []
            for i, f in enumerate(files):
                try:
                    if (safe_name(f.get("name", "")).lower(), int(f.get("size", -1))) in idx:
                        exists.append(i)
                except (ValueError, TypeError, AttributeError):
                    pass
            self._json({"exists": exists})

        def _body_chunks(self):
            """Yield the request body in pieces. Handles Content-Length and chunked bodies (Shortcuts)."""
            if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
                while True:
                    line = self.rfile.readline(1024)
                    if not line:
                        raise ConnectionError("phone disconnected")
                    size = int(line.split(b";")[0].strip() or b"0", 16)
                    if size == 0:
                        while self.rfile.readline(1024) not in (b"\r\n", b"\n", b""):
                            pass
                        return
                    remaining = size
                    while remaining > 0:
                        chunk = self.rfile.read(min(CHUNK, remaining))
                        if not chunk:
                            raise ConnectionError("phone disconnected")
                        remaining -= len(chunk)
                        yield chunk
                    self.rfile.readline(16)
            else:
                remaining = int(self.headers.get("Content-Length") or 0)
                while remaining > 0:
                    chunk = self.rfile.read(min(CHUNK, remaining))
                    if not chunk:
                        raise ConnectionError("phone disconnected")
                    remaining -= len(chunk)
                    yield chunk

        def ph_upload(self, qs):
            device = self._note_device()
            chunked = "chunked" in (self.headers.get("Transfer-Encoding") or "").lower()
            length = -1 if chunked else int(self.headers.get("Content-Length") or 0)
            raw_name = self.headers.get("X-File-Name") or qs.get("name", [""])[0]
            name = safe_name(urllib.parse.unquote(raw_name)) if raw_name else ""
            srv.receive_dir.mkdir(parents=True, exist_ok=True)
            if name and length >= 0 and srv.store.cfg.get("skip_duplicates", True) \
                    and (name.lower(), length) in srv.received_index():
                for _ in self._body_chunks():
                    pass
                return self._json({"status": "skipped", "name": name})
            tmp = srv.receive_dir / f".upload-{secrets.token_hex(6)}.part"
            tid = secrets.token_hex(4)
            srv.active[tid] = {"dir": "in", "name": name or "file", "size": max(length, 0), "done": 0, "t": time.time()}
            size = 0
            head = b""
            try:
                with open(tmp, "wb") as f:
                    for chunk in self._body_chunks():
                        if len(head) < 64:
                            head += chunk[:64]
                        f.write(chunk)
                        size += len(chunk)
                        srv.active[tid]["done"] = size
            except Exception as e:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                srv.active.pop(tid, None)
                if isinstance(e, ConnectionError):
                    raise
                return self._json({"status": "error", "error": str(e)}, 500)
            srv.active.pop(tid, None)
            if size == 0:
                tmp.unlink()
                return self._json({"status": "error", "error": "empty file"}, 400)
            if not name or "." not in name:
                name = (name or time.strftime("IMG_%Y%m%d_%H%M%S")) + guess_ext(head, self.headers.get("Content-Type"))
            ask = srv.active_ask_for(os.path.splitext(name)[0].lower())
            if ask:
                ask["last_upload"] = time.time()
            if srv.store.cfg.get("skip_duplicates", True) and (name.lower(), size) in srv.received_index():
                tmp.unlink()
                if ask:
                    ask["skipped"] += 1
                return self._json({"status": "skipped", "name": name})
            target = unique_path(srv.receive_dir, name)
            os.replace(tmp, target)
            try:
                cm = int(self.headers.get("X-File-Mtime", "0")) / 1000
            except ValueError:
                cm = 0
            final = srv.place_received(target, cm if cm > 946684800 else None)
            srv._index_add(name, size)
            srv.store.add_history("in", final.name, size, final, device + (" (Wi-Fi auto)" if ask else ""))
            if ask:
                ask["copied"] += 1
            self._json({"status": "saved", "name": final.name})

        def ph_ping(self, qs):
            self._note_device()
            self._json({"ok": True})

        # ================= PC (desktop dashboard) =================
        def pc_state(self, qs):
            photos, videos, _ = srv.share_counts()
            act = []
            for a in list(srv.active.values()):
                act.append(dict(a))
            self._json({
                "url": srv.url, "ip": srv.ip, "port": srv.port, "pc": socket.gethostname(),
                "devices": srv.connected(), "active": act,
                "stats": srv.store.stats(), "history": srv.store.history[:60],
                "share_dir": str(srv.share_dir), "receive_dir": str(srv.receive_dir),
                "share_counts": {"photos": photos, "videos": videos},
                "settings": {k: srv.store.cfg.get(k) for k in ("sort_by_month", "skip_duplicates", "auto_import", "heic_mode", "wifi_auto")},
                "check_url": f"http://{srv.ip}:{srv.port}/api/auto/check?k={srv.token}",
                "heif_ok": HEIF_OK, "device_list": srv.device_list(), "clips": srv.store.clips[:10],
                "upload_url": f"http://{srv.ip}:{srv.port}/api/upload?k={srv.token}",
                "startup": (winutils.startup_shortcut_path().exists() or winutils.legacy_startup_shortcut().exists()) if winutils.IS_WIN else False,
                "packaged": winutils.IS_PACKAGED,
                "windows": winutils.IS_WIN, "usb": dict(srv.usb.status),
                "network_ok": not srv.ip.startswith("127."),
            })

        def pc_qr(self, qs):
            svg = srv.qr_svg()
            if not svg:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml")
            self.send_header("Content-Length", str(len(svg)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(svg)

        def pc_files(self, qs):
            which = qs.get("which", ["recv"])[0]
            root = srv.root_for(which).resolve()
            items = [self._item(root, p, st) for p, st in walk_media(root, 600, everything=True)]
            self._json({"items": items, "root": str(root)})

        def pc_thumb(self, qs):
            root = srv.root_for(qs.get("which", ["recv"])[0])
            p = srv.resolve(root, qs.get("path", [""])[0])
            if not p or not p.is_file():
                return self.send_error(404)
            self._send_file(srv.thumbnail(p) or p)

        def pc_log(self, qs):
            lp = srv.usb.log_path
            try:
                body = lp.read_bytes()[-400000:] if lp.exists() else b"No cable import has run yet."
            except OSError as e:
                body = f"Could not read the log: {e}".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def pc_open(self, qs):
            data = self._body_json()
            which = data.get("which", "recv")
            try:
                if which == "log":
                    # Shown in the app itself: the Store version keeps its files in a private folder
                    # that Notepad and File Explorer can't see.
                    return self._json({"ok": True, "url": "/pc/log"})
                elif data.get("path"):
                    p = srv.resolve(srv.root_for(which), data["path"])
                    if p and p.exists():
                        winutils.reveal_file(p) if data.get("reveal") else winutils.open_path(p)
                else:
                    winutils.open_path(srv.root_for(which))
            except Exception as e:
                return self._json({"ok": False, "error": str(e)})
            self._json({"ok": True})

        def pc_pick(self, qs):
            data = self._body_json()
            key = "share_dir" if data.get("which") == "share" else "receive_dir"
            chosen = winutils.pick_folder(srv.store.cfg[key])
            if chosen:
                srv.store.cfg[key] = os.path.normpath(chosen)
                srv.store.save_cfg()
                Path(chosen).mkdir(parents=True, exist_ok=True)
                srv._index = None
            self._json({"ok": bool(chosen), "path": srv.store.cfg[key]})

        def pc_settings(self, qs):
            data = self._body_json()
            for k in ("sort_by_month", "skip_duplicates", "auto_import"):
                if k in data:
                    srv.store.cfg[k] = bool(data[k])
            if data.get("wifi_auto") in ("ask", "always", "off"):
                srv.store.cfg["wifi_auto"] = data["wifi_auto"]
            if data.get("heic_mode") in ("keep", "jpg", "both"):
                srv.store.cfg["heic_mode"] = data["heic_mode"]
            for k in ("share_dir", "receive_dir"):
                if data.get(k):
                    p = Path(os.path.expandvars(os.path.expanduser(str(data[k])))).resolve()
                    p.mkdir(parents=True, exist_ok=True)
                    srv.store.cfg[k] = str(p)
                    srv._index = None
            srv.store.save_cfg()
            self._json({"ok": True})

        def pc_add(self, qs):
            """Drag-and-drop on the PC dashboard: copy files into the 'To iPhone' folder."""
            length = int(self.headers.get("Content-Length") or 0)
            name = safe_name(urllib.parse.unquote(self.headers.get("X-File-Name", "file")))
            srv.share_dir.mkdir(parents=True, exist_ok=True)
            target = unique_path(srv.share_dir, name)
            tmp = target.with_name(target.name + ".part")
            with open(tmp, "wb") as f:
                remaining = length
                while remaining > 0:
                    chunk = self.rfile.read(min(CHUNK, remaining))
                    if not chunk:
                        break
                    f.write(chunk)
                    remaining -= len(chunk)
            os.replace(tmp, target)
            self._json({"ok": True, "name": target.name})

        def pc_newlink(self, qs):
            srv.store.cfg["token"] = secrets.token_urlsafe(9)
            srv.store.save_cfg()
            srv.devices.clear()
            self._json({"ok": True})

        def pc_clear(self, qs):
            srv.store.clear_history()
            self._json({"ok": True})

        def pc_usb(self, qs):
            self._json({"ok": srv.start_usb(auto=False, full=True)})

        def pc_usb_stop(self, qs):
            srv.usb.stop()
            self._json({"ok": True})

        def pc_usb_clear(self, qs):
            if not srv.usb.status.get("running"):
                srv.usb.status.update(finished=False, error="", total=0)
            self._json({"ok": True})

        def pc_shortcut(self, qs):
            data = self._body_json()
            kind = data.get("kind")
            try:
                if kind == "startup" and not data.get("enabled", True):
                    winutils.remove_startup_shortcut()
                    return self._json({"ok": True})
                icon = make_icon()
                path = winutils.make_shortcut(kind, icon)
                self._json({"ok": True, "path": path})
            except Exception as e:
                self._json({"ok": False, "error": str(e)})

        # ---- clipboard
        def ph_clip_get(self, qs):
            self._note_device()
            pc_text = winutils.get_clipboard() if winutils.IS_WIN else ""
            self._json({"pc": pc_text, "clips": srv.store.clips[:10]})

        def ph_clip_send(self, qs):
            device = self._note_device()
            text = (self._body_json().get("text") or "").strip()
            if not text:
                return self._json({"ok": False, "error": "empty"}, 400)
            srv.store.add_clip(text, device)
            ok = winutils.set_clipboard(text) if winutils.IS_WIN else False
            self._json({"ok": True, "on_pc_clipboard": ok})

        def pc_clip(self, qs):
            data = self._body_json()
            text = (data.get("text") or "").strip()
            if data.get("clear"):
                srv.store.clips = []
                srv.store._save("clips.json", [])
            elif text:
                srv.store.add_clip(text, "PC")
            self._json({"ok": True})

        def pc_copy(self, qs):
            text = self._body_json().get("text") or ""
            self._json({"ok": winutils.set_clipboard(text) if winutils.IS_WIN else False})

        # ---- devices
        def ph_device(self, qs):
            self._note_device()
            name = (self._body_json().get("name") or "").strip()
            if name:
                srv.store.update_device(self._dev_id(), name=name)
            self._json({"ok": True, "name": srv.store.devices.get(self._dev_id(), {}).get("name")})

        def pc_device(self, qs):
            data = self._body_json()
            dev_id = data.pop("id", None)
            if dev_id:
                srv.store.update_device(dev_id, **{k: v for k, v in data.items() if k in ("name", "pinned", "blocked", "remove")})
            self._json({"ok": True})

        # ---- one-off tools
        def pc_convert_all(self, qs):
            """Convert every HEIC already in the 'From iPhone' folder to JPG (keeps the HEIC)."""
            if not HEIF_OK:
                return self._json({"ok": False, "error": "HEIC support is not installed"})
            n = 0
            for p, st in walk_media(srv.receive_dir, 10 ** 9):
                if p.suffix.lower() in (".heic", ".heif") and not p.with_suffix(".jpg").exists():
                    mode = srv.store.cfg.get("heic_mode", "keep")
                    srv.store.cfg["heic_mode"] = "both"
                    try:
                        if srv.convert_heic(p) != p:
                            n += 1
                    finally:
                        srv.store.cfg["heic_mode"] = mode
            self._json({"ok": True, "converted": n})

        # ---- Wi-Fi auto-copy (iPhone Shortcuts automation)
        def ph_auto_check(self, qs):
            """The iPhone sends the names of its recent photos. Ask on the PC, wait for the answer."""
            device = self._note_device()
            raw = b"".join(self._body_chunks()).decode("utf-8", "replace")
            names = [n.strip() for n in raw.replace("\r", "\n").split("\n") if n.strip()][:5000]
            mode = srv.store.cfg.get("wifi_auto", "ask")
            if mode == "off":
                return self._text("NO|0|off")
            ask = srv.new_ask(names, device)
            if ask["count"] == 0:
                ask["decision"] = "none"
                return self._text("NO|0")
            if mode == "always":
                ask["decision"] = "yes"
            else:
                winutils.open_popup(f"http://127.0.0.1:{srv.port}/ask?id={ask['id']}")
                ask["event"].wait(45)
                if ask["decision"] is None:
                    ask["decision"] = "timeout"
            if ask["decision"] == "yes":
                return self._text("YES|" + "|".join(ask["names"]) + "|")
            return self._text(f"NO|{ask['count']}")

        def _text(self, txt):
            data = txt.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def pc_ask_get(self, qs):
            a = srv.asks.get(qs.get("id", [""])[0])
            if not a:
                return self._json({"error": "not found"}, 404)
            self._json(srv.ask_public(a))

        def pc_ask_answer(self, qs):
            data = self._body_json()
            a = srv.asks.get(data.get("id", ""))
            if not a:
                return self._json({"ok": False}, 404)
            if a["decision"] is None:
                a["decision"] = "yes" if data.get("yes") else "no"
                a["event"].set()
                if a.get("test") and a["decision"] == "yes":
                    a["copied"] = a["count"]        # test pop-up: nothing really to copy
            self._json({"ok": True, "decision": a["decision"]})

        def pc_ask_test(self, qs):
            a = srv.new_ask(["TEST_PHOTO_%d" % i for i in range(1, 13)], "Test")
            a["test"] = True
            winutils.open_popup(f"http://127.0.0.1:{srv.port}/ask?id={a['id']}")
            self._json({"ok": True})

        def pc_quit(self, qs):
            self._json({"ok": True})
            threading.Timer(0.3, srv.on_quit).start()

    global PHONE_ROUTES, PC_ROUTES
    H = Handler
    PHONE_ROUTES = {
        ("GET", "/api/info"): H.ph_info, ("GET", "/api/list"): H.ph_list,
        ("GET", "/api/listall"): H.ph_listall, ("GET", "/media"): H.ph_media,
        ("GET", "/thumb"): H.ph_thumb, ("GET", "/api/zipall"): H.ph_zipall,
        ("GET", "/api/ping"): H.ph_ping,
        ("POST", "/api/zip"): H.ph_zip, ("POST", "/api/check"): H.ph_check,
        ("POST", "/api/upload"): H.ph_upload,
        ("POST", "/api/auto/check"): H.ph_auto_check,
        ("GET", "/api/clip"): H.ph_clip_get, ("POST", "/api/clip"): H.ph_clip_send,
        ("POST", "/api/device"): H.ph_device,
    }
    PC_ROUTES = {
        ("GET", "/pc/api/state"): H.pc_state, ("GET", "/pc/qr.svg"): H.pc_qr,
        ("GET", "/pc/api/files"): H.pc_files, ("GET", "/pc/thumb"): H.pc_thumb,
        ("GET", "/pc/log"): H.pc_log,
        ("POST", "/pc/api/open"): H.pc_open, ("POST", "/pc/api/pick"): H.pc_pick,
        ("POST", "/pc/api/settings"): H.pc_settings, ("POST", "/pc/api/add"): H.pc_add,
        ("POST", "/pc/api/newlink"): H.pc_newlink, ("POST", "/pc/api/clear"): H.pc_clear,
        ("POST", "/pc/api/usb"): H.pc_usb, ("POST", "/pc/api/usb-stop"): H.pc_usb_stop,
        ("POST", "/pc/api/usb-clear"): H.pc_usb_clear,
        ("POST", "/pc/api/shortcut"): H.pc_shortcut,
        ("GET", "/pc/api/ask"): H.pc_ask_get, ("POST", "/pc/api/ask"): H.pc_ask_answer,
        ("POST", "/pc/api/ask-test"): H.pc_ask_test,
        ("POST", "/pc/api/clip"): H.pc_clip, ("POST", "/pc/api/copy"): H.pc_copy,
        ("POST", "/pc/api/device"): H.pc_device, ("POST", "/pc/api/convert-all"): H.pc_convert_all, ("POST", "/pc/api/quit"): H.pc_quit,
    }
    return Handler


PHONE_ROUTES = {}
PC_ROUTES = {}
PUBLIC_FILES = {"/icon.png": "icon.png", "/icon.svg": "icon.svg", "/favicon.ico": "icon.ico",
                "/apple-touch-icon.png": "apple-touch-icon.png",
                "/apple-touch-icon-precomposed.png": "apple-touch-icon.png",
                "/developer.jpg": "developer.jpg"}


def make_icon():
    """App icon (.ico) used for Desktop and Startup shortcuts."""
    p = Path(resource_path("icon.ico"))
    return p if p.exists() else None
