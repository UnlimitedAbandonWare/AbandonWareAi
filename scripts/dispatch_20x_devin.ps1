param([switch]$Preview)

$repo = Split-Path -Parent $PSScriptRoot
$briefDir = Join-Path $repo 'data\agent-handoff\devin-specs-20261122\briefs'
$sub = 'C:\Users\nninn\grokbot-tools\devin-sub\devin_sub.py'

function Get-BriefConflict {
    param($Brief, [switch]$RequireExisting)

    try {
        $contentBytes = [IO.File]::ReadAllBytes($Brief.Brief)
        $existing = [Text.UTF8Encoding]::new($false, $true).GetString($contentBytes)
    } catch [IO.FileNotFoundException], [IO.DirectoryNotFoundException] {
        if ($RequireExisting) { return 'brief_unavailable' }
        return ''
    } catch [IO.IOException], [UnauthorizedAccessException], [Text.DecoderFallbackException] {
        return 'brief_unreadable'
    }
    if (-not [string]::Equals($existing, $Brief.Content, [StringComparison]::Ordinal)) {
        return 'brief_content_changed'
    }
    return ''
}

function Get-DispatchReceipt {
    param([string[]]$OutputLines, [int]$ExitCode)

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
        } elseif ($ExitCode -eq 0 -and $receipt.dryRun -is [bool] -and -not $receipt.dryRun -and
                  $receipt.subRunId -is [string] -and
                  -not [string]::IsNullOrWhiteSpace($receipt.subRunId)) {
            if ($receipt.deduped -is [bool] -and $receipt.deduped) {
                if ($receipt.state -in @('PENDING', 'DISPATCHING', 'RUNNING', 'DONE', 'NEEDS_CONFIRM')) {
                    $status = 'EXISTING'
                }
            } elseif ($receipt.started -is [bool] -and $receipt.started) {
                if ($receipt.state -in @('RUNNING', 'DONE', 'NEEDS_CONFIRM') -and
                    ($receipt.pid -is [int] -or $receipt.pid -is [long]) -and $receipt.pid -gt 0 -and
                    $receipt.runDir -is [string] -and -not [string]::IsNullOrWhiteSpace($receipt.runDir)) {
                    $status = 'STARTED'
                }
            } elseif ($receipt.state -in @('PENDING', 'DISPATCHING') -and
                      $receipt.queued -is [bool] -and $receipt.queued) {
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
    # [스파게티 해체 (Spaghetti Disentanglement)]
    @{
        Id = "01"
        Slug = "chat-api-stream-decomposition"
        Title = "ChatApiController.java(5,979줄) @PostMapping /stream(3,800줄+) SSE 스트리밍 파이프라인 분리 및 모듈화"
        Dir = "docs/devin/SPECS_20261122_01_CHAT_API_STREAM_DECOMPOSITION.md"
        Audit = "data/agent-handoff/devin-20261122-01/audit.json"
        Desc = "메인 /chat의 스트리밍 엔드포인트(/api/chat/stream) 내 인라인된 3,800줄의 리액티브 Flux 조립, 세션 토큰 재연결, 소유자 키 검증, 예산 측정을 ChatStreamService 파이프라인으로 분리하는 구조를 설계한다."
    },
    @{
        Id = "02"
        Slug = "chat-workflow-god-class-split"
        Title = "ChatWorkflow.java(14,781줄) 단일 거대 클래스(God Class) 단계별 파이프라인 분할 설계"
        Dir = "docs/devin/SPECS_20261122_02_CHAT_WORKFLOW_GOD_CLASS_SPLIT.md"
        Audit = "data/agent-handoff/devin-20261122-02/audit.json"
        Desc = "프로젝트 최대 규모인 ChatWorkflow.java를 프롬프트 준비(PromptPreparationStep), 모델 실행(ModelExecutionStep), 구조화 구조출력/레스큐(PostProcessingRescueStep) 단계로 분할하는 인터페이스와 의존성 경계를 정의한다."
    },
    @{
        Id = "03"
        Slug = "heuristic-rules-engine-extraction"
        Title = "ChatWorkflow 내 40여 개 하드코딩 heuristic 검사(is* 메서드) 규칙 엔진 외부화"
        Dir = "docs/devin/SPECS_20261122_03_HEURISTIC_RULES_EXTRACTION.md"
        Audit = "data/agent-handoff/devin-20261122-03/audit.json"
        Desc = "isSupabaseOperationalJudgmentRequest, isGrandasManagedPromptCandidate 등 산재된 질의 휴리스틱 메서드를 선언형 Rule Engine 또는 QueryIntentClassifier로 추출하여 비즈니스 로직과 분리한다."
    },
    @{
        Id = "04"
        Slug = "unified-rag-orchestrator-modularization"
        Title = "UnifiedRagOrchestrator.java(4,937줄) 밀집/희소 검색 분리 및 RRF 퓨전 서비스 독립화"
        Dir = "docs/devin/SPECS_20261122_04_UNIFIED_RAG_ORCHESTRATOR.md"
        Audit = "data/agent-handoff/devin-20261122-04/audit.json"
        Desc = "수십 개의 조건부 빈 주입과 인라인 RRF 융합 로직을 DenseRetrievalCoordinator, SparseRetrievalCoordinator, RrfFusionService로 분리하여 RAG 검색 경로의 유지보수성을 극대화한다."
    },
    @{
        Id = "05"
        Slug = "chat-frontend-monolith-modularization"
        Title = "chat.js(8,538줄) 모놀리식 프론트엔드 분해(SSE 클라이언트, 상태 저장소, 렌더러 모듈 분리)"
        Dir = "docs/devin/SPECS_20261122_05_CHAT_FRONTEND_MODULARIZATION.md"
        Audit = "data/agent-handoff/devin-20261122-05/audit.json"
        Desc = "메인 /chat 화면의 단일 거대 JS(chat.js)를 SSE 스트림 관리(chat-sse-client.js), 대화 상태(chat-state.js), UI 렌더링(chat-renderer.js), 작성기(chat-composer.js)의 모듈형 구조로 분해하는 설계를 작성한다."
    },

    # [레거시 제거 (Legacy Elimination & Deprecated Cleanup)]
    @{
        Id = "06"
        Slug = "legacy-patch-duplicates-purge"
        Title = "ChatOrchestratorPatch/ChatServiceLegacyPatch 등 레거시 패치 복제본 및 미사용 클래스 퇴역"
        Dir = "docs/devin/SPECS_20261122_06_LEGACY_PATCH_PURGE.md"
        Audit = "data/agent-handoff/devin-20261122-06/audit.json"
        Desc = "com.example.lms.service.patch 및 legacy 패키지에 방치된 1,500줄 규모의 패치 복제 파일(ChatOrchestratorPatch, ChatServiceLegacyPatch)의 호출 경로를 검증하고 완전 제거 및 안전 퇴역 계획을 수립한다."
    },
    @{
        Id = "07"
        Slug = "openai-java-remnants-sanitization"
        Title = "구버전 OpenAI-Java 클라이언트 잔재 제거 및 LangChain4j 1.0.1 표준 인터페이스 정비"
        Dir = "docs/devin/SPECS_20261122_07_OPENAI_JAVA_REMNANTS.md"
        Audit = "data/agent-handoff/devin-20261122-07/audit.json"
        Desc = "레거시 OpenAI-Java SDK 잔재와 주석 처리된 비활성 폴백 스텁을 정리하고, LangChain4j 1.0.1 ChatLanguageModel/StreamingChatLanguageModel 표준 구현체로 단일화하는 엔지니어링 규격을 수립한다."
    },
    @{
        Id = "08"
        Slug = "chat-history-dual-interface-consolidation"
        Title = "동일 명칭 ChatHistoryService 듀얼 패키지 인터페이스 충돌 단일화 및 명명 정비"
        Dir = "docs/devin/SPECS_20261122_08_CHAT_HISTORY_CONSOLIDATION.md"
        Audit = "data/agent-handoff/devin-20261122-08/audit.json"
        Desc = "com.example.lms.service.ChatHistoryService와 com.example.lms.service.chat.ChatHistoryService의 이름 충돌을 해소하고, 역할을 명확히 하는 리팩토링 및 빈 명명 표준을 수립한다."
    },
    @{
        Id = "09"
        Slug = "chat-api-extra-and-heartbeat-consolidation"
        Title = "ChatApiControllerExtra 및 ChatUiCoreHeartbeatProbe 분산 엔드포인트 통합"
        Dir = "docs/devin/SPECS_20261122_09_API_EXTRA_CONSOLIDATION.md"
        Audit = "data/agent-handoff/devin-20261122-09/audit.json"
        Desc = "임시 우회 경로인 /api/chat-extra(ChatApiControllerExtra) 및 1,999줄에 달하는 ChatUiCoreHeartbeatProbe의 검증 로직을 정식 API 아키텍처로 흡수 통합한다."
    },
    @{
        Id = "10"
        Slug = "notepad-chat-storage-migration"
        Title = "NotepadChatStorageService 파일 기반 세션 덤프 레거시의 DB SSOT 전환 및 정리"
        Dir = "docs/devin/SPECS_20261122_10_NOTEPAD_STORAGE_MIGRATION.md"
        Audit = "data/agent-handoff/devin-20261122-10/audit.json"
        Desc = "로컬 텍스트 파일 저장 방식(NotepadChatStorageService)과 RDBMS JPA 저장소 간의 상태 불일치를 제거하고, DB 단일 진실 소스(SSOT) 영속성 계약을 확립한다."
    },

    # [충돌 해결 (Conflict Resolution & Consistency)]
    @{
        Id = "11"
        Slug = "primary-surface-interview-forward-decoupling"
        Title = "PageController /chat 라우트의 interviewDemo 강제 포워딩 분리(Primary Surface SSOT 수호)"
        Dir = "docs/devin/SPECS_20261122_11_PRIMARY_SURFACE_FORWARD_DECOUPLING.md"
        Audit = "data/agent-handoff/devin-20261122-11/audit.json"
        Desc = "demo.interview.enabled 활성화 시 /chat 엔드포인트가 인터뷰 디버그 페이지로 강제 포워딩되어 PRIMARY_SURFACE.md 규정을 위반하는 충돌을 제거하고, 정본 /chat은 항상 chat-ui를 반환하도록 고정한다."
    },
    @{
        Id = "12"
        Slug = "chat-controller-route-namespace-unification"
        Title = '4개 컨트롤러의 @RequestMapping("/api/chat") 루트 경로 충돌 해소 및 하위 네임스페이스 통일'
        Dir = "docs/devin/SPECS_20261122_12_CHAT_ROUTE_NAMESPACE_UNIFICATION.md"
        Audit = "data/agent-handoff/devin-20261122-12/audit.json"
        Desc = "ChatApiController, FeedbackController, ChatComposerSupportController, ChatUiHeartbeatController가 동일 /api/chat 루트를 공유하면서 발생하는 매핑 혼선과 예외 핸들러 간섭을 하위 경로 분리로 정돈한다."
    },
    @{
        Id = "13"
        Slug = "model-selection-hierarchy-alignment"
        Title = "DynamicChatModelFactory 모델 선택 우선순위(OAuth Luna/Terra > 유료 API > Gemini > Ollama) 정합성 수립"
        Dir = "docs/devin/SPECS_20261122_13_MODEL_SELECTION_HIERARCHY.md"
        Audit = "data/agent-handoff/devin-20261122-13/audit.json"
        Desc = "사용자 지시 우선순위(1순위 chatgpt-oauth, 2순위 유료 API, 3순위 Gemini, 로컬은 최후 폴백)가 DynamicChatModelFactory 및 ChatApiController에서 무단 재정의되지 않도록 게이트를 일원화한다."
    },
    @{
        Id = "14"
        Slug = "session-race-and-ack-timeout-guard"
        Title = "ChatRunRegistry 3초 클라이언트 ACK 타임아웃 레이스 컨디션 및 세션 조기 증발 방지 게이트"
        Dir = "docs/devin/SPECS_20261122_14_SESSION_RACE_ACK_TIMEOUT.md"
        Audit = "data/agent-handoff/devin-20261122-14/audit.json"
        Desc = "CHAT_RUN_CLIENT_ACK_TIMEOUT_MILLIS(3초) 고정값으로 인해 모바일/네트워크 지연 시 정상 세션이 조기 소멸(run_not_found_or_replaced)하는 결함을 하트비트 기반 동적 수명주기 갱신으로 교정한다."
    },
    @{
        Id = "15"
        Slug = "chat-admission-and-budget-deadlock-prevention"
        Title = "PublicChatAdmissionGuard와 PublicRequestBudgetGuard 동시성 데드락 방지 및 비차단 큐잉"
        Dir = "docs/devin/SPECS_20261122_15_ADMISSION_BUDGET_DEADLOCK.md"
        Audit = "data/agent-handoff/devin-20261122-15/audit.json"
        Desc = "다중 탭/다중 브라우저 또는 서브에이전트 동시 질의 시 입장 임대(Lease)와 예산 가드 간의 락 경합 및 타임아웃 차단 현상을 방지하는 비차단 임대 갱신 설계를 도출한다."
    },

    # [개선점 (Improvements & Performance)]
    @{
        Id = "16"
        Slug = "prompt-builder-ad-hoc-string-elimination"
        Title = "ChatWorkflow 임의 문자열 덧셈(Ad-hoc concatenation) 전면 제거 및 PromptBuilder 표준화"
        Dir = "docs/devin/SPECS_20261122_16_PROMPT_BUILDER_STANDARDIZATION.md"
        Audit = "data/agent-handoff/devin-20261122-16/audit.json"
        Desc = "ChatWorkflow 내 하드코딩된 StringBuilder 및 문자열 조각 덧셈을 PromptBuilder.build(PromptContext) 호출로 전면 전환하여 프로젝트 프롬프트 위생 규칙을 100% 준수하도록 정규화한다."
    },
    @{
        Id = "17"
        Slug = "hybrid-rag-minscore-and-dedup-gate"
        Title = "HybridRetriever 검색 품질 정제(Dynamic minScore 필터링 및 웹 스니펫 정규화/중복 제거)"
        Dir = "docs/devin/SPECS_20261122_17_RAG_MINSCORE_DEDUP.md"
        Audit = "data/agent-handoff/devin-20261122-17/audit.json"
        Desc = "메인 /chat RAG 파이프라인에서 저품질 벡터 청크를 동적 minScore 임계값으로 차단하고, 중복 URL 및 유사 텍스트를 클러스터링하여 LLM 입력 토큰 낭비와 환각을 원천 방지한다."
    },
    @{
        Id = "18"
        Slug = "sse-reconnect-and-partial-stream-recovery"
        Title = "Last-Event-ID 기반 SSE 네트워크 단절 시 스트림 무손실 재연결(Partial Stream Recovery) 규격"
        Dir = "docs/devin/SPECS_20261122_18_SSE_STREAM_RECOVERY.md"
        Audit = "data/agent-handoff/devin-20261122-18/audit.json"
        Desc = "브라우저 백그라운드 전환이나 일시적 네트워크 순단 시 Last-Event-ID를 통해 서버의 버퍼링된 토큰 링버퍼에서 유실 구간만 즉시 이어받는 스트림 복구 프로토콜을 구현한다."
    },
    @{
        Id = "19"
        Slug = "markdown-latex-rendering-performance-diet"
        Title = "chat.js 스트리밍 청크 수신 시 전체 마크다운/KaTeX 재렌더링 병목 해소(Incremental Chunk Rendering)"
        Dir = "docs/devin/SPECS_20261122_19_MARKDOWN_LATEX_PERFORMANCE.md"
        Audit = "data/agent-handoff/devin-20261122-19/audit.json"
        Desc = "토큰 수신 시마다 전체 본문을 innerHTML과 KaTeX로 전체 재파싱하여 브라우저 프레임 드랍을 일으키는 문제를 가상 DOM 및 디바운스 증분 렌더러(Incremental Chunk Renderer)로 최적화한다."
    },
    @{
        Id = "20"
        Slug = "primary-surface-health-and-diagnostic-dashboard"
        Title = "/chat 상단에 실시간 모델 상태, RAG 지연시간, 백엔드 건전성 인디케이터 배지 연동"
        Dir = "docs/devin/SPECS_20261122_20_PRIMARY_SURFACE_HEALTH_BADGE.md"
        Audit = "data/agent-handoff/devin-20261122-20/audit.json"
        Desc = "사용자와 면접관이 /chat 접속 시 현재 활성화된 LLM 모델, 임베딩 백엔드 상태, RAG 검색 평균 레이턴시를 한눈에 볼 수 있는 경량 상태 표시 배지 UI를 구현한다."
    }
)

$briefs = @(foreach ($t in $tasks) {
    $briefName = "PASTE_DEVIN_20261122_$($t.Id)_$($t.Slug).txt"
    $briefPath = Join-Path $briefDir $briefName

    $content = @"
@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency @demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption @demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context @demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis @search-zero-result-recovery @safe-source-edit @compile-verify-smoke @start-rag-reload @positive-negative-neutral-judge @SKILL.md
# PASTE_DEVIN_20261122_$($t.Id)_$($t.Slug)
- Project Root: $repo
외부 API: 0회 (실호출 0)
ledger: data\agent-handoff\devin-20261122-$($t.Id)-$($t.Slug)\

## 0. 한 줄 목표
$($t.Title)

## 📌 필수 불변 앵커 (문서 미열람 환각 방지 타점)
- [VERIFY_TRUTH] 현재 경로와 소유자를 확인한다. 사양 후보와 제품 검증 결과를 구분하고, 미실행 확인은 NOT_RUN과 이유를 명시한다.
- [SINGLE_TURN_AUTO] 사용자는 1턴만 발화 후 부재하므로 중간 질문/확인/선택지 카드 제시 절대 금지.
- [GIT_LOCAL_FIRST] git push/pull/fetch/merge/rebase/reset/clean 및 git add -A 전면 금지.
- [SECRETS_NEVER] .env*/.secrets*/auth.json/토큰·비밀값은 열람·출력·로그·커밋 전면 금지.

수정 허용: $($t.Dir), $($t.Audit)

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

$pathOwners = @{}
$overlapTasks = @{}
foreach ($brief in $briefs) {
    foreach ($path in @($brief.Brief, (Join-Path $repo $brief.Spec), (Join-Path $repo $brief.Audit))) {
        $fullPath = [IO.Path]::GetFullPath($path)
        if ($pathOwners.ContainsKey($fullPath)) {
            $overlapTasks[$pathOwners[$fullPath]] = $true
            $overlapTasks[$brief.Id] = $true
        } else {
            $pathOwners[$fullPath] = $brief.Id
        }
    }
}

if ($Preview -or $overlapTasks.Count) {
    $previewTasks = @(foreach ($brief in $briefs) {
        $reason = if ($overlapTasks.ContainsKey($brief.Id)) {
            'fleet_path_overlap'
        } else {
            Get-BriefConflict -Brief $brief
        }
        $status = if ($reason) { 'REJECTED' } else { 'READY' }
        $brief | Select-Object *, @{Name = 'Status'; Expression = { $status } },
            @{Name = 'Reason'; Expression = { $reason } }
    })
    $conflicts = @($previewTasks | Where-Object Status -eq 'REJECTED').Count
    [pscustomobject]@{ Submitted = 0; Conflicts = $conflicts; Tasks = $previewTasks } | ConvertTo-Json -Depth 5
    if ($conflicts) { exit 1 }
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
        $conflict = Get-BriefConflict -Brief $brief -RequireExisting
        if ($conflict) {
            [pscustomobject]@{ Status = 'REJECTED'; Reason = $conflict; RunId = '' }
        } else {
            $reply = @(python -X utf8 -B $sub submit-brief $brief.Brief)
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

$unresolved = @($results | Where-Object Status -in @('REJECTED', 'UNKNOWN', 'NOT_SUBMITTED')).Count
[pscustomobject]@{
    Requested = $briefs.Count
    Queued = @($results | Where-Object Status -eq 'QUEUED').Count
    Started = @($results | Where-Object Status -eq 'STARTED').Count
    Existing = @($results | Where-Object Status -eq 'EXISTING').Count
    Unresolved = $unresolved
    Tasks = $results
} | ConvertTo-Json -Depth 5
if ($unresolved) { exit 1 }
