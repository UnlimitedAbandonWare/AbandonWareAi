#requires -Version 5.1
<#
.SYNOPSIS
  RTX 3090 health watch (DESKTOP-M5NOV6K) - read-only anomaly detector.

.DESCRIPTION
  Collects whatever is available each run:
    - nvidia-smi query (temp, power.draw/limit, pstate, clocks, util, fan, ecc, clock event reasons)
    - Ollama /api/version latency + success on ports 11434/11435
    - System event-log summary for nvlddmkm / Display / Kernel-Power(41)

  Writes var/debug/rtx3090-watch/latest.json every run.
  On anomaly also writes var/debug/rtx3090-watch/alert-<timestamp>.json and a
  short data/agent-handoff/rtx3090-watch/LATEST.md so any agent sees it.

  Anomaly signals: smi failure, lost/reset/Xid text, hw_slowdown or
  hw_power_brake event reason Active, new driver-error events,
  Ollama consecutive timeouts.

  Power issue RESOLVED 2026-09: dedicated auxiliary PSU feed fixed the
  power-peak/instability cause; the Afterburner ~90% power-limit experiment
  (power_limit_first_then_consider_psu) is ended context, not a standing
  mitigation. RTX 3090 is the primary local GPU - prefer it for local
  Ollama/embedding/LLM work. For NEW anomalies, hypotheses are still emitted
  with confidence=low only: power_peak_or_limit / psu_or_wiring / driver /
  unknown. Never assert one. This script NEVER changes power limit, clocks,
  PSU anything, and never blocks or reduces GPU load.

  Exit codes: 0 = ok, 3 = anomaly observed (alert written or suppressed-repeat),
  1 = script error, 2 = usage.
#>
[CmdletBinding()]
param(
  [string]$Root = '',
  [int]$IntervalSeconds = 0,          # 0 = single pass; >0 = loop forever
  [int[]]$OllamaPorts = @(11434, 11435),
  [int]$OllamaTimeoutSec = 2,
  [int]$OllamaFailThreshold = 2,      # consecutive unhealthy probes -> anomaly
  [int]$EventLookbackHours = 24,
  [int]$RecentEventMinutes = 15,      # first run: only events this fresh can alert
  [int]$AlertCooldownMinutes = 60,    # same anomaly signature -> suppress new alert file
  [string]$TargetGpuMatch = '3090',
  [switch]$HistoryOnly,              # no alerts, incident flag, or service calls
  [ValidateRange(1,300)][int]$MaxSamples = 30
)

$ErrorActionPreference = 'Continue'
$script:SchemaVersion = 'awx.rtx3090-watch.v1'

$RootResolved = $Root
if ([string]::IsNullOrWhiteSpace($RootResolved)) {
  if ($PSScriptRoot) { $RootResolved = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path }
  elseif ($env:AWX_ROOT) { $RootResolved = $env:AWX_ROOT }
  else {
    try {
      . (Join-Path (Get-Location) 'scripts\AwxPaths.ps1')
      $RootResolved = Resolve-AwxPath -Key 'repo.root'
    } catch { $RootResolved = (Get-Location).Path }
  }
}
if (-not (Test-Path -LiteralPath (Join-Path $RootResolved 'AGENTS.md'))) {
  $cand = if ($env:AWX_ROOT) { $env:AWX_ROOT } else { $null }
  if (-not $cand -and $PSScriptRoot) {
    try { . (Join-Path $PSScriptRoot 'AwxPaths.ps1'); $cand = Resolve-AwxPath -Key 'repo.root' } catch {}
  }
  if ($cand -and (Test-Path -LiteralPath (Join-Path $cand 'AGENTS.md'))) { $RootResolved = $cand }
}

$WatchDir   = Join-Path $RootResolved 'var\debug\rtx3090-watch'
$HandoffDir = Join-Path $RootResolved 'data\agent-handoff\rtx3090-watch'
$LatestPath = Join-Path $WatchDir 'latest.json'
$HandoffMd  = Join-Path $HandoffDir 'LATEST.md'

