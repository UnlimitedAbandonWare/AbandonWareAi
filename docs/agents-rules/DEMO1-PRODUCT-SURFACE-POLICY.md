# DEMO1-PRODUCT-SURFACE-POLICY — 제품별 답변 공개 계약

> T1 · device=mrbd/fold6/web-chat · facet=behavior · 2026-10-25. 아래는 사용자 확정 정책이며 구현·배포 완료 보고가 아니다.

## 1. 범위와 우선순위

- 근거: 사용자 2026-10-25 10:12 KST(`Sentinel_dbc67e2a7b348191b3f9725909f875c2`)의 제품 분리 지시와 같은 작업의 최신 위임 계약. 안경과 휴대폰 동반 화면은 생성 중 핵심 답변을 점진 표시하고 URL·검색 스니펫·내부 진단을 숨긴다. 메인 챗봇은 별도 운영으로 출처 URL·안전한 진단을 포함한다.
- 제품 식별: `DISPLAY`=Meta Ray-Ban Display 렌즈, `DISPLAY_PHONE`=그 휴대폰 동반 화면, `MAIN_CHAT`=메인 `/chat` chat-ui. 같은 휴대폰에서 `/chat`을 열어도 MAIN_CHAT이다. 기기 이름이나 공통 모델만으로 정책을 공유하지 않는다. 공개 내용 정책은 `DISPLAY_PHONE = DISPLAY`; 렌즈 geometry는 휴대폰 전체 화면이나 메인에 복제하지 않는다.
- 같은 제품·같은 측면에서 최신 사용자 지시가 우선한다. T4 과거 보고·브리프의 “휴대폰에서 원문/grounding 확인” 문구는 보존하되 최신 공개 정책의 근거로 사용하지 않는다. URL 숨김·핵심만·렌즈 줄예산을 전 제품 공통 규칙으로 만들지 않는다. 문서 등급은 [DEMO1-DOC-TIER](DEMO1-DOC-TIER.md)를 따른다.

## 2. 두 제품 정책 행렬

| 제품 | 공개 시점 | 답변 길이·내용 | 출처·검색 내용 | 진단 |
|---|---|---|---|---|
| DISPLAY | 기존 발화 종료·트리거 조건 충족 후, 생성 중 공개 가능한 핵심 답변 delta를 점진 표시 | 읽을 수 있는 핵심 답변. 기존 렌즈 표시·페이지 예산 유지 | URL·출처 링크·검색 스니펫 숨김. 검색 근거는 내부에서 유지 | 내부 진단 숨김. 필요한 연결/실패 안내는 짧고 안전한 사용자 문구로 표시 |
| DISPLAY_PHONE | DISPLAY와 같은 생성 중 공개 정책 | 같은 사용자용 핵심 답변. “폰에서 출처 확인” 우회 표시 금지 | URL·출처 링크·검색 스니펫 숨김 | 내부 진단 숨김. 기존 입력·설정·복구 조작 유지 |
| MAIN_CHAT | 별도 메인 공개 설정·현행 계약 유지. DISPLAY 정책만으로 메인 공개 시점을 변경하지 않음 | 질문에 필요한 길이·상세와 기존 사용자 설정 유지. 렌즈 줄/글자 제한 적용 금지 | 실제 사용한 근거의 출처 URL 보존. 인용 내용은 기존 정제·공개 허용 경계 통과 필요; 원시 검색 payload 공개 금지 | 허용 목록·마스킹을 통과한 안전한 진단과 기존 표시 선호 유지 |

검사 표식: `DISPLAY: URL=0`, `DISPLAY: diagnostics=hidden`; `MAIN_CHAT: URL=preserve`, `MAIN_CHAT: diagnostics=allowlisted`.

공통 불변식 `ALL: secrets=hidden; raw_reasoning=hidden`: 비밀키·토큰·쿠키·인증 헤더·비공개 환경값·원시 추론은 어느 화면에도 노출하지 않는다. 모델 답변과 내부 추론/도구 이벤트를 구분한다. 검색 실패·불확실성은 짧고 정직한 사용자 안내로 보존하며 가짜 출처를 만들지 않는다. [DEMO1-EVIDENCE-ZERO-RELEASE](DEMO1-EVIDENCE-ZERO-RELEASE.md)의 근거 진실성·정제 경계를 유지한다. 새 인증 우회·권한 확대·검사 완화는 이 정책의 일부가 아니다.

