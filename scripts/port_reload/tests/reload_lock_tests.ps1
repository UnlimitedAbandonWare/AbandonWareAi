# scripts/port_reload/tests/reload_lock_tests.ps1
# prl-05 D05 lane: ReloadLock.ps1 unit tests (PORT-AWARE-RELOAD-CONTRACT section 3).
# Temp-StateDir fixtures + mock process scan only. No live server/port/git touch.
# Run: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\port_reload\tests\reload_lock_tests.ps1
# exit 0 = all PASS, exit 1 = any FAIL.
$ErrorActionPreference = 'Stop'
$script:Pass = 0
$script:Fail = 0

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$impl = Join-Path $here '..\ReloadLock.ps1'
try { . $impl } catch { Write-Host ("DOT-SOURCE FAIL: {0}" -f $_.Exception.Message) }

function T {
    param([string]$Id, [string]$Name, [scriptblock]$Body)
    try { & $Body; $script:Pass++; Write-Host ("PASS {0} {1}" -f $Id, $Name) }
    catch { $script:Fail++; Write-Host ("FAIL {0} {1} :: {2}" -f $Id, $Name, $_.Exception.Message) }
}
function Assert-True { param($Cond, [string]$Msg) if (-not $Cond) { throw $Msg } }
function Assert-Eq { param($A, $B, [string]$Msg) if ($A -ne $B) { throw ("{0} (expected={1} actual={2})" -f $Msg, $B, $A) } }