function UtcNow { return (Get-Date).ToUniversalTime() }
function Iso([datetime]$dt) { return $dt.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss.fffZ') }
function Cut([string]$s, [int]$n) { if ($null -eq $s) { return $null }; if ($s.Length -le $n) { return $s }; return $s.Substring(0, $n) }

function Write-Utf8Json([string]$Path, $Obj) {
  $dir = Split-Path -Parent $Path
  if (-not (Test-Path -LiteralPath $dir)) { [void][IO.Directory]::CreateDirectory($dir) }
  $json = $Obj | ConvertTo-Json -Depth 10
  $tmp = "$Path.tmp-$([guid]::NewGuid().ToString('n').Substring(0,8))"
  [IO.File]::WriteAllText($tmp, $json, (New-Object System.Text.UTF8Encoding($false)))
  Move-Item -LiteralPath $tmp -Destination $Path -Force
}

function Write-Utf8Text([string]$Path, [string]$Text) {
  $dir = Split-Path -Parent $Path
  if (-not (Test-Path -LiteralPath $dir)) { [void][IO.Directory]::CreateDirectory($dir) }
  [IO.File]::WriteAllText($Path, $Text, (New-Object System.Text.UTF8Encoding($false)))
}

function Read-PrevLatest {
  if (-not (Test-Path -LiteralPath $LatestPath)) { return $null }
  try { return (Get-Content -LiteralPath $LatestPath -Raw -Encoding UTF8 | ConvertFrom-Json) }
  catch { return $null }
}

function Invoke-NvidiaSmi([string[]]$QueryFields) {
  $queryArg = '--query-gpu=' + ($QueryFields -join ',')
  if ($HistoryOnly) {
    $p = New-Object Diagnostics.Process
    try {
      $p.StartInfo.FileName = (Get-Command nvidia-smi -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
      $p.StartInfo.Arguments = "$queryArg --format=csv,noheader,nounits"
      $p.StartInfo.UseShellExecute = $false
      $p.StartInfo.CreateNoWindow = $true
      $p.StartInfo.RedirectStandardOutput = $true
      $p.StartInfo.RedirectStandardError = $true
      [void]$p.Start()
      $stdout = $p.StandardOutput.ReadToEndAsync()
      $stderr = $p.StandardError.ReadToEndAsync()
      if (-not $p.WaitForExit(3000)) {
        try { $p.Kill(); [void]$p.WaitForExit(1000) } catch {}
        return @{ ok = $false; text = ''; exitCode = 124 }
      }
      if (-not $stdout.IsCompleted -or -not $stderr.IsCompleted) {
        return @{ ok = $false; text = ''; exitCode = 125 }
      }
      return @{ ok = ($p.ExitCode -eq 0); text = $stdout.GetAwaiter().GetResult(); exitCode = $p.ExitCode }
    } catch { return @{ ok = $false; text = ''; exitCode = 1 } }
    finally { $p.Dispose() }
  }
  $out = & nvidia-smi $queryArg '--format=csv,noheader,nounits' 2>&1
  $code = $LASTEXITCODE
  return @{ ok = ($code -eq 0); text = ($out | Out-String); exitCode = $code }
}

function Get-GpuSection {
  $full = @(
    'index','name','driver_version','temperature.gpu','temperature.memory',
    'power.draw','power.limit','power.max_limit','enforced.power.limit',
    'pstate','clocks.sm','clocks.mem','clocks.gr',
    'utilization.gpu','utilization.memory','memory.used','memory.total','fan.speed',
    'clocks_event_reasons.active','clocks_event_reasons.gpu_idle',
    'clocks_event_reasons.applications_clocks_setting','clocks_event_reasons.sw_power_cap',
    'clocks_event_reasons.hw_slowdown','clocks_event_reasons.hw_thermal_slowdown',
    'clocks_event_reasons.hw_power_brake_slowdown','clocks_event_reasons.sw_thermal_slowdown',
    'clocks_event_reasons.sync_boost'
  )
  $basic = @(
    'index','name','driver_version','temperature.gpu','power.draw','power.limit',
    'pstate','clocks.sm','clocks.mem','utilization.gpu','memory.used','memory.total','fan.speed'
  )
  if ($HistoryOnly) { $full += 'pci.bus_id'; $basic += 'pci.bus_id' }

  $smiPresent = [bool](Get-Command nvidia-smi -ErrorAction SilentlyContinue)
  if (-not $smiPresent) {
    return @{ smiPresent = $false; smiOk = $false; fieldSet = 'none'
              error = 'nvidia-smi not on PATH'; gpus = @(); stderrText = '' }
  }
  $r = Invoke-NvidiaSmi $full
  $fieldSet = 'full'
  if (-not $r.ok -and $r.exitCode -ne 124) { $r = Invoke-NvidiaSmi $basic; $fieldSet = 'basic' }
  if (-not $r.ok) {
    return @{ smiPresent = $smiPresent; smiOk = $false; fieldSet = $fieldSet
              error = (Cut (($r.text -replace '\s+', ' ').Trim()) 200); gpus = @(); stderrText = $r.text
              timedOut = ($r.exitCode -eq 124) }
  }

  # ECC query is optional (GeForce reports N/A); kept separate so a reject never kills the main query.
  $ecc = if (-not $HistoryOnly) { Invoke-NvidiaSmi @('index','ecc.errors.uncorrected.aggregate') }
  $eccMap = @{}
  if ($ecc.ok) {
    foreach ($line in ($ecc.text -split "`r?`n")) {
      $parts = $line -split ',\s*'
      if ($parts.Count -ge 2) { $eccMap[$parts[0].Trim()] = $parts[1].Trim() }
    }
  }

  $fields = if ($fieldSet -eq 'full') { $full } else { $basic }
  $gpus = @()
  foreach ($line in ($r.text -split "`r?`n")) {
    if ([string]::IsNullOrWhiteSpace($line)) { continue }
    $v = $line -split ',\s*'
    $g = [ordered]@{}
    for ($i = 0; $i -lt $fields.Count -and $i -lt $v.Count; $i++) { $g[$fields[$i]] = $v[$i].Trim() }
    $ix = [string]$g['index']
    $g['ecc.errors.uncorrected.aggregate'] = if ($eccMap.ContainsKey($ix)) { $eccMap[$ix] } else { 'not_observed' }
    $gpus += $g
  }
  return @{ smiPresent = $true; smiOk = $true; fieldSet = $fieldSet
            error = $null; gpus = $gpus; stderrText = $r.text }
}

function Get-OllamaSection([int[]]$Ports, $PrevPorts) {
  $prevFail = @{}
  if ($PrevPorts) { foreach ($p in @($PrevPorts)) { $prevFail[[string]$p.port] = [int]$p.consecutiveFailures } }
  $rows = @()
  foreach ($port in $Ports) {
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $row = [ordered]@{ port = $port; ok = $false; latencyMs = $null; version = $null
                       error = $null; errorKind = $null; consecutiveFailures = 0 }
    try {
      $resp = Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:$port/api/version" -TimeoutSec $OllamaTimeoutSec
      $sw.Stop()
      $row.ok = $true; $row.latencyMs = [int]$sw.ElapsedMilliseconds
      if ($resp -and $resp.version) { $row.version = [string]$resp.version }
    } catch {
      $sw.Stop()
      $row.latencyMs = [int]$sw.ElapsedMilliseconds
      $msg = $_.Exception.Message
      $row.error = (Cut ($msg -replace '\s+', ' ').Trim() 160)
      if ($msg -match 'timed out|timeout') { $row.errorKind = 'timeout' }
      elseif ($msg -match 'refused|connect') { $row.errorKind = 'connect_failed' }
      else { $row.errorKind = 'http_or_other' }
    }
    $key = [string]$port
    $row.consecutiveFailures = if ($row.ok) { 0 } elseif ($prevFail.ContainsKey($key)) { [int]$prevFail[$key] + 1 } else { 1 }
    $rows += $row
  }
  return $rows
}

function Get-EventSection([datetime]$since, $PrevNewestUtc) {
  $section = [ordered]@{ lookbackHours = $EventLookbackHours; providers = @(); kernelPower41Count = 0
                         newestSeenUtc = $null; newErrorCount = 0; newErrors = @(); status = 'ok' }
  $prevSeen = $null
  if ($PrevNewestUtc) { try { $prevSeen = [datetime]::Parse($PrevNewestUtc).ToUniversalTime() } catch { $prevSeen = $null } }

  $all = @()
  foreach ($prov in @('nvlddmkm', 'Display')) {
    try {
      $ev = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = $prov; StartTime = $since } -MaxEvents 200 -ErrorAction Stop)
      $all += $ev
    } catch {
      # "No events found" is the common case; any failure is informational only.
      if ($_.Exception.Message -notmatch 'No events were found') {
        $section.providers += @{ provider = $prov; queryNote = (Cut ($_.Exception.Message -replace '\s+', ' ').Trim() 140) }
      }
    }
  }
  # Kernel-Power 41 (unexpected power loss) folds into the same new-error path.
  try {
    $kp = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-Kernel-Power'; Id = 41; StartTime = $since } -MaxEvents 20 -ErrorAction Stop)
    $section.kernelPower41Count = $kp.Count
    $all += $kp
  } catch { $section.kernelPower41Count = 0 }
  $all = @($all | Where-Object { $_.Level -le 3 } | Sort-Object TimeCreated)

  $byProv = @{}
  foreach ($e in $all) {
    $k = $e.ProviderName + '|' + $e.LevelDisplayName
    if (-not $byProv.ContainsKey($k)) { $byProv[$k] = @{ provider = $e.ProviderName; level = $e.LevelDisplayName; count = 0; newestUtc = $null; ids = @() } }
    $byProv[$k].count++
    $byProv[$k].ids += $e.Id
    $et = $e.TimeCreated.ToUniversalTime()
    if (-not $byProv[$k].newestUtc -or $et -gt [datetime]::Parse($byProv[$k].newestUtc)) { $byProv[$k].newestUtc = (Iso $et) }
    if (-not $section.newestSeenUtc -or $et -gt [datetime]::Parse($section.newestSeenUtc)) { $section.newestSeenUtc = (Iso $et) }
    $isErr = ($e.Level -le 2)
    $isNew = ($null -eq $prevSeen -and $et -ge (UtcNow).AddMinutes(-$RecentEventMinutes)) -or
             ($null -ne $prevSeen -and $et -gt $prevSeen)
    if ($isErr -and $isNew) {
      $section.newErrorCount++
      if ($section.newErrors.Count -lt 10) {
        $section.newErrors += @{ provider = $e.ProviderName; id = $e.Id; level = $e.LevelDisplayName
                                 timeUtc = (Iso $e.TimeCreated); message = (Cut ($e.Message -replace '\s+', ' ').Trim() 160) }
      }
    }
  }
  foreach ($k in $byProv.Keys) { $section.providers += $byProv[$k] }
  return $section
}

