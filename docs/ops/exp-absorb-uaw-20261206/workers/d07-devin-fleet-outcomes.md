# d07 — devin-fleet outcomes 감사

## 결론(3줄)
1. 중앙 verified chain은 작동한다: production exact PASS 75건은 artifact hash·valid result.json·DONE·acceptance all-PASS가 모두 일치했지만, DONE 주장 650건 중 575건(88.5%)은 exact trace가 없다.
2. hard false-DONE은 11건(acceptance FAIL 9 + strict JSON invalid 2)이고, 410건은 local result만 있는 legacy-unverified, 84건은 SOL fallback 독립 PASS가 있지만 central-unindexed다.
3. `rate_limit_no_replay` + SOL fallback은 실제 복구를 만들지만 run_id/resultDir 단절로 central index 연결이 0건이다. worker-local disjoint scope는 재사용하고, overlap·fixture/check index 오염·NUL verdict는 격리한다.

## 범위·방법
- 스냅샷: `2026-12-06T12:35:09Z`. 입력은 `data/agent-handoff/devin-fleet/*.fleet-progress.json`과 `var/central-coord/verified_trace_index.jsonl`이다. 라이브 manifest는 이후 변할 수 있으므로 수치는 이 시점 기준이다.
- 생성 명령: `python -B var/exp-absorb-uaw-20261206/workers/d07-devin-fleet-outcomes/generate_summary.py` -> exit 0. JSON 검증: `python -B -m json.tool var/exp-absorb-uaw-20261206/workers/d07-devin-fleet-outcomes/summary.json` -> exit 0.
- 기계 판독 SSOT: `var/exp-absorb-uaw-20261206/workers/d07-devin-fleet-outcomes/summary.json` (`anchorValidation.allVerified=true`, anchor 29개).

## 인벤토리와 핵심 수치
| 지표 | 관측값 |
|---|---:|
| fleet manifest / job rows / unique nonblank run_id | 101 / 1646 / 986 |
| blank-or-missing run_id rows | 660 |
| verified_trace_index rows / malformed lines | 90 / 0 |
| DONE claims / PASS claims | 650 / 630 |
| exact runId+resultSha256 verified rows | 75 |
| DONE without exact trace / PASS without exact trace | 575 / 555 |
| exact rows 중 artifact hash all-match / mismatch / missing | 75 / 0 / 0 |
| exact rows 중 valid result.json / status DONE / acceptance all-PASS | 75 / 75 / 75 |
| verified index unmatched rows | 15 (전부 fixture/check) |

## verified PASS vs false-DONE/unverified 분해
DONE 650건의 상호배타 분해는 다음과 같다.

| 분류 | 건수 | 판정 |
|---|---:|---|
| central exact verified | 75 | 재사용 가능한 verified PASS |
| local valid DONE, central unverified | 410 | legacy-unverified로 격리 |
| SOL fallback complete local verify, central unindexed | 84 | locally-verified-unindexed |
| no resultDir + no fallback evidence | 47 | evidence missing |
| SOL fallback missing artifactDir | 15 | evidence missing |
| SOL fallback inconsistent/partial | 8 | 수동 재검증 필요 |
| hard false-DONE: acceptance not all PASS | 9 | false-DONE |
| hard false-DONE: strict JSON invalid | 2 | false-DONE |

