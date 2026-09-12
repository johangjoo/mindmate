param(
    [ValidateSet("zero_shot", "instruct")]
    [string]$Mode = "zero_shot",
    [string]$ProfilesFile = "speaker_profiles\voices.json",
    [string]$PromptAudio = "inputs\study_voice.wav",
    [string]$PromptText = "",
    [string]$PromptTextFile = "speaker_profiles\study_voice.txt",
    [string]$Instruct = "",
    [string]$BindAddress = "127.0.0.1",
    [int]$Port = 8765
)

$ErrorActionPreference = "Stop"
$experimentDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$drive = $experimentDir.Substring(0, 1).ToLowerInvariant()
$tail = $experimentDir.Substring(2).Replace("\", "/")
$wslExperimentDir = "/mnt/$drive$tail"
$arguments = @("--host", $BindAddress, "--port", "$Port", "--mode", $Mode)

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

& wsl.exe -d Ubuntu-22.04 -- bash "$wslExperimentDir/scripts/server_runtime.sh" @arguments
if ($LASTEXITCODE -ne 0) {
    throw "CosyVoice TTS server failed with exit code $LASTEXITCODE"
}
