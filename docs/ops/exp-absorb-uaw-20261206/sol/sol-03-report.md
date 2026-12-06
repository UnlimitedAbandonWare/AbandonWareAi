# SOL 6.2 Session 3 · `/chat` 경험 재사용과 컨텍스트 오염 방어 설계

**실호출 0 · 비밀 열람 0 · 이 세션의 제품 소스 diff 0 · Gradle 0 · 이 세션 종료 시 보유 lease 0**

경험은 `/chat`에서 **이미 허용된 실행 후보의 순서를 조정하는 열거형 힌트**로 사용한다. 첫 적용점은 관계 증거 탐색에서 현재 요청의 출처 후보를 고르는 `ChatRelationEvidenceStep.queries`다. 기본 라우트가 `DIRECT_ANSWER`이거나 사용자가 검색을 금지한 요청은 경험 저장소 호출 전에 종료한다. 대화 정정은 경험 기능과 독립적으로 처리한다. 같은 정정 경계를 검색 앵커, 과거 증거, 히스토리, 요약에 적용해야 검색 단계에서 버린 가정이 프롬프트에서 되살아나는 일을 막을 수 있다. [SearchDecisionService.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java:526) · [ChatRelationEvidenceStep.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java:145) · [ChatWorkflow.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3344)

기준은 이 스레드에서 확인한 작업 트리 `d325a1e2d00e`의 Java·Python 소스다. 아래 새 타입, 임곗값, 예산 및 수락 조건은 구현 제안이다. 운영 JAR의 동작은 `NOT_RUN`이다.

## 1. 경험 가치 평가와 원본 중복 제거

### 현재 소스에서 재사용할 부분

| 현재 소유자 | 관측한 동작과 설계 연결점 |
|---|---|
| `git_experience_recall.recall` | Git·저널·memsync를 모아 소스 상태, 경로, 키워드, 시간 순으로 랭킹한다. 연결된 커밋의 상태를 해석하는 경로가 있으므로, 원본 추적 관계를 여기서 보존해 정제기에 넘길 수 있다. [git_experience_recall.py](/C:/AbandonWare/demo-1/demo-1/src/scripts/git_experience_recall.py:114) · [랭킹과 합류](/C:/AbandonWare/demo-1/demo-1/src/scripts/git_experience_recall.py:211) |
| `trace_reuse_index.lookup_reusable_trace` | 목표·문맥·수락 조건·허용 경로, 현재 파일 SHA-256과 결과 산출물을 대조한다. 결과의 정규 JSON 해시까지 일치해야 하며, 정확히 일치하는 읽기 전용 단일 결과에 `DIRECT_REUSE`를 부여한다. 이 영수증을 검증 입력으로 쓴다. [trace_reuse_index.py](/C:/AbandonWare/demo-1/demo-1/src/scripts/orch/trace_reuse_index.py:183) · [직접 재사용 판정](/C:/AbandonWare/demo-1/demo-1/src/scripts/orch/trace_reuse_index.py:387) |
| `tool_learning_rag.merge_lessons` / `cmd_query` | 교훈을 과제·도구·토큰 유사도로 묶고 보고 출처를 보존한다. 조회는 텍스트 점수로 랭킹한다. 유사 문구는 후보를 모으는 데 사용하고, 검증 표본 수는 원본을 해석한 뒤 계산한다. [tool_learning_rag.py](/C:/AbandonWare/demo-1/demo-1/src/scripts/tool_learning_rag.py:506) · [조회](/C:/AbandonWare/demo-1/demo-1/src/scripts/tool_learning_rag.py:857) |
| `dot_tool_pick.pick` | 정적 매처가 추천 후보 집합을 만든다. 정제 점수는 이미 일치한 후보의 동점 해소에 연결한다. 명령 실행, 권한 부여, 새 후보 등록은 기존 소유자가 결정한다. [dot_tool_pick.py](/C:/AbandonWare/demo-1/demo-1/src/scripts/dot_tool_pick.py:3425) · [정적 후보 생성](/C:/AbandonWare/demo-1/demo-1/src/scripts/dot_tool_pick.py:3480) |

### Root Provenance Deduplication

경험 하나에 **문제 상황 → 유효 정보 탐색 → 전략·도구 선택 → 중간 확인 → 실패 복구·전환 → 최종 검증 → 적용 조건 → 제외 조건**을 기록한다. 운영용 내보내기에는 이 중 열거형 전략, 적용·제외 조건, 소스 지문, 검증 통계만 싣는다.

