#requires -Version 7.2
param(
    [Parameter(Mandatory=$true)][string]$OutputDirectory,
    [Parameter(Mandatory=$true)][string]$ApiOrigin
)
$uri = $null
if ($ApiOrigin -cnotmatch '^https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?/?$' -or
    ![Uri]::TryCreate($ApiOrigin,[UriKind]::Absolute,[ref]$uri) -or
    !$uri.IsDefaultPort -and $uri.Port -lt 1) {
    throw 'ApiOrigin must be an HTTPS origin without a path, credentials, query or fragment.'
}
$endpoint = $uri.GetLeftPart([UriPartial]::Authority)
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot
$source=Join-Path $PSScriptRoot 'app\src\main'
$destination=[IO.Path]::GetFullPath($OutputDirectory)
$build=Join-Path $destination ('build-'+[guid]::NewGuid().ToString('N'))
$assetDir=Join-Path $build 'assets'
$classes=Join-Path $build 'classes'
$dex=Join-Path $build 'dex'
$res=Join-Path $build 'res'
$sdk=if($env:ANDROID_HOME){$env:ANDROID_HOME}else{"$env:LOCALAPPDATA\Android\Sdk"}
$bt=Join-Path $sdk 'build-tools\35.0.1'
$jar=Join-Path $sdk 'platforms\android-35\android.jar'
if(!$env:JAVA_HOME){$env:JAVA_HOME="$env:ProgramFiles\Android\Android Studio\jbr"}
$java=Join-Path $env:JAVA_HOME 'bin'
function Assert-ToolResult([string]$step){if($LASTEXITCODE -ne 0){throw "Failed $step ($LASTEXITCODE)"}}
New-Item -Type Directory -Path "$assetDir\web",$classes,$dex,"$res\drawable-nodpi","$res\values" -Force | Out-Null
Copy-Item -LiteralPath "$root\public\icon-512.png" -Destination "$res\drawable-nodpi\app_icon.png"
Copy-Item -LiteralPath "$source\res\values\theme.xml" -Destination "$res\values\theme.xml"
Push-Location $root
try {
    & node.exe android/bundle.mjs "$assetDir\web"
    Assert-ToolResult 'mobile web bundle'
    & "$bt\aapt2.exe" compile --dir $res -o "$build\res.zip"
    Assert-ToolResult 'resources'
    & "$bt\aapt2.exe" link --manifest "$source\AndroidManifest.xml" -I $jar -o "$build\base.apk" "$build\res.zip"
    Assert-ToolResult 'resource link'
    $sources=@(Get-ChildItem -LiteralPath "$source\java" -Recurse -Filter '*.java' -File | ForEach-Object FullName)
    $configSource=Join-Path $build 'BuildEndpoint.java'
    $configCode='package cloud.mindmate.companion; final class BuildEndpoint { static final String ORIGIN="'+$endpoint+'"; }'
    Set-Content -LiteralPath $configSource -Value $configCode -Encoding ascii
    $sources += $configSource
    & "$java\javac.exe" -encoding UTF-8 --release 8 -classpath $jar -d $classes @sources
    Assert-ToolResult 'Java compilation'
    & "$java\jar.exe" cf "$build\app.jar" -C $classes .
    Assert-ToolResult 'Java archive'
    & "$bt\d8.bat" --release --lib $jar --min-api 29 --output $dex "$build\app.jar"
    Assert-ToolResult 'DEX compilation'
    # jar normalizes Windows separators, including nested Vite assets.
    & "$java\jar.exe" uf "$build\base.apk" -C $dex classes.dex -C $build assets
    Assert-ToolResult 'APK packaging'
    $entries=& "$java\jar.exe" tf "$build\base.apk"
    if(($entries -match '\\') -or ($entries -notcontains 'assets/web/index.html') -or ($entries -notcontains 'assets/web/assets/native.js')){
        throw 'Invalid packaged asset paths'
    }
    & "$bt\zipalign.exe" -p 4 "$build\base.apk" "$build\aligned.apk"
    Assert-ToolResult 'ZIP alignment'
    # Keep signing material outside the repository. The password is encrypted for this Windows user.
    $keydir=Join-Path $env:LOCALAPPDATA 'MindMatePublic\AndroidSigning'
    New-Item -Type Directory -Path $keydir -Force | Out-Null
    $keyfile=Join-Path $keydir 'cloud.mindmate.companion.p12'
    $pwfile=Join-Path $keydir 'signing.dpapi'
    if((Test-Path $keyfile) -and !(Test-Path $pwfile)){throw 'Existing key password record unavailable'}
    if(!(Test-Path $pwfile)){
        $secret=ConvertTo-SecureString ([Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(36))) -AsPlainText -Force
        ConvertFrom-SecureString $secret | Set-Content -LiteralPath $pwfile -Encoding ASCII
    }
    $protected=Get-Content -LiteralPath $pwfile | ConvertTo-SecureString
    $env:MM_ANDROID_SIGNING=([PSCredential]::new('local',$protected)).GetNetworkCredential().Password
    if(!(Test-Path $keyfile)){
        & "$java\keytool.exe" -genkeypair -keystore $keyfile -storetype PKCS12 -alias mindmate -storepass:env MM_ANDROID_SIGNING -keypass:env MM_ANDROID_SIGNING -validity 10000 -keyalg RSA -keysize 3072 -dname 'CN=MindMate Android'
        Assert-ToolResult 'APK signing identity'
    }
    & "$bt\apksigner.bat" sign --ks $keyfile --ks-key-alias mindmate --ks-pass env:MM_ANDROID_SIGNING --key-pass env:MM_ANDROID_SIGNING --out "$build\MindMate.apk" "$build\aligned.apk"
    Assert-ToolResult 'APK signing'
    & "$bt\apksigner.bat" verify --verbose --print-certs "$build\MindMate.apk"
    Assert-ToolResult 'signature verification'
    Copy-Item -LiteralPath "$build\MindMate.apk" -Destination "$destination\MindMate.apk" -Force
    Get-FileHash -LiteralPath "$destination\MindMate.apk"
} finally {
    $env:MM_ANDROID_SIGNING=$null
    Pop-Location
}
