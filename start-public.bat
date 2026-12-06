@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ========================================
echo   众人拾柴 · 公网隧道
echo   请先运行 start.bat 保持本机服务开启
echo ========================================
echo.
echo [1/2] 尝试 Cloudflare...
where cloudflared >nul 2>&1
if errorlevel 1 (
  winget install --id Cloudflare.cloudflared -e --accept-source-agreements --accept-package-agreements
)
cloudflared tunnel --url http://127.0.0.1:8766
if errorlevel 1 (
  echo.
  echo Cloudflare 失败，改用 localtunnel...
  npx --yes localtunnel --port 8766
)
pause
