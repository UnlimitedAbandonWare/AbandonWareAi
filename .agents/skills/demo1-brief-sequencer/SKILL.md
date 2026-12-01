---
name: demo1-brief-sequencer
description: 여러 지시서가 대기 중일 때 겹침 지도로 순서를 정하고 fk send 게이트로 하나씩만 보낸다 · 지시서 시퀀서
---

# demo1-brief-sequencer

지시서 2건 이상이 동시에 대기 중이거나, 사용자가 "한꺼번에 줘도 돼?" /
"순서대로 보내" / "겹치는 지시서 정리"를 물을 때 사용한다. 단일 지시서 전달,
이미 dispatch된 작업의 진행 판정에는 쓰지 않는다.

## 판단 근거

- 같은 파일/설정 키를 두 지시서가 쓰면 동시 전송 금지(2026-10-13 사고: B1·B5
  병행, B5가 선행 B4 산출물 없이 시작, 같은 지시서 3중 오픈).
- 판정은 수동이 아니라 도구가 낸다: 추출기·overlap 판정은 `fk check`와 같은
  함수(`scripts.orch.intent.brief_paths` / `overlaps`).

## 순서

1. `fk map` — Downloads·`C:\Users\nninn`의 오늘 PASTE_*.txt를 스캔해
   `data/agent-relay/BRIEF_MAP.md`(GO / QUEUED_BEHIND \<x\> / MERGE_INTO \<x\>
   / UNKNOWN)를 생성한다. dispatch 순서는 `--order a,b,c`로 준다(없으면 slug
   정렬). 결과 해석:
   - `GO` → 지금 보낼 수 있다.
   - `QUEUED_BEHIND <x>` → `<x>`의 `STATUS=DONE` 확인 전까지 대기.
   - `MERGE_INTO <x>` → 파일이 아니라 설정 키가 겹침 — 그 부분만 `<x>`
     지시서로 합치고 나머지는 별도 진행.
   - `UNKNOWN` → 추출 실패(형식 드리프트). 수동으로 범위 적고 진행.
2. `fk send <지시서>` — 보낼 각 지시서에 게이트 적용. exit 0이면 클립보드에
   복사돼 있으니 그대로 붙여넣는다. exit 3이면 이유 1줄을 그대로 보고하고
   보내지 않는다. 같은 파일 재전송은 `--again`.
3. 작업 완료 → `relay close <id>` (scripts/relay)로 큐 항목을 DONE 닫는다.
   그래야 다음 `QUEUED_BEHIND` 지시서의 선행조건이 풀린다.
4. `relay status`의 `STALE` 열로 멈춘 세션을 확인한다 — ledger STATUS 없음 +
   journal 3h+ 정지 + 활성 lease 없음이면 STALE. STALE이면 재전송 전에 원인을
   본다(자동 종료·삭제는 하지 않는다).

## 설정 키 소유권

`configs/config-key-owners.yaml`이 `search.*`/`vision.*`/`input.*`/
`router.*`/`remote.*` 접두어의 소유 지시서를 선언한다. 소유자가 아닌 지시서가
그 키를 정의하면 지도에서 `MERGE_INTO`로 표시된다.

## 규칙

`.agents/rules/brief-send-gate.md` — 지시서는 `fk send` 통과 후에만 보낸다.
