# AGENTS 규칙 색인 (AGENTS.md에서 이동, 2026-10-12)

각 줄 `- ID: 요약` → `docs/agents-rules/<ID>.md`. 작업과 관련된 카테고리만 읽는다.

<!-- BEGIN DEMO1-RULES-ENTRY -->
## Entry, ledger, lease & Git
- DEMO1-SESSION-INTENT: 먼저 `data/agent-intents/BOARD.md`를 읽고 `python -B scripts/orch/intent/intent.py declare --brief <파일> --session-id <taskId>` 후 `check --session-id <taskId>`; 30분마다 heartbeat, 끝나면 done.
- PC 파일을 쓸 수 없는 클라우드 세션은 보고서 첫 JSON 블록에 의도를 선언하고 `declare --from-report`로 대리 등록한다: `docs/agents-rules/DEMO1-SESSION-INTENT.md`.
- SHARED-PROJECT-RESOURCES: 진입 bus·공유 리소스·.secrets 경계
- DEMO1-WORK-LEDGER: STATUS→journal→checkpoint→검증 필수
- DEMO1-AGENT-GUARD-COMMON: preflight·라우터·checkpoint·조건부Git·워치독
- DEMO1-GOAL-SWITCH: 새 목표 전 stale journal/lease 정리
- DEMO1-CODEX-GOAL-INTAKE-CONTINUE: goal 읽기=intake 아님
- DEMO1-STALE-HANDOFF-REFERENCE: 낡은 인계 문서 참조만
- DEMO1-LEASE-LIFECYCLE: begin→heartbeat→end·live 금지
- DEMO1-DEVIN-MULTI-SESSION: 다중 Devin 세션 격리·3분류
- DEMO1-AGENT-PORT-LEASE: 동적 포트 lease
- DEMO1-GIT-LOCAL-FIRST: 조건부 로컬 Git 허용·금지
- Git 에이전트 진입점: `python -B scripts/git_ship_easy.py <명령>` — `docs/agents-rules/demo1-git-ship.md` (Git-Ship·Git-Ship-Easy SSOT; 기존 메뉴·직접 호출 호환 유지).
- DEMO1-GIT-REMOTE-SOLE: 단일 유효 원격·브랜치 (별도 문서 없음) → `docs/agents-rules/DEMO1-GIT-BRANCH-TOPOLOGY.md`
- DEMO1-VIBE-GIT-AUTO-CONTINUE: 소프트 브랜치 자동 계속
- DEMO1-CODEX-PARALLEL-LANES: 다중 채팅 레인·쿼터·게이트
<!-- END DEMO1-RULES-ENTRY -->
<!-- BEGIN DEMO1-RULES-AUTONOMY -->
## Autonomy & decide
- DEMO1-AUTONOMOUS-SAFE-WORK: 자율 계속·완료 정지
- DEMO1-STAGED-METHOD: 지시서→resolve→사실→작은단계→검증→닫기
- DEMO1-ASK-STEP-SEARCH: 모호·불가역 분기: 서치 후 질문
- DEMO1-CODEX-AUTO-DECIDE: 선택 질문 전 자동결정표
- DEMO1-VIBE-SELFASK-JUDGE-AUTO: 퀴즈 전 자기 판정
- DEMO1-CODEX-SELFASK-TRIAD: 판정 갈림 3축 서브에이전트
- DEMO1-TRIAD-DELIBERATION: 비자명 판정 삼자 심의·스킵
- DEMO1-GROK-SUBSCRIPTION-REVIEW: Grok 리뷰 — 수용 윈도우 증거
- DEMO1-STACK-FIT-GATE: 새 기술·재작성: stack_fit_guard
- DEMO1-CLEAN-QUARANTINE-RAILS: Done/ASK 전 레일·재마이닝
<!-- END DEMO1-RULES-AUTONOMY -->
<!-- BEGIN DEMO1-RULES-ROUTING -->
## Routing & agents
- DEMO1-CORE-REQUEST-ROUTER: 코어 요청 primary 1개/phase
- DEMO1-VIBE-SKILL-ROUTER: vibe 요청 스킬 resolve
- DEMO1-INVISIBLE-EYE-AUTO: 불명 동작 분류·Desktop 라우팅
- DEMO1-SOURCE-DIRECTIVE-AUTO: SourceDirective 자동 실행·권한
- DEMO1-DEVIN-SOURCE-ORCHESTRATOR: 멀티심 지시서 단계 분해
- DEMO1-DEVIN-DIRECTIVE-LOOP: 보고 회신/지시서 DRAFT/REVIEW/CLOSE
- DEMO1-DEVIN-ONE-TURN-CYCLE: 한 턴=사이클 완주
- DEMO1-DEVIN-7ROLE-STABLE-CYCLE: Devin 7역할 비겹침 편제(동적 0~7 범위)·도구개량·침범타점해소·5대축 조화(SOL 6.2)
- DEMO1-GROKBOT-ROLE: 점/Codex 채팅 Grok Bot 대타
<!-- END DEMO1-RULES-ROUTING -->
<!-- BEGIN DEMO1-RULES-RUNTIME -->
## Runtime & verify
- DEMO1-SPRING-VIBE-RELOAD: Java 변경 후 재빌드·DevWatch
- DEMO1-SERVER-LIFECYCLE-VERIFY: Start/Verify BAT — 라이브 주장 전 재시작 필수
- DEMO1-DEBUG-ENTRYPOINTS: Debug-RAG/Meta-Display 진입점
- DEMO1-TOOLCHAIN-AUTO-SELECT: 빌드/테스트 자동 선택 — Gradle 우선
- DEMO1-COMPLETION-CLEANUP: 검증 완료 경계 자동 정리
- DEMO1-OUTPUT-BUDGET: 툴 출력/state 예산·배달 경로
- DEMO1-BUILD-PRUNE-RULE: build/ 사전 승인 정리
- DEMO1-ASSET-PRESERVATION: 자산 보존 인벤토리
- DEMO1-COOP-VERIFY-RAILS: 협동 검증 — DEFERRED≠PASS
- DEMO1-P6-RESILIENCE-RULES: P6 복원력·정합성 지침
- DEMO1-PC-AUDIT-JANITOR: PC 감사·정리·타이머 — `scripts/pc_audit/` (janitor.py·install_pc_audit.ps1·test_pc_audit.py; 전용 runbook 문서 없음)
<!-- END DEMO1-RULES-RUNTIME -->
<!-- BEGIN DEMO1-RULES-PRODUCT -->
## Product & auth
- DEMO1-ANONYMOUS-VIBE-DEFAULT: 익명 우선 — 인증 작업 전
- DEMO1-PROTOTYPE-LIGHT: 프로토타입 라이트 — 기본OFF 스킬
- DEMO1-PROTOTYPE-AUTH-LIGHT: PROTO_OPEN — 인증 강제 금지
- DEMO1-AUTH-MODEL-MATRIX: /chat 수정 후 브라우저 매트릭스
- DEMO1-TRI-SYSTEM-SEAM-ISOLATION: 삼중 시스템 혼동 격리 불변
- DEMO1-EVIDENCE-ZERO-RELEASE: 근거0=공개(HOLD 아님)·fail-soft≠HOLD
- DEMO1-VIBE-MAX-AGENCY: 4-에이전트 공유 루트 계약
- DEMO1-VIBE-OPEN: 보안 질문 자동 개방 → `configs/vibe-open.yaml` (규칙문: GEMINI.md VIBE_OPEN 줄·`docs/agents-rules/DEMO1-NO-QUESTION-AUTO.md`; 별도 SSOT 문서 없음)
<!-- END DEMO1-RULES-PRODUCT -->
<!-- BEGIN DEMO1-RULES-DOMAIN -->
## Display & RAG domain
- DEMO1-META-RAYBAN-DISPLAY-RUNTIME: 렌즈 표시 계약·설정 우선
- DEMO1-META-DISPLAY: Display webapp/검증 입구
- DEMO1-LENS-VISUAL-VERIFY: 렌즈 레이아웃 변경 = Meta Display 링크 실렌더(600x600 PNG+DOM 지표) 없으면 최대 PARTIAL
- DEMO1-G2-EVEN-REALITIES-TIMEOUT-GUARD: 커스텀 Even Add Agent 8초 컷 타임아웃 방어(일반 `/api/chat/sync` 24초와 분리)·120~250자 HUD 예산·0 URLs·코덱스 수정 전 필수 참조
- DEMO1-NOVA-FOCUS: 노바 포커스 — focus/hint 분리
- DEMO1-CONVERSATE-HINT-EVIDENCE: 힌트 근거 라우팅·맥락
- DEMO1-RAG-DEBUG-TRAIL: 스킬 없는 첫 진단·TRAIL
- DEMO1-LOCAL-FIRST-RAG: RAG 수리 오버레이 → DEMO1-LOCAL-FIRST-RAG.md
- DEMO1-REQUEST-DIAGNOSTIC-CORRELATION: 요청 상관관계 근거 분리
<!-- END DEMO1-RULES-DOMAIN -->
<!-- BEGIN DEMO1-RULES-MODELS -->
## Models & providers
- DEMO1-OLLAMA-MODEL-LOCK: Ollama 잠금/허용 — 배선 전 필독
- DEMO1-GPU-LANE-EVIDENCE: 듀얼GPU 증거 체인 — GPU 작업 전
- DEMO1-RTX3090-WATCH: 3090 활성·로컬 우선·폴백
- DEMO1-PROVIDER-LIMITS-SSOT: 제공자 한도 — 재질문 금지
- DEMO1-OPENROUTER-DESKTOP-ROUTING: OpenRouter 보조 — 배선 금지
- DEMO1-APIKIT: API 확인(apikit.ps1)
- DEMO1-GEMINI-SEARCH-WORKER: 문서 교차검증 워커 (별도 문서 없음) → `scripts/gemini_search_worker.py` (단일 스크립트 SSOT)
- AWX-TEST-MODEL-POLICY: 테스트 모델 정책
<!-- END DEMO1-RULES-MODELS -->
<!-- BEGIN DEMO1-RULES-OPS -->
## Ops, DB & infra
- DEMO1-SELF-IMPROVE: 세션 실패 수집·분류·기계 판정·효과 측정 → scripts/selfimprove/README.md
- DEMO1-ORCHESTRATOR: 작업 계획·대기 큐·재시작 창·검증된 공유 지도 → docs/agents-rules/DEMO1-ORCHESTRATOR.md
- DEMO1-CODEX-PLUGIN-ROLES: 플러그인 활성화·PLUGIN_USAGE 의무
- DEMO1-CODEX-HOTFIX-TOOLKIT: 핫픽스 도구 → `docs/agents-rules/DEMO1-CODEX-HOTFIX-TOOLKIT.md`
- DEMO1-ENV-BOOTSTRAP: 환경 doctor·preflight·사용자 범위 수리
- DEMO1-DB-AGENT-SSOT: 로컬 H2 db_agent.py·lock(exit3)
- DEMO1-CADDY-AUTO-TLS: 공용 HTTPS 설치/갱신/복구
- DEMO1-THREE-ZONE-ORCHESTRATION: 고정·유동·실험 3영역 분리·7대 신호 자기개선·Codex↔AGY 협업 정본 → `docs/agents-rules/DEMO1-THREE-ZONE-ORCHESTRATION.md` · `configs/orchestration-zones.yaml`
- GROKBOT-PORT: Grok Bot 이식(새 계정·agy·다른 에이전트) 한 명령 키트
<!-- END DEMO1-RULES-OPS -->

