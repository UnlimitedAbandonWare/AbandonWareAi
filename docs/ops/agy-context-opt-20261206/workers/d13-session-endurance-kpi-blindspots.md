# d13 — 세션 내구성 KPI 사각지대 감사

## 결론 (3줄)

1. `180/234`는 “확정된 demo-1 미등록 수”가 아니라 **등록 마커 게이트를 통과하지 못한 analyzer 상한**에 가깝다. 캠페인 원값은 `56/234` `.mark` 보유이므로 무마커는 `178/234`이고, `180/234`는 여기에 transcript/mtime 적격성 손실까지 포함된 별도 분모로 읽어야 한다.
2. 현재 `agy_desktop_session_patterns.py`는 캠페인 패치 이후 `enduranceKpis`를 출력하지만, **tail 상대 line-third + 세션 pooled 합산 + raw JSONL 바이트 분모 + 좁은 훅 regex** 때문에 요구한 Early-vs-Late degradation KPI를 유효하게 측정하지 못한다.
3. 본 작업의 read-only 프로토타입은 등록 여부와 무관하게 11개 검증 세션을 계산해 `summary.json`을 만들었다. exact repeat-read 세션평균은 `1.5698% -> 5.5482%`(`+3.978pp`), hook byte-share는 평균 `+7.658pp`였다.

## 범위와 재사용 사실

- 캠페인 기준 사실은 재계산하지 않았다: `431`개 세션, `56/234` `.mark`, 장기 세션 repeat/error 증가는 `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:12-18`을 인용한다.
- SOL-02는 `180/234` 누락과 별도 KPI 필요성을 지적했고, 등록 훅의 metadata/transcript 요구와 64KiB reconcile 한계를 이미 요약했다: `docs/ops/agy-context-opt-20261206/sol/sol-02-empirical-forensics.md:5`, `:16-18`.
- 현재 최종 보고서는 `agy_desktop_session_patterns.py`에 `checkpointCompactions`, `systemMessageByteShare`, `hookContradictionCount`, `repeatDriftRatio`, `errorDriftRatio`가 추가됐다고 기록한다: `docs/ops/agy-context-opt-20261206/REPORT.md:73`. 따라서 “전혀 측정하지 않는다”가 아니라 **유효한 세션 단위 KPI로 측정하지 못한다**가 정확한 판정이다.
- 전체 640개 brain 재스캔, Gradle, 서버 재시작, live/paid provider 호출, `.env`/secret/account 파일 읽기는 하지 않았다.

## 1. 왜 180/234가 analyzer에 “미등록”으로 보였는가

### 1.1 등록 게이트 자체가 필터다

1. 스크립트는 첫 줄부터 “locally registered” transcript만 세는 도구다: `scripts/agy_desktop_session_patterns.py:1`. CLI 설명도 같다: `scripts/agy_desktop_session_patterns.py:521`.
2. 기본 등록 위치는 `~/grokbot-tools/toolkit-targeter/state/agy-desktop-workspaces`이고, 읽는 transcript는 `transcript_full.jsonl`이 아니라 compact `transcript.jsonl`이다: `scripts/agy_desktop_session_patterns.py:23-25`.
3. `registrations()`는 UUID 형태의 marker 정규파일만 yield한다. `.turn` ticket은 `turnTicketFiles`만 증가시키고 등록 대상에서 제외한다: `scripts/agy_desktop_session_patterns.py:89-111`.
4. `eligible_files()`는 오직 `registrations()`에서 나온 conversation만 transcript 존재와 mtime cutoff를 검사한다: `scripts/agy_desktop_session_patterns.py:160-173`. 따라서 marker가 없는 brain transcript는 내용이 demo-1이라도 파이프라인에 진입하지 못한다.
5. `brain_coverage()`는 brain의 모든 UUID transcript를 세지만 demo-1 귀속 여부는 검사하지 않는다: `scripts/agy_desktop_session_patterns.py:133-157`. 그래서 `registeredRecentShare`의 분자/분모는 서로 다른 모집단이다.
6. 출력의 `unregisteredRecentTranscriptsUpperBound`는 단순히 `brainRecentTranscripts - eligible`이고, `projectRelevantUnregistered`는 코드에 `unknown-not-inspected`로 고정돼 있다: `scripts/agy_desktop_session_patterns.py:423-427`. 테스트도 이 unknown 계약을 그대로 고정한다: `scripts/test_agy_desktop_session_patterns.py:150-160`.
7. 등록된 세션 안에서도 `heapq.nlargest(max_files, ...)`로 최신 일부만 선택한다: `scripts/agy_desktop_session_patterns.py:405-408`. 기본 `max_files`는 24다: `scripts/agy_desktop_session_patterns.py:529-534`.

