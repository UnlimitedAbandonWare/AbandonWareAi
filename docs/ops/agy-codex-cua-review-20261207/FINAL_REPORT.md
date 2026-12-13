# Antigravity Desktop — Codex 상호 보완 연동 검토 및 조건부 최소 보완 최종 보고서

```text
RESULT: PARTIAL - 추천안의 3단 직렬 위임(AGY->Codex CLI->Codex Desktop Computer Use->DOT 상시 전파)은 기존 구조 대비 비효율·포그라운드 경합으로 반려하고, 네이티브 Windows GUI 한정 부분 채택 및 실행 권한·영수증 경계(동시 1세션 락·순환/중복 차단·CLI exit=0 vs GUI 영수증 분리·Browser-First) 최소 보완 완료 (로컬 Common Verifier 62/62 PASS + SOL-05 R3 PARTIAL_ACCEPT 9/9 로컬 통과; 외부 ChatGPT Cloud DOT 실UI 왕복 및 공식 Gemini 잔여 쿼터 표시만 NOT_RUN)
EVIDENCE: python -X utf8 -B scripts/common_verifier.py verify --spec var/agy-codex-cua-review-20261207/common_verifier_spec.json --root . -> code=0 (VERIFIED_PENDING_APPROVAL, testCount=62, failures=0, skipped=0), sha256=2966d524b66f9b0107fdd370caf32655b36541cd8009fdfcfb1d27acc2c5d518
```

- **안전 요약**: `실호출(유료 외부 API) 0, 비밀 열람 0, 제품 소스(main/java·resources·frontend) diff 0, Gradle 0, 종료 시 점유 lease 0`
- **기준 브랜치 / 로컬 `HEAD`**: `codex/owned-runtime-browser-restart` @ `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`
- **작업 ID**: `agy-codex-cua-review-20261207` (리스/수정 사이클: `agy-codex-cua-guard-20261207-7cfddce2` → `5928a3af` → `c64f7695`, 전량 종료 반납)
- **에이전트 배치**:
  - **주 지휘**: Antigravity Desktop **Gemini 4 Carbon (High)**
  - **병렬 감사 (Hydrogen × 3)**: `652fd862-bc1c-4e8c-900d-347dbd72ee85` (`Hydrogen-01` 연동·스킬 감사), `03ee564f-36fb-4a76-80b1-54b33039d29f` (`Hydrogen-02` Computer Use·브라우저 표면 감사), `4cfa478a-8ce0-40f3-b13e-43405d8da4ed` (`Hydrogen-03` 외래 리스 비충돌·반례 감사)
  - **심층 설계·실측·독립 심판 (SOL 6.2 × 5)**:
    - `SOL-01` (`01a24f33-30bd-7580-a63b-a98acbf50e63`, `sol-architect`): 기존 4표면 소스·스킬 대조 및 Self-Ask 긍정(`definer`) 축
    - `SOL-02` (`01a24f33-1f50-7421-9303-340159c6e844`, `sol-architect`): 라이브 `codex exec` 내부 `@oai/sky`(`mcp__node_repl__js`, `list_windows=34`) 실측 및 Self-Ask 부정(`aliaser`) 축
    - `SOL-03` (`01a24f33-215b-7282-b017-b889bc22891d`, `sol-architect`): 브라우저·CLI·DOT 3대 반례 검증 및 Self-Ask 반례(`challenger`) 축
    - `SOL-04` (`01a24f33-23c1-7a81-9e23-88a93686ab6d`, `sol-architect`): 하위호환 100% 최소 수정 아키텍처 설계
    - `SOL-05` (`01a24f3f-7129-7972-8900-d33ab5ac2ef6`, `sol-verifier`, 구현 불참): R1→R2→R3 3단계 적대적 반례 심판 (`Overall Verdict: PARTIAL_ACCEPT`, 로컬 9/9 통과)
  - **Devin (`swe-2-1-max` Free, 과금 `0`)**: 당일 동일 `HEAD`(`7491f893ca8c`) 검증 수락 완료분 15기(Wave-2 DOT Relay, Carbon-Hydrogen, Hyperconnect) 재사용 + 비중복 신규 읽기 전용 5기(`28134d`, `c33666`, `567e33`, `21279b`, `5ef59e`) 및 공개 웹 리서치 1기(`1869bd`) 단일 큐 등록(선행 큐 대기 만료/예약 게이트 `BLOCKED` 상태 및 원본 ID 무재시도 보존)

