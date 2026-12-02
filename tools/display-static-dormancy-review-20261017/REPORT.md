# app.js 설명·보조 자산·휴면 복귀 공백 검수

Task `display-static-dormancy-review-20261017-1251`, Project Root `C:\AbandonWare\demo-1\demo-1\src`.

결과: **설정 수정은 검증 소스와 desktop 빌드/JAR에 포함**, **보조 HTTP는 NOT_RUN**, **휴면 복귀에서 새 offline RED 한 가설 확인·최소 수정 계획만 인계**. 제품 소스는 추가 수정하지 않았다.

## 사용자가 이해할 수정 전후

프리셋을 저장하면 로컬 `lensDisplay` 객체 전체를 바꿔 기존 저장 항목이 없어지는 문제다. echo가 없으면 `historyEnabled:false` 같은 저장값이, partial echo에서는 선택한 preset 표식과 응답에 없는 필드가 사라졌다. 이는 실제 app.js 저장 핸들러를 합성 DOM/storage로 재현한 증상이다. 실기기에서 옵션이 ON으로 바뀌거나 UI가 기본값으로 돌아가는 것을 직접 측정한 것은 아니다.

| 위치 | 수정 전 | 수정 후 |
|---|---|---|
| app.js404, 서버 echo 있음 | `saveSetting('lensDisplay',applied)` | `saveSetting('lensDisplay',{...(settings.lensDisplay||{}),...applied,preset})` |
| app.js405, echo 없음 | `saveSetting('lensDisplay',{preset})` | `saveSetting('lensDisplay',{...(settings.lensDisplay||{}),preset})` |

기존 저장값을 먼저 보존하고 응답 필드·선택한 preset을 병합한다. 앞선 독립검수의3/3·assertion30은 종료된 검증이며 이번에는 반복하지 않았다. 현재 app.js SHA256 `7b859482f183aa58baf0b32d0ccf235fcea21335261e3c2b5009b87b765c0eee`가 그대로다. 추가 **설정 제품 패치는 불필요**하다.

## 현재 정적 자산 결속

기존 완료 영수증은10/15 controls.js의 isolated18190 GET만 증명하며, 이번 app.js 두 줄 수정의 현재 송출 근거는 없었다.10/17 현재 source는7b85…, canonical/desktop resource 및 기존 JAR 안의 app.js는 모두 수정 전7736…였다.

보조 포트 lease 메타데이터는18190–18199의76개가 모두 released였다. 이것만으로 현재 listener 부재를 판정하지 않았다. 한 번씩 수행한10개 TCP 접속 결과가 전부10035이므로 **접속/현재 listener 미확정**이다. 최초 observation의 `NO_LISTENING` 문구는 잘못된 해석으로, `AUX_STATIC_ADJUDICATION.json`에서 NOT_RUN_CONNECTION_UNCONFIRMED로 정정했다. 이때 실제 HTTP 요청/응답은0이다. 반복 probe는 하지 않았다.

정상 build/.gradle 예약·verify 아래 기존 offline bootJar 명령을 한 번 실행했다. `443e761c-f051-4f51-8938-6f8607607ed6` exit0/verification0. 명령은 bootJar뿐이며 제품 테스트는 실행하지 않았다. 정상 승인 검토를 받았고 cache/권한/launcher/policy를 변경하지 않았다.

| 자산 | 빌드 후 SHA256 |
|---|---|
| 검증 source app.js | 7b859482f183aa58baf0b32d0ccf235fcea21335261e3c2b5009b87b765c0eee |
| desktop resource app.js | 7b859482f183aa58baf0b32d0ccf235fcea21335261e3c2b5009b87b765c0eee |
| 새 JAR BOOT-INF/classes/static/assets/display/app.js | 7b859482f183aa58baf0b32d0ccf235fcea21335261e3c2b5009b87b765c0eee |
| canonical resource app.js | 7736c9b32aad0dc2d80f781de928820b2b8595a6117aaf185b0d1eeb1d19936b |