# ---------- fixture helpers ----------
function New-StateDir {
    $d = Join-Path $env:TEMP ("prl05-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force -Path $d | Out-Null
    return $d
}
function Write-RLJson([string]$Path, $Obj) {
    $dir = Split-Path -Parent $Path
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    [IO.File]::WriteAllText($Path, ($Obj | ConvertTo-Json -Depth 8), (New-Object System.Text.UTF8Encoding($false)))
}
function Write-LiveTest([string]$Sd, $UntilMin) {
    Write-RLJson (Join-Path $Sd 'live-test\active.json') @{ untilKst = ([datetimeoffset]::Now.AddMinutes($UntilMin)).ToString('o') }
}
function Write-LastReload([string]$Path, $AgeMin) {
    Write-RLJson $Path @{ requestId='t'; startedAtIso = ((Get-Date).AddMinutes(-$AgeMin)).ToString('o'); by='t' }
}
function Write-Lock([string]$Sd, [string]$Owner, [int]$ProcId, $PidStart, $AgeMin, [int]$LeaseSec) {
    $now = Get-Date
    Write-RLJson (Join-Path $Sd 'port-reload\reload.lock.json') @{
        schema='awx.reload-lock.v1'; owner=$Owner; reason='t'; pid=$ProcId
        pidStartTime=($PidStart.ToString('o')); acquiredAtIso=($now.AddMinutes(-$AgeMin)).ToString('o')
        expiresAtIso=($now.AddMinutes(-$AgeMin).AddSeconds($LeaseSec)).ToString('o')
    }
}
function Scan-Empty { { @() } }
function Scan-With([string]$Match, [int]$ProcId) {
    $m = $Match; $p = $ProcId
    return { @([pscustomobject]@{ ProcessId=$p; CommandLine=("powershell.exe -File C:\x\$m") }) }.GetNewClosure()
}
$selfStart = (Get-Process -Id $PID).StartTime

# ---------- Test-ReloadAllowed guards ----------
T 'G01' 'clean-state-allows' {
    $sd = New-StateDir
    $r = Test-ReloadAllowed -ServiceId 'meta-display-spring' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan (Scan-Empty)
    Assert-True $r.allowed "reason=$($r.reason)"
    Assert-Eq $r.reason 'ok' 'reason'
}
T 'G02' 'live-test-active-blocks' {
    $sd = New-StateDir; Write-LiveTest $sd 30
    $r = Test-ReloadAllowed -ServiceId 'meta-display-spring' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan (Scan-Empty)
    Assert-True (-not $r.allowed) 'should deny'
    Assert-Eq $r.reason 'live-test-window-active' 'reason'
}
T 'G03' 'live-test-expired-allows' {
    $sd = New-StateDir; Write-LiveTest $sd (-30)
    $r = Test-ReloadAllowed -ServiceId 'meta-display-spring' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan (Scan-Empty)
    Assert-True $r.allowed "reason=$($r.reason)"
}
T 'G04' 'live-test-missing-allows' {
    $sd = New-StateDir
    $r = Test-ReloadAllowed -ServiceId 'meta-display-spring' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan (Scan-Empty)
    Assert-True $r.allowed "reason=$($r.reason)"
}
T 'G05' 'live-test-corrupt-fresh-blocks' {
    $sd = New-StateDir
    $p = Join-Path $Sd 'live-test\active.json'
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $p) | Out-Null
    [IO.File]::WriteAllText($p, '{broken', (New-Object System.Text.UTF8Encoding($false)))
    $r = Test-ReloadAllowed -ServiceId 'meta-display-spring' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan (Scan-Empty)
    Assert-True (-not $r.allowed) 'fresh corrupt marker must fail closed'
    Assert-Eq $r.reason 'live-test-window-active' 'reason'
}
T 'G06' 'elevated-cap-29min-blocks' {
    $sd = New-StateDir; $lr = Join-Path $sd 'last-reload.json'; Write-LastReload $lr 29
    $r = Test-ReloadAllowed -ServiceId 'meta-display-spring' -Elevated $true -StateDir $sd -LastReloadPath $lr -ProcessScan (Scan-Empty)
    Assert-True (-not $r.allowed) 'should deny'
    Assert-Eq $r.reason 'elevated-cap-30min' 'reason'
    Assert-True ($r.retryAfterSec -gt 0 -and $r.retryAfterSec -le 120) "retryAfterSec=$($r.retryAfterSec)"
}
T 'G07' 'elevated-cap-31min-allows' {
    $sd = New-StateDir; $lr = Join-Path $sd 'last-reload.json'; Write-LastReload $lr 31
    $r = Test-ReloadAllowed -ServiceId 'meta-display-spring' -Elevated $true -StateDir $sd -LastReloadPath $lr -ProcessScan (Scan-Empty)
    Assert-True $r.allowed "reason=$($r.reason)"
}
T 'G08' 'cap-ignored-when-not-elevated' {
    $sd = New-StateDir; $lr = Join-Path $sd 'last-reload.json'; Write-LastReload $lr 5
    $r = Test-ReloadAllowed -ServiceId 'meta-display-spring' -Elevated $false -StateDir $sd -LastReloadPath $lr -ProcessScan (Scan-Empty)
    Assert-True $r.allowed "reason=$($r.reason)"
}
T 'G09' 'devwatch-active-blocks' {
    $sd = New-StateDir
    $r = Test-ReloadAllowed -ServiceId 'meta-display-spring' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan (Scan-With 'dev_reload_watch.ps1 -MetaDisplay' 7777)
    Assert-True (-not $r.allowed) 'should deny'
    Assert-Eq $r.reason 'devwatch-active' 'reason'
}
T 'G10' 'launcher-owner-live-blocks' {
    $sd = New-StateDir
    Write-RLJson (Join-Path $sd 'rag-launcher\mutex-owner.json') @{ launcherPid = 7777 }
    $r = Test-ReloadAllowed -ServiceId 'meta-display-spring' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan (Scan-With 'other-thing' 7777)
    Assert-True (-not $r.allowed) 'should deny'
    Assert-Eq $r.reason 'launcher-already-running' 'reason'
}
T 'G11' 'launcher-cmdline-fallback-blocks' {
    $sd = New-StateDir
    $r = Test-ReloadAllowed -ServiceId 'meta-display-spring' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan (Scan-With 'start_rag_stack.ps1' 8888)
    Assert-True (-not $r.allowed) 'should deny'
    Assert-Eq $r.reason 'launcher-already-running' 'reason'
}
T 'G12' 'launcher-stale-owner-allows' {
    $sd = New-StateDir
    Write-RLJson (Join-Path $sd 'rag-launcher\mutex-owner.json') @{ launcherPid = 999998 }
    $r = Test-ReloadAllowed -ServiceId 'meta-display-spring' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan (Scan-Empty)
    Assert-True $r.allowed "reason=$($r.reason)"
}
T 'G13' 'wear-runtime-blocks' {
    $sd = New-StateDir
    $scan = { @([pscustomobject]@{ ProcessId=6666; CommandLine='java.exe -Dawx.root=C:\AbandonWare\demo-1 -jar x --spring.profiles.active=local,meta-display-wear' }) }
    $r = Test-ReloadAllowed -ServiceId 'meta-display-spring' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan $scan
    Assert-True (-not $r.allowed) 'should deny'
    Assert-Eq $r.reason 'wear-runtime-protected' 'reason'
}
T 'G14' 'lock-busy-blocks' {
    $sd = New-StateDir
    Write-Lock $sd 'other-owner' $PID $selfStart 1 600
    $r = Test-ReloadAllowed -ServiceId 'meta-display-spring' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan (Scan-Empty)
    Assert-True (-not $r.allowed) 'should deny'
    Assert-Eq $r.reason 'lock-busy' 'reason'
    Assert-True ($r.retryAfterSec -gt 0) 'retryAfterSec>0'
}
T 'G15' 'reason-in-contract-enum' {
    $sd = New-StateDir
    $r = Test-ReloadAllowed -ServiceId 'meta-display-spring' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan (Scan-Empty)
    $enum = @('ok','live-test-window-active','elevated-cap-30min','launcher-already-running','devwatch-active','lock-busy','wear-runtime-protected')
    Assert-True ($enum -contains $r.reason) "reason=$($r.reason)"
    Assert-True ($null -ne $r.retryAfterSec) 'retryAfterSec field'
}
T 'G16' 'dev-targeted-devwatch-blocks-spring-dev-but-allows-main' {
    $sd = New-StateDir
    $scan = { @([pscustomobject]@{ ProcessId=7788; CommandLine='powershell.exe -File C:\x\scripts\dev_reload_watch.ps1 -Target dev -Port 18190' }) }
    $rDev = Test-ReloadAllowed -ServiceId 'spring-dev' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan $scan
    Assert-True (-not $rDev.allowed) 'dev watcher must block spring-dev double restart'
    Assert-Eq $rDev.reason 'devwatch-active' 'spring-dev reason'
    $rMain = Test-ReloadAllowed -ServiceId 'meta-display-spring' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan $scan
    Assert-True $rMain.allowed "dev watcher on 18190 must not block explicit main reload (reason=$($rMain.reason))"
}
T 'G17' 'main-targeted-devwatch-blocks-main-but-allows-spring-dev' {
    $sd = New-StateDir
    $scan = { @([pscustomobject]@{ ProcessId=7789; CommandLine='powershell.exe -File C:\x\scripts\dev_reload_watch.ps1 -MetaDisplay -Port 18180' }) }
    $rMain = Test-ReloadAllowed -ServiceId 'meta-display-spring' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan $scan
    Assert-True (-not $rMain.allowed) 'main watcher must block meta-display-spring'
    Assert-Eq $rMain.reason 'devwatch-active' 'main reason'
    $rDev = Test-ReloadAllowed -ServiceId 'spring-dev' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan $scan
    Assert-True $rDev.allowed "main watcher on 18180 must not block spring-dev 18190 reload (reason=$($rDev.reason))"
}
T 'G18' 'unflagged-default-devwatch-blocks-spring-dev-and-allows-main' {
    $sd = New-StateDir
    $scan = { @([pscustomobject]@{ ProcessId=7790; CommandLine='powershell.exe -File C:\x\scripts\dev_reload_watch.ps1' }) }
    $rDev = Test-ReloadAllowed -ServiceId 'spring-dev' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan $scan
    Assert-True (-not $rDev.allowed) 'unflagged default dev watcher must block spring-dev'
    Assert-Eq $rDev.reason 'devwatch-active' 'spring-dev reason'
    $rMain = Test-ReloadAllowed -ServiceId 'meta-display-spring' -StateDir $sd -LastReloadPath (Join-Path $sd 'none.json') -ProcessScan $scan
    Assert-True $rMain.allowed "unflagged default dev watcher must not suppress explicit main reload (reason=$($rMain.reason))"
}

