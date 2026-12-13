# Carbon·Hydrogen 협업과 Codex Desktop 지휘권 인계 검증

## 2026-12-07 후속 실서비스 검증

**전체 PARTIAL, 수락 13/16.** 이전 캠페인은 14/16이었다. A13과 A15는 부분 검증이며 D19 반례로 A08을 다시 열었다. 공개 `/chat`에서 HTTPS 200을 확인했다. 다음 제품 턴들은 공개 서버와 구분되는 프로젝트 소유 로컬 18180에서 수행했다. 현재 수락표는 실행 원장의 `followUp.acceptance`에 있다. 원래 수락표와 영수증은 최초 캠페인 기록으로 보관했다. `followUp`에는 각 후속 변경의 SHA-256, 검사 명령, 20개 역할과 실행 ID가 있다. [실행 원장](EVIDENCE.json)

| 실제로 확인한 경로 | 관측 결과 |
|---|---|
| 공식 Antigravity Desktop | 2.38.0.0의 자식 MCP 서버와 등록 도구 10개, 다른 네이티브 턴의 훅을 확인했다. 이번 지시의 사용자 턴, Carbon 지휘와 Hydrogen 실행, 스킬·MCP 반환·수신 ACK의 연결은 미확인이다. Codex에서 호출한 읽기 전용 pulse는 별도 영수증이다. |
| 외부 검색과 답변 | `4a2ee69e4e74`에서 Naver와 Brave가 각각 HTTP 200을 반환했다. 프롬프트에 쓸 수 있는 근거 3건이 있었고, 검증기가 답변 공개를 보류했다. 실제 응답 모델은 ChatGPT OAuth `gpt-5.6-sol`이다. |
| 소유자 첨부 문서와 화면 | `e26efca1ef0a`에서 첨부 1개가 허용되고, 브라우저가 근거 1개와 최종 SSE 이벤트를 받았다. 답변에서 기대한 관계 3개를 확인했고 최종 검증은 APPROVE였다. 해당 턴의 공개 트레이스에서 KG가 제공한 근거는 0건이었다. |
| 소유자 첨부 인덱스 | `7d788514b26c`의 정상 내보내기에서 텍스트 TEXT_READY, 벡터 READY, 그래프 PARTIAL_INDEXED를 확인했다. 사용한 벡터 백엔드와 Neo4j 쓰기 횟수·실패 사유는 해당 응답의 공개 필드에 없다. |
| 기기 및 세션 | Meta 가상 입력의 즉시 응답은 PROCESSING_FAILED를 표시했다. 이후 같은 입력에서 안내 카드(CUE)와 가상 ACK 200을 받았다. 즉시 응답은 비동기 처리 전의 공개 상태여서 답변 제공자의 성공·실패는 미확인이다. G2 브라우저 미리보기의 두 턴은 같은 세션에서 지정한 값을 회상했다. G2 Java 네이티브 진입점 격리 검사 9/9에서 가상 Bearer의 모델 목록, 채팅 응답, 같은 자격의 세 턴을 확인했다. 두 실물 기기의 입력부터 표시까지 식별할 영수증은 미확인이다. |
| 실패한 실제 SSE | `c893a368b69f`에서 검색 근거 3건을 승격한 뒤 검증과 최종화 사이에 StackOverflowError가 기록됐다. 사용자가 볼 최종 이벤트가 없었다. 최초 원인 프레임은 미확인이다. |

**수정과 검증.** 검증용 개체 추출기가 일반 프롬프트를 구성할 때 원래 답변의 검색 근거 수, 빈 근거 여부와 세션 기억 관련 관측값 3개를 덮어썼다. 실제 프롬프트 빌더와 추출기로 이를 재현하고 답변에 귀속된 5개 필드만 복원했다. 후속 회귀에서 어긋났던 검증문 4개가 통과했고 소유 테스트 클래스 전체 97건이 통과했다. 인용 가능한 근거 수는 수정 전에도 이 경로에서 보존됐다. 답변 공개 기준과 외부 공급자 호출 결과는 독립적으로 평가된다. [검증기 구현](../../../main/java/com/example/lms/service/FactVerifierService.java) · [회귀 테스트](../../../src/test/java/com/example/lms/service/FinalVerifierRuntimeContractTest.java)

컨텍스트 압축 스킬은 현재 지시 참조와 리비전을 인계한다. 교체 워커는 이전 영수증을 실행 ID·소스·지문에 묶인 참고 자료로 받을 수 있다. 독립 검증자를 확인할 수 없는 부분 검사는 계속 실행할 목록에 남는다. 적용 전후 확인한 관련 테스트에서 71건이 통과했고 기존 실패 2건은 수정 전 소스로 재현됐다. 공식 Desktop과 GPT Pro 개인 기억은 각각 별도 접근 경계에 있다. [교체 워커](../../../scripts/devin_fleet_rebalancer.py) · [압축 스킬](../../../.agents/skills/demo1-codex-context-compaction/SKILL.md)

