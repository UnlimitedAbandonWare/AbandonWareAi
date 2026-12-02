# 환경 doctor 구현 및 잔여 검증 감사 — PARTIAL

확인일: 2026-10-11. 초기 감사 Task: `envboot-completion-audit-20261011-dd939fbe`.
최종 복구·검증 Task: `envboot-final-recovery-20261011-389dd666`.
첨부 `PASTE_CODEX_env-bootstrap-doctor_20261011.txt`는 설계 참고 자료이며,
현재 로컬 소스·실행 결과·사용자 권한 범위를 구현 기준으로 사용했다.
환경 doctor의 기존 회귀 실행 근거를 아래처럼 정정했다. 관리자 로그인은
DEFERRED_SECURITY이며 원지시서 A1–A5의 완료 조건이 아니다.
현재 doctor의 기본 help/check/report는 후속 A2 단계에서 실제 실행·입력 해시로 확인했다.
W5 실제 제공자 상태 분류는 미완료다. 최종 복구에서 명시한
핵심 소스 21개의 compile 입력 안정성과 전체 wiki 검사를 추가 확인했다.

## 구현 범위

- `scripts/envboot/doctor.py`: check/fix/report, UTF-8 마지막 stdout JSON,
  exit 0 PASS / 1 FAIL / 2 WARN, 30초 전체/4초 fast probe 예산.
- `configs/envboot.yaml`: 소스 근거가 있는 49개 요구사항, fast BLOCKER 9개.
  Java 17, Gradle 8.7, Spring Boot 3.3.4, LangChain4j 1.0.1,
  doctor Python 최소 3.9. 제품 의존성 버전은 변경하지 않았다.
- `scripts/agent_preflight.py`: 기존 WARN 모드 doctor hook과 5초 timeout 유지.
- 수리는 `var/envboot` 생성과 명시적 uv tool 설치에 한정한다.
  상대/해석된 경로 모두에서 비밀 경로와 수리 폴더 alias를 검사한다.
- 이번 연속 감사에서 doctor의 provider 분기가 항상 NOT_RUN인 구현 누락을
  발견하고, 기존 apikit HTTP/분류/credential 이름을 재사용하는 opt-in 경로를 추가했다.
  새 서비스·제품 orchestration 계층을 추가하지 않았다.
- 이 작업자가 Java/resources/Caddy/인증 정책을 수정한 파일 수는 0이다.
  공유 tree 전체에 다른 변경이 없었다는 의미는 아니다.

### Provider 경로와 한계

기본 check/report/fast는 credential 이름만 확인한다. 실제 기본 PC 실행의
`providerCalls=0`, `providerRetries=0`, `secretValueReads=0`이다.
`--provider-credentials`는 사용자에게 credential 읽기가 허용된 실행에만 쓰는
명시적 옵션이며, 이번 에이전트 실행에서는 실제 키로 사용하지 않았다.

| 제공자 | opt-in 구현 | 증거의 범위 |
|---|---|---|
| OpenAI | Process credential, GET `/v1/models` 1회 | 인증된 catalog metadata; 생성 성공은 증명하지 않음 |
| Gemini | Process credential, GET `/v1beta/models` 1회 | countTokens/generateContent/pagination 추가 전송 없음 |
| Gateway | GET `/v1/credits` 1회, 기존 Jev gate/ledger 유지 | 게이트 거부는 NOT_RUN; 잔액 사용 가능성/생성 성공과 구분 |
| Naver | 기본/opt-in 모두 NOT_RUN | 기존 apikit check는 검색 쿼터를 사용; 무료 metadata-only 검증은 확보되지 않음 |
| Brave | 기본/opt-in 모두 NOT_RUN | 기존 apikit check는 검색 쿼터/plan 과금 가능; 별도 credential/쿼터 권한 필요 |

