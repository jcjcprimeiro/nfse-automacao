@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0.."
start "" "python\pythonw.exe" robo.py vigiar
echo Ligando o robo. Pode levar ate 10 minutos. Nao feche esta janela...
"python\python.exe" robo.py esperar
echo.
pause