1. **원본은 검증 가능한 실행으로 식별한다.** `rootId = SHA256(canonical(version, repoId, authorityNamespace, canonicalExecutionId, validatedReceiptDigest))`. `canonicalExecutionId`는 실행 원장이나 검증 영수증으로 확인한다. 커밋·저널·memsync·검토 보고서가 같은 실행으로 연결되면 모두 같은 원본의 별칭이다. 검증 실행으로 이어지지 않는 커밋은 개발 참고에 쓸 수 있다.
2. **실행 내 주장과 독립 실행 수를 구분한다.** 한 실행의 `전략 적용 PASS`와 `선행 실패 REFUTE`는 각각 `(rootId, claimKind, conditionKey, contractDigest)`로 남긴다. 해당 원본은 같은 전략·동일 수락 계약의 통계에 한 번 기여한다. 여러 에이전트가 같은 결과를 재요약하거나 같은 영수증을 다시 가져오면 표본 수는 그대로다. 별개 실행이라도 입력·환경·검증 결과를 공유하는 재생은 동일 검증군으로 묶는다.
3. **유사성은 후보 발견에 쓴다.** 같은 문구, 같은 커밋 SHA, 같은 결과 문자열만으로 원본을 병합하거나 독립 실행으로 인정하지 않는다. 출처 링크 누락, 순환, 영수증 불일치, 같은 주장에 대한 상충 판정은 `REVIEW_ONLY`다. 재현된 반례는 별도 가드로 남겨 조건이 일치할 때 우선 적용한다.
4. **현행 소스 적합성은 자격 조건이다.** 검증 당시의 저장소 상대 경로·원본 바이트 SHA-256·완전 수식 클래스명·메서드 JVM 디스크립터·검증 계약 버전을 승인 대상 빌드와 대조한다. 파일 해시만 일치하고 심볼이나 계약이 다르거나, 심볼만 살아 있고 구현 해시가 달라지면 제품 적용은 `QUARANTINED`다. 관련 파일을 바꾼 뒤 동일한 심볼에서 재검증했을 때 새 버전으로 복귀할 수 있다. 이 대조에는 실제 빌드에 들어간 바이트를 사용한다. 현재 작업 트리나 HEAD만으로 배포 빌드의 적합성을 추정하면 안 된다.

### 8요소 점수

`clip01(x)`는 `[0, 1]` 포화 함수다. 수치는 최초 실험값이다. 요청별 유사도 `L`은 허용된 구조화 특성의 일치도로 계산하고, 엔터티명·사용자 원문·URL은 특징에 포함하지 않는다.

| 요소 | 정의 |
|---|---|
| `V` 검증 신뢰도 | `(2v₀ + Σwᵢ·PASSᵢ) / (2 + Σwᵢ)`를 사용한다. 합에는 귀속 가능한 유효 판정만 넣고 `wᵢ`는 판정 등급과 시간 감쇠를 곱한다. `v₀` 예시는 독립 검증 영수증 `0.95`, 재현 가능한 단일 검증 `0.75`다. 자체 보고만 있는 항목은 제품 승격 자격이 없다. |
| `R` 재현성 | `(1 + p) / (2 + p + f)`. `p`, `f`는 동일 계약을 독립 입력·실행에서 재현한 감쇠 후 성공·실패 수다. 같은 원본에서 파생된 요약은 추가 표본을 만들지 않는다. |
| `S` 현재 소스 적합성 | 파일 바이트·심볼·계약·빌드가 전부 일치하면 `1`, 제품 적용 자격을 입증할 수 없으면 `0`이다. |
| `F` 사용 빈도 대비 효율 | `1 − 0.65 × N/(N+8) × (1−E)`. `N`은 최근 30일 유효 적용 수다. `E = (1 + Σeᵢ)/(2+N)`이며 `eᵢ`는 검증 품질 하한을 만족한 적용에서 예산 대비 절감한 지연·호출·토큰을 사전 고정 비율로 합친 값이다. 절감 근거가 없는 적용은 유효 절감 표본에서 제외하며 관측 누락률을 따로 기록한다. |
| `I` 개선 효과 | `clip01(0.5 + 0.5 × mean(clip(ΔJ/0.25, −1, 1)))`. `ΔJ`는 동일 입력·예산으로 짝지은 비교에서 얻은 주장 검증·출처 충족 점수의 차이다. 비교 표본이 없으면 `0.5`로 두어 재평가에는 남기고 제품 적용은 보류한다. |
| `A` 적용 범위 | 표면·라우트·단계·발동 사유·대상 계약에 정확히 맞으면 `1`, 별도 검증을 거친 일반화 범위는 `0.75`, 불일치는 `0`이다. 허용 범위가 넓다는 이유로 가점을 주지 않는다. |
| `C` 도구 비용 | `clip01(0.50×calls/callCap + 0.30×ms/msCap + 0.20×tokens/tokenCap)`. 종류별 허용량 초과는 점수 계산 전에 차단한다. 금지된 비용 단위는 관측치 `0`만 허용한다. |
| `K` 실패 위험 | `max(정책상 위험 하한, (1+f)/(5+p+f))`. 인증·범위·출처 귀속 위반과 일치하는 검증된 반례에는 점수보다 강한 차단 규칙을 적용한다. |

```text
D = 2^(−마지막 적격 검증 이후 일수 / 90)

Score = 100 × L × S × D × [
    0.22V + 0.14R + 0.12F + 0.22I
  + 0.14A + 0.08(1−C) + 0.08(1−K)
]

제품 적용 후보
  검증 원본 확인 ∧ 현재 빌드 적합 ∧ 요청 범위 일치 ∧ 해당 반례 없음
  ∧ V ≥ .75 ∧ I ≥ .55 ∧ K ≤ .40 ∧ Score ≥ 72
```

산식 예시에서 동일한 독립 성공 2건과 검증 경과 7일을 두고, 저빈도·고효율 사례(`N=1`, `E=.85`, `I=.90`, `C=.20`)는 **86.11점**, 고빈도·저효율 사례(`N=40`, `E=.15`, `I=.58`, `C=.75`)는 **70.16점**이다. 동일한 고가치 사례도 소스가 드리프트하면 **0점**이다. 이 수치는 제품 성능 측정값이 아니다.

### Python 구현 시그니처

