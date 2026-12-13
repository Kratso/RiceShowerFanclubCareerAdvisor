@echo off
cd /d "%~dp0"
echo Open http://127.0.0.1:18766/overlay-preview to test the overlay.
echo Leave this window open while previewing. Press Ctrl+C to stop.
".venv\Scripts\python.exe" -m gm.serve --source json examples\turn_classic_june.json --targets build\preview-targets.json --port 18766
if errorlevel 1 pause
