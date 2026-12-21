@echo off
cd /d "%~dp0\..\.."
start "" ".venv\Scripts\pythonw.exe" "plugins\setup_probe\viewer.py"
