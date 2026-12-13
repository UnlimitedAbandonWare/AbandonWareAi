# Codex Desktop 성능 회복·증폭 및 오케스트레이션 조화성 개선 최종 보고서 (`codex-harmony-amp-20261213`)

- **작성일**: 2026-12-13 KST
- **작업 ID / 워커**: `codex-harmony-amp-20261213-44e80348` / `agy-codex-harmony-20261213`
- **지휘 체계**: Antigravity Desktop(총괄 지휘·통합·검증) + SOL 6.2 × 5(`gpt-6.2-sol`) + Devin Free × 6(`swe-2-1-max`, 비독점 읽기 전용 조사 및 공식 웹 리서치 1건)
- **최종 검증 판정**:
  - `scripts/common_verifier.py`: **`VERIFIED_PENDING_APPROVAL`** (`exit=0`, `testCount=87`, `failures=0`, `skipped=0`, `digestMatches=true`)
  - 독립 **SOL 6.2-5** 검증(`01a26cb1-949b-7b12-96f2-a56d93c3fd54`, R1~R6): R6 **`VERDICT: ACCEPT`** (`LOOP_CHECKS: 3/3`)

---

## 1. 결론 및 정량 Before vs After 비교

과거 판단의 결론·수치·유효조건·재검증 트리거를 SHA-256 핀 기반 단일 리더 레지스트리(`configs/decision-rationale-registry.json`, `scripts/orch/know.py`)로 복원하고, 코디네이터 고스트 클레임/스킬 드리프트/UAW 브릿지 타임아웃/훅 섀도잉/환경 프로브 오탐(`devin-sub-ticker`)을 수정한 결과, **컨텍스트 비대화·신규 서버·유료 API 없이** Codex Desktop의 기동 건전성·판단 근거 연결성·스킬/브릿지 속도가 모두 정량 개선되었습니다.

| 측정 항목 | Before (기준선) | After (최종 측정) | 개선 / 판정 근거 |
|---|---|---|---|
| `codex_turn_start_cli` preflight | `WARN` (`warnChecks: ["contextPack", "codexSession"]`) | **`OK`** (`warnChecks: []`) | `CONTEXT_PACK` `FRESH`(4/4 소스) · 세션/티커 오탐 제거 |
| 만료 `scopeLease` 수 | `1` (`dot-relay-wave3-20261206-460f2e9d`) | **`0`** | `lease_conflict_autoflow.py reclaim` 정리 완료 |
| `env_session_ensure` `devin-sub-ticker` | 유휴 종료 시 거짓 `DOWN` 플래핑 | **정상 유휴(`ticker-idle-clean`) 유지**, 동순위 리플리카 `RUNNING` 보존 | 유휴 시 `_check_idle_devin_sub` 우선 + 동일 `storageRevision` 타이 전체 검사 |
| `central_exec_coordinator` 상태 | `claims: 52` (유령 클레임 다수), `verifyPending: 2` | **`claims: 10` (생존 형제만), `verifyPending: 0`** | 네이티브 영수증 우선, `NEEDS_CONFIRM` KST 만료, `sol62-fallback` 보호 및 `_claim_preimages` 단일화 |
| `codex_skills_sync` 동기화 | `26/63` in-sync (`invalid=6`, 37개 미동기화/드리프트) | **`64/64` in-sync (`--max-file-kb 16`, `invalid=0`)**, 기본 `8KB` `58/64` | `--verify` 쓰기 차단 + `OSError` 백업 복원 가드, 테스트 계약(`MAX_FILE_KB_DEFAULT=8`) 보존 |
| 은퇴 스킬(`jev-tool-router`) | 호스트 `~/.codex/skills` 및 UAW 캐시 잔존 (`uses=825`) | **`.backups` 격리, UAW 스코어/캐시 제외(`jevPresent: false`)** | 의도적 가드레일 `gemini-subscription-review`는 유지 (`d02` 확인) |
| `uaw_dynamic_skill_bridge --refresh` | **>120,000ms 타임아웃** (`144,055ms` / `199,500ms`) | **`2,407.681ms` (약 2.41초, ~60배 단축)** | 2MiB tail + `_SKILL_TOKEN_RE` 단일 패스 + 캐시 실패 시에도 `precomputed=agg`로 1회 스캔 |
| `orch/know.py` (`bm25`, `codex`) | `WARN` (`current: false`) | **`PASS` (`current: true`)** | `CDR-01..CDR-09` SHA-256 핀(`d52ab085...`) + 17개 소스 해시 일치 |
| `SKILL.md` / Brief / Hook 예산 | 해당 없음(근거 단절) | `SKILL.md` **7,420B**(<8,192B), Brief **<=1,600B**, Hook **<=379B** | Self-Ask 7단계 통합, `observedBlocker` 꼬리(`_TAIL_EVIDENCE`) 보존 |
| `rg -n "BM25" docs/` | 과거 세션 `rg` 실패율 18.73%(59/315건, `d03`) | **`exit=0`, 59줄, `stderr=0`** | `.rgignore`에 `/docs/agent` 비디렉터리 패턴 추가 |

