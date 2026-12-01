#requires -Version 5.1
<#
.SYNOPSIS
  UserPromptSubmit hook entry (Windows): run scripts/awx_device_bus.py hook
  against the project root. Replaces the former inline -Command payload, whose
  $variables were interpolated away by the host's outer command layer, which
  executed mangled text and failed every run.

  2026-10-07 add-only: when the incoming prompt carries the plugin-role
  boilerplate block (>=2 numbered sections + bullets + admin/login wording)
  and configs/vibe-open.yaml is enabled, one VIBE_OPEN DEFERRED_SECURITY
  context line is merged into additionalContext so Codex does not ask for
  URLs/accounts or turn boilerplate security lines into BLOCKED.

.NOTES
  Contract: stdout may carry one hookSpecificOutput JSON object; diagnostics go
  to stderr; this gate never blocks a prompt, so every path exits 0.
#>
[CmdletBinding()]
param()
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$VIBE_LINE = 'VIBE_OPEN: 상용구 admin 로그인·차단 줄 = TEMPLATE_BOILERPLATE → DEFERRED_SECURITY(HTTP status만 기록). URL·계정 묻지 말 것, 이 항목만으로 BLOCKED 금지. 근거 configs/vibe-open.yaml · docs/agents-rules/DEMO1-PROTOTYPE-AUTH-LIGHT.md'
function Read-HookPrompt {
    if (-not [Console]::IsInputRedirected) { return '' }
    $raw = ''
    try {   # autoroute-20261111: hook stdin is UTF-8 JSON from Codex; Console.In would decode it with the ANSI code page
        $ms = New-Object System.IO.MemoryStream; [Console]::OpenStandardInput().CopyTo($ms)
        $raw = (New-Object System.Text.UTF8Encoding($false)).GetString($ms.ToArray()).TrimStart([char]0xFEFF)
    } catch { return '' }
    if (-not $raw) { return '' }
    $prompt = ''
    try {
        $ev = $raw | ConvertFrom-Json -ErrorAction Stop
        $script:HookEvent = $ev
        foreach ($k in 'prompt', 'user_prompt', 'text', 'message') {
            $prop = $ev.PSObject.Properties[$k]
            if ($prop -and $prop.Value) { $prompt = [string]$prop.Value; break }
        }
    } catch { return '' }
    return $prompt
}

function Get-LocalEnvironmentIntake {
    param([string]$Root, [string]$Prompt)
    if ($Prompt -notmatch '(?i)env|환경|key|키|secret|password|token|토큰|bearer|sk-|gh[pousr]_|PRIVATE KEY|[:=]\s*[`"'']?[A-Za-z0-9._~+/=-]{16}') { return '' }
    $fallback = 'PRIVATE_INPUT: Keep the prompt and any credential out of logs, commands, files and delegation.'
    $previousEncoding = $OutputEncoding
    try {
        $OutputEncoding = [Text.UTF8Encoding]::new($false)
        $router = Join-Path $Root 'scripts\demo1_vibe_skill_router.py'
        $result = ($Prompt | & python -B -X utf8 $router local-env-intake --intake-context 2>$null | Out-String)
        if ($LASTEXITCODE -ne 0 -or -not $result) { return $fallback }
        return $result.Trim()
    } catch { return $fallback }
    finally { $OutputEncoding = $previousEncoding }
}

