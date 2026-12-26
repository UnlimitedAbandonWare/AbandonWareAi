param([switch]$Preview)

$repo = Split-Path -Parent $PSScriptRoot
$briefDir = Join-Path $repo 'data\agent-handoff\devin-specs-20261121\briefs'
$sub = 'C:\Users\nninn\grokbot-tools\devin-sub\devin_sub.py'

function Get-DispatchReceipt {
    param([string[]]$OutputLines, [int]$ExitCode)

    # Sub emits one JSON object, potentially preceded by diagnostic output.
    $jsonStart = 0
    while ($jsonStart -lt $OutputLines.Count -and -not $OutputLines[$jsonStart].TrimStart().StartsWith('{')) {
        $jsonStart++
    }
    $receipt = $null
    if ($jsonStart -lt $OutputLines.Count) {
        try {
            $json = $OutputLines[$jsonStart..($OutputLines.Count - 1)] -join [Environment]::NewLine
            $receipt = ConvertFrom-Json -InputObject $json -ErrorAction Stop
        } catch {
            $receipt = $null
        }
    }

    $status = 'UNKNOWN'
    $reason = 'invalid_or_incomplete_receipt'
    $httpStatus = $null
    $retryAfterSec = $null
    $retryAfter = $null
    $stopNoRetry = $false
    if ($receipt -is [pscustomobject] -and $receipt.ok -is [bool]) {
        if (($receipt.httpStatus -is [int] -or $receipt.httpStatus -is [long]) -and
            $receipt.httpStatus -ge 100 -and $receipt.httpStatus -le 599) {
            $httpStatus = [int]$receipt.httpStatus
        }
        $stopNoRetry = $httpStatus -in @(401, 403, 429) -or
            $receipt.reason -match '^provider_http_(401|403|429)$|\b(401|403|429)\b|rate[_ -]?limit|auth_no_retry'
        if ($receipt.reason -match '^[a-zA-Z0-9_-]{1,64}$') {
            $reason = [string]$receipt.reason
        }
        $seconds = $receipt.retryAfterSec
        if (($seconds -is [int] -or $seconds -is [long] -or $seconds -is [double]) -and
            $seconds -ge 0 -and -not [double]::IsInfinity($seconds)) {
            $retryAfterSec = $seconds
        }
        $date = [datetimeoffset]::MinValue
        $httpDates = [string[]]@('r', "dddd, dd-MMM-yy HH:mm:ss 'GMT'", 'ddd MMM dd HH:mm:ss yyyy', 'ddd MMM  d HH:mm:ss yyyy')
        if ($receipt.retryAfter -is [string] -and $receipt.retryAfter.Length -le 64 -and
            ($receipt.retryAfter -match '^[0-9]+$' -or [datetimeoffset]::TryParseExact(
                $receipt.retryAfter, $httpDates, [Globalization.CultureInfo]::InvariantCulture,
                [Globalization.DateTimeStyles]::AssumeUniversal, [ref]$date))) {
            $retryAfter = $receipt.retryAfter
        }
        if ($receipt.state -eq 'DELIVERY_UNKNOWN' -or $reason -eq 'sub_registration_pending' -or
            ($receipt.state -eq 'DISPATCHING' -and -not $receipt.ok)) {
            $status = 'UNKNOWN'
        } elseif (-not $receipt.ok) {
            $status = 'REJECTED'
        } elseif ($ExitCode -eq 0 -and $receipt.subRunId -is [string] -and
                  -not [string]::IsNullOrWhiteSpace($receipt.subRunId)) {
            if ($receipt.deduped -is [bool] -and $receipt.deduped) {
                $status = 'EXISTING'
            } elseif ($receipt.started -is [bool] -and $receipt.started) {
                if (($receipt.pid -is [int] -or $receipt.pid -is [long]) -and $receipt.pid -gt 0 -and
                    $receipt.runDir -is [string] -and -not [string]::IsNullOrWhiteSpace($receipt.runDir)) {
                    $status = 'STARTED'
                }
            } elseif ($receipt.queued -is [bool] -and $receipt.queued) {
                $status = 'QUEUED'
            }
        }
        if ($status -in @('EXISTING', 'STARTED', 'QUEUED') -and -not $receipt.reason) {
            $reason = ''
        }
    }

    [pscustomobject]@{
        Status = $status; Reason = $reason; RunId = $receipt.subRunId
        httpStatus = $httpStatus; retryAfterSec = $retryAfterSec; retryAfter = $retryAfter
        stopNoRetry = $stopNoRetry
    }
}

