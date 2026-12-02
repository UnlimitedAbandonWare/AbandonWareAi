# Antigravity 활용 범위 및 정책 경계 (2026-12-02)

- **기준 일시**: 2026-12-02 KST
- **공식 근거**: Google Antigravity Terms of Service Section 6 (2026-12-01 개정, Varun Mohan 공지, `antigravity.google/terms`)

## 1. 11월 30일~12월 1일 정책 완화·명확화 내용
- **제재 격리**: Antigravity 약관 위반/오탐 제한은 Antigravity 접근에만 적용되며 일반 Google 계정(Gmail·Drive·Photos 등)으로 전파되지 않음(이의 제기 경로 명시).
- **공식 허용 범위**:
  - 수정되지 않은 공식 Antigravity IDE·CLI(`agy`, 헤드리스 `agy -p` 포함) 직접 실행 및 스크립팅/CI.
  - 다른 에이전트 하네스에서 수정되지 않은 `agy`를 공식 인터페이스(CLI, Agent Client Protocol 등)로 호출.
  - 공식 확장 메커니즘(MCP 서버, 스킬, 룰, 훅, 플러그인) 활용.
- **여전히 엄격히 금지되는 행위** (`AGENTS.md` Antigravity 계정 보호와 동일):
  - 공식 런타임 외부 제3자 소프트웨어로 Antigravity OAuth 토큰/자격증명을 추출·복사·재사용.
  - Antigravity 하네스를 변조하거나 외부 서버(`/chat` 등)용 원시 모델·검색 프록시 백엔드로 래핑.
  - 개인 구독 할당량 공유·풀링·재판매.

## 2. AbandonWare AI 연동 분리 원칙
| 영역 | 사용 경로 | 비고 |
| --- | --- | --- |
| 제품 런타임 (`/chat`, RAG, 검색 보강) | 공식 **Gemini API** (`GeminiGateway` / Gemini Flash + `google_search` grounding) + Brave/Naver/Exa + 승인 `chatgpt-oauth` | Antigravity OAuth·런타임 프록시 결합 0건 |
| 개발·에이전트 오케스트레이션 | 공식 Antigravity IDE/CLI + `agy_fleet` MCP + `devin_sub` MCP + `orchestra_paste.py --continuation` + Devin 20 + SOL 6.2 | Grok CLI 부재·만료 시 자동 인수 |
