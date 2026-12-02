---
title: DOT 도구 오류·재시도 낭비 계량 (scripts/dotperf/tool_error_report.py)
verified_at: 2026-11-04
review_by: 2027-02-02
triggers: dotperf, tool_error_report, 도구 오류율, 재시도 낭비, retry waste, nonzero exit, cp949, path not found, truncated output, rollout jsonl
---

# DOT 도구 오류·재시도 낭비 계량 (2026-11-04)

DOT(Codex) rollout 의 도구 호출을 출력 텍스트 기준으로 분류해 오류 유형별
빈도·낭비 토큰·재시도를 계량한다. 읽기 전용 — rollout jsonl 만 입력.

## 도구

- SSOT: `scripts/dotperf/tool_error_report.py` (schema `dotperf-toolerr-v1`)
- 테스트: `python -B scripts/dotperf/tool_error_report.py --selftest` → PASS
  (합성 fixture: 오류 5종·재시도 1·절단 1·미페어 1 단정, 2026-11-04)
- 입력 기본값: `~/.codex/sessions` 전체 walk; `--file` 단일 rollout,
  `--retry-window N`(기본 10), `--json`, `--out <file>`(UTF-8 저장).
- 낭비 추정: `인자바이트/4 + 출력토큰`. 출력토큰은 임베디드
  `original_token_count` 최댓값 우선, 없으면 출력바이트/4 — 상한 근사치.
- 재시도 정의: 직전 10 호출 안에 동일 정규화 명령(도구명+cmd)의 실패 이력.

## 재현 명령

```
python -B scripts/dotperf/tool_error_report.py --selftest
python -B scripts/dotperf/tool_error_report.py `
  --file C:\Users\nninn\.codex\sessions\2026\10\12\rollout-2026-10-12T11-25-03-01a12ded-85ea-7973-8092-062e0e3f465c.jsonl `
  --out data/agent-handoff/devin-dotperf-toolerr-b5a0f350/toolerr-longthread.json
python -B scripts/dotperf/tool_error_report.py `
  --out data/agent-handoff/devin-dotperf-toolerr-b5a0f350/toolerr-allsessions.json
