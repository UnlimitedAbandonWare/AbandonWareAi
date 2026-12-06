# d06 — agy campaign handoffs 감사

## 결론(3줄)
1. timeout 뒤 resume가 실제로 시도된 사슬은 **114/127(89.8%) final-ok**였지만, **95개 timeout 사슬은 resume 0회로 final_not_ok**였다. compact resume 자동 큐잉이 최우선 개선이다.
2. `<1.6KB` 재개 프롬프트는 유망한 상관관계를 보였으나 causal evidence는 아니며, 정식 wave `compactionCards`는 **11/11 campaign.json에서 비어** 있었다.
3. `threadId`/`resumeHash` 연속성은 강했지만 fleetId 변경·누락과 checkpoint 필드 부족으로 provenance는 부분 보존에 그쳤다.

## 범위·방법
- 스캔 시각: `2026-12-06T11:51:18Z`. `data/agent-handoff/agy-campaigns`, `data/agent-handoff/agy-codex` 디렉터리 목록을 먼저 고정한 snapshot만 집계했다.
- 명령 evidence: inline Python snapshot scan -> exit 0; `python -B -m json.tool var/exp-absorb-uaw-20261206/workers/d06-agy-campaign-handoffs/summary.json` -> exit 0.
- 상세 기계 판독 결과: `var/exp-absorb-uaw-20261206/workers/d06-agy-campaign-handoffs/summary.json` (`anchorValidation.allVerified=true`, 26개 anchor).

## 인벤토리 판정
- brief는 “33 campaigns”라고 적었지만 현재 트리 관측값은 **top-level dirs 13, machine campaign.json 11, distinct non-null fleetIds 107**이다. 세 수치는 서로 다른 개념이므로 “33”을 그대로 인용하지 않는다.
- artifact-only dirs 2개: `agy-codex-chat-w2-20261206`, `agy-constraint-routing-v2-20261206`.
- machine campaign 11/11이 모두 `ACTIVE`/`ANALYZE_STATE`다. 예: `data/agent-handoff/agy-campaigns/agy-exp-uaw-20261206/campaign.json:6-7`.
- `compactionCards`는 11/11 empty다. 예: `data/agent-handoff/agy-campaigns/agy-exp-uaw-20261206/campaign.json:1518-1520`, `data/agent-handoff/agy-campaigns/agy-main-reorg-20261205/campaign.json:509,529,619`.
- `agy-codex-chat`은 reports/receipts가 있음에도 campaign state에서 waves/tasks/baseline/receipts가 비어 있다: `data/agent-handoff/agy-campaigns/agy-codex-chat-20261206/campaign.json:111-112,261-264`.

## 핵심 empirical counts
| 지표 | 관측값 |
|---|---:|
| agy-codex snapshot dirs / meta rows / missing-or-bad meta | 1227 / 1183 / 44 |
| ok / timeout / exit0 / lastMessage positive | 916 / 266 / 916 / 914 |
| resume-ish rows / ok | 279 / 242 (86.7%) |
| non-resume rows / ok | 904 / 674 (74.6%) |
| thread chains / rows with thread | 876 / 1164 |
| chains with any timeout / recovered after timeout | 222 / 114 (51.4%) |
| timeout chains with resume final-ok / total attempted | 114 / 127 (89.8%) |
| timeout chains with zero resume and final_not_ok | 95 |
| adjacent timeout→ok / timeout→timeout | 134 / 16 |
| timeout parent median / resume-after-timeout median | 420.1s / 113.3s |

## 성공 vs degraded handoff 비교
### 성공 패턴(재사용)
1. **같은 native thread의 짧은 finalization resume**: SOL-3은 초기 timeout·exit1·lastMessage 0이었지만 checkpoint가 있었고(`data/agent-handoff/agy-codex/20261206-164543-agy-exp-uaw-20261206-sol-3-8oizi48m/meta.json:2-24`), 같은 `threadId` resume은 exit0·lastMessage 28045였다(`data/agent-handoff/agy-codex/20261206-165615-agy-exp-uaw-20261206-sol-3-resume-4dn895gt/meta.json:2-24`). carbon round9도 같은 패턴이다(`data/agent-handoff/agy-codex/20261206-202330-carbon-sol-5-round9-v69a38na/meta.json:2-24` -> `data/agent-handoff/agy-codex/20261206-202948-carbon-sol-5-round9-resume-jmw14duk/meta.json:2-24`).
2. **독립 반례 -> 수정 -> 재감사**: constraint-routing은 첫 감사가 FAIL이었지만(`data/agent-handoff/agy-campaigns/agy-constraint-routing-20261206/sol-05-final-audit.md:4-14`) wave2 재감사는 PASS였다(`data/agent-handoff/agy-campaigns/agy-constraint-routing-20261206/sol-05-wave2-reaudit.md:4-11`). v2도 residual B26을 명시한 CONDITIONAL_PASS로 수렴했다(`data/agent-handoff/agy-campaigns/agy-constraint-routing-v2-20261206/sol-05-v2-wave2-reaudit.md:4-13`).
3. **검증 영수증의 수치·해시 연결**: wave2b는 exitCode 0, 13 suites, 231 tests, failures/errors/skipped 0이다(`data/agent-handoff/agy-campaigns/agy-constraint-routing-20261206/postimages_and_junit_receipt.json:2-8`). v2는 14 suites, 238 tests, failures/errors/skipped 0이다(`data/agent-handoff/agy-campaigns/agy-constraint-routing-v2-20261206/postimages_and_junit_v2_receipt.json:2-9`). codex-chat-w2는 final accepted와 30/30 PASS 주장을 남겼다(`data/agent-handoff/agy-campaigns/agy-codex-chat-w2-20261206/sol-05-final-accepted-r4.md:4-11`).

