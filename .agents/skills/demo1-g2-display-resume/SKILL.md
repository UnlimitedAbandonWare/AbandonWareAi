---
name: demo1-g2-display-resume
description: "Use when resuming the Even Realities G2 display task (E0 intake/next-step) · G2 디스플레이 재개"
status: draft (New Bot/Devin 2026-11-03), dot ratifies
---

# G2 Display 작업 접수와 재개

status: draft (New Bot/Devin 2026-11-03), dot ratifies — 미러 원본 `demo1-meta-display-resume`; 형제 레인 `devin-g2-skills-261103g2` 초안을 fix576 geometry(576×288/eye)로 재컷해 설치.

현재 완료 근거로 다음 G2 작업을 정한다. E0 접수, 상태 조회, 오래된 기록 판정이 이 역할의 범위다. client 구현과 실제 sync/Simulator 관측은 해당 역할로 이어가며 같은 증거를 역할들이 반복 심사하지 않는다.

## 한 번 확인하고 다음으로

1. 이미 이번 세션에서 실행한 최신 G2 selector 결과가 있고 입력이 그대로면 재사용한다. 없거나 관련 파일/증거가 바뀌었을 때만 현재 repo root에서 G2판 selector를 실행한다(`demo1-g2-display-webapp/scripts/next_step.py` — 아직 미생성이면 호출을 건너뛰고 기존 기록 파일만 읽어 판정한다. Meta판 `demo1-meta-display-webapp/scripts/next_step.py`를 G2에 실행하지 않는다 — 별개 스크립트·별개 stage 기록).

   ```powershell
   python .\.agents\skills\demo1-g2-display-webapp\scripts\next_step.py --root .
   ```

2. G2 재개 계약(`demo1-g2-display-webapp/references/g2-continuation-contract.md` — 생성 계획)의 기록 schema·freshness·실패 분류를 사용한다. Meta용 `continuation-contract.md`의 schema를 빌려오되 기록 파일·target·hash 목록은 G2 전용이다. schema를 다시 정의하거나 별도 상태 파일/선택기를 만들지 않는다.
3. E0이면 해당 실행 호스트 세션에서 기존 [canonical intake](../../demo1-desktop-canonical-goal-intake/SKILL.md)의 절차로 실제 root·AGENTS·작업서를 확인한다. 파일 접근과 hash 일치는 실행 증명이 아니다.
4. E1/E2는 [G2 sync client](../demo1-g2-display-sync-client/SKILL.md), E3/E4는 [G2 동작 검증](../demo1-g2-display-verification/SKILL.md)으로 직접 이어간다. 구현이 이미 승인된 현재 작업이면 같은 지시서나 승인을 다시 요구하지 않는다. 상태 조회만 요청됐다면 결과와 다음 단계까지 제공한다.

## 선택기 결과 처리

| 결과 | 다음 행동 |
|---|---|
| READY + nextStage | 해당 단계의 실제 작업을 현재 사용자 범위에서 수행 |
| task/target/evidence hash stale | 해당 변경과 원래 검증을 확인해 영향을 받은 단계부터 재검증 |
| runtime-evidence-stale | 원래 관측 시각을 보존하고 실제 E3/E4 관측을 다시 수행 |
| corrupt/missing proof, unsafe-path | 기록을 보존하고 정확한 원본 근거 하나부터 확인; PASS로 초기화 금지 |
| RECEIPTS_COMPLETE | 원본 실행 호스트 최종 근거를 검토; provider/공개 HTTPS/실기기 완료로 치환 금지 |

같은 blocker에는 새 증거가 생기기 전까지 반복 조회하지 않는다. E3의 연결 문제나 E4 확장 부재는 해당 단계에만 적용하며 독립 client 검사를 막지 않는다. selector의 `sourceMutationAllowed=false`를 그대로 유지한다. 기존 E0 기록은 새 patch의 lease/preimage/source gate를 대체하지 않는다.

**Exception — G2 lens display + generation timing is not this role.** G2 전사/힌트 유지시간, 페이지 전환 간격, 생성 주기(G2 모노 line budget 기준 — `DisplayProfile.G2_576x288_MONO16`의 576×288 px/eye·16 green levels와 `G2LensBudget` 값이 SSOT; Meta의 600×600 유도 상수 20–36px/4–13줄/240–1100자를 옮기지 않는다)를 연결하는 요청이면 resume/status를 멈추고 [demo1-g2-display-simple-caption](../demo1-g2-display-simple-caption/SKILL.md)에서 구현한다. 그 요청은 이미 소스 변경을 승인한다. report-only 패킷 금지, `sourceMutationAllowed=false`를 veto로 쓰지 않는다.

## 운영 계약

- 입력: `userScope, currentRoot, selectorResult, stageRecords, changedInputs`.
- 출력: `nextStage, nextAction, reason, acceptedStageCount, evidenceOwner, nextSingleProof, deviceFinalProof`.
- owner/mutation: 기본 read-only. 실제 접수 기록은 해당 실행자가 기존 report 경계에만 작성한다. 새 watcher·credentials·소스를 만들지 않는다.
- 한도: 기본 조사 15분/20개 근거, selector 호출자 30초 한도, 보고 30행.
- 실패: 잘못된 기록은 fail-closed, 해당 단계만 보류. 원문 예외·경로·질문·cookie를 출력하지 않고 기존 scanner의 count/reason/hash를 사용한다.
- rollback: 읽기에는 복구 작업 없음. 잘못된 요약은 원래 실행 증거에 따라 해당 요약만 복구한다. 스킬 제거는 이 폴더·역할 참조·task binding 항목만 대상으로 하고 실행 근거는 보존한다.
- 중복 방지 근거: Meta resume와 같은 책임을 G2 전용 selector·기록으로 분리했다. Meta selector 결과를 G2 판정 근거로 재사용하지 않는다.
- 반증 사례: Meta E3 PASS를 G2 단계 완료로 기록하거나, G2 target이 바뀌었는데 Meta hash만 확인하거나, simulator 없이 E4를 PASS로 채우면 실패다.
- 같은 G2 세션 재연결 = 마지막 연결이 이긴다(다른 owner는 거절). 409 stale은 반복하지 않는다 — status 재조회 후 지수 백오프 최대 3회.
- 감시: 같은 owner+경로+이유 409가 60초 안에 10회를 넘으면 `g2_display_conflict_loop` 이벤트를 분당 1건 남긴다.