### 1.2 marker가 처음부터 생성되지 않는 구조적 경로

1. 생성기 `register_demo1_conversation_mark()`는 strict UUID가 아니면 `non-uuid-skipped`, workspace 배열이 없으면 `no-workspace`, 정확한 demo-1 root resolve가 아니면 `foreign-workspace`, compact transcript가 아직 검증되지 않으면 `transcript-unverified`를 반환한다: `scripts/agy_fleet_hook.py:95-120`.
2. Devin worker origin은 명시적으로 `worker-skipped`다: `scripts/agy_fleet_hook.py:103-104`.
3. 그런데 호출부는 반환값을 검사하거나 dead-letter queue에 남기지 않는다. Pre-hook 경로는 `register_demo1_conversation_mark(root, event)`를 호출하고 바로 intake를 계속하며: `scripts/agy_fleet_hook.py:319-326`, Stop/SessionStart CLI도 반환 사유를 무시하고 `{}` 또는 배너를 출력한다: `scripts/agy_fleet_hook.py:448-478`.
4. 따라서 hook event가 없거나, `workspacePaths` 메타데이터가 비어 있거나, root가 정확히 일치하지 않거나, session start 시점에 compact transcript가 아직 없거나, stop/crash로 등록 이벤트가 유실되면 **재시도 없이 marker가 없는 상태로 남는다**. 180건 각각의 사유 분포는 현재 로그만으로는 `확인 필요`다.
5. 과거 검증된 d10는 `<uuid>`와 `<uuid>.mark`의 이중 marker namespace가 존재함을 지적했다: `docs/ops/agy5-parallel-20261206/workers/d10-hook-overhead-multi-session.md:24-25`, 통합 권고는 `:60`. 이중 체계는 등록 관측을 더 분절시킨다.

### 1.3 `178`과 `180`의 차이

- 캠페인 문장은 `56/234`가 `.mark`를 가졌다고 말한다: `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:15`. 그대로면 무마커는 `178/234`다.
- SOL-02의 `180/234`는 analyzer에서 누락된 수로 기록됐다: `docs/ops/agy-context-opt-20261206/sol/sol-02-empirical-forensics.md:5`. 이 값은 raw marker 보유가 아니라 transcript 접근+mtime까지 통과한 `eligible` 기준으로 해석해야 일관된다.
- 즉 `178`은 “marker 없음”, `180`은 “analyzer 가시성 없음”에 가깝다. 두 수치의 2건 차이를 현재 시점에 역산하는 것은 불가능하다. 선택적 `--reconcile-demo1-marks`가 이미 `.mark`를 생성했을 수 있고, 이 모드는 첫 64KiB에 repo 경로 문자열이 있는 transcript에만 marker를 쓰기 때문이다: `scripts/agy_desktop_session_patterns.py:501-510`, CLI 연결은 `:536-548`.
- 결론적으로 이 스크립트는 `180/234`가 **모두 demo-1**임을 증명하지 못한다. brain 전체 recent를 분모로 쓰고 project 귀속을 검사하지 않으므로, 정확한 표현은 “demo-1로 확인되지 않은 recent transcript를 포함한 analyzer upper bound”다.

## 2. Early-vs-Late degradation가 유효하게 측정되지 않는 이유

