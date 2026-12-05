@echo off
setlocal
cd /d "%~dp0"
if "%1"=="" (powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0_launch.ps1" -Service asstsuite -Browser) ELSE (powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0_launch.ps1" -Service asstsuite -Browser -Folder "%1")
echo.
echo The servers keep running after this window closes. Press a key to close it.
pause >nul

