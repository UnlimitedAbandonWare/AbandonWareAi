# d01 — 2026-05..10 Git 커밋과 초기 codex-autonomy 궤적

## 결론 (3줄)
1. 2026-05는 커밋 0건, 6월은 정제 소스·시크릿 가드 공개, 7~8월은 설계 문서, 9~10월은 운영화·자동화·검증 강화로 진화했다.
2. 현재도 재사용 가능한 궤적은 “범위 고정 → preimage/lease 보호 → RED 재현 → 최소 수정 → 동일 GREEN → 증거/미실행 분리”다.
3. 격리 대상은 대량 자동 스냅샷을 성과 지표로 쓰는 것, 기본 경로의 heavy counter-evidence, 그리고 사유 없는 opt-in 회귀다.

## 검증 범위와 한계

- 기준 커밋: brief의 pinned baseline `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`. 관측 HEAD는 `5480d61e96ed379128110bacc288002d1b5d8017`이며 `git merge-base --is-ancestor d325a1e2... HEAD -> exit 0`으로 d325가 ancestor임을 확인했다. HEAD는 d325보다 2커밋 앞서 있고, 이 보고서의 핵심 파일 중 `scripts/run_verified_command.py`만 fsync 내구성 추가로 바뀌었다.
- Git 읽기: `git log --since=2026-05-01 --until=2026-10-31T23:59:59 --format ... --name-only -> exit 0`, 총 525커밋/16,479 file-row.
- 저널 읽기: `data/agent-handoff/codex-autonomy/*/journal.json`만 파싱한 로컬 읽기. 2026-05..10 시작 시각 기준 2,356건.
- 분석/증거 모드이므로 제품·스크립트를 수정하지 않았고 Gradle, 서버 재시작, 유료 API, 브라우저 검증은 실행하지 않았다.

## 1. Git 커밋의 실측 진화

| 월 | 커밋 | file-row | 해석 |
|---|---:|---:|---|
| 2026-05 | 0 | 0 | 이 저장소의 분석 구간 내 활동 없음 |
| 2026-06 | 6 | 3,011 | `01122deb` publish secret guard, 정제 소스 스냅샷 게시 |
| 2026-07 | 10 | 12 | 전부 설계/계획 문서: counter-evidence, artifact-cost, conversation-first, scoped instructions, STAPS proof |
| 2026-08 | 2 | 2 | owned runtime browser restart 설계/계획 2건 |
| 2026-09 | 406 | 7,076 | 241건 obsolete 제거 + 113건 snapshot part + 42건 remaining owned = 396건(97.5%)이 대량 정리성 커밋; 실질 비대량 커밋은 10건 |
| 2026-10 | 101 | 6,378 | Devin wave 계열 54건, 자동 올리기 24건, fix 14건; 검증 보조와 테스트 비용 절감이 본격화 |

**읽기 주의.** 커밋 수 자체는 생산성이 아니다. 9월은 97.5%가 대량 정리/스냅샷이라 원인-결과 추적이 흐려지고, 10월 자동 올리기 24건도 같은 오염원이다. 재사용 가능한 단위는 커밋 수가 아니라, 검증 가능한 메커니즘과 저널에 남은 실패 대응이다.

비대량 9월 커밋의 핵심은 다음 네 축이다.

1. **개인 메모리/Focus 실험의 운영화**: `50f08303`은 raw 대화 자동 저장을 끄고 owner-scoped selected memory를 도입했으며, 현재도 `FocusMemoryService`는 “opt-in, owner-scoped”와 자동 인덱싱 금지를 선언한다(`main/java/com/example/lms/assist/FocusMemoryService.java:22`). 저장은 확인·revision·tier 검증 후 수행하고(`FocusMemoryService.java:120-132`), embedding 실패 시 fact를 authoritative로 유지한 채 lexical/local-graph fallback을 명시한다(`FocusMemoryService.java:134-139`).
2. **GPU/공급자 실패의 분류**: `577cb7d7` 이후 현재 helper는 timeout·침묵·power-limit을 한 번 분류하고 local retry를 상한으로 묶는다(`scripts/gpu_power_fallback.py:1-10`). power/driver/OOM/GPU-loss는 local 재시도 금지 집합이다(`scripts/gpu_power_fallback.py:61-64`).
3. **커밋 경로 수렴**: `ba2c9fe9` 이후 현재 helper는 owned-path add+scan+commit, foreign staged 보존, dry-run plan을 명시한다(`scripts/agent_git_vibe_commit.py:10-18`). push 금지와 foreign unstaging 금지도 계약에 있다(`scripts/agent_git_vibe_commit.py:26-27`).
4. **웹/제품 seam 연결**: `7efc11e9`의 RuleBreak MVC 등록은 현재도 interceptor가 있으면 `/**`에 등록하고 없으면 `bean_absent`로 fail-soft 한다(`main/java/com/example/lms/config/WebMvcConfig.java:60-72`).

