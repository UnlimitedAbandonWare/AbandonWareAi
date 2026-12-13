# scripts/port_reload/PostReloadVerify.ps1
# prl-09 D09 lane: post-reload verify/smoke + 결과 json 기록 (PORT-AWARE-RELOAD-CONTRACT §3).
# 재시작 이후 검증만 담당: 재사용 = Verify-RAG.bat(headless AWX_RAG_JSON=1, exit 0/3/6/1)
# + devin-post-reload-smoke-20261019 smoke.py --mode get|display(chat send 없음,
# reload_and_smoke.ps1 -SkipChatSend 와 동일 의미) + served-vs-source sha 비교
# (dev_reload_watch.ps1 Resolve-DevServedStaticDir/Sync-DevStaticToServedLane 와 동일 의미).
# 계약: 모든 함수는 pscustomobject 반환, 예외 대신 ok/reason 필드. 외부 호출(bat/python)은
# -Deps scriptblock 주입으로 mock 가능. 실서버 재시작은 이 파일 범위 밖(호출 안 함).
# PowerShell 5.1, dot-source 전용.

$script:PRVRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$script:PRVStateDir = Join-Path $script:PRVRoot 'var\port-reload'
$script:PRVSmokeKit = 'data\agent-handoff\devin-post-reload-smoke-20261019\smoke.py'
$script:PRVBaseUrl = 'http://127.0.0.1:18180'
$script:PRVServedLanes = @('desktop-meta-display', 'desktop-meta-display-wear', 'desktop-rag-launcher')
# 비밀/토큰/쿠키 계열 속성명 필터(Write-ReloadResult 기록 스키마에 절대 포함 금지).
$script:PRVForbiddenFieldRx = '(?i)(secret|token|cookie|passw|authorization|api[-_]?key|credential|private[-_]?key|session[-_]?id)'

function script:Get-PRVProp($obj, [string]$name) {
    if ($null -eq $obj) { return $null }
    if ($obj -is [System.Collections.IDictionary]) {
        if ($obj.Contains($name)) { return $obj[$name] }
        return $null
    }
    $p = $obj.PSObject.Properties[$name]
    if ($null -ne $p) { return $p.Value }
    return $null
}

