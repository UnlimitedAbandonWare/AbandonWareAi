#requires -Version 5.1
<#
.SYNOPSIS
  stale_proc_reaper.ps1 테스트 — 지시서 W6·W8·A7.
  (a) 10h 미만 제외 (b) 보호 포트 LISTEN 조상 제외 (c) Grok 계열 조상 제외
  (d) 고아 후보 포함 (e) DryRun 무살해 (f) Apply 가짜 후보만 종료
  구간: 9h 제외 / 15h 유휴 포함 / 15h CPU 증가 제외 / 25h include_if_idle·skip
  DEGRADED 자동 강등 / 기록 zip 이동(삭제 아님).
  나이는 -Now·합성 테이블 주입. 실제 10시간 대기 없음.
  exit 0 = 전부 PASS.
#>
[CmdletBinding()]
param([switch]$UnitOnly, [switch]$IdentityOnly, [switch]$TrackedOnly, [switch]$UseScheduledTask, [switch]$WaitForScheduledReap)
$ErrorActionPreference = 'Stop'
$script:pass = 0; $script:fail = 0; $script:failedNames = @()
function T([string]$name, [bool]$cond, [string]$note = '') {
    if ($cond) { $script:pass++; Write-Host "PASS $name" }
    else { $script:fail++; $script:failedNames += $name; Write-Host "FAIL $name :: $note" }
}

try {
$troot = Split-Path -Parent $PSScriptRoot
Write-Host "DBG0 root=[$troot] pss=[$PSScriptRoot]"
. (Join-Path $PSScriptRoot 'stale_proc_reaper.ps1')   # dot-source → 함수만 (가드가 main 차단)
$ErrorActionPreference = 'Stop'
$cfgPath = Join-Path $troot 'configs\stale-proc-reaper.yaml'
Write-Host "DBG root=$troot pss=$PSScriptRoot cfg=$cfgPath"
$cfg = Read-ReaperConfig $cfgPath
} catch { Write-Host ("DBGERR " + $_.Exception.GetType().Name + " param=" + $_.Exception.ParameterName + " at=" + $_.InvocationInfo.ScriptLineNumber + " line=" + $_.InvocationInfo.Line.Trim()); throw }

if ($IdentityOnly) {
    # Keep live verification scoped to one explicitly created process and its independently observed child.
    $fixture = Join-Path ([IO.Path]::GetTempPath()) ("demo1-reap-" + [guid]::NewGuid().ToString('N'))
    $rootProcess = $null; $childProcess = $null
    $realConnMap = ${function:Get-ConnPidMap}
    try {
        [void][IO.Directory]::CreateDirectory($fixture)
        $childFile = Join-Path $fixture 'child.pid'
        $worker = @'
param($ChildFile)
$kid = Start-Process powershell.exe -WindowStyle Hidden -PassThru -ArgumentList '-NoProfile','-NonInteractive','-Command','Start-Sleep -Seconds 120'
[IO.File]::WriteAllText($ChildFile, [string]$kid.Id)
Start-Sleep -Seconds 120
'@
        $workerPath = Join-Path $fixture 'worker.ps1'
        [IO.File]::WriteAllText($workerPath, $worker)
        $rootProcess = Start-Process powershell.exe -WindowStyle Hidden -PassThru -ArgumentList @(
            '-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',('"' + $workerPath + '"'),('"' + $childFile + '"'))
        $deadline = [DateTime]::UtcNow.AddSeconds(15)
        while (-not (Test-Path -LiteralPath $childFile) -and [DateTime]::UtcNow -lt $deadline) { Start-Sleep -Milliseconds 100 }
        $childProcess = Get-Process -Id ([int]([IO.File]::ReadAllText($childFile))) -ErrorAction Stop
        [void]$childProcess.Handle
        $cim = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $rootProcess.Id) -ErrorAction Stop
        $birth = $cim.CreationDate.ToUniversalTime().Ticks

        $mismatch = Invoke-IdentityBoundReap -ProcessId $rootProcess.Id -CreationUtc ($birth - 10000000) -GraceSec 2
        T 'stale-generation-spares-target' ($mismatch -eq 'skip-pid-reuse' -and -not $rootProcess.HasExited) $mismatch

        function Get-ConnPidMap { @{ complete = $false; listen = @{}; estab = @{} } }
        $unknown = Invoke-IdentityBoundReap -ProcessId $rootProcess.Id -CreationUtc $birth -GraceSec 2
        T 'connection-inventory-failure-spares-target' ($unknown -eq 'skip-network-unknown' -and -not $rootProcess.HasExited) $unknown

        function Get-ConnPidMap { $byPid = @{}; $byPid[$rootProcess.Id] = @(19181); @{ complete = $true; listen = @{}; estab = $byPid } }
        $connected = Invoke-IdentityBoundReap -ProcessId $rootProcess.Id -CreationUtc $birth -GraceSec 2
        T 'new-connection-spares-target' ($connected -eq 'skip-network-active' -and -not $rootProcess.HasExited) $connected

        Set-Item Function:\Get-ConnPidMap -Value $realConnMap
        $done = Invoke-IdentityBoundReap -ProcessId $rootProcess.Id -CreationUtc $birth -GraceSec 2
        T 'exact-process-exit-confirmed' ($done -eq 'killed-force' -and $rootProcess.HasExited) $done
        T 'unselected-descendant-spared' (-not $childProcess.HasExited)
    } finally {
        Set-Item Function:\Get-ConnPidMap -Value $realConnMap
        foreach ($p in @($rootProcess, $childProcess)) {
            if ($p) {
                try { if (-not $p.HasExited) { $p.Kill(); [void]$p.WaitForExit(5000) } } finally { $p.Dispose() }
            }
        }
        if (Test-Path -LiteralPath $childFile -PathType Leaf) { Remove-Item -LiteralPath $childFile }
        if ($workerPath -and (Test-Path -LiteralPath $workerPath -PathType Leaf)) { Remove-Item -LiteralPath $workerPath }
        if (Test-Path -LiteralPath $fixture -PathType Container) { [IO.Directory]::Delete($fixture) }
    }
    Write-Host "== RESULT: pass=$script:pass fail=$script:fail =="
    if ($script:fail) { exit 1 }
    exit 0
}

