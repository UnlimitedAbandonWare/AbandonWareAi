param(
    [ValidateSet('Status', 'Register', 'Pause', 'Resume', 'Run', 'Unregister')]
    [string]$Action = 'Status',
    [switch]$DryRun,
    [switch]$Offline,
    [string]$PythonPath
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$taskName = 'AWX-DailyDocumentMaintenance'
$schedulerPath = '\'
$worker = Join-Path $PSScriptRoot 'doc_maintenance.py'
$shell = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'

if (($DryRun -or $Offline) -and $Action -ne 'Run') {
    throw 'DryRun and Offline apply only to Run.'
}
if ($PythonPath -and $Action -notin @('Run', 'Register')) {
    throw 'PythonPath applies only to Run and Register.'
}
if ($Action -in @('Run', 'Register')) {
    if (-not $PythonPath) {
        $PythonPath = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
    }
    if (-not [IO.Path]::IsPathRooted($PythonPath)) {
        throw 'An absolute Python executable path is required.'
    }
    $pythonFile = Get-Item -LiteralPath $PythonPath
    if ($pythonFile.PSIsContainer -or $pythonFile.Extension -ne '.exe') {
        throw 'PythonPath must be a Python executable.'
    }
    $PythonPath = $pythonFile.FullName
}
if ($Action -eq 'Run') {
    $arguments = @('-B', $worker)
    if (-not $DryRun) { $arguments += '--apply' }
    if ($DryRun -or $Offline) { $arguments += '--offline' }
    & $PythonPath @arguments
    exit $LASTEXITCODE
}

function Get-MaintenanceTask {
    # Inventory all readable tasks. A failed inventory cannot establish that creation is safe.
    $tasks = @(Get-ScheduledTask -ErrorAction Stop)
    $owned = @($tasks | Where-Object { $_.TaskName -eq $taskName -and $_.TaskPath -eq $schedulerPath })
    $related = @($tasks | Where-Object {
        ($_.TaskName -eq $taskName -and $_.TaskPath -ne $schedulerPath) -or
        ($_.TaskName -ne $taskName -and (
            $_.TaskName -match '(?i)doc[ ._-]*(loop|maintenance)|daily[ ._-]*document|agent[ ._-]*archive|cleanup[ ._-]*stale[ ._-]*backups' -or
            @($_.Actions | Where-Object {
                ($_.Execute + ' ' + $_.Arguments) -match '(?i)doc[_-]maintenance|docloop|agent_archive\.py|copy_residue_cleanup\.py|cleanup_stale_backups\.py'
            }).Count -gt 0
        ))
    })
    if ($related.Count -gt 0) {
        throw ('Existing document/archive scheduler candidate count={0}. Review tasks before proceeding.' -f $related.Count)
    }
    return $owned
}

function Test-OwnedTask($Task) {
    $actions = @($Task.Actions)
    $triggers = @($Task.Triggers)
    if ($actions.Count -ne 1 -or $triggers.Count -ne 1) { return $false }
    $command = $actions[0]
    $trigger = $triggers[0]
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    try {
        $principalName = [string]$Task.Principal.UserId
        $principalSid = if ($principalName -match '^S-1-') {
            ([Security.Principal.SecurityIdentifier]::new($principalName)).Value
        } else {
            ([Security.Principal.NTAccount]::new($principalName)).Translate([Security.Principal.SecurityIdentifier]).Value
        }
    } catch { return $false }
    $prefix = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -Action Run -PythonPath "' -f $PSCommandPath
    return ($command.Execute -ieq $shell -and $command.WorkingDirectory -ieq $root -and
        $command.Arguments.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) -and
        $command.Arguments.Substring($prefix.Length) -match '^[A-Za-z]:\\[^"]+\.exe"$' -and
        $principalSid -eq $identity.User.Value -and
        $Task.Principal.LogonType -eq 'Interactive' -and $Task.Principal.RunLevel -eq 'Limited' -and
        $trigger.CimClass.CimClassName -eq 'MSFT_TaskDailyTrigger' -and
        $trigger.DaysInterval -eq 1 -and $trigger.Enabled -and
        $trigger.StartBoundary -match 'T04:00:00(?:\.\d+)?(?:\+09:00)?$')
}

