# demo-1 embedding API-first (pointer)

- 임베딩 provider 순서 SSOT: `docs/agents-rules/DEMO1-EMBEDDING-API-FIRST.md`
  — `api-primary → api-secondary → ollama-local`, `dimension_lock: true`
  (`configs/api-routing.yaml` 의 `embedding.order`가 기계 판독본).
- 로컬 Ollama는 분류된 API 장애·키 만료 폴백뿐 — 그때 `[AWX][embed-provider]`
  fallback 로그 1줄.
- 옛 "로컬/Ollama 임베딩 우선"·"전원 피크라 API 임베딩 금지" 문구는 폐기 —
  문구를 지우지 말고 "(폐기: DEMO1-EMBEDDING-API-FIRST.md 참고)"로 표시.
- 런타임 값 전환·인덱스 작업은 Codex E1/E2 세션 몫 — 이 룰은 문서·가드만
  가리킨다. 가드: `python -B scripts/embed_provider_order_guard.py`
  (exit 0/1/2 = PASS/FAIL/WARN).
