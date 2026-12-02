param([Parameter(Mandatory)][string]$Previous, [Parameter(Mandatory)][string]$Current)

$ErrorActionPreference = 'Stop'
# The hosted runner is elevated. Exercise the per-user installer, DPAPI and PostgreSQL under a standard account.
$name = "sfqa$env:GITHUB_RUN_ID"
$stage = Join-Path $env:PUBLIC "safeflow-upgrade-$env:GITHUB_RUN_ID"
New-Item $stage -ItemType Directory | Out-Null
Copy-Item -LiteralPath $Previous -Destination (Join-Path $stage 'previous.exe')
Copy-Item -LiteralPath $Current -Destination (Join-Path $stage 'current.exe')
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'check_upgrade.py') -Destination $stage
$secret = ConvertTo-SecureString ('Qa1!' + [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))) -AsPlainText -Force
$account = New-LocalUser -Name $name -Password $secret
try {
    $users = Get-LocalGroup -SID 'S-1-5-32-545'
    if ($account.SID -notin (Get-LocalGroupMember -Group $users).SID) {
        Add-LocalGroupMember -Group $users -Member $account
    }
    icacls $stage /grant "*$($account.SID):(OI)(CI)M" | Out-Null
    if ($LASTEXITCODE) { throw 'Could not grant the test account access to its scratch directory' }
    $credential = [PSCredential]::new("$env:COMPUTERNAME\$name", $secret)
    $out = Join-Path $stage 'smoke.out'
    $err = Join-Path $stage 'smoke.err'
    $process = Start-Process -FilePath (Get-Command python.exe).Source -Credential $credential -LoadUserProfile `
        -ArgumentList '-B check_upgrade.py previous.exe current.exe work' -WorkingDirectory $stage -WindowStyle Hidden `
        -RedirectStandardOutput $out -RedirectStandardError $err -Wait -PassThru
    Get-Content -LiteralPath $out, $err
    if ($process.ExitCode -ne 0) { throw "Installed upgrade check exited with status $($process.ExitCode)" }
} finally {
    Remove-LocalUser -SID $account.SID
}
