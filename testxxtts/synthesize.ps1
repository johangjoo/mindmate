param(
    [Parameter(Mandatory = $true)]
    [string[]]$SpeakerWav,
    [string]$Text,
    [string]$TextFile = ".\sample_sentences.ko.txt",
    [string]$Language = "ko",
    [string]$Device = "auto",
    [string]$OutputDir = ".\outputs"
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonPath = Join-Path $root ".venv\Scripts\python.exe"
$scriptPath = Join-Path $root "synthesize_xtts.py"
$ttsHome = Join-Path $root "model_cache"

if (-not (Test-Path $pythonPath)) {
    throw "XTTS sandbox is not installed yet. Run .\setup.ps1 first."
}

if (-not (Test-Path $ttsHome)) {
    New-Item -ItemType Directory -Path $ttsHome | Out-Null
}
$env:TTS_HOME = $ttsHome

$argsList = @($scriptPath, "--speaker-wav")
foreach ($wav in $SpeakerWav) {
    $argsList += (Resolve-Path $wav).Path
}

if ($Text) {
    $argsList += "--text"
    $argsList += $Text
}
elseif ($TextFile) {
    $argsList += "--text-file"
    $argsList += (Resolve-Path $TextFile).Path
}

$argsList += "--language"
$argsList += $Language
$argsList += "--device"
$argsList += $Device

$resolvedOutputDir = Resolve-Path $OutputDir -ErrorAction SilentlyContinue | ForEach-Object { $_.Path }
if (-not $resolvedOutputDir) {
    $resolvedOutputDir = Join-Path $root $OutputDir
}
$argsList += "--output-dir"
$argsList += $resolvedOutputDir

& $pythonPath @argsList
