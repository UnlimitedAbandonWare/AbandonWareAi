# DEMO1-ROUTING-TABLE (T1, 2026-10-24) — dot/Codex 라우팅 1장 (세션당 1회만 읽기)

근거: 측정 `var/codex-opt-20261024/measure/REPORT.md` (10/19~22, 65 세션·61 headless). 스킬 SKILL.md 접근 285회 중 재독 153(54%), update_plan 1/65, MCP 0/8·플러그인 0/20 호출, 셸 실패 10%, 단일 스텝 +186K 토큰 점프. `.agents/skills/INDEX.md`(56KB)는 실제 읽기 0회 — 통독 금지, 필요하면 `Select-String`으로 이름만 찾는다.
원칙: 요청 1건 = primary 스킬 1개(+필요 시 가드 1개). 해당 행이 없으면 스킬 없이 진행(`intent: null`). 불확실하면 `python -B scripts/demo1_vibe_skill_router.py resolve "<요청>"` 또는 `scripts/demo1_tool_placement_scan.py scan "<요청>"` 1회.

## A. 작업유형 → 스킬 / 도구 / 에이전트 / effort
| 작업유형 | 스킬(1개) | 도구·명령 | 에이전트 | effort |
|---|---|---|---|---|
| 컴파일·스모크 확인 | `compile-verify-smoke` | `Verify-RAG.bat` / `Verify-Meta-Display.bat` | 부모 | high |
| 소스 수정 시작 | `demo1-source-edit-three-way-preflight` | `agent_preflight.py`, lease begin/end | 부모 | high |
| 회귀·집중 테스트 | `regression-check` | focused `--tests`/`unittest`만(전체 스위트 금지) | 부모 | high |
| BAT/서버 실행 기록 | `demo1-bat-run-ledger` | `agent_run.cmd`, Start-RAG | 부모 | medium |
| 18180 재기동 | — (아카이브됨; `demo1-chat-deploy-verify`) | 컴파일 green 후 Start-RAG/Reload | 부모 | medium |
| 작업 기록·checkpoint | `demo1-work-ledger` | `work_journal.py`, `codex_work_checkpoint.py` | 부모 | medium |
| lease 충돌 | `demo1-lease-conflict-autoflow` | `scan --root . --targets <files>` | 부모 | medium |
| 원인 불명 디버깅 | `demo1-reachability-first-debug` → 첫 실패 후 `demo1-evidence-debugging` | `Read-RAG-Debug.bat`→`var/rag-launcher/LATEST.json` | `assist_rag_trace_analyst`(읽기) | high |
| 같은 실패 2회+ / 아키텍처 | `demo1-triad-deliberation`(신호 있을 때만) | — | `assist_runtime_skeptic` | **ultra** |
| Display/Nova/렌즈 | `demo1-meta-display-simple-caption` | `mrbd_visual_gate.py`, `lens_visual_check` | `assist_browser_verifier` | high |
| 외부 스펙·API 확인 | `awx-uaw-web-research` | gemini_search_worker(읽기) | `gemini_search_worker` | medium |
| 읽기 위주 탐색·로그 분류 | `glm-offload`(게이트 통과 시) | glm_worker | `glm_worker`/explorer | medium |
| 패치 리뷰(diff) | (스킬 불필요) | 금지 목록·RED→GREEN 대조 | `assist_patch_reviewer`(읽기) | high |
| 작업 종료·정리 | `demo1-goal-complete-stop` | Acceptance 한 줄 RESULT | 부모 | medium |
| 긴 세션·압축 | `demo1-codex-context-compaction` | RESUME.md 1장 | 부모 | medium |
| 커밋 | — (`agent_git_vibe_commit.py`) | `agent_git_vibe_commit.py`만 | 부모 | medium |
| 무거운 실행·측정·초안 | (스킬 불필요) | `PASTE_DEVIN_*` → `devin_dispatch.ps1`(관리형 큐, 동시성·입장 기준 §F) | Devin | — |

