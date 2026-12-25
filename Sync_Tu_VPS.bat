@echo off
setlocal EnableExtensions EnableDelayedExpansion

set "SILENT=0"
if /I "%~1"=="--silent" set "SILENT=1"

set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"

set "ENV_FILE=%APP_DIR%\vps_sync.local.env"
set "VPS_HOST="
set "VPS_KEY="
set "VPS_APP_DIR=/opt/aiscore/app"

if exist "%ENV_FILE%" (
  for /f "usebackq eol=# tokens=1,* delims==" %%A in ("%ENV_FILE%") do (
    set "K=%%~A"
    set "V=%%~B"
    if /I "!K!"=="VPS_HOST" set "VPS_HOST=!V!"
    if /I "!K!"=="VPS_KEY" call set "VPS_KEY=!V!"
    if /I "!K!"=="VPS_APP_DIR" set "VPS_APP_DIR=!V!"
  )
)

set "EXIT_CODE=0"
if not "!VPS_HOST!"=="" (
  if not "!VPS_KEY!"=="" if exist "!VPS_KEY!" (
    if "%SILENT%"=="0" echo [Sync] Pulling latest 3 .py files from VPS !VPS_HOST!:!VPS_APP_DIR! ...
    scp -i "!VPS_KEY!" -o StrictHostKeyChecking=no -o ConnectTimeout=8 "!VPS_HOST!:!VPS_APP_DIR!/football_predictor_bot.py" "!VPS_HOST!:!VPS_APP_DIR!/ldplayer_aiscore_sync.py" "!VPS_HOST!:!VPS_APP_DIR!/local_aiscore_sync.py" "%APP_DIR%"
    if errorlevel 1 (
      set "EXIT_CODE=1"
      if "%SILENT%"=="0" echo [Sync] VPS scp failed!
    ) else (
      if "%SILENT%"=="0" echo [Sync] OK - local folder is now synced with VPS.
    )
    goto :done
  )
)

if exist "%APP_DIR%\.git" (
  if "%SILENT%"=="0" echo [Sync] vps_sync.local.env not configured; running git pull --ff-only origin main ...
  git -C "%APP_DIR%" pull --ff-only origin main
  if errorlevel 1 (
    set "EXIT_CODE=1"
    if "%SILENT%"=="0" echo [Sync] git pull failed!
  ) else (
    if "%SILENT%"=="0" echo [Sync] OK - synced from GitHub main.
  )
  goto :done
)

set "EXIT_CODE=1"
if "%SILENT%"=="0" (
  echo [Sync] Missing vps_sync.local.env and no .git folder found.
  echo Create "%ENV_FILE%" with:
  echo   VPS_HOST=user@your-vps-ip
  echo   VPS_KEY=%%USERPROFILE%%\.ssh\oci_vps_rsa
  echo   VPS_APP_DIR=/opt/aiscore/app
)

:done
if "%SILENT%"=="0" pause
exit /b %EXIT_CODE%