## 2. 초기 codex-autonomy 저널 실측

| 구분 | 2026-09 | 2026-10 | 합계 |
|---|---:|---:|---:|
| journal.json | 384 | 1,972 | 2,356 |
| result=verified | 270 | 779 | 1,049 |
| result=partial | 61 | 1,060 | 1,121 |
| result=blocked | 9 | 73 | 82 |
| result=superseded | 39 | 29 | 68 |
| result=abandoned/none | 5 | 31 | 36 |

이벤트 합계는 report 2,702, plan 2,241, change 2,196, verify 2,168, hold 535, recovery 101, external-change 91, lease_conflict 85, preserve 53, lease_reclaim 29다. 저널 단위로는 verify가 1,523건(64.6%), hold 398건(16.9%), external-change 82건(3.5%), recovery 76건(3.2%), lease_conflict 72건(3.1%)에서 한 번 이상 나타났다.

9월 verified 비율은 70.3%(270/384), 10월은 39.5%(779/1,972)로 낮아졌지만, 같은 기간 저널 수는 5.1배로 늘었고 partial이 1,060건이다. 이 수치만으로 “품질 악화”라고 단정할 수는 없다. 더 많은 병행 작업과 더 엄격한 증거 요구가 partial/hold를 가시화했을 가능성이 있으므로, 이 보고서는 성공률보다 반복된 실패 유형과 대응 메커니즘을 분리한다.

## 3. 현재 HEAD에도 유효한 재사용 궤적

### R1. 저널은 지도이지 증명이 아니다 — scope/preimage/secret 거부가 먼저

초기 `work-ledger-setup`은 기존 체크포인트·lease는 있으나 canonical status/per-task journal이 없다는 공백을 기록하고(`data/agent-handoff/codex-autonomy/work-ledger-setup-5dd9b8c1/journal.json:18-21`), journal/skill/status 문서를 추가한 뒤 verify/report를 남겼다(`work-ledger-setup-5dd9b8c1/journal.json:24-40`). self-test는 `.env`, `../outside.md`, `.secrets/providers.json` begin 거부를 확인했고(`work-ledger-probe-440a6932/journal.json:17-20`), rollback/postimage-drift/credential-path refusal까지 temp 파일에서 검증했다(`work-ledger-probe-440a6932/journal.json:23-35`).

현재 구현도 같은 궤적을 유지한다. checkpoint begin은 target 30개 이하·중복 금지·checkpoint overlap 금지·credential path 보호·preimage hash를 강제한다(`scripts/codex_work_checkpoint.py:1569-1587`). secret match는 값을 출력하지 않고 file:line만 보고한다(`scripts/codex_work_checkpoint.py:1392-1399`).

**재사용 규칙:** 어떤 수정이든 저널/lease/preimage부터 묶고, credential path는 첫 gate에서 거부한다. 저널 문장은 증거가 아니라 다음 검증 지점이다.

### R2. lease 충돌은 강제 해제가 아니라 분류·비겹침 진행·1회 요청이다

초기 lease autoflow 저널은 3개 owner와 4개 파일 충돌을 `await_release`로 기록했고(`lease-conflict-autoflow-fdfa62a5/journal.json:34-41`), 도구/테스트는 9/9+13/13으로 검증됐지만 문서 편집은 외인 lease 때문에 pending으로 남겼다(`lease-conflict-autoflow-fdfa62a5/journal.json:45-61`).