# --- 기본 외부 호출 구현(실행 전용). 테스트는 -Deps 로 전부 mock 한다. ---
function script:PRV-RunVerifyRagRaw([string]$Root) {
    # Verify-RAG.bat headless: AWX_RAG_JSON=1 -> -JsonStdout, pause 생략.
    # 종료코드 0=verified, 3=not-running, 6=checks-failed, 1=tool error (bat 하단 [RESULT]).
    $bat = Join-Path $Root 'Verify-RAG.bat'
    if (-not (Test-Path -LiteralPath $bat)) { return [pscustomobject]@{ exit = 99; tail = "missing:$bat" } }
    $env:AWX_RAG_JSON = '1'; $env:AWX_RAG_NO_PAUSE = '1'
    $out = & cmd.exe /c "call `"$bat`"" 2>&1 | Out-String
    $code = $LASTEXITCODE
    $tail = (($out -split "`r?`n") | Select-Object -Last 12) -join ' | '
    [pscustomobject]@{ exit = [int]$code; tail = $tail }
}
function script:PRV-GetExpectV([string]$Root) {
    # chat-ui.html 의 chat.js?v=<build tag> (Demo1-Reload.ps1 smoke 단계와 동일 의미).
    try {
        $m = [regex]::Match((Get-Content (Join-Path $Root 'main\resources\templates\chat-ui.html') -Raw -Encoding UTF8), 'chat\.js\?v=([A-Za-z0-9._-]+)')
        if ($m.Success) { return $m.Groups[1].Value }
    } catch { }
    return ''
}
function script:PRV-RunSmokeModeRaw([string]$Root, [string]$Mode, [string]$BaseUrl, [string]$OutFile) {
    # smoke.py --mode get|display 만 사용(send 없음). 키트/파이썬 부재는 실패가 아니라
    # exit 20/21 + 사유로 보고한다(outbound 호출 자체를 만들지 않음).
    $kit = Join-Path $Root $script:PRVSmokeKit
    if (-not (Test-Path -LiteralPath $kit)) { return [pscustomobject]@{ exit = 20; out = "smoke-kit-missing:$kit" } }
    $py = Get-Command python -ErrorAction SilentlyContinue
    if (-not $py) { return [pscustomobject]@{ exit = 21; out = 'python-missing' } }
    $a = @('-B', $kit, '--mode', $Mode, '--base', $BaseUrl, '--root', $Root, '--out', $OutFile)
    if ($Mode -eq 'get') {
        $v = script:PRV-GetExpectV $Root
        if (-not [string]::IsNullOrEmpty($v)) { $a += @('--expect-v', $v) }
    }
    $o = & $py.Source @a 2>&1 | Out-String
    $code = $LASTEXITCODE
    $tail = (($o -split "`r?`n") | Select-Object -Last 10) -join ' | '
    [pscustomobject]@{ exit = [int]$code; out = $tail }
}
function script:PRV-Sha12([string]$Path) {
    return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.Substring(0, 12)
}
function script:PRV-ZipEntrySha12([string]$JarPath, [string]$EntryPath) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [System.IO.Compression.ZipFile]::OpenRead($JarPath)
    try {
        $norm = $EntryPath -replace '\\', '/'
        $entry = $zip.GetEntry($norm)
        if ($null -eq $entry) {
            $entry = $zip.GetEntry(($norm -replace '/', '\'))
        }
        if ($null -eq $entry) {
            $entry = $zip.Entries | Where-Object { ($_.FullName -replace '\\', '/') -eq $norm } | Select-Object -First 1
        }
        if ($null -eq $entry) { return $null }
        $sha = [System.Security.Cryptography.SHA256]::Create()
        $stream = $entry.Open()
        try {
            $bytes = $sha.ComputeHash($stream)
            return ([BitConverter]::ToString($bytes) -replace '-', '').Substring(0, 12)
        } finally {
            $stream.Dispose()
            $sha.Dispose()
        }
    } finally {
        $zip.Dispose()
    }
}
function script:Resolve-PRVBootJarFromPointer([string]$Root, [string]$PointerRelPath) {
    $ptrPath = Join-Path $Root $PointerRelPath
    if (-not (Test-Path -LiteralPath $ptrPath -PathType Leaf)) { return $null }
    try {
        $doc = Get-Content -LiteralPath $ptrPath -Raw -Encoding UTF8 | ConvertFrom-Json
    } catch {
        return $null
    }
    $relDir = [string](script:Get-PRVProp $doc 'release')
    if (-not [string]::IsNullOrWhiteSpace($relDir)) {
        $cand = if ([IO.Path]::IsPathRooted($relDir)) { Join-Path $relDir 'app.jar' } else { Join-Path (Join-Path $Root $relDir) 'app.jar' }
        if (Test-Path -LiteralPath $cand -PathType Leaf) { return $cand }
    }
    $rid = [string](script:Get-PRVProp $doc 'releaseId')
    if (-not [string]::IsNullOrWhiteSpace($rid)) {
        $cand = Join-Path $Root ("run\g2-runtime\releases\{0}\app.jar" -f $rid)
        if (Test-Path -LiteralPath $cand -PathType Leaf) { return $cand }
    }
    return $null
}
function script:Resolve-PRVServedLanes([string]$Root, [string[]]$ServiceIds = @()) {
    # Inspect build\<lane>\resources\main\static AND active run\g2-runtime\{current,dev}.json boot-*.jar releases.
    $found = @()
    foreach ($lane in $script:PRVServedLanes) {
        $d = Join-Path $Root ('build\{0}\resources\main\static' -f $lane)
        if (Test-Path -LiteralPath $d -PathType Container) { $found += [pscustomobject]@{ lane = $lane; kind = 'dir'; dir = $d; jar = $null } }
    }
    $svcList = @($ServiceIds | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
    $hasMain = ($svcList -contains 'meta-display-spring') -or ($svcList -contains 'g2-display-static') -or ($svcList.Count -eq 0)
    $hasDev = ($svcList -contains 'spring-dev') -or ($svcList.Count -eq 0)
    if ($hasMain) {
        $mainJar = script:Resolve-PRVBootJarFromPointer $Root 'run\g2-runtime\current.json'
        if (-not [string]::IsNullOrWhiteSpace($mainJar)) {
            $found += [pscustomobject]@{ lane = 'runtime-main-bootjar'; kind = 'boot-jar'; dir = $null; jar = $mainJar }
        }
    }
    if ($hasDev) {
        $devJar = script:Resolve-PRVBootJarFromPointer $Root 'run\g2-runtime\dev.json'
        if (-not [string]::IsNullOrWhiteSpace($devJar)) {
            $found += [pscustomobject]@{ lane = 'runtime-dev-bootjar'; kind = 'boot-jar'; dir = $null; jar = $devJar }
        }
    }
    return $found
}

function Get-PostReloadFreshness {
    # served-vs-source sha12 비교. -Paths 는 main\resources\static 아래 상대/절대 경로.
    # 반환 @{ok;lanes=@();checked;items=@();reason} — lane 없음/미스매치/absent 모두 ok=false.
    param(
        [string[]]$Paths = @(),
        [string]$Root = $script:PRVRoot,
        [string[]]$ServiceIds = @()
    )
    $srcStatic = [IO.Path]::GetFullPath((Join-Path $Root 'main\resources\static'))
    $lanes = @(script:Resolve-PRVServedLanes $Root $ServiceIds)
    $items = @()
    if ($lanes.Count -eq 0) {
        return [pscustomobject]@{ ok = $false; lanes = @(); checked = 0; items = @(); reason = 'served-lane-unresolved' }
    }
    if (@($Paths).Count -eq 0) {
        return [pscustomobject]@{ ok = $true; lanes = @($lanes | ForEach-Object { $_.lane }); checked = 0; items = @(); reason = 'no-paths' }
    }
    $checked = 0
    foreach ($p in @($Paths)) {
        $full = $p
        if (-not [IO.Path]::IsPathRooted($full)) { $full = Join-Path $Root $full }
        try { $full = [IO.Path]::GetFullPath($full) } catch { continue }
        if (-not $full.StartsWith($srcStatic, [StringComparison]::OrdinalIgnoreCase)) {
            $items += [pscustomobject]@{ path = $p; ok = $false; verdict = 'outside-static' }
            continue
        }
        if (-not (Test-Path -LiteralPath $full -PathType Leaf)) {
            $items += [pscustomobject]@{ path = $p; ok = $false; verdict = 'source-absent' }
            continue
        }
        $rel = $full.Substring($srcStatic.Length).TrimStart('\', '/')
        $srcSha = script:PRV-Sha12 $full
        $allMatch = $true
        $per = @()
        foreach ($l in $lanes) {
            if ($l.kind -eq 'boot-jar') {
                $entryPath = ('BOOT-INF/classes/static/' + ($rel -replace '\\', '/'))
                $dstSha = script:PRV-ZipEntrySha12 $l.jar $entryPath
                if ($null -ne $dstSha) {
                    $m = ($dstSha -eq $srcSha)
                    if (-not $m) { $allMatch = $false }
                    $per += [pscustomobject]@{ lane = $l.lane; ok = $m; verdict = $(if ($m) { 'match' } else { 'stale' }); srcSha = $srcSha; dstSha = $dstSha }
                } else {
                    $allMatch = $false
                    $per += [pscustomobject]@{ lane = $l.lane; ok = $false; verdict = 'absent'; srcSha = $srcSha; dstSha = $null }
                }
            } else {
                $dest = Join-Path $l.dir $rel
                if (Test-Path -LiteralPath $dest -PathType Leaf) {
                    $dstSha = script:PRV-Sha12 $dest
                    $m = ($dstSha -eq $srcSha)
                    if (-not $m) { $allMatch = $false }
                    $per += [pscustomobject]@{ lane = $l.lane; ok = $m; verdict = $(if ($m) { 'match' } else { 'stale' }); srcSha = $srcSha; dstSha = $dstSha }
                } else {
                    $allMatch = $false
                    $per += [pscustomobject]@{ lane = $l.lane; ok = $false; verdict = 'absent'; srcSha = $srcSha; dstSha = $null }
                }
            }
        }
        $checked++
        $items += [pscustomobject]@{ path = $rel; ok = $allMatch; verdict = $(if ($allMatch) { 'match' } else { 'mismatch' }); lanes = $per }
    }
    $bad = @($items | Where-Object { -not $_.ok })
    return [pscustomobject]@{
        ok = ($bad.Count -eq 0)
        lanes = @($lanes | ForEach-Object { $_.lane })
        checked = $checked
        items = $items
        reason = $(if ($bad.Count -eq 0) { 'match' } else { 'mismatch:' + (($bad | ForEach-Object { $_.path }) -join ',') })
    }
}

function script:PRV-RunDevVerifyRaw([string]$DevBaseUrl = 'http://127.0.0.1:18190', [string]$DevMgmtUrl = 'http://127.0.0.1:18191') {
    $checks = @("$DevBaseUrl/chat", "$DevMgmtUrl/actuator/health")
    $details = @()
    foreach ($u in $checks) {
        try {
            $req = [System.Net.HttpWebRequest]::Create($u)
            $req.Proxy = $null; $req.Method = 'GET'; $req.Timeout = 5000; $req.ReadWriteTimeout = 5000
            $resp = $req.GetResponse()
            $code = [int]$resp.StatusCode
            $resp.Close()
            $details += ("{0}=>{1}" -f $u, $code)
            if ($code -ne 200) { return [pscustomobject]@{ exit = 6; tail = ($details -join ' | ') } }
        } catch {
            $details += ("{0}=>ERR:{1}" -f $u, $_.Exception.Message)
            return [pscustomobject]@{ exit = 3; tail = ($details -join ' | ') }
        }
    }
    return [pscustomobject]@{ exit = 0; tail = ($details -join ' | ') }
}

function script:New-PRVDeps {
    return @{
        RunVerifyRag = { param($Root) script:PRV-RunVerifyRagRaw $Root }
        RunDevVerify = { script:PRV-RunDevVerifyRaw }
        RunSmokeMode = { param($Root, $Mode, $BaseUrl, $OutFile) script:PRV-RunSmokeModeRaw $Root $Mode $BaseUrl $OutFile }
    }
}

function Invoke-PostReloadVerify {
    # 계약 §3: -> @{ok;verifyExit;smoke;freshness;evidence=@()} (+ tier/serviceIds/skipped/reason).
    # NONE -> 아무것도 안 함(ok, skipped). STATIC/UNKNOWN -> served-vs-source sha 확인만
    # (재시작·Verify-RAG 생략). SPRING -> Verify-RAG.bat + smoke get/display.
    # -DryRun 은 계획만: bat/python 외부 호출 0, 읽기 전용 sha 비교는 허용(D06 과 같은 규칙).
    param(
        [Parameter(Mandatory = $true)][ValidateSet('NONE', 'STATIC', 'SPRING', 'UNKNOWN')][string]$Tier,
        [string[]]$ServiceIds = @(),
        [string[]]$Paths = @(),
        [switch]$DryRun,
        [hashtable]$Deps,
        [string]$Root,
        [string]$Owner = 'port-aware-reload',
        [string]$BaseUrl = $script:PRVBaseUrl,
        [string]$RunDir = ''
    )
    if (-not $Root) { $Root = $script:PRVRoot }
    if (-not $RunDir) { $RunDir = Join-Path (Join-Path $Root 'var\port-reload') 'smoke' }
    $D = script:New-PRVDeps
    if ($null -ne $Deps) { foreach ($k in $Deps.Keys) { $D[$k] = $Deps[$k] } }
    $ev = New-Object System.Collections.ArrayList
    [void]$ev.Add(("tier={0} serviceIds={1} dryRun={2} owner={3}" -f $Tier, ($ServiceIds -join ','), [bool]$DryRun, $Owner))

    $verifyExit = $null
    $smoke = $null
    $freshness = $null
    $ok = $true
    $skipped = $false
    $reason = 'ok'

    if ($Tier -eq 'NONE') {
        $skipped = $true
        [void]$ev.Add('tier NONE: nothing to verify (no restart, no external call)')
    } elseif ($Tier -eq 'STATIC' -or $Tier -eq 'UNKNOWN') {
        if ($Tier -eq 'UNKNOWN') { [void]$ev.Add('tier UNKNOWN: conservative read-only served-asset check (same as STATIC)') }
        $freshness = Get-PostReloadFreshness -Paths $Paths -Root $Root -ServiceIds $ServiceIds
        $ok = [bool](script:Get-PRVProp $freshness 'ok')
        $reason = [string](script:Get-PRVProp $freshness 'reason')
        [void]$ev.Add(("freshness ok={0} checked={1} lanes={2} reason={3}" -f $ok, [int](script:Get-PRVProp $freshness 'checked'), ((@($freshness.lanes)) -join ','), $reason))
    } else {
        $isDevOnly = ((@($ServiceIds) -contains 'spring-dev') -and (@($ServiceIds) -notcontains 'meta-display-spring'))
        if ($isDevOnly) {
            if ($DryRun) {
                [void]$ev.Add('dry-run plan: dev health http://127.0.0.1:18190/chat & http://127.0.0.1:18191/actuator/health -> expect 200 (18180 untouched)')
            } else {
                $dvFn = if ($D.ContainsKey('RunDevVerify')) { $D.RunDevVerify } else { { script:PRV-RunDevVerifyRaw } }
                $dv = & $dvFn
                $verifyExit = [int](script:Get-PRVProp $dv 'exit')
                [void]$ev.Add(("dev-18190-verify exit={0} tail={1}" -f $verifyExit, [string](script:Get-PRVProp $dv 'tail')))
                $smoke = [pscustomobject]@{ ok = ($verifyExit -eq 0); dev = $dv }
                if ($verifyExit -ne 0) {
                    $ok = $false
                    $reason = ("devVerifyExit={0}" -f $verifyExit)
                }
            }
        } else {
            # SPRING (main / meta-display-spring): Verify-RAG.bat -> smoke get/display (chat send 없음).
            if ($DryRun) {
                [void]$ev.Add('dry-run plan: cmd /c Verify-RAG.bat (env AWX_RAG_JSON=1 AWX_RAG_NO_PAUSE=1) -> expect exit 0')
                [void]$ev.Add(("dry-run plan: python -B {0} --mode get --base {1} [--expect-v from templates\chat-ui.html] ; --mode display ; chat send 생략" -f $script:PRVSmokeKit, $BaseUrl))
            } else {
                $vr = & $D.RunVerifyRag -Root $Root
                $verifyExit = [int](script:Get-PRVProp $vr 'exit')
                [void]$ev.Add(("Verify-RAG.bat exit={0} tail={1}" -f $verifyExit, [string](script:Get-PRVProp $vr 'tail')))
                New-Item -ItemType Directory -Force -Path $RunDir | Out-Null
                $smokeMap = [ordered]@{}
                $smokeOk = $true
                foreach ($mode in @('get', 'display')) {
                    $outFile = Join-Path $RunDir ("smoke-{0}.json" -f $mode)
                    $sr = & $D.RunSmokeMode -Root $Root -Mode $mode -BaseUrl $BaseUrl -OutFile $outFile
                    $scode = [int](script:Get-PRVProp $sr 'exit')
                    $smokeMap[$mode] = [pscustomobject]@{ exit = $scode; out = (Join-Path $RunDir ("smoke-{0}.json" -f $mode)); tail = [string](script:Get-PRVProp $sr 'out') }
                    [void]$ev.Add(("smoke.{0} exit={1} tail={2}" -f $mode, $scode, [string](script:Get-PRVProp $sr 'out')))
                    if ($scode -ne 0) { $smokeOk = $false }
                }
                $smoke = [pscustomobject]@{ ok = $smokeOk; get = $smokeMap['get']; display = $smokeMap['display'] }
                if ($verifyExit -ne 0 -or -not $smokeOk) {
                    $ok = $false
                    $reason = ("verifyExit={0} smokeOk={1}" -f $verifyExit, $smokeOk)
                }
            }
        }
    }
    if ($DryRun) { [void]$ev.Add('dry-run: mutating/external calls skipped (plan only)') }

    return [pscustomobject]@{
        ok = $ok
        skipped = $skipped
        reason = $reason
        tier = $Tier
        serviceIds = @($ServiceIds)
        dryRun = [bool]$DryRun
        verifyExit = $verifyExit
        smoke = $smoke
        freshness = $freshness
        evidence = @($ev.ToArray())
    }
}

function script:ConvertTo-PRVFiltered($v) {
    # 기록 직전 비밀/토큰/쿠키 계열 속성명을 재귀적으로 제거한다(키 이름 기준).
    if ($null -eq $v) { return $null }
    if ($v -is [string] -or $v.GetType().IsPrimitive -or $v -is [decimal] -or $v -is [datetime] -or $v -is [timespan] -or $v -is [guid] -or $v -is [enum]) { return $v }
    if ($v -is [System.Collections.IDictionary]) {
        $h = [ordered]@{}
        foreach ($k in $v.Keys) {
            if ([string]$k -match $script:PRVForbiddenFieldRx) { continue }
            $h[$k] = script:ConvertTo-PRVFiltered $v[$k]
        }
        return $h
    }
    if ($v -is [System.Collections.IEnumerable]) {
        $arr = @()
        foreach ($i in $v) { $arr += script:ConvertTo-PRVFiltered $i }
        return $arr
    }
    $o = [ordered]@{}
    foreach ($p in $v.PSObject.Properties) {
        if ($p.Name -match $script:PRVForbiddenFieldRx) { continue }
        $o[$p.Name] = script:ConvertTo-PRVFiltered $p.Value
    }
    return $o
}

function Write-ReloadResult {
    # 계약 §3: var\port-reload\last-result.json 원자 쓰기 + history.jsonl 한 줄 append.
    # 스키마 awx.port-reload-result.v1 {at(KST ISO), owner, tier, serviceIds, lanes[],
    # verifyExit, smoke, ok, evidence[]}. 비밀/토큰/쿠키 필드는 키 이름으로 필터.
    # 반환 @{ok;path;historyPath;reason}.
    param(
        [Parameter(Mandatory = $true)]$Result,
        [string]$StateDir = $script:PRVStateDir,
        [string]$Owner = '',
        [string]$Tier = '',
        [string[]]$ServiceIds,
        [string[]]$Lanes
    )
    try {
        New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
        $o = $(if ($Owner) { $Owner } else { [string](script:Get-PRVProp $Result 'owner') })
        if ([string]::IsNullOrEmpty($o)) { $o = 'port-aware-reload' }
        $t = $(if ($Tier) { $Tier } else { [string](script:Get-PRVProp $Result 'tier') })
        $svc = $ServiceIds
        if ($null -eq $svc) { $svc = @([string[]](script:Get-PRVProp $Result 'serviceIds')) }
        $ln = $Lanes
        if ($null -eq $ln) { $ln = @([string[]](script:Get-PRVProp $Result 'lanes')) }
        $doc = [ordered]@{
            schema = 'awx.port-reload-result.v1'
            at = (Get-Date).ToString("yyyy-MM-dd'T'HH:mm:ss+09:00")
            owner = $o
            tier = $t
            serviceIds = @($svc)
            lanes = @($ln)
            verifyExit = (script:Get-PRVProp $Result 'verifyExit')
            smoke = (script:ConvertTo-PRVFiltered (script:Get-PRVProp $Result 'smoke'))
            ok = [bool](script:Get-PRVProp $Result 'ok')
            evidence = @(script:ConvertTo-PRVFiltered (script:Get-PRVProp $Result 'evidence'))
        }
        # 명시 스키마 외 필드도 result 안에 있으면 필터링 후 병합(스키마 키 우선 보존).
        $extra = script:ConvertTo-PRVFiltered $Result
        if ($extra -is [System.Collections.IDictionary]) {
            foreach ($k in $extra.Keys) { if (-not $doc.Contains($k)) { $doc[$k] = $extra[$k] } }
        }

        $json = ($doc | ConvertTo-Json -Depth 10)
        $line = ($doc | ConvertTo-Json -Depth 10 -Compress)
        $enc = New-Object System.Text.UTF8Encoding $false
        $lastPath = Join-Path $StateDir 'last-result.json'
        $histPath = Join-Path $StateDir 'history.jsonl'

        # 원자 쓰기: 같은 볼륨 tmp -> rename(NTFS atomic). tmp 는 프로세스/랜덤별 고유.
        $tmp = Join-Path $StateDir ("last-result.{0}.{1}.tmp" -f $PID, [guid]::NewGuid().ToString('N').Substring(0, 8))
        [IO.File]::WriteAllText($tmp, $json, $enc)
        Move-Item -LiteralPath $tmp -Destination $lastPath -Force

        # history append: 공유 위반 시 지터 재시도(짧은 한 줄 append 는 열리면 원자적으로 기록).
        $appended = $false
        $appendErr = ''
        for ($i = 0; $i -lt 12 -and -not $appended; $i++) {
            try {
                [IO.File]::AppendAllText($histPath, ($line + "`r`n"), $enc)
                $appended = $true
            } catch [System.IO.IOException] {
                $appendErr = $_.Exception.Message
                Start-Sleep -Milliseconds (40 + (Get-Random -Maximum 80))
            }
        }
        if (-not $appended) {
            return [pscustomobject]@{ ok = $false; path = $lastPath; historyPath = $histPath; reason = ("history-append-failed:{0}" -f $appendErr) }
        }
        return [pscustomobject]@{ ok = $true; path = $lastPath; historyPath = $histPath; reason = 'written' }
    } catch {
        return [pscustomobject]@{ ok = $false; path = (Join-Path $StateDir 'last-result.json'); historyPath = (Join-Path $StateDir 'history.jsonl'); reason = ('write-failed:' + $_.Exception.Message) }
    }
}
