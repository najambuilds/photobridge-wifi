"""Windows helpers: folder picker, opening folders, shortcuts and USB (cable) import.

Everything uses PowerShell, which ships with Windows and is signed by Microsoft,
so Smart App Control does not block it.
"""
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

IS_WIN = sys.platform.startswith("win")


def _package_family_name():
    """Name_PublisherId when running from a Microsoft Store (MSIX) package, else ''."""
    if not IS_WIN:
        return ""
    try:
        import ctypes
        n = ctypes.c_uint32(0)
        k32 = ctypes.windll.kernel32
        if k32.GetCurrentPackageFamilyName(ctypes.byref(n), None) == 122:   # ERROR_INSUFFICIENT_BUFFER
            buf = ctypes.create_unicode_buffer(n.value)
            if k32.GetCurrentPackageFamilyName(ctypes.byref(n), buf) == 0:
                return buf.value
    except Exception:
        pass
    # fallback: work it out from the install folder ...\WindowsApps\<Name>_<Ver>_<Arch>__<PublisherId>\
    if "\\windowsapps\\" in os.path.abspath(sys.executable).lower():
        for part in Path(sys.executable).resolve().parts:
            bits = part.split("_")
            if len(bits) >= 5 and bits[0] and bits[-1]:
                return f"{bits[0]}_{bits[-1]}"
    return ""


PACKAGE_FAMILY = _package_family_name()
IS_PACKAGED = bool(PACKAGE_FAMILY)       # installed from the Microsoft Store


def package_family_name():
    return PACKAGE_FAMILY


NO_WINDOW = 0x08000000 if IS_WIN else 0


def _ps(script, env_extra=None, timeout=None):
    env = dict(os.environ)
    env.update(env_extra or {})
    return subprocess.run(
        ["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-Command",
         "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, timeout=timeout, creationflags=NO_WINDOW)


def open_path(path):
    path = str(path)
    if IS_WIN:
        os.startfile(path)  # noqa
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def reveal_file(path):
    if IS_WIN:
        subprocess.Popen(["explorer", "/select,", str(path)])
    else:
        open_path(Path(path).parent)


def pick_folder(initial):
    """Show the Windows folder picker. Returns the chosen path or None."""
    if not IS_WIN:
        return None
    script = r"""
Add-Type -AssemblyName System.Windows.Forms
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true; $owner.ShowInTaskbar = $false
$d = New-Object System.Windows.Forms.FolderBrowserDialog
$d.Description = 'Choose a folder for PhotoBridge Wifi'
$d.ShowNewFolderButton = $true
if ($env:PB_INIT -and (Test-Path -LiteralPath $env:PB_INIT)) { $d.SelectedPath = $env:PB_INIT }
if ($d.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }
"""
    r = _ps(script, {"PB_INIT": str(initial)})
    out = (r.stdout or "").strip()
    return out or None


# ---------------- pop-up window ----------------
def _browser():
    for c in (r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
              r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
              r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe",
              r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
              r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
              r"%LocalAppData%\Google\Chrome\Application\chrome.exe"):
        c = os.path.expandvars(c)
        if os.path.isfile(c):
            return c
    return shutil.which("msedge") or shutil.which("chrome")


def open_popup(url, width=440, height=560):
    """Open a small app-style window in the bottom-right corner of the screen, with a sound."""
    x = y = None
    if IS_WIN:
        try:
            import ctypes
            sw, sh = ctypes.windll.user32.GetSystemMetrics(0), ctypes.windll.user32.GetSystemMetrics(1)
            x, y = max(0, sw - width - 24), max(0, sh - height - 72)
        except Exception:
            pass
        try:
            import winsound
            winsound.MessageBeep(0x40)          # the normal Windows "information" sound
        except Exception:
            pass
    b = _browser()
    if not b:
        import webbrowser
        webbrowser.open(url)
        return
    args = [b, f"--app={url}", f"--window-size={width},{height}"]
    if x is not None:
        args.append(f"--window-position={x},{y}")
    try:
        subprocess.Popen(args)
    except OSError:
        pass


# ---------------- clipboard ----------------
def get_clipboard():
    if not IS_WIN:
        return ""
    try:
        r = _ps("Get-Clipboard -Raw", timeout=10)
        return (r.stdout or "").rstrip("\r\n")[:20000]
    except Exception:
        return ""


def set_clipboard(text):
    if not IS_WIN:
        return False
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command",
             "[Console]::InputEncoding=[Text.Encoding]::UTF8; $t=[Console]::In.ReadToEnd(); Set-Clipboard -Value $t"],
            input=text, capture_output=True, text=True, encoding="utf-8", timeout=10, creationflags=NO_WINDOW)
        return r.returncode == 0
    except Exception:
        return False


