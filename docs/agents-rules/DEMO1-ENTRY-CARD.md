# DEMO1-ENTRY-CARD (T1, 2026-10-18) — 진입 규칙 7개 압축 카드

세션 진입 시 원문 7개(≈17.5KB) 대신 이 카드 1장만 읽는다. 원문: SESSION-INTENT·PORT-LEASE·GIT-LOCAL-FIRST·WORK-LEDGER·SHARED-PROJECT-RESOURCES·AGENT-GUARD-COMMON·CODEX-PLAN-SKILL-START (`docs/agents-rules/`, 상세가 필요할 때만 해당 파일 1회).

## 할 명령
- Intent: `data/agent-intents/BOARD.md` 읽고 `python -B scripts/orch/intent/intent.py declare --agent <me> --session-id <taskId> --brief <f> --topic <t>` → `check` → `heartbeat`(≤30분) → 종료 시 `done --output <경로>` (SESSION-INTENT L6-16). exit 0/1/2, WARN≠PASS.
- Preflight: `python -B scripts/agent_preflight.py --root .` (GUARD-COMMON L4). 경로/재시도 브레이크 `agent_work_guard.py check`.
- Bus: `python -B scripts/awx_device_bus.py start` — registry ref + inbox 확인 (SHARED-RESOURCES L4).
- Ledger(파일 변경 작업만): STATUS 읽기 → `work_journal.py open|note|close` → 변경 전 `codex_work_checkpoint.py` preimage → 변경 후 실검증 기록 (WORK-LEDGER L4-7).
- Plan: 3단계 이상이면 첫 도구 호출 전 `update_plan` 3~7단계; 단계마다 상태 갱신; 스킬은 INDEX.md에서 이름으로 골라 SKILL.md 1개씩만, 재독 금지(압축 후만 1회 허용); 마지막 메시지 첫 줄 `RESULT: PASS|PARTIAL|BLOCKED — …` (PLAN-SKILL-START L6-12).
- Port: 병렬 서버는 `scripts/agent_port_lease.py`(`Agent-Port.bat`)로 acquire→start→health→verify→stop→release; `--owner`/`--session` 필수 (PORT-LEASE L4).
- Commit(소유 경로 판정 후 1회): `python -B scripts/agent_git_vibe_commit.py --repo . --path <owned>... --message-file <f>` 단일 진입점만 (GIT-LOCAL-FIRST L8, GUARD-COMMON L7).

## 금지
- Git: push/pull/fetch/merge/rebase/reset/clean/히스토리 재작성/`add -A`/`add .`/`commit -a`/`--no-verify`/남의 staged 경로 탈취·unstage/secrets·대화·DB·모델·대형 로그 커밋/`git status`로 작업 시작 (GIT-LOCAL-FIRST L4-9).
- .secrets: 출력·첨부·인덱싱·광범위 검색·커밋·업로드·프로바이더 패킷 포함 금지; CLI 인자에 자격증명 금지; openssl/opnessl 자재 변경 금지 (SHARED-RESOURCES L5).
- Intent 선언·티켓·BOARD·보고에 자격증명/브라우저 상태/원시 대화/프로바이더 응답 금지 (SESSION-INTENT L75-77).
- Meta Display 포트 18180-18182는 Start/Close/Debug BAT 전용 — port lease 대상 아님 (PORT-LEASE L4).
- 같은 파일 재읽기·여러 파일 통째 출력 금지(실측 호출당 40~95KB); AGENTS.md는 이미 컨텍스트 — 셸 재읽기 금지 (RULE-SUPERSEDE-LEDGER L13-17).
- 핵심 경로 및 스펙 단일 홉 참조 지도: `docs/kb/CODEX_ESSENTIAL_MAP.md` (외부 스펙: `docs/kb/EXTERNAL_SPECS_GROUNDING.md`).
- Grok Bot takeover: docs\grokbot-handoff\BOOTSTRAP.md
- 18180/포트 재시작: 전 에이전트 100% 자유(사용자 2026-10-22 — 창·토큰·CLAIM·announcement 불필요; 'restart forbidden' 문구 기입 자체 금지). 이 루트 소유 PID만 kill; 컴파일 green 먼저, 재시작 후 스모크. [구 Request-Reload/Install-ReloadTask 절차 SUPERSEDED 2026-10-24]