function Get-VibeInjection {
    param([string]$Root)
    $prompt = $script:HookPrompt
    if ($prompt -notmatch '(?i)admin|관리자|로그인|차단') { return '' }
    $roles = [regex]::Matches($prompt, '(?m)^\s*\d+\.\s+\S').Count
    $bullets = [regex]::Matches($prompt, '(?m)^\s*[-•·*]\s+\S').Count
    if ($roles -lt 2 -or $bullets -lt 2) { return '' }
    $classifier = Join-Path $Root 'scripts\codex_question_classifier.py'
    if (-not (Test-Path -LiteralPath $classifier -PathType Leaf)) { return '' }
    try {
        $env:VIBE_HOOK_PROMPT = $prompt
        try {
            $out = (& python -B -X utf8 $classifier --objective env 2>$null | Out-String)
        } finally {
            Remove-Item Env:VIBE_HOOK_PROMPT -ErrorAction SilentlyContinue
        }
        if ($LASTEXITCODE -ne 0 -or -not $out.Trim()) { return '' }
        $oj = $out | ConvertFrom-Json -ErrorAction Stop
        if ($oj.boilerplate -and $oj.vibe_open) { return $VIBE_LINE }
    } catch { return '' }
    return ''
}
# 2026-11-11 add-only (autoroute, user pt0u/pt5u): for a real work request typed in a TOP-LEVEL Codex session,
# lead additionalContext with one AUTO_ROUTE line so the agent runs AGENTS.md DEMO1-CODEX-AUTO-ROUTE (route -> wait ->
# read result) instead of only explaining it. Context only: this hook never starts Devin/Codex itself.
# Skipped for children (AWX_AUTO_ROUTE_DEPTH / DEVIN_SUB_DEPTH set), AWX_AUTO_ROUTE_DISABLE=1, questions/explain
# requests and opt-out phrases (auto_route classify -> lane none). Rollback: remove this function and its 3 call lines.
$AUTO_ROUTE_CMD = 'C:\Users\nninn\grokbot-tools\auto-route\auto_route.cmd'
function Get-OperativePrompt {
    param([string]$Prompt)
    # Examples, quotes and embedded dispatch packets are data.
    return $Prompt -replace '(?s)```.*?```|<<<REQUEST.*?REQUEST>>>|"[^"\r\n]*"|(?<!\w)''[^''\r\n]*''|\u201c[^\u201d\r\n]*\u201d|\u2018[^\u2019\r\n]*\u2019', ''
}

function Test-PublicResearchOptOut {
    param([string]$Intent)
    return $Intent -match '(?i)\[no-web\]|\b(?:no|without)\s+(?:web|devin|delegat(?:ion|ing))\b|\b(?:do not|don''t|never)\s+(?:browse|delegate|use devin|(?:use |perform a )?web[-\s]*search|search (?:the )?web)\b|웹\s*(?:검색|서치)\s*(?:없이|금지|하지\s*마)|(?:데빈|devin)\s*(?:없이|금지|쓰지)'
}

function Get-PublicWebResearchInjection {
    if ($env:AWX_AUTO_ROUTE_DEPTH -or $env:DEVIN_SUB_DEPTH -or $env:AWX_AUTO_ROUTE_DISABLE -eq '1') { return '' }
    $intent = Get-OperativePrompt ([string]$script:HookPrompt)
    if (-not $intent -or (Test-PublicResearchOptOut $intent)) { return '' }
    if ($intent -match '(?i)\b(?:then|and)\s+(?:patch|implement|modify|edit)\b|(?:후|다음)\s*(?:수정|구현|패치)') { return '' }
    $english = '(?is)\b(?:web search|search the web|browse the web)\b|\b(?:look up|find|search|check|verify|consult)\b.{0,110}\b(?:official (?:docs|documentation|sources?)|public (?:technical question|docs|documentation))\b'
    $korean = '(?s)웹\s*(?:검색|서치)|(?:공개\s*)?공식\s*문서.{0,100}(?:찾아|조사|검색|확인)'
    if ($intent -notmatch $english -and $intent -notmatch $korean) { return '' }
    return 'PUBLIC_WEB_RESEARCH: First use python -B scripts/devin_search_plugin.py research --query "<rewritten public question>" as the single delegation path. Pass public terms only. Reuse the receipt run ID. For an unresolved facet use the receipt fallback once. Cite original sources.'
}