공통 정제 로직을 제안 파일 `scripts/orch/experience_policy.py`에 두고 기존 도구가 호출한다. `trace_reuse_index`의 검증 계약과 `recall`의 기존 반환 형식은 호환한다.

```python
@dataclass(frozen=True)
class SourceBinding:
    repo_path: str
    file_sha256: str
    binary_class_name: str
    method_descriptor: str  # name + JVM descriptor
    contract_version: int

@dataclass(frozen=True)
class ExperienceClaim:
    root_id: str
    claim_kind: Literal["STRATEGY", "REFUTE"]
    condition_key: str
    contract_digest: str
    strategy_code: str
    source_bindings: tuple[SourceBinding, ...]
    verification: VerificationReceipt
    applicability: Applicability

def resolve_root(receipt: OriginReceipt, *, lineage: ProvenanceIndex) -> RootResolution: ...
def deduplicate_claims(rows: Iterable[ExperienceClaim]) -> DedupResult: ...
def verify_source(bindings: Sequence[SourceBinding],
                  build: BuildSourceManifest) -> SourceFit: ...
def score_experience(claim: ExperienceClaim, stats: ExperienceStats, *,
                     request: StrategyFeatures, now: datetime) -> ScoreCard: ...
def publish_chat_snapshot(claims: Sequence[ExperienceClaim],
                          build: BuildSourceManifest, *,
                          destination: Path, now: datetime) -> PublishResult: ...
```

`git_experience_recall.recall`에서는 소스별 행 합류 후 랭킹 전에 검증 가능한 원본 링크를 해석한다. `tool_learning_rag.merge_lessons`는 텍스트 군집 내에서도 검증 원본별 대표 판정과 보고 횟수를 따로 센다. `trace_reuse_index`는 정규 결과 검증을 통과한 영수증을 제공하고, `dot_tool_pick.pick`은 정적 매처 후보 안에서만 캐시된 정제 점수를 사용한다. `/chat` 번들 생성은 명시적 오프라인 명령으로 두고 기존 `--query`와 집계 명령의 부작용을 늘리지 않는다. [git_experience_recall.py](/C:/AbandonWare/demo-1/demo-1/src/scripts/git_experience_recall.py:275) · [trace_reuse_index.py](/C:/AbandonWare/demo-1/demo-1/src/scripts/orch/trace_reuse_index.py:272) · [tool_learning_rag.py](/C:/AbandonWare/demo-1/demo-1/src/scripts/tool_learning_rag.py:506) · [dot_tool_pick.py](/C:/AbandonWare/demo-1/demo-1/src/scripts/dot_tool_pick.py:3480)

## 2. REM에서 `/chat` 실행 전략으로 연결

### 삽입 위치와 0회 보장

`ChatApiController`의 sync·stream 경로는 모두 `ChatService.continueChat`으로 합류한다. 경험 후보 선택은 컨트롤러의 검색 판정이나 prefetch에 붙이지 않고, `ChatWorkflow.continueChatInRequestContext`의 **현재 정책으로 초기 증거를 확보한 뒤, 기존 관계 탐색을 실행하기 직전**에 둔다. 이 위치에서 현재 요청의 실제 증거 부족 여부를 관찰할 수 있고, sync와 stream에서 같은 계약을 사용한다. [ChatApiController.java · stream](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/api/ChatApiController.java:4082) · [sync](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/api/ChatApiController.java:6768) · [ChatService.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatService.java:71) · [ChatWorkflow.java · 초기 증거](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3093) · [관계 탐색](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3482)

`decideForPublicChatSurface`는 기본 답변 라우트에 표면 정책으로 검색을 덧붙일 수 있다. 최종 `route()`가 `LITE_RAG`인지로만 게이트를 열면 기본 직접 답변도 경험 조회에 들어간다. `SearchDecisionService` 내부에서 이미 계산한 **기본 라우트**를 분기 직전에 보존해 workflow로 전달한다. 구조화된 요구가 별도로 라우트를 승격하는 경우에도 기본 라우트가 `DIRECT_ANSWER`이면 경험 조회는 0회다. [DynamicRagRoutePolicy.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/gptsearch/decision/DynamicRagRoutePolicy.java:52) · [SearchDecisionService.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java:530) · [기본 라우트 이후 승격](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java:557)

```java
// SearchDecisionService. 기존 메서드는 이 변형의 effective()로 위임한다.
public record PublicChatDecision(
        SearchDecision effective, DynamicRagRoute baseRoute) {}

public PublicChatDecision decideForPublicChatSurfaceWithBase(
        String query, SearchMode mode, Integer topK);

// com.example.lms.service.experience. 요청마다 최대 한 번 소비한다.
enum StrategyHint { PREFER_CORROBORATED_RELATION_ANCHOR }

record RecallFeatures(
        DynamicRagRoute baseRoute, DynamicRagRoute effectiveRoute,
        CapabilityStage stage, StruggleReason struggle,
        ScopeKind scopeKind, String strategyContractVersion) {}

interface ChatExperiencePolicy {
    Optional<ExperienceSelection> select(RecallFeatures features, long deadlineNanos);
    void observe(ExperienceOutcome terminal);
}

// com.example.lms.service.rag.graph.reasoning.ChatRelationEvidenceStep
public List<Content> expand(
        String question, String citationQuery, List<Content> input,
        List<String> officialHosts, RagEvidenceAttributionService attribution,
        long availableMillis, Optional<StrategyHint> hint);

static Queries queries(
        List<RagEvidenceMetadata> evidence, List<String> officialHosts,
        Optional<StrategyHint> hint);
```

