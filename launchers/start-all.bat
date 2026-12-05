@echo off
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0_launch.ps1" -All -Browser %*
echo.
echo The servers keep running after this window closes. Press a key to close it.
pause >nul

