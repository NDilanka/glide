@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
if not exist ".glide-venv\Scripts\python.exe" goto setup
if not exist ".glide-plan\Scripts\python.exe" goto setup
if not exist "language\qwen.gguf" goto setup
if not exist "target\release\examples\browser_loop.exe" goto setup
if not exist "tessdata\eng.traineddata" goto setup
set "OMP_THREAD_LIMIT=1"
set "PYTHONNOUSERSITE=1"
".glide-venv\Scripts\python.exe" -B language\panel.py --planner-python ".glide-plan\Scripts\python.exe" --model language\qwen.gguf --warm-ocr tessdata --edge --output-dir Results
if not errorlevel 1 exit /b 0
echo The Glide language panel could not open. Run windows\Setup-Language.cmd --check-only for setup diagnostics.
pause
exit /b 1
:setup
echo Setup is incomplete. Run windows\Setup-Language.cmd first.
pause
exit /b 1
