@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "DQ_DATA_DIR=%~dp0..\data"
if not exist "%DQ_DATA_DIR%" set "DQ_DATA_DIR=%APPDATA%\dragon-quant"
set "DQ_SAVE_DIR=%~dp0..\Save"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PY=%~dp0.venv\Scripts\python.exe"

if not exist "%PY%" goto NOVENV

"%PY%" -m web_ui.launcher --lan --port 8765
if errorlevel 1 goto FAILED
goto :EOF

:NOVENV
echo [ERROR] venv not found. Run this first in the repo root:
echo     .venv\Scripts\python.exe -m pip install -e .
pause
exit /b 1

:FAILED
echo.
echo [ERROR] failed to start. Port may be in use, try: --port 8766
pause
exit /b 1
