@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
if not exist ".glide-venv\Scripts\python.exe" (
  echo Run windows\Setup-Language.cmd first.
  exit /b 1
)
".glide-venv\Scripts\python.exe" -I -B voice\setup.py %*
exit /b %errorlevel%
