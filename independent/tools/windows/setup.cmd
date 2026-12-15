@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PY=runtime\python\Scripts\python.exe"
if exist "%PY%" goto install
py -3.14 -I -c "import sys,tkinter,struct;sys.exit(sys.version_info[:2]!=(3,14) or struct.calcsize('P')!=8)" >nul 2>&1
if not errorlevel 1 (
    py -3.14 -I -m venv runtime\python
    if errorlevel 1 goto fail
    goto install
)
python -I -c "import sys,tkinter,struct;sys.exit(sys.version_info[:2]!=(3,14) or struct.calcsize('P')!=8)" >nul 2>&1
if errorlevel 1 (
    echo 请先安装 Python 3.14 x64，保留 Tcl/Tk 和 pip 组件，再重新运行。
    goto fail
)
python -I -m venv runtime\python
if errorlevel 1 goto fail
:install
"%PY%" -I -m pip install --disable-pip-version-check -r app\requirements.txt
if errorlevel 1 goto fail
"%PY%" -I -B -X utf8 app\first_run.py
if errorlevel 1 goto fail
echo 安装完成。首次启动前请核对 config 中的游戏路径、任务和账号设置。
if /i not "%~1"=="--quiet" pause
exit /b 0
:fail
echo 安装未完成。请检查网络和 Python 版本。
if /i not "%~1"=="--quiet" pause
exit /b 1
