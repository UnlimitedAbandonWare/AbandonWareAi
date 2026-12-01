# DEMO1-EMBEDDING-API-FIRST — 임베딩 provider 순서 SSOT

임베딩 provider 순서의 단일 기준 문서. 다른 규칙·스킬·문서가 이 파일과
다르면 이 파일이 이긴다. 이 문서는 규칙을 고정할 뿐 런타임 provider 값을
직접 바꾸지 않는다 — 값 전환은 Codex E1/E2 세션 몫이다.

## 근거(사실)

- 사용자 결정 2026-10-11 11:05 KST: "화력 우선, 요금은 문제 아님".
- 채팅 LLM은 2026-10-02~03 결정으로 API 우선으로 이미 전환됐다.
- 현재 일반 RAG/검색 임베딩 기본값은 로컬 Ollama:
  `main/resources/application-llm.yaml` `embedding.provider:
  ${EMBED_PROVIDER:ollama}`, `application-desktop-gpu-node.yml` 동일 기본.
- `EMBED_PROVIDER`는 Process/User/Machine 환경과 `src\.env` 어디에도
  없으므로 기본값 `ollama`가 그대로 적용된다.
- FocusMemory 임베딩은 이미 API 우선 경로(`focus-memory.prefer-cloud-
  embedding`)를 쓴다 — 본 규칙은 그 경로를 바꾸지 않고 일반
  RAG/검색 임베딩 순서를 다룬다.

## 순서 (SSOT)

`configs/api-routing.yaml` 의 `embedding.order`가 기계 판독본이다:

```yaml
embedding:
  order: [api-primary, api-secondary, ollama-local]
  dimension_lock: true
```

1. `api-primary` — 키가 존재하는 최고 품질 API 임베딩 모델
   (구체 모델은 Codex E2 bakeoff 결과로 확정).
2. `api-secondary` — 인덱스와 같은 차원을 내는 다른 API 모델.
3. `ollama-local` — 로컬 Ollama(qwen3-embedding:4b 등), **마지막 폴백**.

## 차원 규칙 (dimension lock)

- 폴백은 인덱스와 같은 model+차원일 때만 유효하다.
- 차원이 다르면 그 벡터 검색은 건너뛰고 "근거 없음"으로 처리한다 —
  조용한 오답 금지.
- 기존 벡터 인덱스는 삭제·재색인하지 않는다.
- `NovaNoiseTurboFilter`가 "dimension mismatch" 경고를 숨기므로 차원
  불일치는 지문(META_EMB_DIM)·가드 로그 등 다른 경로로 드러나야 한다.

## 전환 절차 (provider만 바꾸면 기존 인덱스와 차원이 안 맞을 수 있음)

1. E1: 새 provider로 shadow 인덱스를 만든다.
2. 100문서 검증(검색 품질·차원·지문).
3. 설정 1줄 전환(`EMBED_PROVIDER` 또는 해당 yml 값) — Codex E1/E2 몫.
4. 되돌리기 토글 유지(환경변수 하나로 ollama 복귀 가능하게).

## 예외 — Ollama가 쓰이는 유일한 경우

- API 장애·키 만료 등 분류된 API 실패 시에만 로컬 Ollama로 폴백.
- 폴백 발생 시 `[AWX][embed-provider] fallback ...` 로그 정확히 1줄.
- 요금은 기록만 한다 — provider 선택 판단 기준으로 쓰지 않는다.

## 폐기(retired) 규칙 — 이 파일이 이긴다

아래 표현들은 본 SSOT로 대체된다. 문구 자체는 삭제하지 않고
"(폐기: DEMO1-EMBEDDING-API-FIRST.md 참고)"로 표시한다.

- "무료·로컬 우선(Ollama 우선)" 임베딩 정책 — 폐기.
- "RAG·embed stay/keep 3090-local" 류의 로컬 우선 지시 — 폐기.
- "3090 전원 피크라서 API 임베딩 우선 금지" — 폐기(전원 이슈 해결됨).

## 가드

- `python -B scripts/embed_provider_order_guard.py` — 읽기 전용 점검.
  exit 0 PASS / 1 FAIL / 2 WARN. `--strict`는 기본값-ollama WARN을
  FAIL로 격상. `agent_preflight.py`에서 WARN 모드로 매 세션 노출.
- 문장 가드: `scripts/routing_policy_wording_check.py`와 병행 — 이 파일의
  폐기 목록 문구는 포인터가 붙은 경우에만 허용된다.
