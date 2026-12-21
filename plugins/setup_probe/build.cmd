@echo off
setlocal
cd /d "%~dp0"
for /f "usebackq tokens=*" %%i in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSROOT=%%i"
if not defined VSROOT exit /b 1
call "%VSROOT%\VC\Auxiliary\Build\vcvars64.bat" || exit /b 1
set "OUT=..\..\build\setup_probe"
if /I "%~1"=="release" set "OUT=..\..\build\probe-release"
if /I "%~1"=="race" set "OUT=..\..\build\probe-race"
if not exist "%OUT%" mkdir "%OUT%"
pushd "%OUT%" || exit /b 1
cl /nologo /std:c++17 /EHsc /W4 /wd4191 /MT /O2 /LD "..\..\plugins\setup_probe\probe.cpp" /Fe:RiceSetupProbe.dll /link /Brepro || exit /b 1
cl /nologo /std:c++17 /EHsc /W4 /wd4191 /MT /O2 "..\..\plugins\setup_probe\test.cpp" /Fe:probe_test.exe || exit /b 1
probe_test.exe >nul || exit /b 1
popd
