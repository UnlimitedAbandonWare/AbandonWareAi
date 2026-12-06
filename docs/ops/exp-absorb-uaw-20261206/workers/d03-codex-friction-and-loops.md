# d03 — Codex 마찰·반복 루프와 압축 생존 분석

## 결론 (3줄)
1. 3일 friction 표본 875개에서 문서 재읽기 3,654회/10.47MB, 일반 반복 extra 403회, 출력 잘림 1,802회/약 1.0359억 추정 토큰이 확인됐다.
2. compaction 127건의 기계적 연속성은 127/127이었고 열린 task 생존 proxy는 compaction-level 96.3%, task-level 80.62%였지만 semantic survival은 측정하지 않았다.
3. 최우선 수정은 lease 호출 배치/캐시(`agent_scope_lease.py`가 repeatExtra의 67.99%), tail compaction accounting 교정, hash-invalidated 문서 재사용, 출력 예산 게이트다.

## 범위·실행·커버리지

- 분석 전용이다. 제품/스크립트 수정, Gradle, 서버 재시작, 브라우저, OAuth, live provider/paid API는 실행하지 않았다. raw prompt와 메시지 본문은 수집하지 않았고, 세션 ID·turn ID·명령어/출력 원문은 이 보고서와 summary.json에 포함하지 않았다.
- `python -B scripts/codex_efficiency_audit.py --days 3 --max-files 24 --json --pretty --out .../efficiency.json` → **exit 0**. 최신 24/874개, tail 1024KiB, clipped 8개, 4,200줄, 5,653.8ms. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/efficiency.json:4-17`, `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/efficiency.json:789-806`.
- `python -B scripts/codex_session_friction.py --days 3 --samples 0 --json-out .../friction.json --pretty` → **exit 0**. 파일명 날짜 창 875개 전체를 full-file로 읽고 1,231,051,650바이트를 스캔했다. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/friction.json:42-65`.
- 구조 전용 compaction scanner → **exit 0**. 활성 세션 증가로 880개 스냅샷을 봤지만 friction과 compaction/projection 수는 각각 127/108로 정확히 일치했다. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/compaction-structure.json:10-21`.

## 1. subsumed 문서 읽기와 반복 실패

여기서 “subsumed”는 같은 세션에서 이미 읽은 문서를 다시 읽어 재사용 메모리가 흡수할 수 있는 읽기다. 엄밀 proxy는 **성공적으로 출력을 얻은 반복 읽기**이고, 넓은 proxy는 실패·다중 대상 명령을 포함한 **target-level reread event**다. 둘을혼동하지 않는다.

| 표본 | 수치 | 해석 |
|---|---:|---|
| 최신 24개 strict proxy | repeated doc **34회**, repeated skill **0회**, 절약 가능 추정 출력 **16,719 tokens** | 성공적으로 출력을 얻은 반복 문서 읽기만 집계. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/efficiency.json:271-279` |
| 최신 24개 target-level | reread **94회**, unique target **130개**, repeat share **41.96%**, **79,144 bytes** | 명령 성공 여부와 다중 대상을 포함한 넓은 상한. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/efficiency.json:764-768` |
| 3일 전체 875개 target-level | reread **3,654회**, unique target **7,350개**, repeat share **33.21%**, **10,470,391 bytes** | 전체 창의 반복 읽기 부담. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/friction.json:393-398` |
| exact repeat-failure streak | 최신 24개에서 **0회**/extra **0회** | 같은 turn·같은 명령 지문·같은 exit code의 연속 실패만 세는 좁은 지표다. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/efficiency.json:271-279`, `scripts/codex_efficiency_audit.py:564-576` |

좁은 실패 streak이 0이어도 일반 루프는 크다. 3일 전체에서는 repeatRuns **298회**, repeatExtraCalls **403회**, interactive waits **53회**, encoding errors **727회**였다(`var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/friction.json:420-428`). 특히 `scripts\agent_scope_lease.py` 하나가 calls **1,509회**, failed **81회**, wall **6,427.1초**, repeatExtraCalls **274회**로 전체 extra의 **67.99%**였다. failure class는 other 48, lease-conflict 23, usage-error 6, shell-parse 1, secret-guard 1, timeout 2다(`var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/friction.json:430-453`). 따라서 정확한 같은 실패 반복 버그보다 **lease 조정/상태 조회 비용**이 우선 수정 대상이다.

## 2. compaction survival — 기계적 proxy와 구조적 보존

정의를 제한한다. 아래 수치는 raw prompt를 보지 않고 계산한 **mechanical/structural survival**다. 사용자 정정, 금지 조건, citation, 출처가 semantic하게 살았는지는 증명하지 않는다.

- compaction **127건**, 영향 세션 **74/880개(8.41%)**, ContextCompaction projection **108건**. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/compaction-structure.json:18-25`.
- 열린 task가 있던 compaction **108건** 중 **104건(96.3%)**에서 적어도 하나의 열린 task가 이후 완료됐다. task-level로는 129개 중 **104개(80.62%)**가 완료됐다. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/compaction-structure.json:26-31`.
- 모든 127건에서 post-compaction command 또는 task completion이 관측됐다. post-compaction command **11,610회** 중 failed **1,743회**, success rate **84.99%**였다. 이는 전체 3일 command success rate **84.36%**와 비슷한 수준이다. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/compaction-structure.json:32-40`, `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/friction.json:404-415`.
- retained context 구조는 127/127에 존재했다. user messages incomplete는 **2/127(1.57%)**, assistant messages incomplete는 **84/127(66.14%)**였다. retained user median **1개**, assistant median **8개**, compacted line median **323,503 bytes**, max **1,053,741 bytes**였다. 이 불완전 플래그는 의도된 요약일 수도 있고 정보 손실일 수도 있으므로 semantic 판정은 보류한다. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/compaction-structure.json:42-65`.

검증 보강: newest-24 subset에서 byte-regex CommandExecution 검출과 실제 JSON parsing이 **1,047/1,047 commands**, **128/128 failures**로 정확히 일치했다(regexNotJson=0, jsonNotRegex=0). 따라서 구조 scanner의 command proxy는 이 표본에서 형식 오탐이 없었다.

## 3. multi-turn context pollution signatures

| 신호 | 3일 전체 수치 | 해석 |
|---|---:|---|
| 출력 잘림 | **1,802 events**, 추정 **103,594,536 tokens**, median 9,384, p90 28,168, max 54,075,127 | 총 session token의 **2.33%**. max는 extreme outlier로 따로 본다. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/friction.json:83-89` |
| polling/wait | poll **3,123회**, wait **2,752회**, session당 poll **3.569회** | 반복 상태 확인이 장기 세션 컨텍스트를 오염시킬 수 있는 신호. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/friction.json:399-403` |
| delegation coordination | action **397회**, coordination **1,210회**, coordination/action **3.05배** | 실제 위임보다 상태 조정이 3배. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/friction.json:373-386` |
| task integrity | duplicate starts/completes **0/0**, unpaired completions **6건** | 중복 시작보다 pairing 누락이 적은 편. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/friction.json:404-415` |
| compaction 구조 비대칭 | assistant incomplete **84/127**, user incomplete **2/127** | 장기 대화 후반의 assistant-side 압축 손실 가능성을 보는 구조 신호. semantic 판정은 아니다. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/compaction-structure.json:42-52` |
| 문서 재읽기 | **3,654 events**, **10.47MB** | 반복 근거 읽기가 누적 컨텍스트를 소모하는 신호. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/friction.json:393-398` |

## 4. 측정 결함도 이번 분석의 핵심 발견이다

1. **tail compaction undercount.** 같은 최신-24 efficiency artifact에서 `totals.compactions=0`인데 `desktopProjection.compactionRecords=1`이다. tail window가 1MiB보다 큰 compacted JSONL record 중간에서 시작하면서 partial first line을 버리기 때문이다. ContextCompaction projection record는 작아서 남는다. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/efficiency.json:19-32`, `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/efficiency.json:643-665`, `scripts/codex_efficiency_audit.py:230-241`, `scripts/codex_session_friction.py:1399-1402`, `scripts/codex_session_friction.py:1595-1635`.
2. **normal friction full mode는 파일 수 상한이 없다.** `--max-files`는 `--tool-summary`에서만 검증되고 normal mode는 파일명 날짜 창 전체를 full-file로 읽는다. 이번에는 875개/1.231GB였다. 근거: `scripts/codex_session_friction.py:1962-1984`, `scripts/codex_session_friction.py:2022-2031`.
3. **`--samples 0`의 표본 억제가 일관되지 않다.** interactiveSamples/longRuns는 hard-coded list를 사용한다. 이번 산출에서는 secret_samples 0이었고 failureSamples 텍스트 79개가 모두 `(no output)`였지만, 계약상 samples=0이면 모든 sample bucket이 0이어야 한다. 근거: `scripts/codex_session_friction.py:1018-1031`, `scripts/codex_session_friction.py:1069-1072`, `scripts/codex_session_friction.py:2073-2084`.

