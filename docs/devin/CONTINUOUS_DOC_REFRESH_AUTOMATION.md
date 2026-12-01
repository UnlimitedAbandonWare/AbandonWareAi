# 무제한 Devin 기반 지속적 문서 현행화(Continuous Doc Refresh) 자동화 체계

- **문서 식별자**: `DEVIN-DOC-REFRESH-AUTO-v1`
- **적용 대상**: demo-1 핵심 문서, 위키 (`docs/wiki/`), 규칙 색인 (`docs/agents-rules/`)
- **우선순위**: P2 (문서-코드 동기화 및 정합성 유지)
- **도구 연동**: `scripts/wiki_refresh.py`, `scripts/wiki_lint.py`, `scripts/doc_tier_check.py`

---

## 1. 개요 및 목적

세션 분석에서 확인된 바와 같이, 에이전트들이 가장 빈번하게 조회하는 문서는 `demo1-work-ledger/SKILL.md`, `coding-rules/INDEX.md`, `AGENTS.md` 등입니다.
코드 변경이나 시스템 설정이 업데이트되었음에도 문서가 제때 현행화되지 않으면 에이전트들이 존재하지 않는 파일 경로나 구버전 규정을 참조하여 탐색 실패를 반복합니다.

본 체계는 무제한으로 가동되는 백그라운드 Devin 워커를 통해 코드와 문서 간의 드리프트(Drift)를 상시 감시하고, 백그라운드에서 자동으로 문서를 최신 상태로 유지하는 자동화 파이프라인을 구축합니다.

---

## 2. 자동 감시 및 동기화 주기

```mermaid
flowchart LR
    GitChange["코드 변경 커밋 / 패치 감지"] --> DocScan["무제한 Devin 문서 감시자"]
    DocScan --> TierCheck["Doc Tier 검사 (doc_tier_check.py)"]
    TierCheck --> WikiRefresh["위키 자동 갱신 (wiki_refresh.py)"]
    WikiRefresh --> WikiLint["위키 링크 린트 (wiki_lint.py)"]
    WikiLint --> Report["동기화 결과 리포트 저장"]
```

1. **감시 주기**: 30분 단위 주기적 배치 점검 또는 대형 패치 완료 직후 트리거.
2. **동기화 대상**:
   - `docs/wiki/`: 컴포넌트별 소스 경로, 소유자, 포트 설정.
   - `docs/agents-rules/AGENTS-INDEX.md`: 신규 추가/폐기된 규칙 목록.
   - `data/agent-handoff/`: 최근 완료된 작업의 결과 영수증 및 원장.

---

## 3. 문서 계층 원칙 (Doc Tier Rule 준수)

- **T0 (최상위 정본)**: 사용자 명시 결정 및 코드 앵커 (수정 불가, Append-only).
- **T1 (운영 규칙)**: `AGENTS.md` 및 `docs/agents-rules/*.md`.
- **T2 (설계 문서)**: 아키텍처 및 세부 설계 사양서.
- **T3 (타 기기/레거시 참고)**: Mac Mini, Notebook 등 타 환경 설정.
- **T4 (작업 저널 및 과거 로그)**: 이력 기록.

Devin 워커는 문서를 현행화할 때 상위 티어(T0/T1)의 내용을 임의로 축소하거나 왜곡할 수 없으며, 불일치 발견 시 `LIVE_STATE_CONFLICTS.md`에 차이점을 기록하고 상위 승인을 요구해야 합니다.
갱신 후에는 반드시 `python -B scripts/wiki_lint.py`를 실행하여 깨진 링크나 잘못된 경로가 없는지 검증합니다.