### degraded/격리 패턴
1. **resume 미시도 손실**: timeout 사슬 222개 중 95개는 resume 0회로 final_not_ok였다. 이 영역이 가장 큰 회복 기회다.
2. **fleet provenance drift**: 11개 thread chain이 서로 다른 non-null fleetId를 가진다. 같은 threadId가 `multiagent-recovery-20261128` timeout 후(`data/agent-handoff/agy-codex/20261129-000301-exec/meta.json:2-15`) `agy-86cf8b0c953f52c41c953a74`로 resume success한 사례(`data/agent-handoff/agy-codex/20261129-011045-exec-resume/meta.json:2-15`)가 있다.
3. **관측 공백**: visionCheckpoint 884/1183, observedModel 546/1183, fleetId null 134 rows다. 이런 legacy row는 provenance unknown으로 격리한다.
4. **state closeout 부재**: campaign artifact는 성공해도 machine state가 ACTIVE/ANALYZE_STATE에 남는다. 상태값만으로 완료/진행을 주장하지 않는다.

## `<1.6KB` context card 효과
- 실제 resume prompt 크기: median 767B, p90 3186B, max 9620B. Shared vision digest는 median 272B, p90 331B, max 504B였다.
- resume lane에서 `<1600B`는 digest 있음 100/108 ok(92.6%, timeout 8), digest 없음 89/102 ok(87.3%, timeout 12)였다. `mid 1600-3999B`는 digest 있음 24/31 ok, 없음 18/22 ok였다. `large >=4000B` digest 없음은 2/6 ok였다.
- 해석: compactness는 재개 lane에서 유망하지만 작업 단계와 프롬프트 목적이 달라 causal evidence는 아니다. 특히 digest는 1.6KB continuity card 전체가 아니라 최대 504B의 보조 상태 신호다.
- 소스 계약상 subdealer brief는 <=1600 UTF-8 bytes다(`scripts/agy_continuous_engine.py:1129-1185`). wave card도 <=1600B와 drift detection을 목표로 한다(`scripts/agy_continuous_engine.py:1677-1730`). 그러나 status 응답에만 card를 넣고 campaign 문서 `compactionCards`에 append하지 않는다(`scripts/agy_continuous_engine.py:1953-1965`).
- 현재 digest는 700B 미만일 때만 prompt에 붙는다(`scripts/agy_codex_sol.py:700-702`, `scripts/agy_codex_sol.py:844-852`). carbon round9 resume prompt는 짧은 finalization instruction과 digest만 담은 좋은 예다(`data/agent-handoff/agy-codex/20261206-202948-carbon-sol-5-round9-resume-jmw14duk/prompt.txt:1-4`).

## actionable patch/design findings
1. **F1 timeout 자동 복구**: visionCheckpoint가 있는 wall-clock timeout에는 compact resume 1회를 자동 큐잉한다. 401/403/429 무재시도 규칙은 유지하고, resume prompt는 재검사 금지·남은 acceptance·최종 출력만 요구한다.
2. **F2 card persistence**: wave boundary/status에서 생성한 card를 `generatedAtUtc`, `cardSha256`, `parentCardSha256`, `directiveRevision`과 함께 `doc.compactionCards`에 append하고 round-trip test를 추가한다.
3. **F3 immutable origin provenance**: meta/checkpoint에 `originFleetId`, `parentRunId`, `attemptIndex`, `fleetTransitionReason`을 추가한다. 같은 thread의 fleet 변경은 명시 reason이 없으면 quarantine한다.
4. **F4 checkpoint schema 확장**: 현재 checkpoint는 `checkpointId/taskId/resumeHash`만 반환한다(`scripts/agy_codex_sol.py:708-730`). `intentSha256/goalSha256`, `instructionEpoch`, remaining acceptance hash, path preimage/postimage hash, `promptBytes/promptSha256`을 추가한다.
5. **F5 effectiveness 측정**: pooled 성공률이 아니라 같은 timeout thread와 같은 remaining acceptance에서 compact card 유무를 paired로 비교한다. primary metric은 final acceptance PASS, recovery latency, rework count다.
6. **F6 lifecycle closeout**: SOL-5 accepted/verified receipt 이후 terminal 상태와 closeout card를 기록하고, artifact-only wave 디렉터리는 campaign index에 연결하거나 quarantine한다.
7. **F7 observability mandatory**: 새 run은 threadId/fleetId/observedModel/visionCheckpoint missing 시 receipt를 fail-soft로 표시하고, legacy missing row는 provenance unknown으로 분류한다.

## NOT_RUN
- Gradle/build/test 실행, server/port restart, live paid API/provider call: **NOT_RUN**(analysis/evidence mode).
- product/source edit, git write, `.env/.secrets/auth.json` read: **NOT_RUN**(금지·범위 밖).
- live `/chat` 또는 18180 재검증: **NOT_RUN**(기존 영수증만 감사).
