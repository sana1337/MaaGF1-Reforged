@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
"%~dp0runtime\python\Scripts\python.exe" -E -s -X utf8 "%~dp0app\runner.py" check
exit /b %errorlevel%