현재 구현은 live lease를 절대 강제 해제하지 않고, stale도 시간 분류일 뿐 회수 권한이 아니라고 명시한다(`scripts/lease_conflict_autoflow.py:14-18`). live owner에게는 task dir의 `LEASE_RELEASE_REQUEST.md` 하나만 두고, 동일 충돌 지문당 1회만 보고한다(`scripts/lease_conflict_autoflow.py:19-22`).

**재사용 규칙:** lease는 “기다림/분기/회수” 상태 기계로 다루고, 겹치는 파일은 덮지 않는다. 비겹침 부분만 진행한 사실과 pending 잔여를 분리해 보고한다.

### R3. 외부 변경/head drift를 발견하면 덮지 않고 부분 성공으로 분리한다

Nova Focus 작업은 AGENTS.md가 seal 전에 clobber되고 seal 후에도 concurrent task가 다시 편집하는 postimage-drift를 관찰했지만 덮어쓰지 않았다(`nova-focus-guidance-digest-18d8d8fd/journal.json:23-27`). 이후 concurrent write가 보존한 블록을 확인하고 나머지 cycle을 verified로 닫았다(`nova-focus-guidance-digest-18d8d8fd/journal.json:30-38`).

**재사용 규칙:** preimage/postimage가 다르면 소유권 주장을 멈추고 foreign write를 보존한다. “내가 고친 부분”과 “외부가 이미 고친 부분”을 나누는 것이 성공이다.

### R4. RED→GREEN은 같은 테스트/같은 파일 해시로만 주장한다

XML footer 작업은 동일 2-method RED exit1을 GREEN exit0으로 바꾸고, test file SHA가 RED/GREEN 동안 변하지 않았음을 기록했다(`xml-footer-truth-20261025-c0837cfa/journal.json:30-37`). retained XML audit은 통과했지만 runtime18180은 의도적으로 NOT_RUN이라 전체는 PARTIAL로 남겼다(`xml-footer-truth-20261025-c0837cfa/journal.json:40-59`).

GPU citation 작업도 Gradle exit 0인데 split XML이 없는 실행을 GREEN으로 인정하지 않고 rollback 후 설정을 고쳤다(`gpu-citation-release-0924-fa30a195/journal.json:51-57`). 최종 보고는 focused 94/94와 full XML 11,449건 중 114 fail을 함께 적고, 전체 GPU goal 미완료를 유지했다(`gpu-citation-release-0924-fa30a195/journal.json:60-70`).

**재사용 규칙:** exit 0, XML 존재, 선택한 테스트 수, fresh XML, runtime 증거는 서로 다른 단계다. 하나가 없으면 PASS 범위를 줄이지 않고 대체하지 않는다.

### R5. 스캐너 false positive는 우회하지 않고 좁은 lexical 규칙과 regression test로 고친다

GPU citation 저널은 checkpoint scanner의 secret-pattern이 production patch를 막았지만 quoted literal이 없다는 사실을 확인하고(`gpu-citation-release-0924-fa30a195/journal.json:24-30`), `normalizeUserQueryKeyword(matcher.group())` 하나만 mask하는 lexical rule로 범위를 좁혔다(`gpu-citation-release-0924-fa30a195/journal.json:31-41`). 첫 시도 실패는 rollback했고, 재적용 후 7개 scanner suite 72 tests를 통과했다고 기록했다(`gpu-citation-release-0924-fa30a195/journal.json:43-49`).

현재 staged guard도 pathHash와 rule만 반환하고 값은 노출하지 않으며(`scripts/git_staged_guard.py:198-207`), index가 scan 중 바뀌면 실패한다(`scripts/git_staged_guard.py:200-202`).

**재사용 규칙:** 보안 스캐너를 끄지 말고, syntax와 credential literal을 구분하는 최소 예외만 테스트와 함께 둔다.

### R6. 대량 저널은 metadata-first로 읽고, 도구 추천은 실행으로 위장하지 않는다

