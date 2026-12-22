@echo off
rem Puts an FX Editor shortcut on the desktop.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0internal\create_shortcut.ps1"
echo.
pause