## A2. Auto Tool & Skill Trigger Map (작업별 자동 도구·스킬 선택표 — --help 탐침·SKILL.md 재독 금지)
- 모르면 1회: `python -B scripts/dot_tool_pick.py "<ask>"` (또는 `--table`/`--text`/`--verify`). 이 표와 같은 정답을 돌려준다.
| 상황 | 정확한 명령 (복붙 가능) | 스킬 |
|---|---|---|
| DB/H2 조회·테이블·행 | `python -B scripts/db_agent.py preset nova-focus\|lens-settings\|counts` (`tables`/`query "<sql>"`/`verify-admin`) | `demo1-db-agent-cli` |
| 채널 읽기·ACK/DONE | `python C:\Users\nninn\grokbot-tools\channel\chan.py tail` / `append --from dot --to grok --kind ACK\|ASK\|DONE\|INFO --item "<300자>"` (대체: `data/agent-handoff/DOT_OUTBOX.md`) | — |
| Devin offload·큐 | `powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1 -Brief <path>` | `demo1-devin-directive-loop` |
| 개발 surface 브라우저 검증 | `node scripts/codex_browser_agent.js --url-smoke <loopback-url>` → `python -B scripts/browser_verify_receipt.py record --surface <surface-id> ...` → `python -B scripts/browser_verify_receipt.py validate --surface <surface-id>`; surface 계약은 `configs/browser-developer-surfaces.json` | `demo1-vibe-browser-auth` |
| Meta Display/18180 재기동·검증 | `.\Close-Meta-Display.bat; .\Start-Meta-Display.bat; .\Verify-Meta-Display.bat` (순서 고정, FREE) | `demo1-chat-deploy-verify` |
| Focus Gemini/Luna 라이브 스모크 | `powershell -NoProfile -ExecutionPolicy Bypass -File data\agent-handoff\daily-live-check-20261024b\run-smoke-gemini2.ps1` | — (`dot_tool_pick` 일치) |
| 파일 scope lease | `python -B scripts/agent_scope_lease.py who` → `check`/`claim --agent codex --task <id> --topic <t> --path <p> --ttl 90`/`verify --task <id>`/`done --task <id>` | — (`agent_scope_lease.py`) |
| 협동 compile/test 검증 | `python -B scripts/coop_verify.py writer-begin` → `writer-end`/`request`/`run-once --ticket <id>` | `awx-cooperative-verification` |
| 소스 수정 전 checkpoint | `python -B scripts/codex_work_checkpoint.py begin --run <cycle> --target <path>` (`seal`/`finish`) | `demo1-work-ledger` |
| MRBD 600x600 실화면 | `python -B scripts/mrbd_visual_gate.py --label <topic>` + `node tools\lens_visual_check\lens_visual_check.cjs` | — |
| 상주 결정·드리프트 | `data/agent-handoff/DOT_MEMORY_PACK.md` + `data/agent-handoff/CODEX_DRIFT_RUBRIC.md` | — |

## B. 플러그인·MCP 기본값 (측정상 호출 0 → 필요할 때만)
- 항상 OFF 취급: sentry·datadog·codex-security(비활성 처리됨), gmail·slack(사용자 요청 시만), documents/pdf/spreadsheets/presentations(문서 작업일 때만).
- 작업별 ON: 플러그인 허용 표는 `demo1-codex-plugin-roles`(작업유형별) 1곳. 중복(computer-use↔unified-computer-use, browser↔chrome)은 하나만 쓴다.
- 기본 MCP: `awx-shared`는 AWX 관제, `agy_fleet`는 관리형 플릿, `devin_sub`는 범위·검증이 명시된 Devin 위임에 사용한다. SOL 검수는 관리형 SOL 레인에서 회수한다. 공식 외부 검색 및 Exa 사용은 `AGENTS.md`의 검색 규칙을 따른다. `glm_agent`는 가용성 게이트를 적용한다. `awx-control-tower`는 로컬 MCP 설정에서 비활성이다. `deepwiki`·`openaiDeveloperDocs`는 demo-1 기본 자동 라우팅에서 제외하며, 일부 클라이언트에 노출된다. `gemini-agy`는 로컬 설정에서 비활성이다. 도구가 세션에 표시되면 연결·권한을 별도로 확인한다.

## C. 세션 가드 (측정 근거)
1. 같은 SKILL.md 재독 금지(압축 후만 1회). 처음 읽을 때 절차를 plan 한 줄로 요약. 2. 같은 오류 첫 줄이 2회 연속이면 세 번째 시도 전에 원인 가설 1줄을 쓴다(실측 exit=1 ×3 연속). 3. 큰 출력(로그·파일 통째)은 파일로 저장하고 콘솔 ≤30줄 — 한 스텝 +186K 토큰 사례. 4. effort는 위 표대로: high 기본, ultra는 judge·깊은 원인·같은 실패 반복만(실측 ultra 세션 31%). 5. headless dot 실행은 workdir을 한 번만 지정하고 `Set-Location`/인코딩 프롤로그를 명령마다 반복하지 않는다(최대 49회 반복 실측).

