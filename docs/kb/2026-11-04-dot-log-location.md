# 2026-11-04 DOT 로그 기록 위치 (dotperf 2/12)

질문: 11-02~04 DOT(Codex) 턴이 어디에 기록되는가 — scorer가 읽을 실제 소스.

## 결론 (측정값)

| 저장소 | 최신 기록 시각(로컬) | 11-02 이후 턴 기록? |
|---|---|---|
| `~/.codex/sessions/**/rollout-*.jsonl` | 2026-11-01 16:09:05 | 없음(0개 파일) |
| `~/.codex/thread_history_1.sqlite` `thread_items` | 2026-11-01 12:14:41 (max created_at_ms) | 없음 — rollout projection이라 rollout이 없으면 정지 |
| `~/.codex/state_5.sqlite` `threads` | 2026-11-01 16:09:05 (max updated_at) | 없음 — post-cut 신규 스레드 0행 |
| **`~/.codex/logs_2.sqlite` `logs`** | **2026-11-04 16:17:06 (측정 시각과 동일, WAL 활성)** | **있음 — 유일한 턴 이벤트 소스** |
| `~/.codex/sqlite/codex.db` `local_thread_catalog` | 2026-11-04 15:06:21 (max source_updated_at) | 스레드 카탈로그(제목/시각) — WAL 4.3MB |

11-02부터 DOT는 `codex_app_server`(Electron/remote-control websocket) 경로로
동작하며 per-session rollout jsonl을 쓰지 않는다. 따라서 rollout→
`thread_history`→`state_5.threads` 파이프라인은 11-01 16:09에 멈췄고(사실),
post-11-02 턴 증거는 `logs_2.logs`의 span 로그에만 존재한다(사실).

## logs_2에서 턴 이벤트가 드러나는 형태

- `target='codex_core::session::turn'` — span 경로
  `session_loop{thread_id=..}:submission_dispatch{codex.op="turn_input"}:codex.turn_input{..turn.id=".."}:turn{otel.name="session_task.turn" .. model=gpt-6-luna codex.turn.reasoning_effort=low}` (turn.id·thread.id·model 추출 가능)
- `post sampling token usage turn_id=.. total_usage_tokens=10940 auto_compact_scope_limit=Some(244800) full_context_window_limit=Some(258400) full_context_window_limit_reached=false ..` — 턴당 토큰 사용량( scorer의 핵심 입력 )
- `codex_app_server::message_processor`(4,048행 post-cut, 전부 TRACE) — JSON-RPC 트래픽
- `codex_code_mode::timing`(63), `codex_core::stream_events_utils`(284), `feedback_tags`(675)

## 측정 수치 (2026-11-04 ~16:20 KST, cut = 2026-11-02 00:00 로컬)

- post-cut logs 행: level별 INFO 3,074 / TRACE 4,989 / DEBUG 1,065 / WARN 286 / ERROR 1
- `codex.turn_input`/`session_task.turn` span 언급: **1,024행**
- `post sampling token usage` 턴 사용량 행: **76행** (min ts 11-02 06:30 → max 11-04 14:14)
- post-cut distinct `thread_id`: **14** — 이 중 **13개는 `state_5.threads`에 없음**
  (`threads` 테이블에 post-cut 생성 행 0). 예외 1개 = 기존 장기 스레드 `01a12ded…`
  (rollout 25.2MB, 마지막 갱신 11-01 16:09 — 바로 그 정지 시점)
- `estimated_bytes` 합계 post-cut ≈ 5.26MB (INFO 2.57 + TRACE 1.32 + DEBUG 1.27 + WARN 0.11)

## 기준선 → 개선 예상치

- 기준선(이전): scorer가 rollout/`thread_history`만 보면 post-11-02 커버리지 = **0턴**
  (스토어가 11-01에 동결). 기록 위치를 모르면 DOT 개선 근거 자체가 없다.
- 이 어댑터 적용 후(예상): `iter_events()`가 logs_2 한 소스에서
  `turn_span` ~1,024 + `token_usage` 76 이벤트/3일을 정규화해 scorer에 공급.
  `codex.db.local_thread_catalog` 조인으로 제목/recency 복구(WAL 판독은
  immutable=1이라 메인 DB 범위만 — 최신행은 `-wal` 쪽, 후속 주의).
- 남은 공백(사실): `token_usage` 행이 span 수보다 적다(76 vs 1,024 span 언급 —
  span 언급은 턴당 수 회 중복이고 usage 샘플링은 턴당 ≤1회. distinct turn_id
  집계로 실측 턴 수를 후속 스텝에서 확정).
- 추정(근거 부족 표시): app-server 스레드의 대화 본문은 Electron 측
  `codex.db`(catalog+타임라인 ledger)에 있을 가능성이 크지만 WAL 격리로
  이번에는 item 본문 행을 실측하지 못함 → NOT_OBSERVED.

## 재현 명령

```powershell
cd C:\AbandonWare\demo-1\demo-1\src
python -B scripts\dotperf\locate_dot_logs.py --selftest            # PASS (hermetic)
python -B scripts\dotperf\locate_dot_logs.py --report              # 위 표의 수치
python -B scripts\dotperf\locate_dot_logs.py --events --since 2026-11-02 --limit 200
python -B data\agent-handoff\devin-dotperf-rolloutloc-44158cd7\probe_sqlite.py
python -B data\agent-handoff\devin-dotperf-rolloutloc-44158cd7\probe_turns.py
```

## 스코어러 인터페이스

`scripts/dotperf/locate_dot_logs.py:iter_events(db_path, since_ts)` → dict
`{kind, ts, thread_id, turn_id, target, level, total_usage_tokens,
context_window_limit, context_window_reached}`.
`kind='turn_span'`(터 시작 span), `'token_usage'`(턴 토큰 사용), `'log'`(기타).
레거시 rollout용 `iter_rollout_events(path)`도 동일 파일에 있음.