JAR `build/desktop/libs/src111_merge15.jar`, SHA256 `a8c43fed68ccc14ea26bc0f9aff06cdbc049927130b18234307115875e2318e8`。build/.gradle 예약은 hash 대조 직후 정상 해제했다. **built와 HTTP served는 별개**이며 canonical 사본이나 main 응답을 갱신했다고 주장하지 않는다.

기존 승인 격리 경로 `scripts/smoke_isolated_jar.py --health-static-only`만 검토했다. 소스251–265는 current source/compiled class/JAR/asset의 strict binding을 요구하며,271–279는 자산GET,390은 management health GET,426에서 auth/login/generation 단계 전에 반환한다. 다만 그 경로는 fixture 서버도 시작하므로 “서버0을 지키면서 실행 가능”한 경로가 아니다. 실행하면 고유 H2와 DB runtime guard를 사용하지만,223은 실제 USERPROFILE/APPDATA/LOCALAPPDATA를 전달하고370에는 owned user.home 지정이 없다. verification profile에서 profile/auth 접근0을 확정하는 명시적 비활성화 근거를 찾지 못했다. OAuth component 기본 enabled=false(:183)는 검증 불변조건이 아니며, 별도 meta-display config:293은 로드될 경우 enabled 기본true다.

따라서 사용자 프로필/auth 자료 접촉 금지 경계가 증명되지 않아 **기동 자체를 하지 않고 보조 HTTP는 NOT_RUN**으로 남겼다. 실제 auth 접촉이나 사고를 관찰한 것은 아니다. 자동 승인 검토가 런처를 거절한 것도 아니며, startup 승인 요청 전에 읽기 선행검사에서 중단한 것이다. 런처/인증설정 변경이나 다른 서버·경로로 우회하지 않았다.

근거: `POST_BUILD_IDENTITY.json`, `fresh-bootjar/run.json`, `AUX_STATIC_OBSERVATION.json`, 정정 `AUX_STATIC_ADJUDICATION.json`, `scripts/smoke_isolated_jar.py:223,234,370`, `ChatGptOAuthRegistration.java:183`.

## 휴면 복귀 — 소스 가설은 두 개로 제한

**H1 새 current-generation 응답이 전송 중 만료됨: 새 offline RED 확인.**

기존 `display-continuity.test.cjs:92–150`은10/20분 pause/resume, 새 READ 즉시 발행, retired success/404/network와 반복 pause의 cancel handle을 검사한다. `display-lens-hint.test.cjs:73–78`은 수신 당시 미래인 서버 expiry가 timer로 만료되는 순서다. 이번은 이와 다른 순서다.

새 `src/test/js/display-dormancy-expired-arrival.test.cjs`는 초기 READ→pause로 retire→가짜시계20분 진행→새 READ를 보류→payload expiry를 현재+100ms로 잡음→시계200ms 진행→새 응답 resolve 순서다. 실제 네트워크는 fake이며 실제 서버/모델을 부르지 않는다. 일반 만료 timer가 실행되기 전에 `onChange`를 관찰한다.

`b2643a20-06ab-4e24-b66a-9d099da0819e` **exit1, 새2개 case 모두 목표 assertion 실패, 실행 assertion14(7+7)**. 두 경우 모두 expiredPublished=true, 초기+새 mocked READ2개, realHttp0/model0이다. 전사와 힌트가 수신 전에 만료되었는데도 공개 상태로 발행됨을 확인했다. 코드149–152/164–167은 텍스트를 먼저 저장하고1ms expiry timer를 예약하며187에서 notify한다. 물리 렌즈가 실제로 깜빡였는지/얼마나 보였는지/장기 장애가 발생했는지는 NOT_RUN이다.

기록기 XML totals0은 XML 미수집이며 Node 실제2cases/2fail 및 DORMANCY_RED 계수와 구분한다. `24e1e559-b2f0-4bf7-8dd2-bc9e3f5aa095` exit0은 이 실패가 목표 assertion에 도달했고 source hash가 안정적임을 확인한 **artifact evidence 검증**이다. 제품 GREEN이 아니다.

