# R8 실제 mount 교차검사 — 2026-10-15

교차검사 산출물은 준비됐습니다. P1은 담당 writer 수정 후 GREEN이며 P2/P3/P4는 후속 수정 담당자에게 인계했습니다. 제품 전체 완료·실기기 성공을 뜻하지 않습니다.

- 계약: DEMO1-DISPLAY-FIVE-HOUR-20261015-R8-MOUNT-401a9cfe
- ProjectRoot: `C:\AbandonWare\demo-1\demo-1\src`
- Task: `nova-input-mount-audit-20261015-401a9cfe`; agent `codex-r8-mount`
- R8 소유: `tools/nova-input-mount-audit-20261015/`의 신규 검증 산출물만. 제품 변경 0.
- 제품 단일 writer/수신자: 조정 세션 `01a13d46-bdb4-71e4-9e49-92e2f04f000b`.
- 근거 시각: full-mount-04의 run.json/command.log. 이후 writer 변경에는 재검증이 필요합니다.

## 확인 결과

| 항목 | 직접 관측 | 판정 / 인계 앵커 |
|---|---|---|
| P1 active Focus SELECT | 초기 실제 HTML 구성은 picker hidden/POST0, slim fixture는 close POST1. 수정 뒤 full fixture에서도 close POST1 | GREEN; `meta/receiver.js:412`의 active Focus + gesture ON SELECT만 기존 picker 열기. R8은 수정하지 않음 |
| P2 pending open 중 close | settings/read 정상 완료 후 open(seq1)을 지연. close(seq2) 수신, open 응답, 동일 seq 재poll 뒤 close0(기대1) | RED; `display-focus-controls.js:410` busy 반환과 `:702` 선소비 조합 |
| P3 첫 설정 읽기 전 pick | 첫 connect pick(seq3), settings/read 지연, readback에서 gesture ON 확인. 같은 seq poll 뒤 open0(기대1) | RED; `display-focus-controls.js:371`, `:410`, `:684`, `:702` |
| P4 실제 textarea Enter | HTML의 사진 별칭/루나 대본/답변 지침/메모리 입력 4곳에서 preventDefault=true. INPUT Enter control은 false | RED; `app.js:422`, `:424`, `:427`. 실제 textarea `index.html:109`, `:115`, `:137`, `:173` |
| 경계 control | idle 선택·취소·재열기, OFF, repeat/IME/편집 입력 보호, pagehide listener 정리, Fold BACK close1, 실제 settings/read paint | full-mount-04에서 PASS |

P4의 줄바꿈 허용은 `index.html:137`에도 명시돼 있습니다. 단위 arbiter가 action을 accepted로 반환한 것만으로 picker/실행/취소 완료를 주장할 수 없습니다.

## 실행 근거

| run | runId | exit | 실제 집계 / 의미 |
|---|---|---:|---|
| r3-p1-baseline | ca054d16-00d4-4867-92d1-bb3eabb28974 | 1 | R3 full HTML P1 독립 RED: picker=false/POST0; slim=true/POST1 |
| full-mount-01 | 4d043957-df53-46ed-b169-028a7bafa25f | 1 | 첫 자체 full script fixture: 11 cases/42 assertions, P1+P4 RED |
| full-mount-02 | 14a14848-bd09-4734-a3ba-b2a8f8b25e74 | 1 | 실제 textarea4 및 app inline까지 확장: 14 cases/54 assertions |
| focused-units-01 | 961e1e51-985d-4285-831f-1d1f33ceb310 | 1 | Node XML 23 tests: 22 PASS/1 FAIL. writer가 arbiter 로드를 추가한 회귀 RED |
| full-mount-03 | 56a2aab7-bb71-4e92-8619-80109617f8b3 | 1 | 17 cases/63 assertions. P2 증거는 아래 실제 tick 재검사로 대체 |
| full-mount-04 | 0720ebbf-e951-43d2-88a5-c612a9cd7602 | 1 | **17 cases/65 실행 assertions, 11 PASS/6 FAIL, harness PASS, sourceStable=true**. P1 GREEN, P2/P3+P4 4개 RED |
| focused-units-02 | ebb67a14-439d-4e6f-98b2-17cb593ce64c | 0 | Node XML **23/23 PASS**, product mount의 남은 6 FAIL과 별도 |

각 실행의 `runs/<run>/run.json`, `command.log`는 원본 그대로 보존합니다. Node JUnit이 최상위 testcase를 내보내 기존 runner의 totals는 0으로 표시됩니다. 위 23건은 실제 `tests.xml`의 testcase/failure/error를 직접 파싱한 값이며 0건 실행으로 해석하지 않습니다. 새 audit는 독자 JSON case/assertion 수를 명시하므로 JUnit 집계 0을 PASS 근거로 쓰지 않습니다.

