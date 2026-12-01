# Devin app.js settings DONE 검수 — 2026-10-17

판정: **제품의 확인된 로컬 저장 결함은 VERIFIED**, **기록된 실행 경로 재사용은 BLOCKED**. 전체 제품·배포 완료 판정이 아니다. 다음 최소 **제품 패치는 필요 없다**. 동일 경로 재dispatch 전에는 실행기 소유자가 정상 승인·workspace trust·PowerShell 정책을 지키는 기존 경로를 확인해야 한다. 이번 검수에서 실행기나 제품을 수정하지 않았다.

## 대상과 실제 변경

- Project Root: `C:\AbandonWare\demo-1\demo-1\src`.
- 채널 CLAIM1257 → Grok INFO1258 → Devin DONE1259 → dispatcher EXITED_UNVERIFIED1260를 대조했다. Grok 1263의 `no-violation`은 독립 승인 근거로 사용하지 않았다.
- Downloads의 rev2 지시서 본문이 실제 보존 `PROMPT.txt`에 그대로 포함된다. 수정 대상은 `main/resources/static/assets/display/app.js`와 신규 `src/test/js/display-app-local-settings.test.cjs` 두 개다. 지시서 rev2의 12:30 표기와 runDir 12:25 표기만으로 실행 중 race를 추정하지 않았다.
- `cycle-01/before/0.bin` = `app.js.bak-devin-20261017` = SHA256 `7736c9b32aad…`. 현재 app.js `7b859482f183…`까지 실제 차이는 **404–405행 두 줄 교체**다. 현재 두 target의 SHA가 Devin checkpoint postimages와 일치한다.
- 수정은 preset 저장에서 기존 `settings.lensDisplay`를 먼저 병합하고 서버 echo 및 선택한 preset을 덮어쓴다. echo가 없는 경우도 저장된 context/history 설정을 보존한다. `historyEnabled=false`와 preset marker 유실을 직접 검증했다.
- HEAD 기준 `diff.patch`에 있는 기존 remote-input/keydown hunk는 preimage에 이미 있고 그대로 보존된다. 검수한 checkpoint diff에서 보호 파일 변경은 관찰하지 않았다. 전체 공유 트리의 모든 변경 주체를 판정한 것은 아니다.
- 독립 자식 검수도 preimage, 두 줄 delta, test117줄과 checkpoint 일치를 확인했다. native manifest는 owner/leaseId/두 target을 기록하지만 해당 native lease 파일은 현재 없어 획득·해제 이력까지 독립 보증하지 않는다.

제품 근거: `app.js:400–405`, `display-app-local-settings.test.cjs:92–116`, `data/agent-handoff/codex-autonomy/devin-settings-persist-5a04a667/cycle-01/{manifest.json:4,checkpoint.json:22,change.diff:3}`.

## 독립 검증

기존 새 테스트 본문은 수정하지 않았다. `replay.cjs`가 그 테스트 모듈의 `fs.readFileSync` 중 정확히 app.js 한 경로에만 보존 preimage 또는 현재 바이트를 제공한다. assertion 함수 호출을 계수하고 source/test/preimage hash를 실행 전후 확인했다. 실제 app.js 전체 본문을 VM에 올리며 client, DOM, storage, 타이머는 기존 테스트의 fake다. 제품 파일 rollback이나 쓰기는 없다.

| 입력 | runId | exit | 실제 Node 결과 |
|---|---|---:|---|
| 수정 전 checkpoint 바이트 | 2f783bab-ffb6-48ec-824e-bf497be0a42c | 1 | 3개 중 1 PASS / 2 FAIL, 실행 assertion22 |
| 현재 바이트 | 497d08a1-fda5-4795-aca8-90a8f61b4e1a | 0 | 3/3 PASS, assertion30 = 18+8+4, skip0 |

RED 두 실패는 no-echo에서 `historyEnabled`가 false 대신 undefined, partial-echo에서 preset marker가 undefined인 실제 목표 assertion이다. GREEN은 저장→새 VM/DOM 재열기→reload 모사, echo 없음, partial echo의 세 경우다. 두 실행 모두 `sourceStable=true`, 동일 test SHA `9872611a0364…`다. 물리 브라우저 재열기·서버 저장·실기기 증거는 아니다.

기록기는 XML 없이 Node 텍스트를 수집하므로 `run.json totals.tests=0`이다. 위 숫자는 `command.log`의 실제 Node 결과 및 `REVIEW_SUMMARY` 계수이며 exit0만으로 판정하지 않았다.

별도 acceptance metadata 검증: `6181dec9-33ad-4cea-81af-ef5cc053a85f`, exit0, **52** checks. 이는 source/hash/argv/결과 결속 검사이며 추가 제품 테스트가 아니다. 초기 `--phase RED` 기록기 호출은 `stage-phase-require-contract`로 테스트 실행 전에 거절되어 RED에서 제외했다. 계약 옵션을 빼고 위 두 실행을 정상 경로로 기록했다.