`decideForPublicChatSurfaceWithBase`는 라우팅을 한 번 수행한다. 현행 분기 반환값마다 같은 호출에서 계산한 `base.route()`를 함께 반환하고 기존 반환 API를 유지한다. workflow에서 기본 라우트가 확인되지 않는 경로는 경험 선택을 건너뛴다.

1. **조회 전 게이트.** 현재 원문에서 기존 인사·self-contained 판정을 사용한다. 기본·유효 라우트 중 하나가 `DIRECT_ANSWER`이거나, 인사·입력만으로 끝나는 번역·요약이거나, 현 턴 정책이 `no-search`, 비공개 범위, 민감 정보, 엄격한 증거·출력 계약, strict 모델 선택을 요구하면 즉시 종료한다. 초기 버전에서 명시적 정정을 처리 중이거나 이전 앵커가 거부된 턴도 경험 적용을 건너뛴다. 이 분기까지는 저장소 접근, 후보 조회, Python 실행, 임베딩, 네트워크 요청, 경험 피드백 생성이 전부 **0회**다. 기존 `/chat` 검색 여부는 현행 정책이 판정한다. [SearchDecisionService.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java:614) · [ChatApiController.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/api/ChatApiController.java:7405)
2. **복합도와 실제 부족의 교집합.** 관계·비교·복구 요청이라도 초기 증거에 요청 계약을 충족하는 자료가 있으면 조회하지 않는다. 기존 관계 단계가 현재 증거에서 `hasPublicEvidenceGap()`을 확인한 경우에만 첫 전략을 조회한다. workflow는 조회 슬롯과 정책 스냅샷을 전달하고, `expand`에서 부족 확인 직후 슬롯을 소비하는 방식으로 구현한다. 제시한 `expand(..., Optional<StrategyHint>)` 형태는 호출자가 부족 판정을 공유할 수 있을 때 사용한다. 판정 중복을 피하는 실제 연결에는 끝 인자를 `Supplier<Optional<StrategyHint>> hintIfNeeded`로 받아 `queries` 직전에 한 번 평가한다. 갱신된 승인 스냅샷의 버킷에서 최대 16개를 평가하고 힌트 하나를 선택한다. 최초 조회 예산은 2ms이며, 만료·누락 시 기존 순서를 사용한다. [ChatRelationEvidenceStep.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java:70) · [증거 부족 판정](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java:96)
3. **적용은 현재 출처의 순위에 한정한다.** `PREFER_CORROBORATED_RELATION_ANCHOR`는 `queries`가 현재 요청에서 이미 승인한 후보 중 서로 다른 정규 공개 locator가 같은 앵커를 뒷받침하는 후보를 우선한다. 명시적으로 지정한 출처·호스트가 우선한다. 동점이면 기존 순서다. `SelfAskSearchBudget.tryRelationPair`를 지난 뒤 기존 `SUPPORT`·`REFUTE` 쌍을 한 번 제출한다. 경험에서 검색어, 도메인, 문서, 인용문을 가져오는 경로는 없다. 힌트가 실제 선택을 바꾼 경우에만 `APPLIED`를 기록한다. [ChatRelationEvidenceStep.java · 쌍 예산](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java:103) · [현재 출처 선택](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java:145)
4. **복구 힌트는 복구 단계가 소유한다.** 이후 복구 전략을 열 때는 `ChatSearchRescueRouter`의 `Attempt`와 실제 부족 사유를 입력으로 사용한다. `EMPTY`는 실행·완료 확인과 결과 0건, `VERIFICATION_INSUFFICIENT`는 결과가 있으나 현재 계약 불충족, `TIMEOUT`은 시한 종료로 구분한다. 초기 rollout에서 경험은 복구 공급자를 선택하지 않는다. `401/403/429` 동일 시도 재실행 금지, 런타임 쿨다운, 취소, 사용자 제한, 요청 예산이 점수에 앞선다. `FailurePatternOrchestrator.inspectCooldown`은 현재 가용성 신호로, `recentMatchesSince`는 진단 단서로 쓴다. 세션·시각이 같다는 이유만으로 특정 적용의 실패 라벨을 부여하지 않는다. 현재 workflow의 `searchGemini` 호출에서는 `search(..., null)` 형태로 Grok 백엔드를 넘기므로 이 호출을 Grok failover 근거로 해석할 수 없다. [ChatWorkflow.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3608) · [ChatSearchRescueRouter.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatSearchRescueRouter.java:85) · [FailurePatternOrchestrator.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/ai/abandonware/nova/orch/failpattern/FailurePatternOrchestrator.java:180)

**공개 경계.** `ExperienceSelection`은 요청 내부의 실행 제어 객체다. `Content`, `PromptContext`, `PreparedContextPacket`, 검색 공급자 입력, citation ledger, SSE로 직렬화할 수 없는 타입으로 둔다. 이로써 내부 경험에 `[W1]` 같은 공개 인용 마커를 부여할 데이터 흐름이 사라진다. 승인된 현재 출처는 기존 증거 귀속과 공개 인용 경로를 탄다. 원시 검색 문서·쿼리·트레이스·경험 원본 ID는 공개 DTO에 전달하지 않는다. 경험 처리를 공개 실행 트레이스에 후속 표시할 경우에도 `checked`, `applied`, 고정 reason code, 횟수만 명시적 허용 목록에 넣고 관측된 단계만 표시한다. [ChatPromptContextStep.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatPromptContextStep.java:53) · [AnswerExecutionTrace.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/dto/AnswerExecutionTrace.java:376) · [ChatWorkflow.java · 공개 응답 경계](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:6550)

