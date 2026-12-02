# OAuth 레인 CLI 사용법 (rb run / rb mcp)

negative(검수) 분기는 기본값으로 ChatGPT OAuth 로그인의 gpt-6.2-sol을 쓴다 — `provider: codex-oauth`, 모델/effort는 rb.config.json:29-30, 실제 호출은 `codex exec` (src/llm/codex-oauth.provider.ts:73-77). 자격증명 파일은 Rule Breaker가 절대 읽지 않고 codex CLI가 소유한다 (codex-oauth.provider.ts:10-12). OAuth가 실패해도 런은 죽지 않는다: 로컬 3090이 negative 페르소나를 대신 입고 provider 태그 `ollama-local-negative` + `remote_failed:<code>`를 단다 (src/branches/branches.service.ts:88-95). 처음부터 OAuth를 건너뛰려면 `--local-negative` (src/cli/rb.ts:49).

## 게이트 만석 · 401/403/429 오류 코드와 사용자 조치

| 보이는 코드 | 뜻 | 사용자 조치 |
|---|---|---|
| `gate_not_present` / `gate_unreadable` / `codex_gate_refused <info>` | pc_codex_gate.ps1 없음·읽기 실패·슬롯 거부 (codex-oauth.provider.ts:29-40,51) | rb.config.json:60 경로 확인, 다른 codex 세션 줄인 뒤 재제출 |
| `pc_codex_cap` → `codex_gate_timeout` | PC codex 상한 — 30초 폴링, gateWaitSec 기본 600초까지 대기 후 포기 (codex-oauth.provider.ts:43-56) | 슬롯이 빌 때까지 대기; 다른 codex 프로세스 kill 금지 |
| `codex_not_chatgpt_login` | `codex login status`가 ChatGPT가 아님 (codex-oauth.provider.ts:60-64,71) | `codex login`으로 ChatGPT 재로그인 후 재제출 |
| `codex_auth_or_rate_limit_no_retry` / `http_401_no_retry` / `http_403_no_retry` / `http_429_no_retry` | OAuth·API 폴백 인증/레이트 한도 — 어느 경로에서도 재시도 없음 (codex-oauth.provider.ts:86-99, src/llm/openai-compat.provider.ts:19; 폴백도 `no_retry|auth_or_rate`면 중단 branches.service.ts:84) | 자격·쿼터를 고친 뒤 다시 제출 |
| `queue_full` | 대기 큐 상한(RB_QUEUE_MAX=16) 초과 (src/tasks/tasks.service.ts:11-18,48) — HTTP 200 `status:"error"`로 온다 (src/tasks/runs.controller.ts:12) | 큐가 빌 때 재제출하거나 RB_QUEUE_MAX 조정 |
| `nested_wait_deadlock` | 중첩 전용 1슬롯 레인 포화 (tasks.service.ts:21-22,41-43) | rb 안쪽에서 rb 재호출 금지; 슬롯 해제 대기 |

CLI 종료 코드: HTTP 비-2xx·네트워크 오류 → exit 1 (rb.ts:27,58-59). wait 모드는 `status==="accepted"`만 0, `failed|error|blocked|escalated`는 1 (rb.ts:54). `rb mcp`는 프로세스가 죽는 대신 `isError:true` 툴 결과를 돌려준다 (src/cli/mcp-stdio.ts:54,83-95).

## 중첩 호출 = local 강제

negative 분기가 띄우는 `codex exec` 자식에는 자동으로 `RB_NESTED=1`이 붙는다 (codex-oauth.provider.ts:77). 그 안에서 `rb run`/`rb mcp`를 다시 부르면 요청 body에 `nested:true` + `negativeProvider:"local"`이 실린다 (rb.ts:46, mcp-stdio.ts:79). 서버는 `body.nested`·`x-rb-nested:1` 헤더·`RB_NESTED` 환경 변수 중 하나로 중첩을 인식해 negativeProvider를 local로 강제하고 전용 1슬롯 레인으로 보낸다 (src/connectors/connectors.controller.ts:13-16, tasks.service.ts:37,41-46) — SOL이 자기 자신을 재귀 호출하는 것을 막는 장치다.

## 예시

    node dist\cli\rb.js run --source codex --goal "설계 리스크 검수" --workdir C:\repo --test "npm test"
    node dist\cli\rb.js run --goal "비밀 다루는 작업" --local-negative --live --workdir C:\repo --test "npm test"
    node dist\cli\rb.js mcp   # MCP 클라이언트용 stdio JSON-RPC; 도구 rb_run/rb_get/rb_metrics (mcp-stdio.ts:19-48)

기본 엔드포인트는 `http://127.0.0.1:18290`, `RB_URL`로 바꿀 수 있다 (rb.ts:5, mcp-stdio.ts:7).
