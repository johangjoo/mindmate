@echo off
setlocal
cd /d "%~dp0.."
set "MINDMATE_PC_DIAGNOSTIC=true"
set "MINDMATE_PROFILE=pc"
set "PYTHONUTF8=1"
".venv\Scripts\python.exe" -m pc_test_app.launch
if errorlevel 1 pause
