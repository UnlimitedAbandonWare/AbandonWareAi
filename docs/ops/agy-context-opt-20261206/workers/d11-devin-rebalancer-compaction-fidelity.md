# d11 — Devin rebalancer/reset-plan continuation compaction fidelity

## 결론(3줄 이내)

1. 203개 역사 handoff의 `compressedContext`는 모두 1,200자 cap 안에 있었지만(최대 1,199자, `summary.json:11-18`), acceptance 원문 완전 생존은 237/339(69.9%), handoff당 전체 acceptance 완전 생존은 118/203(58.1%)였다(`summary.json:29-48`).
2. 유효 SHA-256 정확 라인 생존은 78/94(83.0%), 실패 접근 경고 완전 생존은 198/203(97.5%)였다(`summary.json:71-106`); `[truncated]`가 있는 59개에서는 acceptance 정확 생존이 24.2%로 붕괴했다(`summary.json:155-170`).
3. 주요 압박 원인은 `REMAINING`/`ACCEPTANCE`의 100% 중복(평균 약 138.64자/핸드오프)과 `nextCheck` 전개(평균 121.17자/핸드오프)다(`summary.json:140-153`). 따라서 cap 자체는 KEEP하되 acceptance/remaining dedupe와 canonical 참조형 해시/체크 ID가 필요하다.

## 범위와 측정 방법

- 입력 corpus: `data/agent-handoff/devin-fleet/sol62-fallback/` 아래 `handoff.json` 203개. 결과/검증 파일은 outcome context로만 읽었다. 편집은 허용된 분석 산출물만 했고, 소스·설정·테스트 변경, Gradle, 서버 재시작, 유료/라이브 provider 호출, secret read는 없었다.
- 캠페인 기준선을 먼저 읽고 base `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`와 RC-5의 “flat compression에서 anchor/delta/tombstone 분리와 검증 receipt 손실” 문제를 재사용했다(`docs/ops/agy-context-opt-20261206/CAMPAIGN.md:79-99`). d04/d07/d09/d10/d11/d17 및 agy-context-opt d10 보고서의 결과는 배경 제약으로 재사용하고 재계산하지 않았다.
- 측정 정의는 `summary.json`에 고정했다. acceptance는 원문 정확 라인과 compressor wire form(`'- '+normalize(text)[:160]`)을 구분하고, prefix54/partial은 full survival에서 제외했다. 해시 full survival은 `HASHES`/`ARTIFACTS` 안의 정확한 `- <path> sha256=<64hex>`만 인정하고 `sha256:<first12>` evidence는 prefix12_only로 분리했다(`var/agy-context-opt-20261206/d11-devin-rebalancer-compaction-fidelity/summary.json:5-9`).
- 실행 증거: `python -B var/agy-context-opt-20261206/d11-devin-rebalancer-compaction-fidelity/analyze_compaction_fidelity.py` -> exit 0, 이어서 `python -B var/agy-context-opt-20261206/d11-devin-rebalancer-compaction-fidelity/validate_summary.py` -> exit 0. 내부 counter consistency 7개 check는 모두 ok다(`var/agy-context-opt-20261206/d11-devin-rebalancer-compaction-fidelity/validation.json:1-6`).

## 구현 메커니즘 대조

- `COMPRESSED_CONTEXT_LIMIT`는 1,200자이고 `build_compressed_context()`도 상한을 그대로 적용한다(`scripts/devin_context_reset_plan.py:30`, `scripts/devin_context_reset_plan.py:459-464`).
- 비-atomic 항목은 `- ` 접두어 뒤 160자로 자른다(`scripts/devin_context_reset_plan.py:416-428`). 따라서 160자를 넘는 acceptance는 overflow가 없어도 원문 정확 생존이 불가능하다.
- overflow 시 각 block의 첫 항목만 56자 prefix로라도 확보하고, exact 해시 라인을 먼저 넣은 뒤 나머지를 채운다(`scripts/devin_context_reset_plan.py:437-450`). 빈 label도 렌더링되므로 label 존재는 항목 생존 증거가 아니다(`scripts/devin_context_reset_plan.py:452-456`).
- block 순서는 `BASE`, `CAUSE`/`EVIDENCE`, `HASHES`, `ARTIFACTS`, `DO-NOT-REPEAT`, `REMAINING`, `ACCEPTANCE`다(`scripts/devin_context_reset_plan.py:475-487`). `ACCEPTANCE`가 마지막이라 tail truncation에 가장 취약하고, `DO-NOT-REPEAT`는 상대적으로 앞에 있어 경고 생존율이 높게 나타난다.
- rebalancer는 evidence에 `sha256:<first12>`를 넣고 full digest는 `hashes`/`verifiedArtifacts`에 넣는다(`scripts/devin_fleet_rebalancer.py:782-799`). 같은 acceptance를 `remaining` fallback과 `acceptance` 양쪽에 넣으며(`scripts/devin_fleet_rebalancer.py:811-821`), 최종 context는 reset plan으로 압축한다(`scripts/devin_fleet_rebalancer.py:870-872`).
- 역사 fallback handoff도 동일한 reset plan 경로로 `compressedContext`를 만들고 `remaining`과 `acceptance`를 동시에 넣는다(`scripts/sol62_fallback_executor.py:649-670`). 따라서 corpus는 live rebalancer 재실행이 아니라 shared compressor와 동일 입력 조립 패턴의 실측 표본이다.
- 중요 caveat: handoff JSON에는 full structured acceptance/preimage가 남아 있고(`scripts/sol62_fallback_executor.py:674-699`), fallback worker prompt builder도 compressed context와 별도로 full preimage JSON/full acceptance를 넣을 수 있다. 본 보고서의 수치는 **수신 worker의 전체 prompt 손실**이 아니라 `compressedContext` 내부 생존율이다.
- 기존 테스트는 1,200자 cap, label 존재, 일부 full hash/nextCheck 존재를 확인하지만(`scripts/test_devin_context_reset_plan_handoff.py:45-52`), 모든 acceptance 원문/모든 해시 entry의 생존은 assert하지 않는다.

