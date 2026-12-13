# UAW 설계 조화성 기반 성능 개선 및 점진적 성장 구조 가이드

- **기준 일시**: 2026-12-13 KST (`HEAD 7491f893ca8c`, campaign `uaw-harmony-growth-20261213`)
- **목적**: 단발성 개선이나 문서 추가에 그치지 않고, `/chat` 핵심 요청 흐름의 결정성·안정성을 개선하면서 **축적형(Accumulative)·복합형(Composite) 지식**과 **도구 시너지 계량화**가 후속 에이전트 작업의 성능을 점진적으로 높이는 닫힌 루프를 제공한다.

## 1. `/chat` 중심 개선 4대 축 (UAW.txt 대조)
1. **관계 그래프 실행기 포화(Executor Rejection) 및 거짓 SSE 방어 (`ChatRelationEvidenceStep`)**:
   - 현재 `uaw-f4-completeness` 리스(`f186f9e7`)로 소스 편집은 `DEFER` 보류하되, `SOL-2`·`d02` 감사로 `expand()`의 `support == null && refute == null` 시 `SEARCH_STARTED` 오발행 원인을 확정하고 `UNV-REL-EXEC-001` 후보로 등록했다.
2. **스코프 웹 캐시 만료 진실성 및 정규화 키 (`WebResultCache`, `UpstashBackedWebCache`)**:
   - `UpstashBackedWebCache.get()`이 만료된 L1 스코프 엔트리(`^\d{10,19}\n`)를 CAS 제거(`local.asMap().remove(key, v)`) 후 Redis 원격 조회로 넘겨 거짓 `local hit`을 제거한다.
   - `WebResultCache.canonicalRequestIdentity()`가 NFC 유니코드·공백 정규화를 수행하되 `ownerHash`, `sessionId`, `graphScope`, `docVersion` 격리는 그대로 유지한다.
3. **결정론적 아티팩트 재사용 및 동일 턴 읽기 전용 중복 제거 (`AgentToolArtifactWriter`, `AgentToolInvoker`)**:
   - `SafeRedactor.diagnosticValue()`의 `MAX_ITEMS` 절단 전 단계에서 중첩 Map 키를 재귀 정렬해 입력 순서에 무관한 동일 SHA-256을 보장한다.
   - `scopeOwner`별 순수 hex 파티션(`scoped-<16hex>`)에 콘텐츠 주소화 저장·검색(`findByArtifactId`, `searchByFamily`) 및 디스크 SHA-256 변조 검출을 적용했다.
   - `AgentToolInvoker`는 `TraceStore` 외부의 `WeakHashMap<TraceContext, ...>`로 동일 턴 내 안정적 `readOnly=true` 호출을 중복 제거(`web.search`, `trace.snapshot`, `repo.scan`, `source.map`, `ops.snapshot`, `debug.trace.lookup` 제외)하며 매 적중 시 `ensureScopes`·`policy.beforeCall`을 재확인하고 변경 도구 실행 시 턴 캐시를 비운다.
4. **REM 게이트 기반 다중 조건 경험 성장 엔진 (`ExecutionExperienceEvaluator`, `distilled-execution-experiences.json`)**:
   - `selectForCondition`·`IssuedSelectionMeta` 교차 경험 토큰 검증·일반적 리스크 중단(`failure_risk_exceeded`)의 패스 누적 복구·5단계 `GrowthVerdict`(`ADOPTED`, `CONDITIONAL_ADOPT`, `EXPERIMENT_KEEP`, `HOLD_QUARANTINED`, `KEEP_BASELINE`)를 도입했다.

## 2. 후속 에이전트 검색 및 검증 명령
```powershell
python -B scripts\uaw_synergy_and_growth_loop.py query-knowledge --query "<키워드>"
python -B scripts\uaw_synergy_and_growth_loop.py analyze-synergy --out data/agent-handoff/agy-campaigns/uaw-harmony-growth-20261213/tool_synergy_matrix.json
python -B scripts\uaw_synergy_and_growth_loop.py evaluate-growth --out data/agent-handoff/agy-campaigns/uaw-harmony-growth-20261213/progressive_growth_ledger.json
python -B scripts\uaw_synergy_and_growth_loop.py verify-retrieval --out data/agent-handoff/agy-campaigns/uaw-harmony-growth-20261213/knowledge_retrieval_verify.json
```

- 모든 검증된 지식은 `data/knowledge/uaw-accumulative-composite-knowledge.v1.json`에 6대 메타데이터(`sourceAndVersion`, `applyAndExcludeConditions`, `verificationStatusAndEvidence`, `relatedToolsAndDesigns`, `revalidationTriggers`, `supersedesOrConflictsWith`)와 함께 저장되며, `QUARANTINED`·`SUPERSEDED`·`GENERATED_UNVERIFIED`·`DRIFT` 항목은 기본 조회에서 자동 차단된다.
