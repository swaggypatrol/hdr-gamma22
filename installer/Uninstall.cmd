@echo off
rem HDR Gamma 2.2 - uninstall. Asks for administrator rights.
cd /d "%TEMP%"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer\uninstall-app.ps1" & exit /b
