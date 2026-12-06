@echo off
chcp 65001 >nul
cd /d "%~dp0"
set SPLIT_BILL_PORT=8766
title 众人拾柴-服务
:loop
echo [%date% %time%] 启动 server.py ...
python server.py
echo [%date% %time%] 服务退出，3 秒后重启...
timeout /t 3 /nobreak >nul
goto loop
