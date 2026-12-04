@echo off
setlocal
echo Stopping canopy panel server...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*serve.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; exit 0"
echo Done.
timeout /t 1 >nul
exit /b 0
