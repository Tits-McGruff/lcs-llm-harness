@echo off
setlocal
cd /d "%~dp0"
python -B scripts\launch.py serve --open %*
if errorlevel 1 pause
