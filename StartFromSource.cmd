@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist "%~dp0runtime\python.exe" (
  "%~dp0runtime\python.exe" "%~dp0app\main.py" %*
) else (
  py -3 "%~dp0app\main.py" %*
)
pause
