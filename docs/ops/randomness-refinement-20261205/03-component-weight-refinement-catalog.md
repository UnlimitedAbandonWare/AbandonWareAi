# 03. 도구·스킬·라이브러리·가중치 3단계 정제 및 시너지 목록

## 1. 코드베이스 정량 인벤토리
- **Java 런타임 (`main/java` 2,187개)**: 4중 루트 패키지(`com.example.lms`, `com.abandonware.ai`, `ai.abandonware.nova`, `com.acme.aicore`), 테스트 `src/test/java` 254개
- **스킬·플러그인**: 워크스페이스 스킬 58개 + 플러그인 스킬 1개, 규칙 192개(`KEEP=80, CONDITIONAL=36, RELAX=28, MERGE=24, DEPRECATE_ARCHIVE=24`)
- **스크립트·런처**: Python 1,904개, PowerShell 338개, 루트 `.bat` 50개 (`configs/orchestration-zones.yaml` `fixed_core` 보호 경로 15개)
- **고정 기술 스택 보존**: Java 17 · Spring Boot 3.3.4 · LangChain4j `1.0.1` · H2 `./var/meta-display-db/lmsdb`

## 2. 2차 정제 — 구성요소 조합 시너지 계량화 ("성유물 세트 효과")

| ID | 조합 구성요소 | 상호작용 유형 | 실행 토폴로지 | 개별 평균 | 조합 점수 | 시너지 증폭($\Delta$) | 비용 배수 | 판정 |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |
| `SYN-01` | AuthorityScorer + MpAwareWeightedRrfRanking + DualHypothesisEvidenceScorer | `AMPLIFYING_SET` | `SEQUENTIAL_CHAIN (Retrieve -> AuthorityWeight -> MpRRF -> DualHypothesis)` | 76.5 | 91.0 | **+14.5** | 1.08x | `PROMOTE_SET` |
| `SYN-02` | SimHash64 + DynamicContextCompressor + PromptBuilder | `AMPLIFYING_SET` | `SEQUENTIAL_CHAIN (SimHash64 Dedup -> Anchor-Preserving Compress -> PromptBuilder)` | 78.0 | 90.5 | **+12.5** | 0.74x | `PROMOTE_SET` |
| `SYN-03` | FactVerifierService + DecisionEvidenceReconstructionValidator + AnswerExecutionTrace | `INDEPENDENT_VERIFICATION_SET` | `INDEPENDENT_POST_CHECK` | 79.0 | 92.0 | **+13.0** | 1.12x | `PROMOTE_INDEPENDENT` |
| `SYN-04` | QueryComplexityGate + RouterPolicy(tokensThreshold=280) | `CANCELLING_PENALTY_WEIGHT` | `COUPLED_GATE` | 72.0 | 44.0 | **-28.0** | 2.35x | `BREAK_COUPLING_FIX_THRESHOLD` |
| `SYN-05` | ContextOrchestrator + AngerOverdriveNarrower + ExtremeZSystemHandler | `REDUNDANT_INTERFERING` | `UNCOORDINATED_PARALLEL` | 64.0 | 41.0 | **-23.0** | 1.85x | `GATE_VIA_CONFLICT_RESOLVER_ONLY` |
| `SYN-06` | Devin(swe-2-1-max) Read-Only Wave + SOL 6.2 Architect + Devin Disjoint Edit Wave + SOL 6.2 Independent Verifier | `ORDER_SENSITIVE_RELAY` | `CONDITIONAL_RELAY (Wave1 Read -> SOL Design -> Claim Lease -> Wave2 Edit -> SOL#5 Verify)` | 74.0 | 93.5 | **+19.5** | 0.82x | `CANONICAL_ROTATION_TOPOLOGY` |

## 3. 3차 정제 — 가중치·임계값·정책 수렴 판정표 (임의 숫자 승격 금지)

| 파라미터 키 | 대상 파일 | 기존 기본값 | 후보 값 | 비교 표본 | 정확도 변화 | 회귀 수 | 수렴 판정 |
| --- | --- | --- | --- | ---: | ---: | ---: | --- |
| `router.promote.by_max_tokens_alone` | `main/java/com/example/lms/service/routing/RouterPolicy.java` | `enabled (tokensThreshold=280)` | `disabled (require complexity>=0.55 or uncertainty>=0.35 or theta>=0.55)` | 24 | +25.0pp | 0 | **`PROMOTE_CONVERGED`** |
| `coord.claim_edit.require_run_or_pid_backfill` | `scripts/central_exec_coordinator.py` | `optional (pid=null expires on TTL)` | `mandatory (worker->fleet run lookup + generation/preimage CAS fence)` | 24 | +16.7pp | 0 | **`PROMOTE_CONVERGED`** |
| `search.presupposition_tier1_gate` | `main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java` | `disabled` | `enabled (unverified product release assumption requires TIER_1_OFFICIAL)` | 24 | +20.8pp | 0 | **`PROMOTE_CONVERGED`** |
| `compress.golden_ratio_phi` | `main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java` | `0.618` | `0.65` | 6 | +1.2pp | 0 | **`PROVISIONAL_KEEP_INCUMBENT`** |
