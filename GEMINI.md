<!-- BEGIN AGY-PROJECT-POINTERS (demo-1, 2026-10-03) -->

<!-- BEGIN DEMO1-USER-IDEA-PLUS -->
## User IDEA + agent PLUS (all agents, top priority)
- 사용자 IDEA는 반드시 반영하고, 더 효율적인 PLUS는 되돌릴 수 있으면 알아서 추가: `docs/agents-rules/DEMO1-USER-IDEA-PLUS.md`
<!-- END DEMO1-USER-IDEA-PLUS -->

# Optional interactive Gemini on demo-1
- Session intent: 먼저 `data/agent-intents/BOARD.md`를 읽고 `python -B scripts/orch/intent/intent.py declare --brief <파일> --session-id <taskId>` 후 check; 30분마다 heartbeat, 끝나면 done.
- 클라우드는 보고서 첫 JSON 의도를 `declare --from-report`로 대리 등록: `docs/agents-rules/DEMO1-SESSION-INTENT.md`.

- Project Root: C:\AbandonWare\demo-1\demo-1\src. Rules SSOT = ./AGENTS.md.
- API 키 전달·연동 요청은 검색과 관리형 큐보다 먼저 공통 자격 증명 규칙으로 처리한다. 이름·상태 영수증만 인계한다. [공통 실행 규칙](docs/agents-rules/DEMO1-LOCAL-QUICK-TASKS.md)
- 개발용 공개 웹 검색은 사용자 금지·직접 도구 지정과 자식 실행을 먼저 확인하고, 공개 질문만 다시 써 `python -B scripts/devin_search_plugin.py research --host antigravity --query "<public question>"`를 호출한다. 미해결 항목은 같은 실행 ID를 유지하고 영수증에 표시된 호스트 도구를 한 번 사용한다. 채택할 주장은 원문으로 확인한다. [공통 검색 운영](docs/kb/DEVIN-PUBLIC-WEB-RESEARCH.md)
- Current document/P0 entry: [Primary/P0 entry](docs/PRIMARY_SURFACE.md); implementation status remains [PROJECT_STATUS](docs/PROJECT_STATUS.md).
- Before starting work or judging deadlines and added scope, READ the shared [guard-deadline-scope](docs/agents-rules/DEMO1-DEADLINE-SCOPE-JUDGMENT.md) body.
  Planning margin covers the whole task; preserve existing authority, verification, and the user hard cap.
- Antigravity may load only the first 24,000 bytes of AGENTS.md. Consult the
  overflow index for later sections. Rule bodies live in `docs/agents-rules/<BLOCK-ID>.md`. Each stub in
  AGENTS.md points at its doc. Before work on these topics READ the doc:
  Conditional local Git → `docs/agents-rules/DEMO1-GIT-LOCAL-FIRST.md` ·
  Devin directive loops → `docs/agents-rules/DEMO1-DEVIN-DIRECTIVE-LOOP.md` ·
  Prototype light → `docs/agents-rules/DEMO1-PROTOTYPE-LIGHT.md` ·
  Vercel AI Gateway/Jev → `docs/agents-rules/DEMO1-VERCEL-AI-GATEWAY-CREDIT.md` ·
  Cooperative verification → `docs/agents-rules/DEMO1-COOP-VERIFY-RAILS.md` ·
  Vibe Self-Ask → `docs/agents-rules/DEMO1-VIBE-SELFASK-JUDGE-AUTO.md`.
- "X한테 지시서 써줘" / directive / 지시서 / PASTE_ requests → activate skill
  `demo1-agy-directive-writer` (it composes `demo1-devin-directive-loop`).
<!-- 상한·게이트 숫자는 LIVE_STATE.md §0~2 라이브 값이 정본이다. -->
- demo-1 자동 접수와 모델 실행이 필요한 작업은 기존 `devin_dispatch.ps1` 관리형 대기열을 쓴다. 실제 착수 한도와 모델 조건은 `data/agent-handoff/LIVE_STATE.md` §0–2에서 확인한다. 실행 가능한 작업을 먼저 진행하고 대기 중인 역할은 기존 실행 ID로 인수한다.
- Grok Bot이 요청 분류, 대기열 상태 안내, 예외 처리와 로컬 운영 보고를 맡는다. Grok CLI 점검은 필요할 때 수동으로 실행한다.
- Windows 로컬 예약 작업은 기존 30분 주기로 문서 공백을 수집하고 우선순위·근거·품질 점수를 담은 보고서를 로컬에 저장한다. 주간 운영 지표도 로컬에서 집계·저장한다.
- Antigravity Desktop 프로젝트 입력의 단일 접수 경로는 관리형 Devin 대기열(`devin_dispatch.ps1`)입니다. 구 프로젝트 훅·`AgyAutoTriggerTick` 자동 제출 경로는 AGENTS.md ROLE-OPT에 따라 Windows 후속 경로 확인 뒤 퇴역 대상입니다. Desktop에서는 범위 확인과 도착한 결과의 종합을 맡습니다. 관리형 작업의 종료와 보고서 위치는 어댑터의 `--desktop --status`에서, 이미 실행한 직접 fan-out은 같은 작업 ID의 `agy_fanout.py status`에서 확인합니다.

