# Build from a Windows x64 checkout with the .NET 10 SDK and Python 3.12.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Push-Location (Split-Path $PSScriptRoot)
$oldPath = $env:PATH
$oldRoot = $env:DOTNET_ROOT
try {
    dotnet restore windows/host --locked-mode
    python windows/prepare.py
    node --test windows/tests/suggestions.test.cjs
    dotnet publish windows/host --no-restore -c Release -o windows/dist
    $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
    $env:DOTNET_ROOT = Join-Path $PSScriptRoot 'build/no-external-dotnet'
    & .\windows\build\stage\python\python.exe -IB -c "import os,sys,unittest;sys.path.insert(0,os.path.abspath('windows/build/stage/app'));suite=unittest.defaultTestLoader.discover('windows/tests');sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())"
    & "$PSScriptRoot/smoke.ps1"
} finally {
    $env:PATH = $oldPath
    $env:DOTNET_ROOT = $oldRoot
    Pop-Location
}