---

## 2. SOL 6.2 × 5 및 Devin Free × 6 배합 · 실행 내역

- **SOL 6.2-1** (`20261213-081243-exec-hb5kg5cr`, `sol01_design_intent.md`, `15/15`): BM25·Adaptive RAG·CFVM·Browser-first·Deadline·Carbon Quota·Trace Reuse·Fair-share Mode C(`CDR-01`..`CDR-08`)의 결론, 수치, 유효 조건, 재검증 트리거, 반례, `file:line` 추출.
- **SOL 6.2-2** (`sol02_cross_session.md`, `6/6`): Codex Desktop(최근 7일 24/327개 롤아웃: 명령 716회·실패 81회·절단 51회·문서 재독 60회)과 Antigravity Desktop(24/73개 패턴 파일: 선언 3,438건·DONE 3,161건·ERROR 27건) 교차 분석 및 10대 유형(`ALREADY_RESOLVED` 10건 vs `STILL_OPEN` 8건) 분류.
- **SOL 6.2-3** (`sol03_structural_quant.md`, `9/9`): `central_exec_coordinator.py`~`ecosystem_synergy_quantifier.py`의 구조적 결함 8건과 기존 단위 테스트 보존 불변량(`MAX_FILE_KB_DEFAULT=8`, `tickRuntimePid=...;alive=false`, `DELIVERY_UNKNOWN` 유지) 확정.
- **SOL 6.2-4** (`20261213-081219-exec-29k8jzc3`, `sol04_harmony_design.md`, `4/4`): `know.py` 단일 리더 + SHA-256 핀 + 엄격 1-매치 규칙 + Self-Ask 7단계 + 바이트 예산 설계.
- **SOL 6.2-5** (`01a26cb1-949b-7b12-96f2-a56d93c3fd54`, `sol05_final_verify.md` ~ `r6.md`): 독립 반례 검증 R1~R6 수행. R1~R5에서 11건의 경계 결함(빈 핀 우회, 훅 충돌 선택자 폴백, 블로커 초기 `[:220]` 잘림, 캐시 실패 시 UAW 이중 스캔, 코디네이터 `sub_pair`/짧은 접두사/`UNCONFIRMED`/부분·초과·잘못된 `postimages`/다중 플릿 `sol62-fallback` 덮어쓰기/이질 `worker` 불일치/보호 경로/`.env`·`st_nlink=2` 하드링크 우회)을 실제 재현해 제거했고, **R6에서 `VERDICT: ACCEPT`** 확정.
- **Devin Free (`swe-2-1-max`, `Free`) Wave 1 + 공식 웹 리서치**:
  - `20261213-080229-public-web-research-d93d0e` (`DONE`, `accepted=true`): OpenAI/ChatGPT 공식 문서 5건 본문 확인.
  - `d01` (`20261213-081204-d01-coord-ghost-forensics-8593e9`, `acceptanceStatus=PASS`): 코디네이터 11 클레임 및 24 verifyQueue 분류 (`pendingVerifyQueue=0` 확인).
  - `d02` (`20261213-081220-d02-skills-drift-and-retired-aud-fcce23`, `DONE`, `PASS`): 63개 저장소 스킬, 8KB 초과 8개 파일(최대 12,227B), 드리프트 원인 및 `jev-tool-router`(은퇴) vs `gemini-subscription-review`(유지 가드레일) 판별.
  - `d03` (`20261213-081230-d03-codex-rg-and-hook-friction-04a1ca`, `DONE`, `PASS`): 22세션 704개 명령(성공률 86.08%), `rg` 315회 중 59회 실패(18.73%, `os error 5` 12건), 낭비 토큰 550,511 집계.
  - `d04` (`20261213-081243-d04-handoff-rationale-gap-audit-8cc140`, `DONE`, `PASS`): 6개 핸드오프 스크립트에서 `GAP-01`..`GAP-13` 근거 유실 지점 식별.
  - `d05` (`20261213-081256-d05-quant-decision-anchors-e2775f`, `DONE`, `PASS`): 8개 핵심 문서 · 76개 라인 앵커 · `SHA-256[:12]` 검증.
  - `d06` (`20261213-081307-d06-dropin-and-journal-hygiene-b9d2f2`, `acceptanceStatus=PASS`): `post-boot.d`/`startup.d` 9개 JSON(15 선언) 및 11438/autolaunch/339 `in_progress` 저널 구조 진단.

