# Nova Focus 지연 조사 — 2026-10-15

결론: 보존 로그에서는 **생성 구간의 긴 꼬리 → 촬영 대기와 정합하는 생성 전 대기 → 표시 진행 시간** 순으로 개선 후보가 좁혀집니다. 오늘의 기기 지연이나 성능 개선을 측정한 결과는 아닙니다. 제품 변경은 하지 않았습니다.

## 범위와 최신성

- task: `nova-latency-audit-20261015-bc86e1f3`; 조정 세션 `01a13d46-bdb4-71e4-9e49-92e2f04f000b`에 범위와 중간 발견, 공유 도구 단일 writer 배정을 전달했습니다.
- 기존 측정기: `scripts/nova_focus_timeline_receipt.py`의 `load_rows` 재사용. `scripts/benchmark_focus_fold_latency.py`도 확인했으나 mock 중심이고 시각 없는 SSE를 0으로 채우므로 이번 실측 근거로 사용하지 않았습니다.
- 처음 최근 성공 12턴으로 시작한 뒤, 꼬리와 receipt 누락을 확인하려고 같은 파일의 61턴까지 확인했습니다. 전체 파일 1,707행 중 Focus 392행입니다.
- 선택 파일: `logs/debug-events.2026-10-13.ndjson`. 이벤트 관측 기간은 **2026-10-13 00:35:44.665~14:34:37.332 KST**. 최근 성공 12턴은 13:21:21.903~14:34:37.332 KST입니다.
- `logs/debug-events.ndjson`에는 Focus 이벤트 0건입니다. 이는 현재 지연 0ms가 아니라 해당 파일에서 미관측이라는 뜻입니다. 오늘 실행/배포 버전과 과거 로그의 연결, 실제 사용자/기기 binding, 합성/실기기 출처는 확인하지 않았습니다.
- 로그 SHA-256: `5dd5d1af98fd090d1561a804ec32cdd0bf5132d40d5425ffe0edde70bbe1c9bf`; 분석 전후 동일했습니다. 기존 로그를 쓰거나 삭제하지 않았습니다.
- API/외부 모델 호출 0, 서버 기동/재시작 0, 메인 생성 0, 비밀값/인증 설정 접근 0, commit/push/전체 테스트 0. 부모 thread 직접 전달 도구는 `thread not found`였으며 최종 산출물은 플랫폼의 부모 통지로 인계합니다.

## 구간 분리 결과

| 구간 | 관측/계산 | 한계 |
|---|---|---|
| 촬영·전사 확정 이전 | NOT_OBSERVED | `focus_question_confirmed`는 서버 질문 확정이며 STT final 시각이 아님 |
| 촬영 | metrics 1/67 snapshot행; 해당 error턴에서 ready+held=149ms | 성공턴 촬영 지표 0건. 단일 실패턴을 일반화하지 않음 |
| 업로드 | null, 관측 0건 | browser RTT는 DOM에만 기록; 서버 로그에 연결되지 않음 |
| 질문 확정 후 생성 시작 | 최근 성공12: p50 272.5ms, p95 539.5ms; 전체 성공43: 최대15,062ms | Observation 생성의 monotonic 기준. 촬영/큐/메모리/입장 작업을 포함할 수 있음 |
| 생성 시작→전체 답변 준비 | 최근 성공12: p50 2,286.5ms, p95 10,015ms, 최대10,950ms; 전체 성공43: p50 6,819ms, p95 15,003.7ms, 최대46,699ms | 검색/모델/후처리를 포함한 서버 구간. provider wire 지연으로 단정 불가 |
| 첫 provider delta / 첫 유용한 답변 | null, NOT_OBSERVED | 기존 로그에 해당 단계가 없음; 전체 답변 준비를 TTFT로 사용하지 않음 |
| 답변 준비→first_visible receipt | 509ms, 919ms, n=2 | 서버 receipt 수신 시간. 브라우저 DOM callback 경계 |
| first_visible→presentation_done receipt | 12,078ms, n=1 | 실제 안경 픽셀/사용자 가시성 근거가 아님 |
| 촬영 시작→실제 렌즈 표시 E2E | null, physicalDevice=NOT_RUN | 장치 간 clock 정렬·물리 기기 관측이 없음 |

분모: 엄격한 `(serverInstanceHash, ownerHash, sessionHash, requestHash, epoch)` 기준 61턴 = 성공43 / error13 / cancelled4 / terminal 미관측1. epoch/identity가 빠진 요청행 43개는 별도 `unjoinedRows`로 남겼습니다. session lifecycle행은 요청 분모에 넣지 않았습니다. P50/P95는 성공 필터, 선형 보간 `index=(n-1)*q`, 단위 ms입니다. 서로 다른 시나리오가 섞였으므로 최근12와 전체43의 차이를 성능 개선으로 해석하면 안 됩니다.

## 상위 3개 후보와 근거

