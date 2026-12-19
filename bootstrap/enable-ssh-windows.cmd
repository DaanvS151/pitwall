@echo off
rem Pitwall bootstrap launcher: double-click to run enable-ssh-windows.ps1 as Administrator.
rem Keep this file in the same folder as enable-ssh-windows.ps1.
net session >nul 2>&1 || (powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs" & exit /b)
powershell -NoProfile -ExecutionPolicy Bypass -NoExit -File "%~dp0enable-ssh-windows.ps1"
