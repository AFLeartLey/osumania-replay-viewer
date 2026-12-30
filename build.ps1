param(
    [string]$Python = "python",
    [string]$FFmpeg = "",
    [switch]$SkipInstall,
    [string]$Version = "dev"
)
$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    if (-not $FFmpeg) {
        if (Test-Path -LiteralPath ".\ffmpeg.exe") {
            $FFmpeg = ".\ffmpeg.exe"
        } else {
            $FFmpeg = (Get-Command ffmpeg.exe -CommandType Application).Source
        }
    }
    $FFmpeg = (Resolve-Path -LiteralPath $FFmpeg).Path
    if ([IO.Path]::GetFileName($FFmpeg) -ne "ffmpeg.exe") { throw "Expected ffmpeg.exe" }
    $Runner = ".\build\packenv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $Runner)) {
        & $Python -m venv build/packenv
        if ($LASTEXITCODE) { throw "Cannot create build environment" }
    }
    if (-not $SkipInstall) {
        & $Runner -m pip install -r requirements-build.txt
        if ($LASTEXITCODE) { throw "Dependency installation failed" }
    }
    $Converter = "$PSScriptRoot/build/native/release/mania-convert.exe"
    if (Get-Command cargo -CommandType Application -ErrorAction SilentlyContinue) {
        & cargo build --locked --release --manifest-path native/mania-convert/Cargo.toml --target-dir build/native
        if ($LASTEXITCODE) { throw "Mania converter build failed" }
    } elseif (-not (Test-Path -LiteralPath $Converter)) {
        throw "Build mania-convert with Cargo first. See BUILD.md."
    }
    [IO.File]::WriteAllText("$PSScriptRoot/build/version.txt", $Version)
    $Options = @(
        "--add-data", "$PSScriptRoot/build/version.txt;om_renderer",
        "--add-binary", "$Converter;.",
        "--add-data", "$PSScriptRoot/native/mania-convert/NOTICES.txt;mania-convert-licenses",
        "--onefile", "--windowed", "--noconfirm", "--noupx", "--name", "OMReplayRenderer",
        "--icon", "$PSScriptRoot/assets/icon.ico",
        "--specpath", "build", "--workpath", "build/pyinstaller",
        "--add-binary", "$FFmpeg;.", "--add-data", "$PSScriptRoot/web;web",
        "--hidden-import", "webview.platforms.winforms", "--hidden-import", "webview.platforms.edgechromium"
    )
    $Options += @("--add-data", "$PSScriptRoot/LICENSE;.", "--add-data", "$PSScriptRoot/THIRD_PARTY_NOTICES.md;.")
    $FFmpegRoot = Split-Path (Split-Path $FFmpeg)
    foreach ($Name in "LICENSE","LICENSE.txt","README.txt") {
        $Notice = Join-Path $FFmpegRoot $Name
        if (Test-Path -LiteralPath $Notice -PathType Leaf) { $Options += @("--add-data", "$Notice;ffmpeg-licenses") }
    }
    foreach ($Plugin in "hit-error-scatter","judgement-stats","key-visualizer","map-analyser","mod-display","pp-counter","ur-display") {
        $Options += @("--add-data", "$PSScriptRoot/plugins/$Plugin;plugins/$Plugin")
    }
    & $Runner -m PyInstaller @Options app.py
    if ($LASTEXITCODE) { throw "PyInstaller failed" }

    $OriginalData = $env:LOCALAPPDATA
    try {
        $env:LOCALAPPDATA = "$PSScriptRoot\build\smoke"
        $TestProcess = Start-Process -FilePath ".\dist\OMReplayRenderer.exe" -ArgumentList "--smoke-test" -WindowStyle Hidden -PassThru -Wait
        if ($TestProcess.ExitCode -ne 0) { throw "Desktop smoke test failed. See build/smoke/OMReplayRenderer/logs" }
    } finally {
        $env:LOCALAPPDATA = $OriginalData
    }
    Write-Output "Verified dist/OMReplayRenderer.exe"
} finally {
    Pop-Location
}
