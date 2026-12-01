# DEMO1-RELAY-COLLECTOR — 에이전트 릴레이 수집기 운용 런북

`scripts/relay/` = Devin(2026-10-16 종료)·Codex·Grok CLI·Antigravity·Grok Bot
산출물을 한 곳에 모아 중복 제거 → 역할 큐 → 지시서 생성 → 상태판·종료까지
관리하는 stdlib Python 도구. 실행자 교체는 `configs/relay/agents.yaml` 편집만으로
된다(코드 수정 없음).

## 진입점

```
python -B -m scripts.relay ingest            # 어댑터 산출물 -> inbox.jsonl (dedup)
python -B -m scripts.relay triage            # inbox -> queue.jsonl (역할/소유 배정)
python -B -m scripts.relay status            # BOARD.md (queued/in-progress/done/blocked + lease GO/QUEUED_BEHIND + STALE)
python -B -m scripts.relay brief <id>        # PASTE_<TAG>_<topic>_<date>.txt 생성 + brief_lint PASS 시 handoff
python -B -m scripts.relay close <id> --evidence <path> [--result DONE|PARTIAL|HOLD|BLOCKED]
```

옵션: `--root <repo>`(기본 프로젝트 루트), `--config <path>`(agents.yaml 대체),
`ingest --agent <name>`(한 어댑터만).

## 일일 루틴 (Devin 없이 Grok Bot/Grok CLI/Antigravity 운용)

1. `ingest` — 각 에이전트가 쌓아둔 산출물을 읽어 `data/agent-relay/inbox.jsonl`에
   정규화 항목으로 추가한다. 같은 (files_touched + claim)은 sha256[:16] 키로
   합쳐지고 evidence만 병합된다.
2. `triage` — 미배정 항목을 역할 큐(`queue.jsonl`)로 옮긴다. 라우팅:
   hot file(ChatWorkflow/LangChainConfig/HybridWebSearchProvider)이 걸리면
   그 파일 소유 역할로 강제, 아니면 type→role 맵(fix/blocker→precise-patch,
   finding→live-verify, question→doc).
3. `status` — BOARD.md를 확인한다. QUEUED_BEHIND는 남의 live lease가
   target을 잡고 있다는 뜻 → 해당 항목은 건너뛴다. STALE = stale_hours(기본 6)
   이상 갱신 없음.
4. `brief <id>` — 실행할 항목의 지시서를 만든다. brief_lint PASS일 때만
   handoff된다: `file_drop`은 설정 dir로 복사(sha12 기록), `dispatch`는
   Preview 명령만 기록(실행은 사람), `queue_append`는 devin.md에 `- [ ]` 한 줄.
5. `close <id> --evidence <경로>` — 완료 처리. 같은 goal이 PARTIAL/HOLD로
   3회 닫히면 자동 종료 + `data/agent-queue/orch-ticket-relay-esc-*.json`
   에스컬레이션 티켓 + devin.md ESC 한 줄(기존 규칙:
   `docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md` F10,
   `docs/GROKBOT_BOT_RULES.md`).

## 어댑터 교체 (에이전트가 바뀔 때)

`configs/relay/agents.yaml`만 수정한다 (JSON 문법 — stdlib json으로 읽힘):

- `roles.<role>` = 담당 어댑터 이름. 예: Codex 복귀 전 precise-patch를 Grok CLI로
  → `"precise-patch": "grok-cli"`. 소유자·PASTE 태그·handoff 경로가 즉시 바뀐다.
- 어댑터 추가/제거 = `adapters.<name>` 블록 편집. `enabled:false`면 스캔·배정
  모두 건너뛴다. `brief_agent_tag` ∈ DEVIN/CODEX/GROK/AGY.
- `output_globs`는 repo 상대 또는 절대/`%ENV%` 경로. `"mode":"lines"` +
  `"match"` 정규식이면 파일을 줄 단위 항목으로 읽는다(ideas.md 등).
- `handoff.kind`: `file_drop`(dir 복사) | `dispatch`(ps1 Preview 기록,
  auto_run=true여도 Preview까지만) | `queue_append`(devin.md) | `none`.

현재 어댑터 경로 근거(2026-10-13): codex `var/grokbot-codex-runs/*/`
(codex_dispatch.ps1), grok-cli `var/grokbot-grok-runs/*/`(grok_dispatch.ps1,
미관측·유지), antigravity `%USERPROFILE%/.gemini/antigravity-cli/log/cli-*.log`
(agy_log_health.py 근거; agy 보고 디렉터리는 확인 필요), grokbot
`data/agent-handoff/grokbot/bot_episodes.jsonl` + 큐 줄, devin
`data/agent-handoff/devin-*`·`codex-autonomy/devin-*` 보고서.

## 문제 시 대처

- brief lint FAIL → handoff 안 됨. 지시서 본문의 [ANTI-STOP]/Acceptance/NOT_RUN
  여부를 확인하고 템플릿(`scripts/relay/brief.py`)을 고친다.
- QUEUED_BEHIND가 계속 → `agent_scope_lease.py check --path <target>`으로
  소유자 확인. 남의 lease는 강제 해제 금지, 정상 종료 요청만.
- 같은 goal PARTIAL 3회 = 자동 종료·에스컬레이션 — 4회차 지시서를 만들지 않는다.
- `data/agent-relay/`는 git 제외 런타임 상태다. 초기화해도 inbox는 다음
  ingest에서 재구축된다(원본은 어댑터 산출물).
- 비밀값은 저장 전 `_SECRET_VALUE_RES`로 마스킹된다. .env는 절대 읽지 않는다.
