@echo off
setlocal
set "MINDMATE_HOST_ROOT=%~dp0."
call "%~dp0MindMateProduct\Start.cmd"
exit /b %errorlevel%
