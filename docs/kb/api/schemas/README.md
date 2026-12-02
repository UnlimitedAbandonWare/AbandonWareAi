# 공식 스키마와 프로젝트 참조

[official-snapshots.json](official-snapshots.json)은 2026-11-28에 받은 공식 원본 8개의 URL, 형식, 버전, 크기, SHA-256을 기록한다. 로컬 원본은 [스키마 보관 경로](../../../../var/api-knowledge-20261128/official-schemas)에 있다. 다른 checkout에서는 manifest의 공식 URL에서 선택 파일만 받아 hash와 확인 날짜를 갱신한다.

| 공식 계약 | 적용 범위 |
|---|---|
| Exa OpenAPI | Search/Contents를 포함한 Exa 제품 API. MCP 도구 입력은 host discovery 결과를 사용한다. |
| OpenAI OpenAPI | Platform API. ChatGPT OAuth 내부 transport에는 적용하지 않는다. |
| TypeSafe direct OpenAPI | 직접 `/v1/systemone`, `/v1/models`. Vercel AI Gateway의 legacy evaluate/decisions 계약은 [Vercel Decision](https://vercel.com/docs/ai-gateway/modalities/decision)에 있다. |
| Soniox REST OpenAPI | 연결형 STT websocket의 frames는 [별도 WebSocket 레퍼런스](https://docs.soniox.com/api-reference/stt/websocket-api)를 보며 REST 스키마로 대체하지 않는다. |
| Deepgram OpenAPI 및 AsyncAPI | REST의 path와 live WebSocket 이벤트를 서로 해당 명세에서 읽는다. |
| MCP JSON Schema | AWX stdio 구현이 알리는 2024-11-05. 다른 transport의 프로토콜 negotiation은 카드 참고. |
| Qdrant OpenAPI | 공식 v1.18.0 태그. 프로젝트 제품의 기본 route 여부는 별도. |
| 기타 | 제공자 문서의 operation type, 응답 샘플 및 버전이 우선이다. 검증한 공식 전체 파일이 없는 서비스는 이 목록에서 생략했다. |

[project-wire.schema.json](project-wire.schema.json)은 내부 예제와 소비 필드만 다루는 JSON Schema이다. 전체 요청을 허용하는 공식 스키마가 아니며 validation 성공은 실제 서버 호환이나 과금 안전을 입증하지 않는다. 추가 필드, 멀티모달 및 streaming을 구현할 때는 provider의 원본을 본다. [wire-examples.json](wire-examples.json)은 이 스키마에 매칭되는 합성 데이터다.
