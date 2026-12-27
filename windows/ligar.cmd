@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0.."
start "" "python\pythonw.exe" robo.py vigiar
echo Ligando o robo. Leva uns 3 minutos...
"python\python.exe" robo.py esperar
echo.
pause
