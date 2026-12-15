@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title GFL - advance - Live
"%~dp0runtime\python\Scripts\python.exe" -u -B -E -s -X utf8 "%~dp0app\runner.py" start-advance
if errorlevel 1 (
    timeout /t 15 >nul
    exit /b 1
)
exit /b %errorlevel%
