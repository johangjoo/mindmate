@echo off
setlocal

cd /d "%~dp0"
set "COMPOSE_FILE=%~dp0docker-compose.postgres.yml"

echo [1/3] Stopping FastAPI server...
taskkill /FI "WINDOWTITLE eq Mindmate FastAPI*" /T /F >nul 2>&1
if errorlevel 1 (
    echo FastAPI window was not running.
) else (
    echo FastAPI server stopped.
)

echo [2/3] Stopping CosyVoice TTS server...
taskkill /FI "WINDOWTITLE eq Mindmate CosyVoice TTS*" /T /F >nul 2>&1
wsl.exe -d Ubuntu-22.04 -- pkill -f "python tts_server.py" >nul 2>&1
echo CosyVoice TTS stop requested.

echo [3/3] Stopping PostgreSQL container...
docker compose -f "%COMPOSE_FILE%" down
if errorlevel 1 (
    echo [WARNING] PostgreSQL container could not be stopped. Docker may already be closed.
) else (
    echo PostgreSQL container stopped.
)

echo.
echo Mindmate servers are stopped.
pause
