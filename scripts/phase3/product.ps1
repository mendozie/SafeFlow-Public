param([ValidateSet('init', 'serve', 'check', 'worker')][string]$Action = 'check')
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$projectPython = Join-Path $projectRoot '.venv/Scripts/python.exe'
if (!(Test-Path -LiteralPath $projectPython)) {
    $projectPython = (Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
}
Push-Location $projectRoot
try {
    & $projectPython -m bank.demo $Action
    if ($LASTEXITCODE -ne 0) { throw "SafeFlow $Action failed with exit code $LASTEXITCODE" }
} finally { Pop-Location }