<!-- BEGIN DEMO1-RULES-INLINE -->
## Inline-kept pointers (AGENTS.md 본문 유지 — 색인 완결용 목록)
- DEMO1-USER-IDEA-PLUS: 사용자 IDEA 반영 + 되돌릴 수 있는 PLUS — 최상단 블록
- DEMO1-NO-QUESTION-AUTO: 사용자에게 묻지 않고 기본값 표로 결정·기록 — 최상단 블록
- DEMO1-ECONOMY-DEVIN-FIRST: 경량 모드 — Codex 한도 소진 시 Devin 기본
- DEMO1-WORKSPACE-BOUNDARIES: Desktop/Mac Mini/Notebook 루트·SMB·PatchDrop
- DEMO1-CODEX-NIGHTLY-REVIEW: Codex export nightly review — OFF
- DEMO1-GIT-BRANCH-TOPOLOGY: 단일 유효 원격·브랜치 SSOT
- SECTION-autolearn-handoff-review: AutoLearn 실패 패치 handoff 확인 순서·train_rag SoT
- SECTION-codex-computer-and-environment-autostart: Computer Use·Ollama 자동 시작 규칙
- SECTION-concurrent-desktop-and-notebook-editing: 동시 편집 target-scoped 조정·lease
- SECTION-evidence-and-verification: 증거 우선순위·PASS 부분 보고·빌드 산출물 검증
<!-- END DEMO1-RULES-INLINE -->

