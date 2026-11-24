# Build ShinCAD with PyInstaller (PySide6 + VTK + CadQuery/OCP).
# Output: dist\ShinCAD\ShinCAD.exe

$ErrorActionPreference = "Stop"

# Derive the project root from this script's location (packaging\<script>).
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$projectRoot = Split-Path -Parent $scriptDir

$venvPyInstaller = Join-Path $projectRoot ".venv\Scripts\pyinstaller.exe"
if (-not (Test-Path -LiteralPath $venvPyInstaller)) {
    Write-Error "pyinstaller not found: $venvPyInstaller (activate the project venv first)"
}

# Clean only build/ and dist/ under the project root.
foreach ($dirName in @("build", "dist")) {
    $target = Join-Path $projectRoot $dirName
    if (Test-Path -LiteralPath $target) {
        Remove-Item -LiteralPath $target -Recurse -Force
    }
}

Push-Location $projectRoot
try {
    & $venvPyInstaller "packaging\shincad.spec" --noconfirm
    if ($LASTEXITCODE -ne 0) {
        Write-Error "pyinstaller failed with exit code $LASTEXITCODE (check build log / warn file)"
    }
}
finally {
    Pop-Location
}

$distDir = Join-Path $projectRoot "dist\ShinCAD"
if (-not (Test-Path -LiteralPath (Join-Path $distDir "ShinCAD.exe"))) {
    Write-Error "build finished but ShinCAD.exe is missing from $distDir"
}

# Report total size and the 10 biggest top-level folders/files.
$totalMB = (Get-ChildItem -LiteralPath $distDir -Recurse -File |
    Measure-Object -Sum Length).Sum / 1MB
Write-Host ""
Write-Host ("dist\ShinCAD total size: {0:N1} MB" -f $totalMB)

Write-Host "Top 10 folders/files (largest first):"
Get-ChildItem -LiteralPath $distDir -Force |
    ForEach-Object {
        if ($_.PSIsContainer) {
            $size = (Get-ChildItem -LiteralPath $_.FullName -Recurse -File -ErrorAction SilentlyContinue |
                Measure-Object -Sum Length).Sum
        }
        else {
            $size = $_.Length
        }
        [PSCustomObject]@{ Name = $_.Name; SizeMB = $size / 1MB }
    } |
    Sort-Object SizeMB -Descending |
    Select-Object -First 10 |
    ForEach-Object { Write-Host ("  {0,10:N1} MB  {1}" -f $_.SizeMB, $_.Name) }

$internal = Join-Path $distDir "_internal"
if (Test-Path -LiteralPath $internal) {
    Write-Host "Top 10 inside _internal:"
    Get-ChildItem -LiteralPath $internal -Force |
        ForEach-Object {
            if ($_.PSIsContainer) {
                $size = (Get-ChildItem -LiteralPath $_.FullName -Recurse -File -ErrorAction SilentlyContinue |
                    Measure-Object -Sum Length).Sum
            }
            else {
                $size = $_.Length
            }
            [PSCustomObject]@{ Name = $_.Name; SizeMB = $size / 1MB }
        } |
        Sort-Object SizeMB -Descending |
        Select-Object -First 10 |
        ForEach-Object { Write-Host ("  {0,10:N1} MB  {1}" -f $_.SizeMB, $_.Name) }
}
