# D05 — AWX MCP HTTP/STDIO connectivity audit

## 결론 (3 lines)

1. AWX HTTP 8765는 단일 인스턴스 실행·재사용 가드가 있으나, 감사한 MCP 클라이언트 설정에는 등록이 없어 **첫 사용 시 자동 연결은 확인되지 않았다**.
2. stdio `warm_reuse`는 readOnly 게이트·TTL 캐시·single-flight가 구현돼 있으나 기본값/설정 기준으로는 **opt-in 미활성**이다.
3. `agy_fleet`는 프로젝트 플러그인과 사용자/호스트 등록이 겹쳐 현재도 이중 노출되며, `agy_fleet_evidence_batch` 스키마가 direct typed vs plugin `parameters:null`로 갈라졌다.

## 검증한 근거

### 1. HTTP 8765 on-demand 연결

- HTTP 서버는 기본 `http://127.0.0.1:8765`와 `warm_reuse=False`를 선언하고 `/mcp`를 stateless Streamable HTTP로 노출한다: `scripts/awx_mcp_http_server.py:43-51`, `scripts/awx_mcp_http_server.py:257-268`, `scripts/awx_mcp_http_server.py:305-328`.
- 런처는 이미 리스닝 중이면 재사용하고, mutex가 잡혀 있으면 새 프로세스를 만들지 않는다: `scripts/start_awx_mcp_http.ps1:90-105`. 시작 후 readiness와 소유권을 검증한다: `scripts/start_awx_mcp_http.ps1:130-188`.
- post-boot drop-in은 `tier3_on_demand`/`startPolicy=on-demand`와 `-Action Start`를 정확히 갖는다: `configs/post-boot.d/awx-mcp.json:6-13`, `configs/post-boot.d/awx-mcp.json:30-45`.
- 그러나 실행기는 targeting 없는 on-demand를 `observe_only`로 두고 `INACTIVE_ON_DEMAND`에서 멈춘다: `scripts/post_boot_recover.py:200-237`, `scripts/post_boot_recover.py:1678-1683`.
- `.mcp.json`은 supabase만, `.devin/mcp_config.local.json`은 disabled supabase/Memory-Vault/glm_agent만, 플러그인 MCP는 `agy_fleet`만 갖는다: `.mcp.json:2-6`, `.devin/mcp_config.local.json:2-29`, `.agents/plugins/demo1-agy-fleet-orchestrator/mcp_config.json:2-10`. 정적 집계 명령은 exit 0에서 `serverEntries=5 agyFleetEntries=1 disabledEntries=3 awxHttpTokenCount=0 warmTokenCount=0`을 반환했다.
- 반례/결함: `configs/startup.json`의 명령은 `-Action Start`가 빠져 있고, 스크립트 기본 Action은 `Status`다: `configs/startup.json:1001-1013`, `scripts/start_awx_mcp_http.ps1:3-6`. 이 경로를 직접 쓰면 상태 출력 후 종료한다.
- 라이브 확인: `Get-NetTCPConnection`은 8765 listener 1개(pid 6680)를 보였고, `start_awx_mcp_http.ps1 -Action Status`는 exit 0/`listenerCount=1`/`startupInstalled=false`였다. Host를 `abandonwareai.kro.kr`로 맞춘 metadata probe는 HTTP 200과 `resource=https://abandonwareai.kro.kr/mcp`를 반환했다.

### 2. stdio `warm_reuse`

- warm reuse는 요청 `_meta {"awx/warmReuse": true}` 또는 `AWX_WARM_REUSE=1`을 요구하고, 등록된 readOnly 도구만 통과시킨다: `scripts/awx_mcp_stdio_server.py:89-100`, `scripts/awx_mcp_stdio_server.py:645-690`.
- non-warm 호출은 `OwnedWorker` subprocess를 만들고, warm 호출은 resident process 안에서 TTL cache/single-flight를 사용한다: `scripts/awx_mcp_stdio_server.py:535-541`, `scripts/awx_mcp_stdio_server.py:727-824`.
- 진단은 `awx/reuseStats`와 bounded `awx/warmToolBatch`로 노출된다: `scripts/awx_mcp_stdio_server.py:827-872`, `scripts/awx_mcp_stdio_server.py:921-946`.
- manifest 실측은 exit 0에서 `manifestTools=31 readOnly=24 mutable=7 build_error_mine_readOnly=True`였다.
- HTTP bridge는 `AWX_MCP_WARM_REUSE`가 켜진 경우에만 각 호출에 `_meta`를 붙인다: `scripts/awx_mcp_http_server.py:95-104`, `scripts/awx_mcp_http_server.py:319`. 테스트는 warm 설정에서 첫 in-process 호출과 두 번째 cache hit를 확인한다: `scripts/test_awx_mcp_http_server.py:285-308`.
- 하지만 런처는 owner/OAuth env만 설정하고 warm env는 설정하지 않으며, stdio sample client env에도 warm 변수가 없다: `scripts/start_awx_mcp_http.ps1:198-205`, `main/resources/mcp/awx-control-tower-mcp-client.sample.json:3-13`. 이 셸의 process/user/machine `AWX_MCP_WARM_REUSE`와 `AWX_WARM_REUSE`는 모두 비어 있었다.