---

## 3. §3 10대 교차 분석 문제 유형 분류 및 조치

참고 사례인 BM25(상위 10 vs 100)는 `CDR-01`로 확정되었듯 **84개 saved-rank 질의에서 Dense가 Recall@10 95.24%, MRR@10 0.8161인 반면 균등 가중 RRF는 94.05%, 0.6964(6W/29L/49T)로 하락해 기존 기본값 유지가 타당**했으나, 재검증 조건·수치가 후속 세션에 전달되지 않던 구조적 공백이 핵심 문제였습니다.

| 문제 유형 | 판정 및 대표 증거 | 조치 상태 |
|---|---|---|
| 1. 과거 최적 판단 유실 | `STILL_OPEN` -> `know.py`가 위키/MAP만 읽고 `BM25.ko.md`/캠페인 결론을 연결하지 못해 `WARN` 반환 (`d04 GAP-10`) | **FIXED**: `decision-rationale-registry.json` (`CDR-01..09`) + `know.py` 단일 리더 연결 (`PASS`) |
| 2. 설계 의도·조건 미이해 변경 | `STILL_OPEN` -> `selfask_triad.py`/`git_experience_recall.py`/`awx_auto_trigger_engine.py`에 유효조건·재검증 트리거 전달 경로 부재 (`d04 GAP-08,09,11,12`) | **FIXED**: 3개 경로 모두 조건부 `decisionRationale` 주입 + Self-Ask 7단계 프로토콜 반영 |
| 3. 지표 선정 근거 없이 수치 매몰 | `STILL_OPEN` -> `synergy_before.json`에서 Codex 성공률 84.77%(실패 15.23%) vs AGY 98.76% 격차, 근거 해시 미연결 | **FIXED**: `CDR-01..09`에 `whyMetrics`, `validConditions`, `revalidateWhen`, `counterexamples` 정형화 |
| 4. 새 컨텍스트가 유효 판단 오염 | `ALREADY_RESOLVED` + 잔여 갭 -> `codex_skills_sync` 드리프트·은퇴 `jev-tool-router` 잔존(`uses=825`) | **FIXED**: `jev-tool-router` 백업 격리 + UAW 브릿지 은퇴 목록 필터 + 64/64 동기화 |
| 5. 부분 개선이 전체 저하 유발 | `STILL_OPEN` -> `uaw_dynamic_skill_bridge`의 130분기 lookbehind 정규식+이중 스캔이 `>120s`(144~199s) 타임아웃 유발; `rg` `os error 5`(18.73%) | **FIXED**: `_SKILL_TOKEN_RE` O(N) 스캔+2MiB tail+1회 스캔으로 **2.41s** 달성; `.rgignore` `/docs/agent` 보강 |
| 6. 도구/스킬 결합 조화성 깨짐 | `STILL_OPEN` -> `project_capabilities_hook.ps1:345`가 `$route` 존재 시 `$autoTrigger` 섀도잉, `post_edit_lint.py` 타임아웃 미포착, `record_agy_stop_receipt` overflow 위험 | **FIXED**: 섀도잉 제거 + `cwd` 경계 + JSON 검증 + `TimeoutExpired`/`OSError`/클램프 보강 |
| 7. SOL 6.2 + Devin 배합/조율 문제 | `ALREADY_RESOLVED` (대부분) + `d01/d06` -> 검증 배치 18180/네이티브 경합 외 코디네이터 고스트 52->10 잔존 | **FIXED**: 네이티브 영수증·`NEEDS_CONFIRM`·`sol62-fallback`·`_claim_preimages` 정합성 수정(`verifyPending=0`) |
| 8. 기존 해결 문제 반복 조사/수정 | `STILL_OPEN` -> `devin-sub-ticker` 유휴 종료 오탐(`env_session_ensure.py`) 및 `CONTEXT_PACK` STALE 반복 | **FIXED**: 유휴 시 `_check_idle_devin_sub` 우선 + 동일 `storageRevision` 타이 전체 검사 + `CONTEXT_PACK` `FRESH` |
| 9. 과거 도입 기능의 현 환경 저하 | `STILL_OPEN` -> `MAX_FILE_KB_DEFAULT=8` 때문에 현대 `SKILL.md` 6~8개가 동기화에서 누락 (`d02`), `ecosystem_synergy_quantifier` stop hook mkdir 예외 | **FIXED**: 호스트 동기화는 `--max-file-kb 16`(64/64) 적용, 테스트용 기본 8KB 계약 유지 |
| 10. Codex↔AGY 인계 시 근거 누락 | `STILL_OPEN` -> `build_codex_subdealer_brief` `observedBlocker[:220]` 선두 절단으로 꼬리 에러/파일 유실 (`d04 GAP-04,05`) | **FIXED**: `_clip_head_tail(..., 220)` + 크기 축소 시 꼬리 보존 + `decisionRationale`(`<=1,600B`) 조건부 동봉 |

