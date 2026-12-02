param([Parameter(Mandatory)][string]$Previous, [Parameter(Mandatory)][string]$Current)

$ErrorActionPreference = 'Stop'
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or $env:GITHUB_RUN_ID -notmatch '^\d+$') {
    throw 'This account and policy setup requires a disposable GitHub-hosted runner'
}
# The hosted runner is elevated. Exercise the per-user installer, DPAPI and PostgreSQL under a standard account.
$name = "sfqa$env:GITHUB_RUN_ID"
$stage = Join-Path $env:PUBLIC "safeflow-upgrade-$env:GITHUB_RUN_ID"
New-Item $stage -ItemType Directory | Out-Null
Copy-Item -LiteralPath $Previous -Destination (Join-Path $stage 'previous.exe')
Copy-Item -LiteralPath $Current -Destination (Join-Path $stage 'current.exe')
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'check_upgrade.py') -Destination $stage
$secret = 'Qa1!' + [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
$account = New-LocalUser -Name $name -Password (ConvertTo-SecureString $secret -AsPlainText -Force)
$task = $null
try {
    $users = Get-LocalGroup -SID 'S-1-5-32-545'
    if ($account.SID -notin (Get-LocalGroupMember -Group $users).SID) {
        Add-LocalGroupMember -Group $users -Member $account
    }
    icacls $stage /grant "*$($account.SID):(OI)(CI)M" | Out-Null
    if ($LASTEXITCODE) { throw 'Could not grant the test account access to its scratch directory' }
    # Register-ScheduledTask does not grant batch logon on the hosted image. Preserve its other principals and deny rules.
    $currentPolicy = Join-Path $env:RUNNER_TEMP 'safeflow-user-rights.inf'
    secedit /export /cfg $currentPolicy /areas USER_RIGHTS /quiet
    if ($LASTEXITCODE) { throw 'Could not read the runner logon policy' }
    $rights = Get-Content -LiteralPath $currentPolicy
    $denied = (($rights -match '^SeDenyBatchLogonRight\s*=') -replace '^.*?=\s*','') -split '\s*,\s*' | Where-Object { $_ }
    # This local account authenticates as a member of Users, Everyone and Authenticated Users in a batch logon.
    $principalSids = @($account.SID.Value, $users.SID.Value, 'S-1-1-0', 'S-1-5-3', 'S-1-5-11', 'S-1-5-113')
    if ($denied | Where-Object { $_.TrimStart('*') -in $principalSids }) { throw 'Batch logon is denied for the test account' }
    $allow = (($rights -match '^SeBatchLogonRight\s*=') -replace '^.*?=\s*','') -split '\s*,\s*' | Where-Object { $_ }
    if (!($allow | Where-Object { $_.TrimStart('*') -in $principalSids })) {
        $grant = Join-Path $env:RUNNER_TEMP 'safeflow-batch-grant.inf'
        $db = Join-Path $env:RUNNER_TEMP 'safeflow-batch.sdb'
        @('[Unicode]', 'Unicode=yes', '[Version]', 'signature="$CHICAGO$"', 'Revision=1', '[Privilege Rights]',
          ('SeBatchLogonRight = ' + ((@($allow) + "*$($account.SID)") -join ','))) | Set-Content -LiteralPath $grant -Encoding Unicode
        secedit /configure /db $db /cfg $grant /areas USER_RIGHTS /quiet
        if ($LASTEXITCODE) { throw 'Could not grant batch logon to the test account' }
    }
    # A batch logon gives Inno Setup a window station and the account's own profile and TEMP.
    $argsLine = '/d /c ""{0}" -X utf8 -B check_upgrade.py previous.exe current.exe "%LOCALAPPDATA%\SafeFlowUpgradeTest" > smoke.log 2>&1"' -f (Get-Command python.exe).Source
    $action = New-ScheduledTaskAction -Execute $env:ComSpec -Argument $argsLine -WorkingDirectory $stage
    wevtutil sl Microsoft-Windows-TaskScheduler/Operational /e:true
    $start = Get-Date
    $task = Register-ScheduledTask -TaskName $name -Action $action -User "$env:COMPUTERNAME\$name" -Password $secret -RunLevel Limited
    Start-ScheduledTask -TaskName $name
    $log = Join-Path $stage 'smoke.log'
    $launchDeadline = [DateTime]::UtcNow.AddMinutes(1)
    $deadline = [DateTime]::UtcNow.AddMinutes(15)
    do {
        Start-Sleep -Seconds 2
        $info = Get-ScheduledTaskInfo -TaskName $name
        $state = (Get-ScheduledTask -TaskName $name).State
        $now = [DateTime]::UtcNow
        $started = (Get-Item -LiteralPath $log -ErrorAction SilentlyContinue).Length -gt 0
        if ($now -gt $deadline -or ($now -gt $launchDeadline -and !$started)) {
            if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log }
            $filter = @{LogName='Microsoft-Windows-TaskScheduler/Operational'; StartTime=$start}
            Get-WinEvent -FilterHashtable $filter -ErrorAction SilentlyContinue |
                Where-Object { $_.Properties.Value -contains "\$name" } |
                Select-Object -First 12 TimeCreated, Id, Message | Format-List
            Stop-ScheduledTask -TaskName $name
            throw ('Installed upgrade check timed out. State={0}, last run={1}, result=0x{2:X8}' -f $state, $info.LastRunTime, $info.LastTaskResult)
        }
    } while ($info.LastRunTime.Year -lt 2000 -or $state -in 'Running', 'Queued')
    if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log }
    if ($info.LastTaskResult -ne 0) { throw "Installed upgrade check exited with status $($info.LastTaskResult)" }
    if (!(Select-String -LiteralPath $log -Pattern '^Verified installed upgrade,' -Quiet)) { throw 'Missing upgrade verification result' }
} finally {
    if ($task) { Unregister-ScheduledTask -TaskName $name -Confirm:$false }
    Remove-LocalUser -SID $account.SID
}
