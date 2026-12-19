@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist "venv\Scripts\python.exe" (
  set "PY=venv\Scripts\python.exe"
) else (
  set "PY=python"
)
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
:loop
echo [run.bat] تشغيل البوت...
"%PY%" bot.py
set CODE=%ERRORLEVEL%
if "%CODE%"=="0" exit /b 0
if "%CODE%"=="2" exit /b 2
if "%CODE%"=="3" exit /b 3
echo [run.bat] البوت وقع (كود %CODE%) — إعادة التشغيل بعد 5 ثواني...
timeout /t 5 /nobreak >nul
goto loop