## 3. 장기 대화의 정정·실패·압축 오염 방어

### 3.1 `FollowUpTopicCarryoverHelper`에서 현재 정정을 먼저 해석한다

현재 `resolveEffectiveCarrySubject`는 명시적 주제 교정을 우선하며, 과거 `recentUserCorrection`도 처리한다. 한편 컨트롤러의 `resolvePrefetchAnchorSubject`는 별도로 과거 이력을 스캔하고, `ChatWorkflow`는 그 검색 앵커와 별개로 `memoryCtx`, `historyStr`, `lastAnswer`를 구성한다. 따라서 **앵커 수정 한 곳만으로는 오래된 프롬프트 문맥까지 차단할 수 없다.** [FollowUpTopicCarryoverHelper.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/FollowUpTopicCarryoverHelper.java:663) · [ChatApiController.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/api/ChatApiController.java:1351) · [ChatWorkflow.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3344)

```java
// FollowUpTopicCarryoverHelper
public enum CorrectionKind {
    NONE, SUBJECT_REPLACEMENT, REJECT_UNRESOLVED, CONSTRAINT_REPAIR, TOPIC_RESET
}

public record TurnCorrection(
        CorrectionKind kind, String replacement, String excluded,
        Set<ConstraintField> supersededFields) {}

public static TurnCorrection correctionOf(String currentUserText);

static List<ChatHistoryService.RecentHistoryTurn> filterHistoryForContext(
        List<ChatHistoryService.RecentHistoryTurn> history,
        ContextBoundary boundary);

// 같은 package의 서버 내부 타입
record ContextBoundary(
        Long currentUserMessageId, Long subjectBoundaryMessageId,
        TurnCorrection current, Set<ConstraintField> supersededFields) {}
```

- **`A 말고 B로`**는 기존 `QueryTypeHeuristics.explicitSubjectCorrection`이 해석한 `subject`·`excluded`·`facet`을 재사용한다. 대상 교체와 출력 형식 교체를 구분한다. `표 말고 목록으로`는 형식만 교체한다. 주제 `B`가 확인되면 현재 검색·증거 범위는 `B`로 설정하고, 과거 `A`는 자동 검색 앵커나 근거에서 제외한다. `B` 입력에 정책상 검색이 허용될 때 기존 검색 경로로 진행한다. [QueryTypeHeuristics.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/util/QueryTypeHeuristics.java:262) · [KoreanDiscourseRepairAnalyzer.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/gptsearch/decision/KoreanDiscourseRepairAnalyzer.java:138)
- **`아니 그게 아니라`, `정정`**에 대체 대상이 없으면 `REJECT_UNRESOLVED`로 처리한다. 현재 턴에서 과거 주제 자동 상속과 이전 증거 자동 재사용을 중단한다. 최신 사용자 절에서 안전한 참조 해석이 가능한 경우에만 기존 참조 경로를 사용하고, 미해결이면 짧은 확인 응답으로 끝낸다. 명시적 인용, 번역 대상, 코드 블록 안의 표현은 정정 명령으로 처리하지 않는다.
- **경계는 검색 전과 문맥 조립에서 모두 사용한다.** 컨트롤러의 prefetch 앵커 판정에서 현재 정정을 먼저 처리한다. workflow의 `resolvePriorWebEvidence`와 `continuedWebQuery` 사용 전에도 확인해, 경계보다 오래된 `originUserMessageId`의 검색 증거가 다시 들어오지 않게 한다. 최근 히스토리와 `lastAnswer`를 같은 정제 목록에서 파생한다. 정정이 활성화된 경우 계보가 확인되지 않은 문자열 이력 및 `getLastAssistantMessage`의 우회 읽기를 억제한다. 원문 대화와 감사용 이력은 보존한다. [ChatRunRegistry.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/chat/ChatRunRegistry.java:692) · [ChatWorkflow.java · 이전 증거 판정](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:1700) · [히스토리 조립](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3367)

**다음 턴에도 같은 경계를 유지한다.** `ActiveConversationTopic`의 기존 사용자 메시지 ID 경계와 `ChatHistoryServiceImpl.updateRollingSummary`의 `lastMessageId` 워터마크를 사용한다. 제안하는 `RollingSummarySnapshot`의 선택 필드는 `Long subjectBoundaryMessageId`와 `int contextPolicyVersion`이다. 주제 교체 이후 첫 갱신은 이전의 자유형 요약을 합치지 않고 경계 이후에 승인된 메시지로 요약·앵커·중요 문장을 재구성한다. 필드 정정은 같은 필드의 이전 값만 무효화하며, 검증된 사용자 제약은 종류별로 유지한다. 아직 재구성되지 않은 요약은 해당 범위에서 주입하지 않는다. `MemoryHandler`가 출력하는 요약·앵커·중요 문장 모두 같은 경계 검사를 거친다. 워터마크는 세션과 메시지 ID에 귀속하고 늦게 마친 답변이 더 최신 경계를 덮지 못하게 한다. [ActiveConversationTopic.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ActiveConversationTopic.java:50) · [ChatHistoryServiceImpl.java · 요약 병합](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatHistoryServiceImpl.java:718) · [현재 스냅샷](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatHistoryServiceImpl.java:1312) · [MemoryHandler.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/handler/MemoryHandler.java:103)