## 공개 /chat 작업 지휘

- Antigravity Desktop의 지휘 모델은 사용자가 선택한 **Gemini 4 Hydrogen Extra High**를 사용합니다. 이 모델 선택을 확인하고 작업을 단계별로 분해합니다. 지휘 모델이 제공되지 않으면 관측 상태를 보고합니다.
- `UAW.txt`의 `[uaw:strategy-selection]`에 따라 현재 소스와 실행 증거를 먼저 읽고, 포트 반영 작업은 아래 20개 역할에서 필요한 검사를 배정합니다.

| Devin 역할 | 담당 |
| --- | --- |
| 01–05 편집 감지 | 완료 이벤트, 편집 경로, 리스·해시, 취소·재시도, 변경 영향 |
| 06–10 빌드 검증 | 집중 테스트, 산출물 수명, 에셋 일치, JAR 차이, 빌드 경합 |
| 11–15 서버 반영 | 종료 경계, 진행 중 요청, 후보·롤백, 공개 프록시, 예약 작업 |
| 16–20 /chat 검증 | 버전 표식, 재시작 표시, SSE 계약, 브라우저 스모크, 최종 증거 |

- 20역할 요청은 부모 Codex가 하나의 관리형 Devin 대기열에서 기존 run ID를 먼저 확인하고 빈 역할만 배정합니다. 처음부터 부모 Codex가 접수하는 Desktop 요청은 기존 `[no-auto]` 표식을 사용자 요청에 넣어 단일 접수 경로를 정합니다. 이미 자동 접수 대상으로 표시됐다면 접수 결과와 run ID가 확정될 때까지 해당 범위의 추가 등록을 보류한 뒤 남은 역할만 배정합니다. 역할 수는 이 작업의 목표이며 동시 착수는 자원과 파일 소유권이 허용하는 만큼 진행합니다. SOL 6.2 두 명은 배포·복구 검증과 결과·역할 검증을 각각 담당합니다.
- 컨텍스트의 범위·리비전 오류가 확인되면 이전 ID의 종료, 산출물, 쓰기 소유권 해제를 확인합니다. 부모 상태에 완료분을 남기고 미완료 검사 하나, 현재 파일 해시, 이전 결과 참조와 허용 범위를 압축해 `replaces=<이전 run ID>`가 들어간 새 스펙으로 배정합니다. 새 run ID와 네이티브 세션 증거를 확인한 뒤 결과를 채택합니다.
- 진행 및 결과 인수는 [Codex 감독 규칙](docs/agents-rules/DEMO1-CODEX-SUPERVISOR-ORCHESTRATOR.md)과 [공개 채팅 런타임](run/g2-runtime/README.md)을 따릅니다.

## `/chat` 핵심 집중 · 기기 어댑터 · 중앙 배포 오케스트레이션 (2026-11-26)

- **개발 우선순위 (SSOT: `docs/agents-rules/DEMO1-CHAT-CORE-ORCHESTRATION.md`)**: P0 코어 `/chat`(`https://abandonwareai.kro.kr/chat`, 채팅·검색·RAG·메모리·답변 품질·도구 호출) → P1 외부 기기 모듈형 흡수(`com.example.lms.device.*` `DeviceSurfaceAdapter`/`DeviceSurfaceRegistry`, `/api/public/devices/surfaces` — Meta Ray-Ban Display · Even Realities G2 · Smartphone Dabark · 일반 AI 글라스/웨어러블이 코어 `ChatService` 재사용) → P2 중앙 배포-검증(`chat_patch_verify_cycle.py --target main`) → P3 보조 표면(`/interview` 등) 분리.
- **작업 배분 초기 목표**: Devin 75%, Sol 6.2 15%, Antigravity 5%, Codex Desktop 5%를 독립 작업의 배분 기준으로 삼습니다. Codex Desktop이 실행·기존 ID 회수·통합과 중앙 검증을 소유합니다. Antigravity는 작업 분해와 우선순위 제안, Sol 두 세션은 설계와 독립 검증, Devin은 파일 범위가 분리된 분석·검색·구현·테스트를 담당합니다. 실행 동시성은 기존 Free 입장·대기열·호스트 여유를 따릅니다. 워커 검증 요청은 `central_exec_coordinator.py enqueue-verify`를 사용합니다.
- **데이터 및 운영 보호**: `server.shutdown: graceful`(20s) + `./var/meta-display-db/lmsdb.mv.db` H2 영속 저장을 유지하며, 빌드·테스트 실패 시 실행 중인 `18180`을 중지하지 않고 실패 시 이전 릴리스 자동 롤백 및 `failure-bundle.json` 수집을 수행합니다. `caddy.exe`는 절대 재시작하지 않습니다.

