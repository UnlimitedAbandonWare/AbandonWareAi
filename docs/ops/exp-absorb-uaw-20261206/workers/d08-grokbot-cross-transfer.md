# d08 — GrokBot 세션/공유메모리 cross-transfer 감사

## 결론 (3줄)
1. `/chat`으로 옮길 자산은 **검증 분리 실행 추적**, **최신 사용자 정정 우선 압축**, **원인분류형 bounded fallback**뿐이고, fleet/lease/OAuth/capacity/계정 상태는 운영 가정으로 격리해야 한다.
2. `sessions_index.json`은 164개 세션을 나열하지만 observations=0, per-session prompt/response는 164/164 공란이라 원본 경험 복원 corpus로는 부적합하다.
3. journal tail 200줄의 66개 task 중 65개가 종료됐지만 41개(종료의 63.1%)는 `EXITED_UNVERIFIED exit=0`이므로 exit code를 성공 판정으로 쓰면 안 된다.

## 입력·방법
- 입력 A: `data/agent-handoff/grokbot/sessions_index.json` — 3,212줄, SHA256 `10EBAA6F…2232F8`, 메타는 `data/agent-handoff/grokbot/sessions_index.json:2-8`.
- 입력 B: `data/agent-handoff/shared-memory/journal.jsonl` — 1,984줄, SHA256 `A768526D…B85E5`; tail은 1785–1984줄 200개 엔트리다.
- 방법: JSON/JSONL 파싱(두 파일 모두 parse 오류 0), 키워드·상태·topic명 분류, generator/extension-point 읽기 전용 대조. 제품 소스·스크립트·서버·유료 API는 변경/호출하지 않았다.
- 세부 machine-readable 결과: `var/exp-absorb-uaw-20261206/workers/d08-grokbot-cross-transfer/summary.json`.

## 경험 데이터 품질(세션 인덱스)
- 164개 세션, 164개 unique id, 19개 topic, 25개 recent prompt, observations는 0이다(`sessions_index.json:4-7`, `:3084-3085`).
- 생성 범위는 2026-09-19~2026-12-05, model은 grok-4.7 151개·grok-4.6 13개, branch는 164/164 모두 `codex/owned-runtime-browser-restart`다.
- summary 공란 45, summary+last_turn 모두 공란 44, title=id 45, messages=0 34, messages≤2 44, messages≥500 44다.
- `first_prompt`/`last_user_prompt`/`last_assistant_resp`는 164/164 모두 공란이다. 대표행은 `sessions_index.json:16-31`.
- messages=0인데 chat_messages=2인 불일치 행이 있다(`sessions_index.json:106-121`); 전체적으로 messages와 chat_messages가 다른 행은 155/164다. 필드 의미 또는 invariant 검증이 필요하다.
- `/chat` 직접 언급은 3개뿐이고 `chat` substring 포함 세션도 9개뿐이라, 대부분은 공개 채팅 런타임 경험이 아니라 운영/개발 제어 기록이다.
- generator가 topic content를 JSON에서 제거하므로(`scripts/grok_to_agy_memory_bridge.py:337-340`) topic의 `active` 표시는 저장소 라벨일 뿐 현재 유효성 증거가 아니다. primary workspace를 active로 고정한다(`scripts/grok_to_agy_memory_bridge.py:214-238`).
- full sync도 이전 인덱스를 collection에 넘기고 unchanged row를 재사용할 수 있어(`scripts/grok_to_agy_memory_bridge.py:151-153`, `:481-490`) 오래된 공란 excerpt가 계속 보존될 위험이 있다.

