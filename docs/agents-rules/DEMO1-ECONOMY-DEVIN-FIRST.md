# DEMO1-ECONOMY-DEVIN-FIRST (2026-10-11 13:52 KST, 사용자 확정 — MAX-PUSH 종료)
> **[CODEX-ROTATION 2026-11-01 11:50 KST — 사용자 확정, 상시(만료 없음)]** <!-- CODEX-ROTATION-20261101 -->
> 이 블록이 아래 MAX-WINDOW·§2 'Codex는 가끔/리셋 뒤에만·동시 최대 2개'·'dot 세션 새로 만들지 않기, 끝난 세션 재사용'·§3 'Codex 크레딧(가끔)'보다 우선한다. Devin-first 시간 제한(오후 3~4시까지 Codex 보류 등) 없음.
> - Codex(gpt-6.2-sol, effort auto high/ultra)는 Devin과 **동시에 상시** 쓴다: 쓰기 세션 최대 3(파일 비겹침 lease) + 읽기 전용 판정 1. 끝나면 다음 브리프로 새 세션을 돌려가며 연다(rotation). dot 세션 재사용 강제 없음 (2026-11-19 SOL 6.2 승격).
> - 유지: 파일 비겹침 lease·hot file writer 1명·push/merge/git 쓰기 금지·비가역 삭제 금지·비밀 열람 금지·401/403/429 재시도 금지·모델 경보/self-heal·120분 체크포인트 푸터.
> - 실제 한도: 공급자 주간 한도(used_percent)·크레딧이 바닥나면 그때만 Devin 단독으로 돌아간다(우리 규칙이 아니라 공급자 한도). 되돌리기: 이 블록 삭제 또는 *.bak-codexrot-20261101 복원.
> - 범위 명확화(2026-12-04): 위 '쓰기 3 + 판정 1'은 상시 standing default다. 사용자·정본 계획이 명시한 multi-SOL campaign allocation(예: SOL 5 역할 배정)은 해당 campaign 범위 안에서 이 기본값보다 우선한다. 아래 만료된 MAX-WINDOW의 '쓰기 1+판정 1'과 §2의 과거 '최대 2' 문구는 standing cap으로 읽지 않는다.
> **[MAX-WINDOW 2026-10-18 15:25 ~ 19:25 KST — 사용자 확정, 19:25 KST에 자동 만료]** <!-- MAX-WINDOW-20261018 -->
> 이 4시간 동안 Codex gpt-6.1-sol 사용 한도가 해제됐다(Astra는 한도 소진이 빨라 쓰지 않음). 창 안에서는 아래 §1 effort 줄·§2 'Codex는 가끔/리셋 뒤에만'·§3 비용 순서의 'Codex 크레딧(가끔)'보다 이 블록이 우선한다.
> - 모델: [갱신 15:45 KST, MODEL-ALERT, 2026-11-19 SOL 6.2 승격] dispatcher 기본 모델은 **영구 gpt-6.2-sol**(Desktop 번들 codex.exe). Astra = `-Model gpt-6-astra`(또는 `gpt-6.2-astra`, 명시 시에만). 과거 6.1 고정 와전은 교정됨 → **5.6이나 6.1로 내려가지 않음**. 거절·무응답이면 `codex_selfheal.ps1`이 번들 exe 전환/npm @latest 후 같은 모델로 1회 재시도하고 `[MODEL-AUTOFIX]`/`[MODEL-AUTOFIX-FAILED]`, 실제 모델≠요청은 `[MODEL-MISMATCH]` 경보(run meta·채널·`var\grokbot-codex-runs\MODEL_ALERT.txt`).
> - effort: 기존 현행 그대로(기본 high, judge·deep·root-cause만 ultra). Codex를 쉬게 두지 말 것: 판정 큐·heavy 작업을 연속 배정(쓰기 세션 1 + 읽기 전용 판정 1, ROLE-OPT R4 유지; 같은 hot file writer 1명).
> - 19:25 KST 이후 이 블록은 효력 없음(지우지 않아도 됨). 즉시 끝내려면 이 블록과 dispatcher의 MAX-WINDOW-20261018 블록 삭제. 백업: *.bak-maxwindow-20261018-1528.

Codex 사용 한도가 소진됐다. 오늘 오전의 "토큰 최대 사용·끝까지 읽기·diff 리뷰 2회" MAX-PUSH 규칙은 종료되고, 아래 경량 규칙으로 돌아간다. 기능(lease·checkpoint·RED→GREEN·NO-QUESTION AUTO·API 우선)은 그대로 유지한다.

