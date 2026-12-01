[CmdletBinding(DefaultParameterSetName = 'Status')]
param(
    [Parameter(Mandatory, ParameterSetName = 'Install')][switch]$Install,
    [Parameter(ParameterSetName = 'Status')][switch]$Status,
    [Parameter(Mandatory, ParameterSetName = 'DryRun')][switch]$DryRun,
    [Parameter(Mandatory, ParameterSetName = 'Uninstall')][switch]$Uninstall,
    [switch]$PushApprovedBranch,
    [switch]$AllowCleanProjection,
    [switch]$VerifyRemoteApi
)

$ErrorActionPreference = 'Stop'
$taskName = 'AWX-DailyGitAutoCommit'
$repo = Split-Path -Parent $PSScriptRoot
$runner = Join-Path $PSScriptRoot 'run_daily_git_autocommit.ps1'
$shell = Join-Path $PSHOME 'powershell.exe'
$expectedBranch = 'codex/owned-runtime-browser-restart'
$taskPath = '\'

function Get-DailyTaskStatus {
    $task = Get-ScheduledTask -TaskName $taskName -TaskPath $taskPath -ErrorAction SilentlyContinue
    if ($null -eq $task) { return @{ taskName = $taskName; state = 'Missing' } }
    $trigger = $task.Triggers | Select-Object -First 1
    $action = $task.Actions | Select-Object -First 1
    return @{ taskName = $taskName; state = [string]$task.State;
        startBoundary = $trigger.StartBoundary; actionMatches = (
            $action.WorkingDirectory -eq $repo -and $action.Arguments.Contains($runner) -and
            $action.Arguments.Contains($expectedBranch)); triggerCount = @($task.Triggers).Count }
}

try {
    if ($Install -or $DryRun) {
        $python = (Get-Command python -CommandType Application | Select-Object -First 1).Source
        if (-not (Test-Path -LiteralPath $runner -PathType Leaf)) { throw 'runner-missing' }
        $arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" -ExpectedBranch "{1}" -PythonPath "{2}"' -f $runner, $expectedBranch, $python
        if ($PushApprovedBranch) { $arguments += ' -PushApprovedBranch' }
        if ($AllowCleanProjection) { $arguments += ' -AllowCleanProjection' }
        if ($VerifyRemoteApi) { $arguments += ' -VerifyRemoteApi' }
        if ($DryRun) {
            @{ taskName = $taskName; state = 'Plan'; dailyLocalTime = '04:30';
               expectedBranch = $expectedBranch; pushEnabled = [bool]$PushApprovedBranch } | ConvertTo-Json -Compress
            exit 0
        }
        $action = New-ScheduledTaskAction -Execute $shell -Argument $arguments -WorkingDirectory $repo
        $trigger = New-ScheduledTaskTrigger -Daily -At 4:30am
        $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
        $user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
        $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
        Register-ScheduledTask -TaskName $taskName -TaskPath $taskPath -Action $action -Trigger $trigger `
            -Settings $settings -Principal $principal -Description 'Scoped, verified local Git units' -Force | Out-Null
    } elseif ($Uninstall) {
        if ((Get-DailyTaskStatus).state -ne 'Missing') {
            Unregister-ScheduledTask -TaskName $taskName -TaskPath $taskPath -Confirm:$false
        }
    }
    Get-DailyTaskStatus | ConvertTo-Json -Compress
    exit 0
} catch {
    @{ taskName = $taskName; state = 'Unavailable'; errorType = $_.Exception.GetType().Name;
       category = [string]$_.CategoryInfo.Category; hresult = $_.Exception.HResult } | ConvertTo-Json -Compress
    exit 2
}