## 5. 재사용 경험 vs 격리

**재사용 가능**

- friction/efficiency 측정은 항상 window, eligible/selected/read, clipped/tail, invalid record, errors를 먼저 고정한다. 이번 efficiency는 최신 24/874, clipped 8개다.
- exact same-failure streak과 general repeat loop을 분리한다. 전자는 correctness bug, 후자는 coordination/cache 설계 신호다.
- compaction survival은 raw prompt 없이 structural receipt로 측정하되 “mechanical continuity”라고 명시한다.
- loop 우선순위는 repeatExtra share·failure·wall time을 함께 본다. 이번 1순위는 lease coordination이다.

**격리/폐기**

- 모든 문서 재읽기를 순수 낭비로 보는 가정. freshness/preimage 확인 의도가 있을 수 있다.
- post-compaction continuation이 semantic constraint survival이라는 가정. 현재 증거로는 증명할 수 없다.
- tail-mode `totals.compactions`가 완전한 compaction count라는 가정. 같은 artifact 안에서 반례가 있다.
- exact streak 0을 “루프 없음”으로 해석하는 가정. lease repeatExtra 274회가 반례다.
- friction 분석에 raw prompt capture가 필요하다는 가정. 구조 수치만으로도 우선순위와 측정 결함을 확인할 수 있었다.

