# D16 conditional neutral judge & review 감사

충돌 lease 0, 시크릿 열람 0, 제품 소스 diff 0, Gradle 0, 외부 lease 쓰기 0

## 결론 (3줄 이내)
1. Python Self-Ask의 low-risk bypass는 검증됐지만, Java debug triadic은 유효 후보에서 3회 sampling + 1회 neutral judge를 무조건 지출한다.
2. 가장 강한 route-split 증거는 `evidence_conflicted`로 0-call HOLD 되어 high-conflict escalation 없이 종료된다.
3. review adapter는 mechanism-only가 맞고, 조건 트리거는 caller/orchestrator와 adjudicator 결정층에 둬야 한다.

## 검증된 증거

### 1. Java debug triadic 비용 구조
- feature는 기본 off다: `main/java/com/example/lms/ensemble/EvidenceGroundedTriadicDebugAdjudicator.java:52-53`.
- 실행入口는 명시적 admin action이며 ordinary chat과 분리돼 있다: `main/java/com/example/lms/service/trace/DebugCopilotService.java:86-90`, POST bridge `main/java/com/example/lms/api/TriadicDebugAdjudicationController.java:31-37`.
- pre-sampling deterministic hold 4종(기능 off, 후보 invalid/missing, fingerprint 부족, evidence conflict)은 모델 호출 전 종료한다: `EvidenceGroundedTriadicDebugAdjudicator.java:70-108`.
- 그러나 precheck 통과 후에는 sampler가 항상 호출되고(`:119-132`), neutral judge도 항상 호출된다(`:139`). debug 명시 요청의 role은 support/support_alternative/falsify 3개다: `main/java/com/example/lms/ensemble/DiverseSamplingOrchestrator.java:464-472`.
- judge는 성공 경로에서 `debug.triadic.judge.callCount=1`을 기록한다: `main/java/com/example/lms/ensemble/EnsembleJudgeService.java:319-341`. 따라서 full success 기준 3+1=4회다.
- 최종 APPLY/REJECT는 LLM vote만이 아니라 PASS gate, SUFFICIENT evidence, grounding >=0.70, gap >=0.05를 deterministic하게 통과해야 한다: `EvidenceGroundedTriadicDebugAdjudicator.java:261-281`.
- 문제는 이 deterministic score가 이미 sampling 결과에 있는데도 judge를 먼저 호출하고 뒤에서 gate를 적용한다는 점이다(`:139-147`, `:194-281`).
- `support_alternative`는 sampling에는 있지만 deterministic decision은 primary `support`와 `falsify`만 선택한다(`:135-147`). 강한 alternative가 deterministic APPLY 후보가 될 수 없다.
- `src/test/java`에서 `EvidenceGroundedTriadicDebugAdjudicator`/`judgeDebugPatch` 참조는 0건이었다(stdin-python static scan, exit 0).

### 2. route-split counterexample
- smoke 증거가 OpenAI-compatible blank + native Ollama success이면 DebugCopilotService는 두 row를 함께 넣는다: `DebugCopilotService.java:165-177`.
- adjudicator는 바로 그 조합을 `conflictingRouteOutcomes`로 분류한다: `EvidenceGroundedTriadicDebugAdjudicator.java:366-374`.
- 결과는 high-conflict neutral escalation이 아니라 `evidence_conflicted` 0-call HOLD다: `:99-108`. 비용은 절약되지만 “고충돌 사례를 깨끗하게 escalate”한다는 목표에는 미달이다.

### 3. Python Self-Ask / review trigger
- positive/negative/counterexample 역할은 `definer/aliaser/challenger`에 매핑돼 있다: `scripts/selfask_triad.py:53-58`.
- 조건 추론은 conflict/counterexample/regression, ambiguity/vs, multi-hop/3개 이상 path에서만 trigger를 만든다: `scripts/selfask_triad.py:479-504`.
- 다만 이 추론은 `--infer-trigger` opt-in이다: `scripts/selfask_triad.py:520-523`, `:767-768`. trigger가 없으면 AUTO는 `strong_evidence` 또는 `low_risk` bypass다: `:524-531`.
- bypass면 adapter import/role dispatch 전에 반환한다: `scripts/selfask_triad.py:615-619`.
- 실측 rewrite probe 7/7 exit 0: clear 3건은 `low_risk`/`strong_evidence` + `selfAskCount=0`, ambiguous/conflict/3-path 3건은 `inferred_risk` + `selfAskCount=3`, `mode_on_clear`는 `force` + `selfAskCount=3`이었다.
- 실측 clear run은 exit 0, `dispatchCount=0`, `roles=[]`이었다: `python -B scripts/selfask_triad.py run --question "Print current version string" --mode AUTO --evidence scripts/selfask_triad.py:472`.
- local neutral은 `attemptCount=0`인 deterministic judge로만 존재한다: `scripts/selfask_triad.py:686-689`. conflict/weak-split은 곧바로 `ASK_ONCE`다: `scripts/selfask_triad.py:339-355`.
- `python -B scripts/test_selfask_triad.py` exit 0, `total=37 failed=0`.

