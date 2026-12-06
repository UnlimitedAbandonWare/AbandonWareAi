# d04 — Codex 도구 ROI 6-tier와 유효 실행 사이클

## 결론 (3줄)
1. 7일/40개 rollout 표본 1,360 calls 중 `exec`가 1,278(94.0%)이고 failure 220(17.2%)이라, 최우선 ROI 개선은 exec 내부 command-family와 실패 클래스 귀속이다.
2. `send_message`/`spawn_agent`/wait-family는 65 calls의 고빈도 churn으로 batch/offload 대상이며, 명시 duplicate는 browser/chrome·computer-use/unified-computer-use 2쌍이다.
3. dot catalog는 verify allOk로 재사용 가능하지만 102 recipes/481 aliases는 장기적으로 사용량 계측이 필요하고, registry의 `not_probed`는 unavailable이 아니다.

## 범위와 검증 명령

- 모드: bounded read-only analysis. 제품/스크립트 수정, Gradle, 서버 재시작, browser, live paid API 없음.
- `python -B scripts/codex_tool_roi_audit.py --days 7 --max-files 40 --json` -> exit 0; 원본 `var/exp-absorb-uaw-20261206/workers/d04-codex-tool-roi-and-cycles/roi-audit-raw.json:1`.
- `python -B scripts/dot_tool_pick.py --verify` -> exit 0, `allOk=true`는 `dot-tool-pick-verify.log:4`.
- `python -B scripts/tool_capability_registry.py --json` -> exit 0, static-only(`live=false`)와 28 candidates는 `tool-capability-static.json:4-8`.
- 파생 집계는 `static-counts.json:1`, anchor 검증은 71/71 PASS(`summary-anchor-validation.json:3-7`).

## 실측 수치

| 영역 | 수치 | 검증 앵커 |
|---|---:|---|
| ROI audit | 7일, 40 files scanned, 41 rows, 1,360 calls, 220 failures | `static-counts.json:3-16` |
| action 분포 | DISABLE_UNUSED 17, BATCH_CONSOLIDATE 7, REVIEW_IDLE 11, OFFLOAD_DEVIN 2, KEEP_CORE 4 | `static-counts.json:10-16` |
| 최다 호출 | exec 1,278(94.0%), send_message 41, file_change 15, spawn_agent 14, wait-family 10 | `static-counts.json:18-101` |
| zero-use enabled | 14개(이 중 browser/computer-use는 duplicate, codex-security는 policy-off) | `static-counts.json:127-142` |
| dot_tool_pick | 70 triggers/69 active/1 retired, 24 skill links, 129 fallbacks, 118 checks, 6 spring actions, 602 keywords | `static-counts.json:169-178` |
| recipes | 102 recipes, 481 aliases, core tier1 9, high-freq tier2 14, specialized 46 | `static-counts.json:179-210` |
| capability registry | 28 candidates, configured false 2개(`exa_api`, `gemini_google_search`), transport cli 15/mcp 5/env 2/file 4/desktop 1/http 1 | `static-counts.json:265-278` |

## 6-tier ROI 분류

분류 기준은 `summary.json:160-169`에 있다. observed frequency는 audit direct call이고, dot tier는 curated frequency이며, effect는 결과가 아니라 action/역할/지연 proxy다.

| tier | 도구/그룹 | 판정 근거 |
|---|---|---|
| high-frequency/high-effect | `exec`, `file_change`; curated core tier1 9개, high-freq tier2 14개 | exec/file_change는 KEEP_CORE 관측 행(`static-counts.json:18-29`, `:42-53`), curated tier는 `dot_tool_pick.py:1378-1386`과 verify allOk |
| high-frequency/low-effect | `send_message`, `spawn_agent`, wait-family(`wait`, `sleep`, `wait_agent`) | 41+14+10 calls, action은 OFFLOAD_DEVIN/BATCH_CONSOLIDATE(`static-counts.json:30-101`) |
| low-frequency/high-value | `devin_sub`, `list_agents`, high-cost judge family(gpt-6.2-sol/grok/codex_sol/swe-2-1-max/swe-2-max/swe-2-flash-max) | devin_sub/list_agents는 1회 KEEP_CORE(`static-counts.json:102-125`); judge family는 30초+ 고비용 구조(`static-counts.json:298-329`) |
| conditional | enabled zero-use nonduplicate 11개, browser/desktop/localhost/local-LLM/web-research registry, specialized dot triggers 46개 | zero-use는 제거 근거가 아니라 REVIEW_IDLE(`static-counts.json:127-142`); scope/cost 조건은 `summary.json:331-386` |
| duplicate | browser↔chrome, computer-use↔unified-computer-use; 구조적 shared-primary overlap | 정책은 `DEMO1-ROUTING-TABLE.md:45`, 관측 목록은 `static-counts.json:162-167`, shared-primary는 `static-counts.json:222-263` |
| unavailable | DISABLE_UNUSED 17개, direct env-absent `exa_api`/`gemini_google_search` | 17개 목록은 `static-counts.json:143-161`, env absent는 `tool-capability-static.json:354-405` |

