# Antigravity 활용 범위 및 정책 경계 (2026-12-02)

- **기준 일시**: 2026-12-02 KST
- **공식 근거**는 [Google Antigravity 추가 서비스 약관 제6조](https://antigravity.google/terms)와 [공식 CLI 기능 문서](https://antigravity.google/docs/cli-features)다. 이 문서는 2026-12-01 정책 변경 건을 다룬다. 공개 약관 본문에서 개정일은 확인되지 않았다.

## 1. 11월 30일~12월 1일 정책 완화·명확화 내용
- **제재 범위**는 약관 위반에 따른 Antigravity 접근 정지다. 제6조는 접근 복구를 위한 이의 제기 경로와 일반 Google 계정에 영향이 없음을 명시한다.
- **공식 허용 범위**:
  - 수정되지 않은 공식 Antigravity IDE·CLI(`agy`, 헤드리스 `agy -p` 포함) 직접 실행 및 스크립팅/CI.
  - 다른 에이전트 하네스에서 수정되지 않은 `agy`를 공식 인터페이스(CLI, Agent Client Protocol 등)로 호출.
  - 공식 확장 메커니즘(MCP 서버, 스킬, 룰, 훅, 플러그인) 활용.
- **제6조에서 금지하는 행위**
  - 공식 런타임 외부 제3자 소프트웨어로 Antigravity OAuth 토큰/자격증명을 추출·복사·재사용.
  - Antigravity 하네스를 변조하거나 외부 서버(`/chat` 등)용 원시 모델·검색 프록시 백엔드로 래핑.
  - 개인 구독 할당량 공유·풀링·재판매.

## 2. AbandonWare AI 연동 분리 원칙
| 영역 | 사용 경로 | 비고 |
| --- | --- | --- |
| 제품 런타임 (`/chat`, RAG, 검색 보강) | 공식 **Gemini API** (`GeminiGateway` / Gemini Flash + `google_search` grounding) + Brave/Naver/Exa + 승인 `chatgpt-oauth` | Antigravity OAuth·런타임 프록시 결합 0건 |
| 개발·에이전트 오케스트레이션 | 사용자가 공식 Antigravity IDE·CLI를 직접 사용한다. 개발 인계에는 `orchestra_paste.py --continuation`을 사용하고 자동 배정은 기존 관리 큐의 Devin·Codex/SOL 레인을 사용한다. | Grok CLI 전환 정책은 [별도 운영 문서](GROK-CLI-SUNSET-GEMINI-FLASH-20261202.md)를 따른다. |

저장소의 [Antigravity 계정 보호 규칙](../../AGENTS.md)은 자동 실행을 더 좁게 제한한다. Codex, Devin, Grok, 제품 서버, MCP, 스케줄러 및 복구 도구에서 Antigravity 하위 실행, 열린 창에 대한 자동 입력·붙여넣기·제출, OAuth 자료 읽기·복사·재사용, 계정 자동 전환과 한도 우회를 금지한다. 사용자의 공식 CLI 직접 스크립팅·CI에는 해당 인증 유형과 공식 정책을 적용한다.
