@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0.." || goto incomplete
if not exist "eval\check_review_host.py" goto incomplete
if not exist "windows\_Find-Download-Python.cmd" goto incomplete

set "GLIDE_DOWNLOAD_REQUIRE_TK="
call "windows\_Find-Download-Python.cmd" || goto prerequisites
echo Running offline file checks with generated samples. This can take a few minutes.
if defined RUNTIME goto local_python

py -3 -B -S eval\check_review_host.py --group files --edge
goto result

:local_python
"%RUNTIME%" -B -S eval\check_review_host.py --group files --edge

:result
if errorlevel 0 if not errorlevel 1 goto verified
echo.
echo The generated file checks did not all pass. See the report above for the failing checks.
echo Make sure Microsoft Edge opens normally and the Glide package was fully extracted.
goto failed

:verified
echo.
echo Verified all 6 generated file checks.
pause
exit /b 0

:incomplete
echo Extract a complete Glide package, then run this file from its windows folder.
goto failed

:prerequisites
echo Local file checks need an existing Python 3.10 or newer with a current Playwright package.
echo Activate an environment that has Playwright or put its Python on PATH, then try again.
echo The checks also need Microsoft Edge.
:failed
pause
exit /b 1
