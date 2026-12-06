실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0.

# SOL 6.2 Thinking Session 1 — Codex Desktop·CLI·Git·Autonomy 경험 분석

## 1. 시기별 진화 비교

가장 재사용 가치가 높은 패턴은 **현재 소스와 작업 범위를 확인한 뒤, 가장 작은 검사를 실행하고, 그 검사가 증명한 단계까지만 완료로 기록하는 것**이다. 7월에는 이 원칙이 설계 문서에 나타났고, 9~10월에는 lease·저널·검증 CLI의 동작으로 구현됐으며, 12월에는 커밋과 검증 기록을 다음 작업에서 조회할 수 있게 됐다. 조회를 매번 전체 파이프라인으로 실행하면 비용이 크게 늘었다. 동일 HEAD의 실제 저장소 벤치마크에서 수락 검사 기준은 **10/12 → 12/12**로 개선됐고, 요청부터 검증까지 평균은 **201ms → 7,672ms**로 늘었다. [코퍼스 집계](<C:/AbandonWare/demo-1/demo-1/src/var/exp-absorb-uaw-20261206/baseline/empirical_session_corpus_summary.json:4>) · [Before/After 벤치마크](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/git-orch-20261130/benchmark-before-after.json:793>)

| 시기 | 성공한 접근 | 격리할 안티패턴 |
|---|---|---|
| **05~07월 초기 실험** · 16커밋 | `01122deb`는 출고 시점의 비밀 검사를 Git hook에 연결했다. `9aba076d`는 전역 공통 지침과 작업별 정본을 분리하는 설계를 남겼다. `bb7710e9`의 warm-path 설계는 신선한 정본이 있을 때만 bootstrap 감사를 생략하고, packet·final 검사는 유지했다. 이 시기의 직접 확인 범위는 hook 소스와 설계다. | 검증 단계의 이름이 같다는 이유로 preflight·packet·final을 상호 대체하거나, 이전 빌드의 요청 로그와 차원 호환 테스트로 현재 검색 품질을 판정하는 방식. `bb7710e9:docs/superpowers/specs/2026-07-12-artifact-cost-optimization-design.md:23`, `:69`. `ba93b4ff:docs/superpowers/specs/2026-07-29-staps-latent-tail-request-proof-design.md:44`, `:70`. |
| **08~10월 기능 누적·결합** · 509커밋 | 겹치는 작업 경로만 차단하고, 독립적인 읽기 검사는 계속했다. `8a90ef79`는 활성 저널 메타데이터 읽기에 한도를 뒀고, `7178531f`는 PID 관측과 인계 파일 발행을 강화했다. `199be638`과 `c0e11b6b`는 제품 코드 대신 테스트 비용을 줄이는 변경을 담았다. 커밋 제목에 기록된 시간은 각각 **69→34초**, **51→30초**이며 이번에 재측정하지 않았다. [활성 저널 선별](<C:/AbandonWare/demo-1/demo-1/src/scripts/codex_parallel_lib.py:572>) · [겹치는 쓰기 범위 검사](<C:/AbandonWare/demo-1/demo-1/src/scripts/test_codex_parallel_preflight.py:44>) | lease 충돌을 전체 작업 중단으로 확대하거나, 반대로 로컬 PASS로 런타임 소유권 문제까지 덮는 방식. 실행 파일의 종료 코드나 과거 XML만으로 테스트 통과를 판정하는 방식도 같은 오류를 낳았다. [런타임 HOLD 저널](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/codex-autonomy/codex-friction-live-followup-20261011-01a129be-02/journal.json:47>) · [XML 판정 저널](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/codex-autonomy/xml-footer-truth-20261025-c0837cfa/journal.json:32>) |
| **11~12월 정립** · 375커밋 | `a42736ba`는 구조화된 Git 경험과 소스 신선도 조회를, `2fc0a09c`는 크기 제한이 있는 인계와 시작 요약을, `f8d89568`은 동일 HEAD의 6-KPI 비교를 추가했다. `trace-restore-json-owner-1c1aca9f`에는 소유권 단언 RED와 후속 GREEN이 각각 남아 있다. [세 커밋의 통합 저널](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/codex-autonomy/git-orch-experience-cycle-2560e39c/journal.json:34>) · [소유권 회귀 저널](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/codex-autonomy/trace-restore-json-owner-1c1aca9f/journal.json:18>) | 오래된 검증 결과를 현재 근거로 승격하거나, 좁은 조회 하나로 끝날 작업에서 여러 도구의 콜드 경로를 매번 순차 실행하는 방식. 집계가 수집한 구조화 trailer 커밋은 **3개**로, 정립기 375커밋 전반의 관행으로 일반화하기에는 근거가 제한적이다. [집계 trailer 표본](<C:/AbandonWare/demo-1/demo-1/src/var/exp-absorb-uaw-20261206/baseline/empirical_session_corpus_summary.json:184>) |