- verified PASS 예: 현재 캠페인 d01은 `stage: PASS`(`data/agent-handoff/devin-fleet/agy-exp-uaw-20261206.fleet-progress.json:14`)과 `acceptanceStatus: PASS`(같은 파일 `:56`)를 가지고, 중앙 index line에 runId·resultSha256·resultArtifactsSha256가 함께 있다(`var/central-coord/verified_trace_index.jsonl:61`).
- legacy-unverified 예: d03은 `stage: PASS`와 `state: DONE`(`data/agent-handoff/devin-fleet/agy-003544f2bba3936fa321dfc0.fleet-progress.json:56,87`)이고 로컬 result acceptance는 PASS(`data/agent-handoff/devin-sub/20261201-160945-build-architecture-and-flow-md-g-fcab7b/result.json:19`)지만 exact central row가 없다. 이것은 false가 아니라 미검증 legacy다.
- hard false-DONE 예: d11은 `stage: FAIL`인데 `state: DONE`, `verdict: DONE`, `acceptanceStatus: FAIL`이다(`data/agent-handoff/devin-fleet/agy-3c22a59822cdbc1fbd4767d2.fleet-progress.json:159,172,177,178`). result.json도 acceptance FAIL을 가진다(`data/agent-handoff/devin-sub/20261204-233012-read-only-audit-scn-04-web-searc-830962/result.json:24,29`).
- strict JSON invalid 2건은 모두 UTF-8 BOM으로 시작했다. 로컬 byte 검사 명령 -> exit 0; `data/agent-handoff/devin-sub/20261201-160154-audit-chatapicontroller-querytyp-569bde/result.json`과 `data/agent-handoff/devin-sub/20261129-141704-uaw-auth-constraints-02ce10/result.json`의 first8은 모두 `efbbbf...`였다.

## 429/timeout recovery swap
- `retryHistory` 82 rows 중 구조화된 `RATE_LIMIT` 55회, 모두 `rate_limit_no_replay`였다. 예: `data/agent-handoff/devin-fleet/agy-0df0cf6af84f25751f8e595f.fleet-progress.json:56`. 이는 401/403/429 무재시도 규칙에 맞는 재사용 패턴이다.
- `failureClass=RATE_LIMIT` 58 rows: SOL fallback 진입 32 rows 중 PASS/DONE 10, FAIL 13, SOL_DELIVERY_HOLD 9였다. fallback 미진입 row는 ACCESS_HOLD 19와 ACTIVE/PENDING/NEEDS_CONFIRM 7에 남아 있다.
- `LOCAL_WAIT_TIMEOUT` 11 rows는 모두 SOL fallback으로 넘겨졌지만 PASS/DONE은 2뿐이고 9는 SOL_DELIVERY_HOLD/DELIVERY_UNKNOWN이다. 예: `data/agent-handoff/devin-fleet/agy-2137ed5bc77022173a66babf.fleet-progress.json:586,589,593,601-605`.
- `SESSION_INTERRUPTED` 9 rows는 PASS/DONE 3, REVIEW/NEEDS_CONFIRM+PID_GONE 5, SOL_DELIVERY_HOLD 1이다.
- replacement swap의 좋은 형태는 `replacedRunId -> newRunId`를 명시한다(`data/agent-handoff/devin-fleet/agy-ae9580cee4e2733ffd50a809.fleet-progress.json:206-210`). 그러나 이 row도 central exact trace는 아니다.

## SOL fallback provenance 단절
- SOL fallback row는 215건이며 stage PASS 107, FAIL 61, SOL_DELIVERY_HOLD 47이다. independent verifier `ok=true`는 106건, `ok=false`는 89건인데도 central exact trace는 0건이다.
- `run_id` blank는 154건이다. blank-run PASS 82건은 모두 SOL fallback이고 independent verify true였다.
- 대표적으로 d07은 `stage: PASS`, `run_id: null`, `state: DONE`, `verdict: PASS`이고 `artifactDir`만 있다(`data/agent-handoff/devin-fleet/agy-0b7e5e3a792e87ef81935fd8.fleet-progress.json:328-347`). 독립 검증은 PASS다(같은 파일 `:351-357`; `data/agent-handoff/devin-fleet/sol62-fallback/agy-0b7e5e3a792e87ef81935fd8/fc-6068cdcdb1e6d12d-d07-query-risk-false-positive/result.json:6`; `data/agent-handoff/devin-fleet/sol62-fallback/agy-0b7e5e3a792e87ef81935fd8/fc-6068cdcdb1e6d12d-d07-query-risk-false-positive/verify-sol2.json:5`).
- 따라서 이 84건은 “검증 없음”이 아니라 “로컬 독립 검증은 있으나 중앙 provenance 미등록”으로 분리해야 한다.

