param(
    [ValidateSet("study", "cooking")]
    [string]$Character = "study",
    [switch]$UseLocalServer,
    [int]$Port = 8001
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root

if ($UseLocalServer) {
    $env:MINDMATE_SERVER_URL = "http://127.0.0.1:$Port"
}
$env:MINDMATE_CHARACTER_ID = $Character
if (-not $env:MINDMATE_PROFILE) {
    $env:MINDMATE_PROFILE = "pc"
}

& "$Root\.venv\Scripts\python.exe" "$Root\src\main.py"