10월 `8a90ef79`의 수정은 현재 코드에 남아 있다. journal metadata는 `events` 본문 직전까지만 읽고 byte budget 초과를 `journal-metadata-budget`으로 실패시킨다(`scripts/codex_parallel_lib.py:154-179`). preflight의 toolSelection은 한 개의 explicit task purpose만 사용하고 tool/skill/MCP를 실행하지 않으며 `NOT_RUN` 상태를 유지한다(`scripts/codex_parallel_preflight.py:271-300`).

**재사용 규칙:** 조회 비용과 실행 권한을 분리한다. 추천은 항상 advisoryOnly/NOT_RUN으로 표시한다.

### R7. 프로세스와 handoff는 unknown을 dead/alive로 뭉개지 않는다

현재 `pid_alive`는 True/False/None 삼态이고 access-denied를 죽음으로 위장하지 않는다(`scripts/run_verified_command.py:563-579`). handoff resume pair는 card와 packet을 stage한 뒤 packet receipt를 마지막에 publish하고 실패하면 card를 rollback한다(`scripts/work_journal.py:950-985`).

**재사용 규칙:** 생존/종료/조회불가를 분리하고, 인계 카드와 수신증의 원자성을 지킨다. unknown 상태에서 강제 종료하지 않는다.

### R8. runtime restart는 검증 선행, 외인 프로세스 보존, provenance 후속이다

8월 설계(`7075e425`)는 verification 전에 runtime을 멈추지 않고, 외인 listener를 죽이지 않으며, browser 성공이 provider/전체 챗봇 correctness를 증명하지 않는다고 규정했다. 현재 listener는 verification 실패 시 `mutationAllowed=false`와 `fix_verification_before_runtime_cleanup`을 반환하고(`scripts/chat_ui_vibe_listener.ps1:376-393`), fresh provenance 실패를 별도 `fresh-runtime-provenance-failed`로 보고한다(`scripts/chat_ui_vibe_listener.ps1:641-657`). 최종 출력에는 fresh `browserTargetUrl`이 포함된다(`scripts/chat_ui_vibe_listener.ps1:694-712`).

**재사용 규칙:** 서버 재기동은 compile/readiness/ownership/provenance/browser를 한 단계씩 분리하고, 어느 단계가 PASS인지 끝까지 유지한다.

## 4. 격리/보류해야 할 실험 또는 실패 모드

### Q1. heavy counter-evidence family를 기본 경로로 부활시키지 않는다

보관된 retrieving skill은 decision-changing gap과 hardBudget이 있을 때만 RUN하고, exactly three orthogonal query slots를 요구한다(`data/agent-archive/skills/demo1-retrieving-counter-evidence/SKILL.md:15-20`, `:51-66`). weak signal은 verdict를 만들지 않는다(`data/agent-archive/skills/demo1-retrieving-counter-evidence/SKILL.md:68-77`). 그러나 현재 router는 `counter-evidence`를 기본 경로에서 잠그고(`docs/agents-rules/DEMO1-VIBE-SKILL-ROUTER.md:3-4`), deep lane signal이 없으면 자동 승격도 하지 않는다(`docs/agents-rules/DEMO1-SKILL-PERFORMANCE-TIERING.md:41-47`).

**판정:** 세 쿼리·hardBudget·weak signal 분리는 재사용하되, multi-skill heavy pipeline 자체는 명시적 deep lane에서만 연다.

### Q2. 대량 자동 스냅샷은 근거가 아니라 회귀 위험이다

9월 406커밋 중 396커밋(97.5%)이 대량 정리/스냅샷 계열이다. 10월에도 자동 올리기 24건이 있다. 특히 `847d3238`는 9/26에 Focus cloud embedding을 `matchIfMissing=false`로 바꿨지만, 10/12 `44129297 chore: 자동 올리기`는 사유 없는 diff에서 다시 `true`로 바꿨다. 현재도 `matchIfMissing=true`이고(`main/java/com/example/lms/config/FocusMemoryEmbeddingConfig.java:24-32`), application.yml 기본값도 true다(`main/resources/application.yml:16-18`). 게다가 9/26 regression test였던 `src/test/java/com/example/lms/assist/FocusMemoryApiFallbackTest.java`는 현재 HEAD에 없다.