## 6. actionable patch/design findings

1. **P0 compaction accounting union/boundary-aware scan.** `topLevelCompacted`, `contextCompactionProjection`, `clippedBoundarySuspect`, `effectiveCompactionCount`를 분리해 출력한다. giant compacted line이 tail 경계를가로지르는 synthetic fixture로 전수/꼬리 스캔 동등성 또는 명시적 unmeasurable을 검증한다.
2. **P0 lease coordination batch/memoization.** turn 내 path+owner+preimage snapshot과 batch who/refresh를 두고 lease state/version 변경 시에만 무효화한다. foreign lease fence와 conflict refusal는 유지한다. 성공 신호는 `agent_scope_lease.py` repeatExtra 감소 + lease correctness test green이다.
3. **P1 hash-invalidated 문서 재사용.** 문서 digest·첫 읽기 bytes·bounded fact summary를 session/task 범위에 저장하고 mtime/hash 변경 또는 preimage freshness 검증이 필요할 때만 다시 읽는다. 의도적 freshness check를 숨기지 않는다.
4. **P1 출력 예산 게이트.** JSON/log는 파일 출력 + bounded peek를 기본으로 하고 첫 truncation 후 같은 broad read를 반복하지 않는다. before/after audit에서 truncated events/tokenSum per command 감소를 본다.
5. **P1 redacted compaction survival receipt.** 활성 제약·사용자 정정·금지 조건·citation·open task의 type/count/hash를 compaction 전후에 저장해 raw text 없이 semantic retention/loss class를 판정한다. mechanical continuity와 분리해 보고한다.
6. **P2 normal friction hard bound.** normal mode에 max-files/tail-kib를 추가하거나 efficiency single-pass collector로 통합한다. selected/eligible/omitted coverage를 schema에 강제한다.
7. **P2 samples=0 계약 통일.** `record_command_exec`와 MCP sample 수집까지 sample budget을 전달해 aggregate-only mode에서 모든 sample bucket 0을 보장한다.

전체 상세 수치·8단계 reusable record·quarantine·anchor 목록은 `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/summary.json`에 있다.

## 7. 검증과 NOT_RUN

- `python -B -m json.tool .../summary.json` → **exit 0**.
- `python -B .../validate_summary.py` → **exit 0**, `PASS`, numeric checks **7/7**, unique file:line refs **41**, bad refs **0**, bad snippets **0**. 근거: `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/validation.json:2`, `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/validation.json:49-50`, `var/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops/validation.json:342`.
- CommandExecution byte-regex validation → **exit 0**, regex/JSON **1047/1047**, failed **128/128**, mismatch **0**.
- Gradle/compile/JUnit: **NOT_RUN** — 분석/증거 모드이며 제품 변경이 없다.
- server restart/18180/browser/OAuth/live provider/paid API: **NOT_RUN** — brief 금지 및 작업 불필요.
- semantic inspection of compacted prompt content: **NOT_RUN** — raw prompt capture 금지. 구조적/count metadata만 사용했다.
- product/scripts edits outside allowed worker artifacts: **NOT_RUN** — strict write boundary.
