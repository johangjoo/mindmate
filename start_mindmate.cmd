@echo off
setlocal

cd /d "%~dp0"

set "DOCKER_DESKTOP=C:\Program Files\Docker\Docker\Docker Desktop.exe"
set "COMPOSE_FILE=%~dp0docker-compose.postgres.yml"
set "VENV_PY=%~dp0.venv\Scripts\python.exe"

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

echo [1/3] Checking Docker Engine...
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
echo [2/3] Starting PostgreSQL (pgvector) container...
docker compose -f "%COMPOSE_FILE%" up -d
if errorlevel 1 (
    echo [ERROR] Failed to start PostgreSQL with Docker Compose.
    pause
    exit /b 1
)

echo [3/3] Starting FastAPI server in a new window...
start "Mindmate FastAPI" cmd /k ""%VENV_PY%" -m uvicorn server.main:app --reload"

echo.
echo Mindmate startup requested.
echo - PostgreSQL: Docker container via docker-compose.postgres.yml (pgvector/pgvector:pg16)
echo - FastAPI: new terminal window (applies schema.sql on startup)
echo - Swagger docs: http://127.0.0.1:8000/docs
echo.
echo To stop later:
echo - Close the FastAPI terminal window or press Ctrl+C in it
echo - Run: docker compose -f docker-compose.postgres.yml down
echo.
pause
