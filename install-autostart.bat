@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 将把「众人拾柴」注册为开机登录后自动启动（当前 Windows 用户）。
echo 路径: %~dp0run-forever.bat
echo.
set TASK=众人拾柴常驻
schtasks /Delete /TN "%TASK%" /F >nul 2>&1
schtasks /Create /TN "%TASK%" /TR "\"%~dp0run-forever.bat\"" /SC ONLOGON /RL LIMITED
if errorlevel 1 (
  echo 创建失败。可右键「以管理员身份运行」本脚本再试。
  pause
  exit /b 1
)
echo 已创建计划任务: %TASK%
echo 下次登录 Windows 会自动拉起服务+公网隧道。
echo 取消自启可运行: schtasks /Delete /TN "%TASK%" /F
pause
