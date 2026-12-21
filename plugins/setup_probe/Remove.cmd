@echo off
cd /d "%~dp0\..\.."
".venv\Scripts\python.exe" plugins\setup_probe\install.py "F:\Steam\steamapps\common\UmamusumePrettyDerby" --remove
pause