Jev의 소스 기간 게이트는 2026-10-07 23:59 KST 종료로 선언돼 있다.
2026-10-11의 실제 전송을 허용하려고 기간/예산을 수정하거나 우회하지 않았다.
Naver/Brave의 기존 CLI를 무조건 호출하지 않은 이유는 모든 scope와
`.secrets/providers.json`을 읽고 결과를 저장하는 side effect가 있기 때문이다.
현재 adapter는 CLI loader를 호출하지 않는다. 공유 transport의 proxy 설정은 유지된다.
출력은 status/reasonCode/HTTP/elapsed/counts와 gate vocabulary에 제한된다.
응답 원문, headers, credential 값·길이·hash·tail을 전달하지 않는다.

401/403은 BLOCKER, 429 및 network/schema 실패는 WARN이다. 재시도하지 않는다.
누락·dummy·alias 충돌은 NOT_RUN/미전송이다. Gateway ledger 저장 오류는
별도로 기록하고 관측한 401/403을 WARN으로 덮어쓰지 않는다.
providerCalls는 성공 횟수가 아니라 timeout을 포함한 outbound 시도 횟수이며,
secretValueReads는 선택된 Process credential 이름의 값 lookup 횟수이다.

## RED → GREEN 및 실제 PC 검증

1. 초기 doctor/preflight/path/version 회귀: 이전 작업의 74개 관련 테스트 PASS.
2. provider 실제 분기가 없는 구조 RED → 구현 후 82개 관련 테스트 PASS.
3. Gateway HTTP 401 + ledger OSError가 aggregate WARN이 되는 정확한 RED
   → auth 판정을 먼저 보존하는 수정 후 PASS.
4. `sk-local` placeholder가 transport까지 도달하는 정확한 RED
   → 기존 apikit placeholder 규약을 반영해 미전송으로 수정 후 PASS.
5. 기존 실제 실행 **84개 테스트 PASS, 5.144초**, 지정한 3개 파일 Ruff PASS.
   2026-10-11 23:28 KST의 source-free 재개에서 본인 native 세션 기록으로 출처를 찾았다.
   doctor/test 2개 checkpoint 대상의 연결과 나머지 입력의 연결 한계는 아래에 구분한다.
   독립 built-in explorer는 두 수정에 ACCEPT를 반환했다. 이는 live provider 증거가 아니다.

```powershell
& tools/toolbelt/.venv/Scripts/python.exe -B -m unittest scripts.test_envboot_doctor scripts.test_agent_preflight scripts.test_tb_toolbelt scripts.test_tls_cert_watch scripts.test_live_test_window
ruff check scripts/envboot/doctor.py scripts/test_envboot_doctor.py scripts/test_agent_preflight.py
```

### 기존 84개 실행 기록의 출처 정정 — 재실행 없음

로컬 비공개 원본은
`C:/Users/nninn/.codex/sessions/2026/10/11/rollout-2026-10-11T12-14-15-01a128f4-3670-77c1-a59d-5139a99d6059.jsonl`이다.
원본 전체나 private prompts를 복사·첨부하지 않았고 아래 메타데이터만 추출했다.

- 명령 record 1035행: 2026-10-11T04:18:26.643Z, raw line sha12 `c13d383391c4`.
- 실제 output record 1039행: 2026-10-11T04:18:36.674Z, raw line sha12 `e01733828bf9`.
- 두 record의 call ID: `call_wNblbRpv5WkndvFO6tdtn41d`; exec chunk ID `242d74`.
- 위에 적은 정확한 unittest 명령이 `Ran 84 tests in 5.144s`와 `OK`를 출력했다.
  이어서 지정한 3개 파일의 Ruff가 `All checks passed!`를 출력했다. shell exit_code 0.
- 같은 명령은 native checkpoint seal 성공 → unittest → Ruff → 실제 두 exit의
  최댓값 계산 → finish 순서다. 완료 commandId는 `provider-dummy-and-all-affected-regressions`다.
