# G2 Agent Answer Pipeline 직렬 지연 제거 및 Grounding-타임아웃 트레이드오프 최적화 사양

> DOC-TIER: T2 설계 사양 · 작성: Devin (swe-2-max), dispatch `7x-d1-g2-answer-pipeline_20261118-103410` · 2026-11-18 KST
>
> 근거 수치 원장: `data/agent-handoff/g2-pipeline-perf.json` (동일 런 산출). 본 문서의 모든 상한은 소스/바이트코드 기록 예산이며 라이브 실측이 아니다(NOT_RUN).
>
> 재검증: dispatch `7x-d1-g2-answer-pipeline_20261118-1033` — 본 문서의 전 라인 앵커(:172-435)와 FallbackLlmClient.java:50 재귀 경로를 현행 소스와 재대조, 전부 일치. 내용 변경 없음.
>
> 재앵커: dispatch `7x-d1-g2-answer-pipeline_20261118-1034` — `G2AgentAnswerPipeline.java`가 2026-11-18 10:53에 수정되어 상단(:1-126 영역)에 8라인이 추가됐고, :73 이후의 모든 라인 앵커가 일률 +8 이동했다(예: `answer()` :169-214→:177-222). 본 런이 전 앵커를 현행 소스와 재대조해 갱신. 분석·수치·사양 변경 없음. FallbackLlmClient.java:50 재귀 경로 재확인 일치.

## 1. 현재 직렬 구조 (확인 사실)

`G2AgentAnswerPipeline.answer()` (`main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java:177-222`)의 임계 경로는 완전 직렬 4단계다.

| 단계 | 위치 | 상한 | 직렬/병렬 | 비고 |
| --- | --- | --- | --- | --- |
| S0 admission | :180-188 | ~0 | 직렬 | deadline = min(24s, budget, X-Budget-Ms) |
| S1 fast gate | :189, :225-247 | 5s 하드코딩(:232) | 직렬 블로킹 `task.get` | 라이브는 fast 클래스 미배포로 게이트 부재 |
| S2 evidence | :194-201, :272-307 | min(7s, 잔여×0.35) | 소스 간 병렬, 단계는 직렬 | brave/gemini/graph-rag (배포 전용) |
| S3 generation | :203, :309-367 | min(14s, 잔여) | 직렬 블로킹 `task.get` | strict `chatgpt-oauth:gpt-5.6-luna`, FORCE_LIGHT |
| S4 polish | :204-210 | 미계측 | 직렬 | 배포 전용 — G2ProofreadAgent 모델 호출 여부 미검증 |

## 2. 확인된 지연 요인 (심각도 순)

### L1 — fast 게이트 직렬 + 미스 시 작업 폐기 (최대 5s 순손실)
S1은 S2/S3 이전에 최대 5초를 블로킹한다(:237). `FALLBACK_LLM` 단계는 `pipeline.answer`를 재귀 호출(FallbackLlmClient.java:41-58)하고 그 grounded 결과를 `FastInvocation.grounded`로 회수(:220)한다. 재귀 호출이 5s 안에 완료되지 않으면 바깥 `task.get`이 타임아웃 → **워커 스레드와 provider 호출을 태운 결과를 통째로 버리고**, 이어서 S2+S3를 처음부터 다시 직렬 실행한다. 24s 캡에서 5s = 21%를 순수 낭비.

### L2 — cancel(true) 인터럽트 불일치 (지연+안정성)
fast 게이트의 `finally`는 `task.cancel(true)`(:245)다. evidence(:304)와 generation(:365)은 H2 FileChannel 보호를 위해 `cancel(false)`를 쓴다. 재귀 호출이 H2 그래프 I/O 중 인터럽트되면 공유 DB 채널이 닫힐 수 있다(핸드오프 갭 G6).

### L3 — evidence 스트래글러가 cap 전량 소진 (최대 7s)
`fetch()`의 poll 루프(:293-299)는 **전원 완료 시 조기 탈출**하지만, 소스 하나가 느리면 `end`까지 대기한다. per-source 독립 상한이 없고, 첫 완료 배치만으로 진행하는 정책도 없다.