function Get-Hypotheses($anoms, $gpu, $events) {
  $h = @{}
  $ids = @($anoms | ForEach-Object { $_.id })
  if ($ids -contains 'hw_power_brake_slowdown_active' -or $ids -contains 'hw_slowdown_active' -or $ids -contains 'sw_power_cap_active') {
    $h['power_peak_or_limit'] = 'clock event reason shows power/hw brake or cap active; peak draw may exceed what PSU/limit absorbs'
  }
  if ($ids -contains 'smi_error_text' -or $ids -contains 'new_error_events' -or $ids -contains 'smi_failed' -or $ids -contains 'smi_missing') {
    $h['psu_or_wiring'] = 'gpu lost/reset/Xid-style signal can follow marginal power delivery or cabling'
    $h['driver'] = 'driver stack errors or smi failure can also come from driver/firmware state'
  }
  if ($events -and $events.kernelPower41Count -gt 0) {
    $h['psu_or_wiring'] = 'Kernel-Power 41 (unexpected power loss) in lookback window strengthens power-side suspicion'
  }
  if ($ids -contains 'ollama_timeout_streak' -and $h.Count -eq 0) {
    $h['unknown'] = 'only Ollama timeouts observed; may be service-level, not GPU hardware'
  }
  if ($h.Count -eq 0) { $h['unknown'] = 'signal does not map cleanly to a single subsystem' }
  $list = @()
  foreach ($k in @('power_peak_or_limit','psu_or_wiring','driver','unknown')) {
    if ($h.ContainsKey($k)) { $list += [ordered]@{ id = $k; confidence = 'low'; rationale = $h[$k] } }
  }
  return $list
}

