@echo off
rem Rebuilds the app into dist\FXEditor. Double-click to run.
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" (
  echo The Python environment is missing. README.md says how to make it.
  if not "%~1"=="nopause" pause
  exit /b 1
)
".venv\Scripts\python.exe" scripts\internal\build.py
set RESULT=%errorlevel%
echo.
if not "%~1"=="nopause" pause
exit /b %RESULT%
