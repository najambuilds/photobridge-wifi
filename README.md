<p align="center">
  <img src="docs/images/icon-300.png" width="112" alt="PhotoBridge Wifi icon">
</p>

<h1 align="center">PhotoBridge Wifi</h1>

<p align="center">
  Move photos, videos and files between your <b>iPhone</b> and your <b>Windows PC</b> over your own Wi‑Fi.<br>
  No cloud. No account. Nothing to install on the iPhone.
</p>

<p align="center">
  <a href="https://apps.microsoft.com/detail/9P762QQ4DKQJ"><img src="https://img.shields.io/badge/Microsoft%20Store-Get%20it%20free-0078D4?logo=microsoft&logoColor=white" alt="Get it from the Microsoft Store"></a>
  <img src="https://img.shields.io/badge/version-3.0-1f5bff" alt="Version 3.0">
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4?logo=windows&logoColor=white" alt="Windows 10 and 11">
  <img src="https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white" alt="Python 3.9+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
</p>

<p align="center">
  <img src="docs/images/demo.gif" width="760" alt="Sending photos from an iPhone to a Windows PC with PhotoBridge Wifi">
</p>

---

## Why

Moving photos from an iPhone to a Windows PC is harder than it should be. PhotoBridge Wifi started as a small tool for my own use and is now free on the [Microsoft Store](https://apps.microsoft.com/detail/9P762QQ4DKQJ).

## Features

- **Connect with a QR code.** Open the app on the PC, scan the code with the iPhone camera, done. The iPhone side runs in Safari, so there is nothing to install. Add it to the Home Screen and it works like an app.
- **iPhone to PC in full quality.** Pick photos and videos and they land on the PC, sorted into month folders by the date they were taken.
- **No duplicates.** Photos the PC already has are skipped, so you can pick everything again safely.
- **PC to iPhone.** Drop photos or files on the PC window and download them on the iPhone, one by one or all at once.
- **Auto-copy when you get home.** When your iPhone joins your Wi‑Fi, the PC shows a pop-up: *"23 new photos. Copy them?"* One click copies only the new ones. Or let it copy without asking.
- **Whole library by cable.** Plug in the iPhone, tap Trust, and every new photo is copied, newest first. It keeps checking while the phone stays plugged in.
- **More than photos.** PDFs, documents and ZIP files, a shared clipboard between iPhone and PC, optional JPG copies of HEIC photos, and a device list to rename, pin or block phones.
- **Private.** Everything stays on your home network. No server, no account, no analytics.

## Screenshots

| Wi‑Fi auto-copy pop-up | Dashboard |
|---|---|
| ![Wi-Fi auto-copy pop-up](docs/images/wifi-popup.jpg) | ![Dashboard](docs/images/dashboard.jpg) |
| **Photos from iPhone, sorted by month** | **Settings** |
| ![Photos from iPhone](docs/images/from-iphone.jpg) | ![Settings](docs/images/settings.jpg) |

<p align="center">
  <img src="docs/images/iphone-home.jpg" width="200" alt="iPhone home screen">
  <img src="docs/images/iphone-transfer.jpg" width="200" alt="iPhone sending photos">
  <img src="docs/images/iphone-recv.jpg" width="200" alt="iPhone getting photos from the PC">
  <img src="docs/images/iphone-clip.jpg" width="200" alt="Shared clipboard">
</p>

## Install

**Easiest:** get it free from the **[Microsoft Store](https://apps.microsoft.com/detail/9P762QQ4DKQJ)**. It includes everything it needs.

**Run from source** (Windows 10 or 11):

1. Install [Python](https://www.python.org/downloads/) and tick **"Add python.exe to PATH"**.
2. Download this repository (green **Code** button → **Download ZIP**) and unzip it.
3. Double-click **`Start PhotoBridge Wifi.bat`**. The first start installs the libraries in about a minute.

Or from a terminal:

```bash
# inside the downloaded or cloned folder
pip install -r requirements.txt
python src/app.py
```

## How to use

1. Open PhotoBridge Wifi on the PC. Keep the PC and iPhone on the same Wi‑Fi.
2. Scan the QR code with the iPhone camera and tap the link. It opens in Safari.
3. In Safari tap **Share → Add to Home Screen**, so next time it is one tap.
4. Tap **Send to PC** to send photos, or **Get from PC** to download what you dropped on the PC.

**Auto-copy on Wi‑Fi:** on the iPhone tap **Auto-copy on Wi‑Fi** and follow the steps (one shortcut plus one Wi‑Fi automation in Apple's Shortcuts app). Choose the behaviour on the PC in **Settings → When my iPhone joins this Wi‑Fi**.

**Cable import:** plug in the iPhone, unlock it and tap **Trust**. Importing starts by itself when **Settings → Import automatically when the iPhone is plugged in** is on.

## How it works

```
 iPhone (Safari / Shortcuts)                       Windows PC
 ───────────────────────────        Wi‑Fi         ─────────────────────────────────────
  phone.html  ── uploads / downloads ──────────▶  server.py  (local web server, port 8765)
  Auto-copy shortcut ── photo names ───────────▶     │  compares names with the PC copy
                     ◀── "copy these" ─────────      │  asks you in a pop-up (ask.html)
                                                      ▼
                                                 desktop.html (dashboard, opens in an Edge/Chrome app window)
                                                 winutils.py  (PowerShell: cable import, folders, shortcuts)
```

- **`src/server.py`** – a Python standard-library web server. The iPhone connects with a secret link (`http://<pc-ip>:8765/?k=<token>`). The dashboard at `/desk` only answers the PC itself.
- **`src/winutils.py`** – Windows helpers that run through PowerShell: copying from an iPhone over USB with the Windows Shell, folder picker, shortcuts, clipboard and the pop-up window.
- **`src/app.py`** – starts the server, opens the window, and makes sure only one copy runs.
- **`src/phone.html`, `desktop.html`, `ask.html`** – the iPhone screens, the PC dashboard and the Wi‑Fi pop-up. Plain HTML, CSS and JavaScript, no frameworks.
- Optional libraries: **Pillow** (previews, photo dates), **pillow-heif** (HEIC) and **segno** (QR code). The app still runs without them.

Settings and history are kept in `%LOCALAPPDATA%\PhotoBridge`. Photos go to the folders you choose (by default `Pictures\PhotoBridge Wifi`).

## Project layout

```
photobridge-wifi/
├── src/                      the app
├── packaging/                Microsoft Store (MSIX) build: manifest, icons, build scripts
├── docs/                     user guide and screenshots
├── Start PhotoBridge Wifi.bat run from source on Windows
├── requirements.txt
├── CHANGELOG.md  PRIVACY.md  SECURITY.md  CONTRIBUTING.md  LICENSE
```

## Build the Microsoft Store package

See **[packaging/README.md](packaging/README.md)**. In short:

```bash
python packaging/prepare_package.py   # downloads a private Python + libraries, builds packaging/build/package
python packaging/build_msix.py        # makes the .msix (asks for your Partner Center identity)
```

## Privacy

PhotoBridge Wifi collects nothing. Photos and files move only between your own iPhone and your own PC. Read the full [privacy policy](PRIVACY.md).

## Contributing

Bug reports and ideas are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) first.

## License

[MIT](LICENSE) © 2026 Najam Ul Saqib

## Author

**Najam Ul Saqib**, Web and App Developer
[najamulsaqib.com](https://www.najamulsaqib.com/) · [LinkedIn](https://www.linkedin.com/in/najamulsaqibawan/) · najamulsaqibawan@gmail.com

---

<sub>PhotoBridge Wifi is an independent app. It is not made, sponsored or endorsed by Apple Inc. or Microsoft. iPhone and Safari are trademarks of Apple Inc. Windows is a trademark of Microsoft Corporation.</sub>
