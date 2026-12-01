# GROK-TAKEOVER-GAP (2026-10-12, devin-grok-takeover-kit-2e59a59f)

Grok 이관 준비 키트 WP3 산출물. `DEVIN-ROLE-INVENTORY.md`의 유형 T1~T10마다
Grok CLI(PC 로컬 CLI, `C:\Users\nninn\.grok\bin\grok.exe` 1.0.50)와
Grok Bot(채팅 봇, PC local-exec 제약)이 대행 가능한지 판정한다.

판정: `CAN` / `CAN_WITH_ADAPTER` / `CANNOT`. 전제: `grok` 로그인·결제는
사용자 세일 확정 전까지 HOLD — 현재 `grok models` 응답 "You are not authenticated"(사실).
미인증은 실행 전제이며 아래 능력 판정과 별개로 모든 Grok CLI 실행을 막는다.

## 갭 표

| 유형 | Grok CLI | Grok Bot | 대안/어댑터 |
|------|----------|----------|-------------|
| T1 자유형 원인 조사 | CAN | CAN_WITH_ADAPTER | Bot은 PC 파일 직접 읽기 제한 → Find-Fact·사본 전달 경유 |
| T2 라이브 서버 검증 | CAN | CAN_WITH_ADAPTER | GET/HTTP는 양쪽 가능; 상태 변경 검증은 두 번째 인스턴스(18190~18199)로 한정 |
| T3 .env 키 필요 실행 | CAN_WITH_ADAPTER | CANNOT | PC 쪽 wrapper 스크립트가 env를 주입해 실행(예: `scripts\start_second_instance.ps1`이 .env 적재 담당). Bot의 .env PermissionDenied는 정상이며 우회 금지(F12) |
| T4 두 번째 인스턴스 | CAN_WITH_ADAPTER | CAN_WITH_ADAPTER | `start_second_instance.ps1 -Action start|status|stop` 호출은 누구든 가능; 지시서·lease·live-test 마커(var\live-test\active.json) 확인 선행 |
| T5 소스 패치+회귀 | CAN | CAN_WITH_ADAPTER | Bot은 경량 되돌리기 가능 수정만 직접(F3); 큰 패치는 지시서 경유. lease·work_journal·checkpoint 동일 적용 |
| T6 브라우저·렌더링 | CAN_WITH_ADAPTER | CAN_WITH_ADAPTER | CLI 브라우저 플러그인 유무 미검증(NOT_PROVEN) → PowerShell Invoke-WebRequest/스크린샷 도구로 대체 가능. 공개 전송 상한 동일 |
| T7 PC 자동화 보조 | CAN | CAN_WITH_ADAPTER | mouse-nudge 계열 ps1은 봇도 실행 이력 있음 |
| T8 문서·규칙·인덱스 | CAN | CAN_WITH_ADAPTER | add-only + .bak + router_probe 검증 동일 |
| T9 도구·스크립트 제작 | CAN | CAN | stdlib 스크립트·테스트 동반 규칙 동일 |
| T10 큐·감독·보고 | CAN_WITH_ADAPTER | CAN | CLI는 `grok sessions`로 자체 세션 관리; devin.md 큐 규칙은 동일 문서 공유 |

## CANNOT 항목과 대안 (요약)

1. Grok Bot `.env`/`.secrets` 읽기 — CANNOT(정책상 우회 금지).
   대안: env 주입 wrapper(기존 `start_second_instance.ps1` 패턴)가 프로세스 환경으로 주입;
   에이전트는 키 값을 보지 않고 실행 결과만 받는다.
2. Grok Bot `CopyFromBox` → repo 직접 쓰기 — CANNOT(도구 거부).
   대안: `C:\Users\nninn\grokbot-tools` 경유 후 `Copy-Item` 반입(F12).
3. 메인 18180 재시작 — 양쪽 CANNOT(지시서를 통해서만, Devin과 동일 제약). [SUPERSEDED 2026-10-24 -> 사용자 10/22 서버·포트 자유 접근; ledger]
   대안: 두 번째 인스턴스 사용, 또는 RELOAD_WINDOW 공지 절차. [SUPERSEDED 2026-10-24 -> 사용자 10/22 서버·포트 자유 접근; ledger]
4. Grok CLI 실전 실행 — 현재 BLOCKED(미인증).
   대안: 세일 확정 후 사용자가 `grok login` 1회 + WP8 스모크 1건으로 해제.

## 어댑터 후보 (이관 준비 키트가 제공)

- `grok_dispatch.ps1 -Brief <PASTE_GROK_*> [-DryRun]` — codex_dispatch 대응물(WP5).
- `scripts/devin_brief_lint.py` PASTE_GROK 분기 — 지시서 형식 검증(WP4).
- `configs/agent-roles.yaml` `grok_takeover` 플래그 + dispatch-router 조건 분기(WP6).
- `demo1-grok-executor` 스킬 — 실행 규칙 이식(WP7).