**코퍼스 범위.** 집계 HEAD와 조회한 HEAD는 `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`로 일치했다. 다만 `dot_tool_pick.py`, `AnswerExecutionTrace.java`, `chat-progress-view.js`에서 HEAD 대비 작업트리 차이가 확인됐다. 아래 개선 지점의 소스 앵커는 읽은 작업트리 기준이다. Autonomy의 **4,897은 작업 디렉터리 수**, **4,449는 파싱된 저널 수**다. 결과는 `verified` 1,938, `partial` 1,951, `blocked` 122, `superseded` 82, `abandoned` 24, `none` 332였다. `closed` 4,117은 상태 집계이며, `verify` 이벤트의 PASS 1,114·FAIL 94는 문자열 집계다. 혼합 이벤트에서 PASS가 먼저 매칭되고, 월 집계는 `updatedAtUtc`까지 대체 필드로 사용한다. 따라서 월별 성공률이나 에이전트별 효과는 이 집계로 산출할 수 없다. [저널 집계](<C:/AbandonWare/demo-1/demo-1/src/var/exp-absorb-uaw-20261206/baseline/empirical_session_corpus_summary.json:242>) · [수집 코드](<C:/AbandonWare/demo-1/demo-1/src/var/exp-absorb-uaw-20261206/scripts/collect_session_corpus.py:99>)

## 2. 8단계 재사용 경험 8건과 격리 반례 5건

각 항목의 ①~⑧은 **문제 상황 → 부족했던 초기 정보 → 전략·도구 선택 → 중간 결과 확인 → 오류 복구·전략 전환 → 최종 검증 → 현재 유효성 → 재사용 조건 / 비재사용 조건** 순서다.

### 재사용 경험 8건

**S1. 변경 내용의 출고 시점에 비밀 검사를 연결 — `01122deb`**

① 출고 전에 민감한 파일과 값의 유입을 차단해야 했다. ② 사람이 로컬에서 한 검사가 실제 출고 시점에도 실행되는지 불명확했다. ③ pre-commit과 pre-push에서 공통 PowerShell 검사기를 호출했다. ④ 두 진입점이 검사 모드를 각각 전달한다. ⑤ PowerShell 실행기가 없으면 hook이 실패를 반환한다. ⑥ 당시 hook 연결과 실패 분기를 Git 객체에서 확인했다. ⑦ 현재 코드에는 staged blob과 예상 경로·인덱스를 검사하는 진입점이 있다. ⑧ **재사용**할 때는 검사 결과를 실제 출고 대상에 묶는다. **비재사용** 조건은 오래된 hook 존재나 작업트리 검사만으로 현재 staged blob 통과를 주장하는 경우다. `01122deb:.githooks/pre-commit:7`, `01122deb:.githooks/pre-push:7` · [현재 staged 검사](<C:/AbandonWare/demo-1/demo-1/src/scripts/git_staged_guard.py:173>)

**S2. 경로가 겹치는 쓰기만 멈추는 lease — `agent-scope-lease-tool-9e94f122`, `8a90ef79`**

① 공유 작업트리에서 여러 작업의 편집이 충돌할 수 있었다. ② 작업이 활성 상태인지, 대상 파일이 겹치는지, 누가 소유하는지 확인할 정보가 부족했다. ③ 경로 기반 manifest와 충돌 검사를 사용했다. ④ 저널은 scope lease·work journal 검사와 skip을 함께 기록했다. ⑤ postimage 또는 소유권이 불확실한 경로는 HOLD로 남겼고, 후속 preflight는 활성 저널을 제한된 메타데이터로 선별했다. ⑥ 저널은 `verified`로 닫혔으며 보고 이벤트에 9개 테스트가 기록됐다. ⑦ 현재 preflight 테스트에도 겹치는 쓰기 경로만 차단하는 사례가 있다. ⑧ **재사용** 조건은 정확한 경로와 살아 있는 소유권이다. **비재사용** 조건은 저널 제목·오래된 heartbeat만으로 다른 작업의 lease를 해제하거나 작업 전체를 차단하는 경우다. [작업 저널](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/codex-autonomy/agent-scope-lease-tool-9e94f122/journal.json:39>) · [충돌 회귀 테스트](<C:/AbandonWare/demo-1/demo-1/src/scripts/test_codex_parallel_preflight.py:44>)

**S3. 실행 보류 중에도 운영 상태의 읽기 전용 검사를 완료 — `codex-friction-board-readonly-audit-20261011-01a129be-05`**

