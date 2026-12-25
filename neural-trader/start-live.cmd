@echo off
chcp 65001 >nul
cd /d "%~dp0"
".venv\Scripts\python.exe" -u trade_runner.py --live
pause
