외부 API: 없음 — 로컬 파일·롤아웃 집계와 네트워크 없는 sandbox hook probe만 사용했다.
PLUGIN_USAGE:
- Superpowers: NOT_USED
- Browser: NOT_USED
- Computer: NOT_USED
- GitHub: NOT_USED
- Exa / web research: NOT_USED
- Vercel: NOT_USED
- AWX Control Tower: NOT_USED
- Meta Wearables: NOT_USED
- GLM: NOT_USED

# D02 — Codex Plugin & Hook Latency/Coverage Audit

- 날짜: 2026-12-06 KST, read-only audit. 제품 소스 diff 0, Gradle 0, 실호출 0, 비밀 파일 열람 0.
- 정본 JSON: `var/synergy-amp-poc/d02-codex-plugin-hook-audit/hooks_audit.json` (`hooks_audit.json:1`).
- 측정 원본: `var/synergy-amp-poc/d02-codex-plugin-hook-audit/hook_latency_measurements.json` (`hook_latency_measurements.json:1-13`).
- 플러그인 노출 원본: `var/synergy-amp-poc/d02-codex-plugin-hook-audit/plugin_presence.json` (`plugin_presence.json:1-23`).
- 플러그인 사용 원본: `var/synergy-amp-poc/d02-codex-plugin-hook-audit/plugin_usage_scan.json` (`plugin_usage_scan.json:1-14`).

## 1. 고정 구성과 커버리지

`.codex/hooks.json`의 `UserPromptSubmit`은 4개 그룹·5개 command handler다 `.codex/hooks.json:69-126`. 순차 실행이라면 timeout 합계는 75초, context limit 합계는 2048이다. 개별 값은 night learning 5초/240 `.codex/hooks.json:69-81`, project capability 40초/512 `.codex/hooks.json:82-93`, source-edit 10초/512 `.codex/hooks.json:94-105`, refresh+checkpoint 10초/784 `.codex/hooks.json:106-125`다. PreToolUse/PostToolUse/Stop은 각각 `.codex/hooks.json:127-152`, `.codex/hooks.json:153-174`, `.codex/hooks.json:175-220`에 있다.

repo `.codex/config.toml`은 plugin 섹션이 없고 verbosity/compaction/`approval_policy="never"`/agents 기본값만 있다 `.codex/config.toml:1-12`. 따라서 plugin enabled/disabled 판정은 repo config가 아니라 user/app-side config와 rollout catalog로 분리해야 한다.

## 2. 측정된 hook latency

측정 방법: 케이스별 warmup 1회 + 측정 7회, subprocess wall clock. 네트워크·provider probe는 하지 않았다. production project hook의 전체 경로는 `awx_device_bus`가 `shared.env`/`.env`를 읽는 경로를 포함하므로 비밀 열람 금지 때문에 NOT_RUN으로 남겼다 `scripts/awx_resource_inputs.py:56-67`; 대신 safe early-exit와 `providers={}` sandbox를 측정했다 `hook_latency_measurements.json:9-13`.

| 대상 | median ms | p95 ms | exit/증거 |
|---|---:|---:|---|
| PowerShell no-op startup | 153.303 | 156.969 | exit 0×7, `hook_latency_measurements.json:19-23` |
| Python no-op startup | 71.141 | 74.585 | exit 0×7, `hook_latency_measurements.json:116-120` |
| `demo1_vibe_skill_router.py resolve` | 264.713 | 273.917 | exit 0×7, `hook_latency_measurements.json:213-217` |
| `tool_learning_rag.py query` | 130.890 | 137.850 | exit 2×7 (`no chunks`), `hook_latency_measurements.json:310-317` |
| `source_edit_triage.py` direct positive | 109.403 | 113.392 | exit 0×7, `hook_latency_measurements.json:407-411` |
| `source_edit_root_hook.ps1` neutral | 444.495 | 451.141 | exit 0×7, `hook_latency_measurements.json:504-509` |
| `source_edit_root_hook.ps1` positive | 435.835 | 479.402 | exit 0×7, `hook_latency_measurements.json:603-607` |
| `project_capabilities_hook.ps1` safe local-env early exit | 481.394 | 500.941 | exit 0×7, `hook_latency_measurements.json:701-706` |
| project capability sandbox, hello/providers empty | 1818.701 | 1943.966 | exit 0×7, `hook_latency_measurements.json:800-805` |
| project capability sandbox, audit/providers empty | 1623.453 | 1800.612 | exit 0×7, `hook_latency_measurements.json:900-904` |
| project capability sandbox, web-research/providers empty | 1469.636 | 1885.374 | exit 0×7, `hook_latency_measurements.json:999-1003` |
| project capability sandbox, session-analysis/providers empty | 1626.012 | 1932.294 | exit 0×7, `hook_latency_measurements.json:1098-1102` |
| direct `awx_device_bus.py hook` sandbox | 962.461 | 1485.082 | exit 0×7, `hook_latency_measurements.json:1196-1200` |
| direct `auto_route.cmd classify` | 189.267 | 225.863 | exit 0×7, `hook_latency_measurements.json:1293-1297` |

