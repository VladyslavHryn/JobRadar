@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul && (python cli.py serve) || (py -3 cli.py serve)
if errorlevel 1 pause