카탈로그의 실패 3건은 누락된 문서 2개를 복원해 해결했다. 카탈로그 테스트 26/26과 등록 대상 22개 확인이 통과했다. `WebSearchProvider` import는 후속 작업 시작 시 이미 실제 패키지를 가리켰다. 그 상태에서 전체 테스트 소스 컴파일과 집중 Java 검사 78/78이 통과했다. Meta의 미사용 sync 투영기를 연결하는 시안은 실제 UI 동선을 확인한 뒤 변경 전 지문으로 철회했다. [도구 색인](../../agent-tooling/MULTI_AGENT_TOOLS_INDEX.md) · [Devin 도구 안내](../../agent-tooling/DEVIN_ALGORITHM_TOOLS_GUIDE.md)

**제품 경로에서 추가로 채택한 수정.** Meta `canPrepareManual`은 서버가 명시적으로 소유권 획득을 허용한 빈 READY 채널에서 사용자의 열기 동작을 허용한다. 실제 서빙한 후보 JAR의 자바스크립트 지문이 맞았고 브라우저 클릭 뒤 `focus/open` 200, 현재 기기 소유권, 질문 양식까지 확인했다. 제어 행렬 8/9 → 9/9, 기존 Meta JS 97/97, 렌즈 시각 회귀 전후 17/17이었다. 실제 서비스에서 이어진 질문 시험은 `phone-test` 초기화 HTTP 429에서 종료했다. 질문 제출은 0건이다. [Meta 제어](../../../main/resources/static/assets/display/display-focus-controls.js) · [회귀 검사](../../../scripts/meta_display_conversate_client_tests.cjs)

채팅 컨트롤러가 내부 스트림을 닫은 후 상위 예외 처리에서 오류 전송을 시도하는 순서 때문에 복구 가능한 오류가 실시간 연결과 재생에서 모두 누락됐다. 현재 소스는 일반 예외, AssertionError, StackOverflowError에 대해 공개 가능한 오류와 종료를 한 번 전달한다. 독립 리뷰에서 확인한 LinkageError의 기존 종료 처리와 사용자가 이미 수락받은 취소도 검증했다. 일반 소스 세트에서 관련 검사 87/87, 두 제품 수정의 통합 검사 103/103이 통과했다. 이 시점의 통합 JAR 지문은 `9c31588be264d679572d6c3d2203a1f1b80c2c7c89866e1c9805ad3a83dceb85`다. 같은 소스의 커밋 메타데이터까지 검증한 격리 JAR `5d01fc4174d315181dbbbe6e36abf947cfe4b417c316d52bc4a40c316cb4500a`에서 103/103을 다시 확인했다. 그 JAR를 기동해 `/chat` 200과 실제 전송된 Meta 제어 파일 지문을 확인했고 소유 프로세스와 리스를 회수했다. [컨트롤러](../../../main/java/com/example/lms/api/ChatApiController.java) · [SSE 생명주기 회귀](../../../src/test/java/com/example/lms/api/ChatStreamTerminalLifecycleTest.java)