# ---------------- shortcuts ----------------
def _pythonw():
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def _startup_dir():
    return Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def startup_shortcut_path():
    return _startup_dir() / "PhotoBridge Wifi.lnk"


def legacy_startup_shortcut():
    """Shortcut made by versions before 3.0 (named PhotoBridge.lnk)."""
    return _startup_dir() / "PhotoBridge.lnk"


def make_shortcut(kind, icon_path=None):
    """kind = 'desktop' or 'startup'. Returns the path made."""
    if not IS_WIN:
        raise OSError("Only on Windows")
    app_py = str(Path(__file__).with_name("app.py").resolve())
    args = f'"{app_py}"' + (" --background" if kind == "startup" else "")
    exe, workdir = _pythonw(), str(Path(app_py).parent)
    if kind == "startup":
        try:
            legacy_startup_shortcut().unlink()
        except OSError:
            pass
    pfn = package_family_name()
    if pfn:
        # Store version: files in WindowsApps can't be started directly, so the shortcut asks
        # Windows to open the app by its id. "Background" is a hidden entry that starts quietly.
        exe = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe")
        args = f"shell:AppsFolder\\{pfn}!" + ("Background" if kind == "startup" else "App")
        workdir = str(Path.home())
    if kind == "startup":
        target_expr = "$env:PB_LNK"
        lnk = str(startup_shortcut_path())
    else:
        target_expr = "(Join-Path ([Environment]::GetFolderPath('Desktop')) 'PhotoBridge Wifi.lnk')"
        lnk = ""
    script = f"""
$p = {target_expr}
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($p)
$s.TargetPath = $env:PB_EXE
$s.Arguments = $env:PB_ARGS
$s.WorkingDirectory = $env:PB_DIR
if ($env:PB_ICON) {{ $s.IconLocation = $env:PB_ICON }}
$s.Description = 'PhotoBridge Wifi - iPhone and PC photo transfer'
$s.Save()
Write-Output $p
"""
    r = _ps(script, {"PB_LNK": lnk, "PB_EXE": exe, "PB_ARGS": args,
                     "PB_DIR": workdir, "PB_ICON": str(icon_path or "")})
    if r.returncode != 0:
        raise OSError((r.stderr or "Could not create shortcut").strip()[:300])
    return (r.stdout or "").strip()


def remove_startup_shortcut():
    for p in (startup_shortcut_path(), legacy_startup_shortcut()):
        try:
            p.unlink()
        except OSError:
            pass


