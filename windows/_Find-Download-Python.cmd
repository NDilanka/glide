@echo off
rem Called by the download launchers from the Glide folder inside setlocal.
rem A successful py fallback leaves RUNTIME empty.
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "PYLAUNCHER_ALLOW_INSTALL="
set "PYLAUNCHER_ALWAYS_INSTALL="
set "PROBE=import sys; from playwright.sync_api import BrowserContext; sys.exit(sys.version_info < (3, 10) or not hasattr(BrowserContext, 'route_web_socket'))"
if defined GLIDE_DOWNLOAD_REQUIRE_TK set "PROBE=from tkinter import Tcl; Tcl(); %PROBE%"
set "RUNTIME="

if defined VIRTUAL_ENV (
  set "CANDIDATE=%VIRTUAL_ENV%\Scripts\python.exe"
  call :probe
)
for %%P in (".glide-venv\Scripts\python.exe" ".speech\Scripts\python.exe") do (
  set "CANDIDATE=%%~P"
  call :probe
)
if defined RUNTIME exit /b 0

for /f "delims=" %%P in ('where.exe python.exe 2^>nul') do (
  set "CANDIDATE=%%P"
  call :probe
)
if defined RUNTIME exit /b 0

py -3 -B -c "%PROBE%" >nul 2>&1
if errorlevel 0 if not errorlevel 1 exit /b 0
exit /b 1

:probe
if defined RUNTIME exit /b 0
if not exist "%CANDIDATE%" exit /b 0
rem Ignore Windows Store app execution aliases from PATH.
if /i not "%CANDIDATE:\WindowsApps\=%"=="%CANDIDATE%" exit /b 0
"%CANDIDATE%" -B -c "%PROBE%" >nul 2>&1
if errorlevel 0 if not errorlevel 1 set "RUNTIME=%CANDIDATE%"
exit /b 0