# ---------- Enter/Exit-ReloadLock ----------
T 'L01' 'enter-creates-atomic-lock' {
    $sd = New-StateDir
    $r = Enter-ReloadLock -Owner 'me' -Reason 't' -StateDir $sd
    Assert-True $r.ok "reason=$($r.reason)"
    Assert-True (Test-Path $r.lockPath) 'lock file missing'
    $j = Get-Content $r.lockPath -Raw | ConvertFrom-Json
    Assert-Eq $j.owner 'me' 'owner'
    Assert-Eq ([int]$j.pid) $PID 'pid'
    Assert-True ($j.pidStartTime) 'pidStartTime recorded'
    Exit-ReloadLock -Owner 'me' -StateDir $sd | Out-Null
}
T 'L02' 'second-enter-different-owner-fails' {
    $sd = New-StateDir
    $a = Enter-ReloadLock -Owner 'a' -Reason 't' -StateDir $sd
    Assert-True $a.ok 'first lock'
    $b = Enter-ReloadLock -Owner 'b' -Reason 't' -TimeoutSec 1 -StateDir $sd
    Assert-True (-not $b.ok) 'second must fail'
    Assert-Eq $b.reason 'lock-busy' 'reason'
    Exit-ReloadLock -Owner 'a' -StateDir $sd | Out-Null
}
T 'L03' 'same-owner-enter-refuses' {
    $sd = New-StateDir
    $a = Enter-ReloadLock -Owner 'a' -Reason 't' -StateDir $sd
    $b = Enter-ReloadLock -Owner 'a' -Reason 't' -TimeoutSec 1 -StateDir $sd
    Assert-True (-not $b.ok) 're-enter by same owner while held must fail'
    Exit-ReloadLock -Owner 'a' -StateDir $sd | Out-Null
}
T 'L04' 'stale-dead-pid-reclaimed' {
    $sd = New-StateDir
    Write-Lock $sd 'dead-owner' 999999 (Get-Date).AddHours(-2) 3 600
    $r = Enter-ReloadLock -Owner 'me' -Reason 't' -TimeoutSec 5 -StateDir $sd
    Assert-True $r.ok "reason=$($r.reason)"
    $j = Get-Content $r.lockPath -Raw | ConvertFrom-Json
    Assert-Eq $j.owner 'me' 'reclaimed owner'
    Exit-ReloadLock -Owner 'me' -StateDir $sd | Out-Null
}
T 'L05' 'stale-reused-pid-reclaimed' {
    $sd = New-StateDir
    Write-Lock $sd 'recycler' $PID ((Get-Date).AddDays(-3)) 1 600   # pid alive but startTime mismatched
    $r = Enter-ReloadLock -Owner 'me' -Reason 't' -TimeoutSec 5 -StateDir $sd
    Assert-True $r.ok "reason=$($r.reason)"
    Exit-ReloadLock -Owner 'me' -StateDir $sd | Out-Null
}
T 'L06' 'stale-expired-lease-reclaimed' {
    $sd = New-StateDir
    Write-Lock $sd 'wedged' $PID $selfStart 20 300                # live pid but lease expired 17 min ago
    $r = Enter-ReloadLock -Owner 'me' -Reason 't' -TimeoutSec 5 -StateDir $sd
    Assert-True $r.ok "reason=$($r.reason)"
    Exit-ReloadLock -Owner 'me' -StateDir $sd | Out-Null
}
T 'L07' 'exit-owner-mismatch-refused' {
    $sd = New-StateDir
    Write-Lock $sd 'other' $PID $selfStart 1 600
    $r = Exit-ReloadLock -Owner 'me' -StateDir $sd
    Assert-True (-not $r.ok) 'mismatch must refuse'
    Assert-Eq $r.reason 'owner-mismatch' 'reason'
    Assert-True (Test-Path (Join-Path $sd 'port-reload\reload.lock.json')) 'foreign lock must remain'
    Remove-Item -Force (Join-Path $sd 'port-reload\reload.lock.json')
}
T 'L08' 'exit-owner-releases' {
    $sd = New-StateDir
    Enter-ReloadLock -Owner 'me' -Reason 't' -StateDir $sd | Out-Null
    $r = Exit-ReloadLock -Owner 'me' -StateDir $sd
    Assert-True $r.ok "reason=$($r.reason)"
    Assert-True (-not (Test-Path (Join-Path $sd 'port-reload\reload.lock.json'))) 'lock must be gone'
}
T 'L09' 'exit-no-lock-ok' {
    $sd = New-StateDir
    $r = Exit-ReloadLock -Owner 'me' -StateDir $sd
    Assert-True $r.ok "reason=$($r.reason)"
}
T 'L10' 'two-process-contention-one-wins' {
    $sd = New-StateDir
    $child = Join-Path $sd 'lock-child.ps1'
    $childSrc = @"
param(`$StateDir,`$Owner,`$OutFile)
. '$impl'
`$r = Enter-ReloadLock -Owner `$Owner -Reason 'contention' -TimeoutSec 3 -StateDir `$StateDir
if (`$r.ok) { Start-Sleep -Seconds 5 }
[IO.File]::WriteAllText(`$OutFile, (`$r | ConvertTo-Json -Depth 5), (New-Object System.Text.UTF8Encoding(`$false)))
"@
    [IO.File]::WriteAllText($child, $childSrc, (New-Object System.Text.UTF8Encoding($false)))
    $outA = Join-Path $sd 'a.json'; $outB = Join-Path $sd 'b.json'
    $psExe = (Get-Process -Id $PID).Path
    $pa = Start-Process -FilePath $psExe -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File',$child,'-StateDir',$sd,'-Owner','pa','-OutFile',$outA) -PassThru -WindowStyle Hidden
    $pb = Start-Process -FilePath $psExe -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File',$child,'-StateDir',$sd,'-Owner','pb','-OutFile',$outB) -PassThru -WindowStyle Hidden
    $null = $pa.WaitForExit(30000); $null = $pb.WaitForExit(30000)
    $ra = Get-Content $outA -Raw | ConvertFrom-Json
    $rb = Get-Content $outB -Raw | ConvertFrom-Json
    Assert-Eq (([int][bool]$ra.ok) + ([int][bool]$rb.ok)) 1 'exactly one of two processes must hold the lock'
    Remove-Item -Force (Join-Path $sd 'port-reload\reload.lock.json') -ErrorAction SilentlyContinue
}