## fixture와 재현

`mount-audit.cjs` SHA-256: `738c19d01b188a25588e29465d30ab7352e38356b8a06dc093b2a1a6d0cca508`.

```powershell
node tools/nova-input-mount-audit-20261015/mount-audit.cjs --assert-fixed
node tools/nova-input-mount-audit-20261015/mount-audit.cjs --only P1 --assert-fixed
node tools/nova-input-mount-audit-20261015/mount-audit.cjs --only P2 --assert-fixed
node tools/nova-input-mount-audit-20261015/mount-audit.cjs --only P3 --assert-fixed
node tools/nova-input-mount-audit-20261015/mount-audit.cjs --only P4 --assert-fixed
```

실제 `meta/index.html:85`~`:89`의 외부 JS 7개와 `index.html:6`~`:8`의 외부 JS 13개+inline 1개를 원문 전체로 실행합니다. 제품 함수 절단·치환 0. 비교용 slim 3-script control은 C1로 따로 표시합니다. Conversate createClient를 투명 감싸 반환 참조만 보관하며 원 구현·인자는 그대로입니다. app poll은 실제 `tick` 타이머를 호출하므로 pending open 세대를 reconnect로 바꾸지 않습니다.

입력 DOM은 현재 HTML의 실제 ID/태그로 구성합니다. 가짜 DOM·타이머·시계·fetch 응답은 합성입니다. 렌더 지오메트리/네이티브 브라우저 default action/실장비는 검증하지 않습니다. assertion은 직접 호출한 eq/ok 횟수이며 실패 뒤 미실행 assertion은 세지 않습니다. exit2=fixture 오류/입력 변경, exit1=요구 동작 실패, 옵션 없는 exit0=관측 수집 정상으로 제품 GREEN과 다릅니다.

HTML/JS/test 입력별 SHA-256은 command.log의 sourceHashes에 있고 읽은 뒤 해시를 다시 확인합니다. 원자적 전체-tree snapshot을 주장하지 않습니다. full-mount-04의 receiver는 `cfd571208e1a1e5efaf89e9b9c96b9b9f8041676e9f40e10e27f196a74a20a30`, app은 `d342a8f1aa37d65b9e4e798f18562a969c160b340ba9cfad698f2d409ff8da70`, controls는 `6b6342857eb9a8303e1006f95b9c708844b21c81de040d4d58b81a4223db4337`입니다.

## 경계·인계

- 실제기기/served build/provider 속도/입력→첫 표시 지연은 NOT_RUN. 지연 필드는 null, 미측정을 0으로 채우지 않았습니다.
- main18180 시작·재시작·생성 0, 모델/유료 API 0, 새 세션 0, Gradle/shared build 쓰기 0. 인증/guest/PROTO_OPEN/Caddy/DB/비밀값/Git 조작 0.
- 원본 AGENTS.md 직접 읽기는 접근 거부여서 사용자 제공 전문을 적용했습니다. entry bus는 resource-operation-rejected였고 우회하지 않았습니다. 읽기/격리 검증은 계속했습니다.
- 정상 native lease `18158bd8d0764bffade8840c42ced891`와 absent preimage checkpoint 적용. 실수로 같은 범위에 호출한 두 번째 scope claim은 자기 lease 중복으로 거절됐고 추가 lease 획득/강제 해제 없이 기존 native lease를 사용했습니다. agent=codex로 intent declare/check PASS.
- 첫 발견/후속 결과는 조정 세션에 실제 전송됐습니다. 최초 source parent 직접 전송은 thread not found였으므로 최종 플랫폼 알림을 전달 경로로 둡니다.
- 조정 세션의 11:34 KST 후속 지시에 따라 P2/P3/P4 제품 writer 소유를 유지하며 fixture와 기존 run을 보존합니다. 이후 제품 GREEN 주장은 담당자 수정 뒤 동일 fixture 재실행이 필요합니다.
- 공통 wiki/PROJECT_STATUS는 R8이 쓰지 않습니다. 부모의 최종 직렬 갱신 후보: `docs/wiki/meta-display-nova-focus.md`의 입력/gesture 경계와 합성·실기기 구분.

IDEA: 전체 실제 스크립트 mount 교차검사를 독립 도구에 반영했습니다. PLUS: 단일 fixture의 --only 분기로 P1/P2/P3/P4를 분리해 writer가 같은 소스로 재검사할 수 있습니다(제품 추가 파일 0). CHALLENGE 없음.

한 줄: P1 GREEN을 독립 확인했고, 단위 23 PASS가 놓친 P2/P3·textarea4 RED를 전체 실제 스크립트 fixture로 담당 writer에게 넘겼습니다.