## 3. 생성 표시와 대화 동작의 경계

- `UTTERANCE_END_REQUIRED`: 생성 중 표시란 사용자가 말하는 중 답변을 시작하라는 뜻이 아니다. 기존 발화 종료 대기·트리거·마이크 시작 조건을 보존한다.
- `CONTINUITY_PRESERVED`, `CAMERA_MODE_PRESERVED`: 후속 대화·이력·기존 답변 유지/종료 동작, 카메라 모드·같은 턴 사진 전달·기존 동작 설정을 보존한다. 텍스트 공개 정책을 바꾸며 카메라 모드나 입력 소유권을 초기화하지 않는다.
- `PROVIDER_DELTA_BEFORE_COMPLETE`: 실제 생성 스트리밍 판정은 제공자 생성 완료 전에 받은 공개 가능한 답변 delta가 같은 요청/턴으로 사용자 화면에 도착했는지 확인한다. 공개 전 정제는 매 delta와 누적 경계에 적용하여 분할 URL·진단·비밀값이 중간 프레임에도 노출되지 않게 한다.
- `COMPLETED_TEXT_CHUNKS != PROVIDER_STREAM`: 완성 답을 잘라 SSE/타이핑 효과로 보내는 동작은 완료 후 분할 전송이다. token 이벤트·첫 본문 시간·화면 애니메이션만으로 실제 생성 스트리밍을 주장하지 않는다. 제공자가 지원하지 않거나 증거가 없으면 해당 경로는 `NOT_RUN` 또는 완료 후 표시로 분류한다.
- `CANCEL_AND_STALE_TURN`: Stop/취소·실패·재연결·턴 교체 뒤 이전 delta가 답변/카메라/후속 대화를 되살리지 않아야 한다. partial과 완료/실패 상태, 중복/역순 수신을 구분한다.

## 4. 에이전트 작업·검증·배포 체크

1. 브리프 첫 줄에 제품(`DISPLAY`, `DISPLAY_PHONE`, `MAIN_CHAT`)과 소유 파일·출력 경로를 적는다. 실제 lease/journal/checkpoint와 preimage SHA를 확인한다. 다른 담당 파일은 소유권 조정 후 변경하고, 기존 변경·assert·provider를 보존한다. “10개 세션”은 제품 정책을 10개 만들거나 hot file의 writer를 늘리는 근거가 아니다.
2. `SAME_RED_GREEN`: 같은 focused 검사·fixture·assert·대상 버전을 RED→최소 변경→GREEN으로 대조한다. DISPLAY/PHONE 중간·최종 프레임에서 URL/검색 스니펫/내부 진단 부재, MAIN_CHAT 출처 URL·허용 진단 보존, 전 화면 비밀·원시 추론 부재를 검사한다. URL이 delta 경계에서 나뉜 경우도 포함한다. 전체 테스트·assert 완화는 금지한다.
3. 실제 스트리밍은 생성 완료를 제어하는 deterministic fixture로 완료 전 delta→서버→클라이언트→화면의 순서를 검증한다. provider 완료 시각·첫 delta·첫 본문·완료와 동일 요청/턴/버전을 연결한다. 생성 전에 공개할 안전한 본문이 없는 경우를 성공으로 꾸미지 않는다. 취소/late/중복, 발화 종료, 연속 대화, 카메라 모드 보존도 집중 검사한다. 문서 정적 검사 PASS는 이 런타임 증거를 대체하지 않는다.
4. 렌즈 UI를 변경한 담당은 전후 `python -B scripts/mrbd_visual_gate.py`와 실제 Meta Display 링크의 600x600 렌더·PNG·results.json을 확보한다. PHONE 화면도 별도로 확인한다. 메인 판정은 [PRIMARY_SURFACE](../PRIMARY_SURFACE.md)의 `/chat` chat-ui에서 한다. debug/interview 화면·ACK·연결 성공은 제품 화면 검증을 대체하지 않는다.
5. 결과는 파일:줄·SHA, RED/GREEN 명령·건수·종료코드, 문서/소스/빌드/배포/실화면/실기기를 구분한다. 현재 수정이 반영된 live 18180 증거 없이 제품 DONE을 선언하지 않는다. 공식 Gradle `native-platform.dll` 실패와 현재 배포 동일성이 미해결이면 해당 단계는 별도 HOLD/NOT_RUN이다. PID75420/run20261025-090732-3c6c272d 관측만으로 새 배포 성공을 주장하지 않는다.

