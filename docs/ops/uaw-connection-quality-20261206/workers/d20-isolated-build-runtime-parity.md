# D20 격리 빌드·런타임 동등성 및 UAW 드리프트 감사

## 결론 (3줄)
1. `UAW_DRIFT` 62행 중 58행 MATCH, 4행 MISMATCH, 0행 MISSING이다.
2. 승격/복귀 경로는 중앙 권한·해시 핀·소스 동결·후보 격리·소유권 확인·공개 증거·복귀 절차를 갖추었다(정적 감사).
3. Gradle, 서버 재시작/승격, 라이브 브라우저·유료 API 실행은 브리프 금지로 **NOT_RUN**이다.

## 1. UAW.txt SHA-256 parity
- 방법: `UAW.txt`의 `UAW_DRIFT` 행을 UTF-8로 파싱하고 현재 working tree 파일 바이트의 SHA-256을 계산했다: `python -B -c "parse UAW_DRIFT rows and sha256 current files"` -> exit 0.
- 집계: TOTAL 62 / MATCH 58 / MISMATCH 4 / MISSING 0. 전체 match/mismatch 표는 `var/uaw-connection-quality-20261206/workers/d20-isolated-build-runtime-parity/summary.json`의 `uawDrift.rows`에 있다.

| UAW line | path | expected(앞 12) | actual(앞 12) | 집중 확인 지점 |
|---:|---|---|---|---|
| 239 | `main/java/com/example/lms/api/ChatApiController.java` | `535d24b30138` | `0372f883c688` | stream/sync and request-bound OAuth |
| 270 | `main/java/com/example/lms/dto/AnswerExecutionTrace.java` | `046cd70353ee` | `c4f907b947d3` | allowlist and truncation |
| 274 | `main/resources/static/js/chat.js` | `c29d9abb5c9a` | `881a5936bbef` | live delivery to the current waiting view |
| 285 | `scripts/devin_fleet_rebalancer.py` | `c5f7b686a479` | `cf68bb4c7450` | late publication and provider-stop precedence |

해석: 4개 불일치는 캠페인 최종 보고서가 소유자 검토 대상으로 남긴 외래 변경분과 같은 파일군이다. 이번 작업은 제품 소스와 `UAW.txt`를 수정하지 않았으므로 갱신 권고만 기록한다.

## 2. 승격/롤백 안전성 정적 감사

### `scripts/chat_patch_verify_cycle.py`
- 중앙 권한: worker는 coordinator에게 enqueue되고 coordinator만 `fenceWriters` port authority를 획득한다(`scripts/chat_patch_verify_cycle.py:270-293`).
- 쓰기 충돌 차단: active claim, source lease, cooperative writer를 rollout fence와 비교한다(`scripts/chat_patch_verify_cycle.py:304-359`). rollout 동안 exact target hash와 reserve paths를 lease로 동결한다(`scripts/chat_patch_verify_cycle.py:437-468`).
- 빌드 입력/출력 동일성: HEAD와 source/package fingerprint를 확인하고(`scripts/chat_patch_verify_cycle.py:480-489`), 빌드 전 expected fingerprint(`scripts/chat_patch_verify_cycle.py:753-756`)와 빌드 후 무변경(`scripts/chat_patch_verify_cycle.py:782-787`)을 강제한다.
- 테스트/아카이브: focused test는 실행 수>0, 실패 0, selector 누락 0이어야 한다(`scripts/chat_patch_verify_cycle.py:772-777`). `git.properties`의 build/commit과 JAR 안정성을 대조한다(`scripts/chat_patch_verify_cycle.py:492-514`).
- 후보/승격/공개 증거: isolated candidate PASS 후(`scripts/chat_patch_verify_cycle.py:830-896`) rollout 직전 writer/source를 재검사하고 scoped 승격에는 exact-jar·incumbent·manifest pin을 전달한다(`scripts/chat_patch_verify_cycle.py:898-953`). 공개 browser proof의 verdict·jar/build 일치 실패 시 cycle이 실패한다(`scripts/chat_patch_verify_cycle.py:1171-1190`).
- 공개 편차 표기: 최종 receipt는 `MATCH`, `CONTENT_MATCH`, `PUBLIC_STALE`, `NOT_OBSERVED`를 구분한다(`scripts/chat_patch_verify_cycle.py:1124-1132`).
- 잔여 주의: `parse_test_xml`은 XML 생성 시각 freshness를 비교하지 않는다(`scripts/chat_patch_verify_cycle.py:539-563`). 고유 per-cycle split output이 전제이며, 호출자가 `cycle-id`를 재사용하면 freshness 증거가 약해질 수 있다.

