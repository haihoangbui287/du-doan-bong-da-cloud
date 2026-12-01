@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Dong bo AiScore Mobile -> Google Sheet
echo Dang khoi dong cong cu dong bo AiScore Mobile...
python local_aiscore_sync.py --ui
if errorlevel 1 (
    echo.
    echo Co loi xay ra. Kiem tra Python hoac thu vien requests.
    pause
)
