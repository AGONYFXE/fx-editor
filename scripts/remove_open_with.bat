@echo off
rem Undoes add_open_with.bat.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0internal\open_with.ps1" -Remove
echo.
pause