## D. Codex 모델·추론 배정 (사용자 지시, 2026-10-24)
- 보조 모델 배정·API 라우팅 작업을 시작할 때 [OpenAI 조건부 무료 API 명세](../API_ROUTING_SPEC.md#openai-complimentary-api)와 명세에서 연결한 작업 계획기를 먼저 확인한다. 후보 모델, 공유 승인 범위, 호출 허용 여부를 Devin 지시서와 SOL 인수 근거에 함께 남긴다.
- Codex 일반 구현·검증은 `gpt-6.2-sol`, 복잡한 원인 분석·독립 검토는 `gpt-6-astra` (또는 `gpt-6.2-astra`); 기본 추론은 `xhigh`다. 이 기준은 A/C의 이전 Codex 모델·effort 기본값에 우선한다 (2026-11-19 SOL 6.2 승격).
- 더 약한 모델로 조용히 대체하지 않는다. 지정 모델 사용 불가는 실제 오류와 미완료 범위를 보고하며, 대체 모델의 결과를 지정 모델 성공으로 보고하지 않는다.
- 문서 지침과 실제 실행 모델·추론값은 구분한다. 실제값은 실행 요청/메타데이터로 확인하며, 이 문서 추가는 앱 전체 설정·보안 정책 변경 또는 실행 설정 적용의 증거가 아니다.
- 출처: 사용자 `Sentinel_d1c7b1777bc88191964c8b7921c42890` 및 현재 위임(2026-10-24 KST). 적용 범위=Codex 프로젝트 작업.

- 2026-11-01 측정·추가 규칙(Codex 스레드 교체, context pack, Devin 큐 바닥): DEMO1-TOOL-ROUTING-20261101.md


## E. `/chat` 코어 우선 · 기기 어댑터 · 중앙 배포 라우팅 (2026-11-26)
- 상세 규약: `docs/agents-rules/DEMO1-CHAT-CORE-ORCHESTRATION.md`
- `/chat` 배포·안전 재기동·라이브 검증(유일 중앙 경로, `coordinator` 전용): `python -B scripts/chat_patch_verify_cycle.py --target main` (`dot_tool_pick.py` intent `chat-deploy-verify`, `meta-display-restart`).
- Devin 20기 통합 종료 + `/chat` 반영: `python -B scripts/devin_fleet_orchestrate.py finalize --manifest <path> --verify-chat` (워커는 `central_exec_coordinator.py enqueue-verify`만 호출, 단독 포트 재기동 금지).
- 외부 기기 어댑터 확장: `main/java/com/example/lms/device/` (`DeviceSurfaceAdapter`, `DeviceSurfaceRegistry`, `DeviceSurfaceGatewayService`, `/api/public/devices/surfaces`).

## F. 모델·난이도·우선순위 라우팅 + 배치 CLI + 폴백 매트릭스 (2026-11-27 SWE-2.1 Max 전환 반영)

정본 구현: `C:\Users\nninn\grokbot-tools\devin-dispatch\swe21_policy.py` + `scripts/devin_orch_router.py`(`infer_difficulty`/`recommend_model`/`route_task`/`classify_failure_action`). `devin_fleet_orchestrate.py validate|launch --auto-route`와 `finalize --sol-digest`가 이 표를 적용한다.

### F1. Task-Nature × Difficulty × Priority → 모델
- **SWE-2.1 Max 무료 프로모션 기간(~`2026-12-09 17:00 KST`, `paidFallback=false`)**: 탐색·웹검색·원인추적·구현·테스트·보고 전 작업의 기본 Devin 모델은 **`swe-2-1-max`** (`reasoningEffort=max`, `devin models list` Free 확인 필수, 최대 20기). Ultrafast(`*-lightning`) 및 Cloud(`--cloud`) 세션과 유료 자동 폴백은 차단한다. 만료 24시간 전 알림 후 만료 시 공식 정책 재확인 전까지 중단한다.
- **계정별 무료 자격**. 현재 선택기의 `Free` 표시와 실제 차감 증거를 함께 기록한다. 공개 프로모션과 계정 표시가 다르면 `managedLocalModel.accountFreeEvidence`에서 모델별로 확인한다. 동일 계정·모델의 정밀 일간/주간 카운터, 정산된 추가 비용, 공급자의 추가 과금 차단, 확인 영수증과 재검토 시각이 확보되면 재배정을 허용한다. 과거 종료일 뒤에도 최신 검증으로 재등록할 수 있다. 차감 또는 과금이 관측되면 해당 모델의 무료 배정만 중단한다.
- **용량과 재시도**. 계정 전체 복구 중에는 일반 신규 시작을 0으로 본다. 모델별 제한이 확인되면 조건을 충족한 다른 모델을 신규 작업에 배정할 수 있다. 이미 401/403/429를 받은 실행은 원래 ID로 상태를 회수한다.

| 작업 성격 | difficulty | priority | 실행 배정 |
|---|---|---|---|
| 읽기 전용 조사·웹검색·문서/설정 단일 파일 | low | any | 관리형 Free 모델 또는 자격이 확인된 Junie Lite |
| 단일 scoped 편집(문서·cfg) | medium | P1–P3 | 관리형 Free 모델과 범위별 편집권 |
| P0 critical/blocker 또는 high 난이도 편집 | high | P0 | SOL 6.2 판단, Free 디스패처의 현재 입장 한도 내 실행 |
| 복합 편집·Java/빌드/오케스트레이터 경로(≥2 allowed_paths 또는 heavy path) | high | any | SOL 6.2 통합, 파일이 겹치지 않는 작업을 관리형 큐에 배정 |
| Codex 소스 품질·핵심 아키텍처·독립 검수·설계 | — | — | Codex SOL 6.2 `gpt-6.2-sol` |
| task `model` 필드 명시 | — | — | 현재 관리형 Free 모델만 허용. 만료 또는 권한 불명은 신규 실행 보류 |

- difficulty 추론 순서: `difficulty` 명시값(low/medium/high) > access `read*` → low > allowed_paths ≥2 또는 heavy(`.java`·`main/java/`·`pom.xml`·`build.gradle`·`devin_dispatch`·`devin_sub`·`central_exec_coordinator`·`orchestrate`) → high > 전부 문서/설정(`.md`/`.txt`/`.yaml`·`docs/`·`.agents/`) → low > else medium.
- priority 정규화: `P0..P3`·`critical/high/normal(medium)/low`·`0..9` → `0..9` (edit P1, read-only P2).
- launch 순서(`order_workers_for_launch`)는 우선순위와 계획 순서를 따른다. 배치의 20개 작업은 관리 목표다. 실제 시작량은 디스패처의 공급자 쿨다운, CPU·RAM과 소유 범위 검사로 결정한다.

### F2. 배치 CLI 대체 (반복 호출 1회화)
| 반복 패턴 | 대체 명령(복붙 가능) |
|---|---|
| Get-Content/Test-Path/Get-FileHash 루프 N회 | `python -B scripts/codex_batch_exec.py --slice PATH:START[:END] [--slices-json f] --exists p1 p2 --hashes p3 --compact` (slice ≤24, paths ≤100, 비밀 경로 자동 제외) |
| 세션 시작 probe 5회+(preflight·cockpit·lease·tool_pick·memsync) | `python -B scripts/codex_turn_start_cli.py --ask "<작업>" --for codex [--for-codemode] [--check-live]` (기본 ≤25줄 요약, 관측 전용 — lease claim은 `agent_scope_lease.py` 별도) |
| Devin fleet 수동 dispatch·status·finalize | `python -B scripts/devin_fleet_orchestrate.py validate --plan plan.json --auto-route` → `launch --plan plan.json --auto-route --manifest m.json` → `status --manifest m.json [--watch]` → `finalize --manifest m.json --verify-chat --rollup --sol-digest digest.md` (+ `reallocate --manifest m.json`) |
| Antigravity 공개 웹 검색 | `python -B scripts/devin_search_plugin.py research --host antigravity --query "<public question>"`. 미해결·`async_deadline_fallback` 항목은 `fallbackTool`(`search_web`)을 지금 1회 실행하고 같은 `runId`만 나중에 관측한다. 401/403/429는 재시도 금지. |
| 기존 실행 인수 | [SWE-2.1과 Sol 인수 절차](DEMO1-SWE21-SOL-ORCHESTRATION.md)에 따라 정확한 실행 ID로 등록·착수·완료 증거를 확인한다. |

### F3. 결정적 폴백 매트릭스 (`classify_failure_action`; 401/403/429·유료 폴백 금지)
| 상태/사유 | action | target | retrySafe |
|---|---|---|---|
| DONE + accepted | KEEP_ACCEPTED | none | no |
| launch 전 cooldown 대기(`model_cooldown_wait`/`free_capacity_wait`/`free_recovery_wait`/`ratelimit_cooldown`), pid·run_dir 없음 | WAIT_IN_FLIGHT | 관리형 큐에서 동일 ID 대기. 별도 대체 실행은 미착수와 소유권 확인 뒤 승인된 경로에 인계 | no |
| verdict RATE_LIMITED 또는 사유에 `401`/`403`/`429`/`ratelimit`/`rate_limit` | HOLD_RATELIMIT_NEEDS_CONFIRM | codex-sol-or-user-confirm | **no — 보고 후 중지** |
| `claim_conflict`/lease/scope 사유 | RECLAIM_STALE_LEASE_OR_RESCOPE | `agent_scope_lease_reclaim` | yes |
| PENDING/RUNNING/DISPATCHING | WAIT_IN_FLIGHT | `devin_sub_wait_batch` | no(대기) |
| 그 외 미수락·불명 | ESCALATE_SOL_OR_SPLIT | `gpt-6.2-sol` | no |

- 401/403/429·쿼터는 어떤 레인에서도 자동 재시도하지 않는다 — HOLD 후 사용자/SOL 확인으로 보고한다. `finalize --sol-digest <md>`는 fleet 결과를 SOL 코디네이터용 `.md`+`.json` digest로 압축 출력한다.
