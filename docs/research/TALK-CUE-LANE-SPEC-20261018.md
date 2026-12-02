# demo-1 자체 기능 스펙: Talk Cue Lane (대화 큐 레인) — 2026-10-18 KST, HEAD e357fcf2
참고: Even Realities Conversate(조사 노트 TALK-CUE-LANE-RESEARCH-20261018.md). 복제 아님 — 이미 있는 demo-1 Conversate 스택 위에 "큐 종류 + 표시 규칙"만 얹는다.

## 이미 있는 것 (재사용, 새 스택 금지)
| 영역 | 위치 | 상태 |
|---|---|---|
| 세션/카드/에폭 | main/java/com/example/lms/assist/ConversateSessionService.java:21-52 (Card, Snapshot, WearDiagnostics) | 있음 |
| 카드 kind | ConversateController.java:82 (question/hint/answer만), ConversateCardPrompt.java:89 (FACT const) | 종류 구분 약함 |
| 발화 수용/질문 감지(로컬, 무료) | ConversateQuestionPolicy.java:30 QUESTION, :39 cueDecision (backchannel/followup/topic) | 있음 |
| ASR | ConversateAsrBridge.java, ConversateCloudStt.java (deepgram/soniox/local), 게이트 conversate.display.audio.enabled 기본 false | 있음 |
| 자동 음성 트리거 | ConversateSessionService.java:77 armAutoVoice(consent) | 있음 |
| 과거 문맥 창 | ConversateHintInputWindow.java, 롤링 전사 SessionService.java:59-61 | 있음 |
| 준비 자료(Prep 유사) | ConversatePreparedMaterials.java, ConversateController.java:105-107 /materials | 있음 |
| 답 파이프라인/증거 | ConversateAnswerPipeline.java, ConversateApiCueService.java (BM25 :142-145) | 있음 |
| 렌즈 표시 | static/assets/display/display-conversate.js, display-lens.js | 있음 |
| 큐 종류(용어/답/다음) | — | **없음 (GAP)** |
| 대화 종료 요약(Recap) | — (summary는 증거 요약뿐) | **없음 (GAP)** |
| 번역 | — | 없음 (OUT) |
| 인물 Bio | — | 없음 (OUT, 프라이버시) |

## 우리 트리거 규칙 (S1, 전부 로컬·무료 판정, 유료 분류 호출 0)
- 입력: final 발화만(partial 무시), cueDecision이 이미 SHOW 후보로 수용한 것만.
- ANSWER: QUESTION 패턴 매치 + 길이 ≥6자 + backchannel 아님.
- TERM: 질문 아님 + 영문 약어/대문자 토큰(2~10자) 또는 준비자료 용어 사전 히트 + 최근 10분 내 같은 용어 미표시.
- NEXT: 질문 아님 + 같은 화제 final 발화 3개 연속 + 마지막 큐 이후 ≥30초 침묵 없음 → 대화가 멈출 때(발화 간격 ≥6초) 1회.
- 우선순위 ANSWER > TERM > NEXT, 렌즈에는 한 번에 1개, 같은 kind 쿨다운 8초, 큐 표시 TTL 기존 값 재사용.
- 렌즈 접두어: "답 ·", "용어 ·", "다음 ·" (simple-caption 규칙 준수).
- 기본 OFF: conversate.cue-kind.enabled=false (되돌림 = 플래그).

## 컷라인
- S1 MVP: 순수 분류기 ConversateCueKind(새 파일) + 테스트 (Devin). 배선 없음.
- S1b: SessionService/Controller에 플래그 뒤로 배선 + 렌즈 접두어 (Codex, 판단 필요 영역).
- S2: 종료 Recap(로컬 RAM 카드 목록 + 마지막 N final → 1회 LLM 요약, opt-in, 저장 없음 기본).
- OUT: 번역, 인물 Bio, 파일 업로드 Prep 확장, 새 페이지.

## PLUS (되돌릴 수 있고 측정 가능)
- kind별 카운터(shown/suppressed_cooldown/suppressed_priority)를 WearDiagnostics에 노출 → 큐 과다/부족 수치로 조정.