① 상위 마찰 개선 작업의 런타임 경로가 보류됐다. ② 운영 보드에 대기 대상이 실제로 존재하는지 별도 근거가 필요했다. ③ 보드의 읽기 전용 상태 검사를 독립 실행했다. ④ 세션 **16개**, 대기 대상 **0개**를 관측했다. ⑤ 재시도나 방송 변경 없이 이 검사 범위에서 판단을 마쳤다. ⑥ 영수증은 `exit=0`, `PASS`, `readOnly=true`, `broadcastUnchanged=true`를 기록했다. ⑦ 읽기 검사와 상위 런타임의 상태를 따로 기록하는 방식은 현재도 유효하다. ⑧ **재사용**할 때는 동일한 관측 범위에만 PASS를 부여한다. **비재사용** 조건은 보드 PASS를 문제 제품 경로의 복구나 상위 런타임 수락으로 해석하는 경우다. [읽기 전용 영수증](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/codex-autonomy/codex-friction-board-readonly-audit-20261011-01a129be-05/readonly-proof.json:4>)

**S4. 실행 상태와 인계 산출물을 검증한 뒤 발행 — `7178531f`**

① 검증 명령 중단과 인계 발행 실패가 겹치면 수신자가 불완전한 파일을 신뢰할 수 있었다. ② PID 생존 여부와 인계 카드의 최종 해시가 확정되지 않았다. ③ PID 판정을 세 상태로 다루고, 기록 잠금과 원자적 인계 발행을 적용했다. ④ 쓰기 전에 카드와 예산을 검사하고, 영수증을 카드 SHA-256에 연결한다. ⑤ PID 상태가 불명확하거나 발행 전 검증이 실패하면 기존 산출물을 바탕으로 복구할 수 있게 한다. ⑥ 커밋의 구현과 카드 해시 및 발행 실패에 대한 회귀 단언을 확인했다. ⑦ 현재 소스에도 발행 전 검사와 영수증 결합이 남아 있다. ⑧ **재사용** 조건은 정확한 작업 ID와 읽을 수 있는 산출물이다. **비재사용** 조건은 PID 숫자나 카드 문자열만으로 완료 또는 인계 수락을 판정하는 경우다. [PID 판정](<C:/AbandonWare/demo-1/demo-1/src/scripts/run_verified_command.py:563>) · [인계 발행](<C:/AbandonWare/demo-1/demo-1/src/scripts/work_journal.py:1183>) · [카드 해시 단언](<C:/AbandonWare/demo-1/demo-1/src/scripts/test_work_journal_resume_outputs.py:170>)

**S5. 트레이스 복원 권한을 정확한 요청 형태로 재현 — `trace-restore-json-owner-1c1aca9f`**

① 트레이스 JSON 복원 요청에 올바른 세션 소유권 판정이 필요했다. ② 일반 소유자·비소유 관리자·소유 관리자의 응답을 동일 엔드포인트에서 확인할 근거가 부족했다. ③ `/api/chat` 복원 테스트에서 실제 호출 형태와 `json` 옵션을 고정했다. ④ 단언 RED 로그에서 **1개 테스트 실행 및 빌드 실패**를 확인했다. ⑤ 정확한 JSON 접근 조건을 좁혀 수정하고 같은 표면을 재검사했다. ⑥ 저장된 GREEN 로그는 `BUILD SUCCESSFUL`이며, 현재 테스트에 세 주체의 호출 단언이 있다. ⑦ 소유권 회귀 패턴은 유효하다. 영수증의 범위는 당시 테스트 빌드다. ⑧ **재사용** 조건은 동일 엔드포인트·응답 형식·소유권 조합이다. **비재사용** 조건은 HTML 검사나 저장된 Gradle GREEN으로 현재 공개 `/chat`의 브라우저 동작까지 판정하는 경우다. [RED 로그](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/codex-autonomy/trace-restore-json-owner-1c1aca9f/auth-red-assertion.log:27>) · [GREEN 로그](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/codex-autonomy/trace-restore-json-owner-1c1aca9f/auth-green.log:31>) · [현재 회귀 단언](<C:/AbandonWare/demo-1/demo-1/src/src/test/java/com/example/lms/api/ChatApiMobileRestoreAndSearchFlagTest.java:255>)

**S6. 커밋·저널을 소스 신선도 우선으로 조회 — `a42736ba`, `git-orch-experience-cycle-2560e39c`**

