@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0.." || goto incomplete
if not exist "sim\downloads\driver.py" goto incomplete
if not exist "sim\downloads\source.py" goto incomplete
if not exist "sim\downloads\desk.html" goto incomplete
if not exist "sim\downloads\desk.js" goto incomplete
if not exist "windows\_Find-Download-Python.cmd" goto incomplete

set "GLIDE_DOWNLOAD_REQUIRE_TK=1"
call "windows\_Find-Download-Python.cmd" || goto prerequisites
if defined RUNTIME goto local_python

py -3 -B -m sim.downloads.driver --choose-files --edge
goto result

:local_python
"%RUNTIME%" -B -m sim.downloads.driver --choose-files --edge

:result
if errorlevel 0 if not errorlevel 1 exit /b 0
echo The local file chooser could not open. Check that Microsoft Edge is installed and opens normally.
echo If Edge opens, review the error above and confirm that Glide was fully extracted.
goto failed

:incomplete
echo Extract a complete Glide package, then run this file from its windows folder.
goto failed

:prerequisites
echo The local file chooser needs Python 3.10 or newer with Tk and a current Playwright package.
echo Activate an existing environment with both Tk and Playwright or put its Python on PATH, then try again.
echo The chooser also needs Microsoft Edge.
:failed
pause
exit /b 1
