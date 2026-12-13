# scripts/port_reload/tests/post_reload_verify_tests.ps1
# prl-09 D09 lane: PostReloadVerify.ps1 단위 테스트.
# mock Deps + -DryRun + %TEMP% 가짜 트리만 사용. 실서버(18180-18182,11434,443,18790) 무접촉, bat/python 실호출 0.
# 실행: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\port_reload\tests\post_reload_verify_tests.ps1
# exit 0 = 전부 PASS, exit 1 = 1개 이상 FAIL.
$ErrorActionPreference = 'Stop'
$script:Pass = 0
$script:Fail = 0
$script:FailedIds = @()

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$impl = Join-Path $here '..\PostReloadVerify.ps1'
try { . $impl } catch { Write-Host ("DOT-SOURCE FAIL: {0}" -f $_.Exception.Message) }

function T {
    param([string]$Id, [string]$Name, [scriptblock]$Body)
    try {
        & $Body
        $script:Pass++
        Write-Host ("PASS {0} {1}" -f $Id, $Name)
    } catch {
        $script:Fail++
        $script:FailedIds += $Id
        Write-Host ("FAIL {0} {1} :: {2}" -f $Id, $Name, $_.Exception.Message)
    }
}
function Assert-True { param($Cond, [string]$Msg) if (-not $Cond) { throw $Msg } }
function Assert-Null { param($V, [string]$Msg) if ($null -ne $V) { throw ($Msg + " (value=$V)") } }
function Assert-Eq {
    param($A, $B, [string]$Msg)
    if ($A -ne $B) { throw ("{0} (expected={1} actual={2})" -f $Msg, $B, $A) }
}

