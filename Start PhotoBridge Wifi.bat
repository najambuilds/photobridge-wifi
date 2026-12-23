@echo off
title PhotoBridge Wifi
cd /d "%~dp0"

set PY=
where py >nul 2>nul && set PY=py
if not defined PY (where python >nul 2>nul && set PY=python)
if not defined PY (
  echo.
  echo  Python is not installed.
  echo  1. Go to https://www.python.org/downloads/ and install Python.
  echo  2. On the first install screen, TICK "Add python.exe to PATH".
  echo  3. Then double-click this file again.
  echo.
  pause
  exit /b
)

echo Getting PhotoBridge Wifi ready (first time takes a minute)...
%PY% -m pip install --disable-pip-version-check --prefer-binary --timeout 30 --retries 2 segno
%PY% -m pip install --disable-pip-version-check --only-binary=:all: --timeout 30 --retries 2 Pillow || echo Pillow skipped - app still works.
%PY% -m pip install --disable-pip-version-check --only-binary=:all: --timeout 30 --retries 2 pillow-heif || echo HEIC support skipped - app still works.
start "" %PY%w src\app.py
