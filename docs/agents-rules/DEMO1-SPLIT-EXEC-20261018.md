# DEMO1-SPLIT-EXEC-20261018 — 서버 기동과 헬스체크는 별도 명령으로 (Codex Windows 오탐 회피)

상태: T1 규칙 (사용자 결정 2026-10-18 15:23 KST, Grok Bot 추가). add-only.

## 왜
- Codex Windows 내장 위험명령 판정은 `approval_policy=never`에서 걸리면 묻지 않고 실행 전 거부한다:
  `exec_command failed: CreateProcess { Rejected("... rejected: blocked by policy") }` (사유·규칙 미표시).
- 자동 승인 검토(auto-review)와 무관하다 (`approvals_reviewer="user"`, `default.rules`에 금지 규칙 0).
- 실측: 2026-10-12 20:06–20:08 KST `agent_port_lease.py start ... --health-url http://127.0.0.1:18190/... -- cmd /c gradlew.bat ...`
  한 명령이 2회 거부 (`data/agent-handoff/codex-autonomy/nova-guest-wire-cost-7959be53/runtime-policy-hold.json`).
  로컬·합성 H2·외부 호출 0 → 오탐. 공개 이슈: openai/codex #40060 #50884 #47213 (프로세스 실행 + URL 혼합).

## 규칙 (Codex·Devin·dot·agy 공통)
1. 한 명령에 **프로세스 기동**(Start-Process, `cmd /c`, gradlew bootRun/test 기동, `agent_port_lease.py start`)과
   **URL/헬스체크**(`http(s)://`, Invoke-WebRequest, curl)를 섞지 않는다. 기동 1회 → 별도 명령으로 헬스체크.
2. 가능하면 통합 런처 경유: `C:\Users\nninn\grokbot-tools\agent-run\agent_run.cmd <script|cmd> [args]`
   (Bypass·UTF-8·PATH·cwd 고정, `.agents/rules/agent-run-launcher.md`).
3. `agent_port_lease.py start`: `--health-url`을 명령에 쓰지 않는다(기본값 `http://127.0.0.1:{port}/`로 내부 대기,
   `scripts/agent_port_lease.py:1196-1197`). 추가 확인이 필요하면 다음 명령에서
   `Invoke-WebRequest http://127.0.0.1:<port>/... -UseBasicParsing -TimeoutSec 5` 또는 `curl.exe -s`.
   (현재 헬스 대기 자체를 끄는 opt-in 플래그는 없음 — 코드 수정 금지, 메모만.)
4. 거부되면 같은 명령 재시도·우회(인코딩·이름바꾸기·다른 셸) 금지. 위 1–3대로 **나눠서** 한 번만 다시 시도하고,
   그래도 거부면 HOLD + 채널 1줄(명령 요약·시각).
5. 삭제·Force와 다른 작업을 한 명령에 섞지 않는다(정확한 경로, 비 Force 우선).