**H2 같은 completed Focus identity 때문에 복귀 후 화면이 계속 숨거나 최신 전사가 안 나옴: 새 소스 공백 없음.**

`display-focus.js:166–182`는 연결 복구 시 panel 표시를 다시 계산하고 awaitingFresh를 해제해 flow에 snapshot을 준다. 기존 `display-focus-mount.test.cjs:41–52`는503 뒤 같은 완료 답변 복구/중복 receipt 없음,34는 Focus 종료 후 최신 전사,55–84는 visibility/online 경계에서 retired snapshot 차단과 새 답변 반영을 직접 검사한다. 이번에는 해당 성공 검사들을 실행하지 않았다. 이 가설로 추가 기능/패치를 만들지 않는다.

## H1 다음 최소 수정 계획 — 현재는 적용하지 않음

- Goal: **이미 만료된 새 응답을 timer 한 turn 동안도 공개하지 않기**.
- 단일 제품 파일: `main/resources/static/assets/display/meta/receiver.js`, preimage SHA256 `cfd571208e1a1e5efaf89e9b9c96b9b9f8041676e9f40e10e27f196a74a20a30`.
- WP1: 기존 `applyHint:143–152`, `applyConversation:158–167`에서 incoming finite positive server expiry가 now 이하인지 **텍스트/identity/hold를 바꾸기 전에** 검사하는 두 작은 guard. 유효한 기존 상태를 만료 payload로 지우지 않고, expiry 없는 기존 호환·첫 표시 TTL·retired-generation 로직을 유지한다.
- WP2 Acceptance: 같은 새2개 case가 같은 `onChange` assertion까지 도달해2/2 GREEN. case당 mocked READ2·실제 HTTP/모델0, 불필요한 generation·retry 경로 없음. 제품 diff는 두 expiry guard와 이 신규 test만. 현재 설정/취소 source와 이미 종료된 검사들은 손대지 않는다.
- 실행 명령: `node src/test/js/display-dormancy-expired-arrival.test.cjs`. 다음 source writer는 정상 target lease와 preimage 확인 후 진행해야 한다.
- 금지/HOLD: 현재 작업에서는 제품 패치/추가 가설/새기능/서버/실기기/설정·취소 재조사/성공 suite 반복을 하지 않는다. **새 test는 현재 RED 상태로 인계하며 GREEN/해결을 주장하지 않는다.**

## 운영 통지와 절차 증거

위험 dispatcher는 재사용하지 않았다. Grok 채널1269에 기존 BLOCKED 해소에 필요한 정상 승인 모드·trust 검사 유지·non-Bypass launcher의 실제 argv/runId/log 근거를 **추가 한 줄만** 요청했고 prefix 보존·readback 일치다. 그 줄은 새 dispatch 요청이 아니다.

첫 tools 경로의 신규 합성 test 초안은 checkpoint secret-pattern L10으로 쓰기 전에 거절됐고 파일 생성/실행0이었다. validator830–863의 명시적 `src/test/js/` 공개 합성 fixture 허용 규칙을 확인한 뒤 정상 test 경로의 새 lease/intent/checkpoint로 저장했다. 허용되지 않은 경로에서 실행하거나 validator/정책/권한을 바꾸지 않았다. 초기 prepared checkpoint는 prewrite 중단 기록으로 보존하며 그 absent target lease는 해제했다. 새 test의 정상 native lease는 해제했고 subtask journal PARTIAL/intent DONE이다.

최종 범위: 제품 JS/Java 변경0, 기존 test 수정/재실행0, 신규 offline test1개, 자기 REPORT/RESULT 및 표준 evidence metadata, desktop build/JAR 갱신, Grok 추가1줄. API/모델/18180접촉/새 서버/브라우저/새 세션/automation/Git/공통위키 변경0. 문서 app.js STALE1은 기존 NOTE 그대로다. main served UNKNOWN, 보조 served NOT_RUN, device NOT_RUN, 속도 개선 ms=null. 자기 report lease 종료 영수증은 본문 저장 이후 CLOSE metadata를 최종 기준으로 한다.