### 4. review adapter 경계
- adapter 입력은 closed contract이며 evidence는 최대 8개/24,576바이트다: `scripts/awx_codex_review_adapter.py:80-127`.
- ownership/recursive invocation/serial lock/budget guard가 있고: `:371-384`, child는 read-only/no-tools/no-fallback으로 시작한다: `:420-435`.
- review mode는 turn을 정확히 1회 시작하도록 `attemptCount=1`을 기록한다: `:435-443`.
- lexical static scan 기준 adapter 안의 trigger/simple/conflict 조건은 0건이고, probe에서도 `trigger` 필드는 `invalid-input`이었다. 따라서 adapter에 의미론적 조건 트리거를 넣는 설계는 부적합하다.
- `python -B scripts/test_awx_codex_review_adapter.py` exit 0, `Ran 19 tests ... OK`; 이 테스트 파일은 fake CLI만 사용한다고 명시한다: `scripts/test_awx_codex_review_adapter.py:1`.

## positive / negative / counterexample 판정
- positive: ordinary chat 격리, feature default off, pre-sampling hard skip 4종, strict judge parser, deterministic promotion gate, adapter 1-attempt/no-tool 경계가 확인됐다.
- negative: valid consistent candidate는 무조건 4회 full-path 모델 비용을 지출하고, neutral 호출 전 deterministic decisiveness를 사용하지 않으며, Java 회귀 테스트가 없다.
- counterexample: route-split은 escalation이 아니라 early HOLD고, `mode_on_clear`는 clear query도 3-way fanout하며, conflict/weak-split은 neutral review 없이 사용자 ASK_ONCE로 간다.

## 권고 (패치/운영)
1. P1 Java: `EvidenceGroundedTriadicDebugAdjudicator` 안에 작은 trigger decision을 둔다. 기존 hard skip은 유지하되, cross-route split과 same-route evidence-integrity contradiction을 분리한다.
2. P1 Java: judge 호출 전 support/falsify의 PASS/SUFFICIENT/grounding/gap를 평가한다. 한쪽만 decisive하면 neutral 0회로 deterministic decision, 둘 다 hard-block이면 HOLD, gap<0.05·양쪽 credible·support alternative divergence·explicit force일 때만 neutral 1회를 호출한다.
3. P1 Java: `support_alternative`를 deterministic winner로 선택 가능하게 하거나 vote/adjudication contract에 selected node를 남긴다.
4. P1 Java test: deterministic winner=>judge 0, close gap=>judge 1, invalid candidate=>0 total calls, route-split=>escalation, support_alternative winner 선택을 fake sampler/judge로 고정한다.
5. P1 Python: adapter는 mechanism-only로 유지하고, trigger policy는 caller/orchestrator에 둔다. managed AUTO caller는 `--infer-trigger`를 기본 적용하거나 동등한 중앙 trigger decision을 사용한다. explicit ON은 `user_force`로 감사한다.
6. P1 Python: deterministic `decide()`가 conflict/weak-split이고 verified branch 2개 이상·citation이 현재와 일치할 때만 bounded neutral review 1회를 허용한다. AUTO/확정 HOLD/invalid evidence/auth·transport failure/source mutation에서는 호출하지 않는다.
7. P1 Schema: 별도 neutral 모델이 필요하면 catalog 검증 후 `selfask-neutral` profile을 추가한다. counterexample profile을 neutral로 재사용하지 않는다.
8. P2 Ops: `debug.triadic.trigger/triggerSource/neutralCallCount/neutralSkipReason/samplerCallCount/scoreGap`, `selfask.trigger/triggerSource/review.dispatchCount`를 기록하고, clear probe `dispatchCount>0` 또는 고충돌 `neutralCallCount=0`(deterministic skip reason 없음)을 alert로 본다.

## NOT_RUN
- Gradle compile/test: 분석 brief가 금지 — NOT_RUN.
- live server/Caddy restart, live endpoint 호출: 분석 brief가 금지 — NOT_RUN.
- paid/provider API 호출: 없음. adapter 검증은 fake CLI test만 사용 — NOT_RUN.
- Java runtime/JVM 동작 검증: 정적 source와 Python 회귀만 확인 — NOT_RUN.
- production source patch: strict write boundary — NOT_RUN.

기계 판독용 상세는 `var/postboot-synergy-20261207/workers/d16-neutral-judge-and-review/summary.json`에 있다.