### L4 — generation 절대 하한 부재
evidenceCap의 35% 룰(:194-195)은 상대 비율만 보장한다. 호출자 예산이 작거나 S1이 시간을 태운 뒤에는 generation이 `deadline` 잔여만 받아 OAuth→ChatGPT 왕복이 `generation_timeout` 폴백(:356)으로 끝난다 — 이 경로는 그라운딩 0이다.

### L5 — S4 polish 숨은 직렬 호출 (미검증)
`g2.output.polish.mode=shadow`가 `G2ProofreadAgent` 모델 호출을 포함하는지 소스 부재로 미확인. 포함이면 LLM 1회분이 응답 경로에 추가 직렬로 붙는다 → **evidence_needed** (배포 바이트코드 `javap`로 확정).

### L6 — 풀 포화 시 그라운딩 무드랍
workers는 8고정/큐16 공유(:108-113). 포화 시 소스 제출이 `RejectedExecutionException` fail-soft(:290)로 조용히 빠진다 — 타임아웃 없이 근거 수만 줄어드는 품질 하락.

## 3. 최적화 사양 (직렬 제거, 그라운딩 정확도 유지)

우선순위 P0 > P1 > P2. 전부 `answer()`/`fetch()` 범위 안의 변경이며 계약(응답 포맷·폴백 동작·24s 캡)은 불변.

### P0-1. evidence prefetch를 fast 게이트와 병렬화
- 현재: S1 종료 후 S2 시작 (직렬).
- 제안: `answer()` 진입 직후 `contextualQuery`를 계산해 evidence `submit`을 먼저 걸고(`pending` 목록만 확보), S1 게이트를 그대로 둔다. fast 히트 시 pending을 `cancel(false)`(H2 안전)하고 폐기 — 비용은 워커 몇 초뿐. fast 미스/부재 시 S2는 이미 진행 중이라 **최대 5s 직렬 제거**.
- 그라운딩 영향: 없음 — 동일 쿼리·동일 소스·동일 cap. 수집 시점만 앞당긴다.
- 리스크: fast 히트 시 소스 호출이 헛수고 → 소스별 빈도 제한은 기존 fail-soft와 동일 수준. cap 시작 시점을 `submit` 시가 아닌 기존 `deadline` 기준으로 유지.

### P0-2. fast 게이트 `cancel(true)` → `cancel(false)` 정합화
- :245 한 줄 변경. 재귀 호출이 H2 I/O 중일 때 인터럽트가 채널을 닫는 경로 제거. 지연 자체는 같으나 G6 안정성 갭 해소.
- 추가 가드: 재귀 `pipeline.answer` 내부의 evidence/generation 태스크도 이미 `cancel(false)` 정책이므로 일관성 확보.

### P0-3. generation 절대 하한(reserve floor) 도입
- `evidenceCap = min(7000, remaining*0.35, remaining - GEN_FLOOR)` 꼴로 상한을 한 번 더 clamp. `GEN_FLOOR` 기본 8000ms 제안(`-Dawx.g2.agent.generation-floor-ms`, 없으면 하드코딩 상수).
- 효과: 잔여가 작을 때 evidence가 generation 예산을 침식하지 못하게 막아 `generation_timeout`(그라운딩 0 폴백) 빈도↓. evidence가 줄어드는 대신 "근거 적은 정상 답변" vs "근거 0 폴백" 중 전자 선택 — 그라운딩 기대값 상승.

### P1-1. evidence soft-deadline + 첫 배치 진행 정책
- `fetch()`에 soft deadline(제안: cap의 40% 또는 2500ms 중 작은 값) 도입. soft 시점에 완료된 소스가 ≥1개면 그 결과로 S3 진행, 미완료 소스는 hard cap까지 백그라운드 대기하되 결과 미사용(또는 로그 전용).
- 그라운딩 영향: 스트래글러의 근거를 버리는 대신 최대 cap 지연을 제거. 근거 개수는 `Result.evidenceCounts`에 이미 노출돼 회귀 관측 가능.
- 선택 변형(보수): 소스 수 n 중 k개 완료 시 진행(예: n=3, k=2). graph(로컬, 빠름)만이라도 확보되면 진행.