판정: SOL 문서의 150ms는 “실측 전 설계값”이었다 `docs/ops/synergy-amp-20261206/sol/sol-01-codex-autotrigger.md:33`. 이번 실측에서는 PowerShell startup만으로 median 153.303ms라서, 새 PowerShell 프로세스를 쓰는 현재 구조는 hook logic 0ms라도 그 예산을 초과한다. source hook은 10초 timeout 안이지만 positive median 435.835ms다. project capability의 sandbox 전체 경로는 provider probe와 secret read가 없는 하한 조건에서도 median 1.47–1.82초며, direct bus만 median 962.461ms다.

## 3. unified skill/incident auto-routing이 없는 이유

결론: 현재 `UserPromptSubmit`은 unified skill/incident router를 호출하지 않고, 고정 목적 분류기 여러 개를 문자열로 이어 붙인다.

1. `hooks.json`의 5개 UserPromptSubmit handler 중 어느 command도 `demo1_vibe_skill_router.py resolve` 또는 `tool_learning_rag.py query`를 호출하지 않는다 `.codex/hooks.json:69-126`.
2. `project_capabilities_hook.ps1`은 env/key/secret-like prompt에서만 router를 `local-env-intake`로 호출한다 `.codex/hooks/project_capabilities_hook.ps1:44-57`. 일반 skill `resolve`가 아니다.
3. 같은 hook 안에 공개 웹 조사 regex/injection `.codex/hooks/project_capabilities_hook.ps1:98-107`, `auto_route classify` injection `.codex/hooks/project_capabilities_hook.ps1:109-145`, 세션 분석 regex/injection `.codex/hooks/project_capabilities_hook.ps1:190-218`이 각각 따로 있고, 마지막에 `Merge-HookContext`가 문자열을 합친다 `.codex/hooks/project_capabilities_hook.ps1:220-252`.
4. `source_edit_triage.py`는 router에서 `local_environment_intake`만 import한다 `.codex/hooks/source_edit_triage.py:7-8`; 고정 source-edit 안내를 만들고 `.codex/hooks/source_edit_triage.py:10-18`, 자체 regex가 맞을 때만 출력한다 `.codex/hooks/source_edit_triage.py:30-47,50-64`.
5. night learning은 고정 4개 practice만 본다 `scripts/night_learning_recall.py:15-28`. `tool_learning_rag` corpus와 연결되지 않았다.
6. `tool_learning_rag.py query`는 로컬 BM25 corpus를 읽는 CLI로 문서화돼 있다 `scripts/tool_learning_rag.py:13,17`; 실행 시 모든 chunk를 읽고 점수 계산한다 `scripts/tool_learning_rag.py:857-894`. 그러나 현재 checkout에 `docs/tool-learning-rag/chunks`가 없어 측정 7/7이 `no chunks`, exit 2였다 `hook_latency_measurements.json:310-317`. incident recall corpus가 비어 있으므로 자동 incident routing 재료가 없다.
7. 이 run의 실제 hook preamble은 `AWX project resources: {"status":"evidence_needed","reason":"resource-operation-rejected"}`였다. `awx_device_bus`는 broad exception fallback에서 바로 그 reason을 출력한다 `scripts/awx_device_bus.py:315-317`. 재현은 secret-reading 금지와 충돌하므로 production full path는 NOT_RUN이다.

## 4. enabled/disabled plugin 대비 actual usage

사용 스캔은 최신 400 candidate rollout 중 top-level demo-1 세션 19개, 42,839 records를 집계했다. prompt/arguments/results는 출력하지 않는다 `plugin_usage_scan.json:4-13`. 이것은 account-wide billing ledger가 아니라 해당 세션들의 invocation evidence다.