- [기존 완료 checkpoint](../../data/agent-handoff/codex-autonomy/envboot-completion-audit-20261011-dd939fbe/provider-dummy/checkpoint.json)는
  verified / verificationExitCode 0 / updatedAtUtc 2026-10-11T04:18:35.491951+00:00이며,
  doctor postimage `0bb3aae13ea8`, test postimage `b3aa791e5d1c`를 기록한다.
  현재 읽은 두 파일도 이 hash와 일치한다. native finish의 postimage-drift 검사 경계는
  `scripts/codex_work_checkpoint.py:1329`에서 현재 확인했다.
- 이 checkpoint는 caller-observed 증거이며 logSha256은 빈 log의 hash다.
  독립 test log 파일은 없다. 실행 전 seal과 완료 checkpoint를 연결한 2개 대상의
  증거이지, 별도 pre/post test-input manifest 전체를 확보했다는 뜻은 아니다.
  config `e3bcfad03e49`는 앞선 provider-b checkpoint의 postimage와 현재 hash가
  일치하지만, 84개 실행 전·후에 config 및 모든 transitive test inputs를 함께
  hash한 기록은 NOT_OBSERVED다. 현재 hash를 과거 실행 hash로 만들어 넣지 않았다.

따라서 84개 실제 실행/exit/count는 FOUND이고, 실행 당시 2개 declared source
연결은 checkpoint로 확인된다. 전체 실행 입력의 동시 pre/post 바인딩은 UNPROVEN이다.
오래된 74개 tests-final.log는 doctor `07b09712289f`의 이력으로만 보존한다.

### 이전 PC 실행 — 최신 doctor로 승격하지 않음

아래 help/check/report 출력은 같은 비공개 원본의 명령 977행
(2026-10-11T04:15:44.066Z, sha12 `6c02ed3e98b9`)과 완료 output 987행
(2026-10-11T04:16:17.642Z, sha12 `3ae07afd1249`)에 실제 존재한다.
초기 exec session 14113, 완료 poll chunk `0021e5`, shell exit_code 0이며,
각 doctor subprocess의 exit은 아래처럼 따로 기록돼 있다.
이 시점은 provider-ledger/provider-dummy 후속 수정 전이다. 별도 실행 입력
manifest도 없으므로 현재 doctor `0bb3aae13ea8`의 help/check/report 증거는
당시 **NOT_OBSERVED**였다. source-free 단계에서는 새 probe를 실행하지 않았다.
이후 허용된 현재 A2 단계의 실제 결과는 아래에 별도로 기록한다.

| 실제 실행 | 결과 |
|---|---|
| help | exit 0, provider opt-in 옵션 노출 |
| check --fast --json | PASS, 9개, BLOCKER 0, 328ms |
| check --json | WARN/exit 2, 49개, BLOCKER 0 / WARN 2 / INFO 6, 5360ms |
| report --json | WARN/exit 2, 같은 49개, 4219ms |
| 기본 provider 전송/재시도/credential 값 읽기 | 각각 0 |
| 이전 실제 fix | report-folder 생성, 반복 실행 ALREADY_PRESENT; 회귀로 idempotence 검증 |
| 이전 공개 TLS opt-in | PASS, remainingDays 89, trustVerified true |

전체 check의 non-PASS는 gh 미설치, optional Netty 포트 관측 실패,
공개 TLS 미선택 및 5개 provider 유효성 NOT_RUN이다. INFO non-PASS 6개에는
Netty와 provider 5개가 포함된다. 개별 status WARN과 severity WARN count를 혼동하지 않는다.
gh 공용 설치 위치 4곳의 존재 여부도 확인했으나 설치 파일이 없었다.

### 현재 A2 기본 CLI 실제 실행 — 2026-10-11 23:40 KST

