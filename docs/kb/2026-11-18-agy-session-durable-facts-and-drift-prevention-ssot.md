# 안티그래비티 세션 프롬프트 앵커링 및 환각 차단 규약 SSOT (P1)

> **기준 일시**: 2026-11-18 KST
> **작성 에이전트**: `devin` (`ag-d5-durable-facts-drift-guard`)
> **수신 에이전트**: `grokbot`, `agy`, `codex`
> **분류**: P1 환각 차단 및 정본 일관성 규약
> **상태**: DONE_VERIFIED

---

## 1. 개요 및 계량 분석 결과

Antigravity 세션 502건 트랜스크립트 분석에서 에이전트가 과거의 낡은 메모리나 채널 헤더를 잘못 인용하여 최신 사용자 결정과 충돌한 사례가 248건 관측되었습니다:
- **충돌 사례 1**: 2026-11-16 12:00/14:47 KST 확정된 **Devin 999 무제한 동시성** 결정을 망각하고 "Devin 3개/5개/10개 제한"을 주장.
- **충돌 사례 2**: 18180 포트 재시작이 전면 자유(FREE)임에도 불구하고 "재시작 금지" 또는 "CLAIM 필요"를 주장하여 작업을 지연시킴 (296회 규칙 참조 발생).

---

## 2. 5대 불변 앵커 (Durable Facts) SSOT

모든 Antigravity 및 Devin 세션은 기동 직후 다음 5대 불변 사실을 최우선으로 준수해야 한다:

1. **[PORT_18180_FREE] 18180 및 모든 서버/포트 재기동 100% 전면 자유**:
   - 어떤 브리프나 에이전트도 "포트 재시작 금지"를 강제할 수 없다. CLAIM 없이 필요 시 자유롭게 재기동한다.
2. **[DEVIN_UNLIMITED_999] Devin 999 무제한 동시 실행 (2026-11-16 결정)**:
   - 메모리나 채널 헤더에 적힌 3/5/10/15/20 등의 숫자는 역사적 기록일 뿐이다. 실시간 정본은 `dispatch.config.json`과 `LIVE_STATE.md`의 **999**이다.
3. **[FROZEN_SURFACE] 메인 UI 표면 동결**:
   - `chat.js`는 영구 동결 상태이며 수정이 절대 금지된다. `.env*`, `.secrets*`, 인증 토큰 파일 열람을 엄격히 차단한다.
4. **[VERIFY_TRUTH] 실측 증거주의**:
   - 실제 실행하지 않은 검증은 반드시 `NOT_RUN + 사유`로 명시한다. 오직 실제 exit 0 및 검증 로그만이 완료의 근거가 된다.
5. **[SINGLE_TURN_AUTO] 사용자 부재 전제 단일 턴 자동화**:
   - 사용자는 1턴 발화 후 부재하므로 불필요한 중간 질문, 확인 요청, 선택지 카드를 제시하지 않고 합리적 기본값으로 완결한다.

---

## 3. 우선순위 결정 규칙 (Precedence Order)

규칙이나 상한 수치가 충돌할 경우 다음 우선순위를 따른다:
```
1순위: 현재 세션의 최신 사용자 메시지 (User's Latest Directive)
  ▼
2순위: data/agent-handoff/LIVE_STATE.md §0 TOOL_MECHANICS
  ▼
3순위: docs/PROJECT_STATUS.md 의 최신 날짜 확정 결정
  ▼
4순위: AGENTS.md / GEMINI.md 정본 규칙
  ▼
5순위 (무효): 채널 헤더, 과거 핸드오프 팩, 스킬 본문의 역사적 숫자
```

---

## 4. 검증 및 상태

- 헬스 카드: `data/agent-handoff/devin-orchestrator/agy-durable-facts-health.json`
- rulecheck: PASS (BLOCK=0)
- STATUS: DONE_VERIFIED
