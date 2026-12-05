@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0open-dispatch-assistant.ps1"
if errorlevel 1 pause