function Write-HandoffLatest($report) {
  $lines = @()
  $lines += '# rtx3090-watch - LATEST ALERT'
  $lines += ''
  $lines += "- atUtc: $($report.generatedAtUtc)  machine: $($report.machine)"
  $lines += "- anomalies: " + (@($report.anomalies | ForEach-Object { $_.id }) -join ', ')
  if ($report.gpu.smiOk -and $report.gpu.target) {
    $t = $report.gpu.target
    $lines += "- gpu: $($t.name) idx=$($t.index) driver=$($t.driver_version) temp=$($t.'temperature.gpu')C power=$($t.'power.draw')W/limit=$($t.'power.limit')W pstate=$($t.pstate) sm=$($t.'clocks.sm')MHz fan=$($t.'fan.speed')%"
    if ($t.'clocks_event_reasons.active') { $lines += "- clockEventReasons.active: $($t.'clocks_event_reasons.active')" }
  } else {
    $lines += "- gpu: smi unavailable (see alert json)"
  }
  $o = @($report.ollama.ports | ForEach-Object { if ($_.ok) { "$($_.port) ok $($_.latencyMs)ms" } else { "$($_.port) fail x$($_.consecutiveFailures) ($($_.errorKind))" } })
  $lines += "- ollama: " + ($o -join ' / ')
  $lines += "- hypotheses (confidence=low; 2026-09 power issue RESOLVED via aux PSU feed - new anomaly hypotheses only):"
  foreach ($h in @($report.hypotheses)) { $lines += "  - $($h.id): $($h.rationale)" }
  $lines += ''
  $lines += "- context: userPowerLimitPercent=$($report.notes.userPowerLimitPercent), experiment=$($report.notes.experiment)"
  $lines += "- rules: no automatic PL/clock/PSU change; do not block normal LLM/bench load; do not assert a cause."
  $lines += "- evidence: var/debug/rtx3090-watch/$($report.alertFile) and latest.json"
  Write-Utf8Text -Path $HandoffMd -Text ($lines -join "`r`n")
}