## journal tail의 실행 신호
- tail 200줄: PROGRESS 189, SIGNAL 7, HANDOFF 2, SUPERSEDED 1, ACK 1. agent는 junie 167, dot 25, system 7, grok 1이다.
- 66개 unique task/session. stage count는 `DISPATCH_REQUESTED` 62, `DISPATCHED` 62, `ACK_VERIFIED exit=0` 23, `EXITED_UNVERIFIED exit=0` 41, `EXITED_UNVERIFIED exit=1` 1이다.
- 정상 lifecycle 예시는 requested→dispatched→ACK_VERIFIED가 revision 1→2→3으로 남는다(`journal.jsonl:1789-1791`).
- 그러나 exit=0이어도 `EXITED_UNVERIFIED`로 끝나는 흐름이 더 많다(`journal.jsonl:1801-1803`, `:1982-1984`). 65개 terminal 중 비율은 ACK_VERIFIED 35.4%, EXITED_UNVERIFIED exit=0 63.1%, exit=1 1.5%다.
- `fallback-execute-824bcfff…`은 2026-12-05 16:39 requested/dispatched만 있고 전체 journal에서 terminal이 없다(`journal.jsonl:1927-1928`); 마지막 tail은 2026-12-06 17:21다(`journal.jsonl:1978-1984`). stale watchdog 필요 신호다.
- payloadHash는 텍스트만 SHA256한 idempotence 키다(`scripts/memsync.py:1649-1653`); artifact/result 내용 증명이 아니다. progress 기록은 revisioned append-only로 저장된다(`scripts/memsync.py:1604-1624`).

## `/chat` 전이 가능 경험(재사용 후보)
1. **검증 분리 실행 추적**: tool/search/RAG 결과가 사용자-visible claim에 영향을 주면 exit와 semantic verification을 분리한다. 기존 final-answer verification chain에 `verificationState/failureClass/artifactRef/artifactSha256`를 붙이는 설계가 적합하다(`application-llm.yaml:353-385`).
2. **stale dispatch watchdog**: requested/dispatched 후 terminal이 없으면 일정 TTL 뒤 STALE/IN_PROGRESS로 분류하고, 성공처럼 말하지 않는다. 401/403/429 재시도 금지와 중복 재 dispatch 금지를 함께 적용한다.
3. **최신 사용자 정정 우선 압축**: “compaction keeps user lines, not prior answers”라는 반면교사(`sessions_index.json:360-362`)와 4500 re-inject loop/`/chat unverified`(`sessions_index.json:540-542`)는 컨텍스트 오염 방어 regression으로 가치가 있다. 새 compressor가 아니라 기존 `DynamicContextCompressor`의 superseded-correction 로직(`DynamicContextCompressor.java:399-450`) 주변 fixture로 흡수한다.
4. **원인분류형 bounded fallback**: Gemini quota one-handoff/public-off(`sessions_index.json:702-704`), Ollama breaker key/error/budget ordering(`sessions_index.json:2520-2522`), chat stream timeout 미수정(`sessions_index.json:2538-2540`), display fallback timeout gap(`sessions_index.json:1782-1784`)은 공통적으로 timeout/empty/quota/auth/disabled/verification-insufficient을 구분하라는 설계 교훈이다. 기존 web-failsoft/rate-limit ladder(`application-llm.yaml:453-482`)에 metadata로 흡수한다.
5. **offline-assist와 live-product 분리**: 18/20 chat tools passed도 offline close가 섞여 있고(`sessions_index.json:918-920`), 여러 assist rail은 `productPass false`다(`sessions_index.json:1566-1568`, `:1620-1622`). experience object에 acceptanceTier를 넣어 live `/chat` 검증 없이 상위 전략이 되지 못하게 한다.
6. **curated redacted experience registry**: 원시 index를 prompt에 넣지 말고, 캠페인의 8단계 구조(`CAMPAIGN.md:16-22`)에 따라 provenance·validation tier·reuse/non-reuse·cost·failure risk가 있는 curated object만 complex/recovery 질의 gate 뒤에서 사용한다.