if ($TrackedOnly) {
    $fixture = Join-Path ([IO.Path]::GetTempPath()) ("demo1-tracked-" + [guid]::NewGuid().ToString('N'))
    $workerPath = Join-Path $fixture 'launch.ps1'
    $stopFile = Join-Path $fixture 'release'
    $pidsFile = Join-Path $fixture 'children.json'
    $testLogDir = if ($UseScheduledTask) { Join-Path $troot $cfg.log_dir } else { $fixture }
    $launcher = $null; $trackedChild = $null; $untrackedChild = $null
    $receiptFiles = @()
    try {
        [void][IO.Directory]::CreateDirectory($fixture)
        $launcherText = @'
param($Reaper, $ReceiptDir, $PidsFile, $StopFile, [int]$ChildLifetimeSec)
$ErrorActionPreference = 'Stop'
$args0 = @('-NoProfile','-NonInteractive','-Command',"[System.Threading.Thread]::Sleep($($ChildLifetimeSec * 1000))")
$psi = [Diagnostics.ProcessStartInfo]::new('powershell.exe', ($args0 -join ' '))
$psi.UseShellExecute = $false
$psi.CreateNoWindow = $true
$one = [Diagnostics.Process]::Start($psi)
$two = Start-Process powershell.exe -ArgumentList $args0 -PassThru -WindowStyle Hidden
[IO.File]::WriteAllText($PidsFile, (@{ tracked = $one.Id; untracked = $two.Id } | ConvertTo-Json -Compress))
$env:AWX_REAPER_SESSION_PID = [string]$PID
$env:AWX_REAPER_SESSION_START = [string]((Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks)
& $Reaper -TrackChildPid $one.Id -TrackSessionHelper -LogDir $ReceiptDir
if ($LASTEXITCODE -ne 0) { exit 2 }
$until = [DateTime]::UtcNow.AddSeconds(30)
while (-not (Test-Path -LiteralPath $StopFile) -and [DateTime]::UtcNow -lt $until) { Start-Sleep -Milliseconds 100 }
'@
        [IO.File]::WriteAllText($workerPath, $launcherText)
        $reaperFile = Join-Path $PSScriptRoot 'stale_proc_reaper.ps1'
        $childLifetimeSec = if ($WaitForScheduledReap) { 3000 } else { 150 }
        $args0 = @('-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File') +
            @($workerPath, $reaperFile, $testLogDir, $pidsFile, $stopFile | ForEach-Object { '"' + $_ + '"' }) + $childLifetimeSec
        $launcher = Start-Process powershell.exe -ArgumentList $args0 -PassThru -WindowStyle Hidden
        $until = [DateTime]::UtcNow.AddSeconds(12)
        while (-not (Test-Path -LiteralPath $pidsFile) -and [DateTime]::UtcNow -lt $until) { Start-Sleep -Milliseconds 100 }
        $children = Get-Content -LiteralPath $pidsFile -Raw | ConvertFrom-Json
        $trackedChild = Get-Process -Id $children.tracked -ErrorAction Stop
        $untrackedChild = Get-Process -Id $children.untracked -ErrorAction Stop
        [void]$trackedChild.Handle; [void]$untrackedChild.Handle
        $wmi = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $trackedChild.Id) -ErrorAction Stop
        $stem = "{0}-{1}" -f $trackedChild.Id, $wmi.CreationDate.ToUniversalTime().Ticks
        $trackDir = Join-Path $testLogDir 'tracked'
        $pending = Join-Path $trackDir "$stem.pending.json"
        $done = Join-Path $trackDir "$stem.killed-force.json"
        $receiptFiles = @($pending, $done, (Join-Path $trackDir "$stem.vanished.json"), (Join-Path $trackDir "$stem.skip-pid-reuse.json"))
        while (-not (Test-Path -LiteralPath $pending) -and [DateTime]::UtcNow -lt $until) { Start-Sleep -Milliseconds 100 }
        T 'launcher-registered-exact-child' (Test-Path -LiteralPath $pending)
        $fakeRegistration = $false
        try { $null = Register-ReaperChild -ChildPid $untrackedChild.Id -StateDir $testLogDir } catch { $fakeRegistration = $true }
        T 'registration-rejects-child-owned-by-another-launcher' $fakeRegistration
        $snapshot = @{ Procs = @(Get-ProcTable); Cfg = $cfg; SelfPid = $PID; ListenerPidMap = @{} }
        $protection = Get-TickProtectedSet @snapshot
        if (-not $UseScheduledTask) {
            $aliveOwner = @(Invoke-TrackedReaper -Prot $protection -StateDir $testLogDir -Limit 1 -GraceSec 2 |
                Where-Object pid -eq $trackedChild.Id)
            T 'live-launcher-spares-child' ($aliveOwner.result -eq 'keep-live-guard' -and -not $trackedChild.HasExited)
            $previewOwner = @(Invoke-TrackedReaper -Prot $protection -StateDir $testLogDir -Limit 1 -GraceSec 2 -Preview)
            T 'preview-reports-live-owner-without-action' ($previewOwner.result -eq 'keep-live-guard' -and -not $trackedChild.HasExited -and (Test-Path -LiteralPath $pending))
        }
        [IO.File]::WriteAllText($stopFile, 'complete')
        T 'launcher-exit-confirmed' ($launcher.WaitForExit(6000) -and $launcher.ExitCode -eq 0)
        if ($UseScheduledTask) {
            $auditPath = Join-Path $testLogDir ('audit-' + (Get-Date -Format yyyyMMdd) + '.jsonl')
            Start-ScheduledTask -TaskName 'Demo1-StaleProcReaper' -ErrorAction Stop
            $until = [DateTime]::UtcNow.AddSeconds(100)
            $firstScheduled = $false
            while (-not $firstScheduled -and [DateTime]::UtcNow -lt $until) {
                Start-Sleep -Milliseconds 750
                if (-not (Test-Path -LiteralPath $auditPath)) { continue }
                $firstScheduled = [bool]@(Get-Content -LiteralPath $auditPath -Tail 2200 |
                    Where-Object { $_ -match '"result":"watch-idle"' -and $_ -match ('"pid":' + $trackedChild.Id + '[,}]') } |
                    Where-Object { $_ -match ('"creationUtc":' + $wmi.CreationDate.ToUniversalTime().Ticks + '[,}]') }).Count
            }
            T 'scheduled-first-idle-sample-preserves-owned-child' ($firstScheduled -and
                -not $trackedChild.HasExited -and (Test-Path -LiteralPath $pending))
            if ($firstScheduled -and $WaitForScheduledReap) {
                # Subsequent runs are issued by Task Scheduler at the installed cadence.
                $exited = $trackedChild.WaitForExit(42 * 60 * 1000)
                $recordUntil = [DateTime]::UtcNow.AddSeconds(10)
                while ($exited -and -not (Test-Path -LiteralPath $done) -and [DateTime]::UtcNow -lt $recordUntil) {
                    Start-Sleep -Milliseconds 200
                }
                T 'scheduled-reap-confirms-owned-exit-and-receipt' ($exited -and (Test-Path -LiteralPath $done))
            }
        } else {
            $snapshot.Procs = @(Get-ProcTable)
            $external = Get-TickProtectedSet @snapshot -ExternPids @($trackedChild.Id)
            $previewExternal = @(Invoke-TrackedReaper -Prot $external -StateDir $testLogDir -Limit 1 -GraceSec 2 -Preview)
            $null = Invoke-TrackedReaper -Prot $external -StateDir $testLogDir -Limit 1 -GraceSec 2
            T 'orphan-with-active-external-record-is-spared' ($previewExternal.result -eq 'keep-protected' -and -not $trackedChild.HasExited -and (Test-Path -LiteralPath $pending))
            $protection = Get-TickProtectedSet @snapshot
            $observed = @{ previous = @{}; next = @{}; now = [datetime]::UtcNow }
            $first = @(Invoke-TrackedReaper -Prot $protection -StateDir $testLogDir -Limit 1 -GraceSec 2 -Observation $observed)
            T 'first-ownerless-sample-waits-for-cooperative-exit' ($first.result -eq 'watch-idle' -and -not $trackedChild.HasExited)
            $second = @{ previous = $observed.next; next = @{}; now = $observed.now.AddMinutes(30) }
            $previewEligible = @(Invoke-TrackedReaper -Prot $protection -StateDir $testLogDir -Limit 1 -GraceSec 2 -Observation $second -Preview)
            T 'preview-eligible-orphan-is-spared' ($previewEligible.result -eq 'candidate-live-recheck-required' -and -not $trackedChild.HasExited -and (Test-Path -LiteralPath $pending))
            $null = Invoke-TrackedReaper -Prot $protection -StateDir $testLogDir -Limit 1 -GraceSec 2 -Observation $second
            T 'tracked-orphan-exited-with-terminal-receipt' ((Test-Path -LiteralPath $done) -and $trackedChild.HasExited)
        }
        T 'unregistered-sibling-spared' (-not $untrackedChild.HasExited)
    } finally {
        foreach ($p in @($launcher, $trackedChild, $untrackedChild)) {
            if ($p) {
                try { if (-not $p.HasExited) { $p.Kill(); [void]$p.WaitForExit(5000) } } finally { $p.Dispose() }
            }
        }
        foreach ($path in @($workerPath, $stopFile, $pidsFile) + $receiptFiles) {
            if (Test-Path -LiteralPath $path -PathType Leaf) { Remove-Item -LiteralPath $path }
        }
        if (-not $UseScheduledTask -and (Test-Path -LiteralPath (Join-Path $fixture 'tracked') -PathType Container)) {
            [IO.Directory]::Delete((Join-Path $fixture 'tracked'))
        }
        if (Test-Path -LiteralPath $fixture -PathType Container) { [IO.Directory]::Delete($fixture) }
    }
    Write-Host "== RESULT: pass=$script:pass fail=$script:fail =="
    if ($script:fail) { exit 1 }
    exit 0
}

