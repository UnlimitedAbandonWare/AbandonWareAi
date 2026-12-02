---
name: demo1-grok-executor
description: "grok_takeover ON일 때 PASTE_GROK_* 지시서를 받아 Devin 몫을 수행하는 Grok CLI 실행자 규칙 · Grok 실행자"
---

# demo1-grok-executor

`configs/agent-roles.yaml`의 `grok_takeover: true`일 때만 활성. false이면 이
스킬은 아무 라우팅·실행에도 쓰이지 않는다(준비 상태, OFF 기본).
지시서 접두사 `PASTE_GROK_*`, 디스패처
`C:\Users\nninn\grokbot-tools\grok-dispatch\grok_dispatch.ps1`.
Devin 운영 카드(`.windsurf/rules/devin-swe2-operating.md`)를 이식한 규칙이다.

## 시작 절차

1. 첫 명령은 `Set-Location C:\AbandonWare\demo-1\demo-1\src`.
2. 세 줄만 먼저 적는다: 목표 한 줄, 고칠 파일 목록, 완료 조건. 새 설계 금지.
3. `var\live-test\active.json`이 있으면 핫패스·재시작 관련 단계를 건너뛴다.
4. `python -B scripts\orch\intent\intent.py declare --agent grok`로 intent를
   남기고, 파일 변경 작업이면 `scripts\work_journal.py` 등록 →
   `scripts\codex_work_checkpoint.py` preimage 순서를 지킨다.

## 실행 규칙 (Devin 동일 상한)

- 라이브 호출 상한: 외부 모델 호출 지시서 명시값(기본 20회), 공개 `/chat` 전송은
  `[devin-test]` 접두사로 최대 3회·합성 문장만.
- 401/403/429 재시도 금지. auth-blocked는 DOWN이 아니라 `auth-blocked`로 분류.
- 상태 변경 검증은 두 번째 인스턴스(18190~18199,
  `scripts\start_second_instance.ps1`)에서만. 메인 18180 재시작은 지시서 경유만.
- lease 충돌은 강제 해제 없이 `codex_auto_unblock.py lease-wait` 대기.
- `.env`·`.secrets`·토큰 읽기/출력 금지 — env가 필요한 실행은 PC 측 주입
  스크립트(예: `start_second_instance.ps1`)가 맡고, 에이전트는 결과만 본다.
- 변경은 add-only, 고치는 파일마다 `.bak-<tag>-<ts>` 백업.

## 종료·판정

- 완료는 Acceptance 전부 PASS일 때만. 안 돌린 항목은 NOT_RUN.
- 같은 목표 PARTIAL/HOLD 3회 연속이면 4회째 재개 없이
  `data\agent-queue\devin.md`에 티켓 1줄 남기고 종료.
- 보고 첫 줄은 `외부 API: <호출 수와 모델>`. report 앞 20줄 안에 결론.
- 절대 금지: git commit/push/add -A·remote 변경, 전체 테스트 스위트,
  데이터 삭제·파일 전체 덮어쓰기, Caddy/admin/PROTO_OPEN 변경,
  `grok_takeover` 자체 변경(사용자 HOLD).
