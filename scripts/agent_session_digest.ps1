<#
agent_session_digest.ps1 - local-only digest of finished Codex / Devin sessions (no LLM/API).
Usage: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\agent_session_digest.ps1 [-Since 24] [-Agent codex|devin|all] [-Latest] [-Force]
       -Rejudge [-IndexPath p] [-RunsRoot p] [-HandoffRoot p] [-SessionsRoot p]: re-find sources for ids whose LAST INDEX row is
       UNKNOWN/RUNNING?, append a new verdict row only when it changed (rows are never edited); missing source -> GONE row.
Output: data\agent-digest\YYYYMMDD\<agent>_<id>.md + append-only data\agent-digest\INDEX.md
#>
param([double]$Since = 24, [ValidateSet('all','codex','devin')][string]$Agent = 'all', [switch]$Latest, [switch]$Force, [int]$IdleMin = 3,
      [switch]$Rejudge, [string]$IndexPath = '', [string]$RunsRoot = '', [string]$HandoffRoot = '', [string]$SessionsRoot = '')
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
$OutRoot = Join-Path $Root 'data\agent-digest'
$Index = Join-Path $OutRoot 'INDEX.md'
New-Item -ItemType Directory -Force -Path $OutRoot | Out-Null
$cut = (Get-Date).AddHours(-$Since)
$utf8 = New-Object System.Text.UTF8Encoding($false)
function Trunc($t, $n) { if ($null -eq $t) { return '' }; $t = ($t -replace '\s+', ' ').Trim(); if ($t.Length -gt $n) { $t.Substring(0, $n) + '...' } else { $t } }
function Write-Digest($agent, $id, $when, $lines, $verdict, $title) {
  $day = $when.ToString('yyyyMMdd'); $dir = Join-Path $OutRoot $day
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  $p = Join-Path $dir ("{0}_{1}.md" -f $agent, $id)
  $rel = $p.Substring($Root.Length + 1)
  $row = ("| {0} | {1} | {2} | {3} | {4} | {5} |" -f $when.ToString('MM-dd HH:mm'), $agent, $verdict, $id, (Trunc $title 60), $rel)
  $key = "| $agent | "; $idk = " | $id | "
  if ((Test-Path $p) -and -not $Force) {
    $stale = $true
    if (Test-Path $Index) {
      foreach ($l in [IO.File]::ReadAllLines($Index, $utf8)) {
        if ($l.Contains($key) -and $l.Contains($idk)) { $c = $l.Split('|'); $stale = ($c.Count -gt 4 -and $c[3].Trim() -match 'UNKNOWN') }
      }
    }
    if (-not $stale) { return $null }
  }
  [IO.File]::WriteAllLines($p, [string[]]$lines, $utf8)
  $cur = [IO.File]::ReadAllLines($Index, $utf8)
  $hit = $false; $new = foreach ($l in $cur) { if ($l.Contains($key) -and $l.Contains($idk)) { if (-not $hit) { $hit = $true; $row } } else { $l } }
  if ($hit) { [IO.File]::WriteAllLines($Index, [string[]]$new, $utf8) } else { [IO.File]::AppendAllText($Index, $row + "`r`n", $utf8) }
  return $p
}
if (-not (Test-Path $Index)) { [IO.File]::WriteAllText($Index, "# Agent session digest index (append-only)`r`n| when(KST) | agent | verdict | id | task | digest |`r`n|---|---|---|---|---|---|`r`n", $utf8) }
$written = @(); $writtenSrc = @()