이번 초기 문서 위임의 상태는 `DEPLOYMENT=NOT_RUN`; 실제 유료 모델 호출·서버 재시작은 수행하지 않는다. 이는 이번 단계의 실행 범위이며 상시 재시작 허용 규칙을 변경하지 않는다. 후속 담당은 최신 단계 지시·기존 승인 범위를 확인한다.

## 5. 현재 소스 앵커와 남은 차이 (2026-10-25 확인)

- `main/java/com/example/lms/assist/NovaFocusState.java:87,90`: 현재 투영은 렌즈에서만 `lensText`와 grounding/modelOutcome 제거를 적용하고 휴대폰에는 원문/grounding을 남긴다. 최신 PHONE 공개 계약의 구현·회귀·실화면 확인은 별도 담당의 남은 작업이다. 이 문서는 코드를 바꾸거나 이미 준수한다고 선언하지 않는다.
- `data/agent-handoff/codex-autonomy/r6-rag-priority-review-20261025/REPORT.md`: 메인 `/chat`의 완료 후 분할 전송 관측과 기존 5건 수정의 독립 검토 기록이다. 최신 사용자 결정 전의 “사용자 확인” 항목은 위 확정 계약을 다시 묻는 근거가 아니다. 기존 보고 자체는 덮어쓰지 않는다.
- `WebSearchRetriever.java` 보조 URL, `ChatHarmonyTracePostprocessor.java` 도메인 문장 경계, `OllamaNativeChatModel.java` finish metadata, `chat.js` reader 정리, `scripts/chat_sse_single_send.py` firstBodyMs 계측의 기존 5건 수정은 보존 대상이다. 이 문서 작업의 코드 변경은 0건이다.

## 6. 후속 코드 수렴 기록 (2026-12-09 append-only)

- §5(`2026-10-25`) 시점의 `NovaFocusState.java:87,90` 차이는 후속 반영되어, 현행 `NovaFocusState.forTarget(surface)`(`main/java/com/example/lms/assist/NovaFocusState.java:91-105`)가 `lens`와 `fold` 모두에 `displayText`·`grounding=null`·`modelOutcome=null`을 적용하며 `DisplayConversateController.java:371-375`가 이를 투영한다. (`lensHeadline` 280자 제한은 `lens`에만 적용된다.)

## 7. MAIN_CHAT 제품 우선

- 답변·검색·생성·저장·복구 문제는 같은 요청으로 활성 소스의 정의와 호출부를 따라 최초 실패를 재현한다. 응답 엔진이면 Java를 우선 최소 수정한다. 표시·SSE 처리, 배포, DB, 도구가 원인이면 해당 계층만 다룬다. 이미 해결된 건은 같은 입력의 검증 결과를 재사용한다.
- 기존 검사와 도구를 먼저 쓴다. 규칙이나 도구가 제품 작업을 막는 사실이 확인되면 그 원인만 바로잡고 원래 요청의 §4 검증으로 돌아간다. 보조 도구 추가나 파일 변경 비율을 제품 성과로 세지 않는다.
- 보안·권한·비용 제한과 프로토콜의 의미는 기존 소유 규칙·타입·회귀 검사에 유지한다. 기본값과 단위는 기존 설정 및 소비자를 대조한다. 사용자·요청별 남은 시간과 검색량은 해당 요청 문맥에서, 작업별 편성과 실행 결과는 현재 작업 기록에서 확인한다. 예를 들어 `ChatApiController.java:1195–1198`은 요청과 검색의 제한을 `TimeBudget`에 적용한다. 과거 실행값을 전역 기본값으로 옮기지 않는다.
