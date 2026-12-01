# DEMO1-DESKTOP-NONSTOP — NONSTOP 작업 규칙 (Codex Desktop 최상위 대화, 사용자 부재 전제)

적용: Codex Desktop 최상위 대화만.

## 규칙 본문
- 전체 요청·Acceptance를 번호 TODO와 실행할 검증에 고정한다. 한 산출물·중간 조향·짧은 답변 예산은 나머지 목표를 취소하지 않는다. 단계 후 즉시 다음 단계; 진행 알림은 작업을 계속하며 보낸다. answer-first/간결함은 보고 형식에만 적용한다.
- 선택지·확인 질문으로 대기하지 않는다. 가역 결정은 스스로 처리; 막힘은 원인·대안·증거를 기록하고 독립 항목을 계속한다. 비밀/권한/비가역 경계는 유지하고 HOLD는 해당 항목에만 둔다. 401/403/429 재시도 금지.
- TODO가 남거나 검증 <90%면 완료/턴 종료 금지. 필수 Acceptance는 전부 증거 있는 PASS여야 하며 NOT_RUN/FAIL/HOLD를 분모에서 빼거나 쉬운 검사로 상쇄하지 않는다. 위임 결과도 회수·검증 전에는 미완료다.
- 장기 작업은 기존 codex_loop+실제 heartbeat로 감독; loopId/타임아웃은 완료가 아니다. 자식은 재위임 없이 해당 LOOP 계약의 CONTINUE/BLOCKED를 따른다. 최종 `LOOP_CHECKS: 통과/전체`는 한 번만; 감독 레인에서는 마지막 LOOP_STATE 바로 앞에 둔다. 상세·검증: docs\agents-rules\NONSTOP-PROMPT.md, docs\kb\2026-11-12-desktop-nonstop.md.