# ---------------- USB import ----------------
# How it works:
# 1. Find the iPhone under "This PC" (Windows sees it as a camera/portable device).
# 2. List every photo/video in DCIM\*.
# 3. Skip files the PC already has (name + size), then copy each new file into a
#    hidden staging folder and wait until it is completely written.
# 4. Python then moves it into the "From iPhone" folder (month folders etc.).
# Every line PowerShell prints is also written to usb-log.txt for troubleshooting.
USB_SCRIPT = r"""
$ErrorActionPreference = 'Continue'
function Say($s) { [Console]::Out.WriteLine($s); [Console]::Out.Flush() }
try {
  $stage = $env:PB_STAGE
  $shell = New-Object -ComObject Shell.Application
  $phone = $null
  foreach ($i in $shell.Namespace(17).Items()) { if ($i.Name -match 'iPhone|iPad|Apple') { $phone = $i; break } }
  if (-not $phone) { Say 'ERR:NOPHONE'; exit }
  Say ('DEVICE:' + $phone.Name)
  # Find the photo folders. Older setups: Internal Storage\DCIM\100APPLE\...
  # Newer iOS/Windows: the month folders (e.g. 202210_a) sit directly in Internal Storage.
  $root = $null; $storageNames = @(); $layout = ''
  for ($try = 1; $try -le 5 -and -not $root; $try++) {
    $storageNames = @()
    foreach ($st in $phone.GetFolder.Items()) {
      $storageNames += [string]$st.Name
      if (-not $st.IsFolder) { continue }
      $kids = @(); $dc = $null
      foreach ($k in $st.GetFolder.Items()) {
        $kids += [string]$k.Name
        if (-not $dc -and ([string]$k.Name) -match '^DCIM$') { $dc = $k }
      }
      Say ('INFO:try ' + $try + ' | "' + $st.Name + '" contains ' + $kids.Count + ' items: ' + (($kids | Select-Object -First 10) -join ', '))
      if ($dc) { $root = $dc; $layout = 'DCIM'; break }
      if ($kids.Count -gt 0) { $root = $st; $layout = 'month folders in ' + $st.Name; break }
    }
    if (-not $root) { Start-Sleep -Seconds 2 }
  }
  if ($storageNames.Count -eq 0) { Say 'ERR:NOSTORAGE'; exit }
  if (-not $root) { Say 'ERR:LOCKED'; exit }
  Say ('INFO:reading photos from ' + $layout)

  $known = New-Object 'System.Collections.Generic.HashSet[string]'
  if ($env:PB_INDEX -and (Test-Path -LiteralPath $env:PB_INDEX)) {
    foreach ($l in [IO.File]::ReadAllLines($env:PB_INDEX)) { [void]$known.Add($l.ToLower()) }
  }

  $stageNs = $shell.Namespace($stage)
  if (-not $stageNs) { Say 'ERR:STAGE'; exit }

  function Copy-One($it) {
    # Real file name WITH extension (Explorer often hides extensions in $it.Name)
    $name = $null; $size = $null
    try { $name = [string]$it.ExtendedProperty('System.FileName') } catch {}
    if (-not $name -or $name -notmatch '\.') {
      try { $pd = [string]$it.ExtendedProperty('System.ItemPathDisplay'); if ($pd) { $name = Split-Path $pd -Leaf } } catch {}
    }
    if (-not $name) { $name = [string]$it.Name }
    if ($name -match '\.aae$') { Say ('SKIP:' + $name); return }   # edit-settings files, not photos
    try { $size = [string]$it.ExtendedProperty('System.Size') } catch {}
    if ($name -match '\.') {
      if ($size -and $known.Contains(($name + '|' + $size).ToLower())) { Say ('SKIP:' + $name); return }
      if (-not $size -and $known.Contains($name.ToLower())) { Say ('SKIP:' + $name); return }
    }
    $before = @{}
    Get-ChildItem -LiteralPath $stage -File -Force -ErrorAction SilentlyContinue | ForEach-Object { $before[$_.Name] = 1 }
    try { $stageNs.CopyHere($it, 4 + 16 + 512 + 1024) } catch { $script:folderFails++; Say ('FAIL:' + $name + '|' + $_.Exception.Message); return }
    # Wait for the new file to appear and finish writing (big videos keep growing)
    $file = $null; $idle = 0; $last = -1; $stable = 0
    while ($true) {
      Start-Sleep -Milliseconds 250; $idle += 250
      if (-not $file) {
        $new = Get-ChildItem -LiteralPath $stage -File -Force -ErrorAction SilentlyContinue |
               Where-Object { -not $before.ContainsKey($_.Name) -and $_.Extension -ne '.tmp' } | Select-Object -First 1
        if ($new) { $file = $new.FullName; $idle = 0 } elseif ($idle -gt 90000) { break }
        continue
      }
      $len = -1
      try { $len = (Get-Item -LiteralPath $file -Force -ErrorAction Stop).Length } catch {}
      if ($len -gt 0 -and $len -eq $last) {
        $stable++
        if ($stable -ge 2) { try { $fs = [IO.File]::Open($file, 'Open', 'Read', 'None'); $fs.Close(); break } catch {} }
      } elseif ($len -ne $last) { $stable = 0; $idle = 0 }
      $last = $len
      if ($idle -gt 120000) { break }
    }
    if ($file -and (Test-Path -LiteralPath $file)) { Say ('FILE:' + $file) }
    else { $script:folderFails++; Say ('FAIL:' + $name + '|did not finish copying') }
  }

  # Folders already fully copied last time, with how many items they had (folder|count).
  $done = @{}
  if (-not $env:PB_FULL -and $env:PB_STATE -and (Test-Path -LiteralPath $env:PB_STATE)) {
    foreach ($l in [IO.File]::ReadAllLines($env:PB_STATE)) { $p = $l.LastIndexOf('|'); if ($p -gt 0) { $done[$l.Substring(0, $p)] = $l.Substring($p + 1) } }
  }

  # Copy one folder and everything inside it (sub-folders too, any depth)
  function Copy-Folder($fold, $rel, $depth) {
    $kids = @($fold.GetFolder.Items())
    $sub = @(); $files = @()
    foreach ($k in $kids) { if ($k.IsFolder) { $sub += $k } else { $files += $k } }
    $key = $rel.ToLower()
    if ($done.ContainsKey($key) -and $done[$key] -eq [string]$kids.Count -and $sub.Count -eq 0) {
      Say ('FOLDERSKIP:' + $rel + '|' + $files.Count); return
    }
    Say ('FOLDER:' + $rel + '|' + $files.Count)
    $script:folderFails = 0
    foreach ($it in $files) { Copy-One $it }
    $fails = $script:folderFails
    # newest sub-folders first
    foreach ($s2 in ($sub | Sort-Object { [string]$_.Name } -Descending)) {
      if ($depth -lt 5) { Copy-Folder $s2 ($rel + '/' + [string]$s2.Name) ($depth + 1) }
    }
    Say ('FOLDERDONE:' + $rel + '|' + $kids.Count + '|' + $fails)
  }

  # Newest folders first (names like 202612_a or 105APPLE sort by date), so new photos arrive quickly
  $top = @(); $loose = @()
  foreach ($k in $root.GetFolder.Items()) { if ($k.IsFolder) { $top += $k } else { $loose += $k } }
  Say ('INFO:' + $top.Count + ' folders to read, newest first')
  if ($loose.Count -gt 0) { Say ('FOLDER:(top)|' + $loose.Count); foreach ($it in $loose) { Copy-One $it } }
  foreach ($f in ($top | Sort-Object { [string]$_.Name } -Descending)) { Copy-Folder $f ([string]$f.Name) 1 }
  Say 'DONE'
} catch {
  Say ('ERR:' + $_.Exception.Message)
}
"""