### 3.2 실패 메시지는 예산 검사 전에 제외한다

현재 `isFailureOrBlankSentinel`은 일부 부분 문자열을 검사한다. 사용자가 오류 문구를 인용한 질문이나 정상 답변에 포함된 오류 분석까지 걷어내지 않도록 **서버가 확인한 assistant 종료 유형**을 우선하고, 구형 데이터에는 전체 응답 형태가 알려진 오류·검증 유보·빈 본문 알림과 일치하는 경우에 한정한 검사기를 쓴다. 제외한 assistant에 붙은 user 질문은 사용자 발화로 남길 수 있다. 실패 원인은 내부 상태 코드로 접고 개인 사실·요약·RAG 근거로 승격하지 않는다. [FollowUpTopicCarryoverHelper.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/FollowUpTopicCarryoverHelper.java:488) · [ChatHistoryServiceImpl.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatHistoryServiceImpl.java:967)

```java
// ChatConversationContext. 기존 생성자와 fit 시그니처는 유지한다.
ChatConversationContext sanitizeForTurn(
        ContextBoundary boundary, ConversationTurnStatusLookup statuses);

List<ChatMessage> fit(
        List<ChatMessage> messages, int contextIndex, PromptContext prompt,
        PromptBuilder builder, int cap, int output,
        FitContract contract);

record FitContract(
        ContextBoundary boundary, ReferenceMessageRole referenceRole,
        ProtectedEvidence protectedEvidence) {}
```

- `ChatWorkflow`는 사용자 범위와 모드를 확인한 뒤 최초 `interpretationHistory()`, `memoryText()`, `roleMessages()` 전에 `sanitizeForTurn`의 결과를 사용한다. 기본 `/chat` DB 이력도 동일한 정제 규칙을 적용한다. `Turn`에 ID·역할 판정이 없는 명시적 컨텍스트는 확인 가능한 범위만 사용하고, 정정 경계와 연결이 불명확한 요약 전체는 보류한다. G2·Meta Focus의 기존 음성·역할 문맥은 각각의 호출 계약으로 유지한다. [ChatWorkflow.java · 초기 이력](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:2025) · [ChatConversationContext.java · 데이터 계약](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatConversationContext.java:7) · [해석과 프롬프트 투영](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatConversationContext.java:68)
- `fit`은 정제 결과로 문맥 슬롯을 **첫 예산 비교 전에** 재구성한다. 기존 코드는 한도 초과 루프 안에서만 재구성하며, workflow도 확인된 모델 한도가 있을 때만 `fit`을 부른다. 이 때문에 정제는 앞단에서도 필수다. 압축 순서는 자유형 요약·비필수 관련 이력·오래된 최근 발화·선택적 증거다. 시스템 정책, 최신 사용자 원문, 현재 제약, 기존 사용자 선호의 메시지 역할, 보호 출처·반례는 별도로 예산을 예약한다. 감소할 때마다 `PromptBuilder`로 다시 렌더링하고 최종 바이트를 검사한다. 보호 데이터만으로 한도를 넘으면 명시적 컨텍스트 한도 실패나 기존 검증 유보 경로를 사용한다. [ChatConversationContext.java · 기존 fit](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatConversationContext.java:95) · [ChatPromptMessageStep.java · 메시지 권한과 순서](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatPromptMessageStep.java:88) · [ChatWorkflow.java · 호출 조건](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:4355)

### 3.3 `DynamicContextCompressor.composeForPrompt`에서 출처와 반례의 보존 여부를 검증한다

기존 압축기는 선택 결과에 `REFUTE`가 하나도 없으면 한 건을 교체 삽입한다. 그다음의 본문 잘라내기는 일반 앵커 중심이고, workflow는 압축 뒤 공식 출처 범위를 다시 필터링한다. 현재 라우트의 특정 관계를 반박하는 구절, 해당 출처·리비전, 최종 프롬프트의 같은 마커를 묶어서 검증해야 한다. [DynamicContextCompressor.java · REFUTE 보강](/C:/AbandonWare/demo-1/demo-1/src/main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:831) · [본문 압축](/C:/AbandonWare/demo-1/demo-1/src/main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:908) · [ChatWorkflow.java · 후속 필터](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3538)

```java
// DynamicContextCompressor
public PromptContextComposition composeForPrompt(
        String query, List<Content> webDocs, List<Content> ragDocs,
        ProtectedEvidence protection);

public record EvidenceIdentity(
        String sourceId, long revision, String locator, String chunkId,
        Direction direction, String obligationId) {}

public record RequiredPassage(
        EvidenceIdentity identity, int startCodePoint, int endCodePoint,
        String spanSha256) {}

public record ProtectedEvidence(
        Set<EvidenceIdentity> requiredSources,
        List<RequiredPassage> requiredPassages,
        int minDistinctCitableLocators, int availableInputBytes) {}

public PreservationCheck verifyPreserved(
        ProtectedEvidence expected, List<Content> scopedWeb, List<Content> scopedRag);
```

