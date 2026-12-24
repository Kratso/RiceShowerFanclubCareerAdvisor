# Builds the desktop app and its installer (Milestone 10):
#   build\dist\Rice Shower Advisor\Rice Shower Advisor.exe   the app (PyInstaller, one folder)
#   build\GM-Advisor-Setup.exe             per-user installer (PyInstaller, one file; gm/install.py)
# Run from anywhere:  powershell -ExecutionPolicy Bypass -File packaging\build.ps1
param([switch]$SkipApp, [string]$Python)   # -SkipApp: only re-wrap the existing build\dist into the installer
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot
$py = if ($Python) { (Resolve-Path -LiteralPath $Python).Path } else { Join-Path $root ".venv\Scripts\python.exe" }
$build = Join-Path $root "build"
$dist = Join-Path $build "dist\Rice Shower Advisor"
$version = (& $py -c "import sys; sys.path.insert(0, r'$root'); from gm.version import VERSION; print(VERSION)").Trim()   # gm/version.py
New-Item -ItemType Directory -Force $build | Out-Null
$sends = (& $py -c "import sys; sys.path.insert(0, r'$root'); from gm.version import TESTER_BUILD, REPORT_URL; print(REPORT_URL if TESTER_BUILD else 'off')")
if ($sends) { "Automatic reports: $sends" } else { Write-Warning "Tester build without REPORT_URL (gm/version.py): it won't send reports" }

function Invoke-PyInstaller($spec, $distpath) {
    & $py -m PyInstaller --noconfirm --clean --log-level WARN --distpath $distpath `
        --workpath (Join-Path $build "work") (Join-Path $PSScriptRoot $spec)
    if ($LASTEXITCODE) { throw "PyInstaller $spec failed ($LASTEXITCODE)" }
}

# CarrotBlender, shipped for the setup's game step (gm/gamesetup.py pins version and SHA-256)
$third = Join-Path $build "thirdparty"
New-Item -ItemType Directory -Force $third | Out-Null
$cb = (& $py -c "import sys; sys.path.insert(0, r'$root'); from gm import gamesetup as g; print(g.CB_URL); print(g.CB_SHA256)") -split "`r?`n"
$dll = Join-Path $third "CarrotBlender.dll"
if (-not (Test-Path $dll) -or (Get-FileHash $dll -Algorithm SHA256).Hash -ne $cb[1].Trim()) {
    Invoke-WebRequest -UseBasicParsing $cb[0].Trim() -OutFile $dll
}
if ((Get-FileHash $dll -Algorithm SHA256).Hash -ne $cb[1].Trim()) { Remove-Item $dll; throw "CarrotBlender.dll does not match its pinned SHA-256" }
Copy-Item (Join-Path $PSScriptRoot "thirdparty\CarrotBlender-LICENSE.txt") $third -Force

# Build the reader separately from the developer's installed diagnostic.
$probe = Join-Path $third "RiceSetupProbe.dll"
if ($SkipApp) {
    Copy-Item -LiteralPath (Join-Path $dist "_internal\thirdparty\RiceSetupProbe.dll") -Destination $probe -Force
} else {
    & (Join-Path $root "plugins\setup_probe\build.cmd") release
    if ($LASTEXITCODE) { throw "Setup probe build or native tests failed" }
    Copy-Item -LiteralPath (Join-Path $build "probe-release\RiceSetupProbe.dll") -Destination $probe -Force
}
if (-not $SkipApp) {
    & $py -m pip install -q -r (Join-Path $root "requirements.txt") -r (Join-Path $PSScriptRoot "requirements-app.txt")
    if ($LASTEXITCODE) { throw "Installing build dependencies failed ($LASTEXITCODE)" }
    Push-Location $root
    try {
        & $py -m unittest discover -s tests -p "test_spark*.py"
        if ($LASTEXITCODE) { throw "Spark ranking tests failed ($LASTEXITCODE)" }
    } finally {
        Pop-Location
    }
    Invoke-PyInstaller "gm_advisor.spec" (Join-Path $build "dist")
}

# A rewrapped installer must include the current spark selection page too.
$page = Join-Path $root "web\presets.html"
$bundledPage = Join-Path $dist "_internal\web\presets.html"
if ((Get-FileHash -LiteralPath $page).Hash -ne (Get-FileHash -LiteralPath $bundledPage).Hash) {
    throw "The bundled spark page is stale. Rebuild the app without -SkipApp."
}

$stage = Join-Path $build "setup"
New-Item -ItemType Directory -Force $stage | Out-Null
$archive = Join-Path $stage "app.zip"
if (Test-Path -LiteralPath $archive) { Remove-Item -LiteralPath $archive -Force }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory($dist, (Join-Path $stage "app.zip"), "Optimal", $false)
Set-Content (Join-Path $stage "version.txt") $version -Encoding ASCII
Invoke-PyInstaller "setup.spec" $build
$target = Join-Path $build "GM-Advisor-Setup.exe"
"{0}  ({1:N0} MB, version {2})" -f $target, ((Get-Item $target).Length / 1MB), $version

# Release assets are also usable without running the installer.
$release = Join-Path $build "release-$version"
New-Item -ItemType Directory -Force $release | Out-Null
foreach ($asset in @($target, $probe, $dll, (Join-Path $third "CarrotBlender-LICENSE.txt"), (Join-Path $root "docs\RiceSetupProbe.md"))) {
    Copy-Item -LiteralPath $asset -Destination $release -Force
}
Write-Output "Release assets staged in $release"