## 격리/역사적 운영 가정(quarantine)
- **제어평면 운영 가정**: fleet/lease/OAuth/capacity/git automation/session guard/max-push/Devin·SOL 조정은 `/chat` 사용자 런타임 fact가 아니다. topic만 봐도 `chatgpt-oauth`, `codex-parallel-share`, `devin-session-guard`, `exa-free-credit-fleet`, `git-auto-*`, `grok-devin-fleet`, `max-push-rail` 등이다(`sessions_index.json:2988-3075`).
- **미검증/실패 반례를 성공으로 재사용 금지**: `/chat unverified`, `productPass false`, `NOT_RUN`, `source 미수정`, `SEARCH_GAP`은 regression/counterexample로만 쓴다(`sessions_index.json:540-542`, `:1566-1568`, `:2538-2540`).
- **과거 provider/model/UI 상태**: GeminiGateway 소유, gpt-5.5 smoke, exact-model lease, Exa 무료크레딧 fleet, Fold/Devin lease 상태는 시점 의존이다(`sessions_index.json:1782-1784`, `:2232-2234`, `:2644-2646`, `:3024-3045`). 현재 provider admission/live policy가 우선이다.
- **recentPrompts의 제어 명령**: AWX_RESUME, ACTION_REQUIRED, smoke append, ErrorClass 조회, 한 줄 ping은 공개 `/chat` 사용자 의도 corpus가 아니다(`sessions_index.json:3127-3189`, `:3206-3210`).
- **Groq/DuckDuckGo 복원 단서 없음(한정)**: sessions_index의 summary/last_turn/recentPrompt와 이번 journal tail 200줄에서는 해당 이름이 관측되지 않았다. 단, journal 전체에는 과거 운영 기록상 groq 언급이 있고(예: `journal.jsonl:213`) 별도 전체 repo 검증은 하지 않았으므로, 현행 정책상 복원 금지 대상으로만 격리한다.

## actionable patch/design findings
1. **F1 검증 provenance 전파**: 기존 fact-verify/fact-status/claim-verify 경계에 semantic verification provenance를 추가한다. 인수인계: exit=0+semantic ack 없음은 사용자-visible verified claim 금지.
2. **F2 stale lifecycle 분류**: revisioned requested/dispatched/finished + TTL watchdog. terminal 없음은 ACK_VERIFIED/EXITED_UNVERIFIED와 다른 STALE로 분류한다.
3. **F3 correction-first compressor 회귀**: prior-answer 재주입, 최신 사용자 정정 생존, REFUTE/provenance 보존, root-provenance dedupe fixture를 기존 compressor에 추가한다.
4. **F4 failsoft 원인 metadata**: timeout/empty/quota/rate-limit/auth/disabled/verification-insufficient을 현재 failsoft ladder의 분기 입력으로 명시하고 one-hop budget을 둔다. retired provider 복원 금지.
5. **F5 memory bridge index 보수 설계**: full sync rescan 또는 reuse 표시, per-row extraction diagnostics, messages/chat_messages invariant 정의, redacted excerpt/content hash 저장. messages=0/chat_messages=2 fixture는 validation fail 또는 명시적 documented semantics여야 한다.
6. **F6 curated experience activation gate**: duplicate root collapse, unverified/offline < live verified 가중치, direct simple query는 experience lookup overhead 0. 상세는 summary.json `actionableFindings`.

## NOT_RUN
- Gradle/build/test: **NOT_RUN** — analysis/evidence-only brief.
- server restart, live browser `/chat` 검증: **NOT_RUN**.
- 원본 `~/.grok` session 디렉터리 및 memory topic 파일 본문: **NOT_RUN** — 요청된 두 입력 감사 범위를 넘지 않기 위해 index metadata만 사용.
- 제품/스크립트 patch 구현: **NOT_RUN** — design/patch-design finding만 작성.
- live paid provider/API 호출: **NOT_RUN**.
- LENS visual check / MRBD visual gate: **NOT_RUN** — UI 파일 변경 없음.
