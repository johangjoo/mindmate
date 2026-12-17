@echo off
setlocal
cd /d "%~dp0.."
if not defined MINDMATE_HOST_ROOT set "MINDMATE_HOST_ROOT=%CD%"
if not exist "%MINDMATE_HOST_ROOT%\.venv\Scripts\pythonw.exe" for %%I in ("%CD%\..") do set "MINDMATE_HOST_ROOT=%%~fI"
if not exist "%MINDMATE_HOST_ROOT%\.venv\Scripts\pythonw.exe" (
    echo Install Python 3.12 and the notebook dependencies. See mindmate_app\README.md.
    pause
    exit /b 1
)
set PYTHONUTF8=1
set PYTHONPATH=
start "MindMate" "%MINDMATE_HOST_ROOT%\.venv\Scripts\pythonw.exe" -B -m mindmate_app.launch