Task `envboot-a2-current-20261011-10b9ad10`에서 기본 세 명령을 각각 1회 실행했다.
[현재 A2 receipt](../../data/agent-handoff/codex-autonomy/envboot-completion-audit-20261011-dd939fbe/A2_CURRENT_RECEIPT.json)는
각 명령의 정확한 argv/cwd, 시작·종료 UTC, process exit, wall 시간,
doctor counts/elapsed, 허용된 출력 metadata, stdout/stderr hash,
23개 허용 파일의 실행 전·후 full SHA-256을 기록한다.
doctor/config/test는 `0bb3aae13ea8` / `e3bcfad03e49` / `b3aa791e5d1c`다.
세 실행 모두 지정한 23개 파일의 inputDriftPaths=[]였다.
이 범위는 direct probe helper, 공개 YAML/Gradle 설정, root 내 tool runtime 등을
포함하며 전체 OS/stdlib/외부 executable 또는 과거84개 테스트 전체 입력 manifest는 아니다.

| 명령 | 실제 UTC 시작 → 종료 | process exit | 현재 결과 |
|---|---|---|---|
| toolbelt python -B scripts/envboot/doctor.py --help | 14:40:20.171717 → 14:40:20.416776 | 0 | usage/help 관측, wall234ms |
| toolbelt python -B scripts/envboot/doctor.py check --json | 14:40:20.674901 → 14:40:30.725770 | 2 | WARN, 49 checks, B0/W3/I8, doctor9922ms / wall10047ms |
| toolbelt python -B scripts/envboot/doctor.py report --json | 14:40:30.986830 → 14:40:40.824269 | 2 | WARN, 49 checks, B0/W3/I8, doctor9719ms / wall9844ms |

정확한 interpreter는 `tools/toolbelt/.venv/Scripts/python.exe`다.
기본 network=False / provider_credentials=False를 유지했다.
check/report 각각 providerCalls=0, providerRetries=0, secretValueReads=0이다.
두 실행 모두 management-health는 WARN/PROBE_UNAVAILABLE이며 HTTP status는 미관측이다.
`http://127.0.0.1:11434/api/tags`는 HTTP200/PASS/CATALOG_ONLY_NOT_GENERATION_PROOF다.
서버 시작·재시작이나 모델 생성·pull·새 GPU 작업은 수행하지 않았다.

네트워크 읽기는 0이 아니다. source와 도달한 probe rows에서 도출한 직접
localhost GET 시도는 check/report 각각2개, TCP 연결 시도는 각각6개다.
실제 wire 요청 수를 별도 trace로 측정하지 않았고 `ollama --version` 등
subprocess 내부 통신도 instrument하지 않았으므로 전체 network 수는 NOT_OBSERVED다.
public TLS/provider opt-in은 사용하지 않았다. private 파일은 hash/read하지 않았고,
`.env`는 존재 검사, 환경은 이름 존재 검사만 수행했다.
report의 manualActions는 진단 출력이며 그 명령을 실행하지 않았다.
새 unit84 반복/설치/fix/환경 설정/제품 source/Git mutation은0이다.

### Java compile과 명시한 입력 manifest

`cv-233ea43d9d354cc7`의 실제 `:compileJava -x test`는
**VERIFIED_PASS**, exit 0, 63066ms, compileJava 1개 실행이다.
영수증은 [cooperative compile receipt](../../data/agent-handoff/coop-verify/receipts/cv-233ea43d9d354cc7.json)에 있다.
`interferingWriters=[]`, 포함된 입력 manifest의 변화는 없었다.

그러나 manifest는 전역 512-file cap으로 잘렸고 실제 `ChatWorkflow.java`가
포함되지 않았다. `inputDrift=false`를 그 파일의 안정성 증거로 사용하지 않는다.
후속 `cv-69a4f2bf71654c48`은 처음 `DEFERRED / writers-active`였다.
Windows native PID 확인에서 registry 작성자 `d25efc7491c4`의 owner PID 25424가
종료됐다는 근거를 얻었다. `coop_verify.py recover --release`가 해당 dead writer
1개만 해제했고 살아 있거나 owner가 불명확한 source lease를 회수하지 않았다.