---

## 4. 실제 수정 파일 및 최적해 선정 근거

새 데몬·DB·네트워크 호출·상시 프롬프트 덤프 없이 기존 파이프라인에 최소 변경으로 통합했습니다.

- **조건부 근거 계층 (WP2)**: `configs/decision-rationale-registry.json`, `scripts/orch/know.py`, `scripts/git_experience_recall.py`, `scripts/selfask_triad.py`, `.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md` (`7,420B < 8,192B`), `scripts/agy_continuous_engine.py`, `scripts/awx_auto_trigger_engine.py`.
- **코디네이터 & 검증 신뢰성 (WP1)**: `scripts/central_exec_coordinator.py`, `scripts/test_central_coord_liveness.py`.
- **스킬·브릿지·런타임 조화 (WP3~WP4)**: `scripts/uaw_dynamic_skill_bridge.py`, `scripts/codex_skills_sync.py`, `scripts/env_session_ensure.py`, `scripts/test_env_session_ensure_eye.py`, `.codex/hooks/project_capabilities_hook.ps1`, `tools/skill_absorb/hooks/post_edit_lint.py`, `.rgignore`, `scripts/ecosystem_synergy_quantifier.py`, `scripts/test_codex_harmony_wiring.py`.

---

## 5. 독립 검증 결과 및 남은 경계/한계

- **최종 R6 `unittest` 9개 스위트**: **`114/114 PASS`** (`27.747s`, `test_central_coord_liveness`, `test_central_exec_coordinator`, `test_central_coord_generation_cas`, `test_central_coord_store_durability`, `test_codex_skills_sync`, `test_uaw_skill_bridge_codex`, `test_agy_continuous_engine`, `test_awx_synergy_amplification`, `test_codex_harmony_wiring`).
  - *주*: 별도 실행된 `test_v2_trace_and_synergy` (`task-537`)는 `17/18 PASS, 1 ERROR`였으며, 오류 1건(`test_12_agy_hook_prompt_bloat_cap_and_agy_manifest_owner`)은 형제 세션 클레임(`ce-agy-challenger-20261213`)이 소유 중인 `scripts/agy_fleet_hook.py` 영역입니다.
- **최종 R2~R6 이후 실행 스위트/린터**:
  - `scripts/test_selfask_triad.py`: **`44/44 PASS`** (`failed=0`, `task-678`)
  - `pytest` 5개 스위트(`test_env_session_ensure_eye.py`, `test_codex_turn_start_cli.py`, `test_codex_turn_start_experience.py`, `test_vibe_preflight.py`, `test_session_analysis_hook.py`): **`94 passed, 52 subtests passed, 0 failed`** (`task-678`)
  - `doc_tier_check.py`: `ERROR=0, WARN=0` · `wiki_lint.py`: `PASS pages=2 issues=0` · `skill_frontmatter_lint.py --json`: `64 files, 0 violations`
  - `common_verifier.py verify`: **`VERIFIED_PENDING_APPROVAL`** (`exit=0`, `testCount=87`, `failures=0`, `skipped=0`, `digestMatches=true`, `var/codex-harmony-20261213/after/common_verifier.json`)
  - **SOL 6.2-5 R6**: **`VERDICT: ACCEPT`** (`var/codex-harmony-20261213/sol/sol05_final_verify_r6.md`)
- **보존된 경계 / 미수정 영역**:
  - 형제 세션(`ce-agy-mutual-vision-20261213`)이 소유 중이던 `scripts/codex_turn_start_cli.py`, 형제 캠페인(`chat-harmony-perf-20261213`) 산출물, `.codex/hooks.json`, 제품 Java/Spring/프런트엔드(`main/java`, `main/resources`, `src/test`), 포트 `18180`/`18190`/`caddy.exe`, Git 저장소 상태(`.git/index.lock` 포함)는 일절 변경하지 않았습니다.
  - `d06`가 보고한 비차단 정적 위생 항목(`Ollama-11438` vs `rule-breaker` 선언상 포트 중첩, `rulecheck-autolaunch` drop-in 중복 선언, 과거 `in_progress` 저널 339건 > 256 캡)은 운영 안정성 보호를 위해 읽기 전용 진단 결과로만 기록하고 강제 삭제/수정은 보류했습니다.
