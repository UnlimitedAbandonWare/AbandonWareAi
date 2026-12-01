# pex chain (Grok Bot 2026-11-09): wait for the 10 Devin pex lanes, then Codex B (integrate) -> Codex C (verify+commit).
param([int]$DeadlineMin = 300, [int]$PollSec = 120)
$ErrorActionPreference = 'Continue'
$pex   = 'C:\AbandonWare\demo-1\demo-1\src\proc-toolkit\pex'
$cd    = 'C:\Users\nninn\grokbot-tools\codex-dispatch\codex_dispatch.ps1'
$dl    = 'C:\AbandonWare\demo-1\demo-1\src\proc-toolkit\pex\_integration\briefs'
$log   = Join-Path $pex '_integration\chain.log'
New-Item -ItemType Directory (Split-Path $log) -Force | Out-Null
function L($m){ $l = "[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m; Add-Content -LiteralPath $log -Value $l -Encoding UTF8 }
$lanes = 'collect','tree','ports','loops','diff','gitstate','redact','guard','modules','cli'
$start = Get-Date
L "chain start pid=$PID deadline=${DeadlineMin}m"
while ($true) {
  $done = @($lanes | Where-Object { Test-Path (Join-Path $pex "$_\RESULT.json") })
  $live = @(Get-CimInstance Win32_Process -Filter "Name='devin.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match 'PASTE_DEVIN_pex-' })
  $ranDirs = @(Get-ChildItem 'C:\Users\nninn\grokbot-tools\devin-dispatch\runs' -Directory -Filter '*PASTE_DEVIN_pex-*' -ErrorAction SilentlyContinue)
  L ("lanes with RESULT.json {0}/10 [{1}] | pex devin live={2} runDirs={3}" -f $done.Count, ($done -join ','), $live.Count, $ranDirs.Count)
  if ($done.Count -ge 10) { break }
  if ($ranDirs.Count -ge 10 -and $live.Count -eq 0) { L 'all 10 dispatched and none live -> proceed (missing lanes will be codex-filled)'; break }
  if (((Get-Date) - $start).TotalMinutes -ge $DeadlineMin) { L 'deadline reached -> proceed, codex B fills missing lanes'; break }
  Start-Sleep -Seconds $PollSec
}
# before codex B: retire still-unstarted pex Devin briefs so they never overwrite codex-filled lanes
$ranNames = @(Get-ChildItem 'C:\Users\nninn\grokbot-tools\devin-dispatch\runs' -Directory -Filter '*PASTE_DEVIN_pex-*' -ErrorAction SilentlyContinue | ForEach-Object { $_.Name })
foreach ($ln in $lanes) {
  $bf = "C:\Users\nninn\Downloads\PASTE_DEVIN_pex-${ln}_20261109.txt"
  if (-not (Test-Path $bf)) { continue }
  if (@($ranNames | Where-Object { $_ -like "*PASTE_DEVIN_pex-${ln}_20261109_*" }).Count -gt 0) { continue }
  $t = [IO.File]::ReadAllText($bf, [Text.Encoding]::UTF8)
  $t = [regex]::Replace($t, '상태:\s*QUEUED\s*#\d+', '상태: SUPERSEDED (pex chain: codex-B fills this lane)')
  [IO.File]::WriteAllText($bf, $t, (New-Object Text.UTF8Encoding $true)); L "retired unstarted devin brief pex-$ln"
}
# also wait for any still-live pex devin run to end (max 30 min) so B never edits a lane under a live writer
$w0 = Get-Date
while (@(Get-CimInstance Win32_Process -Filter "Name='devin.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match 'PASTE_DEVIN_pex-' }).Count -gt 0 -and ((Get-Date) - $w0).TotalMinutes -lt 30) { Start-Sleep 60 }
foreach ($b in 'PASTE_CODEX_pex-B-integrate_20261109.txt','PASTE_CODEX_pex-C-verify-commit_20261109.txt') {
  L "launch codex $b"
  $out = & powershell -NoProfile -ExecutionPolicy Bypass -File $cd -Brief (Join-Path $dl $b) -Effort ultra -Model gpt-6.2-sol -Tag ($b -replace '^PASTE_CODEX_|_20261109\.txt$','') -Wait 2>&1 | Out-String
  L ("codex $b returned exit=$LASTEXITCODE :: " + ($out.Trim() -replace '\s+',' ').Substring(0, [Math]::Min(600, ($out.Trim() -replace '\s+',' ').Length)))
}
L 'chain end'