DETECT_SCRIPT = r"""
$s = New-Object -ComObject Shell.Application
foreach ($i in $s.Namespace(17).Items()) {
  if ($i.Name -match 'iPhone|iPad|Apple') {
    $n = 0
    try { foreach ($x in $i.GetFolder.Items()) { $n++ } } catch {}
    Write-Output ("YES:" + $n); exit
  }
}
Write-Output 'NO'
"""

USB_ERRORS = {
    "NOPHONE": "No iPhone found. Connect it with a cable, unlock it and tap 'Trust This Computer'.",
    "LOCKED": "iPhone found, but it is not sharing its photos with this PC yet. Unlock the iPhone and tap 'Trust'. No Trust pop-up? Install 'Apple Devices' from the Microsoft Store, then on the iPhone go to Settings > General > Transfer or Reset iPhone > Reset > Reset Location & Privacy, and plug in again.",
    "NOSTORAGE": "iPhone found, but Windows can't open it. Unplug it, unlock it, plug it in again and tap 'Trust'.",
    "STAGE": "Could not open the temporary folder inside your 'From iPhone' folder.",
}


def detect_iphone():
    """Returns None (no iPhone), 'locked' (connected but not unlocked/trusted) or 'ready'."""
    if not IS_WIN:
        return None
    try:
        r = _ps(DETECT_SCRIPT, timeout=20)
    except Exception:
        return None
    out = (r.stdout or "").strip()
    if not out.startswith("YES"):
        return None
    try:
        return "ready" if int(out.split(":", 1)[1]) > 0 else "locked"
    except ValueError:
        return "locked"


