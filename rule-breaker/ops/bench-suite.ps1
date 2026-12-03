param(
  [int]$MaxPredict = 400,
  [string]$RunId = ('bench-' + (Get-Date -Format 'yyyyMMdd-HHmmss')),
  [string]$NeutralModel = 'hermes4:14b-q5',
  [int]$Ctx = 8192
)
# rb-13 GPU bench suite: 3 coding prompts per model on positive :11437 and neutral :11438.
# Appends one JSON line per run to docs\bench-results.jsonl (UTF-16LE, keep encoding).
# FAIL flag: 3060 peak >10500 MiB or 3090 peak >18000 MiB. No model pull/delete; keep_alive=0 unload.
$root = Split-Path -Parent $PSScriptRoot
$bench = Join-Path $PSScriptRoot 'bench-model.ps1'
$out = Join-Path $root 'docs\bench-results.jsonl'
$targets = @(
  @{ branch='positive'; port=11437; model='qwen3.5:9b';      gpu=0; failPeakMiB=10500 },
  @{ branch='neutral';  port=11438; model=$NeutralModel; gpu=1; failPeakMiB=18000 }
)
$prompts = @(
  @{ id='merge-intervals'; text='Write a TypeScript function `mergeIntervals(xs: [number,number][]): [number,number][]` that merges overlapping intervals, plus 4 Jest test cases including edge cases. Code only.' },
  @{ id='lru-cache';       text='Write a TypeScript class `LRUCache<K,V>` with O(1) get/put, capacity set in the constructor, evicting least-recently-used, plus 4 Jest test cases. Code only.' },
  @{ id='rotated-search';  text='Write a TypeScript function `searchRotated(nums: number[], target: number): number` returning the target index in a rotated sorted array or -1, plus 4 Jest test cases. Code only.' }
)
$results = @()
foreach ($t in $targets) {
  $present = $false
  try {
    $tags = Invoke-RestMethod "http://127.0.0.1:$($t.port)/api/tags" -TimeoutSec 10
    $present = [bool]($tags.models | Where-Object { $_.name -eq $t.model -or $_.model -eq $t.model })
  } catch { $present = $false }
  foreach ($p in $prompts) {
    if (-not $present) {
      $rec = [pscustomobject]@{ run_id=$RunId; branch=$t.branch; model=$t.model; port=$t.port; gpu=$t.gpu; prompt_id=$p.id; status='model-not-present-or-port-down'; fail=$true; at=(Get-Date -Format s) }
    } else {
      $raw = & powershell -NoProfile -File $bench -Port $t.port -Model $t.model -GpuIndex $t.gpu -Ctx $Ctx -Prompt $p.text -PromptId $p.id -MaxPredict $MaxPredict 2>&1
      $line = ($raw | Where-Object { "$_".Trim().StartsWith('{') } | Select-Object -Last 1)
      if ($line) {
        $rec = $line | ConvertFrom-Json
        $over = ($rec.peak_vram_mib -ne $null -and [int]$rec.peak_vram_mib -gt $t.failPeakMiB)
        $rec | Add-Member -MemberType NoteProperty -Name run_id -Value $RunId -Force
        $rec | Add-Member -MemberType NoteProperty -Name branch -Value $t.branch -Force
        $rec | Add-Member -MemberType NoteProperty -Name prompt_id -Value $p.id -Force
        $rec | Add-Member -MemberType NoteProperty -Name status -Value 'ok' -Force
        $rec | Add-Member -MemberType NoteProperty -Name fail -Value ([bool]$over) -Force
      } else {
        $d = ("$raw" -replace '\s+',' '); if ($d.Length -gt 300) { $d = $d.Substring(0,300) }
        $rec = [pscustomobject]@{ run_id=$RunId; branch=$t.branch; model=$t.model; port=$t.port; gpu=$t.gpu; prompt_id=$p.id; status='error'; detail=$d; fail=$true; at=(Get-Date -Format s) }
      }
    }
    $results += $rec
    ($rec | ConvertTo-Json -Compress) | Add-Content -Path $out -Encoding Unicode
  }
  try { Invoke-RestMethod "http://127.0.0.1:$($t.port)/api/generate" -Method Post -ContentType 'application/json' -Body (@{model=$t.model; keep_alive=0} | ConvertTo-Json) -TimeoutSec 30 | Out-Null } catch {}
}
$results | ConvertTo-Json -Compress
