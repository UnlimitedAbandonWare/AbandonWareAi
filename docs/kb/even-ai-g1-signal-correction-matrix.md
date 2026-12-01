# Even G2 (Even AI) 신호 연동 및 팩트체크

> DOC-TIER: T3 · device=even-g2 · MRBD 범위 밖(geometry/hardware 적용 금지) · SSOT docs/agents-rules/DEMO1-DOC-TIER.md

- Even G2의 Add Agent와 demo-1의 응답 계약을 확인한다.
- **최종 검증일** 2026-11-24 KST
- **참조 소스:** `main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java`, `main/java/com/example/lms/api/ChatApiController.java`, `main/java/com/example/lms/api/even/G2LocalOwnerTokenController.java`, `main/java/com/example/lms/api/even/G2TomcatProxyTransport.java`

---

## 1. 중요한 틀린 정보(오해) vs 교차검증 팩트 대조표

| # | 항목 | 기존 문서·코드의 잘못된 정보 (오류/환각) | 공식 문서 및 웹 교차검증 팩트 (진실) | 중요도 및 신호 수신 영향 |
| :-: | :--- | :--- | :--- | :---: |
| **1** | **음성 입력과 답변 표시** | 듀얼 마이크로 안내 | 공식 사양은 마이크 4개다. Even AI 응답은 안경 화면에 표시된다. [Even G2 사양](https://support.evenrealities.com/hc/en-us/articles/13499229138959-Specs) · [Even AI 안내](https://support.evenrealities.com/hc/en-us/articles/14274515708559-Even-AI) | 안경에서 읽기 쉬운 답변 길이로 설정 |
| **2** | **기기 공식 명칭** | G2를 내부 코드명으로 설명 | 제조사 Add Agent 가이드의 대상은 **Even G2**다. [Even 공식 Add Agent 안내](https://support.evenrealities.com/hc/en-us/articles/16280926743695-Tutorial-Bridging-G2-to-OpenClaw-Bring-Your-Own-Agent) | 연결 메뉴의 기준 기기 |
| **3** | **엔드포인트 URL** | 앱에서 URL 접미사를 자동으로 붙인다고 설명 | 공식 가이드는 OpenClaw 서버의 전체 URL 입력을 안내한다. demo-1 연결 메타데이터가 제공하는 주소는 `https://abandonwareai.kro.kr/api/chat/sync`다. [Even 공식 Add Agent 안내](https://support.evenrealities.com/hc/en-us/articles/16280926743695-Tutorial-Bridging-G2-to-OpenClaw-Bring-Your-Own-Agent) · [demo-1 메타데이터](../../main/java/com/example/lms/api/EvenAgentConnectionController.java) | 사진에 저장된 전체 URL을 사용 |
| **4** | **응답 방식** | Native 경로도 SSE를 기대한다고 설명 | demo-1 Native 계약은 완결 JSON이며 `stream:true`를 거절한다. 브라우저 `/chat`은 별도 SSE 경로다. [Native 요청 계약 소스](../../main/java/com/example/lms/api/NativeSyncChatRepresentation.java) | Native는 JSON 전체 수신을 기준으로 측정 |
| **5** | **앱 무조작 자동 종료와 서버 응답 시간** | 백엔드 기본 예산 24초, 브라우저 테스트 25초 | Even AI의 **Automatic Time Out**은 무조작 종료를 설정하며 선택지는 **10초, 20초, 30초, Never**다. 공식 문서에서 앱 기본값, HTTP 소켓과의 연동, 고정 ASR 시간은 확인되지 않았다. 서버에서는 같은 요청의 검색 시간, 모델 완료, 전체 응답 시간을 판정한다. [Even AI 공식 안내](https://support.evenrealities.com/hc/en-us/articles/14274515708559-Even-AI) | 증상이 반복되면 `Never` 상태에서 동일 요청의 앱과 서버 신호를 대조 |
| **6** | **디스플레이 분량** | 해상도를 640×200으로 안내 | G2 공식 사양은 양안 640×350 녹색 Micro LED다. 600자·10줄은 demo-1 기본 상한이다. [Even G2 사양](https://support.evenrealities.com/hc/en-us/articles/13499229138959-Specs) · [서버 설정](../../main/resources/config/g2-agent.properties) | 서버의 글자 수 설정으로 표시 분량 조정 |
| **7** | **생성 완료 확인** | `finish_reason: stop`만 확인 | 본문의 응답 내용과 같은 요청의 모델 완료 상태를 함께 확인한다. [Native 응답 소스](../../main/java/com/example/lms/api/NativeSyncChatRepresentation.java) | 지연 안내를 생성 완료로 집계하지 않도록 검증 |

---

## 2. 끊김 없는 신호 수신(Signal Path) 아키텍처

안경 착용자의 발화부터 안경 렌즈 표시까지의 신호 전달 흐름과 각 계층별 필수 체크포인트:

```
[1. 발화] 사용자 음성 입력 (Even G2)
   │ (BLE 음성 패킷)
   ▼
[2. Even App] 모바일 앱 ASR 음성인식 → 텍스트 변환
   │ (HTTP POST + Bearer awxe_...)
   ▼
[3. Caddy Reverse Proxy]
   │ - X-Forwarded-Proto: https
   │ - X-Forwarded-Host: abandonwareai.kro.kr
   │ - 127.0.0.1 루프백 전달
   ▼
[4. G2TomcatProxyTransport] Tomcat Valve 필터링
   │ - peerAddr: 127.0.0.1 확인
   │ - Token 형식: Bearer awxe_[A-Za-z0-9_-]{1,256} 검증
   ▼
[5. ChatApiController (POST /api/chat/sync)]
   │ - 분당 10회 Rate Limit 통과
   ▼
[6. G2AgentAnswerPipeline]
   │ ├─ 근거 수집 기본 예산 7초
   │ └─ 모델 생성 기본 예산 14초, 전체 기본 예산 24초
   ▼
[7. OpenAI 호환 JSON 반환]
   │ - 150~250자 두괄식 평문 (0 URLs, No Markdown tables)
   │ - choices[0].message.content
   ▼
[8. Even App → Even G2 안경 답변 표시]
```

---

## 3. 신호(Signal) 최적화 5대 수칙

1. **절대 0 URLs & 순수 텍스트 줄바꿈 유지:**
   - G2 응답의 링크 대신 안경에서 바로 읽을 수 있는 짧은 텍스트를 사용합니다.
2. **완결 응답 시간 측정:**
   - Native 응답에서 모델 완료와 답변 본문을 확인하고 단일 JSON 전체의 수신 시간을 잽니다. 2026-11-24 사용자 목표는 가능한 한 1~20초입니다. 모델 또는 검색 설정을 바꿀 때 최신 정보 질문의 근거도 함께 확인합니다.
3. **연결 주소 확인**
   - 연결 메타데이터의 `endpointPath`와 앱 에이전트 편집에 저장된 전체 URL을 대조합니다.
4. **한눈 보기(Glanceable) 텍스트 길이 (120~250자):**
   - G2 연결 홈(`assets/g2-connect/index.html`)의 답변 최대 글자 수를 기본 600자 대신 **150~250자**로 낮추어 설정하는 것을 권장합니다.
5. **토큰 보안 및 분당 10회 한도 준수:**
   - `awxe_` 토큰은 관리자 세션에서 발급되며 분당 10회로 제한되므로, 안경 터치패드 오작동으로 인한 연속 트리거 시 `429 Too Many Requests`가 발생할 수 있음을 인지하고 적절한 쿨다운을 둡니다.

---

## 4. 관련 문서 및 설정 위치

- [Even G2 Add Agent 연결 가이드](even-g2-add-agent-guide-ko.md)
- [Even G2 Add Agent 신호와 점검 방법](even-g2-add-agent-signals-ko.md)
- [Even G2 Agent 핵심 메커니즘](even-g2-agent-mechanism-core.md)
- [G2 웹 연결 홈 (토큰 발급 및 길이 설정)](https://abandonwareai.kro.kr/assets/g2-connect/index.html)
