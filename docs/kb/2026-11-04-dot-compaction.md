# DOT(Codex) compaction 계량 — 2026-11-04

측정자: devin (dispatch dotperf-compact-4f44e2cf) · 도구: `scripts/dotperf/compaction_report.py`
대상: `~/.codex/sessions/2026/10/12/rollout-2026-10-12T11-25-03-01a12ded-85ea-7973-8092-062e0e3f465c.jsonl`
(25.2MB, 6,869줄 — DOT 장기 스레드). 읽기 전용 측정, 세션/설정 변경 없음.

## 설정 사실 (~/.codex/config.toml:1-3)

- `model_auto_compact_token_limit = 300000` (config.toml:2)
- `experimental_compact_prompt_file = "~/.codex/compact_prompt.md"` (config.toml:3, 1,296B)
- `model_context_window = 475000` (rollout token_count 관측값)

## 측정값 (evidence: data/agent-handoff/devin-dotperf-compact-4f44e2cf/compaction-01a12ded.json)

### 압축 시점 — 6회, 직전 input tok

| # | line | 시각(UTC) | 직전 input | 한도 초과 | 직후 input | 감소율 | post 윈도우 wall |
|---|------|-----------|-----------|----------|-----------|--------|------------------|
| 1 | 858 | 04:01 | 382,132 | +82,132 | 53,464 | 86.0% | 74.1min |
| 2 | 1865 | 05:15 | 299,072 | -928 | 54,286 | 81.9% | 240.6min |
| 3 | 2954 | 09:16 | 330,204 | +30,204 | 53,438 | 83.8% | 74.2min |
| 4 | 3773 | 10:30 | 337,702 | +37,702 | 52,164 | 84.6% | 104.7min |
| 5 | 4868 | 12:15 | 304,127 | +4,127 | 51,848 | 83.0% | 134.9min |
| 6 | 6057 | 14:30 | 297,278 | -2,722 | 52,021 | 82.5% | (EOF) |

합계: pre min 297,278 / max 382,132 / mean 325,086 · 감소율 평균 83.6% ·
한도초과 평균 +25,086. 300k 한도는 대략 유효하나 최대 +27% overshoot(#1).

### overshoot 비용 (윈도우 0, 첫 압축 전)

- token_usage_record 78건 중 input>300k = 24건, 초과분 합계 874,678 tok.
- 즉 한도가 정확히 발동했다면 이 윈도우에서 최대 ~875k input tok 절감 가능.
- 대부분 cached(cached_input 376,192/377,588)라도 입력 처리·지연·할당 소진은 동일.

### 압축 후 손실 대리지표 (다음 압축 또는 EOF까지의 윈도우)

- post 윈도우 합계: tool_calls 573, file_reads 190, **재읽기 48 (25.3%)**,
  지시위반(금지 git/삭제/시크릿 패턴) **0**.
- 재읽기 분포: win3=7, win4=22, win6=19 — 이전에 읽은 파일을 압축 후 다시 읽음.
- 재읽기 1회 = exec 호출 + 파일 본문 재주입(수 KB~수십 KB) → 컨텍스트 재팽창.

## 해석

1. 한도 300k 자체는 작동하지만 overshoot 허용(최대 382k) → 윈도우당 최대
   ~875k tok 초과 입력. 한도 즉발 또는 사전 경고 트리거가 유효.
2. 압축 요약은 잘 작동(post ~52k, 83.6% 절감)하나 "이미 읽은 파일" 목록이
   보존되지 않아 재읽기 25.3% 발생. compact_prompt.md 에 read-registry 1줄
   추가로 개선 여지(아래 예측).
3. 압축 직후 지시 위반 0 — 압축이 규칙 준수를 해치지 않음(부정 결과).

## After 예측 (proposal.patch = STAGED, 미적용)

| 항목 | before(측정) | after(예상) | 근거 |
|------|-------------|------------|------|
| 윈도우 초과 입력 | max +82k, 윈도우0 +875k | ≈0 (한도 즉발) | 측정 상한=트리거 지연분 |
| 재읽기 비율 | 48/190 = 25.3% | ≤10% | read-registry 보존 시 재읽기 동기 소거 |
| 재읽기 호출 | 48회/세션 | ≤19회 | same-share 적용 |
| 압축 후 입력 | ~52k (83.6% 절감) | ~55k (+3KB 레지스트리) | 60경로×60B 추정 |
| 지시 위반 | 0 | 0 | 유지 |

## 재현 명령

```powershell
python -B scripts\dotperf\compaction_report.py --selftest          # PASS
python -B scripts\dotperf\compaction_report.py --file <rollout.jsonl>          # 표
python -B scripts\dotperf\compaction_report.py --file <rollout.jsonl> --json   # JSON
```

연관: `.agents/skills/demo1-codex-context-compaction/SKILL.md` (RESUME 카드,
WP 경계 수동 압축), `docs/kb/2026-11-04-dot-log-location.md`,
`scripts/dotperf/dot_scorer.py` (전체 스코어 SSOT).