### `run/g2-runtime/manage.py`
- 승격 권한/입력 핀: coordinator role, `fenceWriters`, process ancestry를 요구하고(`run/g2-runtime/manage.py:89-95`), CLI가 검증되지 않은 main promotion을 거부하며 exact incumbent/manifest pin을 지원한다(`run/g2-runtime/manage.py:1715-1732`).
- 아티팩트 스테이징: workspace-local JAR와 외부 SHA-256을 강제하고 hashed temp 파일 검증 후 `os.replace`로 `app.jar`를 교체한다(`run/g2-runtime/manage.py:231-262`).
- 승격 순서: build timestamp와 incumbent reconciliation을 검사하고(`run/g2-runtime/manage.py:1325-1334`), 후보를 먼저 검증한 뒤(`run/g2-runtime/manage.py:1391-1394`) transaction에 이전 상태를 기록하고 main을 교체한다(`run/g2-runtime/manage.py:1408-1425`).
- 롤백: 실패 시 새 replacement를 owned identity로 종료하고 이전 release를 복구한다(`run/g2-runtime/manage.py:1433-1443`). 복구 단계는 transaction과 `current.json`에 기록되고(`run/g2-runtime/manage.py:1461-1485`) health/actuator/public heartbeat build ID를 확인한다(`run/g2-runtime/manage.py:1488-1498`).
- 프로세스 소유권: PID 재사용·protected image·identity 불일치를 막고 descendant 정리 후 port drain을 확인한다(`run/g2-runtime/manage.py:371-418`, `run/g2-runtime/manage.py:575-617`). 시작 전 포트 점유를 거부하고 main/candidate는 `proto-open=false`를 강제한다(`run/g2-runtime/manage.py:777-829`).
- 잔여 주의: rollback release 검증은 manifest 내부 `jarSha256`과 같은 release의 `app.jar`를 비교하는 자기참조 구조다(`run/g2-runtime/manage.py:193-201`). 승격은 외부 pin으로 보강되지만, rollback 시점에 manifest와 jar가 함께 사후 변조되면 독립 핀이 없다. rollback 증명은 full Playwright가 아니라 health/build-ID 중심이다(`run/g2-runtime/manage.py:1488-1498`).

## 3. active bean vs legacy 중복 클래스 격리

| 대상 | 확인 결과 | 판정 |
|---|---|---|
| `ContextOrchestrator` | 동명 파일은 `main/java/com/example/lms/service/rag/ContextOrchestrator.java` 1개뿐이며 `@Component` 활성 클래스다(`main/java/com/example/lms/service/rag/ContextOrchestrator.java:40-42`). | 격리 문제 없음 |
| `CitationGate` | canonical bean은 `com.example.lms.service.guard.CitationGate`로 `GuardConfig`가 생성한다(`main/java/com/example/lms/config/GuardConfig.java:19-21`). `com.example.lms.guard.CitationGate`는 distinct FQCN의 `@Component("legacyCitationGate")`다(`main/java/com/example/lms/guard/CitationGate.java:13-20`); deprecated prototype 2개와 nova 전용 named bean은 별도 패키지/이름이다. | FQCN/빈 이름 격리 양호. 단 legacy bean은 완전 비활성이 아니라 활성 컴포넌트다. |
| `ChatServiceLegacy` | 클래스 앞에는 `@RequiredArgsConstructor`만 있고 `@Service/@Component`가 없다(`main/java/com/example/lms/service/legacy/ChatServiceLegacy.java:152-153`). `main/java`에서 생성·@Bean·필드 주입 grep은 0건이다. 활성 `ChatService`는 `@Service`이며 `ChatWorkflow`로 위임한다(`main/java/com/example/lms/service/ChatService.java:26-30`, `main/java/com/example/lms/service/ChatService.java:60-68`). | 정적 기준 비활성 legacy, 활성 경로와 분리됨 |
| sourceSet | root main은 `main/java`/`main/resources`만 사용하고(`build.gradle.kts:910-917`), app은 intentionally empty module이다(`app/build.gradle.kts:44-52`). hygiene task는 owner mismatch를 실패 처리한다(`build.gradle.kts:296-324`). | inactive duplicate sourceSet 재유입 차단 장치 존재 |

## 4. NOT_RUN
- Gradle compile/focused tests: **NOT_RUN** — 브리프가 read-only 감사로 Gradle 실행을 금지했다.
- server restart, candidate launch, main promotion/rollback: **NOT_RUN** — runtime mutation 금지.
- live browser/public chat/paid provider calls: **NOT_RUN** — live/paid 호출 금지.
- product source, `UAW.txt`, protected docs edits: **NOT_RUN** — 허용 경로 밖.

## 5. 산출물
- 전체 JSON 표: `var/uaw-connection-quality-20261206/workers/d20-isolated-build-runtime-parity/summary.json`
- 본 보고서: `docs/ops/uaw-connection-quality-20261206/workers/d20-isolated-build-runtime-parity.md`
