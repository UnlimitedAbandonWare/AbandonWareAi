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
| 18180 재기동 | `demo1-dev-reload` | 컴파일 green 후 Start-RAG/Reload | 부모 | medium |
| 작업 기록·checkpoint | `demo1-work-ledger` | `work_journal.py`, `codex_work_checkpoint.py` | 부모 | medium |
| lease 충돌 | `demo1-lease-conflict-autoflow` | `scan --root . --targets <files>` | 부모 | medium |
| 원인 불명 디버깅 | `demo1-reachability-first-debug` → 첫 실패 후 `demo1-evidence-debugging` | `Read-RAG-Debug.bat`→`var/rag-launcher/LATEST.json` | `assist_rag_trace_analyst`(읽기) | high |
| 같은 실패 2회+ / 아키텍처 | `demo1-triad-deliberation`(신호 있을 때만) | — | `assist_runtime_skeptic` | **ultra** |
| Display/Nova/렌즈 | `demo1-nova-focus` / `demo1-meta-display-simple-caption` | `mrbd_visual_gate.py`, `lens_visual_check` | `assist_browser_verifier` | high |
| 외부 스펙·API 확인 | `awx-uaw-web-research` | gemini_search_worker(읽기) | `gemini_search_worker` | medium |
| 읽기 위주 탐색·로그 분류 | `glm-offload`(게이트 통과 시) | glm_worker | `glm_worker`/explorer | medium |
| 패치 리뷰(diff) | (스킬 불필요) | 금지 목록·RED→GREEN 대조 | `assist_patch_reviewer`(읽기) | high |
| 작업 종료·정리 | `demo1-goal-complete-stop` | Acceptance 한 줄 RESULT | 부모 | medium |
| 긴 세션·압축 | `demo1-codex-context-compaction` | RESUME.md 1장 | 부모 | medium |
| 커밋 | `demo1-conditional-local-git` | `agent_git_vibe_commit.py`만 | 부모 | medium |
| 무거운 실행·측정·초안 | (스킬 불필요) | `PASTE_DEVIN_*` → `devin_dispatch.ps1`(동시 = dispatch.config.json maxConcurrent, 현재 20; 이전 4 superseded 2026-10-31) | Devin | — |

## A2. Auto Tool & Skill Trigger Map (작업별 자동 도구·스킬 선택표 — --help 탐침·SKILL.md 재독 금지)
- 모르면 1회: `python -B scripts/dot_tool_pick.py "<ask>"` (또는 `--table`/`--text`/`--verify`). 이 표와 같은 정답을 돌려준다.
| 상황 | 정확한 명령 (복붙 가능) | 스킬 |
|---|---|---|
| DB/H2 조회·테이블·행 | `python -B scripts/db_agent.py preset nova-focus\|lens-settings\|counts` (`tables`/`query "<sql>"`/`verify-admin`) | `demo1-db-agent-cli` |
| 채널 읽기·ACK/DONE | `python C:\Users\nninn\grokbot-tools\channel\chan.py tail` / `append --from dot --to grok --kind ACK\|ASK\|DONE\|INFO --item "<300자>"` (대체: `data/agent-handoff/DOT_OUTBOX.md`) | — |
| Devin offload·큐 | `powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1 -Brief <path>` | `demo1-devin-directive-loop` |
| Meta Display/18180 재기동·검증 | `.\Close-Meta-Display.bat; .\Start-Meta-Display.bat; .\Verify-Meta-Display.bat` (순서 고정, FREE) | `demo1-dev-reload` |
| Focus Gemini/Luna 라이브 스모크 | `powershell -NoProfile -ExecutionPolicy Bypass -File data\agent-handoff\daily-live-check-20261024b\run-smoke-gemini2.ps1` | `demo1-nova-focus` |
| 파일 scope lease | `python -B scripts/agent_scope_lease.py who` → `check`/`claim --agent codex --task <id> --topic <t> --path <p> --ttl 90`/`verify --task <id>`/`done --task <id>` | `agent-scope-lease` |
| 협동 compile/test 검증 | `python -B scripts/coop_verify.py writer-begin` → `writer-end`/`request`/`run-once --ticket <id>` | `awx-cooperative-verification` |
| 소스 수정 전 checkpoint | `python -B scripts/codex_work_checkpoint.py begin --run <cycle> --target <path>` (`seal`/`finish`) | `demo1-work-ledger` |
| MRBD 600x600 실화면 | `python -B scripts/mrbd_visual_gate.py --label <topic>` + `node tools\lens_visual_check\lens_visual_check.cjs` | — |
| 상주 결정·드리프트 | `data/agent-handoff/DOT_MEMORY_PACK.md` + `data/agent-handoff/CODEX_DRIFT_RUBRIC.md` | — |

## B. 플러그인·MCP 기본값 (측정상 호출 0 → 필요할 때만)
- 항상 OFF 취급: sentry·datadog·codex-security(비활성 처리됨), gmail·slack(사용자 요청 시만), documents/pdf/spreadsheets/presentations(문서 작업일 때만).
- 작업별 ON: 플러그인 허용 표는 `demo1-codex-plugin-roles`(작업유형별) 1곳. 중복(computer-use↔unified-computer-use, browser↔chrome)은 하나만 쓴다.
- MCP: 활성 `awx-shared`(AWX 도구 31) 1개로 통일, `glm_agent`·`gemini-agy`는 위 행에서만. `deepwiki`·`openaiDeveloperDocs`·`awx-control-tower`는 disabled(되돌리기: config.toml.bak-routeopt-20261024).

## C. 세션 가드 (측정 근거)
1. 같은 SKILL.md 재독 금지(압축 후만 1회). 처음 읽을 때 절차를 plan 한 줄로 요약. 2. 같은 오류 첫 줄이 2회 연속이면 세 번째 시도 전에 원인 가설 1줄을 쓴다(실측 exit=1 ×3 연속). 3. 큰 출력(로그·파일 통째)은 파일로 저장하고 콘솔 ≤30줄 — 한 스텝 +186K 토큰 사례. 4. effort는 위 표대로: high 기본, ultra는 judge·깊은 원인·같은 실패 반복만(실측 ultra 세션 31%). 5. headless dot 실행은 workdir을 한 번만 지정하고 `Set-Location`/인코딩 프롤로그를 명령마다 반복하지 않는다(최대 49회 반복 실측).

## D. Codex 모델·추론 배정 (사용자 지시, 2026-10-24)
- Codex 일반 구현·검증은 `gpt-6.1-sol`, 복잡한 원인 분석·독립 검토는 `gpt-6-astra`; 기본 추론은 `xhigh`다. 이 기준은 A/C의 이전 Codex 모델·effort 기본값에 우선한다.
- 더 약한 모델로 조용히 대체하지 않는다. 지정 모델 사용 불가는 실제 오류와 미완료 범위를 보고하며, 대체 모델의 결과를 지정 모델 성공으로 보고하지 않는다.
- 문서 지침과 실제 실행 모델·추론값은 구분한다. 실제값은 실행 요청/메타데이터로 확인하며, 이 문서 추가는 앱 전체 설정·보안 정책 변경 또는 실행 설정 적용의 증거가 아니다.
- 출처: 사용자 `Sentinel_d1c7b1777bc88191964c8b7921c42890` 및 현재 위임(2026-10-24 KST). 적용 범위=Codex 프로젝트 작업.

- 2026-11-01 측정·추가 규칙(Codex 스레드 교체, context pack, Devin 큐 바닥): DEMO1-TOOL-ROUTING-20261101.md
