#requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet('Install', 'Status', 'Run', 'Pause', 'Resume')]
    [string]$Action = 'Status'
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$name = 'AWX-UAW-AutoLearn-Web'
$worker = Join-Path $PSScriptRoot 'uaw_autolearn_boot.py'
$python = Join-Path $env:LOCALAPPDATA 'hermes\hermes-agent\venv\Scripts\python.exe'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$nativeShell = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$arguments = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -Action Run' -f $PSCommandPath

if ($Action -eq 'Run') {
    try {
        $env:UAW_AUTOLEARN_BOOT_ID = (Get-CimInstance Win32_OperatingSystem -Property LastBootUpTime).LastBootUpTime.ToUniversalTime().ToString('o')
    } catch {
        Remove-Item Env:UAW_AUTOLEARN_BOOT_ID -ErrorAction SilentlyContinue
    }
    & $python -X utf8 -B $worker
    exit $LASTEXITCODE
}

function Get-OwnedTask {
    $matches = @(Get-ScheduledTask -ErrorAction Stop | Where-Object TaskName -EQ $name)
    if ($matches.Count -eq 0) { return }
    if ($matches.Count -ne 1 -or $matches[0].TaskPath -ne '\') {
        throw 'Unexpected AutoLearn task identity.'
    }
    $task = $matches[0]
    $principalName = [string]$task.Principal.UserId
    $principalSid = if ($principalName -match '^S-1-') {
        $principalName
    } else {
        ([Security.Principal.NTAccount]::new($principalName)).Translate(
            [Security.Principal.SecurityIdentifier]).Value
    }
    if ($principalSid -ne $identity.User.Value -or $task.Principal.LogonType -ne 'Interactive' -or
        $task.Principal.RunLevel -ne 'Limited' -or @($task.Actions).Count -ne 1 -or
        $task.Actions[0].Execute -ine $nativeShell -or $task.Actions[0].Arguments -cne $arguments -or
        $task.Actions[0].WorkingDirectory -ine $root) {
        throw 'AutoLearn task action or principal differs from the owned definition.'
    }
    return $task
}

$task = Get-OwnedTask
if ($Action -eq 'Install') {
    if (-not (Test-Path -LiteralPath $python -PathType Leaf) -or
        -not (Test-Path -LiteralPath $worker -PathType Leaf)) {
        throw 'AutoLearn interpreter or worker missing.'
    }
    if (-not $task) {
        $actionDefinition = New-ScheduledTaskAction -Execute $nativeShell -Argument $arguments -WorkingDirectory $root
        $logon = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
        $logon.Delay = 'PT30S'
        $periodic = New-ScheduledTaskTrigger -Daily -At (Get-Date).Date.AddMinutes(2)
        $interval = New-ScheduledTaskTrigger -Once -At (Get-Date).Date.AddMinutes(2) `
            -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Hours 23 -Minutes 59)
        $periodic.Repetition = $interval.Repetition
        $principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
            -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
        Register-ScheduledTask -TaskName $name -TaskPath '\' -Action $actionDefinition `
            -Trigger @($logon, $periodic) -Principal $principal -Settings $settings `
            -Description 'Run UAW public web research and review under the signed-in desktop account.' | Out-Null
        $task = Get-OwnedTask
        if (-not $task) { throw 'AutoLearn registration readback missing.' }
    }
} elseif ($Action -in @('Pause', 'Resume')) {
    if (-not $task) { throw 'AutoLearn task is missing.' }
    if ($Action -eq 'Pause') { Disable-ScheduledTask -InputObject $task | Out-Null }
    else { Enable-ScheduledTask -InputObject $task | Out-Null }
    $task = Get-OwnedTask
}

if (-not $task) {
    [pscustomobject]@{ task = $name; state = 'Absent' } | ConvertTo-Json -Compress
    exit 0
}
$triggers = @($task.Triggers | ForEach-Object {
    [pscustomobject]@{ kind = $_.CimClass.CimClassName; enabled = $_.Enabled; delay = $_.Delay
        interval = $_.Repetition.Interval; duration = $_.Repetition.Duration }
})
$periodicTrigger = @($triggers | Where-Object { $_.kind -eq 'MSFT_TaskDailyTrigger' -and $_.interval -eq 'PT5M' -and $_.enabled })
$logonTrigger = @($triggers | Where-Object { $_.kind -eq 'MSFT_TaskLogonTrigger' -and $_.enabled })
if ($triggers.Count -ne 2 -or $periodicTrigger.Count -ne 1 -or $logonTrigger.Count -ne 1 -or
    $task.Settings.MultipleInstances -ne 'IgnoreNew' -or -not $task.Settings.StartWhenAvailable) {
    throw 'AutoLearn scheduler trigger readback differs.'
}
$info = Get-ScheduledTaskInfo -InputObject $task
$workerStatus = & $python -X utf8 -B $worker --status
if ($LASTEXITCODE -ne 0) { throw 'AutoLearn worker status failed.' }
$last = $workerStatus | ConvertFrom-Json
[pscustomobject]@{ task = $name; state = [string]$task.State; logonType = [string]$task.Principal.LogonType
    triggers = $triggers; nextRunTime = $info.NextRunTime.ToString('o')
    lastRunTime = $info.LastRunTime.ToString('o'); lastTaskResult = $info.LastTaskResult; cycle = $last
} | ConvertTo-Json -Compress -Depth 8
