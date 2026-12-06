# d12 — 도구 선택기·학습·invoker·rescue wiring 감사

## 결론 (3줄)
1. 저성과(실측 churn/timeout)와 고가치 미선택(wiring gap)은 별개 결함이며, 이 트리에서 더 큰 손실은 **미선택** 쪽이다.
2. 가장 확실한 wiring gap은 `tool_learning_rag` — 정본 corpus(`docs/tool-learning-rag`) 부재 + consumer 스키마 불일치 + `dot_tool_pick` 미참조로 156개 교훈이 한 군데에서도 실사용되지 않는다.
3. 한국어 자연어 선택기 결함(커밋 교훈 회수 → conditional-commit 오선택)과 UAW 캐시 staleness(TTL 300s vs 48h)는 즉시 패치 가능한 selector 계열 P0/P1이다.

## 1. dot_tool_pick.py — 카탈로그는 건전, 선택기에 2개 결함

실측 (`python -B` import 카운트, exit 0): triggers **70**(active 69/retired 1), skills 24, fallbacks 129, checks 118, keywords 602, exact-dup 키워드 7종, shared-primary **9그룹/26엔트리**(그중 `codex_triage_cli` 단독 공유 7엔트리), springAction 엔트리 6/고유 액션 5, recipes **102**, tier1 9/tier2 14. `--verify` exit 0 allOk=true — 경로·frontmatter·retired skip 검사 통과 (`scripts/dot_tool_pick.py:3715-3747`).

| # | 증거 (검증됨) | 판정 |
|---|---------------|------|
| 1-1 | `pick('비슷한 과거 커밋 교훈 찾아줘')` → `triggerId=conditional-commit` (실측 exit 0). git-experience-recall 키워드는 영문 4개뿐(`scripts/dot_tool_pick.py:356-365`), conditional-commit은 "커밋" 한글 포함(`scripts/dot_tool_pick.py:404-407`), 매칭은 substring 카운트(`scripts/dot_tool_pick.py:3141-3155`) | **selector/description gap P0**: read-only 회수 요청이 write-oriented 커밋 명령을 추천받음 |
| 1-2 | `pick('experience recall prior commit lookup')` → `git-experience-recall` 정정중(실측 exit 0) | 영문 키워드 일치 시 정상 — 카탈로그 결함 아님 |
| 1-3 | `pick('tool learning rag query')` → 정적/ATF 매칭 없음, `routerIntent=rag-search` 제네릭 fallback만(실측 exit 0); `rg tool_learning_rag scripts/dot_tool_pick.py` 0건 | **트리거 부재**: learning corpus 가리키는 경로 자체가 없음 |
| 1-4 | UAW 동적: cache TTL 300s(`scripts/uaw_dynamic_skill_bridge.py:54`)인데 `data/agent-handoff/uaw_skill_cache.json` mtime age **48.25h**, `_cache_fresh` false, probe 결과 `hasUawDynamic=false`. `_uaw_reweight`는 cached-only라 stale 시 무력(`scripts/dot_tool_pick.py:3373-3381`) | **wiring gap P1**: 동적 재가중 설계는 있으나 실가동률 ~0 |
| 1-5 | shared-primary 9그룹 26엔트리(예: safe-search-triage :1194-1217 계열) — 어떤 트리거가 같은 primary를 공유하는지 subcommand/role 구분 메타 없음 | 설계 부채 P2: hit-count telemetry 없이는 미선택 vs 사장() 구분 불가 |

재사용 가능: `executionStatus=NOT_RUN` 추천/실행 분리 계약(`scripts/dot_tool_pick.py:3681-3684`), `--verify` 전수 검사.

## 2. tool_learning_rag.py — 고가치 자산이 3중 wiring gap으로 사장