**판정:** cloud-by-default가 의도된 후속 결정인지, auto-upload 회귀인지 현재 증거만으로는 확정할 수 없다. 어느 쪽이든 regression guard가 없으므로 quarantine급 리스크로 본다.

### Q3. 긴 시간 예산과 대형 설계 문서를 그대로 목표로 쓰지 않는다

7월 STAPS 설계는 9시간 evidence budget, request-proof, SUPPORT/FALSIFY/NEUTRAL packet을 실험했다. 그중 유효한 것은 count/hash-only proof, `evidence_needed` 유지, raw proof 비저장, runtime proof와 browser 보조 증거 분리다. 반대로 고정 시간 예산 자체와 대형 packet 중첩은 현재의 bounded/advisory 계약과 맞지 않아 quarantine한다.

### Q4. “테스트 추가” 자체가 영구 보호는 아니다 — 삭제/대체 여부를 같이 본다

`4150b282`는 Jev red-team counterexample 13건을 pinned했지만, 해당 파일은 현재 HEAD에 없다. 현재에는 budget_skip 계열의 다른 코드/테스트가 남아 있으므로 단순 복원이 아니라, 어떤 invariant가 현재 어느 테스트로 이전됐는지 대조한 뒤 필요한 것만 되살려야 한다.

## 5. actionable patch/design findings

1. **AF-1 Focus cloud embedding gate 재고정(최우선).** 9/26 opt-in false → 10/12 auto-upload true → 현재 `matchIfMissing=true`+yml 기본 true+회귀 테스트 부재다. 의도가 cloud-by-default라면 사용자 결정/문서와 bean 등록·미등록·dummy credential no-call 테스트를 추가하고, 아니라면 `matchIfMissing=false`와 yml false로 되돌려야 한다. 근거: `FocusMemoryEmbeddingConfig.java:24-32`, `application.yml:16-18`.
2. **AF-2 auto-upload 계열 commit에는 blast-radius와 Reason/Verify/Constraint를 강제한다.** 이미 helper는 selected path, foreign staged 보존, dry-run, scan을 지원한다(`agent_git_vibe_commit.py:381-455`). 설계안은 이 경로 외 대량 자동 올리기를 quarantine하고, 50파일 이상 또는 test 삭제가 있는 스냅샷은 별도 리뷰 없이 commit하지 않는 것이다.
3. **AF-3 검증 수신증 계약을 통합한다.** exit code, selected tests, fresh XML path/count, runtime NOT_RUN, browser/provider 증거를 분리한 receipt schema를 만들고, XML-only/exit-only PASS를 거부한다. 근거 사례: `xml-footer-truth-20261025-c0837cfa/journal.json:30-59`, `gpu-citation-release-0924-fa30a195/journal.json:51-70`.
4. **AF-4 counter-evidence는 경량 계약만 재사용한다.** hardBudget, exactly-three slots, provenance dedupe, weak signal non-verdict를 현재 evidence debugging 계약에 옮기되, multi-skill family는 사용자가 명시하거나 deep-lane signal이 있을 때만 해금한다.
5. **AF-5 runtime/pid/handoff 상태를 채팅 실행 trace와 같은 모델로 맞춘다.** `unknown`을 dead로 읽지 않는 tri-state와 card+packet atomic publish는 이미 코드에 있다(`run_verified_command.py:563-579`, `work_journal.py:950-985`). 이 모델을 채팅 도구 실행·provider 호출에도 확장하면 empty/timeout/401/verification_insufficient를 같은 방식으로 구분할 수 있다.

## 6. NOT_RUN

- Gradle/compile/test: **NOT_RUN** — 분석/증거 모드이며 제품 코드 변경이 없다.
- server restart/18180/browser/live provider/paid API: **NOT_RUN** — 같은 이유.
- counter-evidence validator 또는 Jev/Focus regression test 실행: **NOT_RUN** — 현재 활성 파일 부재/scope 외이며, 본 작업은 분석 산출물만 허용된다.

스크랩출 0, 비밀 열람 0, 제품 테스트 diff 0, Gradle 0, 종료 후 lease 0.
