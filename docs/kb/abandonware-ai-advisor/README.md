# AbandonWareAi 전담 Grok 기술 자문 (`abandonware-ai-advisor`) 안내

본 디렉터리는 Grok 웹(`grok.com`) 및 전용 Grok Bot에서 활용할 **AbandonWareAi 홈페이지(`/chat`) 전담 기술 자문 스킬 및 DOT 역할 분리 패키지**의 빠른 진입 인덱스입니다. 문서 이중화로 인한 드리프트를 막기 위해 모든 본문 정본은 `.agents/skills/abandonware-ai-advisor/` 한 곳에서 관리합니다.

## 정본 구성 파일

1. **스킬 정본 (`SKILL.md`)**: [`.agents/skills/abandonware-ai-advisor/SKILL.md`](../../../.agents/skills/abandonware-ai-advisor/SKILL.md)
   - 질문 분기(AbandonWareAi 질문 vs 일반 질문 제약 우회), 홈페이지(`/chat`) 및 최신 로컬 소스 우선 원칙, 신규 기능 ROI 4축 평가, 확인 사실 vs 미확인 추정 분리, GPT Pro 웹 독립 반례 제시, DOT 비침범 가드레일.
2. **Grok 웹 첨부용 UAW·아키텍처 핵심 요약본**: [`.agents/skills/abandonware-ai-advisor/references/UAW-GROK-ADVISOR-SUMMARY.md`](../../../.agents/skills/abandonware-ai-advisor/references/UAW-GROK-ADVISOR-SUMMARY.md)
   - `UAW.txt` 핵심 설계 원칙 추출본 + `2026-12-07` 기준 실제 활성 소스(`PageController`, `ChatApiController`, `ChatWorkflow`, `SearchDecisionService`, `PolicyBasedModelRouter`, `DynamicContextCompressor`, `FactVerifierService`, `AnswerExecutionTrace`, `DeviceSurfaceRegistry`) 및 레거시/퇴역/드리프트 반례 목록.
3. **Grok 웹 프로젝트 지침 & Grok Bot 봇 단위 격리 절차**: [`.agents/skills/abandonware-ai-advisor/references/GROK-WEB-AND-BOT-DEPLOYMENT.md`](../../../.agents/skills/abandonware-ai-advisor/references/GROK-WEB-AND-BOT-DEPLOYMENT.md)
   - Grok 웹 `Project Instructions` 복사·붙여넣기 원문 + Grok Bot `scope=agent` 프로필 메모리 및 `Private skills` 봇 단위 격리 절차.
4. **DOT 역할 보호 및 공식 4관문 위험 신호 전달 규약**: [`.agents/skills/abandonware-ai-advisor/references/DOT-BOUNDARY-AND-SIGNAL-ESCALATION.md`](../../../.agents/skills/abandonware-ai-advisor/references/DOT-BOUNDARY-AND-SIGNAL-ESCALATION.md)
   - 5대 평면 분리(`grok_advisor` / `chatgpt_dot` / `local_codex_dot` / `gptpro_web` / `product_rag_memory`), `P0~P3` 명칭 충돌 방지, `agy_dot_risk_guard.py` → `agy_dot_relay.py` 공식 4관문 절차.
5. **Grok CLI 명시 호출 전용 어댑터**: [`.grok/skills/abandonware-ai-advisor/SKILL.md`](../../../.grok/skills/abandonware-ai-advisor/SKILL.md) (`disable-model-invocation: true`).
