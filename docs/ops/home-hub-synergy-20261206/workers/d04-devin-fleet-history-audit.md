# d04 — Devin Fleet 실행 이력·승격/레이트리밋 분리 감사

## 결론 (3줄)

1. 스냅샷 기준 101개 매니페스트·1,646개 작업 중 edit strict 완료는 163건이고, 이중 독립 artifact 검증까지 일치한 고신뢰 완료는 47건이다.
2. 그러나 fleet 연결 중앙 verifyTicket 2건은 각각 `superseded`/`pending`이라 중앙 검증까지 끝난 fleet 승격 패치는 0건이며, strict edit 완료의 159/163건은 byte-level 승격 증거가 없다.
3. 미해결 rate/capacity 제한은 83건이고, 31건은 rate 흔적이 남았지만 최종 `PASS/DONE`이라 미해결 레이트리밋이 아니다.

## 1. 감사 범위와 방법

- 스냅샷: `2026-12-06T11:25:39Z`, read-only, Gradle/포트 재시작/외부 API/secret 읽기 없음. 원본이 라이브로 변하는 파일이므로 수치는 summary에 기록된 입력 해시에 묶인다. `var/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit/summary.json:3-18`
- 입력: `data/agent-handoff/devin-fleet/*.fleet-progress.json` 101개, 1,646개 작업(`edit=994`, `read-only=652`). `var/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit/summary.json:6-12`
- 완료 판정은 `access=edit + stage=PASS + state=DONE + acceptanceStatus=PASS + started=true + released=true`로 제한하고, 독립 검증은 `verified_trace_index`의 result artifact SHA-256 현재 일치까지 요구했다. 승격 판정은 job/central postimage와 현재 repo byte의 일치로 분리했다. `var/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit/summary.json:21-25`

## 2. 검증된 사실 — 실행 완료와 승격은 분리된다

### 2.1 실행 완료(run completion)

| 분류 | 건수 | 해석 |
|---|---:|---|
| `GENUINE_COMPLETED_VERIFIED` | 47 | edit strict 완료 + 독립 artifact 해시 일치 |
| `COMPLETED_ACCEPTED_TRACE_MISSING_EDIT` | 116 | edit strict 완료지만 독립 trace artifact 증거 없음 |
| `COMPLETED_READ_ONLY_ACCEPTED` | 1 | read-only strict 완료 |
| `WEAK_PASS_DONE_EVIDENCE_INCOMPLETE` | 271 | `PASS/DONE`이지만 acceptance/start/release/executor 증거가 빠짐 |
| `READ_ONLY_PASS_DONE_NO_CLAIM_EXPECTED` | 141 | read-only라 edit claim이 원래 없으므로 `released=false`를 미승격으로 보지 않음 |

근거: `var/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit/summary.json:28-47`

- 전체 edit 작업 994개 중 edit `PASS/DONE`은 299개, strict manifest 수용 완료는 163개, 그중 47개만 trace artifact 일치, 116개는 trace 증거가 없다. `var/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit/summary.json:16566-16573`
- 고신뢰 완료 예시는 매니페스트에서 `PASS/started/released`와 `DONE/acceptanceStatus=PASS`를 함께 보인다. `data/agent-handoff/devin-fleet/agy-94811bb3261771a605cdbc11.fleet-progress.json:14-17`, `data/agent-handoff/devin-fleet/agy-94811bb3261771a605cdbc11.fleet-progress.json:50-58`, 독립 trace는 `var/central-coord/verified_trace_index.jsonl:34`.
- 반면 read-only 예시는 `access=read-only`이면서 `released=false`라서, 이 값만으로 “미승격 claim hold”라고 부르면 오분류다. `data/agent-handoff/devin-fleet/agy-004d3e3e04917948a1c4aaee.fleet-progress.json:7-14`
- 약한 `PASS` 예시는 `PASS/DONE`인데 acceptance가 비어 있고 `queued_dispatch_in_progress`가 남아 있다. `data/agent-handoff/devin-fleet/agy-003544f2bba3936fa321dfc0.fleet-progress.json:56-59`, `data/agent-handoff/devin-fleet/agy-003544f2bba3936fa321dfc0.fleet-progress.json:87-92`
- `verified_trace_index`에는 fixture 행도 있으므로 raw row 수 자체를 생산 증거로 쓰면 안 된다. `var/central-coord/verified_trace_index.jsonl:33`

### 2.2 패치 승격(patch promotion) 분리