# ---------- Add-ReloadRequest / Get-DebouncedBatch ----------
T 'D01' 'add-request-writes-pending-json' {
    $sd = New-StateDir
    $r = Add-ReloadRequest -Owner 'devin' -Paths @('main\java\A.java','x.md') -Note 'n1' -StateDir $sd
    Assert-True $r.ok "reason=$($r.reason)"
    Assert-True (Test-Path $r.path) 'pending file missing'
    Assert-True ($r.path -match 'pending') 'under pending dir'
    $j = Get-Content $r.path -Raw | ConvertFrom-Json
    Assert-Eq $j.schema 'awx.port-reload-request.v1' 'schema'
    Assert-Eq $j.owner 'devin' 'owner'
    Assert-Eq (@($j.paths).Count) 2 'paths count'
}
T 'D02' 'debounce-empty-dir' {
    $sd = New-StateDir
    $r = Get-DebouncedBatch -DebounceSec 20 -StateDir $sd
    Assert-True $r.ok 'ok'
    Assert-True $r.quiescent 'empty = quiescent'
    Assert-True ($null -eq $r.batch) 'no batch'
    Assert-Eq $r.pending 0 'pending=0'
}
T 'D03' 'debounce-fresh-not-quiescent' {
    $sd = New-StateDir
    Add-ReloadRequest -Owner 'a' -Paths @('f1') -StateDir $sd | Out-Null
    $r = Get-DebouncedBatch -DebounceSec 20 -StateDir $sd
    Assert-True $r.ok 'ok'
    Assert-True (-not $r.quiescent) 'fresh events = not quiescent'
    Assert-True ($null -eq $r.batch) 'no batch while debouncing'
    Assert-True ($r.retryAfterSec -gt 0 -and $r.retryAfterSec -le 20) "retryAfterSec=$($r.retryAfterSec)"
    Assert-Eq (@(Get-ChildItem (Join-Path $sd 'port-reload\pending') -File).Count) 1 'pending file must NOT be consumed'
}
T 'D04' 'debounce-quiet-merges-and-consumes' {
    $sd = New-StateDir
    $p1 = (Add-ReloadRequest -Owner 'a' -Paths @('f1','f2') -Note 'n1' -StateDir $sd).path
    Start-Sleep -Milliseconds 50
    $p2 = (Add-ReloadRequest -Owner 'b' -Paths @('f2','f3') -StateDir $sd).path
    foreach ($p in @($p1,$p2)) { (Get-Item $p).LastWriteTime = (Get-Date).AddSeconds(-30) }
    $r = Get-DebouncedBatch -DebounceSec 20 -StateDir $sd
    Assert-True $r.ok 'ok'
    Assert-True $r.quiescent 'quiescent'
    Assert-True ($null -ne $r.batch) 'batch expected'
    Assert-Eq (@($r.batch.paths).Count) 3 'merged unique paths'
    Assert-Eq (@($r.batch.owners).Count) 2 'owners merged'
    Assert-Eq (@(Get-ChildItem (Join-Path $sd 'port-reload\pending') -File).Count) 0 'pending consumed'
    Assert-True ($r.movedTo -and (Test-Path $r.movedTo)) 'files moved to consumed dir'
    Assert-Eq (@(Get-ChildItem $r.movedTo -File).Count) 2 '2 files moved'
}
T 'D05' 'debounce-last-event-wins' {
    $sd = New-StateDir
    $p1 = (Add-ReloadRequest -Owner 'a' -Paths @('old') -StateDir $sd).path
    (Get-Item $p1).LastWriteTime = (Get-Date).AddSeconds(-60)
    $p2 = (Add-ReloadRequest -Owner 'b' -Paths @('new') -StateDir $sd).path   # fresh -> blocks batch
    $r = Get-DebouncedBatch -DebounceSec 20 -StateDir $sd
    Assert-True (-not $r.quiescent) 'one fresh event blocks the whole batch'
    Assert-True ($null -eq $r.batch) 'no batch'
}
T 'D06' 'debounce-default-20' {
    $sd = New-StateDir
    $p = (Add-ReloadRequest -Owner 'a' -Paths @('f') -StateDir $sd).path
    (Get-Item $p).LastWriteTime = (Get-Date).AddSeconds(-10)
    $r = Get-DebouncedBatch -StateDir $sd          # default must be 20s
    Assert-True (-not $r.quiescent) '10s old < 20s default'
    (Get-Item $p).LastWriteTime = (Get-Date).AddSeconds(-25)
    $r2 = Get-DebouncedBatch -StateDir $sd
    Assert-True $r2.quiescent '25s old > 20s default'
}
T 'D07' 'batch-id-and-times' {
    $sd = New-StateDir
    $p = (Add-ReloadRequest -Owner 'a' -Paths @('f') -StateDir $sd).path
    (Get-Item $p).LastWriteTime = (Get-Date).AddSeconds(-30)
    $r = Get-DebouncedBatch -DebounceSec 20 -StateDir $sd
    Assert-True ($r.batch.batchId) 'batchId'
    Assert-True ($r.batch.newestAtIso -and $r.batch.oldestAtIso) 'time bounds'
}

Write-Host ("RESULT pass={0} fail={1}" -f $script:Pass, $script:Fail)
if ($script:Fail -gt 0) { exit 1 } else { exit 0 }