function Get-HistoryNumber($Value) {
  $n = [double]0
  if ($Value -match '^-?[0-9]+(?:\.[0-9]+)?$' -and
      [double]::TryParse([string]$Value, [Globalization.NumberStyles]::Float,
        [Globalization.CultureInfo]::InvariantCulture, [ref]$n)) { return $n }
  return $null
}

function Get-WatchHistorySample($Gpu, $HostBootUtc, $CpuPercent, $Processes, $Events) {
  $targets = @($Gpu.gpus | Where-Object { $_ -and $_['name'] -match $TargetGpuMatch })
  $target = if ($targets.Count -eq 1) { $targets[0] }
  $readings = $null
  if ($target) {
    $reasons = [ordered]@{}
    foreach ($reason in @('hw_thermal_slowdown','sw_thermal_slowdown','hw_power_brake_slowdown','sw_power_cap')) {
      $flag = $target["clocks_event_reasons.$reason"]
      $reasons[$reason] = if ($flag -eq 'Active') { $true } elseif ($flag -eq 'Not Active') { $false } else { $null }
    }
    $readings = [ordered]@{
      pciBusId = $(if ($target['pci.bus_id'] -match '^[0-9a-f]{4,8}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]$') { $target['pci.bus_id'] })
      tempC = Get-HistoryNumber $target['temperature.gpu']
      memoryTempC = Get-HistoryNumber $target['temperature.memory']
      powerW = Get-HistoryNumber $target['power.draw']
      powerLimitW = Get-HistoryNumber $target['power.limit']
      utilizationPct = Get-HistoryNumber $target['utilization.gpu']
      memoryMiB = Get-HistoryNumber $target['memory.used']
      fanPct = Get-HistoryNumber $target['fan.speed']
      reasons = $reasons
    }
  }
  $status = if (-not $Gpu.smiPresent) { 'smi-missing' } elseif ($Gpu.timedOut) { 'smi-timeout' }
    elseif (-not $Gpu.smiOk) { 'smi-error' } elseif (-not $target) { 'target-unobserved' } else { 'observed' }
  [ordered]@{
    schemaVersion = 'awx.rtx3090-history.v1'; atUtc = (Iso (UtcNow)); bootUtc = $HostBootUtc
    cpuPct = $CpuPercent; processImageCounts = $Processes; gpuStatus = $status
    gpu = $readings; systemEvents = $Events
  }
}

