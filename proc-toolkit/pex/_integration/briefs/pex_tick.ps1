# pex_tick.ps1 (Grok Bot 2026-11-09 v2, reboot-safe): ONE idempotent tick. Run by scheduled task PexChainTick every 5 min + at logon.
# State is derived from files: lane RESULT.json, dispatcher run dirs, codex run dirs, _integration/RESULT_B.json, _verify/VERIFY.json.
# Never kills anything, never edits dispatcher config. pex Devin gate: live pex runs + QUEUED-unstarted pex briefs <= 2.
$ErrorActionPreference = 'Continue'
$pex  = 'C:\AbandonWare\demo-1\demo-1\src\proc-toolkit\pex'
$dl   = 'C:\Users\nninn\Downloads'
$runs = 'C:\Users\nninn\grokbot-tools\devin-dispatch\runs'
$cxRuns = 'C:\AbandonWare\demo-1\demo-1\src\var\grokbot-codex-runs'
$cd   = 'C:\Users\nninn\grokbot-tools\codex-dispatch\codex_dispatch.ps1'
$bd   = Join-Path $pex '_integration\briefs'
$log  = Join-Path $pex '_integration\chain.log'
$stf  = Join-Path $pex '_integration\chain_state.json'
$lock = Join-Path $pex '_integration\chain.lock'
$enc  = New-Object Text.UTF8Encoding $true
$PEX_MAX = 2
function L($m){ Add-Content -LiteralPath $log -Value ("[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m) -Encoding UTF8 }
# single-instance lock (stale after 20 min)
if (Test-Path $lock) { if (((Get-Date) - (Get-Item $lock).LastWriteTime).TotalMinutes -lt 20) { exit 0 } }
Set-Content $lock $PID
try {
$st = @{ codexAttempts = @{ B = 0; C = 0 } }
if (Test-Path $stf) { try { $j = Get-Content $stf -Raw | ConvertFrom-Json; $st.codexAttempts.B = [int]$j.codexAttempts.B; $st.codexAttempts.C = [int]$j.codexAttempts.C } catch {} }
$lanes = 'collect','tree','ports','loops','redact','diff','gitstate','guard','modules','cli'
$cpu  = (Get-CimInstance Win32_Processor | Measure-Object LoadPercentage -Average).Average
$free = [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory/1MB,1)
$okLoad = ($cpu -lt 80 -and $free -gt 6)
$devLive = @(Get-CimInstance Win32_Process -Filter "Name='devin.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match '--prompt-file' })
$pexLive = @($devLive | Where-Object { $_.CommandLine -match 'PASTE_DEVIN_pex-' } | ForEach-Object { [regex]::Match($_.CommandLine,'PASTE_DEVIN_pex-([a-z]+)_').Groups[1].Value })
$ranDirObjs = @(Get-ChildItem $runs -Directory -Filter '*PASTE_DEVIN_pex-*' -ErrorAction SilentlyContinue)
$ranDirs = @($ranDirObjs | ForEach-Object { $_.Name })
# a run dir younger than 27 min counts as in progress (launch race / devin not yet visible)
foreach ($d in $ranDirObjs) { if (((Get-Date) - $d.CreationTime).TotalMinutes -lt 27) { $ln = [regex]::Match($d.Name,'PASTE_DEVIN_pex-([a-z]+)_').Groups[1].Value; if ($pexLive -notcontains $ln) { $pexLive += $ln } } }
function BriefOf($l){ Join-Path $dl "PASTE_DEVIN_pex-${l}_20261109.txt" }
function SetStatus($l, $s){ $f = BriefOf $l; if (-not (Test-Path $f)) { return }; $t = [IO.File]::ReadAllText($f,[Text.Encoding]::UTF8); $n = [regex]::Replace($t,'(?m)^- 상태:.*$',"- 상태: $s"); if ($n -ne $t) { [IO.File]::WriteAllText($f,$n,$enc); L "brief pex-$l -> $s" } }
function GetStatus($l){ $f = BriefOf $l; if (-not (Test-Path $f)) { return '' }; $m = [regex]::Match([IO.File]::ReadAllText($f,[Text.Encoding]::UTF8),'(?m)^- 상태:\s*(.*)$'); return $m.Groups[1].Value.Trim() }
$done = @(); $pending = @()
foreach ($l in $lanes) {
  $rj = Join-Path $pex "$l\RESULT.json"
  $isDone = $false
  if (Test-Path $rj) { try { $isDone = ((Get-Content $rj -Raw | ConvertFrom-Json).status -match 'DONE') } catch {} }
  if ($isDone) { $done += $l; if ((GetStatus $l) -notmatch '^DONE') { SetStatus $l 'DONE (pex gate: RESULT.json DONE)' }; continue }
  $pending += $l
}
# runs for a lane started after its last brief status flip = attempts; partial (ran, not live, no DONE) -> one continue-run allowed
$queuedUnstarted = @()
foreach ($l in $pending) {
  $s = GetStatus $l
  $attempts = @($ranDirs | Where-Object { $_ -like "*PASTE_DEVIN_pex-${l}_*" }).Count
  if ($s -match '^QUEUED' -and $pexLive -notcontains $l) {
    # queued but a run already exists and ended -> it was consumed; treat as partial
    if ($attempts -gt 0 -and ($s -notmatch 'CONTINUE' -or $attempts -ge 2)) { SetStatus $l "HOLD pex-gate partial attempts=$attempts" } else { $queuedUnstarted += $l }
  }
}
$slots = $PEX_MAX - $pexLive.Count - $queuedUnstarted.Count
foreach ($l in $pending) {
  if ($slots -le 0) { break }
  if ($pexLive -contains $l -or $queuedUnstarted -contains $l) { continue }
  $s = GetStatus $l
  $attempts = @($ranDirs | Where-Object { $_ -like "*PASTE_DEVIN_pex-${l}_*" }).Count
  if ($attempts -ge 2) { continue }   # give up on devin for this lane; codex B fills it
  if (-not $okLoad) { L "gate: load cpu=$cpu free=$free -> no promote"; break }
  if ($attempts -eq 1) {
    $f = BriefOf $l; $t = [IO.File]::ReadAllText($f,[Text.Encoding]::UTF8)
    if ($t -notmatch 'CONTINUE-RUN') { $t = $t.Replace('## Goal', "## CONTINUE-RUN`nA previous run of this lane was cut off. Files already in proc-toolkit/pex/$l/ are YOUR earlier work: read them first, keep what passes, finish the rest. Do not start from scratch.`n`n## Goal"); [IO.File]::WriteAllText($f,$t,$enc) }
    SetStatus $l 'QUEUED #0 CONTINUE'
  } else { SetStatus $l 'QUEUED #0' }
  $slots--
}
# stage: all lanes resolved?
# a lane is "given up" when attempts>=2; until then devin keeps it.
$devinOutstanding = @($pending | Where-Object { $ln=$_; $a=@($ranDirs | Where-Object { $_ -like "*PASTE_DEVIN_pex-${ln}_*" }).Count; ($pexLive -contains $ln) -or ($a -lt 2) })
L ("tick cpu=$cpu free=${free}GB devinLive=$($devLive.Count) pexLive=[$($pexLive -join ',')] done=$($done.Count)/10 [$($done -join ',')] outstanding=[$($devinOutstanding -join ',')]")
function CodexRunning($tag){ @(Get-CimInstance Win32_Process -Filter "Name='codex.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match [regex]::Escape($tag) }).Count -gt 0 }
function StartCodex($key,$brief,$tag){
  if ($st.codexAttempts[$key] -ge 2) { L "codex ${key}: 2 attempts used -> stop (needs human)"; return }
  if (-not $okLoad) { L "codex ${key}: load gate"; return }
  $cxLive = @(Get-CimInstance Win32_Process -Filter "Name='codex.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match 'pex-[ABC]' }).Count
  if ($cxLive -ge 3) { L "codex cap 3 reached"; return }
  $st.codexAttempts[$key]++
  Start-Process powershell.exe -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File',$cd,'-Brief',(Join-Path $bd $brief),'-Effort','ultra','-Model','gpt-6.2-sol','-Tag',$tag -WindowStyle Hidden | Out-Null
  L "codex $key launched (attempt $($st.codexAttempts[$key])) tag=$tag"
}
if ($devinOutstanding.Count -eq 0) {
  $bDone = Test-Path (Join-Path $pex '_integration\RESULT_B.json')
  $cDone = Test-Path (Join-Path $pex '_verify\VERIFY.json')
  if (-not $bDone) {
    if (CodexRunning 'pex-B-integrate') { L 'codex B running' } else { StartCodex 'B' 'PASTE_CODEX_pex-B-integrate_20261109.txt' "pex-B-integrate-a$($st.codexAttempts.B + 1)" }
  } elseif (-not $cDone) {
    if (CodexRunning 'pex-C-verify') { L 'codex C running' } else { StartCodex 'C' 'PASTE_CODEX_pex-C-verify-commit_20261109.txt' "pex-C-verify-a$($st.codexAttempts.C + 1)" }
  } else {
    L 'ALL DONE: RESULT_B.json + VERIFY.json present -> disabling task'
    schtasks /Change /TN PexChainTick /DISABLE | Out-Null
  }
}
$stLines = @("# pex STATUS (auto, pex_tick.ps1) $(Get-Date -Format 'yyyy-MM-dd HH:mm') KST", "", "| lane | brief status | RESULT.json | live |", "|---|---|---|---|")
foreach ($l in $lanes) { $stLines += "| $l | $(GetStatus $l) | $(if ($done -contains $l) {'DONE'} else {'-'}) | $(if ($pexLive -contains $l) {'yes'} else {''}) |" }
$stLines += ""; $stLines += "Codex B: $(if (Test-Path (Join-Path $pex '_integration\RESULT_B.json')) {'DONE -> _integration/RESULT_B.md'} else {"pending (attempts $($st.codexAttempts.B))"})"
$stLines += "Codex C: $(if (Test-Path (Join-Path $pex '_verify\VERIFY.json')) {'DONE -> _verify/VERIFY.md (feature commit + proc-state commits)'} else {"pending (attempts $($st.codexAttempts.C))"})"
$stLines += "Log: _integration/chain.log | Task: PexChainTick (5 min + logon)"
Set-Content (Join-Path $pex '_integration\STATUS.md') $stLines -Encoding UTF8
$st | ConvertTo-Json -Depth 4 | Set-Content $stf -Encoding UTF8
} finally { Remove-Item $lock -Force -ErrorAction SilentlyContinue }
