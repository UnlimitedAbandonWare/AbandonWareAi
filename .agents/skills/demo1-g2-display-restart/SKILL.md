---
name: demo1-g2-display-restart
description: "Use ONLY when the user explicitly asks to restart the G2 preview/launcher · G2 강제 재시작"
status: "draft (New Bot/Devin 2026-11-03), dot ratifies"
triggers:
  - user
  - model
---

# demo1-g2-display-restart

status: draft (New Bot/Devin 2026-11-03), dot ratifies — 미러 원본: `force-restart-meta-display`.

**G2 프리뷰/런처만** 재시작한다. Meta/RAG 서버(포트 18180–18182), Meta BAT(`scripts/start_rag_stack.ps1 -MetaDisplay`, `Start-Meta-Display.bat`, `Close-Meta-Display.bat`), Meta 스킬·자산은 어떤 경우에도 건드리지 않는다. G2 재시작을 이유로 18180을 재시작·중지·헬스체크 대체하지 않는다.

## Steps
1. workspace Project Root가 `demo-1/src`인지 확인한다.
2. G2 소유 Java/YAML 변경이 있고 승인된 빌드 경로가 있으면 그 범위만 compile한다(정적 프리뷰만이면 생략). Meta 소스 컴파일·공유 `build/` 출력으로 대체하지 않는다(dispatch 런은 per-run split outputs).
3. 재시작 대상 = G2 런처 자기 run뿐이다. 현재 후보 위치 `candidate-artifacts/g2-launcher-20261103-sol61-8c43/`(dot 소유, read-only — 승격 후 설치 경로 `Start-/Close-/Verify-/Debug-G2-*.bat`는 ratify 시 확정):
   - 중지: `python -B <launcher>/g2_launcher.py stop --config <절대-config.json>` — 자기 run의 stop marker만 쓴다. 반환 24는 pending이며 kill 권한이 아니다. 자기 포그라운드 콘솔의 Ctrl+C도 자기 소켓만 닫는다.
   - 시작: `python -B <launcher>/g2_launcher.py start --config <절대-config.json>`(또는 `Start-G2-Preview.bat`). 시작 전 `check --config <절대-config.json>`으로 매니페스트 SHA·자산 일치를 확인한다 — 불일치면 시작하지 않는다.
4. 포트는 `var/agent-port-lease`의 G2 엔트리 하나(후보 기본 `127.0.0.1:18790` loopback). 점유 포트는 거절 — 폴백 포트 선택·PID kill·재사용 금지. 18180–18182·특권/무효 포트는 입력 단계에서 거부된다. stale lock은 수동 검토 — 자동 회수 금지.
5. READY 확인은 G2 프리뷰 포트에서만 한다(`g2_launcher.py check` / `Verify-G2-Preview.bat` — 이후 verify 계약은 [demo1-g2-display-verification](../demo1-g2-display-verification/SKILL.md)). 보고는 런처 로그의 run UUID·포트·reason code·count만 — 경로·헤더·본문·config 내용은 남기지 않는다.
6. 이전 PID/run UUID로 live 성공을 주장하지 않는다.

For Cascade-only slash runbooks see `.windsurf/workflows/` G2 counterpart(apply 시 생성 — Meta runbook은 복제하지 않는다).
