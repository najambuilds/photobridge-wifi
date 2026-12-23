# Microsoft Store package (MSIX)

The Store version ships its own Python, so users don't need to install anything.
The Store signs the package for free when you submit it.

## Build

```bash
python packaging/prepare_package.py
python packaging/build_msix.py
```

1. **prepare_package.py** downloads Python 3.12 for Windows ([python-build-standalone](https://github.com/astral-sh/python-build-standalone)) and the Windows builds of Pillow, pillow-heif and segno. It puts them, the app from `src/`, the icons from `Assets/` and `AppxManifest.xml` into `packaging/build/package`.
2. **build_msix.py** turns that folder into `PhotoBridgeWifi_<version>_x64.msix`. It asks for the three values from Partner Center → your app → Product management → **Product identity**:
   - `Package/Identity/Name`
   - `Package/Identity/Publisher` (starts with `CN=`)
   - `Package/Properties/PublisherDisplayName`

   You can also pass them: `--name ... --publisher "CN=..." --publisher-name "..." --version 3.0.1.0`.
   Each new Store submission needs a higher version, for example `3.0.1.0`.

Both scripts use only the Python standard library and run on Windows, macOS or Linux.

## Test before uploading

Turn on **Developer Mode** (Settings → System → For developers), then in PowerShell:

```powershell
Add-AppxPackage -Register packaging\build\package\AppxManifest.xml
```

Open **PhotoBridge Wifi** from Start. To remove it:

```powershell
Get-AppxPackage *PhotoBridgeWifi* | Remove-AppxPackage
```

## What the manifest sets up

- **App** – starts `python\pythonw.exe`, which runs `app\app.py` (see `uap10:Parameters`).
- **Background** – a hidden entry that starts the app quietly; used by "Start with Windows".
- **Firewall rule** – lets the iPhone reach ports 8765–8784 on the PC.
- **runFullTrust** – needed for a desktop app. Partner Center asks why: it runs a local web server for the user's own iPhone, copies photos over USB with the Windows Shell, and saves files to folders the user picks.

The Store version keeps its settings in a private per-app folder (Windows does this for packaged apps), separate from the source version.
