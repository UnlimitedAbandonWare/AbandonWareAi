---
title: DOT 모델·effort 설정 적합도 감사 (scripts/dotperf/model_effort_audit.py)
verified_at: 2026-11-04
review_by: 2027-02-02
triggers: dotperf, model_effort_audit, 모델 적합도, effort 분포, gpt-6.1-sol, ultra high cutover, turn_context, token_usage_record
---

# DOT 모델·effort 적합도 감사 (2026-11-04)

`~/.codex/config.toml`(화이트리스트 키만)과 rollout `turn_context`의
model/effort 분포를 spend-guard 순서·2026-11-01 ultra→high 결정과 대조하는
읽기 전용 감사. config.toml 직접 수정 없음 — 개선안은 STAGED 패치로만.

## 도구

- SSOT: `scripts/dotperf/model_effort_audit.py` (schema `dotperf-modelset-v1`)
- 테스트: `python -B scripts/dotperf/model_effort_audit.py --selftest` → PASS
  (15 checks, 2026-11-04)
- 입력: `--config`(기본 `~/.codex/config.toml`), `--sessions`(기본
  `~/.codex/sessions`), `--since`, `--expected-model/--expected-effort`
  (기본 gpt-6.1-sol/high), `--cutover`(기본 2026-11-01), `--blocked-model`.
- 턴 귀속: turn_context.turn_id ↔ token_usage_record.turn_id 조인 →
  (model, effort) 쌍별 토큰 합산.

## 재현 명령 (이번 측정 그대로)

```
python -B scripts/dotperf/model_effort_audit.py \
  --out data/agent-handoff/devin-dotperf-modelset-5fd36ac1/model-effort-all.json
python -B scripts/dotperf/model_effort_audit.py --since 2026-10-21 --json   # 14일 창
```

## 측정값 (BEFORE, verified_at 2026-11-04)

전 기간 rollout 15개 파일 (14일 창과 동일 — 최신 rollout이 11-01에서 멈춤).

| 지표 | 측정값 | 근거 |
|------|--------|------|
| config model | `gpt-6.1-sol` | `~/.codex/config.toml:8` |
| config effort | `high` | `config.toml:13` (11-01 codexopt, ultra→high) |
| config auto-compact | 300,000 tok | `config.toml:2` |
| effort 분포 (턴, 전 기간) | ultra 30/38 (79%), medium 4, low 3, high 1 | audit `by_effort` |
| model 분포 | gpt-6.1-sol 27, gpt-5.6-sol 8, gpt-6.1-terra 3 | audit `by_model` |
| (model\|effort) 토큰 | sol\|ultra 128.2M / 전체 귀속 129.9M (98.7%) | audit `by_pair` |
| cutover(11-01) 후 ultra 턴 | 8 — 전부 11-01 11:47~12:02 KST 버스트 | 아래 해석 |
| cutover 후 이형 모델 | gpt-6.1-terra medium 3턴 (11-01 11:49~11:54 KST) | rollout …57bc.jsonl:8,110,154 |
| stale 차단 모델 사용 | 0건 | spend-guard `block_stale_auto_models` |
| usage 고아 레코드 | 0/853 (전부 턴 조인) | audit totals |

## 판정: VERDICT=MISMATCH 이지만 실질 정합 — 전환 버스트 효과

- **config 자체는 정합.** sol+high는 spend-guard OAuth 우선 순서(`configs/
  agent-api-spend-guard.yaml:28`, codex_credits/OAuth 레인)와 11-01 사용자
  결정(`config.toml:13` 주석)에 부합.
- **cutover 후 위반 8건은 전부 같은 날 11:47~12:02 KST** — codexopt 변경 직후
  전환 창(±30분)의 in-flight/per-run 턴. 날짜 단위 비교가 같은 날 변경 직전·
  직후 턴을 몽땅 잡는다. per-run ultra는 judge/root-cause에 허용되므로
  회귀 증거로는 부족 → `추정: 전환 버스트, 양호`.
- low×3·medium×4·terra×3 전부 11-01 11:44~12:14 KST 동일 버스트 = 튜닝 A/B
  탐침 성격. 이후(11-02~04) 새 rollout jsonl 0개라 지속 여부 미관측 —
  `dotperf-rolloutloc` 레인 과제와 동일 공백.
- 5.6-sol ultra 8턴은 08-22 장기 스레드 잔재(마지막 10-21) — historical.

## AFTER 예상치 (개선 목표와 근거)

| 지표 | 목표 | 근거 |
|------|------|------|
| ultra 턴 비중 | 79% → ≤10% (judge per-run만) | 11-01 결정 정착 시 고(high)가 지배해야 함 |
| ultra 토큰 비중 | 98.7% → ≤50% | sol\|ultra reasoning 472,946/22턴≈21.5k/턴 vs high 턴 35 (표본 1 — `추정`, 다음 감사로 재측정) |
| compaction 시점 ctx | limit 300k → 250k 제안 | 기준선 최대 377,588이 limit 초과 — 트리거가 늦음 (`docs/kb/2026-11-04-dot-perf-baseline.md:47,60`) |
| stale 모델 | 0 유지 | 현재 0 |

- STAGED 제안: `data/agent-handoff/devin-dotperf-modelset-5fd36ac1/proposal.patch`
  (config.toml auto_compact 300000→250000 한 줄; 적용은 DOT 몫, 이 세션 미적용).

## 지표 정의·한계

- cutover 비교는 날짜(UTC 레코드 타임스탬프) 단위 — 같은 날 변경 시각 전후는
  구분 불가. 시각 단위 정밀화는 후속(변경 시각을 config bak mtime에서 추정).
- turn_context는 턴 시작 시점 설정 스냅샷 — 세션 중 config 변경은 재기동/새 턴
  전까지 이전 값으로 기록됨.
- 토큰은 API 호출당 누적 입력 재송신 포함(usage 합산) — 비용 근사치로는 상한.
- 11-02~04 rollout jsonl 부재: sqlite 이동 여부 미해결(기준선 문서 §한계 동일).

근거 원본: `data/agent-handoff/devin-dotperf-modelset-5fd36ac1/model-effort-all.json`,
`docs/kb/2026-11-04-dot-perf-baseline.md`.