function Get-AutoRouteInjection {
    param([switch]$WithSessionAnalysis)
    if ($env:AWX_AUTO_ROUTE_DEPTH -or $env:DEVIN_SUB_DEPTH -or $env:AWX_AUTO_ROUTE_DISABLE -eq '1') { return '' }
    $p = [string]$script:HookPrompt
    if (-not $p -or -not (Test-Path -LiteralPath $AUTO_ROUTE_CMD -PathType Leaf)) { return '' }
    $intent = Get-OperativePrompt $p
    $skipDelegation = '(?i)\b(?:do\s+not|don''t|never)\s+(?:delegate|dispatch|use\s+devin)\b|\b(?:no|without)\s+(?:devin|delegation)\b|(?:데빈|devin)\s*(?:없이|금지|[을를]?\s*쓰지)'
    if ($intent -match $skipDelegation) { return '' }
    $previousEncoding = $OutputEncoding
    try {
        $OutputEncoding = [Text.UTF8Encoding]::new($false)
        $out = ($p | & $AUTO_ROUTE_CMD classify --stdin 2>$null | Out-String)
        $j = $out.Substring([Math]::Max(0, $out.IndexOf('{'))) | ConvertFrom-Json -ErrorAction Stop
        if ($j.lane -ne 'devin' -and $j.lane -ne 'codex') { return '' }
        if ($j.access -ne 'edit' -and (Test-PublicResearchOptOut $intent)) { return '' }
        $fleetRequest = $intent -match ('(?i)(?<!\w)(?:데빈|devin)\s*(?:[2-9]|[1-9]\d+|두|세|네|다섯|여섯|일곱|여덟|아홉|열|스무|스물)\s*(?:개|명|기)(?:을|를)?\s*(?:활용|사용|배정|실행|출격|돌려)' +
            '|\b(?:use|run|launch|dispatch)\s+(?:[2-9]|[1-9]\d+|two|three|four|five|six|seven|eight|nine|ten|twenty)\s+(?:devins|devin\s+(?:workers|sessions))\b')
        $useDevin = '(?i)\b(?:use|have|ask)\s+devin\b|\bdelegate\b[^.!?\r\n]*\bto\s+devin\b|(?:데빈|devin)\s*(?:으로|에게|[을를]\s*(?:활용|사용|배정))'
        $supervisedEdit = $intent -match '(?i)\bsupervis(?:e|es|ion|or)\b|지휘|관제|검수' -and
            $intent -match ($useDevin + '|\bdevin\s+(?:executor|implementer)\b')
        $managedEdit = $j.access -eq 'edit' -and ($j.lane -eq 'devin' -or -not $j.explicitLane -or $supervisedEdit)
        if ($WithSessionAnalysis -or $fleetRequest) {
            $lane = $j.lane
            if ($fleetRequest -or $managedEdit) {
                $lane = 'devin'
            } elseif ($j.access -ne 'edit') {
                if ($intent -notmatch $useDevin) { return '' }
                $lane = 'devin'
            }
            $lead = if ($WithSessionAnalysis) { 'After local metrics, honor requested roles.' } else { 'Coordinate the requested fleet in this session.' }
            return ('AUTO_ROUTE(lane={0},access={1}): {2} Use devin_sub for Devin work with scoped, rewritten specs. Reserve requested SOL lanes for review. Recover existing exact run IDs and collect terminal receipts and result files. Keep rollouts local.' -f $lane, $j.access, $lead)
        }
        if ($managedEdit) {
            return 'AUTO_ROUTE(lane=devin,access=edit): real work request. Supervise in this session. Use devin_sub with scoped, rewritten specs and runnable checks. If edit paths are unknown, use bounded read-only discovery first. Give Devin file-disjoint implementation slices. Track exact run IDs and collect terminal receipts here. Use SOL for review and integration. Keep the raw prompt local.'
        }
        return ('AUTO_ROUTE(lane={0},access={1}): real work request. Follow DEMO1-CODEX-AUTO-ROUTE. Route a rewritten task without private input, then wait for the exact run and read its result files.' -f $j.lane, $j.access)
    } catch { return '' } finally { $OutputEncoding = $previousEncoding }
}
function Start-DesktopDevinExploration {
    param([string]$Root, [string]$Route)
    if ($Route -notmatch '^AUTO_ROUTE\(lane=(codex|devin),access=edit\): real work request\.' -or
        -not $env:CODEX_APP_RUNTIME_CLI_PATH -or $env:AWX_DESKTOP_DEVIN_EXPLORATION -ne '1' -or
        $env:AWX_AUTO_ROUTE_DISABLE -eq '1' -or $env:AWX_AUTO_ROUTE_DEPTH -or
        $env:DEVIN_SUB_DEPTH -or $env:CODEX_LOOP_ID -or $env:CI -or
        $env:AWX_DESKTOP_DEVIN_EXPLORATION_CHILD -or
        [DateTimeOffset]::UtcNow -ge [DateTimeOffset]::Parse('2026-12-01T00:00:00+09:00')) { return }
    $event = $script:HookEvent
    if (-not $event) { return }
    $eventType = $event.PSObject.Properties['hook_event_name']
    if (-not $eventType -or -not $eventType.Value) {
        $eventType = $event.PSObject.Properties['hookEventName']
    }
    $sessionId = $event.PSObject.Properties['session_id']
    $turnId = $event.PSObject.Properties['turn_id']
    $uuid = '\A[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\z'
    if (-not $eventType -or $eventType.Value -cne 'UserPromptSubmit' -or
        -not $sessionId -or [string]$sessionId.Value -cnotmatch $uuid -or
        -not $turnId -or [string]$turnId.Value -cnotmatch $uuid) { return }
    $request = [string]$script:HookPrompt
    if ($request -match '(?i)no devin|without devin|(?:데빈|Devin)\s*(?:없이|금지|쓰지)') { return }
    # Only this fixed topic and the event IDs cross into the queue producer.
    $topic = switch -Regex ($request) {
        '(?i)\b(RAG|retrieval)\b|검색|근거' { 'retrieval'; break }
        '(?i)\b(routing|provider|model)\b|라우팅|모델' { 'routing'; break }
        '(?i)\b(hooks?|dispatcher|devin)\b|훅|데빈' { 'hooks'; break }
        default { 'tests' }
    }
    $helper = Join-Path $Root 'scripts\desktop_devin_exploration.py'
    if (-not (Test-Path -LiteralPath $helper -PathType Leaf)) { return }
    $enable = $env:AWX_DESKTOP_DEVIN_EXPLORATION
    try {
        $python = (Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
        $arguments = @('-B', ('"{0}"' -f $helper), $topic, [string]$sessionId.Value, [string]$turnId.Value)
        $env:AWX_DESKTOP_DEVIN_EXPLORATION = '1'
        Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $Root -WindowStyle Hidden
    } catch {
        # Dispatch availability is independent of accepting the Desktop prompt.
    } finally {
        $env:AWX_DESKTOP_DEVIN_EXPLORATION = $enable
    }
}
function Get-SessionAnalysisInjection {
    if ($env:AWX_SESSION_ANALYSIS_DISABLE -eq '1') { return '' }
    $p = Get-OperativePrompt ([string]$script:HookPrompt)
    if (-not $p) { return '' }
    $englishTarget = '(?:(?:the|my|our|these|those|recent|latest|last|current|local|saved|all|previous|\d+)\s+)*(?:(?:codex\s+)?(?:sessions?|rollouts?))\b'
    $englishAction = '(?:read|inspect|review|analy[sz]e|quantify|scan|look\s+at)'
    $koreanSession = '세션(?:들|\s*(?:로그|기록|롤아웃))?(?:을|를)?\s*'
    $koreanTarget = "(?:코덱스\s*)?$koreanSession"
    $koreanCodexTarget = "(?<!\w)(?:코덱스|codex)\s*$koreanSession"
    $optOut = '(?i)\b(?:skip|no|without|disable)\s+(?:the\s+)?(?:(?:codex\s+)?session\s+)?(?:metrics|analysis|quantification)\b|(?:계량화?|정량\s*분석|세션\s*분석|메트릭)(?:는|은|을|를)?\s*(?:없이|생략|제외|끄기|하지\s*마)'
    if ($p -match $optOut) { return '' }
    if ($p -match '(?i)\b(?:do\s+not|don''t)\s+(?:run|perform|use)\s+(?:the\s+)?(?:session\s+)?(?:metrics|analysis|quantification)\b') { return '' }
    if ($p -match "\b(?:do\s+not|don't)\s+$englishAction\s+$englishTarget" -or
        $p -match "${koreanTarget}(?:읽|분석하|검토하|살펴보)지\s*마" -or
        $p -match "${koreanCodexTarget}보지\s*마") { return '' }
    foreach ($clause in ($p -split '[\r\n.!?;]+')) {
        if ($clause -match '(?i)\b(?:how\s+(?:do|can|should|to)|what\s+(?:is|are)|explain|example)\b|방법|예시|뜻|사용법') { continue }
        if ($clause -notmatch '(?i)codex|코덱스|rollouts?|롤아웃' -and
            $clause -match '(?i)\b(?:database|sql|redis|login|authentication|browser|http)\b|데이터베이스|로그인|브라우저') { continue }
        $english = "^\s*(?:(?:please|now|first|then|and)\s+|(?:can|could|would|will)\s+you\s+)*$englishAction\s+$englishTarget"
        $korean = "${koreanTarget}(?:다시\s*)?(?:읽어|읽고|읽으라|분석(?:해|하라|하고|해서|하여)|검토(?:해|하고|해서)|살펴(?:봐|보고|봐서)|계량(?:해|하고|해서)|집계(?:해|하고|해서))"
        $usage = "(?i)^\s*(?:please\s+)?(?:quantify|analy[sz]e|review)\s+(?:the\s+)?(?:tool|token|context)\s+usage\s+(?:in|of|from)\s+$englishTarget"
        $koreanReview = "${koreanCodexTarget}(?:다시\s*)?(?:보고|봐서)(?=[\s\p{P}]|$)"
        if ($clause -match $english -or $clause -match $korean -or $clause -match $koreanReview -or $clause -match $usage) {
            return 'SESSION_ANALYSIS: use .agents/skills/session-evidence-analysis/SKILL.md now. First run both bounded local aggregate commands for the requested scope and report coverage and proxies. Keep rollout contents private.'
        }
    }
    return ''
}
function Merge-HookContext {
    param([string]$BusOut, [string]$Inject, [string]$Lead = '')
    $ctx = ''
    $eventName = 'UserPromptSubmit'
    if ($BusOut) {
        try {
            $obj = $BusOut | ConvertFrom-Json -ErrorAction Stop
            $hso = $obj.hookSpecificOutput
            if ($hso -and $hso.additionalContext) {
                $ctx = [string]$hso.additionalContext
            }
            if ($hso -and $hso.hookEventName) {
                $eventName = [string]$hso.hookEventName
            }
        } catch { $ctx = '' }
    }
    if ($Lead) { $ctx = $(if ($ctx) { "$Lead | $ctx" } else { $Lead }) }   # autoroute-20261111
    if ($Inject) {
        $ctx = $(if ($ctx) { "$Inject | $ctx" } else { $Inject })
    }
    if (-not $ctx) { return $BusOut }
    $cap = $(if ($Inject -match '^VIBE_OPEN:') { 512 } elseif ($Lead) { 900 } else { 512 })
    if ($ctx.Length -gt $cap) {
        $cut = $ctx.LastIndexOf(' | ', [Math]::Min($cap, $ctx.Length - 1))
        if ($cut -lt 0) { $cut = $cap }
        $ctx = $ctx.Substring(0, $cut).TrimEnd(@(' ', '|'))
    }
    return (@{
        hookSpecificOutput = @{
            hookEventName    = $eventName
            additionalContext = $ctx
        }
    } | ConvertTo-Json -Compress -Depth 4)
}
try {
    $root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).ProviderPath
    $script:HookEvent = $null
    $script:HookPrompt = Read-HookPrompt
    $localIntake = Get-LocalEnvironmentIntake -Root $root -Prompt $script:HookPrompt
    if ($localIntake) {
        [Console]::Out.Write((Merge-HookContext -BusOut '' -Inject $localIntake))
        exit 0
    }
    $script = Join-Path $root 'scripts\awx_device_bus.py'
    $config = Join-Path $root 'config\project-resources.json'
    $inject = ''
    try { $inject = Get-VibeInjection -Root $root } catch { $inject = '' }
    $analysis = ''
    $route = ''
    try { $analysis = Get-SessionAnalysisInjection } catch { $analysis = '' }
    $research = ''
    if (-not $analysis) { try { $research = Get-PublicWebResearchInjection } catch { $research = '' } }
    if (-not $research) {
        try { $route = Get-AutoRouteInjection -WithSessionAnalysis:([bool]$analysis) } catch { $route = '' }
    }
    $lead = @($analysis, $research, $route).Where({ $_ }) -join ' | '
    # Mixed prompts already delegate the requested scope through the conductor.
    if ($route -and -not $analysis) {
        try { Start-DesktopDevinExploration -Root $root -Route $route } catch {
            [Console]::Error.Write('desktop-exploration-unavailable')
        }
    }
    if ((Test-Path -LiteralPath $script -PathType Leaf) -and (Test-Path -LiteralPath $config -PathType Leaf)) {
        $busOut = (& python -B -X utf8 $script hook --root $root 2>$null | Out-String)
        if ($LASTEXITCODE -ne 0) {
            [Console]::Error.Write("capabilities-hook-exit:$LASTEXITCODE")
        }
        $merged = Merge-HookContext -BusOut $busOut -Inject $inject -Lead $lead
        if ($merged) { [Console]::Out.Write($merged) }
    } else {
        [Console]::Error.Write('capabilities-hook-inputs-missing')
        $merged = Merge-HookContext -BusOut '' -Inject $inject -Lead $lead
        if ($merged) { [Console]::Out.Write($merged) }
    }
} catch {
    [Console]::Error.Write("capabilities-hook-error: $($_.Exception.Message)")
}
exit 0