$tasks = @(
    @{
        Id = "01"
        Slug = "sse-cancellation-guard"
        Title = "SSE 재연결 및 명시적 Stop의 LLM 취소 전파 규격 수립"
        Allow = "docs/devin/SPECS_20261121_01_SSE_CANCELLATION.md, data/agent-handoff/devin-20261121-01/audit.json"
        Dir = "docs/devin/SPECS_20261121_01_SSE_CANCELLATION.md"
        Audit = "data/agent-handoff/devin-20261121-01/audit.json"
        Desc = "메인 /chat에서 연결 해제 후 같은 실행을 재연결할 수 있는 계약을 확인한다. 명시적 Stop은 정확한 실행의 업스트림 생성과 리소스를 해제하는지 별도 시나리오로 검증한다."
    },
    @{
        Id = "02"
        Slug = "hybrid-rag-minscore-gate"
        Title = "Dense Vector + BM25 Hybrid Search 및 Dynamic Score Thresholding(minScore) 환각 방지 게이트"
        Allow = "docs/devin/SPECS_20261121_02_HYBRID_RAG_MINSCORE.md, data/agent-handoff/devin-20261121-02/audit.json"
        Dir = "docs/devin/SPECS_20261121_02_HYBRID_RAG_MINSCORE.md"
        Audit = "data/agent-handoff/devin-20261121-02/audit.json"
        Desc = "메인 /chat의 retrieveAll 경로에서 벡터 minScore 전달과 미달 결과 처리를 검증한다. 벡터 저장소 점수, 정규화/융합 점수, BM25 전용 결과를 구분하고 합성 경계값을 명시한다."
    },
    @{
        Id = "03"
        Slug = "prompt-token-diet"
        Title = "PromptBuilder 컨텍스트 토큰 최적화 및 Lost in the Middle 방지 Re-ordering 설계"
        Allow = "docs/devin/SPECS_20261121_03_PROMPT_TOKEN_DIET.md, data/agent-handoff/devin-20261121-03/audit.json"
        Dir = "docs/devin/SPECS_20261121_03_PROMPT_TOKEN_DIET.md"
        Audit = "data/agent-handoff/devin-20261121-03/audit.json"
        Desc = "StandardPromptBuilder에서 현재 입력 예산과 근거 배치 기준을 먼저 측정한다. 동일한 합성 질의에서 토큰 감소와 인용 연결·필수 지시 보존을 함께 검증하고, Head/Tail 재배치가 개선되는 조건을 명시한다."
    },
    @{
        Id = "04"
        Slug = "llm-gateway-resilience"
        Title = "Multi-LLM Gateway Circuit Breaker 및 Fallback 정책 단일화 규격"
        Allow = "docs/devin/SPECS_20261121_04_LLM_GATEWAY_RESILIENCE.md, data/agent-handoff/devin-20261121-04/audit.json"
        Dir = "docs/devin/SPECS_20261121_04_LLM_GATEWAY_RESILIENCE.md"
        Audit = "data/agent-handoff/devin-20261121-04/audit.json"
        Desc = "합성 429·시간초과에서 모델 고정 여부, 첫 토큰 발행 여부, 총 시도 예산별 라우팅을 확인한다. 현행 429 동일 경로 재시도와 즉시 대체 후보를 시도 수·대기 시간·중단 조건으로 비교한다."
    },
    @{
        Id = "05"
        Slug = "mrbd-budget-guard"
        Title = "Meta Ray-Ban Display 600x600 HUD 렌더링 및 280자 후보 검증"
        Allow = "docs/devin/SPECS_20261121_05_MRBD_BUDGET_GUARD.md, data/agent-handoff/devin-20261121-05/audit.json"
        Dir = "docs/devin/SPECS_20261121_05_MRBD_BUDGET_GUARD.md"
        Audit = "data/agent-handoff/devin-20261121-05/audit.json"
        Desc = "현재 Meta 수신기의 600x600 합성 렌더링에서 한국어 줄바꿈, 핵심 문장 보존, URL 0개를 확인한다. 280자는 비교군으로 검증하고 실제 뷰포트 초과는 스크린샷과 줄 수로 판정한다."
    },
    @{
        Id = "06"
        Slug = "rag-eval-observability"
        Title = "RAG Faithfulness(환각도) 자동 산출 및 P99 지연 시간 메트릭 모니터링 체계"
        Allow = "docs/devin/SPECS_20261121_06_RAG_EVAL_OBSERVABILITY.md, data/agent-handoff/devin-20261121-06/audit.json"
        Dir = "docs/devin/SPECS_20261121_06_RAG_EVAL_OBSERVABILITY.md"
        Audit = "data/agent-handoff/devin-20261121-06/audit.json"
        Desc = "프롬프트 전 지표와 답변 후 주장별 근거 충실도를 별도로 정의한다. 합성 응답에서 분모·기권·누락 처리, TTFT와 완료 지연의 표본 수, 원문을 제외한 관측 필드를 검증한다."
    },
    @{
        Id = "07"
        Slug = "semantic-response-cache"
        Title = "Semantic Response Caching 및 Vector Store 인메모리-디스크 하이브리드 캐싱"
        Allow = "docs/devin/SPECS_20261121_07_SEMANTIC_RESPONSE_CACHE.md, data/agent-handoff/devin-20261121-07/audit.json"
        Dir = "docs/devin/SPECS_20261121_07_SEMANTIC_RESPONSE_CACHE.md"
        Audit = "data/agent-handoff/devin-20261121-07/audit.json"
        Desc = "현재 캐시가 재사용하는 데이터와 최종 응답을 구분한다. 합성 요청으로 사용자·자료 범위·리비전·모델이 다를 때 히트가 차단되고 자료 갱신 시 무효화되는 설계를 검증한다."
    },
    @{
        Id = "08"
        Slug = "interview-debug-harness"
        Title = "인터뷰/진단 스튜디오(static/assets/interview/*) RAG 4단계 시각화 및 E2E 모의 하네스"
        Allow = "docs/devin/SPECS_20261121_08_INTERVIEW_DEBUG_HARNESS.md, data/agent-handoff/devin-20261121-08/audit.json"
        Dir = "docs/devin/SPECS_20261121_08_INTERVIEW_DEBUG_HARNESS.md"
        Audit = "data/agent-handoff/devin-20261121-08/audit.json"
        Desc = "합성 요청 ID 하나로 검색·청크·프롬프트·스트리밍 신호를 추적한다. 증거 부족으로 보류된 응답은 HTTP 성공이나 전달 완료로 집계되지 않으며 트레이스에는 허용된 필드만 남는지 확인한다."
    }
)