① 이전 해결책을 찾으려면 Git과 세션 이력을 반복해서 훑어야 했다. ② 과거 수락 근거가 어떤 파일과 커밋에 묶였는지 알기 어려웠다. ③ `Pattern`, `Failed-Approach`, `Acceptance`, `Follow-Up`을 커밋에 붙이고 읽기 전용 `commit-experience`와 `recall()`로 조회했다. ④ 순위는 신선도, 경로 겹침, 키워드, 시각 순이고 응답 크기는 UTF-8 기준으로 제한된다. ⑤ `drifted`·`deleted`를 제외할 수 있고, `unknown`은 현행 재확인이 필요한 후보로 취급한다. ⑥ 당시 통합 저널은 `verified`이며 이번에 비밀 제거 **6개 테스트**와 부정적 수락 문구 **4개 메모리 검증**이 통과했다. ⑦ `verified` 플래그의 입력에는 trailer 문구와 저널 결과가 포함된다. 현재 수락 여부는 연결된 소스와 검증 영수증으로 확인한다. ⑧ **재사용** 조건은 일치하는 경로·커밋·검증 표면이다. **비재사용** 조건은 drift, 근거 없는 키워드 일치, trailer 문구 단독 판정이다. [소스 신선도 판정](<C:/AbandonWare/demo-1/demo-1/src/scripts/codex_git_inspect.py:645>) · [회상 순위](<C:/AbandonWare/demo-1/demo-1/src/scripts/git_experience_recall.py:211>) · [통합 저널](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/codex-autonomy/git-orch-experience-cycle-2560e39c/journal.json:58>)

**S7. 문맥 압축 뒤에도 실패·보류·남은 수락 조건을 복원 — `2fc0a09c`**

① 에이전트 교체 때 이력 재독해가 늘고 이미 실패한 접근이 반복됐다. ② 수신자에게 원래 목표, 검증 근거, 실패 접근, 남은 수락 조건이 필요했다. ③ Devin 인계에는 **1,200자** 한도, Codex Code Mode에는 **900바이트** 한도를 두고 구조화된 요약을 사용했다. ④ 문자 수와 실제 stdout 바이트를 각 경계에서 검사한다. ⑤ Windows CRLF 확장을 예산에 반영하고 401/403/429는 재전송 금지 사유로 보존한다. ⑥ 통합 저널에 수락이 기록됐고 벤치마크 실제 저장소의 Code Mode 최대 크기는 **1,125→265바이트**였다. ⑦ 현재 소스에 두 한도와 출력 경계 처리가 있다. ⑧ **재사용** 조건은 원래 작업 ID·근거·미완료 항목이 보존되는 인계다. **비재사용** 조건은 축약 중 HOLD 사유가 사라지거나, 기존 실행 상태가 미확정인데 새 실행을 등록하는 경우다. [Devin 인계 빌더](<C:/AbandonWare/demo-1/demo-1/src/scripts/devin_context_reset_plan.py:459>) · [CRLF 예산](<C:/AbandonWare/demo-1/demo-1/src/scripts/codex_turn_start_cli.py:995>) · [실제 컨텍스트 크기](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/git-orch-20261130/benchmark-before-after.json:828>)

**S8. 동일 HEAD에서 수락률과 지연을 함께 비교 — `f8d89568`**

① 회상 도입의 효과를 Git 호출 감소만으로는 판단할 수 없었다. ② 실제 I/O·지연과 합성 반례의 효과가 각각 필요했다. ③ 전후 HEAD와 6개 KPI를 기록하고 실제 저장소와 합성 케이스를 별도 실행했다. ④ 실제 4건에서 경험 재사용 **0→4건**, Git 호출 **12→4**, 검색 호출 **8→8**, 문맥 **5,082→4,242바이트**가 관측됐다. ⑤ 평균 지연이 **201→7,672ms**로 늘어 상시 적용의 근거가 약해졌다. ⑥ 실제 수락 기준 **10/12→12/12**와 양쪽 재작업 **0/4**가 한 영수증에 남았다. 합성 재작업 **4/6→0/6**은 그 fixture의 결과다. ⑦ 실험 방법은 현재 재사용할 수 있고, 측정값은 당시 HEAD `4ef209ec`에 귀속된다. ⑧ **재사용** 조건은 같은 입력·기준·HEAD로 콜드와 웜을 비교할 때다. **비재사용** 조건은 합성 결과를 실제 처리량 개선으로 옮기거나 작은 표본으로 운영 지연을 예측하는 경우다. [벤치마크 HEAD](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/git-orch-20261130/benchmark-before-after.json:4>) · [실제 KPI](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/git-orch-20261130/benchmark-before-after.json:793>) · [합성 KPI](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/git-orch-20261130/benchmark-before-after.json:1811>)

### 격리 반례 5건

**F1. 이전 빌드 요청과 shape 검사를 현재 검색 품질에 대입 — `ba93b4ff`**

