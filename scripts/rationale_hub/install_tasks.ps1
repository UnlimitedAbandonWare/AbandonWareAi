# install_tasks.ps1 - register the rationale-hub scheduled tasks for the CURRENT user (no password stored, Limited).
#   GrokBot-RationaleHub    : at logon (+ boot when allowed) and every 5 min (IgnoreNew) -> run_hub.ps1 (foreground server, restart x999)
#   GrokBot-RationaleHourly : at logon and every 60 min -> run_hourly.ps1
# Idempotent.  Uninstall: uninstall_tasks.ps1.
# Usage: powershell -NoProfile -File install_tasks.ps1 [-NoStart] [-WhatIf] [-Status]
#   -WhatIf : print the registration plan as JSON and exit (zero scheduled-task writes)
#   -Status : print both task states/last result, hub healthz and the last hub.log line, then exit (read-only)
param([switch]$NoStart, [switch]$WhatIf, [switch]$Status)
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$ps   = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"

if ($WhatIf) {
  $argFmt = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}"'
  $plan = [ordered]@{
    whatif = $true
    user   = $user
    shell  = $ps
    tasks  = @(
      [ordered]@{
        name     = 'GrokBot-RationaleHub'
        action   = ($argFmt -f (Join-Path $here 'run_hub.ps1'))
        triggers = 'AtLogOn + every 5min (+ AtStartup when permitted)'
        settings = 'MultipleInstances=IgnoreNew; ExecutionTimeLimit=0; RestartCount=999; RestartInterval=1min'
      },
      [ordered]@{
        name     = 'GrokBot-RationaleHourly'
        action   = ($argFmt -f (Join-Path $here 'run_hourly.ps1'))
        triggers = 'AtLogOn + every 60min'
        settings = 'MultipleInstances=IgnoreNew; ExecutionTimeLimit=15min'
      }
    )
    startAfterInstall = (-not $NoStart)
  }
  $plan | ConvertTo-Json -Depth 5
  exit 0
}

if ($Status) {
  $ErrorActionPreference = 'Continue'
  $root = (Resolve-Path (Join-Path $here '..\..')).Path
  foreach ($n in 'GrokBot-RationaleHub', 'GrokBot-RationaleHourly') {
    $t = Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue
    if ($t) {
      $i = $t | Get-ScheduledTaskInfo
      "{0} state={1} last={2} result={3} next={4}" -f $t.TaskName, $t.State, $i.LastRunTime, $i.LastTaskResult, $i.NextRunTime
    } else { "$n absent" }
  }
  try {
    $h = Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 -Uri 'http://127.0.0.1:18310/healthz'
    "hub healthz=$($h.StatusCode)"
  } catch { 'hub healthz=unreachable' }
  $log = Join-Path $root 'var\rationale-hub\logs\hub.log'
  if (Test-Path $log) { "hub.log last: $((Get-Content $log -Tail 1))" } else { 'hub.log missing' }
  exit 0
}
function New-Act($script) { New-ScheduledTaskAction -Execute $ps -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`"" }
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

# --- hub
$trg = @((New-ScheduledTaskTrigger -AtLogOn -User $user))
$rep = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$trg += $rep
$bootOk = $true
try { $trg += (New-ScheduledTaskTrigger -AtStartup) } catch { $bootOk = $false }
$set = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
try {
  Register-ScheduledTask -TaskName 'GrokBot-RationaleHub' -Action (New-Act (Join-Path $here 'run_hub.ps1')) -Trigger $trg -Settings $set -Principal $principal -Force | Out-Null
  $bootNote = 'logon+5min+startup'
} catch {
  # AtStartup needs admin on some machines: fall back to logon + 5 min
  $trg = @((New-ScheduledTaskTrigger -AtLogOn -User $user), $rep)
  Register-ScheduledTask -TaskName 'GrokBot-RationaleHub' -Action (New-Act (Join-Path $here 'run_hub.ps1')) -Trigger $trg -Settings $set -Principal $principal -Force | Out-Null
  $bootNote = 'logon+5min (startup trigger refused)'
}

# --- hourly
$h1 = New-ScheduledTaskTrigger -AtLogOn -User $user
$h2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Hours 1)
$hs = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 15)
Register-ScheduledTask -TaskName 'GrokBot-RationaleHourly' -Action (New-Act (Join-Path $here 'run_hourly.ps1')) -Trigger @($h1, $h2) -Settings $hs -Principal $principal -Force | Out-Null

if (-not $NoStart) { Start-ScheduledTask -TaskName 'GrokBot-RationaleHub'; Start-Sleep 6; Start-ScheduledTask -TaskName 'GrokBot-RationaleHourly' }
Get-ScheduledTask -TaskName 'GrokBot-Rationale*' | ForEach-Object { $i = $_ | Get-ScheduledTaskInfo; "{0} state={1} last={2} result={3} next={4}" -f $_.TaskName, $_.State, $i.LastRunTime, $i.LastTaskResult, $i.NextRunTime }
"triggers: $bootNote"