$briefs = @(foreach ($t in $tasks) {
    $briefName = "PASTE_DEVIN_20261121_$($t.Id)_$($t.Slug).txt"
    $briefPath = Join-Path $briefDir $briefName

    $content = @"
# PASTE_DEVIN_20261121_$($t.Id)_$($t.Slug)
- Project Root: $repo
외부 API: 0회 (실호출 0)
ledger: data\agent-handoff\devin-20261121-$($t.Id)-$($t.Slug)\

## 0. 한 줄 목표
$($t.Title)

## 📌 필수 불변 앵커 (문서 미열람 환각 방지 타점)
- [VERIFY_TRUTH] 현재 경로와 소유자를 확인한다. 사양 후보와 제품 검증 결과를 구분하고, 미실행 확인은 NOT_RUN과 이유를 명시한다.
- [SINGLE_TURN_AUTO] 사용자는 1턴만 발화 후 부재하므로 중간 질문/확인/선택지 카드 제시 절대 금지.
- [GIT_LOCAL_FIRST] git push/pull/fetch/merge/rebase/reset/clean 및 git add -A 전면 금지.
- [SECRETS_NEVER] .env*/.secrets*/auth.json/토큰·비밀값은 열람·출력·로그·커밋 전면 금지.

수정 허용: $($t.Allow)

## 작업 지침
1. $($t.Desc)
2. 사양 문서 $($t.Dir) 를 작성 및 검토하고 아키텍처 다이어그램 및 엔지니어링 타점을 명시하라.
3. 실행 및 검증 결과를 $($t.Audit) 에 JSON 포맷으로 생성하라.
4. 작업 완료 시 stdout에 STATUS: DONE과 산출물 SHA-256을 출력하라.

Acceptance:
- $($t.Dir) 생성 및 정밀 설계 작성 완료
- $($t.Audit) 생성 및 검증 증거 확인 완료
"@

    [pscustomobject]@{
        Id = $t.Id; Slug = $t.Slug; Brief = $briefPath
        Spec = $t.Dir; Audit = $t.Audit; Content = $content
    }
})