try {
    if ((Get-TimeZone).Id -ne 'Korea Standard Time') {
        throw 'Windows must report Korea Standard Time for this 04:00 Asia/Seoul task.'
    }
    $existing = @(Get-MaintenanceTask)
    if ($existing.Count -gt 1 -or ($existing.Count -eq 1 -and -not (Test-OwnedTask $existing[0]))) {
        throw 'Existing task identity or trigger mismatch.'
    }
    if ($Action -eq 'Register' -and $existing.Count -eq 0) {
        $arguments = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -Action Run -PythonPath "{1}"' -f $PSCommandPath, $PythonPath
        $taskAction = New-ScheduledTaskAction -Execute $shell -Argument $arguments -WorkingDirectory $root
        $first = (Get-Date).Date.AddHours(4)
        if ($first -le (Get-Date)) { $first = $first.AddDays(1) }
        $trigger = New-ScheduledTaskTrigger -Daily -At $first
        $trigger.StartBoundary = $first.ToString('yyyy-MM-ddTHH:mm:ss') + '+09:00'
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
        $principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
        Register-ScheduledTask -TaskName $taskName -TaskPath $schedulerPath -Action $taskAction -Trigger $trigger -Settings $settings -Principal $principal -Description 'Daily recoverable document backup maintenance for demo-1.' -ErrorAction Stop | Out-Null
        $existing = @(Get-MaintenanceTask)
        if ($existing.Count -ne 1 -or -not (Test-OwnedTask $existing[0])) {
            throw 'Task creation readback did not match.'
        }
    }
    if ($existing.Count -eq 0) {
        if ($Action -ne 'Status') { throw 'Maintenance task is absent.' }
        [pscustomobject]@{ Task = $taskName; State = 'Absent'; TimeZone = 'Asia/Seoul' } | ConvertTo-Json -Compress
        exit 0
    }
    if ($Action -eq 'Pause') {
        Disable-ScheduledTask -InputObject $existing[0] | Out-Null
    } elseif ($Action -eq 'Resume' -or ($Action -eq 'Register' -and $existing[0].State -eq 'Disabled')) {
        Enable-ScheduledTask -InputObject $existing[0] | Out-Null
    } elseif ($Action -eq 'Unregister') {
        Unregister-ScheduledTask -InputObject $existing[0] -Confirm:$false
        [pscustomobject]@{ Task = $taskName; State = 'Unregistered'; TimeZone = 'Asia/Seoul' } | ConvertTo-Json -Compress
        exit 0
    }
    $task = Get-ScheduledTask -TaskName $taskName -TaskPath $schedulerPath -ErrorAction Stop
    if (-not (Test-OwnedTask $task)) { throw 'Task readback did not match.' }
    $info = Get-ScheduledTaskInfo -InputObject $task
    if ($Action -in @('Register', 'Resume') -and
        ($task.State -notin @('Ready', 'Running', 'Queued') -or
         $info.NextRunTime -le (Get-Date) -or $info.NextRunTime.TimeOfDay.TotalHours -ne 4)) {
        throw 'The task is missing enabled daily next-run evidence.'
    }
    if ($Action -eq 'Pause' -and $task.State -ne 'Disabled') { throw 'Pause readback did not match.' }
    [pscustomobject]@{
        Task = $taskName
        State = $task.State.ToString()
        TimeZone = 'Asia/Seoul'
        NextRun = $info.NextRunTime.ToString('yyyy-MM-ddTHH:mm:ss') + '+09:00'
        LastTaskResult = $info.LastTaskResult
    } | ConvertTo-Json -Compress
} catch {
    $failure = if ($_.Exception -is [Microsoft.Management.Infrastructure.CimException]) {
        'Task Scheduler CIM error: ' + $_.Exception.StatusCode
    } else { $_.Exception.Message }
    [Console]::Error.WriteLine($failure)
    exit 1
}