### P1-2. S4 polish 모델 호출 유무 바이트코드 확정 → shadow를 off-path로
- `javap -p -c`로 `G2SentencePolisher.format`/`G2ProofreadAgent`가 shadow 모드에서 provider 호출하는지 확인.
- 모델 호출이 맞으면: shadow 비교를 응답 경로 밖(워커 제출 후 결과 미대기)으로 이동하거나 `g2.output.polish.mode=off`로 운영 전환. on 모드도 동기 LLM이므로 응답 SLA에 포함 여부를 예산 키로 분리.

### P2-1. 풀 포화 관측성
- `RejectedExecutionException` fail-soft 분기(:290)에 카운터/로그 1줄 추가. 현재 소스 드롭이 무관측이라 그라운딩 결핍을 지연 문제로 오진할 수 있다.
- 필요 시 evidence 소스 전용 소형 풀(2-3스레드) 분리로 fast/generation과 경쟁 제거 — 단, 공유 풀 유지가 원칙이면 관측성만.

### P2-2. evidence per-source 상한
- 각 소스에 `remaining` 전부 대신 `min(remaining, cap * 2/3)` 등 상한을 줘 단일 스트래글러가 cap을 독점하지 못하게 한다. P1-1 도입 시 이중 방어 — 하나만 선택해도 됨.

## 4. Grounding 유지 조건 (비타협)

- evidence 쿼리(`contextualQuery` 결정론적 토픽 이어받기, :431-443)와 소스 목록·`MAX_ITEMS=8`/`MAX_SNIPPET_CHARS=500`은 유지. 근거 품질 파라미터를 지연 절감 대가로 깎지 않는다.
- `evidenceDelivered` 소비 확인(:343)과 `evidence_not_consumed` 분기 유지 — 프롬프트에 근거가 실제 들어갔는지의 유일한 검증선.
- 모든 폴백의 `G2AnswerBudget.fallbackText` 동작·`usedEvidenceIds` 의미 불변.
- 최적화 후 회귀 지표: `Result.timings{evidenceMs,generationMs,totalMs}` + `evidenceCounts{web,graph}` + `fallbackReason` 로그 라인(:215-216)을 동일 포맷으로 유지.

## 5. 적용 순서 및 검증 계획

1. **1차 (소스 패치, 이 체크아웃 가능)**: P0-2, P0-3, P0-1, P2-1. 대상 파일 `G2AgentAnswerPipeline.java` 단일.
2. **2차 (배포 전용 검증)**: P1-2 바이트코드 확인 → 결과에 따라 properties 키 추가만으로 해결 가능.
3. **3차 (정책 튜닝)**: P1-1 soft deadline 값 결정 — 라이브 `evidenceMs/generationMs` 로그 분포 확보 후.
4. 검증: 포커스 단위 테스트(fetch 타이밍, cancel 정책) + 18180 재기동 후 `/api/chat/sync` G2 경로 스모크. `X-Budget-Ms`로 8s/24s 두 예산에서 evidenceMs 분포 비교.
5. 라이브 적용 전 전제: fast 클래스 promote(G3 갭) 여부와 무관하게 P0 항목은 독립 적용 가능. 단 fast 미배포 라이브에서는 P0-1 효과가 관측되지 않으므로 기대값 문구에 명시.

## 6. 비범위 / 의존

- `G2AnswerBudget`, `G2ConversationManager`, `NativeSyncChatRepresentation`, `G2CliProperties`, evidence 소스 구현체는 소스 부재(배포 전용) — 이 체크아웃에서 수정 불가, PatchDrop/풀 트리 소관(G10).
- `awx.g2.agent.*-ms` 키는 `-D` 전용 — properties/YAML로는 못 넣는다(G2). floor 키 신설 시 같은 `-D` 계약을 따르는 게 일관.
- 계약상 `stream:true` 거절 — 토큰 스트리밍으로 인지 지연을 줄이는 방향은 Even 클라이언트 측 불가(서버 내부 TokenSink만 존재).
- 라이브 `cli.enabled=false` → manager 체인(api 단독). cli 활성화 시 `order`/`apiReserveMs` 의미 변경은 별 과제(G7).