1. **승인 후 예약.** 현재 요청의 출처·범위 검사를 통과한 입력에서만 보호 집합을 만든다. 필수 locator, 기존 교차검증 출처 하한, 현재 관계·주장별로 검증기가 사용할 반대 구절을 예약한다. `relation_direction=REFUTE`만으로 구절의 관련성이나 반증 성공을 확정하지 않는다.
2. **예약 후 압축.** 보호된 항목을 먼저 선택하고 여유 슬롯에 기존 점수와 `AnchorProbeHandler`를 사용한다. 보호 구절은 출처·리비전·locator·chunk·방향과 함께 원문 구간을 유지한다. 인용 ID가 같아도 `SUPPORT`와 `REFUTE`는 방향·주장 키를 포함해 유지한다. 비교에는 원문 구간 해시를 사용하고 마커는 기존 귀속 단계에서 부여한다. 같은 텍스트의 출처 정체성을 고려하는 현행 `dedupKey`에 관계 방향을 포함시키면 된다. [DynamicContextCompressor.java · 선택](/C:/AbandonWare/demo-1/demo-1/src/main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:315) · [dedupKey](/C:/AbandonWare/demo-1/demo-1/src/main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:2241)
3. **최종 투영에서 재검증.** 비활성화·예외·정상 압축 모두 승인된 입력 위에서 동작하게 한다. workflow는 post-compression 필터 뒤, 그리고 `PreparedContextPacket`이 최종 선택되는 지점에서 보호 조건을 확인한다. 조건이 깨지면 같은 범위를 통과한 원본에서 보호 구절을 복원할 수 있다. 복원해도 토큰 예산이나 출처 의무를 충족하지 못하면 해당 주장에 현재 증거 유보 경로를 사용한다. 현재 사용자 제약은 문서와 분리해 기존 사용자·정책 메시지에서 보존한다. [ChatWorkflow.java · 후보 채택](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3542) · [최종 패킷 선택](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3968) · [ChatPromptMessageStep.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatPromptMessageStep.java:88)

## 4. 지속 재평가·감쇠·격리

`UawAutolearnQualityTracker.recordSample`과 `finishCycle`은 학습 샘플의 오류·오염 EWMA 및 재학습 허용을 다룬다. `UawAutolearnOrchestrator.tick`은 샘플 생성과 재학습을 호출한다. **경험 전략의 성공 여부는 실제 적용된 `/chat` 요청과 검증 판정을 묶어서만 갱신한다.** AutoLearn에는 필요하면 경험의 집계 수치만 자체 진단 구역으로 넘긴다. 경험 피드백을 기존 샘플 평가나 벡터 적재로 흘려보내면 제품 전략의 오판과 학습 데이터 오염이 서로 증폭될 수 있다. [UawAutolearnQualityTracker.java · 샘플](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/uaw/autolearn/UawAutolearnQualityTracker.java:274) · [사이클 판정](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/uaw/autolearn/UawAutolearnQualityTracker.java:113) · [UawAutolearnOrchestrator.java · 실행](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/uaw/autolearn/UawAutolearnOrchestrator.java:151) · [재학습](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/uaw/autolearn/UawAutolearnOrchestrator.java:187)

```java
enum OutcomeVerdict { PASS, FAIL, INVALID }

record ExperienceOutcome(
        String eventKey, String selectionId, String scopedRunDigest,
        String snapshotVersion, String sourceBindingDigest,
        StrategyHint hint, OutcomeVerdict verdict, OutcomeReason reason,
        boolean applied, boolean verifierObserved,
        int backendCalls, long elapsedMs, int tokens) {}
```

```python
def fold_feedback(stats: ExperienceStats, events: Iterable[ExperienceOutcome], *,
                  evaluated_now: datetime) -> ExperienceStats: ...
def revalidate(snapshot: ExperienceSnapshot, build: BuildSourceManifest, *,
               now: datetime) -> ExperienceSnapshot: ...
```

| 관측 | 반영 |
|---|---|
| `PASS` | 힌트가 실행 후보를 실제로 바꿨고 현재 계약의 필수 검증과 출처 귀속이 관측됐다. `V`를 갱신하되 시간 감쇠 기준은 독립 적격 검증에서만 갱신한다. `I`는 비교할 동일 예산의 기준군 결과가 있을 때만 갱신한다. |
| `FAIL` | 실제 적용이 있었고 해당 전략에 귀속 가능한 검증 실패나 동일 조건의 반례가 있다. 위험도를 높인다. 정책·출처 경계 위반은 첫 확인에서 해당 버전을 즉시 격리한다. |
| `INVALID` | 힌트 미적용, 사용자 취소, 만료, 공급자 장애·권한·쿼터로 인한 미실행, 검증 귀속 누락이다. 무효 사유와 관측 비용은 집계하되 `V`와 `R`의 성공·실패 표본에 넣지 않는다. |
| 드리프트·만료 | 빌드 반영 시 출처 지문이나 계약 불일치를 확인하면 `QUARANTINED`다. 적격 검증 이후 180일이 지나면 `REVIEW_ONLY`로 내려 재평가 대상으로 보존한다. 무조건 조회해 쓰였다는 이유로 만료를 갱신하지 않는다. |

