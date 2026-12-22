@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo The Python environment is missing. See PROGRESS.md, section Python.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m app.main %1
