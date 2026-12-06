실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

# d05 — 중복 에이전트 작업 vs 독립 교차 검증 분류

## 결론 (3줄)

1. 유해 중복은 **같은 입력·같은 소유 범위·중간 변경 없음·새 증거 없음**이 함께 확인된 반복이다: exact duplicate 훅/배너, mutation 없는 재읽기, lease 조정 루프, retryHistory duplicate dispatch, same-host 이중 훅/MCP가 확인됐다.
2. 정상 교차 검증은 **구현 비참여 검증자가 새 반례나 독립 판정을 생산**하는 경우다: SOL-5와 `common_verifier.py`는 자가 PASS를 증거로 취급하지 않고 실제 FAIL/INVALIDATED를 만들 수 있으므로 중복으로 제거하면 안 된다.
3. 운영 기준은 “같은 host/key/scope의 무갱신 반복만 dedupe, fresh 의도·owner/session 경계·독립 검증·NOT_RUN 구분은 보존”이다. digest가 맞는 검증 영수증 재사용은 중복 제거이지 검증 생략이 아니다.

## 범위와 방법

- 읽기 전용 분석. `docs/ops`의 `20261205`·`20261206` 캠페인 15개 디렉터리를 대상으로 했고, 대표 근거는 `randomness-refinement-20261205`, `synergy-amp-20261206`, `exp-absorb-uaw-20261206`, `constraint-routing-20261206`, `home-hub-synergy-20261206`에서 확인했다.
- 판정 기준은 `scripts/common_verifier.py:2-18`다. 에이전트 자신의 PASS는 claim일 뿐이며, 독립 검증기는 선언된 명령을 다시 실행하거나 recorded receipt를 digest와 test-weakening 규칙으로 재판정한다. 구현은 `scripts/common_verifier.py:233-303`, 재판정 진입점은 `scripts/common_verifier.py:389-419`에 있다.
- 이번 worker는 제품 소스, Gradle, 서버, 브라우저, provider, git을 실행하지 않았다. 모든 수치는 인용된 파일의 기록값이다.

## 검증된 분류표