원래 `red.log`와 `green.log`의 3+60+14 주장은 보존했다. 원래 `verified-new-test` run `cf01d296-d714-4b48-9018-b19024c076af`는 exit0이지만 sourceIdentity가 비어 있다. 원래 broad60/14에는 별도 runId/hash 결속이 없어 신선 독립 PASS로 승격하지 않았다. 이번에는 변경된 저장 경로에 필요한 새3개만 실행했다. 성공한147/Java 계약/60/14 suite는 반복하지 않았다.

## 실행 경로 BLOCKED의 정확한 근거

1. 보존 run `child.ps1:3`에 실제 `--permission-mode dangerous`, `--respect-workspace-trust=false`가 명시된다. 현재 설치된 bundled `devin.1:23`은 dangerous를 도구 호출 전부 자동 승인으로, :65는 false를 trust 검사 생략으로 정의한다. 이름만으로 판정하지 않았다.
2. 현재 `C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1:113`은 trust-skip 인자를 강제로 조립하며, :183은 별도로 child host를 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File`로 시작한다. 이 현재 소스와 보존 child/meta가 같은 runDir·brief·mode를 가리킨다. 실제 부모 host command-line 영수증은 없어 :183을 과거 host argv의 독립 attestation으로 과장하지 않는다.
3. 현재 사용자의 승인·정책 우회 금지 조건과 충돌하므로 **이 경로 재사용은 BLOCKED**다. `dangerous`를 실행하거나 권한을 확장할 필요 없이 정상 Node 실행으로 제품 검수를 완료했다. 별도 프로세스 정책 override가 전역 ExecutionPolicy를 바꿨다는 의미는 아니다.
4. Permission mode와 OS sandbox 옵션은 별도다(`devin.1:28–33`, 현재 bundled `sandbox.mdx:21`). 실효 sandbox, run 시작 당시 binary hash/version, 실제 계정/모델 entitlement는 확인하지 않았다. `--model swe-2-max`는 argv 요청만 입증한다. 사고·비밀 유출은 입증하지 않았고 raw export/인증/환경은 읽지 않았다.
5. meta PID52764는 dispatcher:183/186상 wrapper PowerShell host PID다. Devin worker PID로 단정하지 않았다. `EXITED_UNVERIFIED`는 child:18–21의 상태 파서가 exit0에서도 DONE/Acceptance 형식을 확인하지 못한 분기이며 제품 GREEN의 반증이나 완료 검수 증거 자체가 아니다.

정상 다음 조치: 실행기 소유자가 :113의 강제 trust-skip과 :183의 policy override가 없는 승인된 기존 경로를 제공/정비하고, 최소 권한·정상 승인 방식을 유지하는 argv 근거를 반환한다. 변경 제안은 운영 경계의 후속이며 이 읽기 전용 작업에서 외부 설치본/dispatcher/helper를 고치지 않았다. 새 dispatch·새 automation·모델/계정 probe는 요청하지 않았다.

## NOTE 및 한계

- 위키 `meta-display-nova-focus.md`의 app.js STALE1은 별도 문서 NOTE다. 제품/실행 경로 판정과 섞지 않으며 공통 위키는 수정하지 않았다.
- standalone `diff.patch`는 신규 test diff를 누락한다. 완전한 확인 묶음은 checkpoint `change.diff`와 canonical test다. 이 패키징 한계는 실제 두 파일 일치를 뒤집지 않는다.
- source 옆 `.bak`는 repo 규칙 `DEMO1-GIT-LOCAL-FIRST.md:4`와 충돌한다. rev2 지시서에도 이 백업을 요청하는 문구가 있어 지시서 정합성 NOTE로 남긴다. 기존 파일은 임의 삭제하지 않았고 생성 주체/시점을 전체 이력으로 단정하지 않았다.
- handoff의 playwright shim은 기존 `var/input-verify/node_modules/playwright-core`를 require하는 두 파일이다. 신규 설치 증거로 일반화하지 않았고 실행하지 않았다.
- REVIEWER diff는 신규 `tools/devin-settings-review-20261017/{replay.cjs,REPORT.md,RESULT.json}` 및 자기 표준 journal/intent/checkpoint/run metadata, 승인된 Grok 채널 append뿐이다. 제품/Devin 기존 파일 쓰기0, Git0, 위험 모드 재사용0, 정책 변경0, main18180 접촉0, API0, 서버/브라우저/Gradle 실행0, 새 세션/automation0. served UNKNOWN, device NOT_RUN, 실제 성능 개선 ms=null.

입력 전체 SHA, 실제 argv/runId와 경계는 RESULT.json 및 자기 task SOURCE_READS.json/SCOPE_REVIEW.json에 보존한다. 보고서 저장 당시 own lease는 활성이고, 정상 해제·journal 종료·채널 readback 영수증은 자기 task의 후속 close metadata를 최종 기준으로 삼는다.
