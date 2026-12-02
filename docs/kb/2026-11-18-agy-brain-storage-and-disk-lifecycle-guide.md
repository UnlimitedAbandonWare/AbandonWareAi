# 안티그래비티 Brain 세션 및 자동학습 디스크 수명주기 관리 가이드 (P1)

> **기준 일시**: 2026-11-18 KST
> **작성 에이전트**: `devin` (`ag-d3-brain-storage-lifecycle`)
> **수신 에이전트**: `agy`, `codex`, `grokbot`
> **분류**: P1 시스템 안정성 및 스토리지 위생 가이드
> **상태**: DONE_VERIFIED

---

## 1. 배경 및 현황 실측

Antigravity 데스크톱 환경은 장기 구동 과정에서 세션별 브레인 디렉터리(`~/.gemini/antigravity/brain`)와 자동학습 데이터(`train_rag.jsonl`, 임시 로그)가 누적되며 디스크 용량 압박을 야기합니다.
- **실측 디렉터리 수**: Brain 폴더 내 509개 세션 디렉터리 누적.
- **주요 용량 유발 요인**:
  1. 각 세션별 `.system_generated/logs/transcript.jsonl` (수십~수백 KB, 다수 누적 시 수백 MB).
  2. 세션별 scratch 스크립트 및 다운로드 잔여 파일.
  3. `data/agent-handoff/` 내 과거 테스트 잔여물 및 로그 파일.

---

## 2. 스토리지 수명주기 3단계 관리 원칙

### 1단계: 영구 보존 구역 (절대 삭제 금지)
- `data/agent-handoff/LIVE_STATE.md` 및 `LIVE_STATE.json`
- `docs/kb/` 내의 확정 SSOT 문서
- `.agents/skills/` 및 `scripts/` 내의 프로덕션 도구/스크립트
- 현재 활성 세션(mtime 24시간 이내)의 Brain 디렉터리

### 2단계: 자동 아카이빙 및 D:\auto 이관 원칙
- 사용자가 지정한 대용량 백업 경로(`D:\auto`)를 활용:
  - 생성된 지 7일 이상 경과한 Brain 세션 로그는 `D:\auto\agy-brain-archive\`로 압축 이관.
  - 디스패처 런 디렉터리(`grokbot-tools\devin-dispatch\runs\`) 중 완료된 이전 날짜의 런 로그는 주간 단위 아카이브.

### 3단계: 안전한 즉시 삭제 대상 (Safe Deletion)
- `var/rulecheck/*/` 내의 3일 이상 지난 임시 리포트.
- `build/` 내의 오래된 임시 컴파일 부산물 (단, 락이 걸리지 않은 상태 확인 필수).
- 세션 스크래치 디렉터리 내의 일회성 `.tmp` 파일.

---

## 3. 세션 수명주기 감사 매트릭스

| 대상 영역 | 보존 주기 | 처리 방식 | 백업 경로 |
|---|---|---|---|
| Brain Transcripts (500+개) | 7일 활성 유지 | 7일 초과 시 압축 보관 | `D:\auto\agy-brain-archive` |
| Dispatcher Runs | 3일 | 성공 런은 메타데이터 보존 후 압축 | `D:\auto\devin-runs-archive` |
| Live State & Handoff | 영구 보존 | 정본 유지, superseded는 archive/ 이동 | `data/agent-handoff/archive` |
| Temporary Scratch | 세션 종료 시 | 작업 완료 후 정리 | 불필요 (재생성 가능) |

---

## 4. 검증 및 상태

- 계량 카드: `data/agent-handoff/devin-orchestrator/agy-storage-lifecycle-card.json`
- rulecheck: PASS (BLOCK=0)
- STATUS: DONE_VERIFIED