## 1. 경량 토큰 규칙 (Codex·Devin 공통)
- 읽기: 지도 먼저(repo wiki `docs/wiki`, `embed_path_map`, Find-Fact) → 필요한 구간만 file:line로 읽는다. 파일 전체 펼치기·같은 파일 재읽기 금지.
- 설계는 1줄(원인·수정·되돌리기), diff 자체 리뷰 1회.
- 테스트는 바뀐 경계의 focused 테스트만(전체 스위트 금지). 이미 PASS한 검증은 해시가 같으면 재실행 안 함(successful replay skip).
- 라이브 호출 상한 기본 10회(지시서에 명시하면 그 값). 401/403/429 재시도 금지 유지.
- 보고는 PASS/PARTIAL 표 1개 + NEXT 1줄. 장문 EVIDENCE는 파일로만.
- Codex 실행 effort 기본 medium(dispatch 기본값). high는 원인 불명 디버깅에만, ultra 금지. **[SUPERSEDED 2026-10-18 14:51 KST → 현행: effort 기본 high, judge·깊은 원인추적·deep patch만 ultra (`codex_dispatch.ps1` effort auto). SSOT `docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md`]** <!-- SKILLOPT-1018 -->

## 2. 역할 분담 (Grok Bot ↔ Devin 기본, Codex는 가끔) [일부 SUPERSEDED 2026-11-01 → CODEX-ROTATION: Codex 쓰기 3+판정 1 상시·rotation, dot 재사용 강제 없음; SSOT `docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md`]
- Grok Bot: PC에서 사실 확인·가벼운 수정(백업·되돌리기 가능)·지시서 증폭(근거 file:line, Acceptance, 금지 목록)을 맡는다.
- Devin: 소스 수정·테스트·라이브 검증의 기본 실행자. Grok Bot이 증폭한 PASTE_DEVIN_* 지시서를 받는다.
- Codex: 남은 크레딧/리셋 뒤에만, Devin이 막힌 깊은 Java 원인 추적 1건씩. 동시 세션 최대 2개. **[SUPERSEDED 2026-11-01 → CODEX-ROTATION 블록: 쓰기 3 + 판정 1 상시]**
- dot(관제): 계획·우선순위. 세션 새로 만들지 않기, 끝난 세션 재사용. **[SUPERSEDED 2026-11-01 → 재사용 강제 없음, rotation]**

## 3. 비용·모델 순서 (화력 우선 유지, 순서만 갱신)
Devin(구독) → 외부 유료 API(최고 품질) → Codex 크레딧(가끔) → 무료 → 로컬 Ollama 맨 마지막. 요금은 기록만. **[SUPERSEDED by AGENTS.md:63 (2026-10-24 OAuth quota-first; 모델 목록 2026-11-19 SOL 6.2 정합) → 현행: Devin → OAuth(chatgpt-oauth:* / gpt-6.2-sol / gpt-5.6-luna / Codex OAuth 한도 최우선) → paid API → free → local Ollama (last)]**

## 되돌리기
Codex 한도가 리셋돼 다시 MAX-PUSH를 하려면 사용자 지시로만. 이 파일과 PUSH_RULES.md의 ECONOMY 블록을 지우면 된다.

## 4. 막힘 방지 추가 규칙 (2026-10-11 14:40 KST, Grok Bot — 오늘 세션 기록에서 확인된 반복 막힘)
- 재기동 창 교착 금지: "15분 무활동"은 세션들이 서로 기다리느라 오늘 3회 연속 성립하지 않았다. 대신 관제(dot) 또는 사용자가 BROADCAST.md에 `RELOAD_WINDOW <HH:MM> KST` 한 줄을 쓰면, 모든 세션은 그 시각 5분 전에 checkpoint 후 소스 쓰기를 멈추고, 창 소유자 1명이 demo1-dev-reload 절차로 1회 재기동·검증한다. 15분 규칙은 창 공지가 없을 때만 적용. [SUPERSEDED 2026-10-24 -> 사용자 10/22 서버·포트 자유 접근; ledger]
- 공유 워처(dev_reload_watch.ps1) 일시정지(suspend) 금지. 멈춰야 하면 RELOAD_WINDOW를 요청한다(오늘 Q2가 PID 65764를 suspend해 소스 반영이 멈춘 사고).
- 같은 목표를 PARTIAL/HOLD로 3회 연속 재개했으면 4회째는 하지 않는다: 남은 것을 data\agent-queue\devin.md 티켓 1줄로 넘기고 그 세션은 종료(무한 세부 파기 방지).
- 공용 정답셋 1개: 실제 문서 300·골든 84(KO52/EN32, embed-doc-api4 산출물)를 모든 평가(E2·BM25·Q1·Q2)의 기본 입력으로 재사용한다. 새 합성 골든 금지, 관계형(Q2) 라벨은 이 셋에 추가 주석으로만.
- 큐 항목 하나 끝낼 때마다 `python -B scripts\wiki_refresh.py --changed` 결과를 STATUS에 1줄(영향 페이지가 있으면 그 페이지만 갱신).