그 뒤 정확한 21개 파일을 지정한 티켓을 실행한 결과는 **VERIFIED_PASS,
exit 0, 61528ms**다. [명시 파일 compile receipt](../../data/agent-handoff/coop-verify/receipts/cv-69a4f2bf71654c48.json)는
manifestBefore/After 각각 21 files/21 entries, 누락 0, truncation 0,
before/after drift 0, registered interfering writers 0을 기록한다.
독립 read-only 비교에서 현재 파일 21/21개가 두 manifest와 일치했다.
`ChatWorkflow.java`도 포함됐고 before/after/current sha12는 `8ed9ef353bfa`였다.
이는 명시한 21개 경로의 입력 증거이며 나머지 파일의 안정성을 대신하지 않는다.
Java 전체 테스트/서버 재시작은 이번 doctor 변경의 실행 증거로 주장하지 않는다.

### 검증 과정의 불리한 결과

- provider 첫 checkpoint begin은 decision 인자 누락으로 거부됐다. 수정 전에
  적절한 decision/lease로 새 checkpoint를 준비했다.
- 첫 seal은 manual 문구의 authorization 뒤 콜론을 credential 패턴으로 오탐했다.
  실제 credential은 없었고 문구를 수정한 뒤 seal했다. 거부를 PASS로 기록하지 않았다.
  보고서에 같은 문구를 인용했을 때도 seal이 거부돼 콜론을 설명하는 문장으로 수정했다.
- Ruff 실행 파일을 잘못 지정한 명령은 실행 실패했다. PATH의 실제 ruff로 검증했다.
- 추가 범위의 변경 없는 `agent_preflight.py` lint에서 기존 unused `os` F401이
  관측됐다. 해당 파일을 수정하지 않았다. 최종 Ruff PASS는 위의 정확한 3개 경로다.
- 전체 wiki는 처음 17페이지 PASS였으나 이후 공유 소스 hash 변경으로
  ChatWorkflow를 참조하는 5페이지와 tb.ps1을 참조하는 maintenance 1페이지가 STALE이다.
  전체 검사 실패는 `envboot-docs` checkpoint에서 실제 exit 1/rollback으로 기록했다.
  그 뒤 native wiki checker의 로드된 페이지 선택만 envboot 1페이지로 제한한
  검사에서 5개 bound sources와 citations PASS로 저장했다. 그 시점 full wiki는 FAIL이었다.
  이후 복구 작업에서 같은 6페이지의 prose/citation을 현재 source range와 대조했다.
  RAG-only 경로는 rag-only-hybrid-enabled=true와 hybridRetriever 존재를 전제로
  한다는 조건을 명시했고, post-orchestration PromptBuilder 호출 인용은 14299에서
  실제 build 호출 14303으로 옮겼다. rerank의 동시 편집 문구는 과거 관찰로 표시했다.
  그 근거로 6페이지의 hash/verified_at/owner_session을 갱신했다.
  **최종 full wiki lint PASS: 17 pages / 103 sources / issues 0**, wiki tools
  **22 tests PASS, 2.795초**, ChatWorkflow/tb.ps1 edit 전·검증 후 hash guard PASS다.
  ChatWorkflow의 다른 작업자 source lease는 보존했다. 이 검사는 해당 시점의
  문서 구조/hash/citation 검증이며 다른 세션의 후속 변경까지 보증하지 않는다.
- 초기 작업의 실패/rollback 및 잘못 기록됐다가 정정한 checkpoint 이력은
  [초기 EVIDENCE](../../data/agent-handoff/codex-autonomy/codex-env-bootstrap-20261011/EVIDENCE.md)에 보존돼 있다.

## 실제 /chat 브라우저 관찰

기존 toolbelt Playwright 1.55 helper를 사용했다. 각 질문/인증 점검은 새 context이며,
저장된 관리자 storage state로 로그인 성공을 주장하지 않았다. 아래는 시점별 관측이며
현재 소스 전체 또는 의미적으로 올바른 답변을 자동 증명하지 않는다.

