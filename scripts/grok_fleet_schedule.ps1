#requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [ValidateSet('Start','Arm','Tick','Status','Pause','Resume','Stop','Interval','Slots','Budget','Kick')]
    [string]$Action,
    [Parameter(Mandatory)] [ValidatePattern('^[a-z0-9][a-z0-9-]{0,63}$')] [string]$TaskId,
    [ValidateRange(1,120)] [int]$IntervalMinutes = 10,
    [ValidateRange(1,10080)] [int]$LifetimeMinutes = 60,
    [ValidateRange(60,180)] [int]$StepSeconds = 90,
    [ValidateRange(1,10)] [int]$Slots = 10,
    [ValidateSet(0)] [int]$CreditLimit = 0,
    [ValidatePattern('^[a-zA-Z0-9][a-zA-Z0-9_-]{0,39}$')] [string]$VerifyTask,
    [ValidatePattern('^[a-f0-9]{64}$')] [string]$ExpectedPlanSha256,
    [switch]$Design
)

$ErrorActionPreference = 'Stop'
if ($Action -eq 'Slots' -and -not $PSBoundParameters.ContainsKey('Slots')) {
    throw 'Slots requires an explicit -Slots value.'
}
$root = Split-Path -Parent $PSScriptRoot
$taskName = 'AWX-GrokFleet-' + $TaskId
$worker = Join-Path $PSScriptRoot 'grok_fleet_cadence.py'
$shell = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
$startArgs = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -Action Tick -TaskId {1}' -f $PSCommandPath,$TaskId
$watchLimit = New-TimeSpan -Days 7 -Minutes 5

