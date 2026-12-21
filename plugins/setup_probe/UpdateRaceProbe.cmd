@echo off
setlocal
cd /d "%~dp0\..\.."
if not exist "build\probe-race\RiceSetupProbe.dll" (
  call plugins\setup_probe\build.cmd race || exit /b 1
)
".venv\Scripts\python.exe" -c "import ctypes, pathlib; from gm.gamesetup import setup_probe; print(setup_probe(lambda text, flags: ctypes.windll.user32.MessageBoxW(None, text, 'Rice Setup Probe', flags), pathlib.Path('build/probe-race'), False))"
pause
