@echo off
cd /d "%~dp0.."
".venv\Scripts\python.exe" -m pc_test_app.launch
if errorlevel 1 pause