function Run-Cadence([string[]]$Command) {
    $python = (Get-Command python.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    $result = & $python -B $worker @Command --task $TaskId
    if ($LASTEXITCODE -ne 0) { throw ($result | Out-String).Trim() }
    return $result | ConvertFrom-Json
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
function Get-OwnedTask {
    $found = @(Get-ScheduledTask -ErrorAction Stop | Where-Object TaskName -EQ $taskName)
    if ($found.Count -eq 0) { return }
    $current = $found[0]
    if ($found.Count -ne 1 -or $current.TaskPath -ne '\' -or @($current.Actions).Count -ne 1) {
        throw 'Unrecognized Grok cadence task ownership.'
    }
    $user = $current.Principal.UserId
    $sid = if ($user -match '^S-1-') { $user } else {
        ([Security.Principal.NTAccount]::new($user)).Translate([Security.Principal.SecurityIdentifier]).Value
    }
    $command = $current.Actions[0]
    if ($sid -ne $identity.User.Value -or $current.Principal.LogonType -ne 'Interactive' -or
        $current.Principal.RunLevel -ne 'Limited' -or $command.Execute -ine $shell -or
        $command.Arguments -cne $startArgs -or $command.WorkingDirectory -ine $root) {
        throw 'Grok cadence task does not match its owner or executable.'
    }
    return $current
}

if ($Action -eq 'Tick') {
    try {
        $tick = Run-Cadence @('watch')
        if ($tick.mode -in @('completed','expired','held','stopped')) {
            $owned = Get-OwnedTask
            if ($owned) { $null = Disable-ScheduledTask -InputObject $owned }
        }
        $tick | ConvertTo-Json -Depth 16 -Compress
        exit 0
    } catch {
        Write-Error $_ -ErrorAction Continue
        exit 2
    }
}

function Get-CadenceTriggers([int]$Minutes, [int]$StartDelaySeconds = 45) {
    $first = (Get-Date).AddSeconds($StartDelaySeconds)
    $logon = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
    $logon.Delay = 'PT30S'
    $daily = New-ScheduledTaskTrigger -Daily -At $first
    $repeat = New-ScheduledTaskTrigger -Once -At $first -RepetitionInterval (New-TimeSpan -Minutes $Minutes) `
        -RepetitionDuration (New-TimeSpan -Hours 23 -Minutes 59)
    $daily.Repetition = $repeat.Repetition
    return @($logon, $daily)
}

function Update-WatchLimit($OwnedTask) {
    $settings = $OwnedTask.Settings
    if ([Xml.XmlConvert]::ToTimeSpan($settings.ExecutionTimeLimit) -lt $watchLimit) {
        $settings.ExecutionTimeLimit = [Xml.XmlConvert]::ToString($watchLimit)
        $null = Set-ScheduledTask -TaskName $taskName -TaskPath '\' -Settings $settings
    }
}

$task = Get-OwnedTask
$wakeRequested = $false
if ($Action -in @('Start','Arm')) {
    $config = @('configure','--interval-minutes',"$IntervalMinutes",'--lifetime-minutes',"$LifetimeMinutes",`
        '--step-seconds',"$StepSeconds",'--slots',"$Slots",'--credit-limit',"$CreditLimit")
    if ($VerifyTask) { $config += @('--verify-task', $VerifyTask) }
    if ($Design) { $config += '--design' }
    if ($Action -eq 'Arm') { $config += '--armed' }
    $null = Run-Cadence $config
    if (-not $task) {
        $definition = New-ScheduledTaskAction -Execute $shell -Argument $startArgs -WorkingDirectory $root
        $principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
            -ExecutionTimeLimit $watchLimit -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
        $null = Register-ScheduledTask -TaskName $taskName -TaskPath '\' -Action $definition -Principal $principal `
            -Settings $settings -Trigger (Get-CadenceTriggers $IntervalMinutes) -Description 'Advance one pinned Grok fleet.'
    } else {
        Update-WatchLimit $task
        if ($task.State -eq 'Disabled') {
            $null = Enable-ScheduledTask -InputObject $task
        }
    }
} elseif ($Action -ne 'Status') {
    if (-not $task) { throw 'The Grok cadence Windows task is missing.' }
    if ($ExpectedPlanSha256 -and $Action -ne 'Kick' -and
        (Run-Cadence @('status')).planSha256 -cne $ExpectedPlanSha256) {
        throw 'The registered cadence plan does not match the approved digest.'
    }
    switch ($Action) {
        'Kick' {
            $binding = Run-Cadence @('status')
            if (-not $ExpectedPlanSha256 -or $binding.planSha256 -cne $ExpectedPlanSha256 -or
                $binding.mode -notin @('armed','running') -or $task.State -notin @('Ready','Running')) {
                throw 'The Grok cadence task is not bound to an approved plan.'
            }
            if ($binding.mode -eq 'armed') {
                $activation = @('activate','--expected-plan-sha256',$ExpectedPlanSha256)
                if ($env:AWX_GROK_CADENCE_ACTIVATION_REF) {
                    $activation += @('--activation-ref',$env:AWX_GROK_CADENCE_ACTIVATION_REF)
                }
                $null = Run-Cadence $activation
            }
            if ($task.State -eq 'Ready') {
                Update-WatchLimit $task
                Start-ScheduledTask -InputObject $task
                $wakeRequested = $true
            }
        }
        'Pause' {
            $null = Run-Cadence @('pause')
            $null = Disable-ScheduledTask -InputObject $task
        }
        'Resume' {
            Update-WatchLimit $task
            $null = Run-Cadence @('resume')
            $null = Enable-ScheduledTask -InputObject $task
            Start-ScheduledTask -InputObject $task
        }
        'Stop' {
            $null = Run-Cadence @('stop')
            $null = Disable-ScheduledTask -InputObject $task
        }
        'Budget' {
            $null = Run-Cadence @('budget','--lifetime-minutes',"$LifetimeMinutes")
        }
        'Slots' {
            $null = Run-Cadence @('slots','--slots',"$Slots")
        }
        'Interval' {
            $previous = @($task.Triggers)
            $newTriggers = Get-CadenceTriggers $IntervalMinutes ($IntervalMinutes * 60 + 5)
            $null = Set-ScheduledTask -TaskName $taskName -TaskPath '\' -Trigger $newTriggers
            try {
                $null = Run-Cadence @('interval','--interval-minutes',"$IntervalMinutes")
            } catch {
                $null = Set-ScheduledTask -TaskName $taskName -TaskPath '\' -Trigger $previous
                throw
            }
        }
    }
}

$task = Get-OwnedTask
$info = if ($task) { Get-ScheduledTaskInfo -InputObject $task }
[ordered]@{
    taskName = $taskName
    taskState = $(if ($task) { [string]$task.State })
    wakeRequested = $wakeRequested
    schedulerLastExit = $(if ($info) { $info.LastTaskResult })
    schedulerNextRun = $(if ($info) { $info.NextRunTime.ToString('o') })
    configured = Run-Cadence @('status')
} | ConvertTo-Json -Depth 18 -Compress