| KPI | 현재 코드 | 사각지대 |
| --- | --- | --- |
| CHECKPOINT | `# Resuming from a compaction`인 SYSTEM CHECKPOINT만 센다: `scripts/agy_desktop_session_patterns.py:266-267`; aggregate 출력은 `:448` | 세션별 count/hour, 압축 전후 10턴, 복구 성공 여부가 없다. pooled count만 있어 어떤 세션이 악화했는지 알 수 없다. |
| hook bloat % | SYSTEM_MESSAGE 줄 수와 raw line bytes를 세고: `:268-272`, `system_message_bytes / bytes_read`를 출력한다: `:449-452` | 분모 `bytes_read`는 JSON 구조·token metadata·tool output을 포함한 JSONL 바이트다. 메시지 본문 바이트 비중이 아니며, segment에 `sys_bytes`/`total_bytes`를 모으지만 Early/Late 비율로 출력하지 않는다: `:368-369`, `:438-460`. |
| repeat reads | exact args digest가 이미 본 signature면 repeat로 센다: `:219-226`; Early/Late rate를 계산한다: `:432-456` | `seen`은 읽은 tail 안에서만 초기화된다: `:354-356`. 기본 tail은 512KiB라 긴 세션 초반과 원래 orchestrator 지시가 잘릴 수 있다: `:529-534`. “초반 1/3”은 세션의 초반이 아니라 **tail 안의 line-order 초반 1/3**이다: `:356-365`. |
| instruction contradictions | `yield to Codex`/`handoff_only=true` regex와 orchestrator intent regex를 사용한다: `:59-62`, `:273-283` | tail에서 원 지시가 잘리면 `orchestrator_intent`가 false라 contradiction이 0으로 떨어질 수 있다. owner/authority/scope의 최신 revision과 비교하지 않고 두 리터럴만 본다. |
| error drift | record status ERROR를 segment에 세고: `:291-294`, planner turns로 나눈다: `:436-437` | SOL-02 KPI는 `ERROR/(DONE+ERROR)`와 귀속률이다: `docs/ops/agy-context-opt-20261206/sol/sol-02-empirical-forensics.md:26`. positional tool outcome은 전역으로만 세고 segment에 귀속하지 않는다: `scripts/agy_desktop_session_patterns.py:230-244`. |
| 세션 단위 paired drift | 각 transcript row를 `merge_counts`로 하나의 pooled counts에 합산한다: `:409-414` | 11개/16개 세션의 중앙값·분포·paired delta가 사라지고 대형 세션이 지배한다. 캠페인의 개별 사례(`ecd4d7bf`, `0eba3ae0` 등)는 이 aggregate에서 재식별되지 않는다. |
| 시간 기반 Early/Late | transcript `created_at`을 사용하지 않고 tail row 순서를 3등분한다: `:356-365` | idle gap과 실제 활동 시간이 섞이고, tail 절단 시 “세션 초반”이 아니라 “관측 tail 초반”이 된다. `tailCutBiasPresent`는 bool만 출력한다: `:443`. |

추가로 현재 테스트 파일은 총 160줄이며 coverage/positional contract만 고정하고 `enduranceKpis`나 segment drift를 검사하지 않는다. 마지막 테스트는 metadata coverage다: `scripts/test_agy_desktop_session_patterns.py:134-160`. 즉 새 KPI 출력은 회귀 테스트 없이 추가됐다.

## 3. read-only 프로토타입

### 3.1 방법

- 파일: `var/agy-context-opt-20261206/d13-session-endurance-kpi-blindspots/prototype_endurance_kpis.py`.
- 입력은 전체 brain 재스캔이 아니라 d01 검증 manifest의 10개 세션과 d06에서 검증된 supplemental `95de98f5` 1개뿐이다. 출력의 입력 증거와 `brainRootScan=false`는 `var/agy-context-opt-20261206/d13-session-endurance-kpi-blindspots/summary.json:2`, `:36-40`.
- full transcript를 스트리밍하고, 600초 gap cap을 둔 capped active time의 첫/마지막 1/3을 사용한다. exact repeat는 canonical argument digest와 normalized path digest로 계산하고, error는 positional outcome의 `ERROR/(DONE+ERROR)`, hook bloat은 문자열 content UTF-8 바이트 분모를 사용한다: `summary.json:41-49`.
- 프롬프트/명령 인자/절대경로/full session UUID/secret 파일은 출력하지 않는다: `summary.json:52-58`.
- 생성 명령: `python -B var\agy-context-opt-20261206\d13-session-endurance-kpi-blindspots\prototype_endurance_kpis.py` -> **exit 0**. 출력: sessions=11, skipped=0, checkpoints=40.
- 검증 명령: JSON 파싱, 11세션, full-UUID/absolute-path 없음, readOnly/network=0, 미등록 표본 존재, checkpoint 합계 검사 -> **exit 0**. 결과는 `var/agy-context-opt-20261206/d13-session-endurance-kpi-blindspots/validation.json:1-14`.

### 3.2 프로토타입 결과

