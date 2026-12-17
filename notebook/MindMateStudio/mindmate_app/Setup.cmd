@echo off
setlocal
cd /d "%~dp0.."
if not defined MINDMATE_HOST_ROOT set "MINDMATE_HOST_ROOT=%CD%"
if not exist "%MINDMATE_HOST_ROOT%\.venv\Scripts\python.exe" for %%I in ("%CD%\..") do set "MINDMATE_HOST_ROOT=%%~fI"
set PYTHONUTF8=1
set PYTHONPATH=
"%MINDMATE_HOST_ROOT%\.venv\Scripts\python.exe" -B -m mindmate_app.setup_demo
if errorlevel 1 pause