① STAPS latent-tail 품질을 확인하려 했다. ② 현재 소스와 요청의 연결, 실제 차원과 검색 품질 측정이 부족했다. ③ 문서에 과거 요청 해시와 slicing/padding 검사 근거가 있었다. ④ 해당 요청은 최신 소스 시각보다 앞섰고, 차원 검사의 범위는 shape 호환이었다. ⑤ 같은 요청 해시로 현재 빌드·인덱스·관측 단계를 결합하도록 설계를 바꿨다. ⑥ 현재 검색 품질에 대한 수락은 `evidence_needed`다. ⑦ 같은 증거 혼동은 `/chat`의 검색·인용 판정에도 적용된다. ⑧ **재사용**할 것은 요청 귀속 검사이며, **비재사용**할 것은 shape 검사나 이전 요청으로 품질을 보증하는 추론이다. `ba93b4ff:docs/superpowers/specs/2026-07-29-staps-latent-tail-request-proof-design.md:44`, `:70`, `:220`.

**F2. 로컬 PASS를 런타임 소유권 해결로 승격 — `codex-friction-live-followup-20261011-01a129be-02`, `codex-friction-blocked-audit-20261011-01a129be-04`**

① 마찰 수정 뒤 실제 런타임 수락이 남았다. ② 대상 런타임 쓰기 범위와 소유권이 확정되지 않았다. ③ 로컬 테스트와 lease 검사를 나눠 실행했다. ④ 로컬 **36개 테스트 `exit 0`**가 기록됐고 런타임에는 foreign owner HOLD가 남았다. ⑤ 실행 경로는 보류하고 보드 읽기 검사만 S3으로 완료했다. ⑥ 상위 후속 저널은 `partial`, 별도 차단 감사는 `blocked`다. ⑦ 좁은 범위의 PASS를 기록할 수 있는 상황에서도 상위 수락은 별도다. ⑧ **재사용** 조건은 소유 범위가 독립적인 검사이며, **비재사용** 조건은 로컬 종료 코드로 외부 런타임 수락을 확정하는 경우다. [로컬 검사와 HOLD](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/codex-autonomy/codex-friction-live-followup-20261011-01a129be-02/journal.json:33>) · [차단 판정](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/codex-autonomy/codex-friction-blocked-audit-20261011-01a129be-04/journal.json:17>)

**F3. 종료 코드와 XML footer로 실제 테스트 실행을 추정 — `xml-footer-truth-20261025-c0837cfa`**

① 실행기 출력에서 RED/GREEN을 판정해야 했다. ② 같은 실행·대상 suite에서 생성한 구조화 결과와 실제 실행 건수가 필요했다. ③ 종료 코드, footer, XML을 대조했다. ④ 저널에 `BASELINE_BLOCKED`와 `NO_TESTS`가 함께 기록됐다. ⑤ 현재 실행의 종료 결과와 신선한 범위 한정 XML, 0건 여부를 모두 검사하도록 판정 경계를 좁혔다. ⑥ 저널 최종 결과는 `partial`이다. ⑦ 현재 테스트도 `exit 0`이어도 XML이 없거나 요청 테스트가 0건이면 PASS를 차단한다. ⑧ **재사용**할 것은 실패 분류와 영수증 결합이며, **비재사용**할 것은 오래된 XML·footer·exit 0을 단독 증거로 쓰는 방식이다. [XML 저널](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/codex-autonomy/xml-footer-truth-20261025-c0837cfa/journal.json:32>) · [검증 실행기 회귀](<C:/AbandonWare/demo-1/demo-1/src/scripts/test_run_verified_command.py:52>)

**F4. 매 요청에 콜드 경험 조회 전체를 순차 실행 — `f8d89568`**

① 증거 재사용을 기본 경로에 넣으려 했다. ② 조회 자체가 추가하는 비용의 실측이 부족했다. ③ 실제 저장소 벤치마크에서 콜드 파이프라인을 포함해 비교했다. ④ Git 호출은 **8회 감소**했으나 도구 호출은 **0→25**, 평균 지연은 약 **38배**가 됐다. ⑤ 기본 경로에서는 작업의 판단을 바꾸는 조회부터 실행하고, 같은 턴에서 대상·HEAD·소스 지문이 같을 때 조회를 합치는 방향이 타당하다. ⑥ 과거 실측이 확인한 것은 지연 증가와 수락 기준 개선이다. 메모이제이션 절감률은 미측정이다. ⑦ 현재 선택기의 기본 경로를 설계할 때 적용 가능한 반례다. ⑧ **재사용**할 것은 전후 측정 방법이며, **비재사용**할 것은 저비용 요청에서 전체 파이프라인을 의무화하는 방식이다. [콜드 경로 실패 기록](<C:/AbandonWare/demo-1/demo-1/src/var/exp-absorb-uaw-20261206/baseline/empirical_session_corpus_summary.json:185>) · [실제 지연과 호출 수](<C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/git-orch-20261130/benchmark-before-after.json:794>)