## 추출한 유효 실행 사이클

1. **ROI audit cycle**: rollout 날짜/max-files 제한 -> item/response scan -> config/routing policy 결합 -> decide/score -> JSON ranking. bounded지만 CommandExecution을 `exec`로 접는다(`scripts/codex_tool_roi_audit.py:76-97`, `:121-159`, `:216-323`).
2. **dot pick cycle**: ask normalize -> active trigger scoring -> spring/scoped override -> cached-only UAW reweight -> skill/check probe -> primary/fallback 출력 -> `executionStatus=NOT_RUN`(`scripts/dot_tool_pick.py:3483-3687`).
3. **zero-miss fallback cycle**: static no-match -> agent_tool_find -> fallback file preflight -> vibe router in-process resolve -> runnable command 또는 unavailable(`scripts/dot_tool_pick.py:3503-3582`, `:3320-3357`).
4. **catalog verify cycle**: retired skip -> path exists -> skill frontmatter -> allOk/exit 0 또는 3(`scripts/dot_tool_pick.py:3715-3747`; 실측 allOk는 `dot-tool-pick-verify.log:4`).
5. **capability select cycle**: static configured -> optional bounded live probe -> TTL cache+negative cooldown -> scope filter -> status/configured/latency/token 순 select_best(`scripts/tool_capability_registry.py:493-689`, `:701-812`).
6. **recipe cycle**: normalize -> lazy first-wins index -> exact command -> NOT_RUN. 102 recipes 규모에서도 lookup은 O(1)지만 catalog governance가 필요하다(`scripts/dot_tool_pick.py:3010-3096`).

## 재사용 가능한 경험

- bounded scan과 structure-only config 파싱은 유지한다(`scripts/codex_tool_roi_audit.py:4-10`, `:48-73`).
- 추천과 실행을 분리하는 `executionStatus=NOT_RUN` 계약은 유지한다(`scripts/dot_tool_pick.py:3681-3684`).
- UAW dynamic은 cached-only 기본, 실패 시 정적 순위 fail-soft를 유지한다(`scripts/dot_tool_pick.py:3368-3406`, `:3770-3776`).
- configured와 live probe를 분리하고 negative cooldown을 두는 registry 설계는 유지한다(`scripts/tool_capability_registry.py:10-22`, `:701-706`).
- retired를 skip하고 존재+frontmatter를 검사하는 catalog verify는 유지한다(`scripts/dot_tool_pick.py:3715-3747`).

## 격리/quarantine

- `configured=true` 또는 `not_probed`를 live available로 취급하지 않는다(`tool-capability-static.json:23-28`).
- 7일 zero-use만으로 conditional MCP/plugin을 mass-disable하지 않는다(`static-counts.json:127-142`).
- exec total만으로 어떤 script가 실패를 만들었는지 단정하지 않는다(`scripts/codex_tool_roi_audit.py:100-110`).
- recipe/trigger 개수 자체를 효과 지표로 쓰지 않는다(`static-counts.json:169-182`).
- secret presence 이상을 읽거나 유료 provider를 availability probe로 호출하지 않는다(`scripts/tool_capability_registry.py:18-22`, `:526-534`).

## actionable patch/design findings

1. **AF-1 exec attribution**: sanitized executable/script first token과 exit class를 bounded aggregate로 추가해 1,278/220을 script-level ROI와 failure taxonomy로 분해한다(`summary.json:678-689`).
2. **AF-2 collab/wait 수렴**: send/spawn/wait 65 calls를 managed queue와 batch status wait로 묶고 전후 calls/wait 시간을 측정한다(`summary.json:690-700`).
3. **AF-3 duplicate 기본경로 고정**: browser/chrome과 computer-use/unified-computer-use는 작업유형별 default 하나만 노출한다(`summary.json:701-710`).
4. **AF-4 recipe usage telemetry**: top-15 주석과 102 recipes 현실의 차이를 hit count/last-used로 측정해 core/long-tail/retired를 나눈다(`summary.json:711-721`).
5. **AF-5 availability badge**: selector가 configured/not_probed/available/expires_at을 구분해 표시하게 한다(`summary.json:722-732`).
6. **AF-6 shared-primary metadata**: codex_triage_cli 7개 등 shared primary trigger에 subcommand/role metadata를 추가해 중복 오판을 막는다(`summary.json:734-742`).

## NOT_RUN

- `tool_capability_registry.py --probe`: NOT_RUN — read-only/no-live-paid-api 범위를 넘는 live probe 가능성이 있어 static JSON과 코드 계약만 사용했다.
- Gradle/JUnit/server restart/browser/OAuth/live provider/paid API: NOT_RUN — 분석/증거 모드.
- 제품/스크립트 패치: NOT_RUN — strict write boundary. 이 보고서와 `var/.../d04...` 산출물만 작성했다.

## 산출물 검증

- `summary.json`은 valid UTF-8 JSON이며 71개 unique file:line anchor가 모두 유효하다(`summary-anchor-validation.json:3-7`).
- 상세 tier 정의와 cycle/quarantine/findings는 `summary.json:55-750`에 있다.