param(
    [string]$PythonExe = "py",
    [string]$PythonArgs = "-3.12",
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
& $pythonPath -m pip install --upgrade pip setuptools wheel
if ($LASTEXITCODE -ne 0) {
    throw "pip tooling upgrade failed."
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
    throw "torch install failed."
}

Write-Host "[setup] installing F5-TTS"
& $pythonPath -m pip install "f5-tts==1.1.18"
if ($LASTEXITCODE -ne 0) {
    throw "F5-TTS package install failed."
}

Write-Host "[setup] verifying import"
& $pythonPath -c "from f5_tts.api import F5TTS; print('F5 import OK')"
if ($LASTEXITCODE -ne 0) {
    throw "F5 import verification failed."
}

Write-Host "[done] F5-TTS sandbox is ready"