- **정확히 한 번 집계한다.** `(scopedRunDigest, selectionId, snapshotVersion)`에서 만든 이벤트 키를 집계 상태와 같은 교체 단위로 커밋한다. 실행 ID는 서버에서 발행한 요청 식별자로 귀속한다. 같은 SSE 재연결이나 중복 수집이 `PASS`를 추가하지 않는다. 같은 키에 상충하는 종료 영수증은 검토 대상으로 보내고 기존 점수 증가를 취소할 수 있어야 한다. 실제 적용 여부와 종료 판정을 분리해 유지한다. `ChatWorkflow`에서는 최종 답변 출처·릴리스 판단이 모이는 반환 경계에서 종료 판정을 만들고, 그보다 앞선 취소·조기 종료는 실행 소유자의 종료 경로에서 `INVALID`로 매듭짓는다. [ChatWorkflow.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:6550)
- **작게 수집하고 오프라인에서 게시한다.** Java는 원문 없는 제한된 이벤트를 요청 밖의 비동기 작업으로 전용 내부 영수증에 기록한다. 프로세스별 완결 세그먼트를 한 writer가 쓰고 Python 집계가 완료된 세그먼트만 소비한다. 메모리 큐가 가득 차면 응답을 지연시키지 않고 누락 수를 기록한다. 누락된 이벤트는 `PASS`로 추정하지 않는다. Python은 새 번들을 임시 경로에 직렬화한 뒤 검증하여 원자적으로 교체한다. Java는 현재 빌드에 묶인 검증 완료 스냅샷을 불변 객체로 읽는다. 승인된 새 버전만 교체할 수 있고, 유효한 번들이 없으면 선택 결과를 비운다.
- **갱신 권한은 경험 통계에 한정한다.** `Fixed Core`는 사용자 제약, 권한, 출처 귀속과 검증 계약을 소유한다. `Fluid Adaptive`는 승인된 후보의 점수만 갱신한다. `Experimental Sandbox`는 새 힌트와 임곗값을 동일 입력·동일 예산의 기준군에서 평가한다. 앱 프로퍼티, provider 기본값, 학습 원본, 검증 하한의 자동 변경 경로는 추가하지 않는다.

## 구현 순서와 수락 기준

| 순서 | 집중 검증 | 기대 결과 |
|---|---|---|
| 1. 정제·중복 제거 | `test_git_experience_recall.py`, `test_v2_trace_and_synergy.py`, `test_tool_learning_rag.py`, `test_dot_tool_pick_experience.py`의 관련 케이스에 원본·결과 변조·자체 보고 fixture를 추가한다. | 한 실행의 Git·저널·요약 3건이 원본 1건과 검증 표본 1건을 만든다. 같은 실행의 `REFUTE`는 보존된다. 정규 결과 해시·소스 해시·심볼 중 하나라도 불일치하면 활성 후보에서 빠진다. 도구 추천은 원래 매칭 후보 안에서만 변한다. |
| 2. 정정과 프롬프트 | `FollowUpTopicCarryoverHelperTest`, `ConversationContextCarryoverTest`, `ChatPromptMessageStepTest`의 focused 케이스에서 얇은 이력과 여러 턴 뒤의 재등장을 모두 검사한다. | `A → A 말고 B → 그건?`에서 `B`를 유지한다. 교체 대상 없는 정정 후 `A`가 자동 복귀하지 않는다. 형식 정정은 주제를 보존한다. 사용자 오류 인용과 최신 제약은 남고, 저장된 assistant 센티넬은 cap 유무와 무관하게 모든 프롬프트 투영에서 제외된다. |
| 3. 압축·출처 | `DynamicContextCompressorFollowUpTest`와 `ChatWorkflowCitationLaneReleaseTest`에 동일 locator의 양방향 증거, 후속 필터 탈락, 잘라내기, 예산 부족 fixture를 넣는다. | 최종 모델 입력까지 같은 리비전의 필수 `REFUTE` 구절과 현재 주장의 출처 하한을 확인한다. 누락이나 초과가 남으면 해당 주장을 유보한다. 정제된 내부 경험과 원시 트레이스는 모델 입력·공개 SSE·응답 JSON에 없다. |
| 4. REM과 피드백 | `SearchDecisionServiceTest` 및 sync·stream 합성 요청에서 저장소·공급자 spy 카운터와 최종 검증 영수증을 검사한다. 적용 케이스는 동일 입력의 기준군과 짝짓는다. | 기본 직접 답변, 인사, 번역, 요약, `no-search`, strict, 표면 정책만으로 검색이 붙은 직접 답변은 경험 조회 **0회**다. 적격 관계 증거 부족 케이스는 조회 **최대 1회**, 기존 쌍 예산 준수, 실제 후보 순서 변경이 분리되어 관측된다. 중복 종료 영수증은 한 번만 집계되고 `INVALID`는 신뢰도를 올리지 않는다. |

첫 구현은 **정정·실패 정제 → 출처·반례 보존 → 경험 오프라인 점수 → `/chat` 단일 힌트** 순서로 적용한다. 그래야 정정과 증거 보존의 개선이 경험 점수의 개선으로 잘못 귀속되는 것을 막을 수 있다. 구현 후보에서 `QueryRiskClassifier.java`, `DeviceSurfaceGatewayService.java`, `chat-ui.html`, `chat-device-hub.js`, `chat-workspace.css`, `subagent_router.py`, `agent_scope_lease.py`, `agy_*.py` 전체를 제외했다.

직접 확인한 것은 라우트·호출 경로, 대화 문맥 경계, 압축·출처 경계, Python 원본·재사용 경계, AutoLearn 피드백 경계, 예시 산식이다. **Java 회귀, Python 회귀, 브라우저·운영 요청 검증은 `NOT_RUN`**이다. 이번 산출물의 마지막 확인은 위 네 과제가 각각 구현 시그니처와 수락 조건까지 갖췄는지 대조하는 데 한정했다.

LOOP_CHECKS: 6/9
