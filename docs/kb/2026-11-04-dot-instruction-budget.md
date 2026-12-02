---
title: DOT 지시 컨텍스트 크기 계량 (scripts/dotperf/instruction_budget.py)
verified_at: 2026-11-04
review_by: 2027-02-02
triggers: dotperf, instruction budget, AGENTS.md chain, skills_instructions, MCP tools, first-turn tokens, context window, compact 300k
---

# DOT 지시 컨텍스트 계량 (2026-11-04)

DOT(Codex) 첫 턴 요청에 지시(instruction) 텍스트가 얼마를 차지하는지 계량해
축소 근거를 만든다. 스코어러(`dot_scorer.py`)가 토큰 총량을 재는 축이라면,
이 도구는 **첫 턴 입력의 구성 요소**를 잰다.

## 도구

- SSOT: `scripts/dotperf/instruction_budget.py` (schema `instr-budget-v1`)
- 테스트: `python -B scripts/dotperf/instruction_budget.py --selftest` →
  PASS (9 checks, 2026-11-04)
- 입력(읽기 전용): `~/.codex/AGENTS.md`, `<root>/AGENTS.md` 체인,
  `~/.codex/config.toml`, 스킬 루트(`.agents/skills`, `~/.agents/skills`,
  `~/.codex/skills`), `~/.codex/sessions/**/*.jsonl`
- 옵션: `--rollout <path>`(기본 sessions 하위 최대 jsonl), `--json`,
  `--out <file>`, `--root`, `--codex-home`
- 재현성: 같은 입력 = 같은 출력(경로·파일 정렬, 고정 상수 CHARS_PER_TOKEN=4.0)

## 재현 명령 (기준선 그대로)

```
python -B scripts/dotperf/instruction_budget.py --selftest
python -B scripts/dotperf/instruction_budget.py --json \
  --out data/agent-handoff/devin-dotperf-instrsize-0979e7f1/budget.json
# 특정 스레드만:
python -B scripts/dotperf/instruction_budget.py \
  --rollout "C:\Users\nninn\.codex\sessions\2026\10\12\rollout-2026-10-12T11-25-03-01a12ded-85ea-7973-8092-062e0e3f465c.jsonl"
```

## 측정값 (BEFORE, verified_at 2026-11-04)

대상 rollout: DOT 장기 스레드 `rollout-2026-10-12T11-25-03-01a12ded…jsonl`
(25.2MB, 6,869줄). 첫 턴 `input_tokens=46,711` 실측(token_usage_record).
토큰 환산은 bytes/4(추정, 오차는 residual에 분리).

| 컴포넌트 | 바이트 | ~토큰 | 첫 턴 대비 | 근거 |
|---|---|---|---|---|
| 스킬 카탈로그 `<skills_instructions>` | 40,738 | ~10,184 | **~21.8%** | app-context 구간 실측 (최대 단일 블록) |
| AGENTS.md 체인 (first user msg) | 24,545 | ~6,136 | ~13.1% | world_state.agents_md 23,960B + env 래퍼 |
| base_instructions (시스템 프롬프트) | 22,078 | ~5,520 | ~11.8% | session_meta 실측 |
| desktop preamble | 6,693 | ~1,673 | ~3.6% | app-context 실측 |
| MCP 도구 `<tools>` (deferred 목록) | 4,096 | ~1,024 | ~2.2% | app-context 실측(네임스페이스 목록만) |
| 기타 개발자 메시지(멀티에이전트·시간·AWX) | 3,985 | ~996 | ~2.1% | 6건 실측 |
| collaboration_mode + plugins | 1,557 | ~389 | ~0.8% | app-context 실측 |
| 내장 도구 스키마 + 토크나이저 오차 | — | ~20,788 | ~44.5% | residual = 실측입력 − msg추정 (INFERRED) |

라이브 인벤토리:

- AGENTS.md 체인 활성분 = user `~/.codex/AGENTS.md` 10,102B + project
  `AGENTS.md` 14,742B = **24,844B** (`project_doc_max_bytes=65,536` 이내).
  `data/agent-handoff/**` 사본 3건(최대 61,294B before본)은 체인 아님.
- 스킬 카탈로그: **187 skills**(repo 173 + user roots) — naive 1줄 합계
  27,000B vs rollout 실측 40,738B(헤더·루트 주석 포함). 전체 SKILL.md
  원문 합계 824,692B(주입되진 않음, 규모 참고).
- MCP 서버 10개(비활성 2: codex-engine, notion), 명명 도구 13개.
  `<tools>` 블록은 deferred 네임스페이스 목록(4,096B)만 전송 — 스키마 본문은
  요청에 직접 실측되지 않고 residual(~20.8k tok)에 포함(INFERRED).
- compaction 한계 300k 대비 첫 턴 46,711 tok = 15.6%를 지시가 점유.
  동일 지시는 매 턴 재전송 → 377,588 tok 최대 입력 시에도 동일 비용 반복.

## AFTER 예상치 (개선 목표와 근거)

| 컴포넌트 | 목표 | 절감 | 근거/방법 |
|---|---|---|---|
| 스킬 카탈로그 40,738B | ~24KB | -16.7KB ≈ -4.2k tok (-9%) | `demo1-codex-plugin-roles`식 역할별 스킬 제한, desc 80자 상한. 스킬당 평균 ~218B → desc 축소만으로 30~40% 절감 가능 |
| AGENTS.md 체인 24,844B | ~16KB | -8.8KB ≈ -2.2k tok (-4.7%) | 대형 블록(DOT_MEMORY_PACK ~1.9KB, CORE-AUTO ~1.5KB, RULES-INDEX 등)을 docs/agents-rules 포인터 1~2줄로 치환 — proposal.patch 참조(규칙 삭제 금지, 포인터만) |
| `<tools>` 4,096B | ~3KB | -1KB ≈ -0.3k tok | 미사용 MCP 네임스페이스 목록 축소(본문은 deferred라 효과 제한적) |
| **합계** | | **~ -6.7k tok/턴 ≈ -14%** | 첫 턴 46,711 → ~40k 예상; 매 턴 반복 절감 |

주의: residual 20.8k tok(내장 도구 스키마+토크나이저 오차)는 이 문서 범위 밖.
`skills_catalog_injected_est` 27.0KB는 naive 근사 — 실측 40.7KB를 우선한다.

## 제안물

- `data/agent-handoff/devin-dotperf-instrsize-0979e7f1/proposal.patch`
  (STAGED, DO-NOT-APPLY): `src/AGENTS.md` 대형 블록을 포인터로 치환하는
  예시 diff. 보호 파일 직접 수정 금지 — 적용은 별도 지시서.
