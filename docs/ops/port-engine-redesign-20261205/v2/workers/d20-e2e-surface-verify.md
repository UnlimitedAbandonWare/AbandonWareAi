# D20 종단 검증 — 인증·웹·디바이스 표면·RAG·GraphRAG·MCP 실제 실행
- 실행 주체: `agy` 메인 오케스트레이터 통합 수행 (`d20-e2e-surface-verify` 대기 슬롯 인수)
- 원시 영수증: `var/port-engine-poc/v2/dev_18190_e2e_verify.json`
- 실측 결과:
  1. **신규 빌드 반영(`18191`)**: `verdict=FRESH` (`exitCode=0`), `awx.build.id=34c9f5ee-dirty-20261206-002300` (`PID 43600`), `/actuator/health` `200 UP`
  2. **웹 `/chat` 및 기기 표면(`18190`)**: `/chat` `200 MAIN_OK`(UI 마커 6/6, `chat.js`), `/api/public/devices/surfaces` `200` (`meta-rayban-display`, `smartphone-dabark`, `even-g2`, `wearable-generic`, `web-chat`)
  3. **인증·OAuth 실호출(`demo1-test-model-policy`)**: `/api/chat/models` `200`(`chatgpt-oauth:*` 12개), `chatgpt-oauth:gpt-6.2-sol` -> `/api/chat/sync` `HTTP 200`, `observedProvider=chatgpt_oauth`, `observedModel=gpt-6.2-sol`, `checkVerdict=OK`
  4. **RAG·LangGraph·GraphRAG**: `/api/diagnostics/embedding` `200`, `/api/diagnostics/langgraph-contamination/reports` `200`, `/api/admin/graph/learn-status` `200` (무인증 POST `/replay`·`/learn-text`는 `403`, `/api/rag/probe`는 공개 1.5s 예산 가드 `408` 관측 그대로 기록 — `VIBE_OPEN` 정책 준수)
  5. **MCP 실제 실행**: 루프백 `/tools/mcp.ping` 및 JSON-RPC `tools/list`·`tools/call` 왕복 `200 OK`(1.1~1.9 ms) + 세션 내 `agy_fleet`·`devin_sub` MCP 실호출 완료
  6. **보호 대상 무결성**: MAIN `18180` `PID 30908` 유지(`true`), 시스템 Caddy `PID 13496` 유지(`true`).
