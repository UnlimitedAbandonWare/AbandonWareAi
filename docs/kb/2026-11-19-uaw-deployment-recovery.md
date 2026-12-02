# UAW 배포 소스 복구와 역할별 응답 검증

2026-11-19 KST · 데스크톱 정본 및 격리 서버

정본에 없던 앱 입력 2,375개를 복구했다. 기존 경로를 덮어쓰지 않았으며 7개 Java 파일은 소유자를 확인할 수 없는 리스에 걸려 있다. 격리 빌드는 이 7개만 검증된 오버레이에서 읽는다. 별도 입력 없이 실행한 정본 빌드는 해당 Java 의존성을 해석하지 못했고, 오버레이를 추가한 `:compileJava :processResources :bootJar`는 통과했다.

## 원인과 재현

- **소스 결손** — Git 인덱스의 삭제 경로에는 희소 체크아웃 제외 표식이 없었다. 기준은 루트 `main/java`, `main/resources`와 현재 `build.gradle.kts`다. Git blob 또는 보존된 변경 결과의 SHA-256을 맞춘 파일만 가져왔다. 복구 기록의 첫 묶음 2,374개는 `restore-canonical-applied.json`에 파일별 SHA-256이 있다. G2 교정 어댑터는 별도로 복구했다.
- **기동 의존성** — 첫 JAR은 컴파일됐지만 `logback-spring.xml`이 참조하는 `AwxBuildTagConverter`를 로딩하지 못했다. `AwxBuildTag`와 변환기 모두 실행 클래스의 `javap -p -s -c`와 일치하는 소스를 복구했다. 그 후 부팅에서 `redis/chat_admission.lua` 결손을 확인했고 활성 클래스패스 리소스 130개를 복구했다. LangChain4j 버전 검사도 통과했다.
- **G2 교정** — 로컬 규칙만 사용하는 `G2ProofreadAgent` 소스를 복구했다. 기록된 파일 해시, 후보 인터페이스 컴파일, 운영 클래스의 메서드 및 바이트코드 대조를 통과했다. 검색·다중 에이전트의 다른 보존 후보는 코드 불일치 또는 의존성 결손이 확인됐다.

## 역할별 동작

| 역할 | 확인할 동작 | 검증 |
| --- | --- | --- |
| 면접관 | 서버의 보류 상태를 명시하고, 보류 문구를 답변이나 요약 카드로 선택하지 못하게 한다. 출력 연결에는 `LOADING` 이후 `HELD`를 전달한다. 일반 답변은 사용자가 검토 후 전달한다. | `/api/chat/sync`의 공개 `answerHeld` 플래그, 실제 잭슨 JSON, 실제 로컬 상태 API, Edge |
| 개발자 | 과거 답변의 근거와 왕복 시간은 해당 요청에 묶인다. 과거 근거를 여는 동안에도 현재 요청의 처리 상태는 유지된다. | Node 계약 및 DOM 검사, 실제 Edge에서 완료된 요청과 처리 중 요청을 교차 재현 |
| 표시 장치와 Dabark | 기존 G2 실패 복귀 최적화와 Dabark 카메라 클라이언트 파일은 후보에 포함된다. Fold 촬영 순간의 프레임 사용과 렌즈 표시는 장치 세션으로 따로 측정한다. | 후보의 HTTP 응답과 JAR 자산이 바이트 단위로 일치. 실제 기기와 실제 모델 지연은 미측정 |

서버의 보류 문구에는 내부 프로젝션 마커가 없다. 응답에는 고정 값 `answerHeld: true`만 추가하고 일반 응답에서는 해당 필드를 생략한다. 서버의 내부 판단 계획이나 근거 점수 원문은 응답에 추가하지 않는다.

## 배포 판정과 반복 측정

1. 복구 대상의 정본 경로, 출처, 해시, 파일의 부재 여부, 리스 판정을 함께 고정한다. 기존 운영 파일의 내용은 입증된 새 산출물로 비교한다.
2. `compileJava`, `processResources`, `bootJar`, `checkLangchain4jVersionPurity`의 종료 코드를 기록한다. 런타임의 클래스 로더가 참조하는 로깅 변환기와 Redis 스크립트를 JAR에서 확인한다.
3. H2와 별도 포트에서 후보를 띄운다. 소유 PID가 맞는지 확인하고 `/chat` 200, Actuator `UP`, 역할별 정적 자산의 응답 해시를 대조한다. 브라우저에서 실행 상태와 보류 상태를 각각 재현한다.
4. 운영에 이미 있는 클래스 및 리소스를 새 후보와 비교한다. 이번 대조에서 운영 클래스 4,235개 중 62개가 후보에 빠졌으며 최상위 클래스는 31개다. 리소스 경로 차이 36개는 JAR 최상위로 옮겨진 메타데이터 3개, Soniox 사이드카의 설치 결과 31개, 기존 백업 JS 2개로 확인했다. Soniox와 WebSocket 패키지는 잠금 파일로 오프라인 설치한 뒤 Node에서 불러왔다. 기존 Java 라이브러리도 모두 포함된다. 운영에 필요한 클래스 차이를 소스로 복원하거나 기능 동등성을 입증한 뒤 기존 운영 절차로 승격한다.
5. 성능은 같은 질문과 같은 근거 입력을 사용해 시작부터 첫 유용한 응답·완료까지 p50과 p95, 표본 수, 오류·보류·타임아웃을 함께 기록한다. 이전 G2 합성 시험의 p95 318 → 168ms는 별도 결과다. 이번 검증의 운영 지연이나 실물 안경 표시 시간으로 합산하지 않는다.

## 근거 위치

- `var/uaw-deploy-recovery-20261119/build-recovered-v6.log` 및 `build-canonical.log`
- `var/uaw-deploy-recovery-20261119/restore-canonical-applied.json` 및 `main-vs-candidate.json`
- `var/uaw-deploy-recovery-20261119/candidate-19950/http-smoke.json` 및 `browser-regression.json`
- `var/uaw-deploy-recovery-20261119/held-wire-serialization.json` 및 `candidate-19953/held-relay.json`
- `var/uaw-deploy-recovery-20261119/devin-role-evidence.json`

