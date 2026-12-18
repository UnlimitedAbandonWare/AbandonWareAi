# DEMO1-G2-EVEN-REALITIES-TIMEOUT-GUARD

> DOC-TIER: T3 · device=even-g1/g2 · SSOT docs/agents-rules/DEMO1-DOC-TIER.md  
> 적용: 코덱스(Codex SOL 6.2, dot) 및 모든 에이전트가 `com.example.lms.g2.*`, `g2-agent.properties`, `ChatApiController`(/api/chat/sync, /v1/chat/completions), `assets/g2-*` 소스 및 설정을 수정·검토할 때 필수 준수.

---

## 1. 핵심 배경 및 8초 컷 방어 수칙 (P0 치명적)

안경 착용자가 Even Realities(G1/G2) 스마트 안경에서 음성 질문을 하면 렌즈 HUD에 **"Thinking..."(생각중)**이 표시됩니다. 이 상태에서 **10초 이내에 완결된 서버 응답이 도착하지 않으면 Even 앱의 자동 슬립 타이머 및 HTTP 타임아웃에 의해 "서버 응답없음"이 뜨며 화면이 즉시 꺼집니다.**

### 필수 수칙 4개:
1. **응답 시간 8초 컷 (커스텀 Even Add Agent 경로 P95 < 8s, 권장 5~6s Fast Path):**
   - owner-token/Add Agent 커스텀 경로는 검색(최대 2.5~3초) + 생성(최대 4초) 합산 **8초 이내**에 완료되어야 하며, 현재 구현 예산은 7.5초입니다.
   - 일반 native `/api/chat/sync` 요청은 `X-Budget-Ms`가 없으면 24초 기본 예산을 사용하므로 이 8초 컷의 범위 밖입니다. 범위를 문서·테스트에 혼합하지 않습니다.
   - 7초 경과 시 대기하지 말고 즉시 핵심 요약 폴백(`G2AnswerBudget.fallbackText`)을 반환해야 합니다.
2. **단일 동기식 JSON 응답 필수 (스트리밍 불가):**
   - Even AI Add Agent(OpenClaw) 규격은 SSE 스트리밍(`stream: true`)을 미지원(`UNSUPPORTED_STREAM`)합니다.
   - 첫 토큰을 흘려보내는 방식으로 화면을 유지할 수 없으므로, 완결된 단일 JSON(`choices[0].message.content`)을 빠르게 반환해야 합니다.
3. **고속 모델 우선 바인딩:**
   - 긴 reasoning(추론) 시간이 소요되는 무거운 모델(`gpt-6.2-sol` 등)은 G2 응답 모델로 직접 바인딩하지 않습니다.
   - 현재 활성 바인딩은 `main/resources/config/g2-agent.properties`의 `awx.g2.agent.model=chatgpt-oauth:gpt-6-luna`입니다. 과거 `gpt-5.6-luna`/`gpt-5.6-terra` 예시는 historical evidence로만 사용합니다.
4. **사용자 앱 설정 안내 연계:**
   - Even 앱의 `Settings → Even AI → Automatic Time Out` 기본값이 10초이므로, 필요 시 사용자에게 **20초·30초·Never**로 늘려 설정하도록 안내합니다.

---

## 2. HUD 디스플레이 및 텍스트 렌더링 제약 (P0)

1. **0 URLs (절대 금지):** 안경 렌즈에서는 링크 클릭이나 브라우저 이동이 불가능합니다. URL, 도메인, 마크다운 링크 출력을 일체 배제합니다.
2. **순수 텍스트 & 마크다운 표 금지:** 마이크로LED 폰트 깨짐을 방지하기 위해 표, 복잡한 인라인 HTML, 이모지를 금지하고 순수 텍스트 줄바꿈으로만 출력합니다.
3. **권장 글자 수 120~250자 (3~5줄, 두괄식):** 
   - 서버 계약 상한(600자, 10줄)과 렌즈 가독성 권장치를 혼동하지 않습니다.
   - Even Realities G1/G2 안경의 640×200 마이크로LED 렌즈에서 600자는 3~4회 이상 스크롤이 필요해 보행 시야를 가리므로, 첫 문장에 결론을 배치하는 120~250자 두괄식 포맷을 유지합니다.
4. **시각 전용 출력 (스피커 없음):**
   - 안경에는 스피커/골전도 출력이 전혀 없으므로 "소리로 듣기 편한" 류의 청각 전제 프롬프트 지시를 넣지 않습니다.

---

## 3. 코덱스 필수 참조 문서 (SSOT)

코덱스가 G2 관련 소스나 설정을 수정할 때 반드시 아래 문서를 열어 대조하십시오:
- [Even G2 Add Agent 연결 가이드 (로컬 T3 기준 문서)](file:///C:/AbandonWare/demo-1/demo-1/src/docs/kb/even-g2-add-agent-guide-ko.md)
- [Even AI G1 신호 연동 및 팩트체크 정제 매트릭스](file:///C:/AbandonWare/demo-1/demo-1/src/docs/kb/even-ai-g1-signal-correction-matrix.md)
- [G2 파이프라인 지연 최적화 사양서](file:///C:/AbandonWare/demo-1/demo-1/src/docs/kb/2026-11-18-g2-answer-pipeline-optimization.md)

## 4. 기기별 디스플레이 사양 정정 추록 (2026-12-09 append-only)

- 본문 §2.3의 `640×200` 표기는 Even Realities **G1** 레거시 해상도이며, **Even Realities G2** 물리 MicroLED 해상도는 `640×350`, Even Hub SDK 표준 캔버스는 `576×288`(4-bit 16계조)입니다.
- 비-G2 컴팩트 장치(`Meta Ray-Ban Display` 280자/8줄, `GenericWearable` 400자/12줄)는 G2 `awx.g2.agent.answer.max-chars`(600자) 및 `G2AnswerLengthSettings`에 의해 확장되지 않고 각 `DeviceSurfaceProfile` 상한으로 격리됩니다.