# ---------------- REJUDGE (stale UNKNOWN/RUNNING? last rows; append-only, sources re-located ignoring -Since) ----------------
if ($Rejudge) {
  $idxPath = if ($IndexPath) { $IndexPath } else { $Index }
  if (-not (Test-Path $idxPath)) { Write-Warning "rejudge: index not found: $idxPath"; exit 2 }
  $idxFull = (Resolve-Path $idxPath).Path; $digRoot = Split-Path $idxFull -Parent
  $runsR = if ($RunsRoot) { $RunsRoot } else { Join-Path $env:USERPROFILE 'grokbot-tools\devin-dispatch\runs' }
  $hoR = if ($HandoffRoot) { $HandoffRoot } else { Join-Path $Root 'data\agent-handoff' }
  $sessR = if ($SessionsRoot) { $SessionsRoot } else { Join-Path $env:USERPROFILE '.codex\sessions' }
  $chanPath = Join-Path $env:USERPROFILE 'Downloads\GROK_DOT_CHANNEL.md'
  $irows = [IO.File]::ReadAllLines($idxFull, $utf8)
  $lastV = @{}; $lastTask = @{}; $order = @()
  foreach ($l in $irows) {
    if ($l -notmatch '^\|') { continue }; $c = $l.Split('|'); if ($c.Count -lt 6) { continue }
    $ag2 = $c[2].Trim(); if ($ag2 -eq 'agent') { continue }; $k = "$ag2|$($c[4].Trim())"
    if (-not $lastV.ContainsKey($k)) { $order += $k }
    $lastV[$k] = $c[3].Trim(); $lastTask[$k] = $c[5].Trim()
  }
  $sessFiles = $null; $runDirs = $null; $nChg = 0; $nGone = 0; $nSame = 0
  foreach ($k in $order) {
    if ($lastV[$k] -notmatch 'UNKNOWN|RUNNING\?') { continue }
    $ag2, $id2 = $k -split '\|', 2
    $nv = 'GONE'; $w = Get-Date; $title = $lastTask[$k]; $srcNote = ''
    if ($ag2 -eq 'codex') {
      if ($null -eq $sessFiles) { $sessFiles = Get-ChildItem $sessR -Recurse -Filter 'rollout-*.jsonl' -ErrorAction SilentlyContinue }
      $f2 = $sessFiles | Where-Object { $_.BaseName.EndsWith($id2) } | Sort-Object LastWriteTime | Select-Object -Last 1
      if ($f2) {
        $t0 = $null; $done = $false; $final = ''; $userMsg = ''; $patchOk = 0; $testsN = 0
        try { $fsx = [IO.File]::Open($f2.FullName, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite); $sr = New-Object IO.StreamReader($fsx, [Text.Encoding]::UTF8) } catch { $sr = $null }
        if ($sr) {
          while ($null -ne ($line = $sr.ReadLine())) {
            try { $o = $line | ConvertFrom-Json } catch { continue }
            $ts = $null; try { $ts = [datetime]::Parse($o.timestamp).ToLocalTime() } catch {}
            if ($ts -and -not $t0) { $t0 = $ts }
            $pl = $o.payload; $pt = $pl.type
            if ($o.type -eq 'event_msg') {
              if ($pt -eq 'user_message' -and -not $userMsg) { $userMsg = $pl.message }
              elseif ($pt -eq 'task_complete') { $done = $true; if ($pl.last_agent_message) { $final = $pl.last_agent_message } }
              elseif ($pt -eq 'agent_message') { $final = $pl.message }
              elseif ($pt -eq 'patch_apply_end' -and $pl.success -ne $false) { $patchOk++ }
            } elseif ($o.type -eq 'response_item') {
              if ($pt -in 'custom_tool_call','function_call') { if ("$($pl.input)$($pl.arguments)" -match '(?i)(unittest|pytest|gradlew[^"]*test|npm (run )?test|node --test|\bmvn\b[^"]*test)') { $testsN++ } }
              elseif ($pt -in 'custom_tool_call_output','function_call_output') { if ("$($pl.output)" -match 'Ran (\d+) tests?|(\d+) passed') { $testsN++ } }
            }
          }
          $sr.Close()
        }
        if ($t0) {
          $nv = 'UNKNOWN'; $vm = [regex]::Match($final, '\b(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\b'); if ($vm.Success) { $nv = ($vm.Groups[1].Value -replace 'FAILED','FAIL' -replace 'BLOCKED','FAIL') }
          if (-not $done -and ((Get-Date) - $f2.LastWriteTime).TotalMinutes -lt 10) { $nv = 'RUNNING?' } elseif (-not $done) { $nv = "NO_TASK_COMPLETE($nv)" }
          if ($nv -eq 'DONE' -and $patchOk -eq 0 -and $testsN -eq 0) { $nv = 'DONE?(no patch/test evidence)' }
          $w = $t0; $title = $userMsg; $srcNote = $f2.FullName
        }
      }
    } elseif ($ag2 -eq 'devin') {
      $d2 = Join-Path $hoR ("devin-" + $id2); $d2n = Split-Path $d2 -Leaf
      $fs2 = if (Test-Path $d2) { Get-ChildItem $d2 -File -Recurse -ErrorAction SilentlyContinue } else { $null }
      if ($fs2) {
        $pvF = ''; $pvS = ''; $pvR = ''; $pvG = ''; $pvC = ''; $tests = @()
        foreach ($x in $fs2) {
          if ($x.Length -gt 2MB) { continue }
          $txt = Get-Content $x.FullName -Raw -Encoding UTF8 -ErrorAction SilentlyContinue; if (-not $txt) { continue }
          if ($x.Extension -in '.log','.txt') {
            if ($txt -match 'Ran (\d+) tests?') { $r2 = "$($x.Name): Ran $($Matches[1])"; if ($txt -match '(?m)^OK') { $r2 += ' OK' } elseif ($txt -match 'FAILED \(([^)]*)\)') { $r2 += " FAILED($($Matches[1]))" }; $tests += $r2 }
            elseif ($txt -match '(\d+ passed[^\r\n]*)') { $tests += "$($x.Name): $($Matches[1])" } elseif ($txt -match '(BUILD (SUCCESSFUL|FAILED))') { $tests += "$($x.Name): $($Matches[1])" }
          }
          if ($x.Name -ieq 'verdict.txt' -and -not $pvF) { $mv = [regex]::Match($txt, '(?im)\b(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\b'); if ($mv.Success) { $pvF = $mv.Groups[1].Value.ToUpper() } }
          $ms = [regex]::Matches($txt, '(?im)^\s*\**\s*STATUS\s*:\s*\**\s*(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\b'); if ($ms.Count) { $pvS = $ms[$ms.Count-1].Groups[1].Value.ToUpper() }
          if ($x.Name -ieq 'REPORT.md' -and -not $pvR) { $mr = [regex]::Match($txt, '(?im)^\s*\**\s*VERDICT\s*[:=]\s*\**\s*(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\b'); if ($mr.Success) { $pvR = $mr.Groups[1].Value.ToUpper() } }
          if ($txt -match '(?im)(verdict|status|result)\s*[:=]\s*\**\s*(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\b') { $pvG = $Matches[2].ToUpper() }
        }
        if (Test-Path $chanPath) { foreach ($cl in [IO.File]::ReadAllLines($chanPath, $utf8)) { if ($cl.Contains($d2n) -and $cl -match '\|\s*(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\s*\|') { $pvC = $Matches[1].ToUpper() } } }
        $nv = 'UNKNOWN'; if ($pvF) { $nv = $pvF } elseif ($pvS) { $nv = $pvS } elseif ($pvR) { $nv = $pvR } elseif ($pvC) { $nv = $pvC } elseif ($pvG) { $nv = $pvG }
        $g2 = $tests | Where-Object { $_ -match '^green' -and $_ -match 'OK|passed|SUCCESSFUL' }
        if ($nv -eq 'UNKNOWN') { if ($g2) { $nv = 'DONE?(green log)' } elseif ($tests | Where-Object { $_ -match 'FAILED' }) { $nv = 'FAIL?(only red)' } }
        $w = ($fs2 | Measure-Object LastWriteTime -Minimum).Minimum; $title = $id2; $srcNote = $d2
      }
    } elseif ($ag2 -eq 'devinrun') {
      if ($null -eq $runDirs) { $runDirs = Get-ChildItem $runsR -Directory -ErrorAction SilentlyContinue }
      $rr = $runDirs | Where-Object { $i = ($_.Name -replace '^\d{8}-(\d{6})_PASTE_DEVIN_', '$1_'); if ($i.Length -gt 60) { $i = $i.Substring(0,60) }; $i -eq $id2 } | Select-Object -First 1
      if ($rr) {
        $exitF = Join-Path $rr.FullName 'exit_code.txt'; $fs3 = Get-ChildItem $rr.FullName -File -ErrorAction SilentlyContinue
        $meta = $null; try { $meta = Get-Content (Join-Path $rr.FullName 'meta.json') -Raw -Encoding UTF8 -ErrorAction SilentlyContinue | ConvertFrom-Json } catch {}
        $t1 = ($fs3 | Measure-Object LastWriteTime -Maximum).Maximum
        $code = if (Test-Path $exitF) { ([string](Get-Content $exitF -Raw)).Trim() } else { $null }
        $vtf = Join-Path $rr.FullName 'verdict.txt'; $vfile = if (Test-Path $vtf) { ([string](Get-Content $vtf -Raw -Encoding UTF8)).Trim() } else { '' }
        $out = ''; $sof = Join-Path $rr.FullName 'stdout.txt'; if (Test-Path $sof) { $out = [string](Get-Content $sof -Raw -Encoding UTF8) }
        $nv = 'UNKNOWN'
        $sm = [regex]::Matches($out, '(?im)^\s*\**\s*STATUS\s*:\s*\**\s*(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\b')
        if ($vfile) { $nv = $vfile.ToUpper() } elseif ($sm.Count) { $nv = $sm[$sm.Count-1].Groups[1].Value.ToUpper() } else { $vm = [regex]::Match($out, '\b(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\b'); if ($vm.Success) { $nv = $vm.Groups[1].Value } }
        if ($null -eq $code) { $nv = if ($t1 -and ((Get-Date) - $t1).TotalMinutes -lt 15) { 'RUNNING?' } else { "NO_EXIT($nv)" } }
        elseif ($code -ne '0') { $nv = "EXIT$code($nv)" }
        elseif (-not $out.Trim()) { $nv = 'EXIT0_EMPTY_STDOUT' }
        $w = if ($meta -and $meta.startedAt) { [datetime]$meta.startedAt } else { $rr.CreationTime }
        $title = if ($meta -and $meta.brief) { Split-Path $meta.brief -Leaf } else { $rr.Name }; $srcNote = $rr.FullName
      }
    }
    if ($nv -ne $lastV[$k]) {
      $dig = '-'
      if ($srcNote) {
        $dd = Join-Path $digRoot ($w.ToString('yyyyMMdd')); New-Item -ItemType Directory -Force -Path $dd | Out-Null
        $dp = Join-Path $dd ("{0}_{1}.md" -f $ag2, $id2)
        $dl = @("# rejudge $ag2 $id2", "- verdict: **$nv** (rejudged $((Get-Date).ToString('MM-dd HH:mm')) KST; was $($lastV[$k]))", "- source: $srcNote")
        [IO.File]::WriteAllLines($dp, [string[]]$dl, $utf8)
        $dig = if ($dp.StartsWith($Root)) { $dp.Substring($Root.Length + 1) } else { $dp }
      }
      $row = ("| {0} | {1} | {2} | {3} | {4} | {5} |" -f $w.ToString('MM-dd HH:mm'), $ag2, $nv, $id2, (Trunc $title 60), $dig)
      [IO.File]::AppendAllText($idxFull, $row + "`r`n", $utf8)
      if ($nv -eq 'GONE') { $nGone++ } else { $nChg++ }
    } else { $nSame++ }
  }
  Write-Output ("rejudge: {0} stale id(s) -> {1} rejudged ({2} GONE), {3} unchanged; index: {4}" -f (($nChg + $nGone + $nSame)), $nChg, $nGone, $nSame, $idxFull)
}