## file-disjoint execution pattern
- 재사용 패턴: 현재 exp plan은 20 tasks이고 cross-worker overlap은 0이다(`data/agent-handoff/devin-fleet/agy-exp-uaw-20261206.plan.json:27`). verified index의 production fleet별 allowedPaths overlap도 모두 0이다.
- 전체 101개 manifest 중 100개는 cross-worker overlap 0이다. 유일한 예외 `agy-60d9fafcff8dde3b0cd7bde4.fleet-progress.json`은 7 overlap pair를 가진다. 같은 fleet 안에서 d10/d13/d15가 같은 두 JS 파일을 공유한다(`data/agent-handoff/devin-fleet/agy-60d9fafcff8dde3b0cd7bde4.fleet-progress.json:43-44,368-369,432-433`).
- fleet 경계를 넘는 exact-path reuse는 249 paths다. stage/state상 active-looking row만 좁혀도 exact-path overlap pair는 9개다. 예를 들어 두 manifest가 같은 `ExaWebSearchService.java`를 edit scope로 갖는다(`data/agent-handoff/devin-fleet/agy-1ae9fae3dcd3d567846d8022.fleet-progress.json:344,349`; `data/agent-handoff/devin-fleet/agy-6c85787851c2431d36344bad.fleet-progress.json:230,234`).
- 단, 그 예들은 `started: false`를 동반한다(`data/agent-handoff/devin-fleet/agy-1ae9fae3dcd3d567846d8022.fleet-progress.json:351`, `data/agent-handoff/devin-fleet/agy-6c85787851c2431d36344bad.fleet-progress.json:236`). 따라서 live 동시 실행 증거가 아니라 replay/admission 위험으로만 해석한다.

## reusable experience vs quarantine
### 재사용
1. exact runId+resultSha256 + artifact hash 현재성 검증 + acceptance all-PASS 조합.
2. worker별 md+var artifact scope의 file-disjoint 병렬 분석.
3. 401/403/429 재시도 금지, `rate_limit_no_replay` 구조화 후 명시적 replacement/fallback.

### 격리
1. central exact trace 없는 410개 legacy DONE: verified PASS로 승격 금지.
2. hard false-DONE 11건: finalizer/state-machine 결함으로 분리.
3. SOL fallback locally-verified-unindexed 84건 및 partial/missing artifact 23건: provenance 보수 전까지 central PASS 아님.
4. production index 안 fixture/check 15건과 fleetId 표기 불일치(base 32, suffix 43).
5. NUL verdict 1건(`data/agent-handoff/devin-fleet/agy-e310ed718d46b6eb64c47555.fleet-progress.json:158`)과 path overlap admission 위험.

## actionable patch/design findings
1. **F1 finalizer invariant(P0)**: `acceptanceStatus=FAIL` 또는 result acceptance any FAIL이면 state/verdict DONE을 쓰지 못하게 막고, 기존 row는 hard false-DONE으로 재분류한다. NUL/control-char verdict는 schema validation에서 reject한다.
2. **F2 SOL recovery provenance(P0)**: `originalRunId`를 보존하고 `recoveryRunId`를 합성하며, `resultDir=fallback artifactDir`, result/verify artifact hashes, `recoveryOf` 링크를 verified index에 기록한다. `run_id=null`로 지우지 않는다.
3. **F3 verified index hygiene(P1)**: fleetId를 canonical basename으로 normalize하고 fixture/check row는 test index나 namespace로 분리한다.
4. **F4 global disjoint admission(P1)**: 같은 fleet 내부뿐 아니라 live lease를 가진 다른 fleet까지 allowed_paths overlap을 검사한다. stage ACTIVE만 믿지 말고 started/pid/lease heartbeat를 함께 본다.
5. **F5 timeout 종결 설계(P1)**: LOCAL_WAIT_TIMEOUT watchdog이 ownership을 확인해 반환이 없으면 terminal failure 또는 bounded replacement로 종결하고, DELIVERY_UNKNOWN 영구 보류를 금지한다. raw “429/timeout” 문자열이 아니라 structured failureClass를 근거로 사용한다.

## NOT_RUN
- Gradle/build/test 실행, server/port restart, live `/chat` 또는 18180 검증: **NOT_RUN**(analysis/evidence mode).
- live paid provider/API call: **NOT_RUN**.
- product/source edit, git write, `.env/.secrets/auth.json` read: **NOT_RUN**(금지·범위 밖).