| lane | config/catalog | actual usage evidence | 판정 |
|---|---|---|---|
| GitHub | `github@openai-curated=true` `plugin_presence.json:3-23`; lane evidence `plugin_presence.json:243-254` | 19 calls, 18 completed/1 failed `plugin_usage_scan.json:102-112` | enabled-and-used |
| Google Drive | TOML enabled map에는 없고 remote host plugin exposure만 관측 `plugin_usage_scan.json:461-478` | 20 calls, all completed `plugin_usage_scan.json:113-121` | app-side-exposed-and-used; TOML enablement 미증명 |
| Exa | plugin configEnabled 없음, MCP exa enabled/visible `plugin_presence.json:197-206` | 1 completed `plugin_usage_scan.json:64-72` | MCP-enabled-and-used |
| Meta Wearables | plugin `meta-wearables-webapp=false`지만 MCP `metaWearables` enabled `plugin_presence.json:321-330` | 1 completed `plugin_usage_scan.json:73-81` | plugin-disabled-but-MCP-lane-used; lane split이지 곧바로 policy violation은 아님 |
| Browser | `browser=true`, `chrome=false` `plugin_presence.json:3-23`; lane `plugin_presence.json:219-230` | `web.search` extension 90회 `plugin_usage_scan.json:402-405` | enabled. 다만 rollout server attribution이 없어 Browser plugin vs host web extension으로 확정 못함 |
| Superpowers | enabled `plugin_presence.json:207-218` | attributed invocation 없음 `plugin_usage_scan.json:15-100` | enabled-not-observed-used |
| Computer | `computer-use=true`, `unified-computer-use=false` `plugin_presence.json:3-23`; lane `plugin_presence.json:231-242` | attributed invocation 없음 `plugin_usage_scan.json:15-100` | enabled-not-observed-used |
| Visualize | enabled `plugin_presence.json:300-311` | attributed invocation 없음 `plugin_usage_scan.json:15-100` | enabled-not-observed-used |
| codex-security | enabled `plugin_presence.json:3-23` | scanned invocation surface 없음 `plugin_usage_scan.json:15-100` | enabled-not-observed-used |
| gmail/slack/sentry/datadog/chrome/documents/pdf/presentations/template-creator/codex-app-tools/unified-computer-use | disabled `plugin_presence.json:3-23` | attributed invocation 없음 `plugin_usage_scan.json:15-100` | disabled-not-observed-used |
| spreadsheets | disabled `plugin_presence.json:3-23` | host skill cache exposure는 관측 `plugin_usage_scan.json:461-478`, invocation 없음 | disabled-but-exposed; not used |
| AWX Control Tower | legacy `awx-control-tower` MCP disabled, `awx-shared` enabled `plugin_presence.json:47-58`; lane `plugin_presence.json:331-343` | 19개 세션에서 awx-shared invocation 없음 `plugin_usage_scan.json:15-100` | replacement-configured-not-observed-used |

주의: `codex_app` 429 calls와 `codex_apps` 39 calls는 서로 다른 server label이다 `plugin_usage_scan.json:26-45`. heavy `codex_app` automation traffic을 disabled `codex-app-tools` plugin 사용으로 동일시하지 않았다. host skill exposure는 catalog evidence이지 invocation이 아니다.

## 5. 종합 판단

- 150ms unified routing은 현재 구조에 그대로 얹을 수 없다. PowerShell 1개, router subprocess 1개만으로도 이미 예산을 넘는다 `hook_latency_measurements.json:19-23,213-217`.
- unified routing 부재의 1차 원인은 기술 부재가 아니라 구조적 분리다: hook들이 각기 다른 regex/classifier/fixed string을 만들고, general router와 tool-learning corpus는 호출되지 않는다 `.codex/hooks.json:69-126`, `.codex/hooks/project_capabilities_hook.ps1:98-145,190-218`.
- incident recall은 corpus 자체가 없어 현재 작동하지 않는다 `scripts/tool_learning_rag.py:857-894`, `hook_latency_measurements.json:310-317`.
- plugin 정책 판정은 TOML boolean만으로 끝내면 안 된다. Google Drive처럼 TOML enabled map에 없지만 app-side exposed remote plugin이 실제 사용되고, Meta Wearables처럼 plugin disabled와 MCP enabled가 나뉘는 경우가 있다 `plugin_usage_scan.json:64-81,102-121`.

## 6. Acceptance evidence

- `var/synergy-amp-poc/d02-codex-plugin-hook-audit/hooks_audit.json` 생성 및 JSON parse 검증 완료(명령은 result.md 기록).
- 본 report는 위 각 항목에 repo/source/artifact `file:line` anchor를 포함한다.

STATUS: DONE
