@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 众人拾柴 · 常驻运行
set SPLIT_BILL_PORT=8766
set PATH=%PATH%;%LOCALAPPDATA%\cloudflared

echo ========================================
echo   众人拾柴常驻模式
echo   - 本机服务 :8766
echo   - 公网隧道 自动拉起（崩溃会重启）
echo   关闭本窗口即停止
echo ========================================

start "众人拾柴-服务" /min cmd /c "%~dp0_loop-server.bat"
timeout /t 3 /nobreak >nul
start "众人拾柴-公网" /min cmd /c "%~dp0_loop-tunnel.bat"

echo 已在后台启动服务与隧道窗口。
echo 请看「众人拾柴-公网」窗口里的 https 链接。
echo.
pause
