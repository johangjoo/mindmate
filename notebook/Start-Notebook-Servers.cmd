@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
"%~dp0outputs\t079\venv\Scripts\python.exe" -B -m notebook_vlm.manager start --human
set "MINDMATE_LAUNCH_EXIT=%ERRORLEVEL%"
pause
exit /b %MINDMATE_LAUNCH_EXIT%
