@echo off
setlocal
cd /d "%~dp0"
set PORT=8130

rem --- already running? just open ---
curl -s -o nul http://127.0.0.1:%PORT%/ 2>nul
if %errorlevel%==0 (
  echo Panel already running. Opening browser...
  start "" http://localhost:%PORT%/
  exit /b 0
)

echo Starting canopy panel on port %PORT% ...
if not exist artifacts mkdir artifacts
start "Canopy Panel" /min cmd /c "python src\serve.py --port %PORT% > artifacts\server.log 2>&1"

rem --- wait up to ~30s for the server ---
for /l %%i in (1,1,30) do (
  curl -s -o nul http://127.0.0.1:%PORT%/ 2>nul
  if not errorlevel 1 goto open
  ping -n 2 127.0.0.1 >nul
)

echo.
echo Server did not start. Check artifacts\server.log
pause
exit /b 1

:open
echo Panel ready: http://localhost:%PORT%/
start "" http://localhost:%PORT%/
exit /b 0