class UsbImporter:
    def __init__(self, log_dir=None):
        self.lock = threading.Lock()
        self.status = {"running": False, "total": 0, "done": 0, "copied": 0, "skipped": 0,
                       "failed": 0, "current": "", "error": "", "finished": False,
                       "device": "", "cable": None, "auto": False}
        self.proc = None
        self.log_path = Path(log_dir or ".") / "usb-log.txt"
        self.state_path = Path(log_dir or ".") / "usb-folders.json"
        self._stop = False
        self.ended_at = 0

    def _log(self, line):
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line.rstrip() + "\n")
        except OSError:
            pass

    def _load_state(self):
        try:
            import json
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_state(self, state):
        try:
            import json
            self.state_path.write_text(json.dumps(state), encoding="utf-8")
        except OSError:
            pass

    def forget_folders(self):
        """Next import checks every folder again (used by the manual 'Import all' button)."""
        self._save_state({})

    def start(self, dest, index_lines, on_file, auto=False, full=False):
        with self.lock:
            if self.status["running"]:
                return False
            cable = self.status.get("cable")
            self.status = {"running": True, "total": 0, "done": 0, "copied": 0, "skipped": 0,
                           "failed": 0, "current": "Looking for your iPhone…", "error": "",
                           "finished": False, "device": "", "cable": cable, "auto": auto}
            self._stop = False
        threading.Thread(target=self._run, args=(Path(dest), index_lines, on_file, full), daemon=True).start()
        return True

    def stop(self):
        self._stop = True
        if self.proc and self.proc.poll() is None:
            self.proc.kill()

    def _run(self, dest, index_lines, on_file, full=False):
        st = self.status
        if not IS_WIN:
            st.update(running=False, error="Cable import works only on Windows.", finished=True, current="")
            return
        stage = dest / ".photobridge-import"
        try:
            dest.mkdir(parents=True, exist_ok=True)
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)
            stage.mkdir(parents=True, exist_ok=True)
            index_file = stage.parent / ".photobridge-index.txt"
            index_file.write_text("\n".join(index_lines), encoding="utf-8")
            folder_state = {} if full else self._load_state()
            state_file = stage.parent / ".photobridge-folders.txt"
            state_file.write_text("\n".join(f"{k}|{v}" for k, v in folder_state.items()), encoding="utf-8")
        except OSError as e:
            st.update(running=False, error=f"Could not prepare the folder: {e}", finished=True, current="")
            return
        self._log(f"--- import started into {dest}  (PhotoBridge Wifi cable import v2.4)")
        env = dict(os.environ, PB_STAGE=str(stage), PB_INDEX=str(index_file), PB_STATE=str(state_file))
        if full:
            env["PB_FULL"] = "1"
        self._log("mode: " + ("full check of every folder" if full else "quick (skips folders already copied)"))
        try:
            self.proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-Command",
                 "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + USB_SCRIPT],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                errors="replace", env=env, creationflags=NO_WINDOW)
            for line in self.proc.stdout:
                line = line.strip()
                if not line:
                    continue
                self._log(line)
                kind, _, val = line.partition(":")
                if kind == "ERR":
                    st["error"] = USB_ERRORS.get(val, "Cable import stopped: " + val)
                elif kind == "INFO":
                    pass  # diagnostics: already written to the log
                elif kind == "DEVICE":
                    st["device"] = val
                elif kind == "TOTAL":
                    st["total"] = int(val or 0)
                elif kind == "FOLDER":
                    rel, _, cnt = val.rpartition("|")
                    try:
                        st["total"] += int(cnt)
                    except ValueError:
                        pass
                    st["current"] = f"Reading folder {rel}"
                elif kind == "FOLDERSKIP":
                    rel, _, cnt = val.rpartition("|")
                    try:
                        n = int(cnt)
                        st["total"] += n
                        st["done"] += n
                        st["skipped"] += n
                    except ValueError:
                        pass
                    st["current"] = f"Folder {rel}: already copied"
                elif kind == "FOLDERDONE":
                    parts = val.rsplit("|", 2)
                    if len(parts) == 3 and parts[2] == "0":
                        folder_state[parts[0].lower()] = parts[1]
                elif kind == "SKIP":
                    st["done"] += 1
                    st["skipped"] += 1
                    st["current"] = val
                elif kind == "FAIL":
                    st["done"] += 1
                    st["failed"] += 1
                    st["current"] = val.split("|")[0]
                elif kind == "FILE":
                    st["done"] += 1
                    p = Path(val)
                    st["current"] = p.name
                    try:
                        result = on_file(p)
                    except Exception as e:  # never let one file stop the import
                        self._log(f"move failed for {p.name}: {e}")
                        result = "failed"
                    if result == "skipped":
                        st["skipped"] += 1
                    elif result == "failed":
                        st["failed"] += 1
                    else:
                        st["copied"] += 1
            self.proc.wait()
            err = (self.proc.stderr.read() or "").strip()
            if err:
                self._log("stderr: " + err[:2000])
            if not st["error"] and not self._stop and st["total"] == 0 and self.proc.returncode not in (0, None):
                st["error"] = "Cable import failed. Details are in usb-log.txt."
        except FileNotFoundError:
            st["error"] = "PowerShell was not found on this PC."
        except Exception as e:  # pragma: no cover
            st["error"] = f"Cable import failed: {e}"
            self._log("python error: " + repr(e))
        finally:
            shutil.rmtree(stage, ignore_errors=True)
            for f in (index_file, state_file):
                try:
                    f.unlink()
                except (OSError, NameError):
                    pass
            try:
                self._save_state(folder_state)
            except NameError:
                pass
            self.ended_at = time.time()
            if self._stop and not st["error"]:
                st["error"] = ""
                st["current"] = "Stopped"
            self._log(f"--- finished: {st['copied']} new, {st['skipped']} skipped, {st['failed']} failed, error={st['error']!r}")
            st["running"] = False
            st["finished"] = True
            if not self._stop:
                st["current"] = ""


