@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动众人拾柴（本机服务）...
set SPLIT_BILL_PORT=8766
python server.py
pause
