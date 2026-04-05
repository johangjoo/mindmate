param(
    [string]$PythonExe = "py",
    [string]$PythonArgs = "-3.9",
    [switch]$Recreate,
    [switch]$CpuOnly,
    [string]$TorchIndexUrl = "https://download.pytorch.org/whl/cu128"
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$venvDir = Join-Path $root ".venv"
$pythonPath = Join-Path $venvDir "Scripts\python.exe"

function Invoke-BootstrapPython {
    param(
        [Parameter(ValueFromRemainingArguments = $true)]
        [string[]]$Args
    )

    $cmd = @($PythonExe)
    if ($PythonArgs.Trim()) {
        $cmd += ($PythonArgs -split "\s+")
    }

    if ($cmd.Count -gt 1) {
        & $cmd[0] @($cmd[1..($cmd.Count - 1)]) @Args
        return
    }

    & $cmd[0] @Args
}

if ($Recreate -and (Test-Path $venvDir)) {
    Remove-Item -Recurse -Force $venvDir
}

if (-not (Test-Path $venvDir)) {
    Write-Host "[setup] creating venv at $venvDir"
    Invoke-BootstrapPython -m venv $venvDir
}

Write-Host "[setup] upgrading pip tooling"
& $pythonPath -m pip install --upgrade pip "setuptools<81" wheel
if ($LASTEXITCODE -ne 0) {
    throw "pip tooling upgrade failed."
}

Write-Host "[setup] installing spaCy pin compatible with Python 3.9"
& $pythonPath -m pip install "spacy<3.8"
if ($LASTEXITCODE -ne 0) {
    throw "spaCy compatibility install failed."
}

if ($CpuOnly) {
    Write-Host "[setup] installing CPU torch runtime"
    & $pythonPath -m pip install torch torchaudio
}
else {
    Write-Host "[setup] installing CUDA torch runtime from $TorchIndexUrl"
    & $pythonPath -m pip install --index-url $TorchIndexUrl torch torchaudio
}
if ($LASTEXITCODE -ne 0) {
    throw "torch runtime install failed."
}

Write-Host "[setup] installing XTTSv2 baseline package"
& $pythonPath -m pip install "TTS==0.22.0"
if ($LASTEXITCODE -ne 0) {
    throw "XTTSv2 package install failed."
}

Write-Host "[setup] applying Windows/Python 3.9 compatibility pins"
& $pythonPath -m pip install "bangla==0.0.2" "networkx<3"
if ($LASTEXITCODE -ne 0) {
    throw "XTTS compatibility pin install failed."
}

Write-Host "[setup] verifying import"
& $pythonPath -c "from TTS.api import TTS; print('XTTS import OK')"
if ($LASTEXITCODE -ne 0) {
    throw "XTTS import verification failed."
}

Write-Host "[done] XTTSv2 sandbox is ready"
