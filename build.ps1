param(
    [string]$Python = "python",
    [string]$FFmpeg = "",
    [switch]$SkipInstall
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
        & $Runner -m pip install -r requirements.txt "pyinstaller==6.22.3" "pywebview==6.2.1"
        if ($LASTEXITCODE) { throw "Dependency installation failed" }
    }
    $Options = @(
        "--onefile", "--windowed", "--noconfirm", "--noupx", "--name", "OMReplayRenderer",
        "--specpath", "build", "--workpath", "build/pyinstaller",
        "--add-binary", "$FFmpeg;.", "--add-data", "$PSScriptRoot/web;web",
        "--hidden-import", "webview.platforms.winforms", "--hidden-import", "webview.platforms.edgechromium"
    )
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
