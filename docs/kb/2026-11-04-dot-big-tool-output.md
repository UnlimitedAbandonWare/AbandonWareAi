# 2026-11-04 DOT 큰 도구 출력 계량 (dotperf 3/12)

질문: 20KB 넘는 rollout 라인은 무엇이 만들고, 줄이면 입력 토큰을 얼마나 아끼는가.
측정 도구: `scripts/dotperf/big_output_report.py` (읽기 전용, 이번 작업 산출).

## 결론 (측정값)

DOT 장기 스레드 `rollout-2026-10-12T11-25-03-01a12ded…jsonl` (25,240,363B,
6,869줄) 기준 **20KB 초과 101줄 / 4,872,451B (~4.65MB, 파일의 19.3%)**.
전체 sessions(15파일, 10,188줄)은 **254줄 / 13,217,624B (~12.6MB)**.

| 순위 | 버킷 | n | bytes | ~토큰(bytes/4) | 대안 절감 ~토큰 |
|---:|---|---:|---:|---:|---:|
| 1 | item_completed/CommandExecution | 78 | 4,152,750 | 1,038,162 | ~934k |
| 2 | tool_output/exec | 69 | 2,466,041 | 835,580* | ~752k |
| 3 | context/world_state | 28 | 1,894,855 | 473,703 | 정책 항목 |
| 4 | bootstrap/instructions | 36 | 1,555,604 | 388,889 | 정책 항목 |
| 5 | context/compaction_snapshot | 8 | 1,496,786 | 374,193 | 정책 항목 |
| 6 | item_completed/McpToolCall | 11 | 976,227 | 244,052 | ~207k |
| 7 | bootstrap/session_meta | 15 | 368,221 | 92,050 | 정책 항목 |
| 8 | item_completed/FileChange | 3 | 81,942 | 20,485 | ~17k |
| 9 | other/custom_tool_call(대형 인자) | 3 | 71,347 | 17,835 | ~15k |
| 10 | tool_output/js | 1 | 63,579 | 15,894 | ~14k |

\* exec 출력은 `Warning: truncated output (original token count: N)`이 있으면
N을 실측 사용 — 전체 sessions에서 절단 전 원래 토큰 합계 **562,888**(사실).

명령 시그니처 분포(사실): CommandExecution **file_dump 54** / python 15 /
search 7 / git 2. exec 출력도 **file_dump 43** / python 9 / search 5 / git 3.
즉 **가장 큰 단일 원인 = 통째 파일 덤프(`Get-Content`류) 출력**.

## 사실로 확인된 구조

- `item_completed/CommandExecution`과 `tool_output/exec`는 같은 쉘 출력을
  한 번씩 더 저장한다(대상 파일에서 33 vs 36, 크기 쌍 매칭) — 디스크·재개 파싱
  기준으로 대형 출력이 **이중 기록**된다(사실). 컨텍스트 재주입은 exec 출력 쪽.
- 대상 파일에서 20KB 초과 tool_output 36건 중 **23건이 truncation 경고를
  달고도 20KB+**(사실). 도구 절단 후에도 입력비용이 남는다.
- 덤프 대상 상위(사실): `data/agent-handoff/codex-autonomy/nova-guest-demo-*`,
  `data/agent-intents/BOARD.md`(3회), `Downloads\PASTE_CODEX_*.txt`,
  `scripts/agent_scope_lease.py`, `main/java/.../NovaFocusService.java`,
  `GuestDemoFilter.java`, `SKILL.md` 다수 — 반복 재열람 패턴.
- `world_state`는 턴마다 `state.agents_md.text` 전문을 재스냅샷(대상 파일
  12회×~58KB). compaction 스냅샷은 `replacement_history` 통째(최대 212KB/건).

## 기준선 → 개선 예상치

- 기준선(before, 사실): 대형 라인 ~1.34M 토큰 추정(대상 파일), 전체
  sessions ~3.52M. 이 중 명령 대안으로 줄일 수 있는 풀(exec+CommandExecution
  +MCP+js)은 **~2.1M 토큰/전체 sessions**.
- 개선(after, 추정): ALT 비율(file_dump/search/python 0.10, gradle 0.05,
  listing 0.20, other 0.15) 적용 시 명령대안 풀의 **~90% 절감 → ~1.9M 토큰**.
  `demo1-output-budget` 규칙을 DOT에도 적용하는 것과 동일 레버.
- 추정 한계: bytes/4 토큰 환산은 경험칙. 절단 표시가 없는 출력은 bytes/4,
  있는 건 표기된 original token 사용(상한 아닌 실측).
- 정책 풀(world_state/instructions/compaction ~1.24M 토큰/전체)은 명령 대안이
  없고 **AGENTS.md 크기·world_state 재스냅샷 빈도·컴팩션 주기**가 레버
  (추정 — 별도 계량 필요, 4/12 후속).

## 대안 표 (원인 → 명령 → 예상 절감)

| 원인 sig | 대안 | 남는 비율 |
|---|---|---:|
| file_dump (Get-Content 통째) | `out_peek.py --head/--tail`, `rg -n '<pat>'`, `Get-Content \| Select -Skip N -First M` | 0.10 |
| search (rg/Select-String 무제한) | `rg -m N`, `--count`, `-l` | 0.10 |
| python stdout | 파일 리다이렉트 + `out_peek.py` | 0.10 |
| gradle | `--console=plain`+tail 또는 JUnit XML | 0.05 |
| listing | `-Name`+`-Depth`/`-First` | 0.20 |
| web/db/test | 파일 저장+peek / `LIMIT` / `--failed` | 0.10~0.15 |
| McpToolCall 대형 결과 | 결과→파일 + peek | 0.15 |
| 반복 재열람(handoff·BOARD·SKILL) | 1회 읽고 요약을 state에 보관 | (횟수×) |

## 재현 명령

```powershell
cd C:\AbandonWare\demo-1\demo-1\src
python -B scripts\dotperf\big_output_report.py --selftest          # PASS (hermetic)
python -B scripts\dotperf\big_output_report.py                     # 전체 sessions
python -B scripts\dotperf\big_output_report.py --file 'C:\Users\nninn\.codex\sessions\2026\10\12\rollout-2026-10-12T11-25-03-01a12ded-85ea-7973-8092-062e0e3f465c.jsonl'
python -B scripts\dotperf\big_output_report.py --out <out.json>    # JSON 저장
```

측정 산출: `data/agent-handoff/devin-dotperf-bigout-4e7ad6ef/bigout_01a12ded.json`,
`bigout_all_sessions.json`.
