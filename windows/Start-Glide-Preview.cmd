@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
set "PYTHONNOUSERSITE=1"
set "OMP_THREAD_LIMIT=1"
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "PYLAUNCHER_ALLOW_INSTALL="
if not exist ".speech\Scripts\python.exe" goto standard
".speech\Scripts\python.exe" -B -c "import tkinter, tesserocr, PIL.ImageTk, playwright.sync_api, vosk, sounddevice" >nul 2>&1
if errorlevel 1 goto standard
".speech\Scripts\python.exe" -B glide_launcher.py %*
goto result
:standard
if not exist ".glide-venv\Scripts\python.exe" goto system
".glide-venv\Scripts\python.exe" -B glide_launcher.py %*
goto result
:system
py -3.14 -B glide_launcher.py %*
:result
if not errorlevel 1 exit /b 0
echo Glide could not start. Run windows\Setup-Language.cmd to prepare the local installation.
pause
exit /b 1
