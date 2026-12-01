# Even Realities G1 Add Agent 핵심 메커니즘 정리 및 연동 가이드

> DOC-TIER: T3 · device=even-g1 · MRBD 범위 및 geometry/hardware 적용 금지 · SSOT docs/agents-rules/DEMO1-DOC-TIER.md

- **작성일:** 2026-11-14 KST · **개정:** 2026-11-17 KST — G1 공식 명칭 정합화, 오디오 부재·시각 전용 출력, 640×200 렌즈 예산 및 8초 응답 목표 반영
- **대상:** Even Realities G1(G1A/G1B; 코드·URL slug의 내부 개발 코드명 G2) 스마트 글래스 커스텀 AI 에이전트(Add Agent / OpenClaw 규격) 연동 및 백엔드 운영. 기기 명칭은 G1이 정식이며 서버 클래스명·경로의 'g2'는 내부 코드명 slug다.
- **참조 소스:** `main/java/com/example/lms/api/ChatApiController.java`, `main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java`, `main/resources/static/assets/g2-connect/`

---

## 1. 아키텍처 개요 및 데이터 흐름

Even Realities G1은 양안 640×200 해상도의 녹색 단색 마이크로LED(Micro-LED) 광학 엔진을 탑재한 초경량 스마트 안경입니다.  
스피커·골전도 등 오디오 출력 장치가 없으며(No Audio Output), 입력은 내장 듀얼 마이크의 사용자 음성뿐이고 출력은 오직 렌즈 HUD 텍스트로만 제공됩니다.  
사용자 스마트폰의 Even 앱과 저전력 블루투스(BLE)로 연결되며, 커스텀 에이전트(Add Agent / Bring Your Own Agent)를 등록하면 사용자의 음성 질의를 지정한 외부 HTTP 서버로 라우팅하여 답변을 받아 안경 렌즈에 띄워줍니다.

```
[사용자 음성 발화]
       │ (안경 내장 듀얼 마이크 — 입력 전용)
       ▼
[Even Realities G1 안경]
       │ (BLE 실시간 음성 스트림)
       ▼
[스마트폰 Even 앱 (iOS/Android)]
       │ (ASR 음성인식 → 텍스트 변환)
       │ (HTTP POST /api/chat/sync + Bearer awxe_...)
       ▼
[demo-1 백엔드 (ChatApiController)]
       │ (토큰 검증 및 G2 요청 판정)
       ▼
[G2AgentAnswerPipeline]
       ├─ [RAG/Brave 웹검색 (7초 예산)]
       └─ [LLM 답변 생성 (14초 예산, GPT-5.6 Luna/OAuth)]
       ▼
[OpenAI 호환 JSON 완성]
       │ (HTTP 200 OK, choices[0].message.content)
       ▼
[스마트폰 Even 앱]
       │ (BLE 렌더링 패킷 분할)
       ▼
[Even Realities G1 안경 마이크로LED HUD 화면 표시]
```

---

## 2. 핵심 연동 규격 (Prioritized Core Protocol)

### 2.1 HTTP 엔드포인트 및 헤더
- **엔드포인트:** `POST https://abandonwareai.kro.kr/api/chat/sync`
- **듀얼 엔드포인트:** 서버는 OpenAI 표준 `/v1/chat/completions`도 동일 계약으로 처리한다. Even 앱의 일부 빌드는 Base URL에 `/v1/chat/completions`를 자동 부가하므로 두 경로를 모두 열어둔다.
- **인증 헤더:** `Authorization: Bearer <awxe_로 시작하는 발급 토큰>`
- **추가 헤더:**
  - `Content-Type: application/json`
  - `Accept: application/json`
  - `x-openclaw-agent-id: main`

### 2.2 요청 및 응답 포맷 (OpenAI Compatible)
- **요청 Body (Even 앱 → 서버):**
  ```json
  {
    "model": "openclaw",
    "messages": [
      {
        "role": "user",
        "content": "이븐 리얼리티 G1 연동 메커니즘 요약해줘"
      }
    ],
    "stream": false
  }
  ```
- **응답 Body (서버 → Even 앱):**
  ```json
  {
    "id": "chatcmpl-g2-...",
    "object": "chat.completion",
    "created": 1731543200,
    "model": "openclaw",
    "choices": [
      {
        "index": 0,
        "message": {
          "role": "assistant",
          "content": "Even Realities G1은 스피커 없이 마이크로LED HUD 텍스트로만 답변을 표시합니다. HTTP 동기식 엔드포인트로 연동됩니다."
        },
        "finish_reason": "stop"
      }
    ],
    "usage": {
      "prompt_tokens": 120,
      "completion_tokens": 45,
      "total_tokens": 165
    }
  }
  ```

---

## 3. HUD 디스플레이 및 렌더링 예산 제약 (Display Budget)

스마트 안경은 일반 모니터나 스마트폰과 완전히 다른 시각적 디스플레이 제약을 가집니다.

1. **물리 디스플레이 규격:** 양안 640×200 해상도 모노크롬 녹색 MicroLED. 스피커·골전도 오디오가 없어 이 텍스트 HUD가 유일한 출력 채널이며, «듣기 편한» 같은 청각 전제 지시는 환각이므로 시각 포맷만 기술한다.
2. **글자 수 및 줄 수 상한:**
   - **기본 계약(서버 상한):** 최대 600자, 최대 10줄 이내 (서버 `G2AnswerBudget` 및 `G2AnswerLengthSettings` 기준).
   - **가장 이상적인 가독성:** 120~250자, 3~5줄(두괄식). 640×200 렌즈에서 600자는 3~4회 이상 스크롤을 강제해 보행 시야를 가린다. 서버 상한과 렌즈 권장치를 구분한다.