| 시나리오 | 실제 관측 | request ID |
|---|---|---|
| 안녕? | HTTP 200, 본문/완료 있음, HOLD false, backend_unavailable false | `51b5fba3-175c-49d3-a077-acd0f1d48b77` |
| 일반 Java 질문 | HTTP 200, 본문/완료 있음, backend_unavailable false, 23.905s | `63e141c5-55b4-410f-8701-573f8441417f` |
| 산술 재검증 | 새 context, HTTP 200, 본문/완료 있음, 79.845s | `2bf315e9-f410-4ba2-aaef-cc33fc15b7af` |
| 익명 관리자 URL | `/admin/pipeline-status` GET 200 | `c8559171-d3fd-42d7-baf5-1d2b82450424` |
| 잘못된 로그인 | POST `/login` 302 → login?error | `ae19287d-760e-48e8-9788-dca147eeae1d` |
| 잘못된 로그인 후 관리자 URL | GET 200, 차단 확인 실패 | `e9d365c3-e096-4623-b4a7-fd7d3bbce052` |
| 실제 로그아웃 | POST `/logout` 302, 실행됨 | `0f879426-38dd-469e-8e7a-c8f887972459` |
| 로그아웃 후 관리자 URL | GET 200, 차단 확인 실패 | `e6ca88d5-9423-4928-8a71-08e2518b60b9` |
| 유효한 관리자 로그인 | NOT_RUN, credential 미제공 | 없음 |

첫 산술 실행은 45초 제한에서 미완료 FAIL이었고, 재검증으로 별도 기록했다.
첫 harness의 GET logout 404는 logout 증거에서 제외했다. SSE contentChars parser는
제한이 있어 본문 존재는 DOM 증거로 구분했다. 서버 reasonCode가 있는 SSE와 HTTP/
request ID를 연결했으며, 302 form response에 없는 reasonCode를 만들어 넣지 않았다.
메타데이터 파일은 ignored toolbelt artifacts에 있고 auth state/cookie/token/raw trace는
Git 또는 공개 자료로 저장하지 않았다. 모델을 유발한 UI send는 총 4개이며,
doctor providerCalls 0과 실제 backend provider call count NOT_OBSERVED를 구분한다.

당시 소스의 PROTO_OPEN 기본 계약과 anon admin 허용 경로가 관측된 200과 일치했다.
잘못된 자격 증명의 form login 거절은 확인됐지만 **관리자 URL 보호는 확인되지 않았다.**
사용자의 Browser 점검 요구를 인증 정책 변경 지시로 임의 확대하지 않았다.
유효한 로그인/실제 보호 URL 검증을 끝내려면 명시된 테스트 credential 전달 또는
사용자의 새 세션 직접 로그인이 필요하다. 실제 키/비밀번호를 대화에 적지 않아도 된다.
현재 로컬 NO-QUESTION-AUTO 규칙에 따라 이 보안 점검은 DEFERRED_SECURITY로
분류한다. 이 분류는 사용자 요청의 실제 보호 URL/차단 성공을 증명하지 않는다.
인증 정책 변경으로 원래 관측을 바꾸거나 유효한 로그인 결과를 만들어 넣지 않았다.

## 로컬 Git / GitHub 보조 근거

로컬 status는 읽기 전용으로 확인했고 dirty tree를 보존했다.
branch `codex/owned-runtime-browser-restart`, local HEAD와 remote branch SHA는
`43848544624907800827477d9ec9875b8b2fc217`로 일치했다.
일치는 committed base만 연결하며 현재 dirty 파일을 remote snapshot으로 대체하지 않는다.
commit/push/fetch/merge/branch 삭제 등 Git mutation은 수행하지 않았다.

우선 확인한 실제 원격 diff:

- RagControl `a3754a3f8faad760e90c2c23409a4064f3ae09da`: verification insufficient와
  unavailable을 구분하는 eligibility/terminal reason/allowlist 변경.
