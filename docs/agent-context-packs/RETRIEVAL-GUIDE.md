# RETRIEVAL-GUIDE — 새 세션 읽기·검색 순서 (docopt P6)
> 한 장 계약. 원문 SSOT가 이 요약보다 항상 이김. 재검사: `python -B data\agent-handoff\devin-docopt-6c7db31a\P6\guide_check.py --root .`

## 1. 읽기 순서 (문서)
1. 역할 pack 1개만: `docs/agent-context-packs/PACK-devin.md` · `docs/agent-context-packs/PACK-codex.md` · `docs/agent-context-packs/PACK-grokbot.md` — 승자 값·카테고리별 file:line만 담김.
2. `docs/agent-context-packs/DOC-PRIORITY-INDEX.md` 에서 작업 카테고리 표 1개만 (8개 중 해당 것 — 통째로 읽지 않음).
3. Find-Fact: pack·index가 준 `file:line` 구간만 연다 — 본문 전체는 그 줄로 부족할 때만.
4. `docs/wiki/index.md` → 해당 wiki 페이지 (넓게 읽기 전 필수).
5. 원문 전체 읽기 = 마지막 수단. 읽기 전 `data/agent-handoff/devin-docopt-6c7db31a/P1/inventory.json` flags로 backup/dup/stale 제외.

## 2. 검색 순서 (외부로 나가기 전)
0. 계획: `python -B tools\docopt\source_rank.py plan "질문"` — intent 판정·cache 조회·단계·cap을 한 번에.
1. 저장소 안 (repo-inventory → repo-grep → wiki-index) — 무료, 외부 0.
2. 캐시: `python -B tools\docopt\source_rank.py cache get "질문"` (TTL·cap은 `tools/docopt/source-rank.yaml` 이 SSOT).
3. 무료 웹 (web-official `site:` → web-general) — 외부 호출 상한 3, cap, not target.
4. 유료 grounding: `python -B scripts\gemini_search_worker.py "질문"` — 무료 lane 실패 후에만, 거버너 경유.
- 401/403/429 는 재시도 금지 — 근본 원인만 보고 (record_error가 cache에 남음).

## 3. intent별 쿼리 템플릿 (P4 확정 5종)
- repo-fact: `{path}:{line} 무엇` → repo lane 전용, 외부 0
- api-spec: `site:{official_domain} {질문} {연도}` (vendors 17개 — `tools/docopt/source-rank.yaml`)
- error-debug: `{테스트명/예외} FAILED` → repo 먼저, fingerprint 어휘로 web fallback
- best-practice: `site:{official_domain} {질문} best practices {연도}` — wiki 먼저
- news: `site:{공식_도메인} {질문} {연도}` → web-general 교차확인
- 전체 JSON 예시: `data/agent-handoff/devin-docopt-6c7db31a/P4/examples.md`

## 4. 결과 기록
- 재사용 가치 있는 답: `python -B tools\docopt\source_rank.py cache put "질문"` → `data/agent-handoff/devin-docopt-6c7db31a/cache/search-cache.jsonl` (summary ≤500자, 비밀값·민감 쿼리 원문 금지).
- 세션 ledger 1줄: `질문 -> 사용 source (cache hit|miss|skip, external n/cap)`.

## 5. 멈춤 규칙
- 같은 질문 2회 실패 → plan의 fallbacks 순서대로 다음 정보원.
- 외부 cap 도달 → STOP_CAP 보고 후 종료. 쿼리 변형 반복으로 cap 우회 금지.
- plan `anchored:true` (repo anchor) = 외부 0으로 시작.

## 6. 문서 충돌
- DOC-TIER 높은 쪽이 이김 (T0>T1>T2>T3>T4 — `docs/agents-rules/DEMO1-DOC-TIER.md`), 같으면 코드 앵커 > 최신 날짜.
- 충돌 승자 값 4개는 DOC-PRIORITY-INDEX 상단 표 — 사용 전 file:line 원문 확인.
- 지는 쪽은 지우지 말고 ledger에 `DOC-TIER CONFLICT <fact> <winner> > <loser>` 1줄.