| # | 증거 | 판정 |
|---|------|------|
| 2-1 | `Test-Path docs/tool-learning-rag` → **MISSING**. corpus 기록 위치는 스크립트 상수(`scripts/tool_learning_rag.py:27`), query는 chunks 없으면 `no chunks` exit 2(실측, `scripts/tool_learning_rag.py:857-874`) | 정본 corpus 부재 — **under-selection, 성능 문제 아님** |
| 2-2 | 워크스페이스 result.json **30개 전부 파싱 성공**(DONE 29/PARTIAL 1), raw lessons **156**, reporting-eligible 150/zero-reporting 6, zero-evidence lesson 0건 — 교훈 품질 게이트(`scripts/tool_learning_rag.py:469-472`)는 통과하는 자산 | 자산은 고가치·정합 |
| 2-3 | `awx_auto_trigger_engine` fast lookup hay는 `situation/tool/command/lesson/taskType/summary`를 읽고(`scripts/awx_auto_trigger_engine.py:245`) producer가 쓰는 키는 `best_tool/task_type/tool_detail/situation`(`scripts/tool_learning_rag.py:561-568`) — 교집합은 `situation`뿐이라 점수는 생길 수 있으나 반환 `tool`/`command`는 `best_row.get("tool")/("taskType")/("command")` 조회라 **항상 빈 문자열**(:256-259) | **스키마 불일치**: corpus를 재생성해도 BM25 dormant gem lookup(:472-473)은 라우팅 불가 결과만 반환 |
| 2-4 | state.json `stats_at` 2026-11-10T22:46(`data/tool-learning-rag/state.json:146`), last_summary lessons_total 143/new_candidates 986 미처리(:147-158) | 파이프라인 1개월 정체 |
| 2-5 | base-rate: `devin\|refactor-cleanup` sample 32, DONE+CHANNEL 10(31.2%), **TIMEOUT 21**(`data/tool-learning-rag/state.json:105-110`) vs java-source-fix 82.2%(:78-86), research-readonly 84.4%(:111-117) | refactor-cleanup은 **timeout-dominated 저성과 워크플로** — 단 특정 도구 인과 아님(heuristic 분류, `scripts/tool_learning_rag.py:570-581`) |

재사용 가능: DONE+provenance+non-empty evidence 만 reporting source로 인정하는 품질 게이트, jaccard dedupe, base-rate 테이블.

## 3. AgentToolInvoker + manifest — 17개 유효 도구, chat 경로는 web.search 하나만

매니페스트 23개 = **enabled 17 / disabled 6**(`main/resources/tool_manifest__kchat_gpt_pro.json:1-264`). disabled 6개(`rag.retrieve`, `places.search`, `geo.reverse` = legacy_reference_not_exposed / `message.send`, `n8n.notify`, `jobs.enqueue` = side_effect_tool_deferred)는 전부 live `@Component` 구현체가 있지만 **의도된 격리**이며 `ToolPolicyEnforcer`가 `tool_disabled`로 거부(`main/java/com/abandonware/ai/agent/policy/ToolPolicyEnforcer.java:48-50`) — 미선택이 아니라 quarantine.

| # | 증거 | 판정 |
|---|------|------|
| 3-1 | `invokeForPrompt`는 `web.search` 외 전부 `prompt_tool_not_supported` 거부(`main/java/com/abandonware/ai/agent/tool/AgentToolInvoker.java:76-82`) | chat evidence 경로 사실상 1개 도구 |
| 3-2 | `agent.tools.api.enabled`, `agent.tools.web-search.enabled` 는 main/resources 전체에서 설정 **0건**(rg 실측) → 둘 다 default false(`InternalAgentToolController.java:40-45`, `ToolManifestCatalog.java:187-196`) | default-OFF 게이트: internal API 전면 비활성, web.search도 feature-flag 재검사 |
| 3-3 | chat에서 agent web은 admin+flag+registry 3중 게이트(`ChatApiController.java:5012-5015`), public은 자동검색 폴백(:2694-2695) | 의도된 안전장치 — 다만 kg.query/failure.pattern/causal 계열 read-only 고가치 도구의 chat 승격 설계는 부재 |
| 3-4 | `describeTools`가 enabled/registered/disabledReason 행을 제공(:310-337) | 재사용 가능한 가시성 |

판정: enabled 17개는 **저성과가 아니라 도달 불가** — 승격하려면 전면 개방이 아니라 per-tool output contract/budget/redaction 있는 allowlist 설계(AF-5).

## 4. ChatSearchRescueRouter — Grok lane은 저성과가 아니라 미배선 quarantine

