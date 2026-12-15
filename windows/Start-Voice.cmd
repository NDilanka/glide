@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
set "PYTHONNOUSERSITE=1"
set "OMP_THREAD_LIMIT=1"
set "VERIFY="
if exist "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01\tokens.txt" set "VERIFY=--spotter-model sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
if not exist ".glide-venv\Scripts\python.exe" goto setup
if not exist ".glide-plan\Scripts\python.exe" goto setup
if not exist "language\qwen.gguf" goto setup
if not exist "vosk-model-small-en-us-0.15\am\final.mdl" goto setup
".glide-venv\Scripts\python.exe" -B language\panel.py --planner-python ".glide-plan\Scripts\python.exe" --model language\qwen.gguf --warm-ocr tessdata --edge --output-dir Results --speech-model vosk-model-small-en-us-0.15 --vocabulary catalog %VERIFY%
if errorlevel 1 pause
exit /b
:setup
echo Run Setup-Language.cmd and follow voice\README.md first.
pause
exit /b 1