### 3. `agy_fleet` plugin MCP 중복 노출

- 플러그인은 enabled이고 같은 `scripts/agy_fleet_mcp.py`를 MCP로 노출한다: `.agents/plugins/demo1-agy-fleet-orchestrator/plugin.json:2-6`, `.agents/plugins/demo1-agy-fleet-orchestrator/mcp_config.json:2-10`.
- 사용자/호스트 측 직접 등록도 같은 스크립트를 가리킨다: `C:/Users/nninn/.gemini/config/mcp_config.json:10-15`, `C:/Users/nninn/.codex/config.toml:133-137`. cli/sol profile은 이를 끄지만 base desktop app에는 적용되지 않는다: `C:/Users/nninn/.codex/cli.config.toml:52-56`, `C:/Users/nninn/.codex/sol.config.toml:54-58`.
- 현재 Antigravity MCP cache에는 `agy_fleet`와 `demo1-agy-fleet-orchestrator_agy_fleet` 두 디렉터리가 있다. 10개 도구 스키마를 비교했을 때 9개는 동일하고 `agy_fleet_evidence_batch`만 달랐다; direct는 `run_ids`/cap_bytes typed parameter, plugin은 `parameters:null`이었다.
- 라이브 프로세스 probe는 raw 8개 python, logical venv pair 4개를 보였다. 그중 2개 logical pair는 Antigravity `language_server.exe` pid 31444 아래, 2개는 Codex `codex.exe` pid 25868 아래였다.
- repo 안 audited config만 보면 `agy_fleet` 정의는 1개라는 점이 반례다. 즉 중복은 repo 단독이 아니라 **enabled project plugin + user/host-level registration layering**에서 발생한다.
- 이전 SOL 검토도 같은 진입점 중복과 schema split을 기록했고, 전역 typed 등록을 남기고 플러그인 MCP 항목만 비활성화하는 안을 권고했다: `docs/ops/agy5-parallel-20261206/sol/sol-01-v2-architecture.md:19-21`, `docs/ops/agy5-parallel-20261206/sol/sol-03-tool-skill-synergy.md:10`.

## 권고

1. **P0 — HTTP activation owner 단일화:** post-boot.d를 canonical으로 정하면 `configs/startup.json`의 AWX row를 retire하거나 `-Action Start`를 맞춘다. MCP client에 bare URL을 추가하기 전에 first-use preflight(`scripts/start_awx_mcp_http.ps1 -Action Start -Headless`) 또는 reviewed probe/start shim을 정의한다.
2. **P0 — `agy_fleet` 단일 등록:** 직접 host-level typed registration을 canonical로 유지하고 플러그인의 MCP 항목만 비활성화한다(훅/스킬은 유지). 사용자 설정 백업 후 공식 Desktop 재연결로 검증한다.
3. **P1 — warm reuse 활성 계약 결정:** HTTP warm reuse를 원하면 launcher-owned env에 `AWX_MCP_WARM_REUSE=1`을 두거나 per-request meta를 문서화한다. mutable tool은 계속 worker subprocess로 남는지 회귀 검증한다.
4. **P2 — 문서 공백 수정:** `docs/awx-mcp-remote.md`가 `scripts/awx_mcp_http_server.py:3`와 `scripts/awx_mcp_toolbox.py:266`에서 참조되지만 checkout에 없다. 복원하거나 참조를 정정한다.

## NOT_RUN

- live `/reuseStats` 인증 호출: owner key를 읽지 않아 NOT_RUN.
- 공식 Desktop 재연결/MCP cache refresh: 사용자 상태 변경이라 NOT_RUN.
- live 8765 warm-cache 호출: 인증·trace/state mutation 가능성으로 NOT_RUN.
- Gradle/서버 재시작: brief 금지로 NOT_RUN.

상세 machine-readable 근거와 패치/운영 권고는 `var/postboot-synergy-20261207/workers/d05-mcp-http-stdio-connectivity/summary.json`에 있다.
