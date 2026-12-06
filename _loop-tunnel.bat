@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 众人拾柴-公网
set PATH=%PATH%;%LOCALAPPDATA%\cloudflared
:loop
echo [%date% %time%] 尝试 Cloudflare 隧道...
where cloudflared >nul 2>&1
if not errorlevel 1 (
  cloudflared tunnel --url http://127.0.0.1:8766
)
echo [%date% %time%] Cloudflare 不可用，改用 localtunnel...
npx --yes localtunnel --port 8766 --subdomain zhongrenshichai
if errorlevel 1 (
  npx --yes localtunnel --port 8766
)
echo [%date% %time%] 隧道断开，5 秒后重连...
timeout /t 5 /nobreak >nul
goto loop