- strict edit 완료 163건의 승격 증거 분류: `NO_BYTE_EVIDENCE_PROMOTION_UNPROVEN=159`, `BYTE_NOT_CURRENT_OR_SUPERSEDED=2`, `BYTE_CURRENT_NOT_CENTRALLY_VERIFIED=2`. `var/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit/summary.json:16583-16588`
- 중앙 verifyQueue와 연결된 fleet 티켓 2건은 `d01`이 `superseded`+현재 byte 불일치, `d03`이 `pending`+현재 byte 일치다. 중앙 검증 완료된 fleet promotion은 0건이다. `var/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit/summary.json:16590-16619`, `var/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit/summary.json:16653-16696`
- job-level postimage가 있는 edit `PASS/DONE`은 10건뿐이며 6건은 현재 byte와 일치하고 4건은 불일치/누락이다. 나머지 289건은 postimage가 없어 승격 여부를 byte-level로 증명할 수 없다. `var/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit/summary.json:16647-16652`
- byte-current 예시: `d08-rb-arbiter-reframe-judge`는 `acceptanceStatus=PASS`와 postimage를 갖지만 중앙 verifyTicket이 없다. `data/agent-handoff/devin-fleet/agy-d6fe79c0caa3940b07ffc713.fleet-progress.json:596-609`
- byte-not-current/weak 예시: `d16-spring-rulebreaker-sync`는 `acceptanceStatus=NOT_RUN`이고 postimage 4개가 있으나 현재 byte와 불일치로 분류됐다. `data/agent-handoff/devin-fleet/agy-d6fe79c0caa3940b07ffc713.fleet-progress.json:834-848`

### 2.3 중앙 verifyQueue/claims 이력

- central 스냅샷: verifyQueue 23개 중 `verified=21`, `superseded=1`, `pending=1`; completed-edit binding은 0개다. postimage ticket 6개 중 verified+현재 일치 1개, pending+현재 일치 1개, 불일치/누락 4개다. `var/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit/summary.json:16718-16728`
- verified 티켓 12개는 “promote main”, “main rollout waits/deferred”류의 명시적 승격 보류 문구를 갖는다. 예: isolated candidate PASS 후 active-writer gate가 풀리면 main에 promote한다는 문구. `var/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit/summary.json:16749-16764`
- coordinator 코드상 completed-edit는 claim/generation/runId/expected postimage를 검증해야 하고, `resolve-verify`는 티켓 상태를 `verified`로 바꾸는 경로이며 최대 50개의 resolved history만 유지한다. 따라서 `verified`라는 상태 문자열만으로 현재 main 승격을 주장할 수 없다. `scripts/central_exec_coordinator.py:681-728`, `scripts/central_exec_coordinator.py:787-818`
- claims dry-run은 `reclaimable=0`, `HOLD_AMBIGUOUS=25(remote_run_unconfirmed)`, `live=33(active_run=32,live_pid=1)`였다. 오래된/모호한 runId가 claim을 계속 fence할 수 있는 구조다. `var/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit/summary.json:17217-17228`, `scripts/central_exec_coordinator.py:991-1029`

## 3. 레이트리밋/용량 제한 분리

| 분류 | 건수 | 해석 |
|---|---:|---|
| rate/capacity marker 전체 | 114 | rate/quota/429/account-cooldown/free wait 흔적 |
| 미해결 rate/capacity | 83 | 최종 `PASS/DONE`이 아닌 행만 계산 |
| marker는 있으나 최종 `PASS/DONE` | 31 | 회복·폴백·stale launch-wait 흔적이므로 미해결 아님 |

근거: `var/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit/summary.json:16698-16715`

- 명시적 rate-limit 예시: `ACCESS_HOLD/NEEDS_CONFIRM/acceptanceStatus=NOT_RUN/failureClass=RATE_LIMIT/reason=rate_limit_no_replay`. `data/agent-handoff/devin-fleet/agy-1ee8cd636fc4525d11deef3c.fleet-progress.json:242-262`
- 용량 대기 예시: 아직 시작하지 않은 `ACTIVE/PENDING` + `free_capacity_wait`. `data/agent-handoff/devin-fleet/agy-b676e497f565bdc7a02824cb.fleet-progress.json:14-17`, `data/agent-handoff/devin-fleet/agy-b676e497f565bdc7a02824cb.fleet-progress.json:50-57`
- SOL fallback은 Devin 시작 없이 `PASS/DONE`으로 끝날 수 있으므로 “Devin이 실제 실행해 완료한 패치”와 합산하면 안 된다. `data/agent-handoff/devin-fleet/agy-0b7e5e3a792e87ef81935fd8.fleet-progress.json:275-287`

## 4. NOT_RUN / 한계

- NOT_RUN: Gradle 빌드/테스트, 18180 재시작, 라이브 `/chat` 검증, 외부 provider/API 호출, git write, secret 파일 열람 — 본 브리프 범위 밖이라 의도적으로 실행하지 않음.
- 라이브 mutable manifest/state를 감사했으므로 이후 라인 번호와 건수는 변할 수 있다. 정확한 재현 단위는 summary의 스냅샷 해시다. `var/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit/summary.json:15-19`
- postimage 현재 byte 불일치는 “미승격”과 “이후 덮어쓰기/대체”를 구분하지 못한다. 둘 다 승격된 현행 패치가 아니라는 점만 확정한다.
- verifyQueue는 설계상 resolved history를 최대 50개만 유지하므로 오래된 승격 증거는 잘려 있을 수 있다. `scripts/central_exec_coordinator.py:812-815`
