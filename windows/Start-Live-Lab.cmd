@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
set "PYTHONNOUSERSITE=1"
set "OMP_THREAD_LIMIT=1"
if not exist ".glide-venv\Scripts\python.exe" goto setup
if not exist ".glide-plan\Scripts\python.exe" goto setup
if not exist "language\qwen.gguf" goto setup
".glide-venv\Scripts\python.exe" -B -m live.panel --planner-python ".glide-plan\Scripts\python.exe" --model language\qwen.gguf --tessdata tessdata --edge
if errorlevel 1 pause
exit /b
:setup
echo Complete Setup-Language.cmd before opening the live lab.
pause
exit /b 1