- SecurityConfig `5d203ffc885fae2cf960874d2236b0885323a387`: matcher, form-login,
  POST logout/revoke/session/filter order 변경.
- AdminTokenGuard `433bd6f56bc68b216f4cba201b91926564ddf789`: server-issued owner
  조건을 전제로 한 preference PATCH 예외. 1939파일 commit의 실제 page 10으로 확인했다.
- ChatWorkflow/chat.js `6a8d0cd2202609df887db499632674045c4524c0`,
  `2de2c3233ba19f10052266161e2337b8143526d8`: prefetch trace 보존과
  NOT_EXECUTED/CITATION_UNAVAILABLE/EXECUTION_FAILED 구분. 모두 역사적 보조 증거다.

정확한 HEAD의 CI는 조회 결과 1개이며 완료 failure였다.
[Build Error Miner run 38037409357](https://github.com/UnlimitedAbandonWare/AbandonWareAi/actions/runs/38037409357)의
실패는 `Run miner (if logs uploaded as artifact)` step이다.
이 결과를 Java compile/test 실패라고 해석하지 않았다.
초기 connector의 빈 CI 반환만으로 CI PASS를 주장하지 않는다.

## 공식 규격 교차검증 / PLUGIN_USAGE

확인일은 2026-10-11이며 현재 Java 17 / Boot 3.3.4 / Security 6.3.3 / LC4j 1.0.1
구조에 관련된 규격만 확인했다. 새 SDK/모델 이름/제품 계층을 이식하지 않았다.

- [Spring Boot 3.3 actuator](https://docs.spring.io/spring-boot/3.3/reference/actuator/endpoints.html),
  [Boot 3.3 security](https://docs.spring.io/spring-boot/3.3/reference/web/spring-security.html),
  [Security 6.3.3 logout source](https://github.com/spring-projects/spring-security/blob/6.3.3/docs/modules/ROOT/pages/servlet/authentication/logout.adoc).
- [Playwright authentication](https://playwright.dev/docs/auth),
  [Browser contexts](https://playwright.dev/docs/browser-contexts),
  [GitHub branches REST](https://docs.github.com/en/rest/branches/branches).
- [OpenAI authenticated models list](https://developers.openai.com/api/reference/resources/models/methods/list),
  [Gemini v1beta models list](https://ai.google.dev/api/models),
  [Gateway credit lookup](https://vercel.com/docs/ai-gateway/observability-and-spend/usage).
- [Brave quota/billing guide](https://api-dashboard.search.brave.com/documentation/guides/rate-limiting),
  [Brave web search API](https://api-dashboard.search.brave.com/api-reference/web/search/get),
  [Naver search quota](https://developers.naver.com/products/intro/plan/plan.md),
  [Naver error codes](https://developers.naver.com/docs/common/openapiguide/errorcode.md).

| 도구/플러그인 | 이번 역할/상태 |
|---|---|
| Superpowers | systematic debugging, 한 원인씩 RED→GREEN, fresh verification |
| Exa | 공식 규격 검색에 한정; OpenAI 검색 빈 결과는 공식 web fallback 사용 |
| GitHub | remote SHA, 실제 commit diff, 정확한 HEAD CI read-only |
| Browser/Playwright | 새 context UI/HTTP/request ID 관찰; CUA Chrome timeout은 성공으로 세지 않음 |
| glm_worker route | post-patch 시도 후 SESSION_UNAVAILABLE; plaintext delivery 미확인/fallback 사용. 재시도하지 않고 built-in read-only explorer로 반박 검토 |
| Vercel | Gateway 문서에만 사용; 검색 MCP internal error 후 공식 web 문서로 대체 |
| AWX | 실제 Java build/server 실패 없음; 호출하지 않음. 의도된 Python RED는 직접 재현/분석 |
| Computer | native UI 조작 없음; 파일/소스 수정에 사용하지 않음 |

나머지 플러그인의 원격 변경/배포/DB/외부 메시지 작업은 수행하지 않았다.
이전에 실행한 staged gitleaks는 findings 0이며 bounded redacted history는
**findings 68 / exit 1**이었다. 이는 clean 판정이 아니다. 원문 match를 열거나
키 회전/히스토리 변경을 하지 않았고, ignored redacted report 경로만 보존했다.

## 原 Acceptance A1–A5와 이번 evidence-only 마감

원지시서 sha12 `e5faeb4c691b`, 48–52행의 A1–A5만 판정한다.
기존 기록 회수 Task: `envboot-evidence-close-20261011-32a9f1d7`.
현재 A2 실행 Task: `envboot-a2-current-20261011-10b9ad10`.
AUTO_DECIDED: 관리자 로그인은 원지시서 16행/PROTO_OPEN에 따라
DEFERRED_SECURITY이며 완료 조건에서 제외한다. 새 AUTH/ROLE gate는 없다.

| 항목 | 판정 | 기존 근거와 남은 증거 |
|---|---|---|
| A1 inventory ≥25 / file:line | PASS | 기존 49개 고유 항목; 현재 config hash e3bcfad03e49는 provider-b postimage와 일치 |
| A2 doctor tests / help / 실제 PC check·report | PASS(지정 검증 증거) | 기존84개 실행/exit0의 doctor/test2개 checkpoint 연결 보존; 현재 help exit0와 check/report WARN exit2·counts 관측, 각각23개 입력 pre/post hash 안정; 과거84 전체 입력 manifest UNPROVEN 유지 |
| A3 본인 제품 보호 target 쓰기 0 | PASS | 기존 declared targets/변경 기록 보존; 이번 report·STATUS 외 source/config/환경 설정 변경 0 |
| A4 provider ≤2 / auth 오류 retry0 / secret 출력0 | PASS(호출 제한) | 기존 doctor 기본 실행 calls/retries/secretValueReads0; 실제 provider 상태 분류 성공을 의미하지 않음 |
| A5 수리≥1 또는 manual | PASS | 이전 report-folder 생성·ALREADY_PRESENT와 manual8 근거 보존; 현재 report의 manualActions도 진단 출력으로만 보존; 수리 재실행0 |

A2의 기본 CLI 미관측 공백은 이번 실제 실행으로 해소했다. 전체 PC 환경을
PASS로 바꾸지 않으며 진단 WARN/exit2를 보존한다. 원지시서 W5의 실제 provider
상태 분류는 NOT_RUN이고 이번 옵션 범위에서 금지돼 있으므로 최신 재개 지시에
따라 전체 결과는 PARTIAL이다. 관리자 로그인은 완료 조건이 아니다.
`holdScope`: W5-live-provider-status. A2 기본 CLI execution HOLD는 없다.
`firstBlockingRule`: 이번 단계는 provider credential/network opt-in 금지.
`blockingEvidence`: 5개 provider 행 CREDENTIAL_VALIDITY_NOT_PROBED/NOT_RUN.
84 실행의 config/전체 입력 동시 pre/post manifest 미관측도 기존 한계로 보존한다.
`independentWorkCompleted`: 기존84개 native 기록 출처 정정, 현재3CLI 각1회,
각23개 허용 입력 hash 안정·exit/counts/직접localhost network metadata 기록,
이전 PC 결과 시점 분리, 본인 report/STATUS/receipt 수정.
`repositoryWideHold=false`.
NEXT: W5는 기존 제공자 정책·기간·쿼터 및 credential 실행 범위가 허용된 단계에서만
실제 상태를 확인한다. 현재3CLI나 과거84개 테스트를 동일 입력으로 반복하지 않는다.

보고서 시점 doctor/config/test source sha12:
`0bb3aae13ea8` / `e3bcfad03e49` / `b3aa791e5d1c`.
이 hash는 재개 시 비교용이며 현재 소유권/실행 성공을 대신하지 않는다.
