@echo off
setlocal

cd /d "%~dp0"

set "DOCKER_DESKTOP=C:\Program Files\Docker\Docker\Docker Desktop.exe"
set "COMPOSE_FILE=%~dp0docker-compose.postgres.yml"
set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "TTS_SCRIPT=%~dp0tts_experiments\cosyvoice3\scripts\server.ps1"
set "OUTPUT_MODE=realtime_audio"

if exist "%~dp0.env" (
    for /f "usebackq tokens=1,* delims==" %%A in (`findstr /B /C:"MINDMATE_OUTPUT_MODE=" "%~dp0.env"`) do set "OUTPUT_MODE=%%B"
)

if not exist "%COMPOSE_FILE%" (
    echo [ERROR] docker-compose.postgres.yml was not found.
    pause
    exit /b 1
)

if not exist "%VENV_PY%" (
    echo [ERROR] Virtual environment Python was not found at:
    echo         %VENV_PY%
    pause
    exit /b 1
)

if /I "%OUTPUT_MODE%"=="cosyvoice_tts" if not exist "%TTS_SCRIPT%" (
    echo [ERROR] CosyVoice server script was not found at:
    echo         %TTS_SCRIPT%
    pause
    exit /b 1
)

echo [1/4] Checking Docker Engine...
docker info >nul 2>&1
if errorlevel 1 (
    echo Docker Engine is not ready. Trying to start Docker Desktop...
    if exist "%DOCKER_DESKTOP%" (
        start "" "%DOCKER_DESKTOP%"
    ) else (
        echo [ERROR] Docker Desktop executable was not found.
        echo         Start Docker Desktop manually and run this file again.
        pause
        exit /b 1
    )
)

set /a WAIT_COUNT=0
:wait_for_docker
docker info >nul 2>&1
if not errorlevel 1 goto docker_ready
set /a WAIT_COUNT+=1
if %WAIT_COUNT% GEQ 60 (
    echo [ERROR] Docker Engine did not become ready within 120 seconds.
    echo         Wait until Docker Desktop shows Engine running, then run this file again.
    pause
    exit /b 1
)
echo Waiting for Docker Engine... (%WAIT_COUNT%/60)
timeout /t 2 /nobreak >nul
goto wait_for_docker

:docker_ready
echo [2/4] Starting PostgreSQL (pgvector) container...
docker compose -f "%COMPOSE_FILE%" up -d
if errorlevel 1 (
    echo [ERROR] Failed to start PostgreSQL with Docker Compose.
    pause
    exit /b 1
)

echo [3/4] Starting FastAPI server in a new window...
start "Mindmate FastAPI" cmd /k ""%VENV_PY%" -m uvicorn server.main:app --reload"

if /I not "%OUTPUT_MODE%"=="cosyvoice_tts" (
    echo [4/4] Skipping CosyVoice TTS ^(MINDMATE_OUTPUT_MODE=%OUTPUT_MODE%^)...
    goto startup_complete
)

echo [4/4] Starting CosyVoice TTS server in a new window...
powershell.exe -NoProfile -Command "try { $h=Invoke-RestMethod -Uri 'http://127.0.0.1:8765/health' -TimeoutSec 2; if ($h.status -eq 'ready') { exit 0 }; exit 1 } catch { exit 1 }" >nul 2>&1
if not errorlevel 1 (
    echo CosyVoice TTS server is already ready.
    goto startup_complete
)

start "Mindmate CosyVoice TTS" powershell.exe -NoExit -ExecutionPolicy Bypass -File "%TTS_SCRIPT%"
set /a TTS_WAIT_COUNT=0

:wait_for_tts
powershell.exe -NoProfile -Command "try { $h=Invoke-RestMethod -Uri 'http://127.0.0.1:8765/health' -TimeoutSec 2; if ($h.status -eq 'ready') { exit 0 }; exit 1 } catch { exit 1 }" >nul 2>&1
if not errorlevel 1 goto tts_ready
set /a TTS_WAIT_COUNT+=1
if %TTS_WAIT_COUNT% GEQ 45 (
    echo [ERROR] CosyVoice TTS server did not become ready within 90 seconds.
    echo         Check the "Mindmate CosyVoice TTS" window for details.
    pause
    exit /b 1
)
echo Waiting for CosyVoice model... (%TTS_WAIT_COUNT%/45)
timeout /t 2 /nobreak >nul
goto wait_for_tts

:tts_ready
echo CosyVoice TTS server is ready.

:startup_complete

echo.
echo Mindmate startup requested.
echo - PostgreSQL: Docker container via docker-compose.postgres.yml (pgvector/pgvector:pg16)
echo - FastAPI: new terminal window (applies schema.sql on startup)
if /I "%OUTPUT_MODE%"=="cosyvoice_tts" echo - CosyVoice TTS: http://127.0.0.1:8765
echo - Swagger docs: http://127.0.0.1:8000/docs
echo.
echo To stop later:
echo - Run: stop_mindmate.cmd
echo.
pause
