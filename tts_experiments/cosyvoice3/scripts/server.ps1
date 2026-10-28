param(
    [ValidateSet("zero_shot", "instruct")]
    [string]$Mode = "zero_shot",
    [string]$ProfilesFile = "speaker_profiles\voices.json",
    [string]$PromptAudio = "inputs\study_voice.wav",
    [string]$PromptText = "",
    [string]$PromptTextFile = "speaker_profiles\study_voice.txt",
    [string]$Instruct = "",
    [string]$FineTunedModelDir = "",
    [string]$BindAddress = "127.0.0.1",
    [int]$Port = 8765
)

$ErrorActionPreference = "Stop"
$experimentDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$projectRoot = (Resolve-Path (Join-Path $experimentDir "..\..")).Path
$drive = $experimentDir.Substring(0, 1).ToLowerInvariant()
$tail = $experimentDir.Substring(2).Replace("\", "/")
$wslExperimentDir = "/mnt/$drive$tail"
$arguments = @("--host", $BindAddress, "--port", "$Port", "--mode", $Mode)

if (-not $FineTunedModelDir) {
    $FineTunedModelDir = $env:MINDMATE_COSYVOICE_MODEL_DIR
}
if (-not $FineTunedModelDir) {
    $envFile = Join-Path $projectRoot ".env"
    if (Test-Path -LiteralPath $envFile) {
        $prefix = "MINDMATE_COSYVOICE_MODEL_DIR="
        $configured = Get-Content -LiteralPath $envFile |
            Where-Object { $_.StartsWith($prefix) } |
            Select-Object -Last 1
        if ($configured) {
            $FineTunedModelDir = $configured.Substring($prefix.Length).Trim().Trim('"').Trim("'")
        }
    }
}

if ($FineTunedModelDir) {
    if (-not $FineTunedModelDir.StartsWith("/")) {
        throw "MINDMATE_COSYVOICE_MODEL_DIR must be an absolute WSL/Linux path."
    }
    & wsl.exe -d Ubuntu-22.04 -- test -f "$FineTunedModelDir/cosyvoice3.yaml"
    if ($LASTEXITCODE -ne 0) {
        throw "Fine-tuned CosyVoice model is missing cosyvoice3.yaml: $FineTunedModelDir"
    }
    & wsl.exe -d Ubuntu-22.04 -- test -f "$FineTunedModelDir/llm.pt"
    if ($LASTEXITCODE -ne 0) {
        throw "Fine-tuned CosyVoice model is missing llm.pt: $FineTunedModelDir"
    }
    Write-Host "Using configured CosyVoice model: $FineTunedModelDir"
}

if ($ProfilesFile) {
    $profilesPath = $ProfilesFile
    if (-not [System.IO.Path]::IsPathRooted($profilesPath)) {
        $profilesPath = Join-Path $experimentDir $profilesPath
    }
    $resolvedProfiles = (Resolve-Path $profilesPath).Path
    $profilesDrive = $resolvedProfiles.Substring(0, 1).ToLowerInvariant()
    $profilesTail = $resolvedProfiles.Substring(2).Replace("\", "/")
    $arguments += @("--profiles-file", "/mnt/$profilesDrive$profilesTail")
} else {
    if ($PromptAudio) {
        $promptPath = $PromptAudio
        if (-not [System.IO.Path]::IsPathRooted($promptPath)) {
            $promptPath = Join-Path $experimentDir $promptPath
        }
        $resolvedPrompt = (Resolve-Path $promptPath).Path
        $promptDrive = $resolvedPrompt.Substring(0, 1).ToLowerInvariant()
        $promptTail = $resolvedPrompt.Substring(2).Replace("\", "/")
        $arguments += @("--prompt-audio", "/mnt/$promptDrive$promptTail")
    }
    if ($PromptText) {
        $arguments += @("--prompt-text", $PromptText)
    } elseif ($PromptTextFile) {
        $promptTextPath = $PromptTextFile
        if (-not [System.IO.Path]::IsPathRooted($promptTextPath)) {
            $promptTextPath = Join-Path $experimentDir $promptTextPath
        }
        $resolvedPromptText = (Resolve-Path $promptTextPath).Path
        $textDrive = $resolvedPromptText.Substring(0, 1).ToLowerInvariant()
        $textTail = $resolvedPromptText.Substring(2).Replace("\", "/")
        $arguments += @("--prompt-text-file", "/mnt/$textDrive$textTail")
    }
    if ($Instruct) {
        $arguments += @("--instruct", $Instruct)
    }
}

if ($FineTunedModelDir) {
    & wsl.exe -d Ubuntu-22.04 -- env "COSYVOICE_MODEL_DIR=$FineTunedModelDir" bash "$wslExperimentDir/scripts/server_runtime.sh" @arguments
} else {
    & wsl.exe -d Ubuntu-22.04 -- bash "$wslExperimentDir/scripts/server_runtime.sh" @arguments
}
if ($LASTEXITCODE -ne 0) {
    throw "CosyVoice TTS server failed with exit code $LASTEXITCODE"
}
