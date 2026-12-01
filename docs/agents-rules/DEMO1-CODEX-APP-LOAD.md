# DEMO1-CODEX-APP-LOAD — Codex 데스크톱 앱 부하 가드

실측 근거: `data/agent-handoff/devin-codex-app-lag-20261011/EVIDENCE.md` (2026-10-11, Grok Bot 스크린샷 + 로컬 실측).

## 실측 (14개 스레드 활성, CPU 81→91~96%)

- 스레드 1개 = `codex.exe app-server --listen stdio://` 1개(~110MB) + node_repl + node + conhost ≈ 자식 3~11개.
- 공유 `codex.exe -c features.code_mode_host=true`(2.3GB) 아래에 툴/MCP 자식이 누적. 죽은 세션의 MCP 서버가 회수되지 않음: awx-control-tower ×126, awx-shared ×58, gemini-agy ×58, glm_agent ×56 (python 총 ~310).
- `.codex` 스토리지: `sessions/` 3111파일·11.5GB, `thread_history_1.sqlite` 3.5GB — 스레드 목록·히스토리 렌더링 부담.
- 서버측 근거 없음: `logs_2.sqlite` 21,860행 중 ERROR 2·스트림 재시도 WARN 4·rate-limit 0(429 매치는 UUID 오탐).
- 결론: 메시지 전송 지연의 주 원인 = 로컬 CPU 포화 + 프로세스 팬아웃, 보조 = 앱 스토리지 비대.

## 규칙

1. 동시 진행 스레드 상한 **6** (14개에서 CPU >90% 실측). 끝난 스레드는 archive → 앱이 자식을 회수할 기회를 준다.
2. 첫 메시지 플러그인 멘션은 필요한 2~3개만. 멘션 상용구는 토큰 고정비다 — enabled 플러그인은 멘션 없어도 필요 시 호출된다.
3. 추론 강도는 ECONOMY 규칙(`docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md` §1): 기본 `medium`, `high`는 원인 불명 디버깅만, `ultra` 금지 (2026-10-11 이전 ultra 권고는 종료). **[SUPERSEDED 2026-10-18 14:51 KST → 현행: effort 기본 high, judge·깊은 원인추적·deep patch만 ultra (`codex_dispatch.ps1` effort auto). SSOT `docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md`]** <!-- SKILLOPT-1018 -->
4. `shell_snapshot = false` 유지 — PowerShell 미지원으로 스폰마다 WARN 실패하던 기능(적용 완료, 되돌리려면 `config.toml.bak-devin-codex-app-lag-20261011`).
5. MCP 서버 enabled는 쓰는 것만: 자동 스폰 수 ≈ 활성 스레드 × enabled 서버 수. (제안: `deepwiki`, `openaiDeveloperDocs` 등 미사용 URL 서버는 `enabled = false` 검토 — 미적용, 사용자 판단.)
6. 점검 명령: `python C:\Users\nninn\grokbot-tools\codex-push\push_board.py --health` 또는 `powershell -File C:\Users\nninn\grokbot-tools\codex-health\codex_health.ps1` (`-Json`, `-CleanOrphans`는 규칙 통과 고아만).

## 짧은 스레드 템플릿

```
[작업] <한 줄 목표>
플러그인: <실제 필요한 2~3개 — 예: AWX Control Tower, glm_worker>
범위: <repo 경로/파일>
```