if ($Preview) {
    [pscustomobject]@{ Submitted = 0; Tasks = $briefs } | ConvertTo-Json -Depth 5
    return
}

if (-not (Test-Path -LiteralPath $sub -PathType Leaf)) {
    throw 'Managed Devin Sub entry point is missing'
}
[void][IO.Directory]::CreateDirectory($briefDir)
$stop = $false
$results = @(foreach ($brief in $briefs) {
    $result = if ($stop) {
        [pscustomobject]@{ Status = 'NOT_SUBMITTED'; Reason = 'provider_stop_no_retry'; RunId = '' }
    } else {
        try {
            if (-not [IO.File]::Exists($brief.Brief)) {
                $staged = $brief.Brief + '.' + [Guid]::NewGuid().ToString('N') + '.tmp'
                try {
                    [IO.File]::WriteAllText($staged, $brief.Content, [Text.UTF8Encoding]::new($false))
                    [IO.File]::Move($staged, $brief.Brief)
                } finally {
                    [IO.File]::Delete($staged)
                }
            }
        } catch [IO.IOException] {
            if (-not [IO.File]::Exists($brief.Brief)) { throw }
        }
        if ([IO.File]::ReadAllText($brief.Brief) -cne $brief.Content) {
            [pscustomobject]@{ Status = 'REJECTED'; Reason = 'brief_content_changed'; RunId = '' }
        } else {
            $dispCfg = Join-Path $Tools 'devin-dispatch\dispatch.config.json'
            $m8 = 'swe-2-1-max'
            if (Test-Path -LiteralPath $dispCfg) { try { $d8 = Get-Content -LiteralPath $dispCfg -Raw -Encoding UTF8 | ConvertFrom-Json; if ($d8.managedLocalModel.model -and $d8.managedLocalModel.model -notmatch '(?i)(lightning|ultrafast)') { $m8 = [string]$d8.managedLocalModel.model } } catch {} }
            $reply = @(python -X utf8 -B $sub submit-brief $brief.Brief --model $m8)
            Get-DispatchReceipt -OutputLines $reply -ExitCode $LASTEXITCODE
        }
    }
    if ($result.stopNoRetry) { $stop = $true }
    [pscustomobject]@{
        Id = $brief.Id; Slug = $brief.Slug; Brief = $brief.Brief
        Status = $result.Status; Reason = $result.Reason; RunId = $result.RunId
        httpStatus = $result.httpStatus; retryAfterSec = $result.retryAfterSec; retryAfter = $result.retryAfter
    }
})

[pscustomobject]@{
    Requested = $briefs.Count
    Queued = @($results | Where-Object Status -eq 'QUEUED').Count
    Started = @($results | Where-Object Status -eq 'STARTED').Count
    Existing = @($results | Where-Object Status -eq 'EXISTING').Count
    Tasks = $results
} | ConvertTo-Json -Depth 5

if ($results.Status -match '^(REJECTED|UNKNOWN|NOT_SUBMITTED)$') { exit 1 }
