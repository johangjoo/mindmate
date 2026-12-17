@echo off
setlocal
cd /d "%~dp0.."
if not defined MINDMATE_HOST_ROOT set "MINDMATE_HOST_ROOT=%CD%"
if not exist "%MINDMATE_HOST_ROOT%\.venv\Scripts\pythonw.exe" for %%I in ("%CD%\..") do set "MINDMATE_HOST_ROOT=%%~fI"
if not exist "%MINDMATE_HOST_ROOT%\.venv\Scripts\pythonw.exe" (
    echo MindMate requires the notebook runtime. Extract MindMateProduct inside the existing Mindmate directory.
    pause
    exit /b 1
)
set PYTHONUTF8=1
set PYTHONPATH=
set "MINDMATE_WINDOW_ARG="
if /i "%~1"=="--studio" set "MINDMATE_WINDOW_ARG=--studio"
start "MindMate" "%MINDMATE_HOST_ROOT%\.venv\Scripts\pythonw.exe" -B -m mindmate_app.launch %MINDMATE_WINDOW_ARG%
