@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
start "" "%~dp0runtime\python\Scripts\pythonw.exe" -E -s -X utf8 "%~dp0app\runner.py" open-diagnostics
