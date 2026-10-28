# 기존 가상환경으로 실제 노트북 파이프라인을 실행한다. 인자를 그대로 전달한다.
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot 'venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw 'mindmate/venv가 없습니다. README의 노트북 환경 설치 방법을 확인하세요.'
}
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONIOENCODING = 'utf-8'
Push-Location $projectRoot
try {
    & $pythonPath -m proactive_v1 --live @args
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