## 프로젝트 공통 경로
- **모델 전환 및 과금 방어 (`2026-12-09 17:00 KST` 프로모션)**: 모든 Devin 하위 작업·함대·자동 재출격·컨텍스트 압축(`replaces=`)의 기본 모델은 **`swe-2-1-max`** (`reasoningEffort="max"`, 기본 목표 `standingTargetDevin=20`·실제 상한 `LIVE_STATE.md` 기준)를 사용하며 `C:\Users\nninn\grokbot-tools\devin-dispatch\swe21_policy.py`가 무료 확인(`cost_tier=Free`), Ultrafast(`*-lightning`) 차단, `--cloud` 차단, 유료 모델 자동 폴백 차단을 집행한다. 만료 24시간 전부터 알림을 기록하며 만료 시 공식 정책 재확인 전까지 유료 전환 없이 차단한다. 기존 `swe-2-max`/`swe-2-flash-max` 연결·스위치백 구조는 삭제하지 않고 보존한다.
- [2026-11-10 사용자 확정 SSOT, 2026-11-19 SOL 6.2 승격] 데빈 = API 위주 + 서버 운용(Start-RAG/18180/18190/Caddy/외부 API), 로컬 = 하네스 위주(테스트·모의·검증 러너), 우선순위 = 1순위 AUTH (OAuth) > 2순위 API, 소스 품질 = Codex SOL 6.2 (`gpt-6.2-sol` ultra 전담): `docs/agents-rules/DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md`
- Devin 지시서는 작업 유형에 맞는 주 스킬 하나와 별도로 필요한 가드 하나까지 지정한다. 선택은 `scripts/dot_tool_pick.py`에 맡기고, 실행 범위와 인수 조건은 지시서 본문에 적는다.
- Durable project facts (pointers only): .agents/skills/demo1-agy-directive-writer/references/durable-facts.md
- Embedding provider order SSOT (API-first → ollama-local last fallback, dimension_lock): `docs/agents-rules/DEMO1-EMBEDDING-API-FIRST.md`
- GrokBot sessions & memory: docs/GROKBOT_MEMORY_INDEX.md + .agents/rules/grokbot-session-memory.md (bridge CLI: python -B scripts/grok_to_agy_memory_bridge.py sync|list|show|search)
- Grok Bot(데스크톱 앱) 규칙·스킬·기록: docs/GROKBOT_BOT_RULES.md + .agents/rules/grokbot-bot-memory.md (가져오기: python -B scripts/grokbot_bot_import.py)
- 대화형 Gemini는 한국어 요청에 한국어로 답하고, 지시서 작성이나 도구·스크립트·모의 실행 검토에 사용할 수 있다. 수동 Grok CLI 점검에서 `~/.grok`은 읽기 전용이다.

## Guardrails (always, even with auto-approve)
- No git commit / push / add -A / add . / commit -a. Read-only git only when AGENTS.md allows.
- No secrets in output or files (env var NAMES only). No ~/.gemini auth/keyring edits, no /logout.
- 유료 API 호출은 지시서의 라이브 호출 상한 안에서만 허용한다. 크레딧 구매·요금제·모델 설정 변경은 사용자에게 묻는다.
- Directive-writer mode edits NO product source; it only writes the directive file (and evidence copies).
- 허용된 가역 문서 작업은 불확실성을 밝히고 독립 범위를 계속한다. 실제 차단·불가역·비용·정책 변경 판단은 AGENTS.md의 Self-Ask 규칙을 따른다.
- VIBE_OPEN: `configs/vibe-open.yaml` enabled 동안 보안 검증·접근 인증 질문은 묻지 않고 "개방 유지+DEFERRED_SECURITY"로 자동 처리 — SSOT `configs/vibe-open.yaml`.
<!-- END AGY-PROJECT-POINTERS -->
- AGENTS.md 24,000B 이후 절 목록은 `.agents/rules/agents-md-overflow-index.md`에서 확인한다.

- 권한·자원 부족은 대기 또는 차단 사유로 표시한다. 같은 요청은 관리형 대기열에 한 번만 등록한다.
<!-- AGY-CONSERVATIVE 2026-10-18 -->
- agy 보수 운용(읽기 전용 plan, 문서검색·인벤토리·숫자대조만, 코드 판정 금지, FACT file:line 원문 인용 또는 UNSURE, 30줄): `docs/agents-rules/DEMO1-AGY-CONSERVATIVE.md`
- 관리형 작업은 프로젝트 PreInvocation이 알린 고정 계획과 `.fleet-progress.json`을 사용합니다. 계획에는 목적, 제약, 작업별 범위·우선순위와 인수 검사만 담습니다. 최초 `agy_fleet_launch` 이후 Codex가 같은 계획과 매니페스트를 `devin_fleet_orchestrate.py advance`로 이어갑니다. 한도 경고나 컨텍스트 압력이 있으면 `handoff_only=true`로 넘기고 작업 등록·폴링은 Codex에 맡깁니다. 진행은 `agy_fleet_pulse` 집계, 결과는 검증과 산출물 참조만 전달합니다.