3. **텍스트 포맷팅 규칙:**
   - **0 URLs:** 안경 렌즈에서는 하이퍼링크 클릭이나 브라우저 오픈이 불가능하므로 URL 출력을 일체 배제(0 URLs).
   - **Markdown 정제:** 테이블(표), 마크다운 이미지, 복잡한 인라인 HTML은 마이크로LED 폰트 깨짐을 유발하므로 순수 텍스트 줄바꿈 중심 처리.
   - **Answer-First:** 결론을 첫 문장에 바로 배치하여 사용자가 고개를 들고 있는 최소 시간 동안 핵심을 즉시 습득할 수 있게 함.
   - **시각 전용 지시:** 오디오 출력이 없으므로 «소리로 듣기 좋게» «귀로 들을 수 있게» 류의 청각 지시를 생성 지시에 넣지 않고, 짧은 문장·항목 나열 등 렌즈에서 한눈에 읽히는 형식만 지정한다.

---

## 4. 레이턴시 및 타임아웃 예산 (Time Budget)

안경을 쓴 사용자는 질문 후 수 초 내에 반응이 없으면 통신 실패로 인식하며, Even 앱 자체에도 무조작 시 자동 대기 모드로 진입하는 타이머(10/20/30초)가 존재합니다. 아래 표의 수치는 서버 계약의 최악 상한이고, 실제 안경 사용에서는 앱의 10초 타이머를 방어하기 위해 **검색+생성 왕복 8초 이내(P95 < 8s)**를 운영 목표로 합니다. `stream:true`가 `UNSUPPORTED_STREAM`으로 거절되어 첫 텍스트 선전송이 불가하므로, 단일 JSON 응답을 8초 안에 완료하는 것이 유일한 슬립 방어책입니다.

| 단계 | 할당 시간 | 동작 및 방어 기제 |
| :--- | :--- | :--- |
| **총 예산 (Total)** | **24.0초** | 백엔드 진입부터 응답 반환까지의 상한선 |
| **검색/근거 수집** | **최대 7.0초** | `FORCE_LIGHT` 모드로 초고속 웹 검색(Brave) 수행, 시간 초과 시 기존 지식으로 즉시 생성 전환 |
| **LLM 생성 (Completion)** | **최대 14.0초** | 빠른 속도의 경량/고속 모델(Luna GPT-5.6 / OAuth) 적용, max_tokens 제한 |
| **응답 변환 및 네트워크** | **잔여 3.0초** | OpenAI 호환 JSON 직렬화 및 HTTPS 응답 반환 |

---

## 5. 상태 코드 및 장애 진단 매뉴얼 (Status Signals & Triage)

| HTTP 상태 | 발생 원인 | 조치 사항 |
| :---: | :--- | :--- |
| **`200 OK`** | 정상 생성 및 완료 | `choices[0].message.content`에서 본문 확인. |
| **`400 Bad Request`** | JSON 구문 오류 또는 지원되지 않는 파라미터 | 요청 메시지 필드 및 JSON 포맷 검증. |
| **`401 Unauthorized`** | 토큰 누락, 오타, 만료 또는 폐기 | G2 연결 홈(`/assets/g2-connect/index.html`)에서 `awxe_` 토큰 재발급 후 Even 앱에 갱신 등록. |
| **`403 Forbidden`** | 토큰 권한 범위(scope) 불일치 또는 관리자 세션 오류 | 토큰이 `/api/chat/sync` 허용 범위를 가졌는지 확인. |
| **`429 Too Many Requests`**| 요청 빈도 한도 초과 (분당 10회 제한) | 안경 연속 호출 간격 조절 및 쿨다운. |
| **`502 Bad Gateway`** | 백엔드 Native Completion 생성 실패 | 서버 모델 파이프라인 가용 상태 및 Start-RAG 백엔드 상태 점검. |
| **응답 지연/타임아웃** | 브라우저 테스트 25초 또는 앱 대기 한도 초과 | 검색 단계 지연 여부 및 모델 레이턴시 조사. |

---

## 6. 현장 장착 및 설정 순서

1. **토큰 발급:**
   - 브라우저에서 `https://abandonwareai.kro.kr/assets/g2-connect/index.html` 접속.
   - 관리자 로그인 후 **토큰 발급** 클릭 → 화면에 노출되는 `awxe_...` 토큰 1회 복사.
2. **Even 앱 등록:**
   - Even 앱 실행 → **Settings** → **Even AI** → **Agent Configuration** → **Add agent** 선택.
   - **Name:** `AbandonWare AI` (또는 원하는 에이전트 이름)
   - **URL:** `https://abandonwareai.kro.kr/api/chat/sync`
   - **Token:** 복사한 `awxe_...` 입력 후 저장.
3. **연결 및 동작 검증:**
   - 웹 테스트 툴(`assets/g2-connect/even-agent-test.js`)로 1회 HTTP 200 수신 확인.
   - G1 안경 착용 후 터치패드/링 제스처로 음성 질의 수행 → 마이크로LED 렌즈에 120~250자(3~5줄) 정돈된 답변 표시 확인.

---

## 7. 정제 팩트체크 및 신호 최적화 매트릭스

공식 사양 및 현장 검증을 통해 발견된 스펙 불일치(스피커 부재, G1/G2 명칭, 엔드포인트 URL 불일치, SSE 스트리밍과 앱 10초 타임아웃 등)는 [Even Realities G1 신호 연동 및 팩트체크 정제 매트릭스](even-ai-g1-signal-correction-matrix.md)를 참조하십시오.