## 핵심 측정값

| 항목 | 완전/정확 생존 | wire/조각 보강 해석 | handoff 수준 |
|---|---:|---:|---:|
| `ACCEPTANCE` 원문 | 237/339 = 69.9% (`summary.json:29-39`) | wire form 267/339 = 78.8%, 그중 30개는 160자 절단 wire만 일치 | 전체 항목 정확 생존 handoff 118/203 = 58.1% |
| `REMAINING` acceptance | 265/339 = 78.2% (`summary.json:50-69`) | wire form 312/339 = 92.0% | 전체 정확 생존 handoff 137/203 = 67.5% |
| 실패 접근 경고 | 198/203 = 97.5% (`summary.json:71-90`) | prefix까지 포함하면 203/203 = 100% | 전체 정확 생존 handoff 198/203 = 97.5% |
| 유효 SHA-256 entry | 78/94 = 83.0% (`summary.json:92-106`) | path 또는 hash evidence라도 남은 비율 94/94 = 100%; prefix12 only 13, path only 3 | 모든 valid hash 정확 handoff 47/58 = 81.0% |
| lineage/rework marker | `replaces=` 203/203 = 100% (`summary.json:108-117`) | execution-backed original run id는 64/203 = 31.5%, worker placeholder는 139/203 = 68.5% | 이 corpus는 fallback-only라 naive `replaces=` rate는 재작업 위험의 상한/구조 신호이지 독립 발생률이 아니다 |

`[truncated]` 조건부 비교가 가장 강한 신호다. marker가 없는 144개에서는 acceptance wire 100%, 경고 100%, valid hash 정확 라인 100%였지만 acceptance 원문은 87.7%에 그쳤다(160자 clipping 때문). marker가 있는 59개에서는 acceptance 정확 24.2%, remaining wire 71.6%, 경고 91.5%, hash 정확 80.2%였다(`summary.json:155-170`).

## 손실 형태와 비용

- acceptance/remaining 중복: 203/203 handoff에서 339개 항목이 두 필드에 중복됐다. 잠재 second-copy 비용은 35,132자(평균 173.06자), 실제 emitted duplicate acceptance 라인은 약 28,143자(평균 138.64자/핸드오프)다(`summary.json:140-149`).
- `nextCheck` 전개: 197개 handoff에 emitted line이 있고 총 24,597자, 평균 121.17자/핸드오프다(`summary.json:150-153`). 실제 artifact에서는 acceptance를 `Execute remaining check:`로 다시 전개한 긴 줄이 보인다(`data/agent-handoff/devin-fleet/sol62-fallback/agy-0b7e5e3a792e87ef81935fd8/fc-6068cdcdb1e6d12d-d09-chat-ui-header-drawer-arch/handoff.json:57`).
- acceptance tail 손실 예시: d09 handoff의 `REMAINING`에는 두 acceptance가 보이지만 마지막 `ACCEPTANCE` block은 첫 항목의 prefix만 남고 `[truncated]`로 끝난다(동일 파일 `handoff.json:57`).
- 해시 evidence 대체 예시: 4개 파일의 `sha256:<first12>` evidence는 남지만 `HASHES`에는 1개 full line만 남은 handoff가 있다(`data/agent-handoff/devin-fleet/sol62-fallback/agy-4eb0eb8b732c3888a4da21b0/fc-5760cc68f82304a1-d04-orch-cockpit-integration/handoff.json:71`). 이는 full digest 재사용에는 불충분하지만 파일 식별/진단 단서는 남는 중간 상태다.
- 무효 source hash 2개는 `[REDACTED]` 등 strict full SHA-256로 취급할 수 없는 값이라 valid denominator 94에서 제외했다(`summary.json:92-106`). 이는 압축 손실이 아니라 source artifact의 redaction/invalid 입력 문제다.

