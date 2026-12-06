# Campaign Brief: AbandonWareAi 메인 홈페이지(/chat) 통합 및 데스크탑·CLI 에이전트 지휘 체계 고도화

- **Campaign ID**: `agy-home-hub-synergy-20261206`
- **Base Commit**: `d325a1e2d00e7c45226ed7c455a543ad4feda6a7` (`codex/owned-runtime-browser-restart`)
- **Primary Surface**: `https://abandonwareai.kro.kr/chat` (`127.0.0.1:18180/chat`)
- **Command Topology**: Antigravity Main Orchestrator + SOL 6.2 Thinking × 5 (`sol-1..sol-4` ultra analysis/design + `sol-5` independent adversarial verifier) + Devin `swe-2-1-max` Free × 20 (`wave-1.plan.json`)

## 1. Confirmed Baseline Evidence
- **Session Telemetry**:
  - `var/home-hub-synergy-20261206/baseline/codex_friction.json` (24 newest rollout files, 529 commands, 81 failed = 15.34%; `rg` 47/176 failed, `powershell` 10/80 failed, `encodingErrors=23`)
  - `var/home-hub-synergy-20261206/baseline/agy_patterns.json` (24 transcripts, 4,478 observed tool calls, 98.98% decided success, `repeated_identical_calls: read_file=36, run_command=15`, `registeredRecentShare=0.4679`)
  - `var/home-hub-synergy-20261206/baseline/codex_efficiency.json` (`agentsMdReads=30`, `skillMdReads=40`, `truncatedOutputTokens=573651`)
- **Structural Patch-Success Blockers Confirmed**:
  1. `AUTO_TRIGGER` CLI drift: `scripts/subagent_router.py` rejects `--status` (`error: unrecognized arguments: --status`).
  2. Stale Scope Advisories & Leases: 30 unclosed `in_progress` work journals (dating back to 2026-10-26) trigger false overlap advisories (and hard blocks under `--strict`) in `scripts/agent_scope_lease.py`; 1 expired lease (`telegram-rb-isolated-integration-61f62233.lock`, expired >41h); stale `CONTEXT_PACK` warning on every turn start.
  3. Product False-Rejection Bug (`QueryRiskClassifier.java`): raw `text.contains(...)` on `"약"`, `"암"`, `"진단"`, `"옵션"`, `"선물"` misclassifies ordinary queries (`"요약해줘"`, `"암호화 설정 옵션"`, `"운영 진단"`, `"생일 선물"`) as `RiskBand.HIGH`, triggering strict multi-source rejection on `/chat`.
  4. Isolation-to-Main Promotion Gap: patches verified only in isolated JUnit/JAR runs without completing `18180` promotion leave live `/chat` unchanged.
- **Confirmed Existing Device Surfaces on `18180`**:
  - **MRBD & Fold6**: `/assets/display/index.html` (AWX Lens Fold6 수음·제어·안경 연결 주소·G2 QR), `/assets/display/companion.html` (Fold6 휴대폰 페어링·수음), `/assets/display/meta/index.html` (600×600 안경 수신 HUD·루나 텔레프롬프터), `/conversate/index.html` (대화 보조), `/demo/nova` (Nova 게스트 600×600 체험). (`C:\AbandonWare\display-test-01` = 독립 정적 광학 기준선 보존)
  - **Even Realities G2**: `/assets/g2-connect/index.html` (Even AI Add Agent `/api/chat/sync`·`awxe_` 토큰 발급·연결 테스트·답변 길이 설정·공개 QR), `/assets/g2-hub/index.html?hangul=bitmap` (무로그인 G2 질문 웹앱·SDK 상태), `/assets/g2-display/index.html?mode=browser` (양안 576×288 모노 그린 가상 렌즈 테스트·대화 기록), `/assets/g2-agent/index.html` (브라우저 로컬 초안 저장 화면).
