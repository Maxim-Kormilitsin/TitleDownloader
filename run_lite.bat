@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" lite.py
) else (
    .venv\Scripts\python.exe lite.py
)
