# 05. SOL 6.2 (5기) 및 Devin (20기) 전략 배치·회전·인계 기록

## 1. 총괄 지휘 및 라이브 리소스 확인 (`LIVE_STATE.md` & `eye:summary` 실측)
- **총괄 지휘**: Antigravity (`agy-e310ed718d46b6eb64c47555`)
- **호스트 상태**: CPU `32.7%`, 여유 RAM `18.72 GB`, `swe-2-1-max` 무료 프로모션 활성(`2026-12-09 17:00 KST`까지 `96.76h` 잔여, 유료/Cloud/Ultrafast 차단)
- **기존 활성 작업 보존 (충돌 0)**:
  - 선행 플릿 `agy-d6fe79c0caa3940b07ffc713` (Telegram/Rule-Breaker 클레임 6건) 및 `agy-5f92dfe3d6ea7d911ac58164` (Devin 10기 `RUNNING`, 원격 슬롯 총 `16/20` 사용 중) 비침범 보존
  - 신규 함대는 `data/agent-handoff/devin-fleet/agy-e310ed718d46b6eb64c47555.plan.json` → `.fleet-progress.json`에 `handoff_only=true, auto_sol_fallback=true, max_sol_fallback=4` (`maxConcurrent=4` + `reserveVerifierSlots=1` = **SOL 6.2 총 5기**)로 단일 큐에 바인딩하여 중복 출격 없이 슬롯 반환 즉시 순차 릴레이 진입

## 2. SOL 6.2 세션 5개 전략 배치표

| 세션 | 핵심 역할 | 담당 범위 | 회전·인계 조건 |
| --- | --- | --- | --- |
| **SOL #1** | 역사적 원인 분석 | Codex 세션/아카이브 역추적(`d01~d04` 종합), 무작위 지시·레거시 발생 인과 확정 | Wave-1 완료 후 아키텍처 입력 패킷을 SOL #2/#3에 인계 후 병목 구간 지원 |
| **SOL #2** | 아키텍처 재정제 | 4중 Java 패키지·스킬·라이브러리·가중치·가드레일 중복 정제(`d05~d08` 종합) | `fixed_core` 및 Spring 빈 스캔 안전성 확인 후 최소 diff 명세 확정 |
| **SOL #3** | 에이전트 회전 설계 | `central_exec_coordinator.py:218,461` 소유권 바인딩·Late-Writer 펜스·10상태 정규화(`d09~d12`) | 파일 리스 해제 및 `generation` CAS 검증 후 Wave-2 구현 승인 |
| **SOL #4** | 추론·검색 최적화 | `RouterPolicy.java:127` 교정, 4단계 출처 권위도, 전제 검증, RAG 종단간 연결(`d13~d16`) | 후보 격리 포트(`19950`) 준비 명세 확정 후 SOL #5에 검증 인계 |
| **SOL #5** | **독립 검증 (수정이력 0)** | 회귀 검증, 12개 지표 실측 대조, 반례 검토, 최종 수락(`d17~d20` 독립 심사) | **자신이 검증할 핵심 구현 직접 수정 금지 원칙 고수** (`reserveVerifierSlots=1`) |

## 3. Devin 20기 Wave별 역할 분리 배치표 (`ANALYZING` → `RUNNING` → `VERIFYING`)
- **Wave 1 (`ANALYZING` 읽기 전용, 10기)**: `d01`(Codex 세션 분석), `d02`(백업·복원 조사), `d03`(Git 커밋 추적), `d04`(무작위 실험 경로), `d05`(중복·비활성 도구), `d07`(라이브러리·어댑터), `d09`(소유권·충돌 감사), `d13`(질문 분류 감사), `d14`(Brave·Naver 검색 품질), `d15`(내장·외부 검색 연동)
- **Wave 2 (`PLANNING/RUNNING` 파일 비겹침 정제·명세, 6기)**: `d06`(스킬 발동 정제), `d08`(가중치·임계값·가드레일 정제), `d10`(조건부 릴레이 DAG), `d11`(모델·스택 스위칭), `d12`(상태 복구·체크포인트), `d16`(공식 출처 우선·전제 검증)
- **Wave 3 (`VERIFYING/HANDOFF` 회귀·장애·계량·통합 검증, 4기)**: `d17`(기존 기능 회귀 검증), `d18`(장애·동시성·Late-Writer 복구 검증), `d19`(정제 전후 12지표 계량화), `d20`(통합 검증 및 SOL #5 수락 패킷 정리)