# ---------- %TEMP% 가짜 트리: src static + served lane + state dir ----------
$tmpRoot = Join-Path $env:TEMP ('prv-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
$srcStatic = Join-Path $tmpRoot 'main\resources\static'
$servedDir = Join-Path $tmpRoot 'build\desktop-meta-display\resources\main\static'
$stateDir = Join-Path $tmpRoot 'var\port-reload'
New-Item -ItemType Directory -Force -Path (Join-Path $srcStatic 'assets'), (Join-Path $servedDir 'assets'), $stateDir | Out-Null
[IO.File]::WriteAllText((Join-Path $srcStatic 'assets\a.js'), 'AAA-src')
[IO.File]::WriteAllText((Join-Path $servedDir 'assets\a.js'), 'AAA-src')
[IO.File]::WriteAllText((Join-Path $srcStatic 'assets\b.js'), 'BBB-src')
[IO.File]::WriteAllText((Join-Path $servedDir 'assets\b.js'), 'BBB-STALE')
[IO.File]::WriteAllText((Join-Path $srcStatic 'assets\c.js'), 'CCC-src')
# c.js 는 served 에 없음(absent 케이스)

$throwDeps = @{
    RunVerifyRag = { param($Root) throw 'RunVerifyRag must not be called' }
    RunSmokeMode = { param($Root, $Mode, $BaseUrl, $OutFile) throw 'RunSmokeMode must not be called' }
}
function OkVerify { return [pscustomobject]@{ exit = 0; tail = 'mock-verify-ok' } }
function OkSmoke { return [pscustomobject]@{ exit = 0; out = 'mock-smoke-ok' } }

try {
    # ---------- 존재/계약 ----------
    T 'T01' 'functions exist after dot-source' {
        Assert-True ($null -ne (Get-Command Invoke-PostReloadVerify -ErrorAction SilentlyContinue)) 'Invoke-PostReloadVerify missing'
        Assert-True ($null -ne (Get-Command Write-ReloadResult -ErrorAction SilentlyContinue)) 'Write-ReloadResult missing'
    }

    # ---------- D1: tier 분기 ----------
    T 'T02' 'tier NONE -> ok + skipped, zero external calls' {
        $r = Invoke-PostReloadVerify -Tier 'NONE' -ServiceIds @('meta-display-spring') -Root $tmpRoot -Deps $throwDeps
        Assert-True $r.ok 'not ok'
        Assert-True $r.skipped 'skipped flag expected'
        Assert-Null $r.verifyExit 'verifyExit should be null'
    }
    T 'T03' 'tier STATIC fresh file -> ok, freshness.ok' {
        $r = Invoke-PostReloadVerify -Tier 'STATIC' -ServiceIds @('g2-display-static') -Paths @('main\resources\static\assets\a.js') -Root $tmpRoot -Deps $throwDeps
        Assert-True $r.ok 'not ok'
        Assert-True ($null -ne $r.freshness) 'freshness missing'
        Assert-True $r.freshness.ok 'freshness not ok'
        Assert-True ($r.freshness.checked -ge 1) 'checked count'
    }
    T 'T04' 'tier STATIC stale/absent -> ok=false + item verdicts' {
        $r = Invoke-PostReloadVerify -Tier 'STATIC' -ServiceIds @('g2-display-static') -Paths @('main\resources\static\assets\b.js', 'main\resources\static\assets\c.js') -Root $tmpRoot -Deps $throwDeps
        Assert-True (-not $r.ok) 'should not be ok'
        Assert-True (-not $r.freshness.ok) 'freshness should not be ok'
        $bad = @($r.freshness.items | Where-Object { -not $_.ok })
        Assert-True ($bad.Count -ge 2) 'expected stale+absent items'
    }
    T 'T05' 'tier STATIC served lane unresolved -> not ok, reason recorded' {
        $emptyRoot = Join-Path $tmpRoot 'empty-root'
        New-Item -ItemType Directory -Force -Path $emptyRoot | Out-Null
        $r = Invoke-PostReloadVerify -Tier 'STATIC' -Paths @('main\resources\static\assets\a.js') -Root $emptyRoot -Deps $throwDeps
        Assert-True (-not $r.ok) 'should not be ok'
        Assert-True ($r.freshness.reason -match 'unresolved|lane') 'expected lane-unresolved reason'
    }
    T 'T06' 'tier UNKNOWN -> read-only freshness check (same as STATIC)' {
        $r = Invoke-PostReloadVerify -Tier 'UNKNOWN' -Paths @('main\resources\static\assets\a.js') -Root $tmpRoot -Deps $throwDeps
        Assert-True $r.ok 'not ok'
        Assert-True $r.freshness.ok 'freshness not ok'
        Assert-True (($r.evidence -join ' ') -match 'UNKNOWN') 'evidence should note unknown tier'
    }

    # ---------- D1: SPRING verify exit 매핑 ----------
    T 'T07' 'tier SPRING verify=0 + smoke ok -> ok, verifyExit=0' {
        $deps = @{ RunVerifyRag = { param($Root) OkVerify }; RunSmokeMode = { param($Root, $Mode, $BaseUrl, $OutFile) OkSmoke } }
        $r = Invoke-PostReloadVerify -Tier 'SPRING' -ServiceIds @('meta-display-spring') -Root $tmpRoot -Deps $deps
        Assert-True $r.ok 'not ok'
        Assert-Eq $r.verifyExit 0 'verifyExit'
        Assert-Eq $r.smoke.get.exit 0 'smoke.get exit'
        Assert-Eq $r.smoke.display.exit 0 'smoke.display exit'
        Assert-True $r.smoke.ok 'smoke.ok'
    }
    T 'T08' 'tier SPRING verify=3 (not-running) -> ok=false, smoke still ran' {
        $deps = @{ RunVerifyRag = { param($Root) [pscustomobject]@{ exit = 3; tail = 'not-running' } }; RunSmokeMode = { param($Root, $Mode, $BaseUrl, $OutFile) OkSmoke } }
        $r = Invoke-PostReloadVerify -Tier 'SPRING' -ServiceIds @('meta-display-spring') -Root $tmpRoot -Deps $deps
        Assert-True (-not $r.ok) 'should not be ok'
        Assert-Eq $r.verifyExit 3 'verifyExit'
        Assert-True ($null -ne $r.smoke.get) 'smoke should still run for evidence'
    }
    T 'T09' 'tier SPRING verify=6 (checks-failed) -> ok=false' {
        $deps = @{ RunVerifyRag = { param($Root) [pscustomobject]@{ exit = 6; tail = 'checks-failed' } }; RunSmokeMode = { param($Root, $Mode, $BaseUrl, $OutFile) OkSmoke } }
        $r = Invoke-PostReloadVerify -Tier 'SPRING' -ServiceIds @('meta-display-spring') -Root $tmpRoot -Deps $deps
        Assert-True (-not $r.ok) 'should not be ok'
        Assert-Eq $r.verifyExit 6 'verifyExit'
    }
    T 'T10' 'tier SPRING verify=1 (tool error) -> ok=false' {
        $deps = @{ RunVerifyRag = { param($Root) [pscustomobject]@{ exit = 1; tail = 'tool-error' } }; RunSmokeMode = { param($Root, $Mode, $BaseUrl, $OutFile) OkSmoke } }
        $r = Invoke-PostReloadVerify -Tier 'SPRING' -ServiceIds @('meta-display-spring') -Root $tmpRoot -Deps $deps
        Assert-True (-not $r.ok) 'should not be ok'
        Assert-Eq $r.verifyExit 1 'verifyExit'
    }
    T 'T11' 'tier SPRING verify=0 but smoke.get fails -> ok=false, smoke.ok=false' {
        $deps = @{
            RunVerifyRag = { param($Root) OkVerify }
            RunSmokeMode = { param($Root, $Mode, $BaseUrl, $OutFile)
                if ($Mode -eq 'get') { [pscustomobject]@{ exit = 2; out = 'get-fail' } } else { OkSmoke } }
        }
        $r = Invoke-PostReloadVerify -Tier 'SPRING' -ServiceIds @('meta-display-spring') -Root $tmpRoot -Deps $deps
        Assert-True (-not $r.ok) 'should not be ok'
        Assert-Eq $r.smoke.get.exit 2 'smoke.get exit'
        Assert-True (-not $r.smoke.ok) 'smoke.ok should be false'
    }

    # ---------- D1: -DryRun ----------
    T 'T12' 'DryRun SPRING -> plan only, zero external calls, ok' {
        $r = Invoke-PostReloadVerify -Tier 'SPRING' -ServiceIds @('meta-display-spring') -Root $tmpRoot -Deps $throwDeps -DryRun
        Assert-True $r.ok 'not ok'
        Assert-Null $r.verifyExit 'verifyExit null on dry-run'
        Assert-True (($r.evidence -join ' ') -match 'dry') 'evidence should note dry-run'
    }
    T 'T12b' 'tier SPRING spring-dev only -> calls RunDevVerify (18190) and never RunVerifyRag (18180)' {
        $devCalled = 0
        $deps = @{
            RunVerifyRag = $throwDeps.RunVerifyRag
            RunSmokeMode = $throwDeps.RunSmokeMode
            RunDevVerify = { $script:devVerifyHits = 1; [pscustomobject]@{ exit = 0; tail = 'http://127.0.0.1:18190/chat=>200 | http://127.0.0.1:18191/actuator/health=>200' } }
        }
        $script:devVerifyHits = 0
        $r = Invoke-PostReloadVerify -Tier 'SPRING' -ServiceIds @('spring-dev') -Root $tmpRoot -Deps $deps
        Assert-True $r.ok "not ok: $($r.reason)"
        Assert-Eq $script:devVerifyHits 1 'RunDevVerify called once'
        Assert-Eq $r.verifyExit 0 'verifyExit'
        Assert-True (($r.evidence -join ' ') -match '18190') 'evidence names dev 18190'
    }

    # ---------- D2: Write-ReloadResult ----------
    T 'T13' 'Write-ReloadResult writes schema v1 json + history line' {
        $res = Invoke-PostReloadVerify -Tier 'NONE' -ServiceIds @('s1') -Root $tmpRoot -Deps $throwDeps
        $w = Write-ReloadResult -Result $res -Owner 'prl-09-test' -Tier 'NONE' -ServiceIds @('s1') -StateDir $stateDir
        Assert-True $w.ok 'write not ok'
        $last = Join-Path $stateDir 'last-result.json'
        Assert-True (Test-Path -LiteralPath $last) 'last-result.json missing'
        $doc = Get-Content -LiteralPath $last -Raw -Encoding UTF8 | ConvertFrom-Json
        Assert-Eq $doc.schema 'awx.port-reload-result.v1' 'schema'
        foreach ($k in @('at', 'owner', 'tier', 'serviceIds', 'lanes', 'verifyExit', 'smoke', 'ok', 'evidence')) {
            Assert-True ($null -ne $doc.PSObject.Properties[$k]) "missing key $k"
        }
        Assert-Eq $doc.owner 'prl-09-test' 'owner'
        Assert-Eq $doc.tier 'NONE' 'tier'
        Assert-True ($doc.at -match '\+09:00') 'at should be KST ISO'
        $hist = Join-Path $stateDir 'history.jsonl'
        Assert-True (Test-Path -LiteralPath $hist) 'history.jsonl missing'
        $lines = @(Get-Content -LiteralPath $hist -Encoding UTF8 | Where-Object { $_.Trim() })
        Assert-Eq $lines.Count 1 'history line count'
        $h = $lines[0] | ConvertFrom-Json
        Assert-Eq $h.schema 'awx.port-reload-result.v1' 'history schema'
    }
    T 'T14' 'second write overwrites last-result and appends history (atomic)' {
        $res = [pscustomobject]@{ ok = $true; verifyExit = 0; smoke = @{ ok = $true }; freshness = $null; evidence = @('e2') }
        $w = Write-ReloadResult -Result $res -Owner 'prl-09-test' -Tier 'SPRING' -ServiceIds @('meta-display-spring') -StateDir $stateDir
        Assert-True $w.ok 'write not ok'
        $doc = Get-Content -LiteralPath (Join-Path $stateDir 'last-result.json') -Raw -Encoding UTF8 | ConvertFrom-Json
        Assert-Eq $doc.tier 'SPRING' 'last-result should be newest'
        Assert-Eq $doc.verifyExit 0 'verifyExit'
        $lines = @(Get-Content -LiteralPath (Join-Path $stateDir 'history.jsonl') -Encoding UTF8 | Where-Object { $_.Trim() })
        Assert-Eq $lines.Count 2 'history should have 2 lines'
        foreach ($ln in $lines) { [void]($ln | ConvertFrom-Json) }
    }
    T 'T15' 'secret/token/cookie named fields are filtered from written json' {
        $res = [pscustomobject]@{
            ok = $true; verifyExit = 0; evidence = @('e')
            token = 'abc'; apiKey = 'k'; nested = [pscustomobject]@{ cookie = 'c'; keep = 'v' }
            list = @([pscustomobject]@{ password = 'p'; keep2 = 'v2' })
        }
        $w = Write-ReloadResult -Result $res -Owner 'prl-09-test' -Tier 'NONE' -StateDir $stateDir
        Assert-True $w.ok 'write not ok'
        $raw = Get-Content -LiteralPath (Join-Path $stateDir 'last-result.json') -Raw -Encoding UTF8
        Assert-True ($raw -notmatch '"token"') 'token field leaked'
        Assert-True ($raw -notmatch '"apiKey"') 'apiKey field leaked'
        Assert-True ($raw -notmatch '"cookie"') 'cookie field leaked'
        Assert-True ($raw -notmatch '"password"') 'password field leaked'
        Assert-True ($raw -match '"keep"') 'harmless field dropped wrongly'
    }
    T 'T16' 'concurrent writers: last-result parses, every history line valid' {
        $concDir = Join-Path $tmpRoot 'var\port-reload-conc'
        New-Item -ItemType Directory -Force -Path $concDir | Out-Null
        $worker = Join-Path $tmpRoot 'conc-worker.ps1'
        @'
param([string]$Impl, [string]$Sd, [int]$N)
. $Impl
$r = [pscustomobject]@{ ok = $true; verifyExit = 0; smoke = @{ ok = $true }; evidence = @("writer-$N") }
$w = Write-ReloadResult -Result $r -Owner ("w{0}" -f $N) -Tier 'NONE' -StateDir $Sd
if ($w.ok) { exit 0 } else { exit 1 }
'@ | Set-Content -LiteralPath $worker -Encoding UTF8
        $procs = @()
        for ($i = 1; $i -le 4; $i++) {
            $procs += Start-Process -FilePath 'powershell.exe' -PassThru -WindowStyle Hidden `
                -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $worker, $impl, $concDir, $i)
        }
        foreach ($p in $procs) { [void]$p.WaitForExit(60000) }
        foreach ($p in $procs) { Assert-Eq $p.ExitCode 0 'writer exit code' }
        $doc = Get-Content -LiteralPath (Join-Path $concDir 'last-result.json') -Raw -Encoding UTF8 | ConvertFrom-Json
        Assert-Eq $doc.schema 'awx.port-reload-result.v1' 'last-result should parse after concurrent writes'
        $lines = @(Get-Content -LiteralPath (Join-Path $concDir 'history.jsonl') -Encoding UTF8 | Where-Object { $_.Trim() })
        Assert-Eq $lines.Count 4 'every writer should append exactly one history line'
        foreach ($ln in $lines) {
            $h = $ln | ConvertFrom-Json
            Assert-Eq $h.schema 'awx.port-reload-result.v1' 'history line parse'
        }
    }
    T 'T17' 'tier STATIC inspects boot-*.jar BOOT-INF/classes/static when run/g2-runtime pointer exists' {
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $jarRoot = Join-Path $tmpRoot 'jar-only-root'
        $jarSrc = Join-Path $jarRoot 'main\resources\static\assets'
        $relMain = Join-Path $jarRoot 'run\g2-runtime\releases\boot-main1'
        $relDev = Join-Path $jarRoot 'run\g2-runtime\releases\boot-dev1'
        New-Item -ItemType Directory -Force -Path $jarSrc, $relMain, $relDev | Out-Null
        [IO.File]::WriteAllText((Join-Path $jarSrc 'fresh.js'), 'FRESH-SRC')

        $stageMain = Join-Path $tmpRoot 'stage-main'
        $stageDev = Join-Path $tmpRoot 'stage-dev'
        New-Item -ItemType Directory -Force -Path (Join-Path $stageMain 'BOOT-INF\classes\static\assets'), (Join-Path $stageDev 'BOOT-INF\classes\static\assets') | Out-Null
        [IO.File]::WriteAllText((Join-Path $stageMain 'BOOT-INF\classes\static\assets\fresh.js'), 'FRESH-SRC')
        [IO.File]::WriteAllText((Join-Path $stageDev 'BOOT-INF\classes\static\assets\fresh.js'), 'STALE-DEV')
        [System.IO.Compression.ZipFile]::CreateFromDirectory($stageMain, (Join-Path $relMain 'app.jar'))
        [System.IO.Compression.ZipFile]::CreateFromDirectory($stageDev, (Join-Path $relDev 'app.jar'))

        @{ release = 'run\g2-runtime\releases\boot-main1'; releaseId = 'boot-main1' } | ConvertTo-Json | Set-Content (Join-Path $jarRoot 'run\g2-runtime\current.json') -Encoding UTF8
        @{ release = 'run\g2-runtime\releases\boot-dev1'; releaseId = 'boot-dev1' } | ConvertTo-Json | Set-Content (Join-Path $jarRoot 'run\g2-runtime\dev.json') -Encoding UTF8

        $rMain = Invoke-PostReloadVerify -Tier 'STATIC' -ServiceIds @('meta-display-spring') -Paths @('main\resources\static\assets\fresh.js') -Root $jarRoot -Deps $throwDeps
        Assert-True $rMain.ok "main boot-jar should be fresh: $($rMain.reason)"
        Assert-True ($rMain.freshness.lanes -contains 'runtime-main-bootjar') 'main boot-jar lane expected'
        Assert-True ($rMain.freshness.lanes -notcontains 'runtime-dev-bootjar') 'dev boot-jar lane should not mix into main check'

        $rG2Static = Invoke-PostReloadVerify -Tier 'STATIC' -ServiceIds @('g2-display-static') -Paths @('main\resources\static\assets\fresh.js') -Root $jarRoot -Deps $throwDeps
        Assert-True $rG2Static.ok "g2-display-static main boot-jar should stay isolated from stale dev: $($rG2Static.reason)"
        Assert-True ($rG2Static.freshness.lanes -contains 'runtime-main-bootjar') 'g2-display-static must check main boot-jar'
        Assert-True ($rG2Static.freshness.lanes -notcontains 'runtime-dev-bootjar') 'g2-display-static must not check dev boot-jar'

        $rDev = Invoke-PostReloadVerify -Tier 'STATIC' -ServiceIds @('spring-dev') -Paths @('main\resources\static\assets\fresh.js') -Root $jarRoot -Deps $throwDeps
        Assert-True (-not $rDev.ok) 'stale dev boot-jar must fail freshness'
        Assert-True ($rDev.freshness.lanes -contains 'runtime-dev-bootjar') 'dev boot-jar lane expected'
    }
} finally {
    try { Remove-Item -LiteralPath $tmpRoot -Recurse -Force -ErrorAction SilentlyContinue } catch {}
}

Write-Host ("RESULT: pass={0} fail={1} ids={2}" -f $script:Pass, $script:Fail, ($script:FailedIds -join ','))
if ($script:Fail -eq 0 -and $script:Pass -ge 12) { exit 0 } else { exit 1 }