---

## 1. 기존 구조 vs 추천안 효율 비교 및 공식 문서·로컬 실측 근거

| 계층 / 작업 | GPT 웹 추천안 (4단 직렬 체인) | AbandonWareAi 현행 구조 + 부분 보완 | 확인 근거 (`DIRECT_VERIFIED`) |
|---|---|---|---|
| **지휘 및 `<30%` 인계** | Antigravity → Codex CLI 상시 중계 | **Antigravity Carbon 주 지휘 + Hydrogen 병렬 보조**, 공식 관측 쿼터 `<30%` 시에만 `request-command-handoff` / `ack-command-handoff`로 Codex Desktop 전환 (`30%` 정각 및 `quota_unknown`은 현 지휘자 유지) | `scripts/agy_native_policy.py:12,68-109`, `scripts/agy_campaign_command.py:194-205,315-412` |
| **소스 분석·심층 추론** | Antigravity → Codex CLI → Desktop 경유 | **`scripts/agy_codex_sol.py`**가 번들 `codex.exe exec --json` (`stdin` 파이핑, `CREATE_NO_WINDOW`)으로 `SOL 6.2` 직결 + `<1,600B` `subdealer-brief` 오케스트라 인계 | `scripts/agy_codex_sol.py:80,246-280`, `scripts/agy_continuous_engine.py:56,1141-1198` |
| **CLI → Desktop Computer Use 전달 여부** | CLI가 Desktop의 Computer Use로 작업 전달 가정 | **CLI→Desktop `app-server` 소켓(`app-server-control.sock`)은 미기동(`os error 10050`)으로 자동 중계 안 됨.** 단, 로컬 번들 `codex.exe`(`0.172.0`)가 `computer-use@openai-bundled`(`v26.1201.41126`)의 `mcp__node_repl__js`(`@oai/sky`)를 직접 마운트함(`SOL-02` 라이브 `sky.list_windows()=34` 확인). 그러나 Windows Computer Use는 **활성 데스크톱 포그라운드 마우스·키보드를 강제 점유**하고 앱별 권한 승인을 요구함 | OpenAI 공식 `computer-use.md:78-80,119-138,231`, 로컬 `plugin.json`/`guidance.md`, `SOL-02` `01a24f33-1f50-7421-9303-340159c6e844` 실측 |
| **웹/UI 검증 (`/chat`, Display, G2)** | Codex Desktop Computer Use 의존 | **Playwright(`2,200ms`, `350` tok, 포커스 비침범)** 및 **Antigravity 내장 Browser 서브에이전트(`4,500ms`, 격리 사이드패널)** 우선; Computer Use(`7,000ms+`, `1,400+` tok)는 파일/셸/브라우저로 불가능한 **네이티브 Windows GUI 앱**에만 제한 사용 | `scripts/tool_capability_registry.py:192-208,661-668`, `scripts/devin_orch_router.py:58-75`, Antigravity 공식 `docs/browser` |
| **UnlimitedAbandon DOT 보고** | 진행/오류 신호 전달 | **평상시 턴 `0B` 추가 주입**(`agy_fleet_hook.py` + `agy_dot_relay.py`), 2시간 `O(delta)` 증분 점검 및 10종 정상 이벤트 억제(`NORMAL_SUPPRESSED`), `P0` 즉시·비P0 최대 3건 선별(`agy_dot_risk_guard.py`). 외부 무인 Push API 부재로 봉인 패킷(`DOT_PASTE_PACKET.md`, 1회용 `challengeNonce`) 스테이징 유지 | OpenAI 공식 `dots/computers-and-apps.md`, `dots/channels.md`, `scripts/agy_dot_relay.py:1187-1228`, `scripts/agy_dot_risk_guard.py:53-58,487-590` |

