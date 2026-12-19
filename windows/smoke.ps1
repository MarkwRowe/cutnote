# This switch redirects the runtime and workspace into the test folder.
# Keep that path short on PCs where legacy MAX_PATH restrictions apply.
$ErrorActionPreference = 'Stop'
$base = Join-Path $PSScriptRoot 'smoke'
if ($base.Length -gt 135) { throw 'Move the build checkout to a shorter path for the Windows smoke test.' }
$smoke = (New-Item -ItemType Directory -Path (Join-Path $base ([guid]::NewGuid().ToString('N').Substring(0,8)))).FullName
$exe = Join-Path $smoke 'Cutnote.exe'
Copy-Item (Join-Path $PSScriptRoot 'dist/Cutnote.exe') -Destination $exe
$previousPath = $env:PATH
$previousRoot = $env:DOTNET_ROOT
try {
    $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
    $env:DOTNET_ROOT = Join-Path $smoke 'no-external-dotnet'
    $process = Start-Process -FilePath $exe -WorkingDirectory $smoke -ArgumentList '--check' -WindowStyle Hidden -PassThru
    if (!$process.WaitForExit(150000)) { throw 'Desktop startup timed out' }
    $result = Get-Content -Raw -LiteralPath (Join-Path $smoke 'check.log')
    if ($process.ExitCode -ne 0 -or !$result.Contains('Desktop loaded "New review"')) { throw "Startup failed. $result" }
    Write-Output $result
    $sha = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLowerInvariant()
    "$sha  Cutnote.exe" | Set-Content -Encoding ascii (Join-Path $PSScriptRoot 'dist/Cutnote.exe.sha256')
} finally {
    $env:PATH = $previousPath
    $env:DOTNET_ROOT = $previousRoot
}
