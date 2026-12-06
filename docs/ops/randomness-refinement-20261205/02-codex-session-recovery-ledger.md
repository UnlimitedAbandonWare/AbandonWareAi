# 02. Codex Desktop 세션 복원 및 확인 불가 기록

- **원칙**: 비파괴 읽기 전용 조사만 수행(`.env`, `auth.json`, 비밀 토큰, 사용자 원문 프롬프트 열람 0건). 복원 가능한 소스/산출물 이력과 원본 대화 JSONL 미존재(`UNRECOVERABLE / 확인 불가`) 구간을 엄격히 분리함.

## 1. 백업 및 보존 저장소 실측 상태
- `~/.codex/sessions`: 1859개 JSONL (`TINY_OR_EMPTY=0`)
- `~/.codex/archived_sessions`: 9개 파일 (2026-02~2026-11 보존분 포함)
- `~/.codex/history.jsonl`: **MISSING (`확인 불가`)**
- `D:/auto/LegacyArchive`: 10개 카테고리 디렉터리(총 1,536개 항목 — Algorithm, Experiment, Historical, Quarantine 등)
- `Downloads/archive/superseded-20261116`: GrokBot 마이그레이션·핸드오프 아카이브 11개 항목
- `data/agent-handoff/codex-autonomy`: 4,841개 작업 디렉터리

## 2. 구간별 복원 가능성 및 확인 불가 판정표

| 기간 | 라이브 JSONL | 아카이브 JSONL | Git 커밋 | 판정 | 비파괴 복원 경로 | 확인 불가(`UNRECOVERABLE`) 범위 |
| --- | ---: | ---: | ---: | --- | --- | --- |
| 2026-02..2026-08 | 4 | 6 | 18 | `PARTIALLY_RECOVERABLE` | Non-destructive read of ~/.codex/archived_sessions (6 JSONL) + Git history (18 commits) | Interactive CLI history.jsonl absent; sessions without rollout/commit trace are UNRECOVERABLE |
| 2026-09 (406-commit experimental surge) | 0 | 2 | 406 | `SOURCE_RECOVERABLE_RAW_ROLLOUT_MISSING` | 2 archived rollouts (2026-09-28) + 406 Git commits + 33 dated codex-autonomy dirs + D:/auto/LegacyArchive | Raw interactive Codex rollout JSONLs for 2026-09-01..2026-09-27 are UNRECOVERABLE (확인 불가) |
| 2026-10 | 84 | 0 | 101 | `RECOVERABLE_AND_CROSS_VERIFIED` | 84 live rollout JSONLs + 1,184 codex-autonomy task dirs + 101 Git commits + DEMO1-RULE-SUPERSEDE-LEDGER.md | Exact single thread firing 2026-10-23 21:22 auto-review restart block recorded as NOT_VERIFIED in ledger |
| 2026-11..2026-12-05 | 1771 | 1 | 366 | `FULLY_OBSERVABLE` | 1,766 live rollout JSONLs + 1 archived .jsonl.zst + 585 dated codex-autonomy dirs + GrokBot 114-session index | None for committed/journaled scopes; truncated tail >1MiB requires full-file opt-in read |
