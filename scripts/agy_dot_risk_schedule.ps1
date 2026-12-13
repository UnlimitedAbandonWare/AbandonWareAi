#requires -Version 5.1
<#
scripts\agy_dot_risk_schedule.ps1 — Canonical 2-Hour KST DOT Risk Check Scheduler (DOT-A-02).

- Single owner: Antigravity Desktop (`AWX-DOT-RiskCheck-2H`).
- Identifies only same-purpose legacy 30m/60m DOT risk tasks (`AWX-DOT-RiskCheck-30M`,
  `AWX-DOT-RiskCheck-60M`, `AWX-DOT-RiskCheck-1H`) for consolidation, while strictly
  preserving every different-purpose scheduled task (`AWX-DevinDocumentationRefresh`,
  `GrokBot-RationaleHourly`, `DEMO1PcAudit`, `GrokBotAutoWatch`, `DEMO1-DOT-Bounded-Autonomy`,
  `DotSignalCollectorTick`).
- Enforces `Korea Standard Time` (+09:00), `PT2H` repetition, `MultipleInstances=IgnoreNew`,
  and non-elevated `RunLevel=Limited` under the current user.
#>
param(
  [ValidateSet('Install', 'Status', 'RunOnce')]
  [string]$Action = 'Status',
  [string]$Root = 'C:\AbandonWare\demo-1\demo-1\src',
  [string]$TaskName = 'AWX-DOT-RiskCheck-2H',
  [string]$PythonPath = '',
  [string]$OutJson = ''
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

$Root = [IO.Path]::GetFullPath($Root).TrimEnd('\')
$tz = Get-TimeZone
if ($tz.Id -ne 'Korea Standard Time') {
  throw "timezone_mismatch: expected 'Korea Standard Time', got '$($tz.Id)'"
}

$SamePurposeLegacyNames = @(
  'AWX-DOT-RiskCheck-30M',
  'AWX-DOT-RiskCheck-60M',
  'AWX-DOT-RiskCheck-1H',
  'DEMO1-DOT-RiskCheck-30M',
  'DEMO1-DOT-RiskCheck-60M'
)
$ProtectedDifferentPurposeNames = @(
  'AWX-DevinDocumentationRefresh',
  'GrokBot-RationaleHourly',
  'DEMO1PcAudit',
  'GrokBotAutoWatch',
  'DEMO1-DOT-Bounded-Autonomy',
  'DotSignalCollectorTick'
)

function Resolve-PythonExe {
  if ($PythonPath -and (Test-Path -LiteralPath $PythonPath -PathType Leaf)) { return $PythonPath }
  if ($env:LOCALAPPDATA) {
    $hermes = Join-Path $env:LOCALAPPDATA 'hermes\hermes-agent\venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $hermes -PathType Leaf) { return $hermes }
  }
  $cmd = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($cmd) { return $cmd.Source }
  throw 'python_not_found'
}

function Get-ScheduleInventory {
  $sameFound = @()
  foreach ($ln in $SamePurposeLegacyNames) {
    $t = Get-ScheduledTask -TaskName $ln -ErrorAction SilentlyContinue
    if ($t) {
      $sameFound += [ordered]@{ taskName = $t.TaskName; state = [string]$t.State }
    }
  }
  $protectedSnap = @()
  foreach ($pn in $ProtectedDifferentPurposeNames) {
    $pt = Get-ScheduledTask -TaskName $pn -ErrorAction SilentlyContinue
    if ($pt) {
      $rep = ($pt.Triggers | ForEach-Object { [string]$_.Repetition.Interval }) -join ','
      $protectedSnap += [ordered]@{ taskName = $pt.TaskName; state = [string]$pt.State; interval = $rep; untouched = $true }
    }
  }
  $canon = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
  $canonInfo = if ($canon) { Get-ScheduledTaskInfo -TaskName $TaskName -ErrorAction SilentlyContinue } else { $null }
  $canonObj = if ($canon) {
    [ordered]@{
      exists = $true
      taskName = $canon.TaskName
      state = [string]$canon.State
      runLevel = [string]$canon.Principal.RunLevel
      multipleInstances = [string]$canon.Settings.MultipleInstances
      repetitionInterval = (($canon.Triggers | ForEach-Object { [string]$_.Repetition.Interval }) -join ',')
      startBoundary = (($canon.Triggers | ForEach-Object { [string]$_.StartBoundary }) -join ',')
      lastRunTime = if ($canonInfo -and $canonInfo.LastRunTime) { $canonInfo.LastRunTime.ToString('yyyy-MM-ddTHH:mm:ssK') } else { $null }
      lastTaskResult = if ($canonInfo) { $canonInfo.LastTaskResult } else { $null }
      nextRunTime = if ($canonInfo -and $canonInfo.NextRunTime) { $canonInfo.NextRunTime.ToString('yyyy-MM-ddTHH:mm:ssK') } else { $null }
    }
  } else {
    [ordered]@{ exists = $false; taskName = $TaskName }
  }
  return [ordered]@{
    schema = 'awx.dot-risk-schedule.v1'
    timezoneId = $tz.Id
    utcOffset = $tz.BaseUtcOffset.ToString()
    canonicalTask = $canonObj
    samePurposeLegacyTasks = $sameFound
    protectedDifferentPurposeTasks = $protectedSnap
    externalChatGptDotUiSchedule = 'UNCONFIRMED_INACCESSIBLE_FROM_LOCAL_CLI'
  }
}

function Write-JsonReceipt($Obj) {
  $json = ($Obj | ConvertTo-Json -Depth 8)
  if ($OutJson) {
    $outDir = Split-Path $OutJson -Parent
    if ($outDir) { New-Item -ItemType Directory -Force -Path $outDir | Out-Null }
    [IO.File]::WriteAllText($OutJson, $json + "`n", [Text.UTF8Encoding]::new($false))
  }
  Write-Output $json
}

function Get-LatestScheduledCycle {
  $stateDir = Join-Path $Root 'data\agent-handoff\dot-risk-2h'
  $sf = Get-ChildItem -Path $stateDir -Filter 'state-*.json' -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
  if (-not $sf) { return $null }
  $st = Get-Content -LiteralPath $sf.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
  $schedCycles = @($st.cycles | Where-Object { $_.source -eq 'scheduled-2h' })
  if ($schedCycles.Count -eq 0) { return $null }
  return $schedCycles[-1]
}

if ($Action -eq 'Install') {
  $py = Resolve-PythonExe
  $guardScript = Join-Path $Root 'scripts\agy_dot_risk_guard.py'
  if (-not (Test-Path -LiteralPath $guardScript -PathType Leaf)) { throw "missing_script:$guardScript" }

  # Consolidate ONLY same-purpose legacy DOT risk tasks if any exist; never touch protected tasks.
  $consolidated = @()
  foreach ($ln in $SamePurposeLegacyNames) {
    $legacy = Get-ScheduledTask -TaskName $ln -ErrorAction SilentlyContinue
    if ($legacy -and ([string]$legacy.State -ne 'Disabled')) {
      Disable-ScheduledTask -TaskName $ln | Out-Null
      $consolidated += $ln
    }
  }

  $nowKst = Get-Date
  $nextEvenHour = $nowKst.Date.AddHours(([Math]::Floor($nowKst.Hour / 2) + 1) * 2)
  $argStr = "-X utf8 -B `"$guardScript`" --root `"$Root`" tick --scheduled"
  $taskAction = New-ScheduledTaskAction -Execute $py -Argument $argStr -WorkingDirectory $Root
  $taskTrigger = New-ScheduledTaskTrigger -Once -At $nextEvenHour -RepetitionInterval (New-TimeSpan -Hours 2) -RepetitionDuration (New-TimeSpan -Days 3650)
  $taskSettings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
  $currentUser = [Security.Principal.WindowsIdentity]::GetCurrent().Name
  $taskPrincipal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited

  Register-ScheduledTask -TaskName $TaskName -TaskPath '\' -Action $taskAction -Trigger $taskTrigger -Settings $taskSettings -Principal $taskPrincipal -Description 'Antigravity DOT 2-hour KST incremental risk inspection (DOT-A-02)' -Force | Out-Null

  $inv = Get-ScheduleInventory
  $inv['action'] = 'Install'
  $inv['consolidatedLegacyTasks'] = $consolidated
  Write-JsonReceipt $inv
  exit 0
}

if ($Action -eq 'RunOnce') {
  $canon = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
  if (-not $canon) { throw "canonical_task_not_installed:$TaskName" }
  $beforeInfo = Get-ScheduledTaskInfo -TaskName $TaskName -ErrorAction SilentlyContinue
  $beforeLastRun = if ($beforeInfo -and $beforeInfo.LastRunTime) { $beforeInfo.LastRunTime } else { [DateTime]::MinValue }
  $beforeCycle = Get-LatestScheduledCycle
  $beforeCycleId = if ($beforeCycle) { [string]$beforeCycle.cycleId } else { '' }

  Start-ScheduledTask -TaskName $TaskName
  $deadline = (Get-Date).AddSeconds(30)
  $afterCycle = $null
  do {
    Start-Sleep -Milliseconds 500
    $cur = Get-ScheduledTask -TaskName $TaskName
    $curInfo = Get-ScheduledTaskInfo -TaskName $TaskName
    $afterCycle = Get-LatestScheduledCycle
    $cycleAdvanced = ($afterCycle -and ([string]$afterCycle.cycleId -ne $beforeCycleId))
    $timeAdvanced = ($curInfo.LastRunTime -gt $beforeLastRun)
  } while ((([string]$cur.State -eq 'Running') -or (-not $cycleAdvanced) -or (-not $timeAdvanced)) -and ((Get-Date) -lt $deadline))

  $inv = Get-ScheduleInventory
  $inv['action'] = 'RunOnce'
  $inv['previousCycleId'] = $beforeCycleId
  $inv['linkedCycle'] = $afterCycle
  Write-JsonReceipt $inv
  exit 0
}

$inv = Get-ScheduleInventory
$inv['action'] = 'Status'
Write-JsonReceipt $inv
exit 0
