param([ValidateSet('Start','Stop','Status')][string]$Action = 'Status')
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot 'outputs/vlm-env/Scripts/python.exe'
$stateDir = Join-Path $projectRoot 'outputs/vlm'
$pidPath = Join-Path $stateDir 'server.pid'
$tokenPath = Join-Path $stateDir 'token.txt'

if ($Action -eq 'Stop') {
    if (-not (Test-Path -LiteralPath $pidPath)) { Write-Output 'No managed PID'; exit }
    $managedId = [int](Get-Content -LiteralPath $pidPath)
    $parent = Get-CimInstance Win32_Process -Filter "ProcessId=$managedId"
    if (-not $parent) { Write-Output 'Already stopped'; exit }
    if ($parent.ExecutablePath -ne $pythonPath -or $parent.CommandLine -notmatch '-m proactive\.vlm_server') {
        throw 'PID no longer belongs to this project VLM server'
    }
    Get-CimInstance Win32_Process -Filter "ParentProcessId=$managedId" |
        Where-Object { $_.CommandLine -match '-m proactive\.vlm_server' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
    Stop-Process -Id $managedId -ErrorAction SilentlyContinue
    Write-Output 'VLM server stopped'
    exit
}
if ($Action -eq 'Start') {
    if (Get-NetTCPConnection -LocalPort 18767 -State Listen -ErrorAction SilentlyContinue) {
        throw 'Port 18767 is already listening; use Status'
    }
    if (-not (Test-Path -LiteralPath $pythonPath)) { throw 'Install the isolated VLM environment first' }
    if (-not (Test-Path -LiteralPath (Join-Path $projectRoot 'models/Qwen3-VL-4B-Instruct/config.json'))) {
        throw 'Download the pinned model first'
    }
    New-Item -ItemType Directory -Force -Path $stateDir | Out-Null
    if (-not (Test-Path -LiteralPath $tokenPath)) {
        & $pythonPath -c "import secrets,pathlib,sys; pathlib.Path(sys.argv[1]).write_text(secrets.token_urlsafe(36),encoding='utf-8')" $tokenPath
        if ($LASTEXITCODE -ne 0) { throw 'Token creation failed' }
    }
    $service = Start-Process -FilePath $pythonPath -ArgumentList @('-u','-m','proactive.vlm_server','--preload','--port','18767') `
        -WorkingDirectory $projectRoot -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $stateDir 'server.stdout.log') `
        -RedirectStandardError (Join-Path $stateDir 'server.stderr.log') -PassThru
    $service.Id | Set-Content -LiteralPath $pidPath
    Write-Output 'Started in background. Model loading takes time; use Status.'
    exit
}
$token = (Get-Content -LiteralPath $tokenPath -Raw).Trim()
try {
    Invoke-RestMethod 'http://127.0.0.1:18767/health' -Headers @{Authorization="Bearer $token"} -TimeoutSec 5
} catch { Write-Output 'VLM server unavailable'; exit 1 }