function Write-WatchHistory($Sample) {
  $path = Join-Path $WatchDir 'history.jsonl'
  $previous = Join-Path $WatchDir 'history.previous.jsonl'
  $lock = Join-Path $WatchDir 'history-write.lock'
  foreach ($p in @($WatchDir, $path, $previous, $lock)) {
    if ((Test-Path -LiteralPath $p) -and
        ((Get-Item -LiteralPath $p -Force -ErrorAction Stop).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
      throw 'history-reparse-point'
    }
  }
  $bytes = [Text.Encoding]::UTF8.GetBytes(($Sample | ConvertTo-Json -Depth 7 -Compress) + "`n")
  if ($bytes.Length -gt 16KB) { throw 'history-record-too-large' }
  $writer = [IO.File]::Open($lock, 'OpenOrCreate', 'Write', 'None')
  try {
    $stream = [IO.File]::Open($path, 'OpenOrCreate', 'ReadWrite', 'Read')
    try {
      if ($stream.Length) {
        [void]$stream.Seek(-1, 'End')
        if ($stream.ReadByte() -ne 10) {
          # A power cut can leave a partial final append. Keep completed rows.
          $count = [int][Math]::Min($stream.Length, 16KB)
          $start = $stream.Length - $count
          $tail = New-Object byte[] $count
          $stream.Position = $start
          if ($stream.Read($tail, 0, $count) -ne $count) { throw 'history-tail-unreadable' }
          $last = [Array]::LastIndexOf($tail, [byte]10)
          if ($last -lt 0 -and $start -gt 0) { throw 'history-tail-too-large' }
          $end = $start + $last + 1
          $stream.SetLength($end)
          $stream.Position = $end
        }
      }
      if ($stream.Length + $bytes.Length -gt 4MB) {
        $stream.Flush($true)
        $stream.Dispose()
        $stream = $null
        Move-Item -LiteralPath $path -Destination $previous -Force -ErrorAction Stop
        $stream = [IO.File]::Open($path, 'CreateNew', 'ReadWrite', 'Read')
      }
      $stream.Write($bytes, 0, $bytes.Length)
      $stream.Flush($true)
    } finally { if ($stream) { $stream.Dispose() } }
  } finally { $writer.Dispose() }
}

function Get-HistorySystemEvents {
  $since = (Get-Date).AddHours(-24)
  $providers = [ordered]@{
    'Microsoft-Windows-Kernel-Power' = 41; 'Display' = 4101
    'nvlddmkm' = $null; 'Microsoft-Windows-WHEA-Logger' = $null
  }
  $coverage = [ordered]@{}
  $events = @(foreach ($provider in $providers.Keys) {
    $filter = @{ LogName='System'; StartTime=$since; ProviderName=$provider }
    if ($null -ne $providers[$provider]) { $filter.Id = $providers[$provider] }
    try {
      $records = @(Get-WinEvent -FilterHashtable $filter -MaxEvents 12 -ErrorAction Stop)
      $coverage[$provider] = 'observed'
      foreach ($record in $records) {
        @{ provider=$provider; id=$record.Id; atUtc=(Iso $record.TimeCreated) }
      }
    } catch {
      $coverage[$provider] = if ($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound*') { 'observed' } else { 'unavailable' }
    }
  })
  return @{ coverage=$coverage; events=@($events | Sort-Object { $_.atUtc } -Descending | Select-Object -First 12) }
}

function Invoke-WatchHistory {
  $boot = $null
  try { $boot = Iso (Get-CimInstance Win32_OperatingSystem -OperationTimeoutSec 3 -ErrorAction Stop).LastBootUpTime } catch {}
  for ($i = 0; $i -lt $MaxSamples; $i++) {
    $cpu = $null; $processes = $null
    try {
      $cpu = (Get-CimInstance Win32_Processor -OperationTimeoutSec 3 -ErrorAction Stop |
        Measure-Object -Property LoadPercentage -Average).Average
    } catch {}
    try {
      $names = @('codex','devin','python','pythonw','node','powershell','pwsh','ollama')
      $snapshot = @(Get-Process -ErrorAction Stop | Where-Object ProcessName -in $names)
      $processes = [ordered]@{}
      foreach ($name in $names) { $processes[$name] = @($snapshot | Where-Object ProcessName -eq $name).Count }
    } catch {}
    $system = Get-HistorySystemEvents
    $sample = Get-WatchHistorySample (Get-GpuSection) $boot $cpu $processes $system.events
    $sample['systemEventCoverage'] = $system.coverage
    Write-WatchHistory $sample
    Write-Host "[rtx3090-history] $($sample.atUtc) gpu=$($sample.gpuStatus) sample=$($i+1)"
    if ($IntervalSeconds -le 0 -or $i -eq $MaxSamples - 1) { break }
    Start-Sleep -Seconds $IntervalSeconds
  }
}

function Invoke-WatchPass {
  $now = UtcNow
  $prev = Read-PrevLatest
  $prevPorts = $null; $prevNewest = $null; $prevSignature = ''; $prevAlertAt = $null; $runCount = 0
  if ($prev) {
    $prevPorts = $prev.ollama.ports
    if ($prev.events) { $prevNewest = $prev.events.newestSeenUtc }
    if ($prev.alertSignature) { $prevSignature = [string]$prev.alertSignature }
    if ($prev.lastAlertAtUtc) { try { $prevAlertAt = [datetime]::Parse([string]$prev.lastAlertAtUtc).ToUniversalTime() } catch { $prevAlertAt = $null } }
    if ($prev.runCount) { $runCount = [int]$prev.runCount }
  }

  $gpu = Get-GpuSection
  $ollamaPorts = Get-OllamaSection -Ports $OllamaPorts -PrevPorts $prevPorts
  $events = Get-EventSection -since ($now.AddHours(-$EventLookbackHours)) -PrevNewestUtc $prevNewest

  $target = $null
  foreach ($g in @($gpu.gpus)) { if ([string]$g.name -match $TargetGpuMatch) { $target = $g; break } }
  if (-not $target -and $gpu.gpus.Count -gt 0) { $target = $gpu.gpus[0] }
  $gpu['target'] = $target

  $anoms = @()
  if (-not $gpu.smiPresent) { $anoms += @{ id = 'smi_missing'; detail = 'nvidia-smi binary not found' } }
  elseif (-not $gpu.smiOk) { $anoms += @{ id = 'smi_failed'; detail = $gpu.error } }
  if ($gpu.stderrText -match '(?i)(lost|has fallen off|xid|ERR!|reset)') {
    $anoms += @{ id = 'smi_error_text'; detail = (Cut (($gpu.stderrText -replace '\s+', ' ').Trim()) 160) }
  }
  if ($target) {
    foreach ($r in @('hw_slowdown','hw_power_brake_slowdown','sw_power_cap','hw_thermal_slowdown','sw_thermal_slowdown')) {
      $key = "clocks_event_reasons.$r"
      if ($target.Contains($key) -and $target[$key] -eq 'Active') {
        $anoms += @{ id = "$($r)_active"; detail = "$key=$($target[$key])" }
      }
    }
  }
  if ($events.newErrorCount -gt 0) {
    $anoms += @{ id = 'new_error_events'; detail = "new Level<=2 system events (nvlddmkm/Display/Kernel-Power41): $($events.newErrorCount)" }
  }
  $streakPorts = @($ollamaPorts | Where-Object { -not $_.ok -and $_.consecutiveFailures -ge $OllamaFailThreshold })
  if ($streakPorts.Count -gt 0) {
    $anoms += @{ id = 'ollama_timeout_streak'; detail = (@($streakPorts | ForEach-Object { "$($_.port):x$($_.consecutiveFailures)($($_.errorKind))" }) -join ' ') }
  }

  $signature = (@($anoms | ForEach-Object { $_.id }) | Sort-Object) -join '|'
  $isAlert = ($anoms.Count -gt 0)
  $suppressed = $false; $alertFile = $null; $lastAlertAt = $null
  if ($isAlert) {
    $recentSame = ($signature -eq $prevSignature -and $prevAlertAt -and ((UtcNow) - $prevAlertAt).TotalMinutes -lt $AlertCooldownMinutes)
    if ($recentSame) { $suppressed = $true; $lastAlertAt = (Iso $prevAlertAt) }
    else {
      $stamp = $now.ToString('yyyyMMdd-HHmmss')
      $alertFile = "alert-$stamp.json"
      $lastAlertAt = (Iso $now)
    }
  }

  $report = [ordered]@{
    schemaVersion   = $script:SchemaVersion
    machine         = $env:COMPUTERNAME
    generatedAtUtc  = (Iso $now)
    runCount        = ($runCount + 1)
    status          = if ($isAlert) { 'alert' } else { 'ok' }
    gpu             = $gpu
    ollama          = @{ ports = $ollamaPorts; timeoutSec = $OllamaTimeoutSec; failThreshold = $OllamaFailThreshold }
    events          = $events
    anomalies       = $anoms
    hypotheses      = (Get-Hypotheses $anoms $gpu $events)
    alertSignature  = $signature
    alertFile       = $alertFile
    alertSuppressed = $suppressed
    lastAlertAtUtc  = $lastAlertAt
    notes           = [ordered]@{
      cause                 = 'resolved_2026_09_aux_psu_feed'
      userPowerLimitPercent = 90
      experiment            = 'power_limit_first_then_consider_psu (ended; resolved via dedicated aux PSU feed)'
      guidance              = 'hypotheses only for new anomalies; never change PL/clocks/PSU automatically; never block normal GPU load; RTX 3090 is primary local GPU - prefer local first'
    }
    paths           = @{ latest = 'var/debug/rtx3090-watch/latest.json'; alerts = 'var/debug/rtx3090-watch/'; handoff = 'data/agent-handoff/rtx3090-watch/LATEST.md' }
  }

  if ($isAlert) {
    # 사고 플래그 갱신 — 읽기 전용 관측 + var/incident/gpu.json 플래그만 씀.
    # gpu_incident probe 실패/exit3이 감시 결과에 영향을 주지 않는다.
    try {
      $incScript = Join-Path $RootResolved 'scripts\gpu_incident.py'
      if (Test-Path -LiteralPath $incScript) {
        $null = & python -B $incScript probe 2>&1
        $report['incident'] = [ordered]@{ probe = 'scripts/gpu_incident.py probe'
                                          exitCode = $LASTEXITCODE }
      }
    } catch {
      $report['incident'] = [ordered]@{ probe = 'scripts/gpu_incident.py probe'
                                       error = (Cut $_.Exception.Message 120) }
    }
  }
  Write-Utf8Json -Path $LatestPath -Obj $report
  if ($isAlert -and -not $suppressed) {
    Write-Utf8Json -Path (Join-Path $WatchDir $alertFile) -Obj $report
    Write-HandoffLatest $report
  }
  return $report
}

# ---- main ----
try {
  [void][IO.Directory]::CreateDirectory($WatchDir)
  if ($HistoryOnly) {
    if ($IntervalSeconds -gt 0 -and $IntervalSeconds -lt 30) { exit 2 }
    Invoke-WatchHistory
    exit 0
  }
  [void][IO.Directory]::CreateDirectory($HandoffDir)
  do {
    $rep = Invoke-WatchPass
    $tag = if ($rep.status -eq 'alert') { 'ALERT' } else { 'OK' }
    $gpuLine = 'smi=unavailable'
    if ($rep.gpu.smiOk -and $rep.gpu.target) {
      $t = $rep.gpu.target
      $gpuLine = "$($t.name) temp=$($t.'temperature.gpu')C power=$($t.'power.draw')/$($t.'power.limit')W $($t.pstate)"
    }
    Write-Host ("[rtx3090-watch][{0}] {1} | {2} | anomalies={3} | latest={4}" -f $tag, $rep.generatedAtUtc, $gpuLine, (@($rep.anomalies | ForEach-Object { $_.id }) -join ','), $LatestPath)
    if ($rep.alertFile) { Write-Host "[rtx3090-watch] alert written: $WatchDir\$($rep.alertFile) + $HandoffMd" }
    elseif ($rep.alertSuppressed) { Write-Host "[rtx3090-watch] alert suppressed (same signature within cooldown)" }
    if ($IntervalSeconds -le 0) { break }
    Start-Sleep -Seconds $IntervalSeconds
  } while ($true)
  exit ($(if ($rep.status -eq 'alert') { 3 } else { 0 }))
} catch {
  Write-Host "[rtx3090-watch][ERROR] $($_.Exception.Message)"
  exit 1
}