| 분류 | 검증된 사실 | 판정과 이유 | 핵심 근거 |
|---|---|---|---|
| exact duplicate 주입 | Antigravity 꼬리 표본에서 `SYSTEM_SDK` 907건 중 814건·513,342바이트가 duplicate였고, yield/handoff 365건 중 354건, fleet banner 116건 중 90건이 duplicate였다. | **유해 중복 확정.** 동일 세션 꼬리 안 같은 source+content hash의 반복이다. | `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:419-450`, `docs/ops/exp-absorb-uaw-20261206/workers/d05-agy-session-patterns.md:19` |
| mutation 없는 재읽기 | `read_file` 반복 43건 중 42건이 직전 DONE 뒤였고 41건은 같은 경로의 intervening edit/write가 없었다. 반대로 `run_command` 반복 12건은 모두 mutation이 있었다. | **유해 중복과 정상 재검증의 경계.** mutation 없는 reread는 중복, edit/write 후 verify는 정상 순환이다. | `data/agent-handoff/devin-sub/20261206-200515-group-b-1-analyze-registered-ant-e662ac/analysis-details.json:380-417`, `docs/ops/exp-absorb-uaw-20261206/workers/d05-agy-session-patterns.md:42-46` |
| lease/조정 루프 | 3일 friction 전체에서 repeatExtraCalls 403회였고 `agent_scope_lease.py`가 calls 1,509회·repeatExtraCalls 274회로 extra의 67.99%였다. polling 3,123회·wait 2,752회, coordination/action 3.05배였다. | **유해 중복 성향.** 같은 실패 streak은 0이지만 상태 조정과 lease 확인 비용이 실작업을 압도했다. | `docs/ops/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops.md:23-26`, `docs/ops/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops.md:43-48` |
| duplicate dispatch | baseline fleet은 retryHistory 기준 duplicate dispatch 7/40(17.5%)·7 extra attempts였고 wave2는 0/23이었다. rework proxy도 baseline 7 extra attempts·9 fallback jobs였다. | **중복 dispatch proxy.** retryHistory는 유해 중복의 객관적 신호지만 cohort·규모·시간이 달라 인과 승리 주장은 금지다. | `docs/ops/randomness-refinement-20261205/wave2/g30-final-quantification.md:45-52`, `docs/ops/randomness-refinement-20261205/wave2/g30-final-quantification.md:19-20` |
| same-host hook/MCP 이중 소유 | Antigravity 전역과 프로젝트 플러그인이 같은 `agy_fleet` stdio server를 중복 mount했고, 두 PreInvocation 경로가 같은 invocation-zero event에 각각 출력했다. self-dedupe stamp도 서로 달라 first-fire dual emission을 막지 못했다. | **유해 중복 확정.** 같은 host의 같은 server/동일 intake ownership이다. Codex host의 별도 등록은 이 중복이 아니므로 보존 대상이다. | `docs/ops/synergy-amp-20261206/workers/d05-agy-hook-mcp-dedupe.md:7-14`, `docs/ops/synergy-amp-20261206/workers/d05-agy-hook-mcp-dedupe.md:16-31` |
| 문서 재읽기 | 3일 전체 target-level 문서 재읽기는 3,654회·10.47MB였지만, 보고서는 “모든 문서 재읽기를 순수 낭비로 보는 가정”을 격리/폐기 대상으로 분류했다. home-hub 현재 집계에서도 `read_file` 동일 인자 반복은 39회(2.07%)로 제한적이고 최대 반복 예시는 SOL 검증 문서/산출물 계열이었다. | **조건부 중복.** hash/freshness/preimage 확인 목적이 있으면 정상 검증이고, 무갱신 재사용 가능 읽기만 제거 대상이다. | `docs/ops/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops.md:21-24`, `docs/ops/exp-absorb-uaw-20261206/workers/d03-codex-friction-and-loops.md:67-70`, `docs/ops/home-hub-synergy-20261206/workers/d02-agy-session-patterns.md:34-36` |
| SOL-5 반례 검증 | home-hub `sol-5`는 `--root` 무시, 골절 진단 HIGH 누락, `Alt+G` 모달 간섭을 FAIL로 적발했고 최종 수락 불가를 선언했다. r2는 세 지적 해소를 확인하면서도 `서버에서 비염 진단` NORMAL 반례와 실제 SSE 미검증을 새로 적발했다. r3는 실제 스트리밍 중 허브 개폐 후 답변 완료를 확인했지만 R5 배포·RAG 증거 부족으로 수락 보류를 유지했다. | **정상·필수 교차 검증.** 같은 대상을 반복 확인했지만 매 라운드 새로운 반례·해소 증거·배포 경계를 생산했다. | `var/home-hub-synergy-20261206/sol/sol-5.md:1-3`, `var/home-hub-synergy-20261206/sol/sol-5.md:20-33`, `var/home-hub-synergy-20261206/sol/sol-5-r2.md:9-11`, `var/home-hub-synergy-20261206/sol/sol-5-r2.md:23-30`, `var/home-hub-synergy-20261206/sol/sol-5-r3.md:3-20` |
| constraint-routing 재감사 | SOL-05 final audit은 공개 `/chat` 검색 금지 제약과 필수 검색 누락을 FAIL로 판정했다. wave2 재감사는 SHA-256·바이트 수와 13 suites/231 tests 영수증을 대조해 PASS로 바뀌었고, 수정된 금지 우선순위·필수 GraphRAG/웹 검사·모델 fallback 제약을 확인했다. | **정상·필수 교차 검증.** FAIL → 수정 → PASS 재감사는 구현 반복이 아니라 독립 acceptance 재판정이다. | `data/agent-handoff/agy-campaigns/agy-constraint-routing-20261206/sol-05-final-audit.md:4-14`, `data/agent-handoff/agy-campaigns/agy-constraint-routing-20261206/sol-05-wave2-reaudit.md:4-9` |
| common-verifier receipt reuse | d15 fixture에서 `verify`와 `adjudicate`는 exit 0, stale adjudicate는 exit 2였고 focused command execution은 1회에 머물렀다. receipt는 `VERIFIED_PENDING_APPROVAL`, testCount 1, digestMatches true와 pre/post 동일 SHA-256을 기록했다. | **정상 dedupe.** 유효 digest가 있는 한 재실행을 줄이고, digest가 stale이면 INVALIDATED로 돌려보내므로 검증 독립성을 훼손하지 않는다. | `var/synergy-amp-poc/d15-receipt-cache-dedupe/evidence.json:85-95`, `var/synergy-amp-poc/d15-receipt-cache-dedupe/common-verifier-receipt.json:8-45`, `docs/ops/synergy-amp-20261206/workers/d15-receipt-cache-dedupe.md:14-19` |

## 운영 판정 규칙

1. **중복 제거 대상**: 같은 host·같은 executable/script·같은 invocation identity, 같은 path+line range+동일 digest, 중간 mutation 없음, 새 검증 질문 없음, retry/replay만 있는 경우.
2. **보존할 교차 검증**: 구현자와 다른 read-only verifier, independent adversarial prompt, digest-pinned command/artifact 재판정, 실브라우저·배포 JAR·static source 같은 서로 다른 증거층, FAIL 가능성이 실제로 열려 있는 경우.
3. **receipt reuse 조건**: baseCommit/owner/session/scope/postimage digest가 모두 현재와 일치할 때만 재사용한다. 하나라도 stale이면 재실행 또는 INVALIDATED로 강등한다.
4. **중복으로 오인하면 안 되는 것**: freshness recheck, foreign owner/session 보호, edit/write 후 verify, peer lease 보호로 인한 배포 보류, physical device `NOT_RUN` 표기.

## NOT_RUN / 미입증

- dedupe 개선의 인과 효과 A/B, production 100점 계량: **NOT_RUN** — 이번 brief는 읽기 전용 분석이고 matched control/treatment가 없다.
- 미등록 Antigravity transcript 전체 본문 검사: **NOT_RUN** — 프라이버시 범위상 기존 보고서의 head-anchor 제한을 그대로 인용했다.
- Gradle·JUnit·server restart·live `/chat`·browser·OAuth·provider/paid API·물리 안경/BLE/실기기: **NOT_RUN** — brief가 금지했거나 이 worker 범위가 아니다.
- git write, secret/`.env`/token/credential read: **NOT_RUN(금지 준수)** — 수행하지 않았다.
- 원시 프롬프트·개인 메시지 본문 재열람: **NOT_RUN** — 집계 보고서와 redacted artifact만 사용했다.
