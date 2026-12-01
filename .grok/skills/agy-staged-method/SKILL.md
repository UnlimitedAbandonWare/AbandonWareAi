---
name: agy-staged-method
description: Use when starting any new PASTE/directive or goal on demo-1 from Grok — enforces the 6-gate work order (one goal, tool resolve, facts, staged steps, verification, close).
---

# agy-staged-method (Grok CLI staged work order)

기본 작업 순서: **지시서 하나 → 도구 resolve → 사실 → 단계 → 검증 → 닫기 → 다음**.

## When

- 새 PASTE/지시서·조정 목표로 작업을 시작할 때 — 6게이트(G1~G6) 순서를 먼저 확인
- 에이전트 교대·목표 전환 직후 다음 단계를 잡을 때
- "야생/랜덤/감으로" 작업이 의심될 때 — resolve 미실행, 사실 근거 0건, 단계 표기 0건

## Do (G1~G6)

1. **G1 목표 1개** — 활성 목표 1개, journal purpose 1개 (SERIAL_LANE). 두 목표를
   한 턴에 합치지 않는다.
2. **G2 도구 resolve** — `python -B scripts/dot_tool_pick.py "<ask>" --text`
   1회. `intent: null`이면 스킬 없이 진행한다 (`--table` 전체 표, `--verify`
   매핑 파일 존재 검증, `--recipe <intent>` 명령 1줄). `--help` 탐침·SKILL.md
   재독으로 라우팅을 대체하지 않는다.
3. **G3 사실 확인** — file:line 근거 또는 `확인 필요` 표기 후에만 수정·전달.
4. **G4 작은 단계** — W0→Wn/단계 마커로 쪼개고 한 번에 한 seam. 여러 seam이면
   `agy_fleet_validate`/`agy_fleet_launch`(또는 CLI
   `python -B scripts/devin_fleet_orchestrate.py validate|launch`)에 file-disjoint
   브리프로 나눠 위임하고 `agy_fleet_pulse`/`agy_fleet_evidence`/dual SOL 6.2로
   추적한다. `grok_devin_fleet.py`는 managed lane이 없을 때만 legacy fallback이다.
5. **G5 검증** — 실제 명령 + exit code를 Acceptance 칸에 기록; 안 돌린 것은
   NOT_RUN. 추측 패치·재현 없는 대량 변경 금지.
6. **G6 닫기** — 결과 1줄을 `C:\Users\nninn\Downloads\GROK_DOT_CHANNEL.md`
   에 추가(`chan.py append --from grok --to dot --kind DONE|INFO` 또는 직접
   한 줄), 작업 폴더에 result.md/result.json 기록, 다음 목표는 새 턴.

붙이기 전 검사:
```powershell
python -B scripts/staged_method_check.py --brief <PASTE>   # PASS|WARN|FAIL + 누락 게이트
python -B scripts/dot_brief_check.py --brief <PASTE>
```

## Do not

- 도구 resolve 생략, `@skill` 나열로 라우팅 대체 (SKILL_SCATTER)
- file:line 없는 추측 전달·패치 지시, RED/재현 없는 대량 변경 위임
- 한 세션에 목표 합치기, 읽기만으로 완료 주장
- Acceptance/HOLD 보고 전 새 목표 시작 — goal-switch barrier가 먼저
- receipt/ACK를 worker의 source proof로 승격 — 증거는 명령+exit 결과뿐

## SSOT

`docs/agents-rules/DEMO1-STAGED-METHOD.md` — 6게이트 표·금지·도구 호출 순서.
라우팅 표: `docs/agents-rules/DEMO1-ROUTING-TABLE.md` (세션당 1회).