# ---------------- CODEX ----------------
if (-not $Rejudge -and ($Agent -in 'all','codex')) {
  $sess = Join-Path $env:USERPROFILE '.codex\sessions'
  $files = Get-ChildItem $sess -Recurse -Filter 'rollout-*.jsonl' -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -gt $cut } | Sort-Object LastWriteTime
  if ($Latest) { $files = $files | Select-Object -Last 1 }
  foreach ($f in $files) {
    $id = ($f.BaseName -replace '^rollout-[0-9T-]+-', ''); $short = $id.Substring([Math]::Max(0, $id.Length - 12))
    $t0 = $null; $t1 = $null; $cwd = ''; $userMsg = ''; $final = ''; $done = $false; $tok = $null
    $cmds = 0; $waits = 0; $patchOk = 0; $patchFail = 0; $files_ = @{}; $tests = @(); $errs = @(); $reads = @{}; $skillReads = 0; $gaps = 0; $maxGap = 0; $prev = $null; $calls = @{}
    try { $fsx = [IO.File]::Open($f.FullName, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite); $sr = New-Object IO.StreamReader($fsx, [Text.Encoding]::UTF8) } catch { Write-Warning ("skip " + $f.Name); continue }
    while ($null -ne ($line = $sr.ReadLine())) {
      try { $o = $line | ConvertFrom-Json } catch { continue }
      $ts = $null; try { $ts = [datetime]::Parse($o.timestamp).ToLocalTime() } catch {}
      if ($ts) { if (-not $t0) { $t0 = $ts }; if ($prev) { $g = ($ts - $prev).TotalMinutes; if ($g -gt $IdleMin) { $gaps++ }; if ($g -gt $maxGap) { $maxGap = $g } }; $prev = $ts; $t1 = $ts }
      $pl = $o.payload; $pt = $pl.type
      switch ($o.type) {
        'session_meta' { $cwd = $pl.cwd }
        'event_msg' {
          if ($pt -eq 'user_message' -and -not $userMsg) { $userMsg = $pl.message }
          elseif ($pt -eq 'token_count' -and $pl.info) { $tok = $pl.info.total_token_usage }
          elseif ($pt -eq 'task_complete') { $done = $true; if ($pl.last_agent_message) { $final = $pl.last_agent_message } }
          elseif ($pt -eq 'agent_message') { $final = $pl.message }
          elseif ($pt -eq 'patch_apply_end') {
            if ($pl.success -eq $false) { $patchFail++ } else { $patchOk++ }
            if ($pl.changes) { $pl.changes.PSObject.Properties.Name | ForEach-Object { $files_[(($_ -replace "/","\") -replace [regex]::Escape($Root + "\"),"")] = 1 } }
          }
        }
        'response_item' {
          if ($pt -in 'custom_tool_call','function_call') {
            $in = "$($pl.input)$($pl.arguments)"
            if ($pl.name -eq 'wait') { $waits++ } else { $cmds++ }
            $calls[$pl.call_id] = $in
            foreach ($m in [regex]::Matches($in, '(?i)(SKILL\.md|AGENTS\.md)')) { $skillReads++ }
            if ($in -match '(?i)\b(Get-Content|gc|cat|type|rg|Select-String|sls|sed\s+-n|head|tail|findstr)\b') { $seen = @{}; foreach ($m in [regex]::Matches(($in -replace '\\\\','\'), '(?i)([A-Za-z]:[\\/][^\s''"`;|,()]+|[\w.\-]+(?:[\\/][\w.\-]+)+|[\w\-]+)\.(py|ps1|java|md|ts|js|cjs|mjs|json|kt|gradle|kts|properties|ya?ml|txt|html|css)\b')) { $k = ($m.Value.ToLower() -replace '/','\' -replace [regex]::Escape($Root.ToLower() + '\'),''); if (-not $seen[$k]) { $seen[$k] = 1; $reads[$k] = 1 + [int]$reads[$k] } } }
            foreach ($m in [regex]::Matches($in, '\*\*\* (?:Update|Add|Delete) File: ([^\\\r\n]+?)(?:\\n|\r|\n)')) { $files_[(($m.Groups[1].Value.Trim() -replace "/","\") -replace [regex]::Escape($Root + "\"),"")] = 1 }
            if ($in -match '(?i)(unittest|pytest|gradlew[^"]*test|npm (run )?test|node --test|\bmvn\b[^"]*test)') { $tests += (Trunc $Matches[0] 40) }
          }
          elseif ($pt -in 'custom_tool_call_output','function_call_output') {
            $out = "$($pl.output)"
            if ($out -match 'Ran (\d+) tests?') { $r = "Ran $($Matches[1])"; if ($out -match '\bOK\b') { $r += ' OK' } elseif ($out -match 'FAILED \(([^)]*)\)') { $r += " FAILED($($Matches[1]))" }; $tests += $r }
            if ($out -match '(\d+) passed') { $tests += "pytest $($Matches[0])" }
            if ($out -match '(?i)(Traceback|Exception:|error CS|BUILD FAILED|exit code: [1-9]|Exit code: [1-9])') { $errs += (Trunc ($out.Substring([Math]::Max(0, $out.IndexOf($Matches[0])))) 110) }
          }
        }
      }
    }
    $sr.Close()
    if (-not $t0) { continue }
    $fin = Trunc $final 400
    $verdict = 'UNKNOWN'
    $vm = [regex]::Match($final, '\b(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\b')
    if ($vm.Success) { $verdict = ($vm.Groups[1].Value -replace 'FAILED','FAIL' -replace 'BLOCKED','FAIL') }
    if (-not $done -and ((Get-Date) - $f.LastWriteTime).TotalMinutes -lt 10) { $verdict = 'RUNNING?' } elseif (-not $done) { $verdict = "NO_TASK_COMPLETE($verdict)" }
    if ($verdict -eq 'DONE' -and $patchOk -eq 0 -and $tests.Count -eq 0) { $verdict = 'DONE?(no patch/test evidence)' }
    $dur = if ($t0 -and $t1) { [Math]::Round(($t1 - $t0).TotalMinutes, 1) } else { 0 }
    $rep = ($reads.GetEnumerator() | Where-Object { $_.Value -ge 2 } | Sort-Object Value -Descending | Select-Object -First 5 | ForEach-Object { "$($_.Key) x$($_.Value)" }) -join ', '
    $tokS = if ($tok) { "in $($tok.input_tokens) (cached $($tok.cached_input_tokens)), out $($tok.output_tokens), reasoning $($tok.reasoning_output_tokens)" } else { 'n/a' }
    $L = @("# codex $short", "- verdict: **$verdict**", "- start/end: $($t0.ToString('MM-dd HH:mm:ss')) ~ $($t1.ToString('HH:mm:ss')) KST ($dur min), log $([Math]::Round($f.Length/1MB,2)) MB",
      "- task: $(Trunc $userMsg 220)", "- tool calls: $cmds exec, $waits wait; patches ok/fail: $patchOk/$patchFail; idle gaps>${IdleMin}m: $gaps (max $([Math]::Round($maxGap,1))m)",
      "- skill/AGENTS.md mentions in calls: $skillReads; repeated reads: $(if ($rep) { $rep } else { 'none' })",
      "- tokens: $tokS",
      "- files changed ($($files_.Count)):")
    $L += ($files_.Keys | Select-Object -First 8 | ForEach-Object { "  - $($_ -replace [regex]::Escape($Root + '\'), '')" })
    $L += "- tests: $(if ($tests) { (($tests | Select-Object -Unique | Select-Object -Last 4) -join ' ; ') } else { 'none detected' })"
    $L += "- errors seen ($($errs.Count)): $(if ($errs) { $errs[-1] } else { '-' })"
    $L += "- final: $fin"
    $L += "- source: $($f.FullName)"
    $p = Write-Digest 'codex' $short $t0 $L $verdict $userMsg
    if ($p) { $written += $p; $writtenSrc += "codex`t$($f.FullName)" }
  }
}

# ---------------- DEVIN ----------------
if (-not $Rejudge -and ($Agent -in 'all','devin')) {
  $ho = Join-Path $Root 'data\agent-handoff'
  $dirs = Get-ChildItem $ho -Directory -Filter 'devin-*' -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -gt $cut } | Sort-Object LastWriteTime
  if ($Latest) { $dirs = $dirs | Select-Object -Last 1 }
  foreach ($d in $dirs) {
    $fs = Get-ChildItem $d.FullName -File -Recurse -ErrorAction SilentlyContinue
    if (-not $fs) { continue }
    $t0 = ($fs | Measure-Object LastWriteTime -Minimum).Minimum; $t1 = ($fs | Measure-Object LastWriteTime -Maximum).Maximum
    $id = $d.Name -replace '^devin-', ''
    $targets = @(); $tj = $fs | Where-Object Name -eq 'targets.json' | Select-Object -First 1
    if ($tj) { try { $targets = (Get-Content $tj.FullName -Raw -Encoding UTF8 | ConvertFrom-Json).targets | ForEach-Object { $_.path } } catch {} }
    $tests = @(); $errs = @(); $summary = ''; $verdict = 'UNKNOWN'
    $pvFile = ''; $pvStatus = ''; $pvReport = ''; $pvGeneric = ''; $pvChan = ''
    foreach ($x in $fs) {
      if ($x.Length -gt 2MB) { continue }
      $txt = Get-Content $x.FullName -Raw -Encoding UTF8 -ErrorAction SilentlyContinue; if (-not $txt) { continue }
      if ($x.Extension -in '.log','.txt') {
        if ($txt -match 'Ran (\d+) tests?') { $r = "$($x.Name): Ran $($Matches[1])"; if ($txt -match '(?m)^OK') { $r += ' OK' } elseif ($txt -match 'FAILED \(([^)]*)\)') { $r += " FAILED($($Matches[1]))" }; $tests += $r }
        elseif ($txt -match '(\d+ passed[^\r\n]*)') { $tests += "$($x.Name): $($Matches[1])" }
        elseif ($txt -match '(BUILD (SUCCESSFUL|FAILED))') { $tests += "$($x.Name): $($Matches[1])" }
        if ($txt -match '(Traceback[^\r\n]*|Error:[^\r\n]*)') { $errs += "$($x.Name): $(Trunc $Matches[1] 90)" }
      }
      if ($x.Extension -eq '.md' -and -not $summary) { $summary = Trunc (($txt -split "`n" | Where-Object { $_.Trim() } | Select-Object -First 6) -join ' / ') 400 }
      if ($x.Name -ieq 'verdict.txt' -and -not $pvFile) { $mv = [regex]::Match($txt, '(?im)\b(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\b'); if ($mv.Success) { $pvFile = $mv.Groups[1].Value.ToUpper() } }
      $ms = [regex]::Matches($txt, '(?im)^\s*\**\s*STATUS\s*:\s*\**\s*(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\b'); if ($ms.Count) { $pvStatus = $ms[$ms.Count-1].Groups[1].Value.ToUpper() }
      if ($x.Name -ieq 'REPORT.md' -and -not $pvReport) { $mr = [regex]::Match($txt, '(?im)^\s*\**\s*VERDICT\s*[:=]\s*\**\s*(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\b'); if ($mr.Success) { $pvReport = $mr.Groups[1].Value.ToUpper() } }
      if ($txt -match '(?im)(verdict|status|result)\s*[:=]\s*\**\s*(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\b') { $pvGeneric = $Matches[2].ToUpper() }
    }
    $chanPath = Join-Path $env:USERPROFILE 'Downloads\GROK_DOT_CHANNEL.md'
    if (Test-Path $chanPath) { foreach ($cl in [IO.File]::ReadAllLines($chanPath, $utf8)) { if ($cl.Contains($d.Name) -and $cl -match '\|\s*(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\s*\|') { $pvChan = $Matches[1].ToUpper() } } }
    if ($pvFile) { $verdict = $pvFile } elseif ($pvStatus) { $verdict = $pvStatus } elseif ($pvReport) { $verdict = $pvReport } elseif ($pvChan) { $verdict = $pvChan } elseif ($pvGeneric) { $verdict = $pvGeneric }
    $g = $tests | Where-Object { $_ -match '^green' -and $_ -match 'OK|passed|SUCCESSFUL' }
    if ($verdict -eq 'UNKNOWN') { if ($g) { $verdict = 'DONE?(green log)' } elseif ($tests | Where-Object { $_ -match 'FAILED' }) { $verdict = 'FAIL?(only red)' } }
    $dur = [Math]::Round(($t1 - $t0).TotalMinutes, 1)
    $L = @("# devin $id", "- verdict: **$verdict**", "- artifacts span: $($t0.ToString('MM-dd HH:mm:ss')) ~ $($t1.ToString('HH:mm:ss')) KST ($dur min, from file mtimes)",
      "- artifacts ($($fs.Count)): $((($fs | Select-Object -First 8 | ForEach-Object { "$($_.Name)($([Math]::Round($_.Length/1KB,1))KB)" }) -join ', '))",
      "- targets ($($targets.Count)):")
    $L += ($targets | Select-Object -First 8 | ForEach-Object { "  - $_" })
    $L += "- tests: $(if ($tests) { ($tests | Select-Object -First 4) -join ' ; ' } else { 'none detected' })"
    $L += "- errors ($($errs.Count)): $(if ($errs) { $errs[0] } else { '-' })"
    if ($summary) { $L += "- report head: $summary" }
    $L += "- source: $($d.FullName)"
    $p = Write-Digest 'devin' $id $t0 $L $verdict $id
    if ($p) { $written += $p; $writtenSrc += "devin`t$($d.FullName)" }
  }
}
# ---------------- DEVIN RUNS (real dispatcher output) ----------------
if (-not $Rejudge -and ($Agent -in 'all','devin')) {
  $runsRoot = Join-Path $env:USERPROFILE 'grokbot-tools\devin-dispatch\runs'
  $runs = Get-ChildItem $runsRoot -Directory -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -gt $cut } | Sort-Object LastWriteTime
  if ($Latest) { $runs = $runs | Where-Object { Test-Path (Join-Path $_.FullName 'exit_code.txt') } | Select-Object -Last 1 }
  foreach ($r in $runs) {
    $exitF = Join-Path $r.FullName 'exit_code.txt'
    $fs = Get-ChildItem $r.FullName -File -ErrorAction SilentlyContinue
    $meta = $null; try { $meta = Get-Content (Join-Path $r.FullName 'meta.json') -Raw -Encoding UTF8 | ConvertFrom-Json } catch {}
    $t0 = if ($meta -and $meta.startedAt) { [datetime]$meta.startedAt } else { $r.CreationTime }
    $t1 = ($fs | Measure-Object LastWriteTime -Maximum).Maximum
    $code = if (Test-Path $exitF) { ([string](Get-Content $exitF -Raw)).Trim() } else { $null }
    $vt = Join-Path $r.FullName 'verdict.txt'; $vfile = if (Test-Path $vt) { ([string](Get-Content $vt -Raw -Encoding UTF8)).Trim() } else { '' }
    $out = ''; $so = Join-Path $r.FullName 'stdout.txt'; if (Test-Path $so) { $out = [string](Get-Content $so -Raw -Encoding UTF8) }
    $err = ''; $se = Join-Path $r.FullName 'stderr.txt'; if (Test-Path $se) { $err = [string](Get-Content $se -Raw -Encoding UTF8) }
    $out = [string]$out; $err = [string]$err; $vfile = [string]$vfile
    $verdict = 'UNKNOWN'
    $sm = [regex]::Matches($out, '(?im)^\s*\**\s*STATUS\s*:\s*\**\s*(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\b')
    if ($vfile) { $verdict = $vfile.ToUpper() } elseif ($sm.Count) { $verdict = $sm[$sm.Count-1].Groups[1].Value.ToUpper() } else { $vm = [regex]::Match($out, '\b(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\b'); if ($vm.Success) { $verdict = $vm.Groups[1].Value } }
    if ($null -eq $code) { $verdict = if (((Get-Date) - $t1).TotalMinutes -lt 15) { 'RUNNING?' } else { "NO_EXIT($verdict)" } }
    elseif ($code -ne '0') { $verdict = "EXIT$code($verdict)" }
    elseif (-not $out.Trim()) { $verdict = 'EXIT0_EMPTY_STDOUT' }
    $pick = { param($k) $m = [regex]::Match($out, "(?im)^\s*\**\s*$k\s*:\s*(.+)$"); if ($m.Success) { Trunc $m.Groups[1].Value 260 } else { '-' } }
    $acc = ([regex]::Matches($out, '(?im)\*\*A\d+\s+(PASS|FAIL|PARTIAL)[^*]*\*\*') | ForEach-Object { ($_.Value -replace '\*','').Trim() }) -join ', '
    $conv = $fs | Where-Object Name -eq 'conversation.export'
    $brief = if ($meta) { Split-Path $meta.brief -Leaf } else { $r.Name }
    $id = ($r.Name -replace '^\d{8}-(\d{6})_PASTE_DEVIN_', '$1_') ; if ($id.Length -gt 60) { $id = $id.Substring(0,60) }
    $L = @("# devin-run $($r.Name)", "- verdict: **$verdict** (exit=$code, verdict.txt=$vfile)",
      "- start/end: $($t0.ToString('MM-dd HH:mm:ss')) ~ $($t1.ToString('HH:mm:ss')) KST ($([Math]::Round(($t1-$t0).TotalMinutes,1)) min), mode=$($meta.mode)",
      "- brief: $brief",
      "- acceptance: $(if ($acc) { Trunc $acc 300 } else { '-' })",
      "- files touched: $(& $pick 'FILES_TOUCHED')",
      "- scope expand: $(& $pick 'SCOPE_EXPAND')",
      "- external drift: $(& $pick 'EXTERNAL_DRIFT')",
      "- next: $(& $pick 'NEXT')",
      "- stdout $([Math]::Round($out.Length/1KB,1))KB, stderr $([Math]::Round($err.Length/1KB,1))KB$(if ($err.Trim()) { ': ' + (Trunc $err 120) }), conversation.export $(if ($conv) { [Math]::Round($conv.Length/1KB) } else { 0 })KB",
      "- head: $(Trunc (($out -split "`n" | Where-Object { $_.Trim() } | Select-Object -First 1) -join '') 240)",
      "- source: $($r.FullName)")
    $pp = Write-Digest 'devinrun' $id $t0 $L $verdict $brief
    if ($pp) { $written += $pp; $writtenSrc += "devin`t$($r.FullName)" }
  }
}
Write-Output ("digest: {0} new file(s); index: {1}" -f $written.Count, $Index)
$written | Select-Object -Last 10 | ForEach-Object { Write-Output "  $_" }

# ---------------- MEO completion hook (auto post-completion verify; default ON) ----------------
# For each new digest, scripts\meo_completion_hook.py runs MEO decide -> (required only) verify.
# Disable: set MEO_COMPLETION_HOOK=0. MEO_HOOK_DEPTH set (or inputs under var/meo-orchestrator)
# blocks recursion inside the hook too. A hook failure never flips the digest result above.
if (-not $Rejudge -and $env:MEO_COMPLETION_HOOK -ne '0' -and -not $env:MEO_HOOK_DEPTH) {
  $hookPy = Join-Path $Root 'scripts\meo_completion_hook.py'
  if (Test-Path $hookPy) {
    for ($i = 0; $i -lt $written.Count; $i++) {
      $w = $written[$i]; $ag = 'unknown'; $src = ''
      if ($i -lt $writtenSrc.Count -and $writtenSrc[$i] -match "^([^\t]+)\t(.+)$") { $ag = $Matches[1]; $src = $Matches[2] }
      try {
        $argv = @('-B', $hookPy, '--report', $w, '--agent', $ag)
        if ($src) { $argv += @('--run-dir', $src) }
        $hj = & python @argv 2>&1 | Select-Object -Last 1
        Write-Output ("meo-hook[{0}]: {1}" -f $ag, $hj)
      } catch { Write-Output ("meo-hook[{0}]: error {1}" -f $ag, $_.Exception.Message) }
    }
  }
}