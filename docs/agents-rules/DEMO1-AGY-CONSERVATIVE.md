# DEMO1-AGY-CONSERVATIVE — agy(Antigravity CLI) 보수 운용 규칙 (T1, 2026-10-18 15:20 KST)

근거: 사용자 2026-10-18 15:13 KST "agy는 성능이 약하다, 문서 검색·도구 사용 특화 → 규칙을 보수적으로".
적용: 모든 agy 실행(헤드리스 `agy.exe -p`, `agy_autorun.ps1` 루프, `tools\agents\agent.cmd agy`, 대화형 포함).

## 1. 실행 형태
- 항상 `--mode plan`(읽기 전용). accept-edits / auto / `--dangerously-skip-permissions` 금지.
- 과제당 `--print-timeout` 600s 이하. 실패(stdout 0B·권한 거부)는 재시도하지 말고 기록만.
- 읽기 범위 추가는 `--add-dir`로만(읽기 전용 폴더). 비밀 파일(.env, 토큰, .codex/sessions) 읽기 금지.

## 2. agy에게 맡길 일 (이것만)
- 문서 검색·인벤토리(어떤 문서 어디에 무엇이 적혀 있나), rg/grep 결과 정리.
- 숫자·이름·경로 교차 대조(문서 값 vs 설정/코드 상수) — 결과는 MATCH / MISMATCH / UNSURE.
- 도구 실행 결과 요약(이미 있는 로그·리포트·테스트 출력 읽기).
- 공식 문서 웹 검색(출처 URL 표기).

## 3. agy에게 맡기지 않을 일 (Devin/Codex로)
- 코드 정합성 판정, 패치/STAGED 리뷰, 회귀 여부 판정, 설계 결정, 안전성 결론.
- 위 질문이 오면 관련 위치 인벤토리만 쓰고 판정은 `UNSURE (Devin/Codex 판정 필요)`.

## 4. 출력 규칙
- 첫 줄 `VERDICT:`는 사실 요약만. VERIFIED / REGRESSION / SAFE / CONFIRMED 같은 판정어 금지.
- 각 줄은 `FACT: <file:line> "<원문 그대로 인용>"` 또는 `UNSURE: <이유>`. 추측보다 UNSURE.
- 30줄 · 3,000자 이하. 인용은 원문 그대로(번역·요약한 인용 금지).

## 5. 결과 사용
- agy 출력은 **단서(lead)**다. Devin/Codex/Grok Bot이 live tree에서 다시 확인한 것만 근거로 쓴다.
- agy 단독 근거로 VERIFIED·DONE·채널 판정 줄을 쓰지 않는다.

## 6. 관련
- 역할: `docs/agents-rules/DEMO1-AGY-SPECIALIZATION.md`, `.agents/rules/orchestra-agy.md`
- 루프: `C:\Users\nninn\grokbot-tools\agy-autorun\agy_autorun.ps1` (v3: 이 규칙을 모든 과제 앞에 고정 preamble로 붙임)
