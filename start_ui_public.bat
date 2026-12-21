@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Starting Filtered F-Droid Admin UI + Cloudflare Tunnel...
start "Admin UI Server" /min python admin_ui\server.py --no-browser
timeout /t 2 /nobreak >nul
cloudflared tunnel --protocol http2 --url http://127.0.0.1:8765
pause