## outcome context와 해석 한계

- result 상태는 DONE 137, FAILED 44, UNCONFIRMED 15, 상태 없음 7이다. verifier artifact 177개 중 PASS 89(50.3%), non-PASS 88(49.7%)다(`summary.json:118-139`).
- verdict별 그룹에서 NO_VERIFY와 PARTIAL은 acceptance survival이 낮고 mean context가 길다. 그러나 이것은 상관이며 인과가 아니다. 특히 worker prompt가 full structured acceptance/preimage를 별도 포함할 수 있으므로 “compressed context 손실이 곧 verifier 실패 원인”이라고 단정하지 않는다.
- `replaces=`는 모든 handoff에 있지만 139개는 original 실행 run id가 아니라 worker id placeholder다. 따라서 d17식 marker 기반 rework rate 100%는 이 fallback-only corpus에서 tautological하다. 실행 근거가 있는 replacement lineage는 31.5%로 별도 해석해야 한다(`summary.json:108-117`).

## 권고

### KEEP

1. 1,200자 hard cap과 exact hash atomic 우선 정책은 유지한다. overflow 상황에서도 hash 생존이 acceptance보다 높은 것은 이 설계와 일치한다.
2. `DO-NOT-REPEAT`를 앞쪽 block에 두는 순서는 유지한다. 경고 full survival 97.5%, prefix 포함 100%는 이 순서의 효과와 정합적이다.
3. handoff JSON의 structured full acceptance/preimage 보존은 유지한다. compressed context는 projection이지 canonical state가 되어서는 안 된다.

### PATCH(이번 run에서는 미구현, 코드 변경 없음)

1. `remaining`과 `acceptance`가 같을 때 두 번 렌더링하지 말고 canonical acceptance id/해시 또는 “same-as-remaining” 참조를 사용한다. 203/203 중복과 평균 138.64자 비용이 직접 근거다.
2. `nextCheck=Execute remaining check: <전체 acceptance>` 전개를 짧은 check id/digest로 바꾼다. 현재 평균 121.17자를 추가 소비한다.
3. full digest가 `HASHES`에 들어가는 파일은 `CAUSE/EVIDENCE`의 `sha256:<first12>` 중복을 생략하거나, 파일 수가 많을 때는 개별 digest 나열 대신 canonical hash-map digest와 snapshot path를 남긴다.
4. acceptance가 mandatory context면 prefix54/missing을 silently 렌더링하지 말고 compression quality failure로 표면화한다. 최소한 acceptance block의 full item 수와 item digest를 metadata로 남겨야 한다.
5. 테스트를 보강한다. 현재 overflow test는 label/일부 hash만 보므로, 실제 duplicated acceptance + multi-file preimage 입력에서 모든 acceptance 원문/digest와 모든 valid hash의 생존 정책을 assert해야 한다.

### NEEDS-EVIDENCE

1. 수신 worker가 full structured field를 실제로 사용했는지는 prompt construction/세션 입력 evidence로 별도 확인해야 한다. 이번 corpus만으로는 compressed-context 손실의 downstream 행동 영향을 판정할 수 없다.
2. `scripts/devin_fleet_rebalancer.py`의 live replacement spec 생성은 실행하지 않았다. 본 측정은 shared `devin_context_reset_plan.py`와 동일 조립 패턴의 historical handoff 실측이다.
3. NO_VERIFY/PARTIAL과 survival의 인과관계는 confounded다. context 길이, 원래 작업 난이도, verifier 유무를 통제한 표본이 필요하다.

## Acceptance 매핑

1. `var/agy-context-opt-20261206/d11-devin-rebalancer-compaction-fidelity/summary.json with retention & rework rates` — PASS. 생성 파일은 retention/rework/outcome/cost metrics를 포함하며(`summary.json:29-153`), analyzer와 validator가 각각 exit 0이었다.
2. `docs/ops/agy-context-opt-20261206/workers/d11-devin-rebalancer-compaction-fidelity.md Korean report` — PASS. 본 문서가 Korean report이며 측정값, file:line anchor, caveat, NOT_RUN을 포함한다.

## NOT_RUN

- Gradle/build/test suite: NOT_RUN(분석 전용 brief; 소스 변경 없음).
- server restart/live browser/provider/API calls: NOT_RUN(분석 전용 brief; 필요 없음).
- live rebalancer replacement 실행: NOT_RUN(역사 artifact 분석 범위).
- `scripts/rulecheck/run.py`: NOT_RUN 아님. 최종 대상 8개 파일에 대해 exit 0, PASS/BLOCK=0이었다(`var/agy-context-opt-20261206/d11-devin-rebalancer-compaction-fidelity/RULECHECK_REPORT.md:1`).
