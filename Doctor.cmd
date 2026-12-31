@echo off
setlocal
cd /d "%~dp0"
python -B scripts\launch.py doctor --game %*
pause