외부 웹만 이용한 단일 사실 요청은 공개 후보 6건이 실제 프롬프트에 표시된 상태에서도 `verification_insufficient_guidance`로 종료했다. 검색 또는 표시 건수만으로 답변 채택을 판정할 수 없다. 별도의 익명 `/chat` 화면에서 제품 표준 SOL 6.2 선택지는 보였으나 해당 모델·용도의 기존 429를 근거로 로컬 실행 정책이 차단해 새 요청을 보내지 않았다. 현재 계정 잔여량과 차단 해제 여부는 미확인이다. G2 공식 네이티브 경로는 프로젝트의 검증된 HTTPS 연결과 기기용 Bearer가 필요하다. 로컬 미리보기, 기기 검색 메타데이터 200, 실물 기기 표시는 독립 항목이다. [Even 공식 연결 규격](https://support.evenrealities.com/hc/en-us/articles/18505639031055-Custom-Agent-Setup-Guide)

**Git 대조.** 시작 원격 `5ea6032a717ea81eeaefd5269619f1589c741fed`와 로컬 `8d8b2c8f91f3e9b47c6be57139b2250cf0717b96`에서 작업을 인수했다. 실행 중 외부 변경으로 원격이 `516adecb5c1880ffadab299c5059823e3bc27992`, 로컬이 `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`로 이동했다. 당시 원격에서 카탈로그·검증기·압축·교체의 7개 파일은 줄바꿈을 정규화하면 작업 트리와 일치했다. Meta 및 SSE 후속 수정의 지문은 로컬 산출물에 있다. 새 원격에서도 `GEMINI.md` 37행은 Hydrogen Extra High를 지시했고, 로컬 작업 파일은 Carbon·Hydrogen 정본을 참조했다. 이 세션의 Git 쓰기는 0건이다. [원격 지시](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/GEMINI.md#L37) · [원격 검증기](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/main/java/com/example/lms/service/FactVerifierService.java#L2219) · [원격 인계 구현](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/scripts/devin_fleet_rebalancer.py#L1428)

**배정과 수락.** SOL 5개 세션의 턴 기록은 모두 `gpt-6.2-sol`, medium이었다. 각 세션의 공급자 응답 모델 ID는 별도로 제공되지 않았다. SOL 5번은 소스 구현에 참여하지 않았다. Devin D01–D20은 하나의 계획에 등록했다. 기존 Devin 원본 3건과 중복 제출 방지 검사 1건을 인수하고 16건을 단일 관리 큐에 등록했다. 아래 집계에는 최초 작업과 후속 작업을 구분한다. 2026-12-07T06:24:46.115521+00:00 기준 신규 네이티브 시작 16, 대체 실행 시작 0, 터미널 16, 반환 16, 관리 큐 수락 16, PENDING 0건이다. 나머지 0건은 대기·종료 이외의 관리 상태다. 실행 ID와 관측 모델은 원장에 있다. 시간당 입장 한도와 무료 사용 조건을 적용했다. 직접 사용한 MCP 일괄 등록은 네이티브 전용 플래그를 전달하지 못했다. 대체 실행 후보와 실제 시작을 구분했고, 다음 등록에서 같은 관리 큐의 네이티브 전용 옵션을 사용하도록 인계했다. [관리 플랜 검증](../../../scripts/test_devin_offload_cli.py) · [Devin 공식 이용 조건](https://docs.devin.ai/desktop/models) 14:07–14:39 KST에 이 배치의 신규 시작은 대기했고 공유 큐는 다른 작업 7건을 시작했다. 이후 같은 ID에서 입장과 완료를 확인했다. 신규 16건 모두 conversation.export의 SWE-2.1 Max 관측과 최종 원본 지문을 확인했다. 재사용한 네이티브 3건을 합하면 19건이며, D08은 중복 배정을 막은 기존 로컬 검사다. 공급자 청구 내역은 미확인이다.

**후보와 서비스.** 중앙 prepare-only `cycle-20261207-051423-1b5306`의 결과는 `PASS / ok`다. 검사 402건과 격리 후보 브라우저를 확인했다. 보관한 후보 JAR는 `5a812b7cc659496f31a2cb61798e78620e696c9d9808168a656437d16e2fd0f1`이며 내장 커밋이 로컬 HEAD와 일치했다. 실제 18180에서 수집한 요청은 실행 당시 JAR 지문에 귀속했다. 공유 서비스 배포와 실제 기기 응답 표시는 미확인이다.

기억·DOT·Self-Ask의 해당 정책 검사 15건과 하위 검사 29건은 통과했다. 같은 도구 모음의 추가 검사까지 실행하면 6건이 실패했다. 여기에는 Grok 레시피 스킬 파일 부재와 기존 BAT 호출 문자열 검사가 포함된다. 해당 실패를 전체 수락 수에 추가하지 않았다. [정책 검사 영수증](../../../var/carbon-hydrogen-followup/closing-memory-policy.json)

**Meta 입력의 진행 상태.** 기존 격리 JAR는 같은 요청에 processing=true와 PROCESSING_FAILED를 함께 반환했다. 수정 JAR는 같은 조건에서 HTTP 200, RUNNING을 반환했다. 이 시험은 합성 백엔드와 실제 HTTP 진입점을 사용했다. 음성 A가 처리 중일 때 생략된 다음 입력 B의 공개 상태는 NO_CUE이고 processing=false다. 독립 검수자는 실제 클라이언트 로직에서 B의 잘못된 로딩·전사 오류 표시가 사라지고 A의 로딩은 유지됨을 확인했다. 출력 안내 카드와 모델 답변 및 렌즈 표시는 별도 증거가 필요하다. 최종 통합 JAR SHA-256은 `051327a71a4f4d622d0a60d766191cf046155a83c19923178cfd109588d5efb6`, 내장 커밋은 `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`이다. 기본 Java 검사 103건과 Meta UI Java 검사 6건이 통과했다. [상태 처리](../../../main/java/com/example/lms/assist/DisplayConversateController.java) · [회귀 검사](../../../src/chatUiTest/java/com/example/lms/assist/ConversatePollingFocusedTest.java)

**수동 인수 ACK의 증거 범위.** Devin D07의 결과에서 수신 참조값을 CLI 호출자가 입력한다는 점을 확인했다. ACK 응답과 상태 조회에 `receiverRefProvenance=caller-supplied`, `nativeReceiptVerifiedByAck=false`를 표시한다. 기존 원장·권한 이전·중복 ACK 동작을 보존했고, 관련 검사 36건과 하위 검사 19건이 통과했다. [ACK 구현](../../../scripts/agy_campaign_command.py) · [회귀 검사](../../../scripts/test_agy_campaign_command_handoff.py)

두 첨부 요청의 기록에서 `fixed_chain_enabled`를 확인했다. 이 신호는 KG 처리기가 조회 함수를 호출하기 직전에 기록한다. 두 요청의 `EXECUTED_NO_EVIDENCE`와 함께 보면 해당 경로 진입은 확인되지만 Neo4j 조회 성공과 최종 그래프 인용은 미확인이다. [KG 처리기](../../../main/java/com/example/lms/service/rag/handler/KnowledgeGraphRetrievalHandler.java)

**DOT 기억 회수(A08).** Devin D19의 반례로 이전 PASS를 재검토했다. 프로젝트 정본을 참조하도록 활성 프라이머와 작업 인계 훅을 수정했다. 실제 DOT 시작 명령과 캐시 읽기는 현행 소스의 격리 재현에서 과거 지휘 지시를 다시 내보냈다. 다른 작업의 리스가 보호하는 memsync.py와 그 테스트에는 변경을 적용하지 않았다. 정본을 사용하는 릴레이·프라이머·센티널 52개 검사가 통과했다. memsync 격리 후보의 13개 검사에서 과거 직접 지휘 지시를 제외하고 일반 메모와 명시적 이력 조회를 보존했다. 현재 운영 DOT 요약의 제한된 검색에서는 충돌 후보가 0건이었다. 이는 과거 입력의 재주입을 막는다는 보장은 아니다. 소유자 해제 또는 2026-12-07 20:31:09 KST 이후 정식 회수 판정, 신규 리스와 변경 전 지문 확인이 적용 조건이다. [검증 결과](../../../var/carbon-hydrogen-followup/dot-close-result.json)

15:35:41 KST까지 후속 작업 이후 갱신된 공식 Desktop 대화 27개, 새 사용자 턴 11개를 확인했다. 표식 없이도 인정할 수 있도록 캠페인 ID와 실제 관리 실행 ID 16개를 도구 호출·반환에 대조했다. 같은 캠페인으로 연결된 호출은 0개였다. [공식 턴 관측](../../../var/carbon-hydrogen-followup/a13-close-observation.json)

**다음 실제 수락 조건.** A13은 공식 Desktop의 사용자 턴과 모델·스킬·MCP 반환을 캠페인·실행 ID에 연결한다. `AWX-A13-1207-FOLLOWUP`는 그 턴을 식별할 때 쓸 수 있다. 관측된 사용량이 실제로 조건을 충족하면 기존 캠페인과 인계 ID에 수신 세션의 ACK를 연결한다. A15는 정상 연동된 Meta 및 G2의 요청 ID에 각각 실물 수신·표시를 연결하고 의미 관계 그래프와 외부 근거가 답변까지 도달한 턴을 확인한다. 사용자 조작 및 GPT Pro·DOT 전달 대상은 전달문에 기록했다. [GPT Pro 전달문](GPT_PRO_HANDOFF.md)

## 이전 캠페인 인수 기록

RESULT: PARTIAL — 2026-12-07 KST. A01–A16 중 14개는 지정한 소스·실행 범위에서 통과했다. A13은 공식 앱 턴에서의 스킬 호출, A15는 실기기·외부 공급자 연결이 미관측이다. 개발 도구 변경은 로컬 작업 트리에 있다. [수락 근거·파일 지문·실행 ID](EVIDENCE.json) · [GPT Pro 전달문](GPT_PRO_HANDOFF.md)

### 원격과 로컬에서 지휘자가 달랐던 이유

브랜치는 양쪽 모두 `codex/owned-runtime-browser-restart`다. 원격은 시작과 종료 시 조회한 `5ea6032a717ea81eeaefd5269619f1589c741fed`, 로컬은 `8d8b2c8f91f3e9b47c6be57139b2250cf0717b96`였다. 공통 조상은 `43848544624907800827477d9ec9875b8b2fc217`이고 그 이후 원격 고유 커밋은 323개, 로컬 고유 커밋은 455개다. 시작 시 staging 0건, 추적 파일 미커밋 변경 2,148건(누락 2,095건 포함), 미추적 235건을 확인했다. 종료 시 staging은 0건이다.

두 HEAD의 `GEMINI.md`는 동일한 Git blob `d930c241802b0314432598f0ab0cc0b58657a29f`이며 Hydrogen Extra High를 지휘자로 지정했다. 양쪽 파일의 마지막 변경은 12월 1일(원격 `94a7baea`, 로컬 `00a95b52`)이다. 12월 6일 보고서가 기록한 Carbon 파일 SHA-256은 이번 수정 전 실제 작업 파일 `9b88d7adb4f610fcc87f9dcfbc0f1b44c645bf58f098210f1f5458264ed9e59f`과 일치한다. 원격에서 읽은 웹 지시서와 해당 Desktop 작업 파일은 다른 내용을 물려받았다. 조사한 이력에는 12월 6일 수정이 커밋된 뒤 되돌아갔다는 근거가 없다. [원격 GEMINI.md](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/5ea6032a717ea81eeaefd5269619f1589c741fed/GEMINI.md#L37) · [12월 6일 로컬 보고서](../agy-carbon-cmd-20261206/FINAL_REPORT.md)

### 적용한 정책과 공식 앱의 경계

기존 Carbon 정정 항목을 정책 정본으로 사용했다. Desktop 지시서, 플러그인 지휘 스킬, 수동 인계 지시서가 이미 이 항목을 참조하며 두 번째 정책 등록부가 필요하지 않았다. 훅, 신호 생성 및 인계는 공통 함수 `evaluate_native_policy()`를 사용한다. 복잡한 아키텍처·다중 모듈 진단·반례 판정은 Carbon과 SOL, 파일 경계가 명확한 구현·문서 대조·반복 검증은 Hydrogen과 Devin에 먼저 배정한다. 최종 인수는 구현에 참여하지 않은 SOL이 맡는다. Carbon High는 설계 초기값이며 실행 강도는 범위와 오류 비용에 따라 선택한다. [정책 정본](../../agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#carbon-primary-commander-correction) · [런타임 판단 함수](../../../scripts/agy_native_policy.py)

| 관측 | 지휘와 신규 작업 |
|---|---|
| 유효한 5시간·주간 잔여율 | 관측된 값만 사용하고 둘 다 있으면 최솟값을 적용한다. 30% 이상은 기존 Carbon 지휘를 유지한다. |
| 30% 미만 | Codex 인계를 요청하고 기존 지휘자의 신규 제출을 동결한다. 실행 중인 SOL·Devin은 원래 ID를 유지한다. |
| Carbon 사용 불가 | Codex 지휘를 권고한다. Hydrogen 가용성이 확인되면 범위가 명확한 작업을 맡길 수 있다. |
| 공통 한도 소진 또는 유효한 0% | Codex로 진행하며 Hydrogen의 새 지시 생성을 차단한다. |
| 관측 없음 또는 만료 | 수치를 비워 두고 기존 지휘자를 유지한다. |
| 정상 회복 | Carbon 가용성, 최신 관측과 안전한 작업 경계를 확인한 뒤 복귀를 판단한다. 오래된 수신·취소 요청은 소유권을 바꾸지 않는다. |

공식 자료상 Antigravity는 planner/executor를 고를 수 있고, 플랜에 따라 조합과 기본값이 다르다. Gemini의 5시간·주간 사용창은 개인 30% 규칙의 입력이다. Windows에 설치된 Antigravity 버전은 `2.38.0.0`이었다. 열린 앱의 읽기 전용 접근성 표면에서 이 계정의 모델 선택과 잔여량은 확인되지 않았다. 12월 6일 연결 세션에서는 `gemini-4-carbon-high`로 기록된 planner 응답 이벤트 444개를 확인했다. 이는 한 과거 세션의 이벤트 수다. 이번 턴의 네이티브 조합·사용량 증거는 없다. [공식 Hydrogen 발표](https://antigravity.google/blog/gemini-4-hydrogen-in-google-antigravity/) · [모델·Orchestrator 설정](https://antigravity.google/docs/models/) · [플랜·사용량](https://antigravity.google/docs/plans/) · [앱 설정](https://antigravity.google/docs/settings/)

공식 앱에서 사용자가 **Settings → Models → Orchestrator Settings**의 planner와 executor를 확인하고, 사용량 화면에서 실제 표시된 창의 값과 관측 시각을 기록한다. Carbon High와 적절한 강도의 Hydrogen을 선택할 수 있는 경우 이 조합을 사용한다. 외부 함대는 같은 작업을 공식 Orchestrator에 중복 등록하지 않고, 관리형 대기열에 외부 역할만 등록한다. 계정 간 지휘권 인수 API는 이번 검증에서 확인되지 않았다.

#### 같은 캠페인을 이어받는 순서

1. 기존 캠페인과 파동별 매니페스트를 열어 작업 ID, 실행 ID, 소유 리스, 채택된 결과와 남은 수락 조건을 확인한다.
2. `python -B scripts/agy_continuous_engine.py request-command-handoff --campaign <기존-ID> --usage-receipt <관측-JSON> --observed-now --remote-commit <확인한-SHA>`로 방금 읽은 값을 제출한다. 파일의 `source`는 `official-usage`, `official-picker`, `local-receipt` 중 실제 출처를 지정한다. `fiveHourRemainingPct`와 `weeklyRemainingPct`에는 실제 보인 창만 넣는다. 저장한 관측을 재사용할 때는 `observedAtUtc`와 `validUntilUtc`가 필요하고 `--observed-now`를 생략한다.
3. 기존 캠페인 원장의 동일 잠금 안에서 신규 제출과 매니페스트 결합을 동결한다. 원장에는 지시 버전, 커밋, 지문, 파동, 실행 설정·관측 모델, 이미 채택한 결과, 남은 검증과 소유 범위가 남는다. 수신 확인이 없으면 신규 제출은 동결 상태다.
4. 수신자가 실제 세션에서 패킷과 파일 지문을 대조한 후 `python -B scripts/agy_continuous_engine.py ack-command-handoff --campaign <기존-ID> --handoff-id <요청-ID> --receiver codex --receiver-ref <실제-세션이나-턴-참조>`로 수락한다. 참조는 운영자가 제공한다. 공식 클라이언트의 인증 영수증은 별도로 확인해야 한다.
5. 동일 캠페인에서 실행 중인 작업의 결과를 수거하고 미충족 조건만 재개한다. 중복 요청·ACK, 상대 지휘자의 다른 매니페스트, 맞지 않는 소스 버전, 유효기간이 지난 관측을 검사한다. 기존 작업자 한 명을 바꾸는 경로는 `continuity_handoff.build_handoff_packet()`을 그대로 사용한다. 캠페인 전체 인계는 기존 `CampaignStore`와 잠금에서 처리한다. [캠페인 인계 함수](../../../scripts/agy_campaign_command.py) · [기존 작업자 인계 함수](../../../scripts/orch/dyn/continuity_handoff.py) · [큐 제출 진입점](../../../scripts/devin_fleet_progress.py)

### 변경 전후 및 보존 범위

| 접점 | 확인한 문제 | 수정·검증 |
|---|---|---|
| Desktop 훅·Orchestra | 새 개발 요청에서도 Codex 우선 조언이 나왔다. 긴 프롬프트와 기존 지휘자도 혼동했다. | `managed_pre`, `native_work_block`, `check_native_scope`가 현재 지휘자·관측·작업 크기를 반영한다. 길이만 커지면 압축을 안내한다. 기존 정상 소유권은 유지한다. |
| 큐·MCP | Codex가 ACK하기 전에 다른 매니페스트 경로를 먼저 원장에 결합할 수 있었다. | `bound_wave_state`에서 소유자를 먼저 검사한다. 독립 반례에서 승인 전 결합 0·제출 0, 기존 지휘자 제출 1이었다. |
| 모델 영수증 | 요청·설정 값이나 과거 턴의 모델이 현재 서빙 모델로 해석될 수 있었다. | `_extract_observed_model`은 응답 종류와 턴 ID를 대조한다. 해당 턴의 증거가 없으면 `not_observed`이며 요청과 설정을 별도 보존한다. |
| 기억·모델 추천 | 과거 모델 선호와 캐시된 추천이 새 AGY 자료에 들어갈 수 있었다. | `build_primer`의 AGY 경로와 기억 브리지·도구 탐색·추천 경로에 현행 정책을 적용했다. 새 모델 정책을 따르는 뷰와 원래 이력의 용도를 구분한다. |
| 컨텍스트 | 최신 정정과 다음 검사가 압축 중 빠질 수 있었다. | `build_anchor_delta_card`에 현재 지시·소유권·검사와 원본 지문을 보존한다. 극단적으로 짧은 출력은 원본 스냅샷을 지문으로 다시 연다. 인증·네트워크·한도 실패와 길이만으로 세션을 교체하지 않는다. |
| Self-Ask | 같은 자료의 복사·다른 문장으로 쓴 요약이 여러 찬성 근거로 계산될 수 있었다. | 기존 판정기의 엄격 모드가 같은 바이트를 한 번만 세고 Markdown·TXT·HTML 요약에 독립 근거 점수를 주지 않는다. 실행 코드나 원본 계측 결과를 직접 인용한다. 같은 원천에서 만든 서로 다른 구조화 내보내기는 원본 ID도 확인해야 한다. |

Neon 전용 파일 삭제는 0건이다. 이번 조사에서 독립적으로 폐기할 활성 전용 파일을 식별하지 못했다. 혼합 파일 안의 주력·승격·폴백 지시를 교체하고, 구형 모델 ID와 별칭을 planner 또는 executor로 넣은 지시서의 활동 재개와 모델 추천 출력을 차단했다. 과거 Neon 신호는 조회할 수 있다. 12월 6일 보고서, 공식 모델 설정 카탈로그, 과거 재현 테스트 두 파일, Neon Postgres 브리지의 작업 전후 지문 5개가 모두 일치했다. [보존 지문](EVIDENCE.json) · [추천과 역량 프로파일](../../../scripts/orch/dyn/bridges.py) · [Neon Postgres](../../../scripts/vercel_graphrag_db_bridge.py)

공식 스킬 경로와 설치 환경을 대조했다. 저장소 `.agents/skills`에서 관련 스킬 5개를 찾았고 공식 전역 `~/.gemini/config/skills`는 없었다. 레거시 `~/.gemini/antigravity/skills`는 존재했다. 지정한 세 경로 `demo1-agy-depth-router`, `demo1-agy-skill-pack`, `demo1-codex-selfask-triad`는 작업 시작 시 로컬 체크아웃에서 이미 누락돼 있었다. 저장소 플러그인의 실제 stdio MCP 서버가 초기화되어 10개 도구를 등록했고 `agy_fleet_pulse`가 실제 snapshot을 반환했다. SessionStart 훅도 현재 정책을 출력했다. 공식 앱이 사용자 세션에서 이 스킬을 호출했는지는 미관측이다. [공식 스킬 탐색](https://antigravity.google/docs/skills/) · [공식 규칙](https://antigravity.google/docs/rules-workflows/) · [변경된 Desktop 스킬](../../../.agents/skills/adapt-antigravity-development/SKILL.md)

GPT Pro 웹의 개인 기억·맞춤 지침, 웹 개발 대화, Antigravity Desktop 이력, Codex Desktop 기억, GitHub 지침, 제품 RAG 기억을 별도 저장소로 취급했다. 사용자의 정정을 Codex 로컬 보충 기억에 기록했다. 웹 개인 스킬 `route-coding-agents`, `adapt-web-prompt-effort`, `normalize-voice-intent`에 전달할 정확한 문안과 확인 대상을 별도 파일에 남겼다. 이 웹 계정에 문안을 저장하거나 음성 인식을 실측한 영수증은 없다. 프로젝트 지시서와 보조 지침은 로컬에서 수정했다. [웹 전달문](GPT_PRO_HANDOFF.md) · [보조 지침](../../../Abandon_X.txt)

### 실행 배정·결과 회수

Codex 부모 세션이 통합을 맡고 SOL 6.2로 설정된 자식 세션 네 개가 선택·인계·기억·독립 인수를 담당했다. 총 5개 역할이다. 부모의 실제 서빙 모델은 미관측이다. SOL-5는 구현에 참여하지 않고 최종 파일에 대해 승인 전 결합, 다른 턴의 모델 귀속, 자기 인용을 별도로 재현했다. 부모·자식의 요청 이름만으로 다섯 실서빙 모델을 확정할 수 없다.

시작 관측에서 공유 풀의 진행 중 Devin은 16개, 당시 가용 슬롯 관측값은 6개였다. 이번 작업에는 독립적으로 검증할 수 있는 아래 다섯 개를 배정했다. 다섯 건 모두 같은 관리 큐에서 DONE, accepted=true, acceptanceStatus=PASS, `modelSeen=SWE-2.1 Max (conversation.export)`였다. Free 입장 및 유료 폴백 차단을 확인했고 계정 청구액은 미관측이다. 실행별 dispatch ID와 토큰 계수는 JSON에 있다. [Devin 공식 모델 조건](https://docs.devin.ai/desktop/models) · [정확한 실행 원장](EVIDENCE.json)

| 검토한 경로 | Devin 실행 ID | 회수 결과 |
|---|---|---|
| 플러그인·MCP | `20261207-114038-plugin-surface-114b69` | 등록 훅 및 읽기 전용 MCP 호출 |
| 요청·관측 모델 | `20261207-114045-model-observation-9863a8` | 실제 턴 증거가 없을 때 미관측 |
| 제품 회귀 | `20261207-114050-product-regression-25cd92` | 격리 Java XML 56건, 부모와 중복 44건 |
| Self-Ask 반례 | `20261207-114102-triad-counterexamples-3c9c9d` | 동일 근거를 반복 계산하는 반례 |
| 동일 조건 계측 | `20261207-114107-matched-metrics-93fbb2` | 적격 비교 페어 0건 |

### 계측 및 채택 판단

과거 원장 70행에서 Carbon High 단독 24행, Carbon과 Hydrogen이 함께 나타난 기록 8행, 관측된 Codex/SOL·Hydrogen 조합 0행을 확인했다. 같은 소스·입력·수락 기준·실제 모델로 양쪽을 비교할 수 있는 페어는 **0건**이다. 따라서 Carbon·Hydrogen의 상대 처리량, 채택률, 최초 실행부터 인수까지의 시간, 재작업, 토큰·비용 차이와 실제 지휘권 전환 시간을 산출할 수 없다. `bridges._default_profiles()`의 작업 전후 AST도 같다. 등록된 수치들은 초기값이다.

격리 CLI에서 유효한 관측값 29%로 인계를 요청하고 동일 요청과 ACK를 각각 재실행했다. 같은 인계 ID로 Codex 소유권을 확인했고 4회 명령 소요 합계는 875ms였다. 정상 작업·기존 인수 영수증이 보존되고 중복 출격이 일어나지 않는 시나리오를 검사했다. 실제 Desktop 간 소요 시간, 운영 중의 중복률·검증 보존율·폐기 기억 재주입률은 측정하지 못했다. 수락된 것은 재현된 동작 개선이다.

긍정 가설은 기존 큐와 native pair를 재사용하는 구현 경로, 부정 가설은 공유 한도 소진과 이중 제출 반례, 반례 검토는 Carbon 복귀를 늦춰야 하는 진행 중 작업·과거 이력을 지워서는 안 되는 경우로 검증했다. 중립 판정은 두 독립 구현 파일의 직접 인용으로 `AUTO`였다. 세 관점은 로컬 판정 입력이며 각각의 신규 공급자 호출 횟수를 의미하지 않는다. 성능 우위를 뒷받침하는 판정으로 사용하지 않았다.

### 최초 캠페인 수락 결과 (14/16, 당시 기준)

| ID | 판정 | 직접 확인한 조건 |
|---|---|---|
| A01 | PASS | 일반 개발 지시 세 건과 긴 입력에서 Carbon 지휘. 이미 Codex가 소유한 작업은 그 소유권을 표시. |
| A02 | PASS | 범위가 명확한 작업에 Hydrogen을 요청하고 planner와 executor를 각각 렌더링. |
| A03 | PASS · 모의 | 관측된 두 창의 최솟값 29%에서 요청·동결·수신 후 Codex 지휘. |
| A04 | PASS · 모의 | 정확히 30%에서 Carbon을 강제 이전하지 않음. |
| A05 | PASS · 모의 | 미확인·만료·잘못된 값은 수치 없이 현재 주체 유지. |
| A06 | PASS · 모의 | 공통 한도 소진 시 Hydrogen 강도별 별칭을 포함한 신규 지시 생성 차단. |
| A07 | PASS | 신규 생성·재렌더·추천에서 Neon 자동 선택·승격·폴백 차단. |
| A08 | PASS | 과거 Neon 선호가 있는 입력을 사용해 활성 AGY 자료에 재주입되지 않음을 검증. |
| A09 | PASS | 5개 대표 역사·카탈로그·재현·DB 파일의 SHA-256 보존, GraphRAG DB 검사. |
| A10 | PASS · 격리 큐 | 동일 ID 재요청·중복 ACK·잘못된 지휘자·동시 승인·기존 매니페스트 재개를 검증. |
| A11 | PASS | 압축 후 최신 지시·지문·소유권·남은 검사 보존, 유효한 원래 검사 재사용. |
| A12 | PASS | 이전 턴, 설정만 있는 턴, 관측된 서빙 턴을 구분하고 부재 시 미관측 처리. |
| A13 | PARTIAL | 설치 파일·실제 MCP stdio·pulse·SessionStart 훅 확인. 공식 Desktop의 모델 턴에서 스킬 선택·적용은 미관측. |
| A14 | PASS | 범위별 리스·전후 지문 확인. staging 0건 유지, 외래 작업 파일·리스 보존. |
| A15 | PARTIAL | 제품 UI 28건, 집중 Java 66건, 로컬 HTTP 2건 통과. 외부 RAG 공급자와 연결 실기기에서의 왕복은 미관측. |
| A16 | PASS | 필수 한국어 정정 문안, 대상 개인 스킬, 소스 교정과 지문을 GPT Pro 전달 파일로 생성. |

집중 함대 테스트는 212개 및 하위 검사 44개 통과, 기억·정책은 60개 및 하위 검사 27개 통과, SOL·제품 계약은 37개 및 하위 검사 2개 통과했다. 이후 변경된 경계에 대해 독립 검증자가 정책·인계 35/35, SOL 영수증·인계 41/41, Self-Ask 40/40을 재검증했다. 여러 스위트에 같은 테스트가 포함되므로 수치를 합산하지 않았다. Java XML은 기기 어댑터 44건, 동적 RAG 라우팅 15건, RAG 실패·보안 7건이며 실패·건너뜀 0건이다. 18180의 `/chat`은 HTML 200, `/api/public/devices/surfaces`는 JSON 200이었다. [재현 명령·결과 및 XML 해시](EVIDENCE.json)

기본 전체 Java 테스트 소스 컴파일은 기존 `TimeBudgetPivotAndGuardTest.java:14`의 `WebSearchProvider` import에서 막혔다. 해당 파일의 외래 리스를 보존하고 임시 Gradle init으로 위 세 실제 테스트 클래스를 컴파일·실행했다. 도구 카탈로그 검사 3건은 기존 체크아웃의 `MULTI_AGENT_TOOLS_INDEX.md`와 `DEVIN_ALGORITHM_TOOLS_GUIDE.md` 누락 때문에 집중 테스트에서 제외했다. 변경 전후 CLI가 같은 종료 코드 3을 냈다. 이 세 건은 통과 집계에서 제외했다. wiki lint, 문서 tier 검사, 범위별 Git 공백 검사와 추가 줄의 비밀 패턴 검사는 통과했다.

### 소스와 검증 영수증 열기

[파일별 전후 SHA-256·함수 정의 행·GitHub 링크](EVIDENCE.json)에 수정한 개발 파일과 웹 전달문 36개가 있다. 이 보고서와 JSON 자체는 자기 지문 목록에서 제외했다. 원격 기준에 있는 파일만 GitHub 링크가 있다. 다음 표의 첫째 링크는 수정한 로컬 코드, 둘째는 작성 시점 원격본이다. 새 파일은 작업 트리 지문으로 식별한다.

| 핵심 진입점 | 로컬 함수 정의 행 | 원격 기준 |
|---|---|---|
| [scripts/agy_native_policy.py](../../../scripts/agy_native_policy.py) | `evaluate_native_policy` 68행 | 로컬 신규 파일 |
| [scripts/agy_fleet_hook.py](../../../scripts/agy_fleet_hook.py) | `managed_pre` 391행 | [원격 소스](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/5ea6032a717ea81eeaefd5269619f1589c741fed/scripts/agy_fleet_hook.py) |
| [scripts/agy_campaign_command.py](../../../scripts/agy_campaign_command.py) | `request_handoff` 315행 | 로컬 신규 파일 |
| [scripts/agy_campaign_command.py](../../../scripts/agy_campaign_command.py) | `acknowledge_handoff` 365행 | 로컬 신규 파일 |
| [scripts/devin_fleet_progress.py](../../../scripts/devin_fleet_progress.py) | `tick` 1730행 | [원격 소스](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/5ea6032a717ea81eeaefd5269619f1589c741fed/scripts/devin_fleet_progress.py) |
| [scripts/agy_codex_sol.py](../../../scripts/agy_codex_sol.py) | `_extract_observed_model` 305행 | [원격 소스](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/5ea6032a717ea81eeaefd5269619f1589c741fed/scripts/agy_codex_sol.py) |
| [scripts/agy_context_sentinel.py](../../../scripts/agy_context_sentinel.py) | `build_anchor_delta_card` 708행 | [원격 소스](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/5ea6032a717ea81eeaefd5269619f1589c741fed/scripts/agy_context_sentinel.py) |
| [scripts/grokbot_memory_primer.py](../../../scripts/grokbot_memory_primer.py) | `build_primer` 769행 | [원격 소스](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/5ea6032a717ea81eeaefd5269619f1589c741fed/scripts/grokbot_memory_primer.py) |
| [scripts/orch/dyn/bridges.py](../../../scripts/orch/dyn/bridges.py) | `_default_profiles` 109행 | [원격 소스](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/5ea6032a717ea81eeaefd5269619f1589c741fed/scripts/orch/dyn/bridges.py) |
| [scripts/selfask_triad.py](../../../scripts/selfask_triad.py) | `decide` 298행 | [원격 소스](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/5ea6032a717ea81eeaefd5269619f1589c741fed/scripts/selfask_triad.py) |

공식 앱의 현재 선택·잔여량과 실제 수신 턴을 연결할 수 있을 때 동일 캠페인에서 운영 전환을 검증할 수 있다. 실제 연결 기기 요청과 공급자 턴을 귀속할 수 있을 때 A15의 남은 구간을 검증할 수 있다. GPT Pro 웹에서 후속 지시서를 쓸 때는 이 두 운영 영수증과 실행 시점의 GitHub SHA를 먼저 확인한다.
