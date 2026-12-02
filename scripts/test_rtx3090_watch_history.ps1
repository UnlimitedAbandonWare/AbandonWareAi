#requires -Version 5.1
$ErrorActionPreference = 'Stop'
$t = $null; $e = $null
$source = Join-Path $PSScriptRoot 'rtx3090_health_watch.ps1'
$ast = [Management.Automation.Language.Parser]::ParseFile($source, [ref]$t, [ref]$e)
if ($e.Count) { throw 'watch parser failed' }
foreach ($name in @('UtcNow','Iso','Get-HistoryNumber','Get-WatchHistorySample','Write-WatchHistory','Get-HistorySystemEvents')) {
  $f = $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }, $true)
  if (-not $f) { throw "missing function: $name" }
  . ([scriptblock]::Create($f.Extent.Text))
}
$predicate = $ast.Find({ param($n)
  $n -is [Management.Automation.Language.BinaryExpressionAst] -and
  $n.Left.Extent.Text -eq '$target[$key]' -and $n.Right.Extent.Text -match 'active'
}, $true)
if (-not $predicate) { throw 'legacy throttle predicate missing' }
$key = 'clock'; $target = @{ clock='Not Active' }
if (& ([scriptblock]::Create($predicate.Extent.Text))) { throw 'inactive reported as active' }
$target.clock = 'Active'
if (-not (& ([scriptblock]::Create($predicate.Extent.Text)))) { throw 'active signal lost' }

function Get-WinEvent {
  [CmdletBinding()]
  param([hashtable]$FilterHashtable, [int]$MaxEvents)
  if ($MaxEvents -ne 12) { throw 'unbounded event query' }
  if ($FilterHashtable.ProviderName -eq 'nvlddmkm') { Write-Error 'unavailable' -ErrorId NoMatchingProvidersFound }
  elseif ($FilterHashtable.ProviderName -eq 'Microsoft-Windows-WHEA-Logger') { Write-Error 'empty' -ErrorId NoMatchingEventsFound }
  else { [pscustomobject]@{ Id=$FilterHashtable.Id; TimeCreated=(Get-Date) } }
}
$system = Get-HistorySystemEvents
if (@($system.events).Count -ne 2 -or 41 -notin $system.events.id -or 4101 -notin $system.events.id -or
    $system.coverage.nvlddmkm -ne 'unavailable' -or $system.coverage['Microsoft-Windows-WHEA-Logger'] -ne 'observed') {
  throw 'optional provider masked evidence or empty coverage'
}

$TargetGpuMatch = '3090'
$WatchDir = Join-Path ([IO.Path]::GetTempPath()) ('awx-rtxhistory-' + [guid]::NewGuid().ToString('n'))
[void][IO.Directory]::CreateDirectory($WatchDir)
try {
  $g = @{ name='NVIDIA GeForce RTX 3090'; 'pci.bus_id'='00000000:0A:00.0'
    'temperature.gpu'='30'; 'temperature.memory'='[N/A]'; 'power.draw'='10.84'
    'clocks_event_reasons.hw_thermal_slowdown'='Not Active'
    'clocks_event_reasons.hw_power_brake_slowdown'='Active'
    'private'='PRIVATE_CANARY' }
  $first = Get-WatchHistorySample @{ smiPresent=$true; smiOk=$true; gpus=@($g) } 'boot-1' 90 @{ node=3 } @()
  if ($first.gpuStatus -ne 'observed' -or $first.gpu.tempC -ne 30 -or $first.gpu.powerW -ne 10.84 -or
      $null -ne $first.gpu.memoryTempC -or $first.gpu.reasons.hw_thermal_slowdown -ne $false -or
      $first.gpu.reasons.hw_power_brake_slowdown -ne $true) { throw 'incorrect GPU observation' }
  $second = Get-WatchHistorySample @{ smiPresent=$true; smiOk=$true; gpus=@(@{ name='RTX 3060' }) } 'boot-2' $null $null @()
  if ($second.gpuStatus -ne 'target-unobserved' -or $null -ne $second.gpu) { throw 'substituted other GPU' }
  Write-WatchHistory $first
  $path = Join-Path $WatchDir 'history.jsonl'
  [IO.File]::AppendAllText($path, '{"torn":')
  Write-WatchHistory $second
  $lines = @(Get-Content -LiteralPath $path)
  if ($lines.Count -ne 2 -or ($lines[0] | ConvertFrom-Json).bootUtc -ne 'boot-1' -or
      ($lines[1] | ConvertFrom-Json).bootUtc -ne 'boot-2' -or $lines[0] -match 'PRIVATE_CANARY') {
    throw 'history did not preserve independent records'
  }
  $locked = [IO.File]::Open((Join-Path $WatchDir 'history-write.lock'), 'Open', 'Write', 'None')
  $blocked = $false
  try { Write-WatchHistory $first } catch { $blocked = $true } finally { $locked.Dispose() }
  if (-not $blocked -or @(Get-Content -LiteralPath $path).Count -ne 2) { throw 'overlap was not fenced' }
  $line = '{"fixture":"' + ('x' * 1024) + '"}' + [char]10
  $valid = $line * [int][Math]::Ceiling(4MB / $line.Length)
  [IO.File]::WriteAllText($path, $valid + '{"torn":')
  Write-WatchHistory $second
  $previous = Join-Path $WatchDir 'history.previous.jsonl'
  if ((Get-Item -LiteralPath $previous).Length -ne $valid.Length -or
      (Get-Content -LiteralPath $previous -Tail 1 | ConvertFrom-Json).fixture.Length -ne 1024 -or
      (Get-Content -LiteralPath $path -Raw | ConvertFrom-Json).bootUtc -ne 'boot-2') { throw 'rotation failed' }
  Write-Output 'PASS throttle; missing GPU; independent event providers; two boot records; torn row; privacy; writer exclusion; rotation'
} finally {
  foreach ($name in @('history.jsonl','history.previous.jsonl','history-write.lock')) {
    $file = Join-Path $WatchDir $name
    if (Test-Path -LiteralPath $file -PathType Leaf) { Remove-Item -LiteralPath $file }
  }
  Remove-Item -LiteralPath $WatchDir
}
