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
    $smoke = (New-Item -ItemType Directory -Path "windows/smoke/$([guid]::NewGuid().ToString('N'))" -Force).FullName
    $exe = Join-Path $smoke 'Cutnote.exe'
    Copy-Item windows/dist/Cutnote.exe -Destination $exe
    $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
    $env:DOTNET_ROOT = Join-Path $smoke 'no-external-dotnet'
    & .\windows\build\stage\python\python.exe -IB -c "import os,sys,unittest;sys.path.insert(0,os.path.abspath('windows/build/stage/app'));suite=unittest.defaultTestLoader.discover('windows/tests');sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())"
    $process = Start-Process -FilePath $exe -WorkingDirectory $smoke -ArgumentList '--check' -WindowStyle Hidden -PassThru
    if (!$process.WaitForExit(150000)) { throw 'Desktop startup timed out' }
    $result = Get-Content -Raw -LiteralPath (Join-Path $smoke 'check.log')
    if ($process.ExitCode -ne 0 -or !$result.Contains('Desktop loaded "New review"')) { throw "Startup failed. $result" }
    Write-Output $result
    $sha = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLowerInvariant()
    "$sha  Cutnote.exe" | Set-Content -Encoding ascii windows/dist/Cutnote.exe.sha256
} finally {
    $env:PATH = $oldPath
    $env:DOTNET_ROOT = $oldRoot
    Pop-Location
}