**F5. 집계의 CLI 오류를 무활동 또는 0건으로 해석 — 코퍼스 HEAD `d325a1e2`, `codexFriction7d`**

① 기준 집계에서 7일 마찰 통계가 비었다. ② 데이터 부재와 수집기 실패를 구별할 진단이 필요했다. ③ 코퍼스 호출 인자와 CLI 파서를 직접 대조했다. ④ 호출은 `--incremental`을 넘기면서 `--tool-summary`를 빠뜨렸고 파서는 이 조합을 종료 코드 **2**로 거절한다. ⑤ `--tool-summary`를 포함하고 캐시 쓰기 옵션을 빼서 별도 제한 표본을 수집했다. ⑥ 새 실행은 **exit 0**, **1,897개 후보 중 48개**, **1,287건 관측**이었다. ⑦ 원본 JSON의 7일 항목은 실패 기록으로 남으며, 새 표본은 별도 관측이다. ⑧ **재사용** 조건은 실행 코드·측정 창·선택 한도를 함께 기록하는 경우다. **비재사용** 조건은 빈 stdout을 0으로 대체하거나 새 표본을 원본과 동일한 세션 집합으로 간주하는 경우다. [집계 호출](<C:/AbandonWare/demo-1/demo-1/src/var/exp-absorb-uaw-20261206/scripts/collect_session_corpus.py:209>) · [CLI 인자 검증](<C:/AbandonWare/demo-1/demo-1/src/scripts/codex_session_friction.py:1984>) · [원본 수집 실패](<C:/AbandonWare/demo-1/demo-1/src/var/exp-absorb-uaw-20261206/baseline/empirical_session_corpus_summary.json:1046>)

## 3. 도구 6분류, 실행 사이클, 제품 반영 지점

**측정 기준.** 14일 효율 감사의 본 표본은 **2,060개 후보 중 60개 파일**, 집계기의 사용 절차 전체에서는 **62개 관측·16개 잘림**이었다. `totals`는 **명령 1,476건, 실패 230건**, 별도 Desktop projection은 같은 기록 수에서 **실패 232건**을 보고했다. 14일 ROI는 60개 파일에서 **40개 도구 행, 1,652 호출, 243 실패**를 집계했다. 설정명과 이벤트 키를 부분 일치시키고 선언·완료 카운트의 최댓값을 쓰므로, 이 합계를 고유 실행 건수로 해석하기 어렵다. 7일 보완 표본의 결과는 **성공 1,083 / 실패 202 / 중립 2**, 판정 가능 1,285건 기준 실패율 **15.72%**다. 세 집계의 분모를 각각 유지해야 한다. [효율 감사](<C:/AbandonWare/demo-1/demo-1/src/var/exp-absorb-uaw-20261206/baseline/empirical_session_corpus_summary.json:310>) · [Desktop projection](<C:/AbandonWare/demo-1/demo-1/src/var/exp-absorb-uaw-20261206/baseline/empirical_session_corpus_summary.json:874>) · [ROI 귀속 코드](<C:/AbandonWare/demo-1/demo-1/src/scripts/codex_tool_roi_audit.py:205>)

