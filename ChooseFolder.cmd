@echo off
chcp 65001 >nul
cd /d "%~dp0"
"%~dp0SnipGallery.exe" --choose-folder
pause
