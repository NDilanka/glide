@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
set "OMP_THREAD_LIMIT=1"
".glide-venv\Scripts\python.exe" sim\panel.py --edge --warm-ocr tessdata
if errorlevel 1 (
  echo The desktop panel could not open. Check Python, Tk and the local test environment.
  pause
  exit /b 1
)
exit /b 0
