# d14-preimage-conflict-root-cause — work_scope_preimage_changed 11건·fallback_exited 57건 근본 원인 분석

## 결론 (3줄)
- 11건 `work_scope_preimage_changed`는 전부 **작업이 한 번도 시작되지 않은 상태(tries=0)에서 큐 대기 중 외부 레인이 같은 파일을 먼저 생성·수정**해 발생했다. 자기 유발(self-inflicted) 0건, 교차 세션 범위 겹침이 구조적 원인이며 5건은 codex-autonomy/agy scope-claim이 창(window) 안에서 겹친 것이 직접 증거로 확인된다.
- 57건 `fallback_exited`는 네이티브 등록이 시작되지 않은 채 쿨다운·용량 홀드로 대체 공급자에 넘어갔고, 최종 52/57이 repo 접근이 불가능한 mcp_cli(ollama)에 떨어져 exit 0이지만 내용이 없는 출력만 남겼다. SOL62 독립 검증은 이들을 정확히 FAIL로 걸러냈으므로 낭비는 "실행 불능 공급자 발사 자체"다.
- 권고: **patch** — 최소 쌍은 (G1) 디스패치 시점 교차 시스템 겹침 검사·지연 + (G3) 무능력 폴백 발사 억제. 둘 다 기존 claims/intent 보드를 읽기만 하면 된다.

## 증거 (file:line)
### 메커니즘 — work_scope_preimage_changed
- 차단 설정자(라이브 트리 유일): `C:\Users\nninn\grokbot-tools\devin-sub\devin_sub.py:995-1002` — 디스패치 시 `work_binding()` 재계산, 불일치 → `state='BLOCKED', reason='work_scope_preimage_changed'` 후 return. `tries` 증가는 1010행에서 그 뒤에 일어나므로 차단된 작업은 영원히 tries=0.
- 해시 로직: `devin_sub.py:391-410` — 경로별 sha256, **없는 파일은 None** (나중에 파일이 생겨도 불일치).
- 바인딩 고정 시점: `scripts/devin_fleet_progress.py:623-636` `registration_binding()` — 제출 시 한 번만 계산해 `registrationBinding`으로 저장(1313/1321행).
- 겹침 검사는 인트라-플릿뿐: `scripts/devin_fleet_progress.py:1367-1374` `running_scope_overlap()` — 같은 플릿 READY 편집 작업만 검사. 교차 플릿·교차 시스템 검사 없음.
- 클레임 스냅샷 시점: `scripts/devin_fleet_orchestrate.py:189-201` — 위임 전 중앙 스토어에 claim-edit. 그러나 베이스라인 p90 큐 대기 10279초 동안 다른 레인이 파일을 바꿀 수 있다.
- 재시도 불가: `scripts/orch/dyn/resilience_governor.py:76-82` — DISPATCH_FAILURE max_retries 0.

### 직접 증거 — 교차 세션 겹침 (codex-autonomy scope-claim과 창 겹침)
상관표: `var/agy5-parallel-poc/d14-preimage-conflict-root-cause/codex_window_correlation.json`
- d05-build-priority-budgeter: `data/agent-handoff/codex-autonomy/gptpro-pack-priority-2a710e3c/journal.json:7` + `scope-claim-gptpro-pack-priority.json:14` — 클레임 07:22:56–07:27:49 UTC, 차단 창 07:09:53–07:26:27 UTC 안. 동일 2경로, verified 종료.
- d08-build-quant-eval: `data/agent-handoff/codex-autonomy/gptpro-pack-eval-7fcf0b4d/journal.json:7` — 07:23:53 UTC 시작, 창 07:10:07–07:28:46 UTC 안.
- d10-fix-search-decision-routing: `data/agent-handoff/codex-autonomy/hebi-identity-safe-patch-17034398/scope-claim-hebi-identity-free9-20261201.json:22` — agy 클레임 07:24:29–07:48:08 UTC가 창 07:25:58–07:28:46 UTC를 덮음. 테스트 파일은 16:28:09 KST에 생성.
- d08-chat-trace-policy-attribution: `data/agent-handoff/codex-autonomy/openai-api-web-search-20261202/journal.json:10` — AnswerExecutionTrace.java 클레임 13:31:43 UTC, 창 13:00:37–13:46:37 UTC 안.
- w2-dynamic-route-followup: `data/agent-handoff/codex-autonomy/realtime-accel-sol2-oso-ec5cf368/scope-claim-realtime-accel-sol2-oso-ec5cf368.json:14` (08:44–09:15 UTC) 및 hebi-identity-safe-patch(미종료) — 5시간 창 이전·도중 동일 파일 클레임. agy-89 d10과 교차 플릿 중복으로 둘 다 BLOCKED.

### 미식별 외부 쓰기 (클레임 기록 없음, 파일 타임라인이 창 안)
- d04/d06/d07 (gptpro 배치): 등록 시 preimage null(파일 없음) → 파일이 16:23–16:27 KST(=창 안)에 생성. d05/d08-eval과 같은 배치 패턴. 상세: `var/agy5-parallel-poc/d14-preimage-conflict-root-cause/incidents_enriched.json`.
- d06-impl-grok-sunset-policy-java: GrokCliSunsetPolicy.java가 13:31:18 KST 생성(창 13:05–13:46 안).
- d1/d2 (git_ship·vibe): test_git_ship.py 19:34:45, test_conditional_local_git.py 19:34:56, test_agent_git_vibe_commit.py 19:40:25 KST — 창 19:15–20:04 안. 겹치는 devin-sub 작업들은 12월 2–3일로 사건 이후라 인과 아님(`preimage_overlap_devin_sub.json`).