1. **생성 및 추가 모델 호출의 긴 꼬리 — 우선 조사 대상.**
   - 로그 `:190` 생성 시작→`:203` 성공 terminal: 46,699ms. terminal 내부 `focus.request.elapsedMs=46675`, 논리 모델어댑터 호출2개(5,754ms / 40,846ms), 검색 요청/허용=false, memory tookMs=0, fallbackCount=0. provider/wire/HTTP exchange 관측은 모두 false입니다. 따라서 이 턴을 검색 지연이라고 부를 근거가 없고, 실패 retry라고 단정할 수도 없습니다.
   - 현재 소스: `main/java/com/example/lms/assist/NovaFocusAnswerService.java:112`~`:118`, `:128`은 제한된 텍스트/OAuth 경로만 부분 출력 consumer와 `polish(false)`를 설정합니다. 이미지·웹 등은 이 조건에 들어가지 않습니다. `main/java/com/example/lms/service/ChatWorkflow.java:4561`~`:4575`에는 polish 비활성화가 없고 길이가 짧으면 추가 확장 호출을 하는 경로가 있습니다. 두 논리 호출의 정확한 원인이 이 분기인지는 로그에 단계명이 없어 **미확정 가설**입니다.
   - 별도 후보: `NovaFocusService.java:628`~`:631`은 이미지 usable marker가 없으면 answer 경로를 다시 호출합니다. 위 최장 턴의 원인이라고 확정하지 않았습니다.
   - 개선 후보: 기존 mock seam에서 Display의 짧은 답변 계약에 대해 첫 호출/추가 확장/이미지 verdict 재호출의 호출 수와 예산을 각각 검증한 뒤, 불필요한 두 번째 호출을 제한하고 첫 유용 문장 경로를 넓힐지 결정합니다. 설정 timeout10,000ms가 기록된 최장 턴을 hard deadline 보장으로 간주하지 마세요. 예산 설정/측정 위치는 `NovaFocusAnswerService.java:130`, `:267`~`:270`입니다. 이 조사에서는 제품 패치나 절감량을 주장하지 않습니다.

2. **촬영 결과를 기다리는 생성 전 대기 — 15초 꼬리.**
   - 로그 `:1117` 질문 확정→`:1122` 생성 시작 offset15,062ms; terminal `:1137`은17,297ms. 생성 자체는2,235ms입니다. 이 턴에는 snapshot accepted 연결 근거가 없습니다.
   - 현재 소스: `main/java/com/example/lms/assist/NovaFocusState.java:34`의 snapshot timeout15,000ms; `:327`~`:332`에서 촬영을 기다리고, `:361`~`:372`에서 미해결 source·timeout과 텍스트 fallback을 처리합니다. 시간 규모는 일치하지만 **실제 timeout 사유는 로그 부재로 미확정**입니다. queue/입장 대기도 완전히 배제하지 않았습니다.
   - 개선 후보: 기존 snapshot mock seam에서 카메라 결과 미도착/명시 실패/단일·DUAL source별 `SNAPSHOT→THINKING` 시간을 비교하고, 요청에 필요한 이미지 여부와 실패 정책을 보존하는 조기 실패·텍스트 fallback을 평가합니다. timeout을 일괄 줄이는 변경은 하지 않았습니다.

3. **답변 후 순차 표시 및 receipt 대기 — 12초 추가.**
   - 로그 `:706` terminal, `:707` first_visible(renderLatency509), `:708` presentation_done(renderLatency12587)는 같은 요청이며, `:707`→`:708`은12,078ms입니다. 별도 요청의 `:690` first_visible(renderLatency919)는 여기에 혼합하지 않았습니다. 엄격 key로 연결한 1표본입니다.
   - 현재 소스: `main/resources/static/assets/display/display-focus-flow.js:3` 기본80ms/글자, `:54` 문장 스크롤, `:63`~`:77` 순차 진행 후 완료 이벤트. `main/resources/static/assets/display/display-focus.js:77`은 first_visible/presentation_done만 receipt로 보내고 `:191`에서 서버에 POST합니다. first_useful_visible은 flow`:71`에 있지만 이 receipt allowlist에는 없습니다.
   - 개선 후보: 읽기 편안함을 보존하는 짧은 첫 문장/답변 길이/순차표시 설정을 기존 flow 합성 테스트로 비교합니다. 글자 간격만 빠르게 바꾸기 전에 첫 유용 문장 시각을 별도로 봐야 합니다. 하드웨어 표시나 RTT 절감량은 미측정입니다.

## 시계와 누락의 처리