---

## 2. Self-Ask 교차검증 및 중립 심판 결과 (`SELFASK-TRIAD-F0546017`)

- **실행 도구**: `python -B scripts/selfask_triad.py judge ... --marker SELFASK-TRIAD-F0546017 --require-independent-sources`
- **판정 결과**: **`SELFASK_TRIAD AUTO | supported score=12 supporters=3`** (`citation_failures=[]`, 총 `79`개 `file:line` 검증 통과, 비산문 독립 구현 소스 `distinctSupportingSources=17`)
  - **긍정 (`SOL-01`, `T1`, `SUPPORT`)**: 기존 쿼터 기반 지휘(`agy_native_policy.py`), 직접 SOL CLI(`agy_codex_sol.py`), `<1.6KB` `subdealer-brief`, Playwright/내장 브라우저, `0B` 적응형 DOT 중계를 유지하면서 네이티브 Windows GUI 전용 단일 세션 락·GUI 영수증 분리만 보완할 때 중복 개발과 재작업을 최소화함.
  - **부정 (`SOL-02`, `T1`, `SUPPORT` for partial / reject 4-tier chain)**: 4단 직렬 체인은 Windows 포그라운드 입력 탈취, `app-server-control.sock` 미연결 실패, 앱 권한 팝업 블로킹, 토큰·지연시간(`350→1,400` tok, `2.2s→7.0s+`) 증가, CLI `exit=0` 위양성 위험을 유발함.
  - **반례 (`SOL-03`, `T1`, `SUPPORT` for partial + guard fix)**: ① `/chat` 검증에서 기존 `ComputerBrowserEscalator`가 Playwright 실행 전 최대 2회(`180s × 2`) CLI 재시도를 먼저 소모하던 경로, ② `devin_computer_browser_escalator.py:276-301`에서 터미널 명령 뒤 `RESULT: PASS`만 출력해도 `STAGE_1_COMPUTER_USE` `PASS`로 오인하던 위양성 경로, ③ 상시 DOT 전파 시 정상 턴 오버헤드 폭증 반례(`0B` 훅 + `NORMAL_SUPPRESSED`가 우월)를 실증함.

---

## 3. 최종 결정: **부분 채택 (`PARTIAL ADOPTION`)**

- **반려 항목**: 모든 작업을 `Antigravity → Codex CLI → Codex Desktop Computer Use → DOT` 직렬 체인으로 경유시키는 구조 및 웹/브라우저 검증의 Computer Use 대체안.
- **유지 항목**: Antigravity Carbon/Hydrogen 주 지휘 + `<30%` 관측 쿼터 인계 정책, `agy_codex_sol.py` 직접 CLI 브리지, `<1.6KB` Orchestra `subdealer-brief`, Playwright·Antigravity Browser 우선 라우팅, `agy_dot_relay.py`(`0B` 정상 턴)·`agy_dot_risk_guard.py`(`P0/P1` 선별) 체계.
- **채택(조건부 최소 보완) 항목**: 외래 리스가 전혀 없는 `scripts/devin_computer_browser_escalator.py` 및 단위 테스트 1쌍에 한해 §6 실행 권한·충돌 방지 5대 가드를 최소 하위호환 방식으로 적용.

---

## 4. 실제 변경 파일, SHA-256 해시 및 독립 검증 영수증