class UsbWatcher:
    """Checks every few seconds whether an iPhone is plugged in, and starts the import by itself."""

    def __init__(self, importer, start_import, enabled):
        self.importer = importer
        self.start_import = start_import   # function(auto=True)
        self.enabled = enabled             # function() -> bool
        self._handled = False              # already imported for this plug-in
        self._last_try = 0
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            time.sleep(5)
            if not IS_WIN:
                continue
            try:
                self._tick()
            except Exception:
                pass

    def _tick(self):
        st = self.importer.status
        if st.get("running"):
            return
        state = detect_iphone()
        st["cable"] = state
        if state is None:
            self._handled = False          # unplugged: next plug-in imports again
            return
        if self._handled and st.get("finished") and st.get("error") in (USB_ERRORS["LOCKED"], USB_ERRORS["NOSTORAGE"]) \
                and time.time() - self._last_try > 30:
            self._handled = False          # phone was locked last time: try again
        if (self._handled and st.get("finished") and not st.get("error")
                and time.time() - self.importer.ended_at > 180):
            self._handled = False          # still connected: look for new photos every 3 minutes
        if not self.enabled() or self._handled:
            return
        if state == "ready" and time.time() - self._last_try > 15:
            self._last_try = time.time()
            self.start_import()
            # if it failed because the phone was locked, try again on the next round
            self._handled = True

    def retry_needed(self):
        self._handled = False