- `NovaFocusService.java:63`, `:81`, `:87`~`:91`: `observedAtMs`는 server wall-clock, `latencyMs`는 Observation 시작 이후 `System.nanoTime`, renderLatency는 answerNano 이후입니다. 생성 구간은 **terminal latency - generation-start latency**로 계산했습니다. 서버 수신 wall-clock이나 비동기 로그 envelope `ts`를 장치 촬영 시각과 빼지 않았습니다.
- browser capture duration은 server monotonic과 더하지 않았습니다. phone/watch와 서버 사이 offset이 없으므로 **CLOCK_UNCALIBRATED**, skew 값은 미확인입니다. 없는 timestamp는 **NOT_OBSERVED**이며 clock skew라고 부르지 않습니다.
- 마스킹된 clockDomain은 현재 소스의 알려진 상수와 정확한 len/hash12가 맞을 때만 확인합니다. 알 수 없는 clock은 `clock_not_established`; timestamp 누락은 `elapsed_not_observed`; 음수/reset offset은 따로 분류합니다. null을0으로 대체하지 않습니다.
- snapshot67행 중 metrics1행, epoch 누락43행. 관측된 diagnosticDropped/Failed 최대값은0이지만 회전/보존/전송 누락 전체가 없다는 증명은 아닙니다. receipt 미관측도 렌즈 실패로 단정하지 않습니다.
- 업로드는 `display-conversate.js:351`~`:357`에서 브라우저 RTT를 구하지만 `display-focus-controls.js:460`~`:466`의 dataset에만 저장합니다. `:493`의 captureMetrics 전송은 그 업로드가 끝나기 전 데이터입니다. `NovaFocusService.java:350`~`:352`는 수신 metrics만 기록하므로 이번 로그에서 uploadMs가 없는 것이 설명됩니다.

## 도구 변경과 검증

추가 사용자 지시에 따라 공유 도구 단일 writer로 두 파일만 수정했습니다. normal lease, 현재 byte preimage, checkpoint가 있습니다.

- `scripts/nova_focus_timeline_receipt.py:79`: masked dict/list를 안정된 불투명 키로 처리. 문자열 원본이나 phone/watch 이름을 추정하지 않습니다. `:155`, `:163`에서 snapshot duplicate/source bucket에 적용합니다.
- `:102`: cameraHeldMs가 있어도 cameraReadyMs가 없으면 captureMs=null / missing_camera_ready. 실제0은 보존합니다.
- `scripts/test_nova_focus_timeline_receipt.py:250`: 마스킹 source/capture identity, key 순서가 다른 중복, 서로 다른 source, missing-ready fixture. **RED: TypeError2 + assertion failure1 → GREEN: 기존 포함15/15.** 실제13일 로그도 예외 없이 파싱합니다.
- 기존 도구의89 receipt는 실제89턴이라는 뜻이 아닙니다. `(requestHash,epoch)` 그룹이라 epoch 없는 snapshot-only28그룹이 별도 생깁니다. 전용 감사기는 이를 실제턴 분모에 합치지 않고61턴/미연결43행으로 분리합니다. 공유 도구의 그룹 정책은 이번 단일 버그 수정 범위에서 유지했습니다.
- 전용 감사기10/10 합성 테스트 PASS. 제품/하드웨어 테스트가 아닙니다. 원본 parser를 재사용하면서 clock/identity/중복/누락을 보수적으로 다룹니다. `results.json`에 원본 파일 해시, 행 참조, turn별 계산과 누락 이유가 있습니다.
- 공유 도구 검증 run: `7e427d32-4b5c-4641-bd67-bc4346b6da62`. runner의 일반 totals parser는 unittest를0건으로 표시하지만 `verify-receipt/command.log`에 **Ran15 / OK**가 있습니다. 0건을 테스트 PASS 근거로 사용하지 않았습니다.
- `wiki_refresh.py --changed`는 영향 페이지0 / 쓰기0 / LLM0. `wiki_lint.py` PASS(21페이지, issues0).

재현 명령(프로젝트 루트, 전부 로컬/stdlib):

```powershell
python -B -m unittest scripts.test_nova_focus_timeline_receipt
python -B -m unittest discover -s tools/nova-latency-audit-20261015 -p test_audit.py
python -B tools/nova-latency-audit-20261015/audit.py logs/debug-events.2026-10-13.ndjson
python -B -c "from scripts.nova_focus_timeline_receipt import load_rows,build_receipts; r=build_receipts(load_rows('logs/debug-events.2026-10-13.ndjson')); print(r['requestCount'],r['inputRowCount'])"
```

현재 읽은 제품 소스 sha256 앞16자리: NovaFocusService=`8f8699529a8c4f3c`, NovaFocusState=`bee4bfb4b01900ab`, NovaFocusAnswerService=`7c79c453a5f539de`, display-focus-flow=`2f1225251d2fef5f`, display-focus-controls=`6b6342857eb9a830`, ChatWorkflow=`94bdc1f3a012eaa7`. 이 해시는 **현재 소스 식별자이며 과거 로그를 만든 실행 버전 증명은 아닙니다**. 활성 sourceSets는 `build.gradle.kts:830`~`:847`에서 main/java, main/resources, src/test/java로 확인했습니다.

한 줄: 생성의 추가 호출·긴 꼬리를 먼저 좁히고, 촬영 대기와 표시 진행을 별도로 평가해야 하며, 오늘 실기기 E2E·첫 유용 답변·업로드 지연은 아직 NOT_RUN/NOT_OBSERVED입니다.