### 메커니즘 — fallback_exited
- 자격: `provider_fallback.py:81-97` 시작 안 한 등록만. 선택 순서: `provider_fallback.py:112-140` sol→junie→grok→mcp_cli. 홀드 분류: `provider_fallback.py:17-23`. mcp_cli exit-0 복원: `provider_fallback.py:896-940`.
- 통계(57건, 베이스라인 창): 제공자 mcp_cli 52·junie 3·sol 2 / 홀드 free_recovery_wait 38·account_cooldown_wait 13·dispatch_hourly_wait 5·dispatch_reserve_wait 1 / 전원 tries=0·exit 0 / 첫 거절 grok:read_only_sandbox_unavailable 21·junie launch_admission 13·adapter_refused 10. 상세: `incidents_enriched.json`.
- 16건 요약에는 "Access Level: Restricted (No repository or tool access available)" 문구 — mcp_cli는 repo 접근 없이 출력만 생성. result.json 전부 NEEDS_CONFIRM·accepted=false, SOL62 독립 검증 FAIL 정상.

## 인시던트별 표 (fleet, worker, reason, likely cause)
기계 판독용 전표는 `var/agy5-parallel-poc/d14-preimage-conflict-root-cause/summary.json`의 `workScopePreimageChanged.incidents`(11건)에 있다.

| # | fleet | jobKey | reason | likely cause (confidence) |
|---|-------|--------|--------|---------------------------|
| 1 | agy-003544f2… | d04-build-active-legacy | work_scope_preimage_changed | 미식별 외부 생성, 창 안 (high) |
| 2 | agy-003544f2… | d05-build-priority-budgeter | work_scope_preimage_changed | codex-autonomy gptpro-pack-priority 겹침 (proven) |
| 3 | agy-003544f2… | d06-build-evidence-digest | work_scope_preimage_changed | 미식별 외부 생성, 창 안 (high) |
| 4 | agy-003544f2… | d07-build-security-verify | work_scope_preimage_changed | 미식별 외부 생성, 창 안 (high) |
| 5 | agy-003544f2… | d08-build-quant-eval | work_scope_preimage_changed | codex-autonomy gptpro-pack-eval 겹침 (proven) |
| 6 | agy-3851dbda… | w2-dynamic-route-followup | work_scope_preimage_changed | agy scope-claim 겹침+교차 플릿 중복 (medium) |
| 7 | agy-4f03a14e… | d06-impl-grok-sunset-policy-java | work_scope_preimage_changed | 미식별 외부 생성, 창 안 (high) |
| 8 | agy-5a08fa6c… | d1-ship-verify-and-holds | work_scope_preimage_changed | 미식별 외부 수정(테스트), 창 안 (high) |
| 9 | agy-5a08fa6c… | d2-vibe-commit-and-guards | work_scope_preimage_changed | 미식별 외부 수정(테스트), 창 안 (high) |
| 10 | agy-6cd… | d08-chat-trace-policy-attribution | work_scope_preimage_changed | codex-openai-integration 클레임 겹침 (proven) |
| 11 | agy-89… | d10-fix-search-decision-routing | work_scope_preimage_changed | agy hebi-identity-safe-patch 겹침 (proven) |

분류 집계: 교차 세션 겹침 proven 5 / 미식별 동시 쓰기 6 / self-inflicted 0. fallback_exited 57건은 원인이 단일 클래스(무능력 폴백 발사)라 개별 표는 summary.json 통계로 대체.

## 권고 (keep/combine/patch/merge/retire/needs-evidence)
**patch** — 신규 프레임워크 없이 기존 claims/intent 보드만 읽는 최소 쌍:
- **G1 (필수)**: 디스패치 직전 겹침 검사를 인트라-플릿에서 교차 시스템으로 확장 — (a) var/central-coord 다른 플릿 활성 클레임, (b) `data/agent-handoff/codex-autonomy/*/scope-claim-*.json` 중 released=false, (c) `data/agent-intents/*.json` 보드. 활성 겹침이면 영구 BLOCKED 대신 지연 재큐. `devin_fleet_progress.running_scope_overlap`과 devin_sub 시작 경로가 같은 읽기 전용 스캐너를 재사용.
- **G3 (필수)**: repo 접근 불가 공급자(mcp_cli/ollama, read_only_sandbox_unavailable 클래스)는 repo 의존 작업에 발사하지 않음. 능력 있는 공급자가 없으면 `fallback_deferred_no_capable_provider`로 기록하고 네이티브 대기 유지 — SOL62 검증이 이미 정확히 거르므로 발사는 순수 낭비(57/57).
- G2 (선택): 활성 겹침이 없고 spec 해시가 같으면 디스패치 시 registrationBinding을 현재 postimage로 1회 재바인딩(전이 로그 기록)하거나 신규 작업으로 자동 재등록.
- G4 (선택): 플릿 제출 시 정규화 allowedPaths 해시로 교차 플릿 중복 편집 범위를 지연·중복제거(d10↔w2, d08-trace↔d12-trace-envelope 패턴).

## NOT_RUN / 한계
- 코드 경로 분석만 수행, 소스 수정·빌드·재시작·라이브 호출 없음(브리프 준수).
- 미식별 6건의 실제 작성자 PID/세션은 남은 저널이 없어 확인 불가 — needs-evidence가 아니라 가드(G1)가 작성자 식별 없이도 차단하도록 설계.
- 2개 raw fallback_exited 행은 베이스라인 창 밖이라 통계에서 제외(원시 59건 중 창 안 57건).
