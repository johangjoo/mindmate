param(
    [Parameter(Mandatory = $true)]
    [string]$RefAudio,
    [string]$RefText = "",
    [string]$Text,
    [string]$TextFile = ".\sample_sentences.ko.txt",
    [string]$Model = "F5TTS_v1_Base",
    [string]$Device = "",
    [string]$OutputDir = ".\outputs",
    [switch]$RemoveSilence
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonPath = Join-Path $root ".venv\Scripts\python.exe"
$scriptPath = Join-Path $root "synthesize_f5.py"

if (-not (Test-Path $pythonPath)) {
    throw "F5-TTS sandbox is not installed yet. Run .\setup.ps1 first."
}

$argsList = @(
    $scriptPath,
    "--ref-audio", (Resolve-Path $RefAudio).Path,
    "--ref-text", $RefText,
    "--model", $Model
)

if ($Text) {
    $argsList += "--text"
    $argsList += $Text
}
elseif ($TextFile) {
    $argsList += "--text-file"
    $argsList += (Resolve-Path $TextFile).Path
}

if ($Device) {
    $argsList += "--device"
    $argsList += $Device
}

$resolvedOutputDir = Resolve-Path $OutputDir -ErrorAction SilentlyContinue | ForEach-Object { $_.Path }
if (-not $resolvedOutputDir) {
    $resolvedOutputDir = Join-Path $root $OutputDir
}
$argsList += "--output-dir"
$argsList += $resolvedOutputDir

if ($RemoveSilence) {
    $argsList += "--remove-silence"
}

& $pythonPath @argsList
