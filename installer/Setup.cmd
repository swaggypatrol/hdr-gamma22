@echo off
chcp 65001 >nul
rem HDR Gamma 2.2 - double-click to install or upgrade. Asks for administrator rights.
cd /d "%~dp0"
if not exist "%~dp0app\installer\setup.ps1" (
  echo Please extract the whole zip first, then run Setup.cmd again.
  echo 请先把整个压缩包解压出来，再双击 Setup.cmd。
  pause
  exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0app\installer\setup.ps1"
