# CODEX_ESSENTIAL_MAP: 코덱스 작업자를 위한 핵심 경로 단일 홉 참조 지도 (SSOT)

> **목적:** 수십 개의 룰 파일과 KB 문서를 방황하지 않고 단 한 번의 참조로 필수 경로와 스펙을 확정한다.
> **최신 확인:** 2026-11-17 KST

API 선택, 실제 호출 경로, 파라미터, 호환성 및 공식 확인일은 [AbandonWareAi API 색인](api/API_INDEX.md)에서 필요한 항목만 연다.

---

## 1. 활성 런타임 및 소스 경계 (Active Runtime Boundary)
- **정본 소스셋:** `main/java`, `main/resources`, `src/test/java`
- **비활성/참조 전용:** `app/src/main/java_clean`, `project/src/main/java`
- **의존성 핀:** `dev.langchain4j:*` 1.0.1 고정 (`docs/kb/LANGCHAIN4J_PIN_COMPAT.md`)
- **디스플레이 사양:**
  - Meta Ray-Ban Display (MRBD): 600×600 (T0 정본)
  - Even Realities G1: 640×200 모노크롬 녹색 MicroLED (T3 다른 기기 조사, 오디오 없음, `docs/kb/EXTERNAL_SPECS_GROUNDING.md`)

## 2. 권한 및 금지 검색 경로 (Permission-Denied Safe Scoping)
- **`rg` 또는 파일 검색 시 절대 제외할 디렉터리:**
  - `docs/agent` (권한 거부 잠금)
  - `build/*` (OS별 빌드 캐시 및 루트 잠금 파일)
  - `.pytest_cache`, `var/tmp`, `_patch_artifacts`
- **안전 검색 권장:** 전역 `rg` 대신 반드시 대상 경로 한정:
  ```powershell
  rg "<검색어>" main/java docs scripts
  ```

## 3. Devin 실행 및 위임 규격 (Managed Queue Fast-Ref)
- **단일 관리형 큐:** 모든 Devin 접수·모델 실행은 `C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1` 단일 창구를 통한다. 개별 브리프는 `-Brief <PASTE_DEVIN_*.txt>` 또는 큐 마커로 접수하고, 다중 작업자는 수동 병렬 실행이 아니라 `python -B scripts/devin_fleet_orchestrate.py validate --plan <plan.json> --auto-route` → `launch --plan <plan.json> --auto-route --manifest <manifest.json>` → `status --manifest <manifest.json>` → `finalize --manifest <manifest.json> --rollup --sol-digest <digest.md>`로 관리한다 (`../agents-rules/DEMO1-ROUTING-TABLE.md` F절).
- **라이브 admission:** 동시성·자원 게이트·모델 가용량은 이 문서에 고정 숫자로 적지 않는다. 시작·재개·확장 전 [LIVE_STATE.md](../../data/agent-handoff/LIVE_STATE.md)와 dispatcher의 현재 config/state를 읽고 CPU, 여유 RAM, provider recovery/cooldown, file-disjoint ownership, 요청별 allocation(`--max-workers`/`--slots`)을 그대로 적용한다. 메모리·채널 헤더·오래된 문서의 상한 숫자는 역사 기록이다.
- **가드된 현재 Free 경로:** LIVE_STATE/dispatcher가 SWE-2.1 Max Free 프로모션을 확인하는 동안 기본 모델은 `swe-2-1-max`이며 `reasoningEffort=max`, `paidFallback=false`를 유지한다. 실행 전후에 account catalog의 `cost_tier=Free`와 run 로그/`conversation.export`의 실제 모델을 확인한다. 레거시 Free 스위치백은 `swe-2-max`/`swe-2-flash-max`뿐이고 `*-lightning`, `--cloud`, 유료 폴백은 차단한다. 401/403/429는 재시도하지 않고 보고한다.
- **exact-run 수락:** 등록된 exact run ID를 유지하고 같은 ID로 상태·결과를 회수한다. 회수는 `python -B scripts/devin_offload_cli.py batch-status --run-id <exact-run-id>`와 `collect-results --run-id <exact-run-id> --require-accepted --require-terminal`로 확인한다. 완료로 인정하는 증거는 exact-ID 검증 영수증의 `state=DONE`(또는 result `status=DONE`) + `accepted=true` + `acceptanceStatus=PASS`와 브리프별 acceptance evidence다. stdout의 `STATUS: DONE`, exit 0, 큐 등록, 또는 다른 run의 영수증만으로는 완료가 아니다 (`../agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md`).

## 4. 검증 및 린터 체크리스트
1. 규칙 예산 검증: `python -B scripts/agents_md_budget.py check`
2. 문서 티어 검증: `python -B scripts/doc_tier_check.py`
3. 위키 린트 검증: `python -B scripts/wiki_lint.py`
4. 소스 룰체크: `python -B scripts/rulecheck/run.py --worktree --files <변경파일>`
