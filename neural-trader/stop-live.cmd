@echo off
cd /d "%~dp0"
if not exist "runs\bigone-live" mkdir "runs\bigone-live"
type nul > "runs\bigone-live\STOP"
echo Stop requested. Existing holdings are retained. Pending orders require reconciliation.
pause
