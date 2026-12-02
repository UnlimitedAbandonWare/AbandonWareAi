---
name: demo1-parallel-devin-no-collision
redirect: demo1-codex-parallel-lanes
description: >-
  Redirect alias → demo1-codex-parallel-lanes — 여러 Devin 세션 소유 표·레인 분담.
---

# Devin Multi-Session No-Collision

여러 Devin 세션(메인 구현자 + 서브 조수)이 한 체크아웃에서 충돌 없이 공존하는 절차.
기존 lease/journal/lane 기계 위의 운영 카드이며 새 잠금 체계가 아니다.
대기·재개 계약 전문은 `demo1-parallel-auto-resume`, 레인 분할·쿼터는
`demo1-codex-parallel-lanes` — 이 스킬은 Devin 세션 간 분담 표만 다룬다.

## 언제

- 지시서가 "메인 세션이 고칠 파일"과 "내가 만들 파일"을 구분해 줄 때
- `lease_conflict_autoflow.py scan`에 다른 Devin/Codex lease가 보일 때

## 절차

1. 소유 표 만들기: 각 세션 ledger의 `targets.json` + `work_journal.py status`의
   plannedScope + `lease_conflict_autoflow.py scan` 결과를 합쳐
   `var\<내-폴더>\ownership.json`으로 저장한다(파일·소유·leaseId·만료 KST).
   메인이 "고칠 예정"인 파일도 lease 없이 소유로 본다.
2. 서브 조수는 자기 `var\<task>\` 아래 **새 파일만** 쓴다. 제품 소스·기존
   테스트·남의 ledger는 읽기만. 쓰기 전 `source_edit_session.ps1 -Action
   begin`에 내 새 파일 목록을 TargetManifest로 선언한다.
3. 메인에게 넘길 산출물(도구·뼈대·체크리스트)은 `FOR_MAIN.md` 한 장에
   "가져다 쓸 것 · 실행 명령 · 넣을 경로" 표로 정리한다. 메인 미완료면
   STATUS=WAITING_FOR_MAIN.
4. 겹치는 lease는 `codex_auto_unblock.py lease-wait`로만 기다린다.
   강제 해제·lock 디렉터리 삭제·남의 hunk 선점 수정 금지.
5. 상대 해제 뒤에는 **파일을 다시 읽고** 계획을 잡는다 — 대기 전 baseline은
   폐기(STALE_REF로 기록, 옛 코드 복원 금지).
6. `var\live-test\active.json`이 active면 18180 읽기도 ≤1회/분, 상태 변경 0.
7. 서버 재시작·종료·bootRun·전체 Gradle 스위트는 서브 조수 범위 밖 — 항상
   "재시작 필요"로 보고만 한다.

## 보고

- Acceptance에 "보호 대상 쓰기 0회"를 file 목록으로 증명한다.
- 남의 세션이 만든 변경은 EXTERNAL_DRIFT로 기록(되돌리지 않는다).

## 관련

- `demo1-parallel-auto-resume` — lease 충돌 시 대기→재읽→재개 계약 전문
- `demo1-codex-parallel-lanes` — 레인 계획·preflight·쿼터·integrate
- `agent-scope-lease` — check/claim/heartbeat/done CLI
- `demo1-lease-conflict-autoflow` — live/stale/orphan 분류
