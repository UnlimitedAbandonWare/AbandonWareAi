# [SPEND-CAP] 에이전트 테스트 유료 API 상한 (2026-10-12 23:45 KST, 사용자 정정)

정정: "하루 1,000달러까지 테스트 가능"은 잘못 전달된 값이다. 올바른 값은 **하루 USD 10(모든 에이전트 합산)**이다.
이 문서가 이전의 모든 "1,000달러"·"천 달러" 표현보다 우선한다.

적용: Codex, Devin, Grok CLI, Grok Bot, Antigravity(agy), Clean, dot(관제).

## 규칙
1. 에이전트 검증·실험용 유료 API 호출(LLM·비전·임베딩·검색 등) 합계 ≤ USD 10 / KST 하루.
2. 한 지시서(브리프)당 기본 ≤ USD 2. 넘을 것 같으면 그 지점에서 멈추고 PARTIAL + 사용 추정액 보고.
3. 하루 누적이 USD 8에 닿으면 그날 남은 유료 테스트는 mock/replay/무료 tier로만 진행.
4. 대량 호출(배치 임베딩 재색인, shadow 100건 비교, 반복 eval 루프)은 시작 전 예상 비용을 적고, USD 2를 넘으면 ASK_ONCE.
5. 401/403/429는 재시도 0(기존 규칙 유지).
6. 보고 첫 줄 `외부 API:`에 호출 수와 추정 USD를 함께 적는다(정확값 모르면 UNVERIFIED 표기).

## 범위 밖 (이 상한으로 바꾸지 않음)
- 실제 제품 트래픽(사용자 본인 채팅)은 하드캡하지 않는다.
- 게스트 데모 일일 KRW 10,000 가드, application-meta-display.yml의 CONVERSATE_*_DAILY_USD 기본값(OpenAI 5.00, Gemini 0.50)은 그대로 둔다.
- Codex 크레딧(구독) 사용은 USD 상한 계산에 넣지 않는다.

## Gemini 에이전트 한도 (2026-10-14 04:46 KST 사용자 결정, devin-gemini-spend-governor-455560a1)
- Gemini 호출은 **KST 일 KRW 5,000 + 월 KRW 20,000**(AI Studio Is777 프로젝트 cap 미러) 중 더 빡빡한 쪽 기준으로 감속한다.
- 원장: `var/api-spend/gemini-YYYYMMDD.jsonl`(파일명 날짜=KST). 도구: `python -B scripts/gemini_budget.py status|check --est N`. 가격·환율 SSOT: `configs/gemini-budget.yaml`.
- 티어: <70% normal / 70~90% 저렴 Flash(gemini-2.5-flash-lite) 강등 / >=90% mock·free만 / >=100% block(check exit 2).
- 이 한도는 위 USD 10/일 상한과 **별도로** 둘 다 적용된다(Gemini는 둘 중 더 빡빡한 쪽).
- AI Studio 프로젝트 월 cap 상향은 사용자가 AI Studio에서 직접만 가능 — 에이전트 변경 불가.
