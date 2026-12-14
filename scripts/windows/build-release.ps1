# Run on Windows x64 from a prepared source checkout. The installer needs no build tools.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$MakeNSIS,
    [string]$Stage = ("D:\openJavis\outputs\edith-release-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
)
$ErrorActionPreference = 'Stop'
$Stage = [IO.Path]::GetFullPath($Stage)
if ([IO.Path]::GetPathRoot($Stage) -ne 'D:\' -or (Test-Path -LiteralPath $Stage)) {
    throw 'Choose a new directory on D: for the release.'
}
$MakeNSIS = (Resolve-Path -LiteralPath $MakeNSIS).Path
$repo = (Resolve-Path -LiteralPath "$PSScriptRoot\..\..").Path
$cache = 'D:\openJavis\cache\openjarvis-pet'
$version = (Get-Content -LiteralPath "$repo\frontend\src-tauri\tauri.conf.json" -Raw -Encoding UTF8 | ConvertFrom-Json).version

function Invoke-ReleaseStep {
    param([string]$Command, [string[]]$Arguments)
    & $Command @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Command failed with exit code $LASTEXITCODE." }
}

$previous = @{}
$vars = @{
    'TEMP'="$cache\temp"
    'TMP'="$cache\temp"
    'UV_CACHE_DIR'="$cache\uv"
    'UV_PYTHON_INSTALL_DIR'="$cache\python-install"
    'CARGO_HOME'="$cache\cargo"
    'CARGO_TARGET_DIR'="$cache\python-target"
    'RUSTUP_TOOLCHAIN'='stable'
    'NPM_CONFIG_CACHE'="$cache\npm"
    'PYTHONDONTWRITEBYTECODE'='1'
    'EDITH_WINDOWS_BUNDLE'='1'
    'VITE_EDITH_BUNDLE'='1'
    'TAURI_CONFIG'='{"identifier":"io.github.woohyun5689.edith","plugins":{"updater":{"endpoints":[]}}}'
}
Push-Location -LiteralPath $repo
try {
    foreach ($key in $vars.Keys) {
        $previous[$key] = [Environment]::GetEnvironmentVariable($key,'Process')
        [Environment]::SetEnvironmentVariable($key,$vars[$key],'Process')
    }
    New-Item -ItemType Directory -Path "$Stage\tools\wheels","$Stage\package","$Stage\dist","$cache\temp" -Force | Out-Null
    $python = "$repo\.venv\Scripts\python.exe"
    $maturin = "$repo\.venv\Scripts\maturin.exe"
    if (!(Test-Path -LiteralPath $maturin)) { throw 'Complete the source installation with uv sync first.' }
    Invoke-ReleaseStep 'uv' @('python','install','--install-dir',"$Stage\tools\python",'--no-bin','3.12.13')
    $portable = "$Stage\tools\python\cpython-3.12.13-windows-x86_64-none\python.exe"
    Invoke-ReleaseStep 'uv' @('export','--locked','--extra','desktop','--extra','inference-cloud',
        '--extra','inference-google','--group','desktop-native','--no-dev','--no-emit-project',
        '--no-emit-package','openjarvis-rust','--no-annotate','--no-header','--output-file',"$Stage\tools\runtime.txt",'--quiet')
    Invoke-ReleaseStep 'uv' @('pip','install','--python',$portable,'--target',"$Stage\package\runtime\Lib\site-packages",
        '--no-deps','--require-hashes','--link-mode','copy','-r',"$Stage\tools\runtime.txt")
    Invoke-ReleaseStep $maturin @('build','--manifest-path','rust\crates\openjarvis-python\Cargo.toml',
        '--interpreter',$python,'--locked','--release','--out',"$Stage\tools\wheels")
    Invoke-ReleaseStep $python @('-B',"$PSScriptRoot\stage-runtime.py",$Stage)
    Invoke-ReleaseStep 'uv' @('pip','check','--python',"$Stage\package\runtime\python.exe")
    Set-Location -LiteralPath "$repo\frontend"
    Invoke-ReleaseStep 'npx.cmd' @('--yes','npm@11.19.0','ci')
    Invoke-ReleaseStep 'npx.cmd' @('--yes','npm@11.19.0','run','build:tauri')
    Set-Location -LiteralPath "$repo\frontend\src-tauri"
    $env:CARGO_TARGET_DIR = "$cache\target"
    Invoke-ReleaseStep 'cargo' @('build','--locked','--release','--bin','openjarvis-desktop')
    Copy-Item -LiteralPath "$cache\target\release\openjarvis-desktop.exe" -Destination "$Stage\package\Edith.exe"
    Set-Location -LiteralPath $repo
    Invoke-ReleaseStep $python @('-B',"$PSScriptRoot\installer-files.py",$Stage)
    Invoke-ReleaseStep $MakeNSIS @('/V2','/INPUTCHARSET','UTF8',"/DSTAGE=$Stage","/DVERSION=$version","$PSScriptRoot\Edith.nsi")
    $installer = "$Stage\dist\Edith-$version-windows-x64-setup.exe"
    Get-FileHash -LiteralPath $installer -Algorithm SHA256
} finally {
    foreach ($key in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($key,$previous[$key],'Process')
    }
    Pop-Location
}