| 파일 | Preimage SHA-256 (`HEAD`) | Final Postimage SHA-256 (R3) | 핵심 보완 내용 |
|---|---|---|---|
| `scripts/devin_computer_browser_escalator.py` | `4f6be07d880c08379899945fb9a5d97a302266715eeeda0e54f0e9049e256714` | `2966d524b66f9b0107fdd370caf32655b36541cd8009fdfcfb1d27acc2c5d518` | ① `owned_file_lock` 기반 단일 세션 포그라운드 Computer-Use 뮤텍스(`computer_use_session_busy`, Stage 2 우회 덮어쓰기 차단), ② 동일 `task_id` 중복 실행 차단(`duplicate_task_in_flight`) 및 환경변수 상속 포함 `hop_chain` 순환/재진입·토큰 오염 차단(`circular_delegation_blocked`), ③ `continuity`(`task_id`, `owner`, `commit_sha`, `state`, `hop_chain`, `receipt_path`) 보존, ④ CLI `RESULT: PASS`(`cli_unverified_claim`, `desktop_computer_use_verified=False`)와 미해석 컴포넌트 심볼릭 링크/정션까지 차단한 실제 MCP 완료 영수증(`desktop_gui_receipt_verified`) 엄격 분리 및 `--require-gui-proof` 게이트, ⑤ 승인된 웹 체크용 `--browser-first` 직행 옵션 |
| `scripts/test_devin_computer_browser_escalator.py` | `ce25fc9855314a2d9f9e6d941c8b8a26ba3e905afdb6d6271ecc75203e4c94a8` | `bd02c1b9ec0d7c5d73cc79244566b14b690610d2dfc68d7eac78f80a66fe3aad` | 기존 16개 테스트·59개 assert **0건 수정/약화 보존** + 신규 회귀 테스트 5개(총 21개, `SOL-05` R1·R2 적발 반례 전량 포함) 추가 |

- **Common Verifier 영수증** (`var/agy-codex-cua-review-20261207/common_verifier_receipt.json`): `VERIFIED_PENDING_APPROVAL` (`testCount=62, failures=0, skipped=0`, `doc_tier_check` exit `0`, `skill_frontmatter_lint` exit `0`, `digestMatches=true`).
- **SOL-05 독립 최종 판정** (`var/agy-codex-cua-review-20261207/sol/sol05_r3.answer.md`, 스레드 `01a24f3f-7129-7972-8900-d33ab5ac2ef6`): **`Overall Verdict: PARTIAL_ACCEPT` (`LOOP_CHECKS: 9/11`, 로컬 9/9 전 항목 PASS)**.

---

## 5. 남은 미확인 사항 (`NOT_RUN` / 외부 경계)

1. **공식 ChatGPT Cloud `UnlimitedAbandon DOT` UI 실왕복 (`LIVE_CHATGPT_DOT_NOT_RUN`)**: 공개 인바운드 로컬 Push API가 없으므로 로컬 봉인 패킷(`DOT_PASTE_PACKET.md`) 생성·검증까지만 자동 수행하며 실제 웹/앱 붙여넣기 수신 ACK는 사용자 조작 경계로 남음.
2. **Antigravity 공식 클라이언트의 실시간 Gemini 잔여 쿼터 숫자 (`UNCONFIRMED`)**: 로컬 파일/훅에서 공식 UI 쿼터 수치는 직접 읽히지 않으므로 `agy_native_policy.py` 정책대로 `quota_unknown` 상태에서 현 지휘자(Carbon)를 유지하며, 공식 사용량 화면에서 `<30%` 관측 영수증이 입력될 때만 Codex Desktop 인계를 발동함.
3. **관리형 Devin 큐 신규 등록분 상태**: 단일 관리 큐의 선행 대기 부하로 본 세션 신규 읽기 전용 등록분(`28134d`, `c33666`, `567e33`, `21279b`, `5ef59e`, `1869bd`)은 대기 시간 만료 게이트(`BLOCKED`)로 전환되었으며 규칙에 따라 자동 재시도 없이 원본 실행 ID를 보존함.