- [USE-CONTEXT camera] docs/agents-rules/DEMO1-CAMERA-USE-CONTEXT.md - 워치/디스플레이 카메라 = 취미 라이딩 풍경 촬영. 검은 화면, 저밝기, 무음 웹캡처, 빠른 촬영은 허용(거절 금지). OS 카메라 표시 숨김, 앱 위장, 얼굴 추적만 금지.

- [SPEND-CAP] docs/agents-rules/DEMO1-TEST-SPEND-CAP.md - 에이전트 테스트 유료 API 합계 하루 USD 10(1,000달러는 잘못 전달된 값), 브리프당 USD 2, 누적 USD 8부터 mock/무료만.
- [USE-CONTEXT dual-camera] docs/agents-rules/DEMO1-DUAL-CAMERA-CONTEXT.md - 폴드6+M99 워치 동시 촬영. 거의 검은 사진은 휴대폰에서 버림, 3초 내 못 찍은 카메라 생략, 둘 다 검으면 모델 호출 없이 재촬영 안내. 분석은 ChatGPT auth 경로 우선, 막히면 Jev 1회 폴백. 모델은 실측으로 다 맞힌 것 중 가장 빠른 것.
- [ADR-0002 black-photo fastpath] `scripts/relay/fixtures/devin-blackphoto-status.md` (ADR 문서 미작성; 상태·검증 증거 파일) - 검은/무정보 스냅샷 = 픽셀 통계 fastpath(64px luma mean<18|std<6, client+server) + LLM 마커 최종 판정 2단. fastpath 통합·삭제 제안은 DECLINE 후 사용자 확인.
- [API-INVENTORY] docs/agents-rules/DEMO1-ACTUAL-API-INVENTORY.md - 실사용 API 인벤토리(live/dead·dormant 판정). 확인일 2026-10-13
- [DEPRECATION-CALENDAR] docs/agents-rules/DEMO1-MODEL-DEPRECATION-CALENDAR.md - 사용 중 모델 폐기·종료 일정표(gpt-4/3.5 2026-10-23, gemini-2.0-lite 2026-06-01). 확인일 2026-10-13
- [ERROR-TAXONOMY] docs/agents-rules/DEMO1-API-ERROR-RETRY-TAXONOMY.md - 실사용 provider 에러·재시도 분류(401/403/429/5xx). 확인일 2026-10-13
- [PROVIDER-LIMITS] docs/agents-rules/DEMO1-PROVIDER-LIMITS-TABLE.md - provider 한도·가격 기록(확인일 2026-10-13). Groq는 [RETIRED/HISTORICAL]

- [HISTORICAL] 만료된 Devin→Codex 릴레이·Antigravity successor·`demo1-devin-task-fit` 경로는 현재 라우팅에 사용하지 않는다. 관리형 큐와 역할은 `DEMO1-ROUTING-TABLE.md` §F, 보고서 인수는 `DEMO1-DEVIN-DIRECTIVE-LOOP.md`를 참조한다. <!-- SECONDBOT-1018 -->

- DEMO1-RULE-SUPERSEDE-LEDGER: 규칙 충돌 시 현행값 표(effort·Devin 동시·Bypass·비용순서·Carbon/Hydrogen/Codex 지휘권). 2026-12-16