| # | 증거 | 판정 |
|---|------|------|
| 4-1 | 프로덕션 호출은 `searchGemini` 단일 경로(`ChatWorkflow.java:3758-3763`), `search()` 호출 시 grok backend는 null(`ChatSearchRescueRouter.java:85-121`) | alternate-provider 경로 실배선 없음 |
| 4-2 | `GrokCliSearchBridge`는 public /chat 비활성 명시, `usableAdapter()` 항상 false, `search()` 항상 실패(`GrokCliSearchBridge.java:8-15`, :44-57); `SearchFallbackChain` 생성자도 Grok null(:46-56); 2026-12-13 sunset 정책 | **intentional quarantine** — 0회 사용을 저성과로 기록하면 오분류 |
| 4-3 | settleGrok/auth-failed 시 `grokAuthorizationRestored`까지 block, quota는 retryAt+60s, timeout/outage +15s — outcome-differentiated backoff(`ChatSearchRescueRouter.java:221-272`) | 재사용 가능한 백오프 설계 |
| 4-4 | GeminiGateway admission gate ~10개(OPT_OUT/EVIDENCE_SUFFICIENT/PROVIDER_DISABLED/QUOTA_COOLDOWN 등) + 429 cooldown | rescue 미발동은 주로 admission 설계 — 라우터 결함 아님 |

## 5. 저성과 vs 미선택 분리 판정표

| 분류 | 대상 | 근거 |
|------|------|------|
| **저성과(실측)** | send_message/spawn_agent/wait-family churn — 7일/40 rollout 표본, 65 calls, OFFLOAD/BATCH tier | `docs/ops/exp-absorb-uaw-20261206/workers/d04-codex-tool-roi-and-cycles.md:34-39` (d04 재인용, 재계산 안 함) |
| **저성과(워크플로)** | devin refactor-cleanup TIMEOUT 21/32 | `data/tool-learning-rag/state.json:105-110` — 도구 인과 아님, quarantine 해석 금지 |
| **고가치 미선택** | git_experience_recall(한국어 오선택), tool_learning_rag(3중 gap), kg.query/failure.pattern/causal 계열(도달 불가), UAW dynamic(stale) | §1-§3 표 |
| **quarantine(미선택 아님)** | manifest disabled 6종, Grok CLI rescue | §3-§4 |

## 6. actionable findings (패치/설계)

- **AF-1 P0** corpus 정본+스키마 동시 고정: schemaVersion 부여, consumer가 `best_tool/task_type/tool_detail` 읽도록 정렬. regeneration은 별도 소유 작업(본 감사 write boundary 밖).
- **AF-2 P0** git-experience-recall 한국어 키워드 추가 + conditional-commit에 '찾아줘/교훈' 동반 시 negative guard; golden probe 회귀 추가.
- **AF-3 P1** dot_tool_pick에 tool-learning-rag query/status 트리거 추가, `no chunks`를 정상 fallback과 구분 표시. hot path에서 aggregate 실행 금지.
- **AF-4 P1** UAW stale 시 `uawDynamic` absent 대신 `degradedReason=cache-stale`+ageSeconds 표면화; refresh는 기존 telemetry lane 소유.
- **AF-5 P1** ops read-only 도구 chat 승격은 invokeForPrompt 전면 개방이 아니라 per-tool allowlist+contract+budget 설계로.
- **AF-6 P2** Grok rescue를 test-only/quarantine으로 명명하거나 operator-only lane에서 adapter 재검증.
- **AF-7 P2** shared-primary 9그룹/26엔트리 + recipes 102개에 hit-count/last-used telemetry.
- **AF-8 P1** 저성과 판정은 script-level attribution부터: exec 1,278 calls/220 failures(d04)를 first-token/failure class로 분해.

## 7. NOT_RUN

| 항목 | 사유 |
|------|------|
| Gradle/JUnit/서버 재시작/브라우저/live provider/유료 API | analysis/evidence mode 명시 |
| `tool_learning_rag aggregate/grow` | docs corpus·state 쓰기 = write boundary 밖 |
| `/internal/agent/tools` live probe | admin token·서버 경계 — 정적 default만 확인 |
| UAW cache `--refresh` | cache 파일 쓰기 = write boundary 밖 |
| sibling d04/d19 수치 재계산 | 중복 금지 — 인용으로 대체 |

---
evidence machine-readable: `var/exp-absorb-uaw-20261206/workers/d12-tool-selector-wiring-audit/summary.json`
