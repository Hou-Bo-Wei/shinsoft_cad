# Build ShinCAD with PyInstaller (PySide6 + VTK + CadQuery/OCP), then smoke-test the frozen app.
#   clean -> build -> size report -> `ShinCAD.exe --selftest` -> `ShinCAD.exe --screenshot`
# Output: dist\ShinCAD\ShinCAD.exe (a console-subsystem exe that hides its console on a double click)
#
# Usage:  powershell -ExecutionPolicy Bypass -File packaging\build.ps1 [-Zip] [-SkipSmoke]
#   -Zip        also write dist\ShinCAD.zip (never commit it; dist\ and build\ are git-ignored)
#   -SkipSmoke  stop after the build
# Only build\pyinstaller and dist\ShinCAD are cleaned; other files under build\ (probes, screenshots) are kept.

param(
    [switch]$Zip,
    [switch]$SkipSmoke
)

$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$projectRoot = Split-Path -Parent $scriptDir
$pyinstaller = Join-Path $projectRoot ".venv\Scripts\pyinstaller.exe"
if (-not (Test-Path -LiteralPath $pyinstaller)) {
    throw "pyinstaller not found: $pyinstaller (create the project .venv first)"
}

$workDir = Join-Path $projectRoot "build\pyinstaller"
$distRoot = Join-Path $projectRoot "dist"
$distDir = Join-Path $distRoot "ShinCAD"
$logFile = Join-Path $projectRoot "build\pyinstaller.log"

function Get-FolderSizeMB([string]$path) {
    $sum = (Get-ChildItem -LiteralPath $path -Recurse -File -Force -ErrorAction SilentlyContinue |
        Measure-Object -Sum Length).Sum
    return [double]$sum / 1MB
}

function Show-Largest([string]$path, [int]$count) {
    Get-ChildItem -LiteralPath $path -Force |
        ForEach-Object {
            $size = if ($_.PSIsContainer) { Get-FolderSizeMB $_.FullName } else { $_.Length / 1MB }
            [PSCustomObject]@{ Name = $_.Name; SizeMB = $size }
        } |
        Sort-Object SizeMB -Descending |
        Select-Object -First $count |
        ForEach-Object { Write-Host ("  {0,10:N1} MB  {1}" -f $_.SizeMB, $_.Name) }
}

# Runs an exe with a time limit; returns @{ ExitCode; Output } (stdout + stderr).
function Invoke-Limited([string]$exe, [string[]]$arguments, [int]$seconds) {
    $out = [System.IO.Path]::GetTempFileName()
    $err = [System.IO.Path]::GetTempFileName()
    try {
        $p = Start-Process -FilePath $exe -ArgumentList $arguments -PassThru -NoNewWindow `
            -RedirectStandardOutput $out -RedirectStandardError $err
        $null = $p.Handle  # keeps the process handle so that ExitCode is readable after the exit
        if (-not $p.WaitForExit($seconds * 1000)) {
            Stop-Process -Id $p.Id -Force
            throw "$exe did not finish within $seconds s"
        }
        $p.WaitForExit()
        return @{ ExitCode = $p.ExitCode; Output = ((Get-Content -LiteralPath $out -Raw -Encoding UTF8) + (Get-Content -LiteralPath $err -Raw -Encoding UTF8)) }
    }
    finally {
        Remove-Item -LiteralPath $out, $err -Force -ErrorAction SilentlyContinue
    }
}

# -- clean -------------------------------------------------------------------------------------
foreach ($target in @($workDir, $distDir)) {
    if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Recurse -Force }
}
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $logFile) | Out-Null

# -- build -------------------------------------------------------------------------------------
Push-Location $projectRoot
try {
    $started = Get-Date
    $ErrorActionPreference = "Continue"  # PyInstaller logs to stderr; that must not abort a PowerShell 5.1 script
    & $pyinstaller "packaging\shincad.spec" --noconfirm --workpath $workDir --distpath $distRoot --log-level WARN 2>&1 |
        Tee-Object -FilePath $logFile
    $ErrorActionPreference = "Stop"
    if ($LASTEXITCODE -ne 0) { throw "pyinstaller failed with exit code $LASTEXITCODE (see $logFile)" }
    Write-Host ("build time: {0:N1} min" -f ((Get-Date) - $started).TotalMinutes)
}
finally {
    Pop-Location
}

$exe = Join-Path $distDir "ShinCAD.exe"
if (-not (Test-Path -LiteralPath $exe)) {
    throw "build finished but $exe is missing (a virus scanner may have deleted it; check its quarantine)"
}

Write-Host ""
Write-Host ("dist\ShinCAD total size: {0:N1} MB" -f (Get-FolderSizeMB $distDir))
Write-Host "Largest entries:"
Show-Largest $distDir 5
$internal = Join-Path $distDir "_internal"
if (Test-Path -LiteralPath $internal) {
    Write-Host "Largest entries in _internal:"
    Show-Largest $internal 12
}

# -- smoke test --------------------------------------------------------------------------------
if (-not $SkipSmoke) {
    Write-Host ""
    Write-Host "Smoke test: ShinCAD.exe --selftest"
    $run = Invoke-Limited $exe @("--selftest") 600
    Write-Host $run.Output
    if ($run.ExitCode -ne 0 -or $run.Output -notmatch "SELFTEST OK") {
        throw "frozen selftest failed (exit code $($run.ExitCode))"
    }

    Write-Host "Smoke test: ShinCAD.exe --screenshot"
    $png = Join-Path $workDir "frozen_box.png"
    $shot = Invoke-Limited $exe @("--screenshot", $png) 120
    if ($shot.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $png) -or (Get-Item -LiteralPath $png).Length -lt 1000) {
        throw "frozen --screenshot failed (exit code $($shot.ExitCode)): $($shot.Output)"
    }
    Write-Host "smoke tests OK"
}

# -- optional zip ------------------------------------------------------------------------------
if ($Zip) {
    $zipPath = Join-Path $distRoot "ShinCAD.zip"
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    # A virus scanner may still hold freshly run files for a moment: retry a few times.
    for ($attempt = 1; $attempt -le 6; $attempt++) {
        if (Test-Path -LiteralPath $zipPath) { Remove-Item -LiteralPath $zipPath -Force }
        try {
            [System.IO.Compression.ZipFile]::CreateFromDirectory($distDir, $zipPath, [System.IO.Compression.CompressionLevel]::Optimal, $true)
            break
        }
        catch {
            if ($attempt -eq 6) { throw }
            Write-Host "zip attempt $attempt failed ($($_.Exception.Message)); retrying in 15 s"
            Start-Sleep -Seconds 15
        }
    }
    Write-Host ("zip: {0} ({1:N1} MB)" -f $zipPath, ((Get-Item -LiteralPath $zipPath).Length / 1MB))
}

Write-Host "DONE"