| 분류 | 관측과 선택 기준 |
|---|---|
| **고빈도·고효율** | 범위가 명확한 PowerShell 조회 **204건 중 실패 12건**, Git **52건 중 실패 3건**. 이 비교에서 효율의 관측치는 명령 수준 실패 비중이다. 현재 파일·HEAD·해시처럼 확인할 사실이 하나일 때 이 경로를 우선한다. [명령군 집계](<C:/AbandonWare/demo-1/demo-1/src/var/exp-absorb-uaw-20261206/baseline/empirical_session_corpus_summary.json:448>) |
| **고빈도·저효율** | `rg` **684건 중 실패로 집계된 146건**, ROI `exec` **1,443건 중 239건**. 효율 감사에서 중복 문서 읽기 **23회**, 중복 스킬 읽기 **3회**, 출력 잘림 **75회**, 잘린 출력의 추정 토큰 **약 241만**을 관측했다. 동일 명령 반복 추가 호출은 **1회**, 동일 실패 연속 검출은 **0회**다. 우선 개선할 대상은 넓은 검색과 과출력, 잘못 잡은 경로·권한이다. 7일 표본의 `rg` 빈 결과 2건도 native no-match로 확증된 건은 0건이어서, 종료 코드만으로 분류를 바꾸면 오차가 생긴다. [출력·재독해 집계](<C:/AbandonWare/demo-1/demo-1/src/var/exp-absorb-uaw-20261206/baseline/empirical_session_corpus_summary.json:540>) · [빈 결과 판정](<C:/AbandonWare/demo-1/demo-1/src/scripts/codex_session_friction.py:344>) |
| **저빈도·고가치** | `codex_git_inspect.py` **2회**, `chat_patch_verify_cycle.py` **1회**. 전자는 소스 신선도·경로 확인, 후자는 빌드와 런타임 검증이 필요한 요청에서 가치가 있다. 둘 다 기존 선택기 항목이 있다. 저빈도의 원인이 선택기 누락이라는 근거는 없으므로, **대상 경로와 필요한 증거 단계가 주어졌을 때 올바른 하위 명령을 고르는 비율**을 개선 대상으로 삼는다. [Git 도구 선택](<C:/AbandonWare/demo-1/demo-1/src/scripts/dot_tool_pick.py:1275>) · [배포 검증 선택](<C:/AbandonWare/demo-1/demo-1/src/scripts/dot_tool_pick.py:227>) |
| **조건부** | `devin_sub` **4건·실패 0**, `openaiDeveloperDocs` **24건·실패 3**. 전자는 권한과 실행 가능성이 확인된 독립 작업에서, 후자는 OpenAI 공식 계약이 결정을 바꿀 때 선택한다. 템플릿·배정·상태·결과 호출이 각각 잡히므로 `devin_sub` 4건을 4건의 수락으로 계산할 수 없다. [공식 문서 도구 행](<C:/AbandonWare/demo-1/demo-1/src/var/exp-absorb-uaw-20261206/baseline/empirical_session_corpus_summary.json:1619>) · [Devin 도구 행](<C:/AbandonWare/demo-1/demo-1/src/var/exp-absorb-uaw-20261206/baseline/empirical_session_corpus_summary.json:1720>) |
| **중복** | ROI에서 `wait` **45회**, `wait_agent` **6회**. 별도 효율 집계에서 동일 셀 재폴링 **14회**가 있었다. 같은 실행 ID의 상태 확인을 모아 처리할 근거다. ROI의 `browser`·`computer-use` 중복 표시는 정책 플래그이며 두 도구 모두 표본 호출 **0**이었다. 웹과 네이티브 UI의 작업 표면을 기준으로 하나를 고른다. [대기 분해](<C:/AbandonWare/demo-1/demo-1/src/var/exp-absorb-uaw-20261206/baseline/empirical_session_corpus_summary.json:938>) · [중복 정책 판정](<C:/AbandonWare/demo-1/demo-1/src/scripts/codex_tool_roi_audit.py:252>) |
| **미가용** | 표본 설정상 `codex-engine`, `cua_repl` 등은 비활성·호출 **0**이었다. `awx-shared`, `deepwiki` 등의 활성·호출 **0** 상태는 연결 여부나 실가용성을 결정하지 못한다. 선택기는 설정 여부, 현재 세션 노출, 초기화·권한 확인을 단계별로 판단하고 확인된 대체 명령을 제시한다. [비활성·미관측 도구 행](<C:/AbandonWare/demo-1/demo-1/src/var/exp-absorb-uaw-20261206/baseline/empirical_session_corpus_summary.json:1081>) · [ROI 설정 판정](<C:/AbandonWare/demo-1/demo-1/src/scripts/codex_tool_roi_audit.py:48>) |

**재사용 실행 사이클.** 요청과 대상 경로 고정 → 현재 권한·소유권·가용 도구 확인 → 결정을 바꿀 경우에만 경로 지정 회상 → 가장 좁은 관측 실행 → 첫 실패 지점에서 다음 동작 결정 → 같은 요청·소스·실행 ID로 검증 → 수락된 범위만 기록 → 다음 작업에서 신선도를 다시 확인한다. 정상 빈 검색은 한 번 범위를 넓힐 수 있고, 권한 오류는 범위를 바로잡으며, 401/403/429는 재전송 없이 해당 실행의 종료 사유를 보존한다. 동시에 `closed`, exit 0, 테스트 PASS, 브라우저 확인, 최종 수락을 별개의 단계로 유지한다. [회상 입력과 경계](<C:/AbandonWare/demo-1/demo-1/src/scripts/git_experience_recall.py:275>) · [출력 제한 검색](<C:/AbandonWare/demo-1/demo-1/src/scripts/codex_safe_search.py:250>) · [인계 중단 사유](<C:/AbandonWare/demo-1/demo-1/src/scripts/devin_context_reset_plan.py:506>)

