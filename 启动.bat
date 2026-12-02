@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动 h3-webui ...
start "" http://127.0.0.1:18751
python server.py
pause
