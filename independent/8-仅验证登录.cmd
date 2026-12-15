@echo off
setlocal
chcp 65001 >nul
echo 正在启动登录验证，只运行到游戏主菜单。
cd /d "%~dp0"
"%~dp0runtime\python\Scripts\python.exe" -B -E -s -X utf8 "%~dp0app\runner.py" login-check
set "login_result=%errorlevel%"
if not "%login_result%"=="0" (
    echo 验证未完成，请查看上面的原因。
    pause
) else (
    timeout /t 5 /nobreak >nul
)
exit /b %login_result%
