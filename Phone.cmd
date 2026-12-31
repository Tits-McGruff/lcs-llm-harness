@echo off
setlocal
cd /d "%~dp0"
echo LAN mode shares control of the game and its history over HTTP.
echo Use this on a trusted private network. Ctrl+C closes the listener.
python -B scripts\launch.py serve --open --lan %*
if errorlevel 1 pause