**`dot_tool_pick.py` 흡수 지점**

1. **기존 `pick()`에서 의도와 대상 경로를 함께 사용한다.** Git 현재 상태 조회는 `git-inspect`, 이전 실패와 해결 이력은 한도 있는 `git-experience-recall`, 통계는 1회 제한 실행의 `session-friction-audit`로 연결한다. 조사 범위가 불명확하거나 출력 잘림이 발생하면 `safe-search-triage`를 제공한다. 기본 조회에서 S8의 전체 벤치마크 파이프라인을 호출할 근거는 없다. [경험 조회 분기](<C:/AbandonWare/demo-1/demo-1/src/scripts/dot_tool_pick.py:356>) · [검색 분기](<C:/AbandonWare/demo-1/demo-1/src/scripts/dot_tool_pick.py:1191>) · [마찰 감사 분기](<C:/AbandonWare/demo-1/demo-1/src/scripts/dot_tool_pick.py:1252>)
2. **실행 전의 가용성 판정을 기존 `preflight`에 연결한다.** 현재 `primary-missing` 판정은 파일 부재를 표현한다. MCP나 네이티브 경로에서는 권한·연결·실행 관측의 부재를 사유로 돌려주고, 지원되는 `nextCommand`만 제시한다. ROI는 동등한 후보의 우선순위를 정하는 신호로 쓸 수 있다. 동일 턴에 재조회가 필요하면 HEAD, 대상 경로, 현재 파일 지문, 조회 한도가 일치할 때만 결과를 공유한다. 수락 기준은 **경로가 바뀌면 재조회**, **권한이 없으면 실행 안내를 생성하지 않음**, **동일 근거의 중복 읽기 감소**다. [기존 preflight 반환부](<C:/AbandonWare/demo-1/demo-1/src/scripts/dot_tool_pick.py:3660>)
3. **7일 집계 명령을 검증 가능한 레시피로 표준화한다.** `python -B scripts/codex_session_friction.py --tool-summary --json --days 7 --max-files 48 --tail-kib 1024`의 종료 코드와 필수 필드를 함께 검사한다. `exit 2`는 CLI 입력 오류, 성공한 빈 표본은 관측 0으로 각각 표시한다. 개선 전후에는 같은 표본의 출력 바이트·반복 호출·확인된 작업 수락을 비교한다. [CLI 계약](<C:/AbandonWare/demo-1/demo-1/src/scripts/codex_session_friction.py:1975>)

**AbandonWareAi `/chat` 흡수 지점**

1. **답변과 같은 턴에 속한 서버 이벤트를 트레이스에 반영한다.** 기존 `AnswerExecutionTrace`의 `tool.invoke.receipts`, `chat.execution.events.v1`, 누락 수, `attemptObserved`, `deliveryObserved` 필드를 출발점으로 삼는다. 요청 모델·선택 모델·관측 모델, 검색 시도·응답·채택 근거를 각각의 관측 상태로 렌더링한다. 도구가 선택됐어도 호출 영수증이 없다면 실행 배지를 만들 근거가 없다. [서버 트레이스 투영](<C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/dto/AnswerExecutionTrace.java:400>) · [진행·트레이스 표시](<C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat-progress-view.js:771>)
2. **복원과 격리 검사를 같은 수락 묶음에 둔다.** 기존 `ChatTraceMetaMessageRestorer`의 필드 허용 목록과 `turnId` 연결을 사용한다. 소유자가 새로고침 후 같은 답변의 실행 단계와 근거 그래프를 열 수 있는지, 다른 세션이나 턴의 이벤트가 섞이지 않는지를 검사한다. 첫 비교 케이스는 **검색 비활성**, **검색 실행 후 빈 결과**, **인용 근거 채택**, **provider 종결 실패**, **소유자 복원과 비소유자 접근**이다. 각 케이스에서 실행 이벤트, 최종 답변 상태, 복원 결과를 같은 턴의 영수증에 묶는다. [트레이스 복원](<C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/api/ChatTraceMetaMessageRestorer.java:146>) · [근거 그래프의 턴 검증](<C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat-evidence-graph.js:874>)

이번 읽기 전용 확인에서 7일 보완 집계는 `exit 0`, 비밀 제거 focused 테스트는 **6 passed**, 부정적 수락 문구의 원래 단언은 **메모리 입력으로 4/4 PASS**였다. 해당 4건을 원래 `tmp_path` fixture로 실행하는 검사는 읽기 전용 환경에서 임시 디렉터리 생성에 실패해 **NOT_RUN**으로 집계했다. 과거 Gradle·브라우저·provider 자료는 각 역사적 영수증의 범위로 인용했다.

LOOP_CHECKS: 9/10
