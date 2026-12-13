@echo off
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process -Filter \"Name like 'python%%'\" | Where-Object CommandLine -like '*KurrentleserHelfer*helfer.py*' | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }; Remove-Item (Join-Path ([Environment]::GetFolderPath('Startup')) 'KurrentleserHelfer.lnk') -ErrorAction SilentlyContinue"
echo Autostart entfernt. Den Ordner %LOCALAPPDATA%\KurrentleserHelfer kannst du jetzt loeschen.
pause
