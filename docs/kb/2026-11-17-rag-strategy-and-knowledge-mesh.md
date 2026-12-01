# RAG 검색 전략 및 프롬프트 컨텍스트 지식 메쉬 표준

> **기준 일시**: 2026-11-17 KST  
> **SSOT 근거**: `ChatService.java`, `PromptBuilder.java`, `DEMO1-EMBEDDING-API-FIRST.md`  
> **상태**: ACTIVE

---

## 1. 프롬프트 컨텍스트 조립 원칙

- **단일 빌더 원칙**: RAG 프롬프트 조립은 반드시 `PromptBuilder.build(PromptContext)`를 통해 수행되어야 하며, `ChatService` 경로에서 임의의 문자열 결합(ad-hoc concatenation)을 수행하지 않습니다.
- **예외 안전성**: 검색 결과가 없거나(0건), 프로바이더 타임아웃 발생 시 빈 프롬프트로 크래시되지 않고 기본 시스템 프롬프트로 안전하게 폴백합니다.

---

## 2. 외부 검색 프로바이더 우선순위 계층

1. **1순위 (Primary)**: Brave Search API (실시간 일반 웹 정보 및 최신 사실 확인)
2. **2순위 (Technical/Code)**: Exa MCP (`exa`, `exa-code`) (코드베이스 구조, 라이브러리 공식 스펙 탐색)
3. **3순위 (Grounding Fallback)**: Gemini Google Search Grounding (신뢰성 높은 공식 출처 교차 검증)
4. **4순위 (Offline Fallback)**: Ollama / Local Embeddings (네트워크 단절 시 최후의 로컬 폴백)

---

## 3. 지식 메쉬 및 지속적 학습 (AutoLearn)

- `train_rag.jsonl`은 단일 진실 소스(SSOT)로 유지되며 임의의 비공식 포맷이 혼입되지 않도록 스키마 검증을 거칩니다.
- 검증되지 않은 가설이나 모의 데이터는 RAG 인덱스에 직접 반영하지 않고, 로컬 하네스 통과 후에만 정식 승격합니다.
