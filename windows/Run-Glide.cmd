@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
echo Glide CPU test for Windows 11 x64. Uses a temporary Microsoft Edge profile.
echo Only the selected offline fixture can receive clicks.
echo First run downloads pinned Python packages from PyPI into this folder.
if not exist ".glide-venv\Scripts\python.exe" (
  py -3.14 -m venv .glide-venv
  if errorlevel 1 goto failed
)
".glide-venv\Scripts\python.exe" -m pip --disable-pip-version-check install --only-binary=:all: --require-hashes -r windows\requirements.txt
if errorlevel 1 goto failed
if /i "%~1"=="desktop" goto desktop
set "RESULT=glide-results-%RANDOM%-%RANDOM%.json"
".glide-venv\Scripts\python.exe" browser\run.py --headed --edge --warm-ocr tessdata --count 4 --execute --output "%RESULT%"
if errorlevel 1 goto failed

echo Report saved to %RESULT%.
pause
exit /b 0
:desktop
call "%~dp0Open-Glide.cmd"
exit /b %errorlevel%
:failed
echo Glide could not verify every trial. Keep any report and share the error message.
pause
exit /b 1