```

## 측정값 (BEFORE, verified_at 2026-11-04)

### A. DOT 장기 스레드 단독 (rollout-2026-10-12, 25.2MB, 6,869줄)

| 지표 | 측정값 | 비고 |
|------|--------|------|
| 도구 호출 / 오류 | 650 / 126 (19.4%) | 미페어 pending 38 |
| error_waste_tokens | 204,249 | 실패 호출의 인자+출력 추정 합 |
| retries / retry_waste | 0 / 0 | 정확히 동일 명령 재실행 없음 |
| 절단 출력 / 원본 토큰 | 96 / 569,355 | 출력 예산 초과분 — 오류 낭비의 2.8배 |
| exit_code 히스토그램 | 상세는 toolerr-longthread.json | |

유형별: `nonzero_exit` 80 (63.5%), `command_not_found` 17, `path_not_found` 15,
`error_marker` 4, `unicode_cp949` 4, `parser_error` 3, `access_denied` 2,
`timeout` 1. `ps_statement_separator`('&&')·`rejected_promise` = 0 관측.

### B. 전체 세션 (14 rollout, 1,024 호출)

| 지표 | 측정값 | 비고 |
|------|--------|------|
| 오류율 | 176/1024 = 17.2% | dot_scorer 기준선 25.0% 와 방법 차이(하단) |
| error_waste_tokens | 359,377 | 실패 호출 총 추정 |
| retries / retry_waste | 10 / 1,490 | 전부 2026-08-22 rollout — 동일 명령 반복 |
| 절단 출력 / 원본 토큰 | 115 / 1,011,293 | ≈101만 tok — 최대 단일 낭비원 |
| 미페어(출력 없는 호출) | 53 | pending 호출 |

유형별(전체): `nonzero_exit` 105 (59.7%), `command_not_found` 22,
`path_not_found` 17, `error_marker` 9, `unicode_cp949` 6, `timeout` 6,
`access_denied` 6, `parser_error` 5. `ps_statement_separator` = 0.

## 상위 5 예방 포인터 (proposal — 적용 안 함, STAGED 전용)

근거 수치는 B 표. 세부 문구는
`data/agent-handoff/devin-dotperf-toolerr-b5a0f350/proposal.patch`.

| 순위 | 유형 (건수, 점유) | 예방 포인터 |
|------|------|------|
| 1 | nonzero_exit 105 (59.7%) | 실패 명령을 동일 형태로 재실행 금지 — 실패 시 원인 분류(경로/권한/인자) 후 수정형 1회만; `; if ($LASTEXITCODE -eq 0) {}` 패턴 고수 |
| 2 | command_not_found 22 | 실행 전 `Get-Command <tool>` (존재 확인); repo 제공 스크립트·BAT 런처 우선 (DEMO1-SPLIT-EXEC) |
| 3 | path_not_found 17 | 읽기 전 `Test-Path -LiteralPath`; 작업은 항상 프로젝트 루트 기준 상대경로 (`demo1-project-root`) |
| 4 | 절단 출력 115 (~1.01M tok) | `demo1-output-budget`: bounded read(Select -First/-Skip), JSON-via-file, `original_token_count` > 수천이면 파일 저장 후 부분 재독 |
| 5 | unicode_cp949 6 (tie timeout·access_denied) | Python 스크립트는 `sys.stdout.reconfigure(errors='replace')` 또는 `-X utf8`/`PYTHONIOENCODING=utf-8`; 콘솔 인코딩 가정 금지 |

참고: 유명한 PS5.1 `&&` 오류는 이 rollout 집합에서 0건 — exec 래퍼가
PS7/비대화형 호출을 쓰거나 이미 `;` 패턴이 정착된 것으로 추정(미증명).

## AFTER 예상치 (개선 목표와 근거)

| 지표 | 목표 | 근거 |
|------|------|------|
| 오류율 (전체) | 17.2% → ≤10% | 상위 3 유형(88.6%)이 사전 존재·경로 확인만으로 예방 가능; 명령어 검증 포인터 적용 시 절반 절감 추정 |
| error_waste_tokens | 359k → ≤180k | 오류율 절감에 비례(실패 호출당 평균 ≈2,043 tok) |
| 절단 원본 토큰 | 1,011k → ≤300k | 출력 예산 규칙 적용 시 대형 출력을 파일 경유로 전환(직접 계량: 115건 평균 8.8k tok) |
| retry_waste | 1,490 → 0 유지 | 동일 명령 재실행 금지 규칙 — 현재도 사실상 0에 근접 |

## 지표 정의·한계

- 오류 분모는 출력이 페어된 호출 + pending — pending 53건은 미판정(보수).
- 오류 판정은 출력 텍스트 정규식 + 임베디드 `exit_code` — "파일 내용에
  'Error' 문자열" 같은 오탐을 줄이려 error_marker 는 래퍼 문구(`Script failed`)
  에만 반응. nonzero_exit 는 청크 `exit_code!=0` 직접 관측.
- dot_scorer 기준선의 25.0%(256/1024)와 차이: 기준선은 명시 실패 표식 단일
  카운트, 본 도구는 유형 분류+exit_code — 방법 차이이며 상호 보완.
- 낭비 토큰은 chars/4 근사 + `original_token_count` — 실제 과금 상한 근사치.
- 재시도 탐지는 정규화 명령의 정확 일치만 — 경로만 바꾼 재시도는 미포집
  (실제 재시도 낭비는 측정값 이상일 수 있음).
- `ps_statement_separator` 0건은 "발생 안 함"의 증거이지 룰 불필요의 증거가
  아님 — 예방 룰 덕분일 가능성 포함(추정).

근거 원본: `data/agent-handoff/devin-dotperf-toolerr-b5a0f350/`
(toolerr-longthread.json, toolerr-allsessions.json, proposal.patch).
