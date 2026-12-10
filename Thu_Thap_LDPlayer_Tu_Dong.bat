@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Thu thap LDPlayer AiScore -> Google Sheet (Tu dong)
echo Dang quet cac tran Yeu thich tren LDPlayer9 va tu dong day len Google Sheet Fair_Odds_Python...
if exist "C:\Users\Asus\AppData\Local\Python\pythoncore-3.14-64\python.exe" (
    "C:\Users\Asus\AppData\Local\Python\pythoncore-3.14-64\python.exe" ldplayer_aiscore_sync.py --auto
) else (
    python ldplayer_aiscore_sync.py --auto
)
echo.
pause