| 지표 | 결과 | 근거 |
| --- | --- | --- |
| 표본 등록 독립성 | 11개 중 현재 marker 있는 10개, 없는 1개. `95de98f5`는 `registeredNow=false`지만 full transcript KPI가 계산됐다 | `summary.json:17`, `:26-33`, `:1023-1044` |
| CHECKPOINT | 총 40개, 세션당 capped active hour 평균 0.744479개/h | `summary.json:4-5` |
| repeat-read exact drift | 세션평균 `0.015698 -> 0.055482`, paired mean `+3.978455pp`, median `+1.861pp`, 6/11 상승 | `summary.json:18-24` |
| hook bloat drift | paired mean `+7.658182pp`, median `+5.15pp`, 9/11 상승 | `summary.json:6-10` |
| tool error drift | paired mean `-0.142636pp`, median `-0.368pp`, 5/11 상승 | `summary.json:27-31` |
| instruction contradiction proxy | narrow regex 4,522건, 그중 orchestrator-intent 확인 4,382건, 9/11 세션 | `summary.json:12-15` |

개별 예: `0eba3ae0`은 CHECKPOINT 4개/0.722493개·h, hook share `17.865% -> 34.294%`(`+16.429pp`), confirmed contradiction 512건이다: `summary.json:707-736`. 같은 세션의 exact repeat-read는 `3.3755% -> 15.5556%`(`+12.18pp`)이고 tool error는 `0.7921% -> 3.3520%`다: `summary.json:748-792`.

이 수치는 캠페인의 `5.0% -> 10.8%`를 재계산하거나 대체하지 않는다. 캠페인 값은 기존 검증된 별도 표본/정의이고, 프로토타입은 full transcript, exact read만, capped active time, 세션단위 paired 집계를 사용한다. 따라서 여기서 중요한 결론은 수치의 동일성이 아니라 **등록 게이트와 tail 밖에서도 KPI를 계산할 수 있다는 실증**이다.

## 4. 최소 계측 계약 권고(구현 아님)

1. 등록 coverage는 analyzer 내부 추정이 아니라 별도 read-only ledger로 분류한다: `registered`, `unregistered-demo1-verified`, `foreign-workspace`, `transcript-unavailable`, `unknown`. marker 생성 여부와 분석 대상 여부를 분리한다.
2. KPI는 compact tail이 아니라 full transcript 또는 complete cursor 기반으로 계산한다. 최소한 tail 사용 시 segment 이름을 `tailEarly/tailLate`로 바꾸고 세션 Early/Late 주장을 금지한다.
3. 결과는 pooled aggregate 전에 세션별 row를 저장하고 mean/median/paired delta/positive-session count를 함께 출력한다.
4. hook bloat은 JSONL raw bytes가 아니라 UTF-8 content bytes를 분모로 하고 Early/Late share를 출력한다.
5. error drift는 positional outcome의 `ERROR/(DONE+ERROR)`와 attribution rate를 segment별로 출력한다.
6. contradiction은 두 리터럴 regex를 넘어 현재 instruction revision의 owner/authority/scope와 비교한 confirmed/unresolved 분류가 필요하다.
7. `enduranceKpis`와 unregistered coverage에 대한 fixture 테스트가 없으므로, 실제 패치 전에 tail-cut, no-mark, checkpoint, hook-only, outcome-missing fixture를 추가해야 한다.

## 명시적 NOT_RUN / 한계

- 전체 640 brain 재스캔 NOT_RUN(brief 금지). 프로토타입은 검증된 11개 표본만 사용했다.
- 180건 개별 사유(`no-workspace`, `foreign-workspace`, `transcript-unverified`, hook 미실행 등) 분포 NOT_RUN/확인 필요. hook이 반환 사유를 기록하지 않기 때문이다.
- Gradle, 서버 재시작, live/paid provider 호출, browser 검증 NOT_RUN(분석 범위).
- exact/path repeat는 파일 편집 상태를 복원하지 않은 upper-bound proxy다. 실제 “같은 작업 상태에서 불필요한 재읽기” 판정에는 파일 mutation causal chain이 필요하다.
- instruction contradiction은 narrow literal proxy다. 최신 사용자 revision과 tombstone을 해석하는 완전한 owner/authority/scope 판정은 아직 구현하지 않았다.

## Acceptance mapping

1. `var/agy-context-opt-20261206/d13-session-endurance-kpi-blindspots/summary.json with prototype KPI output` — PASS. `summary.json:1-60`, 생성 명령 exit 0, `validation.json:1-14`.
2. `docs/ops/agy-context-opt-20261206/workers/d13-session-endurance-kpi-blindspots.md Korean report` — PASS. 이 파일.
