# Builds the desktop app and its installer (Milestone 10):
#   build\dist\GM Advisor\GM Advisor.exe   the app (PyInstaller, one folder)
#   build\GM-Advisor-Setup.exe             per-user installer (PyInstaller, one file; gm/install.py)
# Run from anywhere:  powershell -ExecutionPolicy Bypass -File packaging\build.ps1
param([switch]$SkipApp)   # -SkipApp: only re-wrap the existing build\dist into the installer
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
$build = Join-Path $root "build"
$dist = Join-Path $build "dist\GM Advisor"
$version = (& $py -c "import sys; sys.path.insert(0, r'$root'); from gm.version import VERSION; print(VERSION)").Trim()   # gm/version.py
New-Item -ItemType Directory -Force $build | Out-Null

function Invoke-PyInstaller($spec, $distpath) {
    & $py -m PyInstaller --noconfirm --clean --log-level WARN --distpath $distpath `
        --workpath (Join-Path $build "work") (Join-Path $PSScriptRoot $spec)
    if ($LASTEXITCODE) { throw "PyInstaller $spec failed ($LASTEXITCODE)" }
}

if (-not $SkipApp) {
    & $py -m pip install -q -r (Join-Path $root "requirements.txt") -r (Join-Path $PSScriptRoot "requirements-app.txt")
    Invoke-PyInstaller "gm_advisor.spec" (Join-Path $build "dist")
}

$stage = Join-Path $build "setup"
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
New-Item -ItemType Directory $stage | Out-Null
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory($dist, (Join-Path $stage "app.zip"), "Optimal", $false)
Set-Content (Join-Path $stage "version.txt") $version -Encoding ASCII
Invoke-PyInstaller "setup.spec" $build
$target = Join-Path $build "GM-Advisor-Setup.exe"
"{0}  ({1:N0} MB, version {2})" -f $target, ((Get-Item $target).Length / 1MB), $version