$sandbox = Join-Path $troot 'var\stale-proc-reaper-test'
$testPids = @()

function New-FakeProc($procId, $ppid, $name, $cmd, [datetime]$start, [string]$owner = 'ME\me') {
    [PSCustomObject]@{
        ProcessId = [int]$procId; ParentProcessId = [int]$ppid; Name = $name
        CommandLine = $cmd; ExecutablePath = "C:\fake\$name"; CreationDate = $start
        KernelModeTime = [int64]10000000; UserModeTime = [int64]10000000
        WorkingSetSize = [int64](10MB); Owner = $owner
    }
}

function Find-PidsByCmd([string]$rx) {
    # 실제 sleeper 자식만: subprocess 런처(부모)와 이미 죽은 PID 제외
    @(Get-CimInstance Win32_Process | Where-Object {
        $_.CommandLine -match $rx -and $_.CommandLine -notmatch 'subprocess'
    } | ForEach-Object { [int]$_.ProcessId } | Where-Object {
        $null -ne (Get-Process -Id $_ -ErrorAction SilentlyContinue)
    })
}

try {
    # ===================== 유닛: 합성 테이블 + 주입 시계 =====================
    $now = Get-Date
    $fake = @(
        (New-FakeProc 100 4 'powershell.exe' 'self' $now.AddHours(-30)),
        (New-FakeProc 200 9999 'python.exe' 'python sleep.py' $now.AddHours(-15)),
        (New-FakeProc 201 9998 'node.exe' 'node x.js' $now.AddHours(-9)),
        (New-FakeProc 202 9997 'python.exe' 'python spin.py' $now.AddHours(-15)),
        (New-FakeProc 203 9996 'python.exe' 'python old.py' $now.AddHours(-25)),
        (New-FakeProc 300 4 'java.exe' 'java -jar server.jar' $now.AddHours(-50)),
        (New-FakeProc 204 300 'python.exe' 'python child-of-server.py' $now.AddHours(-15)),
        (New-FakeProc 400 4 'grokbot_connector.exe' 'grokbot connector' $now.AddHours(-40)),
        (New-FakeProc 205 400 'python.exe' 'python child-of-grok.py' $now.AddHours(-15)),
        (New-FakeProc 206 9995 'python.exe' 'python sys.py' $now.AddHours(-15) 'NT AUTHORITY\SYSTEM'),
        (New-FakeProc 207 9994 'svchost.exe' 'svchost -k netsvcs' $now.AddHours(-15)),
        (New-FakeProc 208 9993 'cmd.exe' 'cmd /c python -B scripts\git_ship_easy.py' $now.AddHours(-15)),
        (New-FakeProc 209 9992 'chrome.exe' 'chrome --remote-debugging-port=9222 --headless' $now.AddHours(-15)),
        (New-FakeProc 210 9991 'msedge.exe' 'msedge normal-profile' $now.AddHours(-15)),
        (New-FakeProc 211 100 'powershell.exe' 'powershell -File x.ps1' $now.AddHours(-15)),
        (New-FakeProc 500 4 'python.exe' 'python live-test-owner.py' $now.AddHours(-30)),
        (New-FakeProc 212 500 'python.exe' 'python live-test-child.py' $now.AddHours(-15))
    )
    $prot = Get-ProtectedSet -Procs $fake -Cfg $cfg -SelfPid 100 -ListenerPidMap @{18180 = 300} -LeasePids @() -LiveTestPids @(500)
    $delta = @{}
    foreach ($p in $fake) { $delta[[int]$p.ProcessId] = 0 }
    $delta[202] = 500000   # CPU 증가 = 작업 중
    $sel = Select-ReaperCandidates -Procs $fake -Cfg $cfg -ProtectedInfo $prot -CpuDeltaNs $delta -Now $now -CurrentUsers @('ME\me') -OnlyPids @()
    $candPids = @($sel.candidates | ForEach-Object { [int]$_.pid } | Sort-Object)
    $exReason = @{}; foreach ($e in $sel.excluded) { $exReason[[int]$e.pid] = $e.reason }

    T 'U-d-orphan-15h-included' ($candPids -contains 200) "cands=$($candPids -join ',')"
    T 'U-a-9h-excluded-too-recent' ($exReason[201] -eq 'too-recent') "$($exReason[201])"
    T 'U-band-15h-busy-excluded' ($exReason[202] -eq 'busy-cpu-increased') "$($exReason[202])"
    T 'U-25h-include-if-idle' ($candPids -contains 203 -and ($sel.candidates | Where-Object { $_.pid -eq 203 }).band -eq 'older-idle') ''
    T 'U-b-protected-port-ancestor' ($exReason[204] -like 'protected:*listen*') "$($exReason[204])"
    T 'U-c-grokbot-ancestor' ($exReason[205] -like 'protected:*grokbot*') "$($exReason[205])"
    T 'U-foreign-owner-excluded' ($exReason[206] -eq 'foreign-owner') "$($exReason[206])"
    T 'U-nontarget-name-skipped' (-not $exReason.ContainsKey(207) -and -not ($candPids -contains 207)) ''
    T 'U-oneshot-cmd-candidate' ($candPids -contains 208) ''
    T 'U-browser-playwright-candidate' ($candPids -contains 209) ''
    T 'U-browser-plain-excluded' ($exReason[210] -eq 'browser-no-playwright') "$($exReason[210])"
    T 'U-parent-alive-excluded' ($exReason[211] -eq 'parent-alive-not-oneshot') "$($exReason[211])"
    T 'U-live-test-child-protected' ($exReason[212] -like 'protected:*live-test*') "$($exReason[212])"
    T 'U-self-protected' (-not ($candPids -contains 100)) ''

    $cfgSkip = @{} + $cfg; $cfgSkip['older_than_window'] = 'skip'
    $selSkip = Select-ReaperCandidates -Procs $fake -Cfg $cfgSkip -ProtectedInfo $prot -CpuDeltaNs $delta -Now $now -CurrentUsers @('ME\me') -OnlyPids @()
    $skipPids = @($selSkip.candidates | ForEach-Object { [int]$_.pid })
    T 'U-25h-skip-mode-excluded' (-not ($skipPids -contains 203) -and ($skipPids -contains 200)) ''

    # ===================== tick 모드 t1~t13 (two-strike·포트 보고·게이트) =====================
    $tk = Get-TickCfg $cfg
    $tn = Get-Date
    function New-TickProc($procId, $ppid, $name, $cmd, [datetime]$start, [int]$sess = 1, [string]$owner = 'ME\me') {
        [PSCustomObject]@{
            ProcessId = [int]$procId; ParentProcessId = [int]$ppid; Name = $name
            CommandLine = $cmd; ExecutablePath = "C:\fake\$name"; CreationDate = $start
            KernelModeTime = [int64]10000000; UserModeTime = [int64]10000000
            WorkingSetSize = [int64](10MB); SessionId = $sess; Owner = $owner
        }
    }
    $old52 = $tn.AddHours(-52); $old8 = $tn.AddHours(-8)
    $tprocs = @(
        (New-TickProc 3000 4 'cmd.exe' 'cmd /c server' $old52),
        (New-TickProc 3001 3000 'java.exe' 'java -jar a.jar' $old52),
        (New-TickProc 3002 3001 'java.exe' 'java -jar b.jar' $old52),
        (New-TickProc 3003 3002 'node.exe' 'node web.js' $old52),
        (New-TickProc 3100 9999 'cmd.exe' 'cmd /c svc-wrap' $old52),
        (New-TickProc 3101 3100 'ollama.exe' 'ollama serve' $old52),
        (New-TickProc 3199 9998 'cmd.exe' 'cmd /c parent-readable' $old52),
        (New-TickProc 3200 3199 'powershell.exe' $null $old52),
        (New-TickProc 3300 9997 'python.exe' 'python stale.py' $old8),
        (New-TickProc 3400 9996 'cmd.exe' 'cmd /c lockpid' $old8),
        (New-TickProc 3401 3400 'python.exe' 'python lockchild.py' $old8),
        (New-TickProc 3500 9995 'Code.exe' 'Code.exe --folder-uri x' $old8),
        (New-TickProc 3600 9994 'codex.exe' 'C:\Users\x\AppData\Local\OpenAI\Codex\bin\codex.exe mcp' $old8),
        (New-TickProc 3700 9993 'java.exe' 'java lease-listener' $old8),
        (New-TickProc 3800 9992 'python.exe' 'python sess0.py' $old8 0),
        (New-TickProc 3900 9991 'python.exe' 'python gui.py' $old8)
    )
    $tconns = @{ estab = @{}; listen = @{ 18180 = @(3002); 18195 = @(3700) } }
    $tprot = Get-TickProtectedSet -Procs $tprocs -Cfg $cfg -SelfPid 1 -ListenerPidMap @{18180 = 3002; 18195 = 3700} -LeasePids @() -LiveTestPids @() -ExternPids @(3400) -GuiPids @(3900)
    T 't1-18180-chain-all-protected' ($tprot.set.ContainsKey(3000) -and $tprot.set.ContainsKey(3001) -and $tprot.set.ContainsKey(3002) -and $tprot.set.ContainsKey(3003)) ''
    T 't2-ollama-wrapper-ancestor-protected' ($tprot.set.ContainsKey(3100) -and ('' + $tprot.why[3100]) -match 'ancestor') "why=$($tprot.why[3100])"
    T 't3-cmd-unreadable-and-ancestor' ($tprot.set.ContainsKey(3200) -and ('' + $tprot.why[3200]) -match 'cmd-unreadable' -and $tprot.set.ContainsKey(3199)) "w3200=$($tprot.why[3200]) w3199=$($tprot.why[3199])"
    T 't9-extern-pid-subtree' ($tprot.set.ContainsKey(3400) -and $tprot.set.ContainsKey(3401)) ''
    T 't10-ide-name-protected' ($tprot.set.ContainsKey(3500)) ''
    T 't11-codex-exe-path-protected' ($tprot.set.ContainsKey(3600)) "why=$($tprot.why[3600])"
    T 't12-lease-range-listen-protected' ($tprot.set.ContainsKey(3700)) ''
    T 't10-gui-handle-protected' ($tprot.set.ContainsKey(3900)) ''
    T 'tracked-helper-extern-and-descendant-protected' ($tprot.structural.ContainsKey(3400) -and $tprot.structural.ContainsKey(3401))
    T 'tracked-helper-unreadable-branch-protected' ($tprot.structural.ContainsKey(3200) -and $tprot.structural.ContainsKey(3199))
    T 'tracked-helper-gui-protected' ($tprot.structural.ContainsKey(3900))
    T 'tracked-helper-pattern-only-not-structural' (-not $tprot.structural.ContainsKey(3500))
    T 'tracked-server-keeps-external-and-live-test-protection' ($tprot.trackedActivity.ContainsKey(3401) -and
        (Get-TickProtectedSet -Procs $tprocs -Cfg $cfg -SelfPid 1 -ListenerPidMap @{} -LiveTestPids @(3300)).trackedActivity.ContainsKey(3300))
    T 'tracked-server-own-listener-keeps-canonical-stop-path' (-not $tprot.trackedActivity.ContainsKey(3700))
    $bprocs = $tprocs + @(
        (New-TickProc 4100 9990 'cmd.exe' 'cmd /c aomei-wrap' $old8),
        (New-TickProc 4101 4100 'ABCore.exe' '"C:\Program Files (x86)\AOMEI\AOMEI Backupper\6.6.0\ABCore.exe"' $old8),
        (New-TickProc 4102 4101 'powershell.exe' 'powershell -File backup-post.ps1' $old8),
        (New-TickProc 4103 9989 'VSSVC.exe' 'C:\Windows\System32\vssvc.exe' $old8 0 'NT AUTHORITY\SYSTEM'),
        (New-TickProc 4104 9988 'Backupper.exe' '"C:\Program Files (x86)\AOMEI\AOMEI Backupper\6.6.0\Backupper.exe"' $old8)
    )
    $bprot = Get-TickProtectedSet -Procs $bprocs -Cfg $cfg -SelfPid 1 -ListenerPidMap @{18180 = 3002; 18195 = 3700} -LeasePids @() -LiveTestPids @() -ExternPids @(3400) -GuiPids @(3900)
    T 'aomei-vss-subtree-and-ancestor-protected' ($bprot.set.ContainsKey(4100) -and $bprot.set.ContainsKey(4101) -and $bprot.set.ContainsKey(4102) -and $bprot.set.ContainsKey(4103) -and $bprot.set.ContainsKey(4104)) ''
    T 'aomei-vss-structural-and-tracked-activity-protected' ($bprot.structural.ContainsKey(4100) -and $bprot.structural.ContainsKey(4101) -and $bprot.structural.ContainsKey(4102) -and $bprot.structural.ContainsKey(4103) -and $bprot.trackedActivity.ContainsKey(4102)) ''
    $bprocsOrder = $tprocs + @(
        (New-TickProc 4200 9987 'Code.exe' 'Code.exe --folder-uri wrap' $old8),
        (New-TickProc 4201 4200 'ABCore.exe' '"C:\Program Files (x86)\AOMEI\AOMEI Backupper\6.6.0\ABCore.exe"' $old8),
        (New-TickProc 4202 4201 'powershell.exe' 'powershell -File backup-post-under-code.ps1' $old8)
    )
    $bprotOrder = Get-TickProtectedSet -Procs $bprocsOrder -Cfg $cfg -SelfPid 1 -ListenerPidMap @{18180 = 3002; 18195 = 3700} -LeasePids @() -LiveTestPids @() -ExternPids @(3400) -GuiPids @(3900)
    T 'aomei-under-pattern-ancestor-keeps-tracked-activity-and-structural' ($bprotOrder.structural.ContainsKey(4200) -and $bprotOrder.structural.ContainsKey(4201) -and $bprotOrder.structural.ContainsKey(4202) -and $bprotOrder.trackedActivity.ContainsKey(4200) -and $bprotOrder.trackedActivity.ContainsKey(4201) -and $bprotOrder.trackedActivity.ContainsKey(4202)) ''
    $sampleTime = [datetime]::UtcNow
    $sampleProc = @{ Name='powershell.exe'; KernelModeTime=0L; UserModeTime=0L }
    $brokenHistory = @{ now=$sampleTime; previous=@{ sample=@{ last=$sampleTime.AddMinutes(-30).Ticks; cpu=0L } }; next=@{} }
    $sample = Get-ReaperHelperObservation $sampleProc 'sample' $brokenHistory
    T 'missing-first-tracked-sample-cannot-authorize-force' ($sample -and -not $sample.ready)
    $brokenHistory.previous.sample.first = 'invalid'
    $sample = Get-ReaperHelperObservation $sampleProc 'sample' $brokenHistory
    T 'malformed-first-tracked-sample-cannot-authorize-force' ($sample -and -not $sample.ready)
    $brokenHistory.previous.sample = @{ first=$sampleTime.AddMinutes(-30).Ticks; last=$sampleTime.AddMinutes(-30).Ticks; cpu=0L }
    $sampleProc.UserModeTime = 10L
    $sample = Get-ReaperHelperObservation $sampleProc 'sample' $brokenHistory
    T 'new-tracked-cpu-activity-restarts-the-idle-clock' ($sample -and -not $sample.ready)

    $retentionDir = Join-Path $sandbox 'retention'
    $trackedDir = Join-Path $retentionDir 'tracked'
    [void][IO.Directory]::CreateDirectory($trackedDir)
    $oldTerminal = Join-Path $trackedDir '8000-100.vanished.json'
    $newTerminal = Join-Path $trackedDir '8000-101.vanished.json'
    $oldPending = Join-Path $trackedDir '8000-102.pending.json'
    $wrongIdentity = Join-Path $trackedDir '8000-103.vanished.json'
    foreach ($entry in @(@($oldTerminal,100),@($newTerminal,101),@($oldPending,102),@($wrongIdentity,104))) {
        [IO.File]::WriteAllText($entry[0], (@{ schema='demo1.reaper-child.v1'; pid=8000; creationUtc=$entry[1] } | ConvertTo-Json))
    }
    foreach ($path in @($oldTerminal,$oldPending,$wrongIdentity)) { [IO.File]::SetLastWriteTimeUtc($path, $sampleTime.AddDays(-8)) }
    $trimmed = Remove-ExpiredReaperReceipts $retentionDir $sampleTime.AddDays(-7) 10
    T 'retention-only-removes-expired-matching-terminal-receipt' ($trimmed.removed -eq 1 -and $trimmed.skipped -eq 1 -and
        $trimmed.bytes -gt 0 -and -not (Test-Path -LiteralPath $oldTerminal) -and
        (Test-Path -LiteralPath $newTerminal) -and (Test-Path -LiteralPath $oldPending) -and (Test-Path -LiteralPath $wrongIdentity))
    & {
        . (Join-Path $PSScriptRoot 'agent_test_server.ps1') -Action stop -Agent fixture
        $context = @{ Agent='fixture' }
        $receipt = @{ pid=7777; leaseId='fixture-lease'; managementLeaseId=''; port=18199; managementPort=0; state='running'; session='fixture' }
        $lease = @{ leaseId='fixture-lease'; port=18199; pid=$null; state='reserved'; expiresAt=[datetimeoffset]::UtcNow.AddMinutes(5).ToString('o') }
        function Assert-AtsLeaseOwner { $lease }
        function Get-AtsIdentity { $null }
        function Stop-AtsJvm { throw 'unexpected-force-stop' }
        function Test-AtsPortFree { $true }
        function Invoke-AtsLease { $null }
        function Write-AtsReceipt {}
        $protectedLease = try { $null = Stop-AtsServer $context $receipt -ExitedOnly; $false }
            catch { $_.Exception.Message -eq 'lease-heartbeat-live-or-unverified' }
        T 'recent-port-lease-heartbeat-defers-exited-server-cleanup' $protectedLease
        $lease.expiresAt = [datetimeoffset]::UtcNow.AddMinutes(-5).ToString('o')
        $released = Stop-AtsServer $context $receipt -ExitedOnly
        T 'expired-owned-ports-release-after-natural-exit-without-force' ($released.ok -and $released.leaseReleased -and $receipt.state -eq 'stopped')
    }
    $preview = (& powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'install_stale_proc_reaper_task.ps1') -WhatIf | Out-String)
    T 'default-reinstall-keeps-safe-tracked-cadence' ($LASTEXITCODE -eq 0 -and $preview -match 'profile=tracked5' -and $preview -match 'PT5M\+AtLogOn' -and $preview -match '-Tick -ReapTracked' -and $preview -notmatch '(?i)\s-Apply\b')
    $retentionAt = [datetimeoffset]'2026-11-29T00:00:00Z'
    $retentionState = @{ lastReceiptRetentionAt = $retentionAt.ToString('o') }
    T 'fast-tick-defers-receipt-retention' (-not (Test-TickReceiptRetentionDue $retentionState $retentionAt.AddMinutes(5).UtcDateTime))
    T 'receipt-retention-runs-again-after-30m' (Test-TickReceiptRetentionDue $retentionState $retentionAt.AddMinutes(30).UtcDateTime)
    T 'receipt-retention-runs-with-legacy-state' (Test-TickReceiptRetentionDue @{} $retentionAt.UtcDateTime)

    # --- 판정: 두 tick 주입, strike 누적/리셋 ---
    $jArgs = @{ Procs = $tprocs; Conns = $tconns; Prot = $tprot; Cfg = $cfg; TCfg = $tk; OwnerMap = @{}; CurrentUsers = @('ME\me') }
    $j1 = Invoke-TickJudge @jArgs -PrevEntries @{} -Now $tn
    $j2 = Invoke-TickJudge @jArgs -PrevEntries $j1.entries -Now $tn.AddMinutes(30)
    $row = { param($j, $pid0) @($j.rows | Where-Object { $_.pid -eq $pid0 })[0] }
    T 't4-first-idle-strike1-watch' ((& $row $j1 3300).strike -eq 1 -and (& $row $j1 3300).decision -eq 'watch') "d=$((& $row $j1 3300).decision) s=$((& $row $j1 3300).strike)"
    T 't4-second-idle-strike2-action' ((& $row $j2 3300).strike -eq 2 -and (& $row $j2 3300).decision -eq 'action') "d=$((& $row $j2 3300).decision) s=$((& $row $j2 3300).strike)"
    T 't1-judge-protected-not-action' (@($j2.rows | Where-Object { $_.pid -in 3000,3001,3002,3003 -and $_.decision -eq 'action' }).Count -eq 0) ''
    T 't10-session0-skipped' ($null -eq (& $row $j2 3800)) '세션0은 판정 대상 자체가 아님'

    # t5 리셋 경로
    $p5 = (New-TickProc 4100 9001 'python.exe' 'python busy.py' $old8)
    $p5par = (New-TickProc 9001 4 'cmd.exe' 'cmd /c parent' $old8.AddHours(-1))
    $p5b = (New-TickProc 4100 9001 'python.exe' 'python busy.py' $old8); $p5b.UserModeTime = [int64]20000000
    $p5c = New-TickProc 4100 9001 'python.exe' 'python busy.py' $old8.AddHours(1)
    $r5prot = Get-TickProtectedSet -Procs @($p5, $p5b, $p5c) -Cfg $cfg -SelfPid 1 -ListenerPidMap @{} -LeasePids @() -LiveTestPids @() -ExternPids @() -GuiPids @()
    $r5protPar = Get-TickProtectedSet -Procs @($p5, $p5par) -Cfg $cfg -SelfPid 1 -ListenerPidMap @{} -LeasePids @() -LiveTestPids @() -ExternPids @() -GuiPids @()
    $e5 = (Invoke-TickJudge -Procs @($p5) -Conns @{estab=@{};listen=@{}} -Prot $r5prot -Cfg $cfg -TCfg $tk -PrevEntries @{} -Now $tn -OwnerMap @{} -CurrentUsers @('ME\me')).entries
    $r5a = Invoke-TickJudge -Procs @($p5b) -Conns @{estab=@{};listen=@{}} -Prot $r5prot -Cfg $cfg -TCfg $tk -PrevEntries $e5 -Now $tn.AddMinutes(30) -OwnerMap @{} -CurrentUsers @('ME\me')
    T 't5a-cpu-increased-reset' ((& $row $r5a 4100).strike -eq 0 -and (& $row $r5a 4100).reason -eq 'cpu-increased') "r=$((& $row $r5a 4100).reason)"
    $pUnknownCpu = New-TickProc 4100 9001 'python.exe' 'python busy.py' $old8
    $pUnknownCpu.KernelModeTime = $null; $pUnknownCpu.UserModeTime = $null
    $jUnknownCpu = Invoke-TickJudge -Procs @($pUnknownCpu) -Conns @{estab=@{};listen=@{}} -Prot $r5prot -Cfg $cfg -TCfg $tk -PrevEntries $e5 -Now $tn.AddMinutes(30) -OwnerMap @{} -CurrentUsers @('ME\me')
    T 'missing-cpu-cannot-authorize-a-strike' ((& $row $jUnknownCpu 4100).reason -eq 'cpu-unreadable' -and -not $jUnknownCpu.entries.ContainsKey((Get-TickKey $pUnknownCpu)))
    $r5b = Invoke-TickJudge -Procs @($p5) -Conns @{estab=@{4100=@(5001)};listen=@{}} -Prot $r5prot -Cfg $cfg -TCfg $tk -PrevEntries $e5 -Now $tn.AddMinutes(30) -OwnerMap @{} -CurrentUsers @('ME\me')
    T 't5b-established-reset' ((& $row $r5b 4100).strike -eq 0 -and (& $row $r5b 4100).reason -eq 'established') "r=$((& $row $r5b 4100).reason)"
    $r5c = Invoke-TickJudge -Procs @($p5c) -Conns @{estab=@{};listen=@{}} -Prot $r5prot -Cfg $cfg -TCfg $tk -PrevEntries $e5 -Now $tn.AddMinutes(30) -OwnerMap @{} -CurrentUsers @('ME\me')
    T 't5c-pid-reuse-strike0' ((& $row $r5c 4100).strike -eq 0 -and (& $row $r5c 4100).reason -eq 'pid-reuse') "r=$((& $row $r5c 4100).reason)"
    $r5d = Invoke-TickJudge -Procs @($p5, $p5par) -Conns @{estab=@{};listen=@{}} -Prot $r5protPar -Cfg $cfg -TCfg $tk -PrevEntries $e5 -Now $tn.AddMinutes(30) -OwnerMap @{} -CurrentUsers @('ME\me')
    T 't5d-parent-revived-reset' ((& $row $r5d 4100).strike -eq 0 -and (& $row $r5d 4100).reason -eq 'parent-alive') "r=$((& $row $r5d 4100).reason)"

    # t6 상한
    $six = @(4000..4005 | ForEach-Object { New-TickProc $_ 8800 'python.exe' "python s$_.py" $old8 })
    $sprot = Get-TickProtectedSet -Procs $six -Cfg $cfg -SelfPid 1 -ListenerPidMap @{} -LeasePids @() -LiveTestPids @() -ExternPids @() -GuiPids @()
    $sj1 = Invoke-TickJudge -Procs $six -Conns @{estab=@{};listen=@{}} -Prot $sprot -Cfg $cfg -TCfg $tk -PrevEntries @{} -Now $tn -OwnerMap @{} -CurrentUsers @('ME\me')
    $sj2 = Invoke-TickJudge -Procs $six -Conns @{estab=@{};listen=@{}} -Prot $sprot -Cfg $cfg -TCfg $tk -PrevEntries $sj1.entries -Now $tn.AddMinutes(30) -OwnerMap @{} -CurrentUsers @('ME\me')
    T 't6-max5-actions-per-tick' (@($sj2.rows | Where-Object { $_.decision -eq 'action' }).Count -eq 5 -and @($sj2.rows | Where-Object { $_.decision -eq 'action-capped' }).Count -eq 1) "act=$(@($sj2.rows | Where-Object {$_.decision -eq 'action'}).Count)"

    # t7/t8 모드 게이트
    $flagDir = Join-Path $sandbox 'tick-flags'; New-Item -ItemType Directory -Path $flagDir -Force | Out-Null
    T 't8-gated-few-ticks' ((Resolve-TickMode -ApplySwitch $true -State @{tickCount = 1} -FlagDir $flagDir -TCfg $tk -Degraded $false) -eq 'dryrun-gated') ''
    T 't8-gated-no-approval-flag' ((Resolve-TickMode -ApplySwitch $true -State @{tickCount = 9} -FlagDir $flagDir -TCfg $tk -Degraded $false) -eq 'dryrun-gated') ''
    'x' | Set-Content (Join-Path $flagDir $tk.apply_flag)
    T 't8-apply-when-approved' ((Resolve-TickMode -ApplySwitch $true -State @{tickCount = 9} -FlagDir $flagDir -TCfg $tk -Degraded $false) -eq 'apply') ''
    'x' | Set-Content (Join-Path $flagDir $tk.kill_flag)
    T 't7-disabled-kill-switch' ((Resolve-TickMode -ApplySwitch $true -State @{tickCount = 9} -FlagDir $flagDir -TCfg $tk -Degraded $false) -eq 'disabled') ''
    Remove-Item (Join-Path $flagDir $tk.kill_flag) -Force
    T 't7b-degraded-mode' ((Resolve-TickMode -ApplySwitch $true -State @{tickCount = 9} -FlagDir $flagDir -TCfg $tk -Degraded $true) -eq 'degraded') ''
    T 't7c-tick-alone-dryrun' ((Resolve-TickMode -ApplySwitch $false -State @{tickCount = 9} -FlagDir $flagDir -TCfg $tk -Degraded $false) -eq 'dryrun') ''
    Remove-Item (Join-Path $flagDir $tk.apply_flag) -Force

    # t13 리포트·채널 줄
    $eLog = Join-Path $sandbox 'tick-e2e'; New-Item -ItemType Directory -Path $eLog -Force | Out-Null
    $chan = Join-Path $sandbox 'chan.md'
    $bpT = @{
        Tick = $true; Apply = $false; Root = $troot; ConfigPath = $cfgPath; Now = $tn
        TickProcs = $tprocs; TickConns = $tconns; TickExternPids = @(3400); TickGuiPids = @(3900)
        TickOwnerMap = @{}; TickCurrentUsers = @('ME\me'); TickStateDir = $eLog
        TickReportDir = $eLog; TickChannelPath = $chan; TickSkipHealth = $true
        Quiet = $true; SkipRecords = $true
    }
    $sharedLock = [IO.File]::Open((Join-Path $eLog 'tick.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    try {
        $contendingTick = $bpT.Clone()
        $contendingTick.ReapTracked = $true
        $contendingTick.SkipProcesses = $true
        $script:ReaperExitCode = 0
        Invoke-ReaperTick -BoundParams $contendingTick
        T 'tracked-tick-reports-shared-lock-busy' ($script:ReaperExitCode -eq 14) "code=$script:ReaperExitCode"
        T 'contending-tick-does-not-write-state' (-not (Test-Path (Join-Path $eLog $tk.state_file)))

        $contendingTick.DryRun = $true
        $contendingTick.Quiet = $false
        $contendingTick.HealthUrl = 'http://127.0.0.1:1/'
        $script:ReaperExitCode = 0
        $trackedPreview = Invoke-ReaperTick -BoundParams $contendingTick | ConvertFrom-Json
        T 'tracked-preview-works-during-tick-lock' ($script:ReaperExitCode -eq 0 -and $trackedPreview.mode -eq 'tracked-preview')
        T 'tracked-preview-does-not-write-state' (-not (Test-Path (Join-Path $eLog $tk.state_file)))
    } finally { $sharedLock.Dispose() }
    & {
        $healthTick = $bpT.Clone()
        $healthTick.TickStateDir = Join-Path $sandbox 'tracked-health'
        $healthTick.TickReportDir = $healthTick.TickStateDir
        $healthTick.TickChannelPath = Join-Path $healthTick.TickStateDir 'channel.md'
        $healthTick.ReapTracked = $true
        $healthTick.TickSkipHealth = $false
        $healthTick.TickConns = @{ complete = $true; listen = @{}; estab = @{} }
        $script:trackedHealthCalls = 0
        function Get-HealthStatus {
            $script:trackedHealthCalls++
            if ($script:trackedHealthCalls -eq 1) { return @{ ok = $true; code = 200 } }
            return @{ ok = $false; code = 503 }
        }
        function Invoke-TrackedReaper { [pscustomobject]@{ pid = 8080; creationUtc = 1L; result = 'killed-force' } }
        Invoke-ReaperTick -BoundParams $healthTick
        T 'tracked-action-checks-health-and-fences-on-post-failure' ($script:trackedHealthCalls -eq 2 -and
            $script:ReaperExitCode -eq 12 -and (Test-Path -LiteralPath (Join-Path $healthTick.TickStateDir 'DEGRADED')))
    }
    # Isolate the baseline test state from the contention fixture.
    $eLog = Join-Path $sandbox 'tick-baseline'
    $bpT.TickStateDir = $eLog
    $bpT.TickReportDir = $eLog
    $script:ReaperExitCode = 0
    Invoke-ReaperTick -BoundParams $bpT
    T 't-e2e-tick-exit0' ($script:ReaperExitCode -eq 0) "code=$script:ReaperExitCode"
    $repDay = Join-Path $eLog ('report-{0}.md' -f $tn.ToString('yyyyMMdd'))
    $audDay = Join-Path $eLog ('audit-{0}.jsonl' -f $tn.ToString('yyyyMMdd'))
    T 't13-report-section-written' ((Test-Path $repDay) -and ((Get-Content $repDay -Raw) -match '## tick')) ''
    T 't-e2e-audit-jsonl-written' ((Test-Path $audDay) -and ((Get-Content $audDay | Measure-Object -Line).Lines -ge 1)) ''
    T 't13-no-channel-line-no-change' (-not (Test-Path $chan)) '변화 없음 → 채널 0줄'
    $script:ReaperExitCode = 0
    $bpT.Now = $tn.AddMinutes(30)
    Invoke-ReaperTick -BoundParams $bpT
    $chanTxt = if (Test-Path $chan) { (Get-Content $chan -Raw) } else { '' }
    T 't13-channel-line-on-strike2' ($chanTxt -match 'janitor -> grok \| INFO \| proc-port-janitor tick' -and (($chanTxt.Trim() -split "`n").Count -eq 1) -and ($chanTxt.Trim().Length -le 300)) "len=$($chanTxt.Trim().Length)"
    T 't13-report-two-sections' (((Get-Content $repDay -Raw) -split '## tick').Count -eq 3) ''

    # ===================== A8: 기록 아카이브 (삭제 아닌 zip 이동) =====================
    $recRoot1 = Join-Path $sandbox 'rag-launcher'
    $recRoot2 = Join-Path $sandbox 'grokbot-codex-runs'
    $archRoot = Join-Path $sandbox '_archive'
    foreach ($d in @($recRoot1, $recRoot2, $archRoot)) { New-Item -ItemType Directory -Path $d -Force | Out-Null }
    $fOld = Join-Path $recRoot1 'old.log'; 'x' | Set-Content $fOld; (Get-Item $fOld).LastWriteTime = $now.AddHours(-15)
    $fNew = Join-Path $recRoot1 'new.log'; 'x' | Set-Content $fNew; (Get-Item $fNew).LastWriteTime = $now.AddHours(-1)
    $fAnc = Join-Path $recRoot1 'ancient.log'; 'x' | Set-Content $fAnc; (Get-Item $fAnc).LastWriteTime = $now.AddHours(-25)
    $fDeny = Join-Path $recRoot1 'active.json'; '{}' | Set-Content $fDeny; (Get-Item $fDeny).LastWriteTime = $now.AddHours(-15)
    $fLock = Join-Path $recRoot1 'locked.log'; 'x' | Set-Content $fLock; (Get-Item $fLock).LastWriteTime = $now.AddHours(-15)
    $runDir = Join-Path $recRoot2 'run-old'; New-Item -ItemType Directory -Path $runDir -Force | Out-Null
    $fTrace = Join-Path $runDir 'trace.jsonl'; 'x' | Set-Content $fTrace; (Get-Item $fTrace).LastWriteTime = $now.AddHours(-16); (Get-Item $runDir).LastWriteTime = $now.AddHours(-16)

    $lockFs = [IO.File]::Open($fLock, 'Open', 'ReadWrite', 'None')
    $recCsv = Join-Path $sandbox 'records.csv'
    $ar = Invoke-RecordArchive -Cfg $cfg -Now $now -Roots @($recRoot1, $recRoot2) -ArchiveRoot $archRoot -DoApply $true -RunStamp 'test' -LogPath $recCsv
    $lockFs.Close()

    $zips = @(Get-ChildItem -LiteralPath $archRoot -Recurse -File -Filter '*.zip' -ErrorAction SilentlyContinue)
    T 'A8-zip-created' ($zips.Count -ge 1) "zips=$($zips.Count)"
    $zipEntries = @()
    if ($zips.Count -ge 1) {
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        foreach ($z in $zips) {
            $za = [IO.Compression.ZipFile]::OpenRead($z.FullName)
            $zipEntries += @($za.Entries | ForEach-Object { $_.FullName })
            $za.Dispose()
        }
    }
    T 'A8-old-log-archived-not-deleted' (($zipEntries -join '|') -match 'old\.log') "entries=$($zipEntries -join ',')"
    T 'A8-ancient-25h-archived' (($zipEntries -join '|') -match 'ancient\.log') ''
    T 'A8-run-dir-archived' (($zipEntries -join '|') -match 'trace\.jsonl') ''
    T 'A8-old-gone-from-source' (-not (Test-Path $fOld)) ''
    T 'A8-fresh-9h-kept' (Test-Path $fNew) ''
    T 'A8-deny-active-json-kept' (Test-Path $fDeny) ''
    T 'A8-locked-kept' (Test-Path $fLock) ''
    T 'A8-fresh-not-in-zip' (($zipEntries -join '|') -notmatch 'new\.log') ''

    # ===================== A7: DEGRADED 자동 강등 =====================
    $degLog = Join-Path $sandbox 'log-degraded'
    New-Item -ItemType Directory -Path $degLog -Force | Out-Null
    python -c "import subprocess,sys;subprocess.Popen([getattr(sys,'_base_executable',sys.executable),'-c','import time;time.sleep(900)'])"
    Start-Sleep -Milliseconds 1500
    $degKid = @(Find-PidsByCmd 'time\.sleep\(900\)')[0]
    T 'A7-orphan-spawned' ($null -ne $degKid -and $degKid -gt 0) "pid=$degKid"
    if ($degKid) {
        $testPids += $degKid
        $script:healthCalls = 0
        function Get-HealthStatus([string]$url, [int]$t) {
            $script:healthCalls++
            if ($script:healthCalls -le 1) { return @{ ok = $true; code = 200; err = '' } }
            return @{ ok = $false; code = 0; err = 'simulated-post-fail' }
        }
        $bp = @{
            Apply = $true; OnlyPids = @($degKid); Now = (Get-Date).AddHours(15)
            IdleSampleIntervalSec = 0; GracefulWaitSec = 1; LogDir = $degLog
            HealthUrl = 'http://simulated.local/'; SkipRecords = $true; Quiet = $true
            Root = $troot; ConfigPath = (Join-Path $troot 'configs\stale-proc-reaper.yaml')
        }
        Invoke-Reaper -BoundParams $bp
        T 'A7-degraded-flag-written' (Test-Path (Join-Path $degLog 'DEGRADED')) ''
        T 'A7-exit-12' ($script:ReaperExitCode -eq 12) "code=$script:ReaperExitCode"
        $kidAliveAfterDegradedKill = $null -ne (Get-Process -Id $degKid -ErrorAction SilentlyContinue)
        T 'A7-kill-ran-before-degrade' (-not $kidAliveAfterDegradedKill) 'candidate는 죽고 health 실패로 강등'

        python -c "import subprocess,sys;subprocess.Popen([getattr(sys,'_base_executable',sys.executable),'-c','import time;time.sleep(901)'])"
        Start-Sleep -Milliseconds 1500
        $degKid2 = @(Find-PidsByCmd 'time\.sleep\(901\)')[0]
        $testPids += $degKid2
        $script:ReaperExitCode = 0
        $bp2 = @{
            Apply = $true; OnlyPids = @($degKid2); Now = (Get-Date).AddHours(15)
            IdleSampleIntervalSec = 0; GracefulWaitSec = 1; LogDir = $degLog
            HealthUrl = 'http://simulated.local/'; SkipRecords = $true; Quiet = $true
            Root = $troot; ConfigPath = (Join-Path $troot 'configs\stale-proc-reaper.yaml')
        }
        Invoke-Reaper -BoundParams $bp2
        $kid2Alive = $null -ne (Get-Process -Id $degKid2 -ErrorAction SilentlyContinue)
        T 'A7-degraded-forces-dryrun' $kid2Alive 'flag 있으면 Apply여도 죽이지 않음'
        Remove-Item (Join-Path $degLog 'DEGRADED') -Force
    }

    if (-not $UnitOnly) {
        # ===================== (e)(f): 실제 가짜 트리 DryRun/Apply =====================
        $e2eLog = Join-Path $sandbox 'log-e2e'
        New-Item -ItemType Directory -Path $e2eLog -Force | Out-Null
        python -c "import subprocess,sys;[subprocess.Popen([getattr(sys,'_base_executable',sys.executable),'-c','import time;time.sleep(600)']) for _ in range(3)]"
        python -c "import subprocess,sys;subprocess.Popen([getattr(sys,'_base_executable',sys.executable),'-m','http.server','19391'])"
        python -c "import subprocess,sys;subprocess.Popen([getattr(sys,'_base_executable',sys.executable),'-c','while True: pass'])"
        Start-Sleep -Seconds 2
        $kids = @(Find-PidsByCmd 'time\.sleep\(600\)')
        $httpPid = @(Find-PidsByCmd 'http\.server.*19391')[0]
        $busyPid = @(Find-PidsByCmd 'while True: pass')[0]
        $ctrl = Start-Process python -ArgumentList '-c','"import time;time.sleep(601)"' -PassThru
        $testPids += @($kids) + @($httpPid, $busyPid, $ctrl.Id)
        T 'E2E-spawned' ($kids.Count -ge 3 -and $httpPid -and $busyPid -and $ctrl.Id) "kids=$($kids -join ',') http=$httpPid busy=$busyPid ctrl=$($ctrl.Id)"

        $only = @($kids) + @($httpPid, $busyPid, $ctrl.Id)
        $nowIso = (Get-Date).AddHours(15).ToString('o')
        $psExe = 'powershell.exe'
        $reaperFile = Join-Path $PSScriptRoot 'stale_proc_reaper.ps1'

        & $psExe -NoProfile -ExecutionPolicy Bypass -File $reaperFile -DryRun -Now $nowIso `
            -OnlyPids ($only -join ',') -IdleSampleIntervalSec 2 -LogDir $e2eLog -HealthUrl 'http://127.0.0.1:19391/' -SkipRecords
        $kidsAliveAfterDry = @($kids | Where-Object { $null -ne (Get-Process -Id $_ -ErrorAction SilentlyContinue) })
        T 'e-DryRun-kills-nothing' ($kidsAliveAfterDry.Count -eq $kids.Count) "alive=$($kidsAliveAfterDry.Count)/$($kids.Count)"
        $dryCsv = Get-ChildItem $e2eLog -Filter '*.csv' | Where-Object { $_.Name -notmatch 'protected|records' } | Sort-Object LastWriteTime | Select-Object -Last 1
        $dryRows = @()
        if ($dryCsv) { $dryRows = @(Import-Csv $dryCsv.FullName) }
        T 'e-DryRun-csv-has-candidates' ($dryRows.Count -ge 3) "rows=$($dryRows.Count)"
        T 'e-DryRun-reason-column' (($dryRows | Where-Object { $_.pid -eq "$($kids[0])" }).reason -match 'orphan') "$($dryRows | ConvertTo-Json -Compress)"

        & $psExe -NoProfile -ExecutionPolicy Bypass -File $reaperFile -Apply -Now $nowIso `
            -OnlyPids ($only -join ',') -IdleSampleIntervalSec 2 -GracefulWaitSec 2 -LogDir $e2eLog `
            -HealthUrl 'http://127.0.0.1:19391/' -ExtraProtectedPorts 19391 -SkipRecords
        $applyExit = $LASTEXITCODE
        Start-Sleep -Milliseconds 500
        $kidsAlive = @($kids | Where-Object { $null -ne (Get-Process -Id $_ -ErrorAction SilentlyContinue) })
        T 'f-Apply-kills-orphans' ($kidsAlive.Count -eq 0) "alive=$($kidsAlive -join ',')"
        T 'f-Apply-exit-0' ($applyExit -eq 0) "exit=$applyExit"
        T 'f-protected-listener-survives' ($null -ne $httpPid -and $null -ne (Get-Process -Id $httpPid -ErrorAction SilentlyContinue)) "httpPid=$httpPid"
        T 'f-busy-survives' ($null -ne $busyPid -and $null -ne (Get-Process -Id $busyPid -ErrorAction SilentlyContinue)) "busyPid=$busyPid"
        T 'f-parent-alive-survives' ($null -ne (Get-Process -Id $ctrl.Id -ErrorAction SilentlyContinue)) "ctrl=$($ctrl.Id)"
        T 'f-health-protected-by-listener' ($null -ne (Get-NetTCPConnection -State Listen -LocalPort 19391 -ErrorAction SilentlyContinue)) ''
    }

    Write-Host "== RESULT: pass=$script:pass fail=$script:fail =="
    if ($script:fail -gt 0) { Write-Host "FAILED: $($script:failedNames -join ', ')"; exit 1 }
    exit 0
} catch {
    Write-Host ("TESTERR " + $_.Exception.GetType().Name + " :: " + $_.Exception.Message + " :: at line " + $_.InvocationInfo.ScriptLineNumber + " :: " + $_.InvocationInfo.Line.Trim())
    exit 1
} finally {
    foreach ($tp in $testPids) {
        if ($tp) { try { Stop-Process -Id $tp -Force -ErrorAction Stop } catch {} }
    }
    if (Test-Path $sandbox) { Remove-Item $sandbox -Recurse -Force -ErrorAction SilentlyContinue }
}
