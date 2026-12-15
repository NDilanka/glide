@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "PYLAUNCHER_ALLOW_INSTALL="
py -3.14 -I -B -c "import sys; assert sys.version_info[:2] == (3,14)" >nul 2>&1
if errorlevel 1 (
  echo Setup needs Windows x64 Python 3.14 with the Python launcher and Tk installed.
  exit /b 1
)
py -3.14 -I -B windows\setup_language.py %*
exit /b %errorlevel%
