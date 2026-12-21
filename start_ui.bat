@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Starting Filtered F-Droid Admin UI...
python admin_ui\server.py
pause
