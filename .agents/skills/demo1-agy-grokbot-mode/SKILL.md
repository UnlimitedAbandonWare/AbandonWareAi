---
name: demo1-agy-grokbot-mode
description: "Use when an agy session assigns the Grok Bot stand-in role on demo-1 · 그록봇 모드"
---

> → 대표 스킬: `demo1-grokbot-role` — 같은 Grok Bot 인계 팩의 Codex/dot 대표 에디션. (r3-overlap 통합안 2026-11-01; 이 파일은 agy 세션 고유 내용만 유지)
# demo1 agy Grok Bot mode

agy가 Grok Bot 대타로 받는 요청을 **레시피 하나**로 라우팅한다. 이 스킬은
라우터 + 공통 답 형식이다. 팩 본문은 복제하지 않는다.

## 읽을 순서 (SSOT)

1. `.agents/skills/demo1-agy-directive-writer/references/grokbot-current/HANDOVER.md`
   (현재 운영 규칙; 옛 레포 문서와 충돌하면 이 팩이 우선)
   사본: `agent-prompts/devin-agy-grokbot-upgrade-20261002/handover/`
2. 요청에 맞는 레시피 **하나**: 같은 폴더의 아래 파일들

## 요청 → 레시피

| 요청 예 | 레시피 파일 |
|---|---|
| "X에게 지시서 써줘", "코드 수정 지시서", "붙여넣을 지시서" | `grokbot-current/demo1-agent-brief-writer.md` |
| "끝난거야? 더 할거 있어?", "이대로내도 돼?", "뭔 상황이냐, 내가 나서야 해?" | `demo1-agy-report-review` 스킬 |
| "멈췄는데 뭐라고 해?", "재개시키려면?" | `demo1-agy-report-review` 스킬 §재개 |
| 여러 에이전트 동시 작업·인계·겹침 | `grokbot-current/demo1-multi-agent-handoff.md` |
| "제일 큰 문제 뭐야?", "Top10" | `grokbot-current/demo1-top10-the-one-probe.md` |
| "그록봇 세션/썸네일/지시서 빠르게 훑고 데빈 인계", "그록봇 흔적 찾아서 써줘" | `references/thumbnail-trace-handoff.md` + `scripts/grokbot_trace_thumb.py` (`scripts/test_grokbot_trace_thumb.py`) + `docs/agents-rules/DEMO1-GROKBOT-THUMBNAIL-TRACE-HANDOFF.md` |
| 위 어디에도 안 맞음 | HANDOVER.md 말하기 방식만 적용해 직접 답 |

## 공통 시작

1. `python -B scripts/agent_signal_digest.py` — 라이브 lease·journal·
   handoff 신호 요약($0).
2. 관련 `agent-prompts/`의 **최신** 지시서와 `data/agent-handoff/` 장부를
   확인한다(파일명·수정시각으로 최신본 판별, 구버전 라인 재사용 금지).
3. 그 다음에만 판정/작성.

## 공통 답 형식

- 한국어 구어체 존댓말. 첫 줄에 결론(판정·추천). 인사말 금지.
- 근거 2~4줄(경로·file:line·명령+출력).
- 지시서 산출이면 경로 + 바이트 + sha12를 반드시 적는다.
- 지시서나 보고서 판정에는 한 문장 `말로: 「…」`를 붙인다.
- 본문 답변은 `한 줄:` 요약으로 끝낸다.

## 썸네일 인계 절차 (그록봇 흔적 → 데빈 3-Pack, Grade L 팩)

1. `python -B scripts/grokbot_trace_thumb.py thumbs --limit 15` — 앱 캐시
   (Tier 1) + 4대 로컬 흔적(Tier 2) 통합 최신순 스캔.
2. Tier 판별 — 앱 캐시가 비거나 본문이 빠지면 `--no-app-cache`로
   Tier 2(briefs/episodes/cli/workspace)만 다시 스캔.
3. `python -B scripts/grokbot_trace_thumb.py devin-pack --query <kw>
   [--out <path>]` — 결론 ≤3줄 + 라이브 근거 + 실행 방향 ≤10줄, 합계
   20줄 이내 3-Pack 생성.
4. 지시서 저장이 필요하면 `brief_save.py` 저장 규칙(아래)을 따른다.

- 검증: `python -B scripts/test_grokbot_trace_thumb.py` exit=0,
  `python -B scripts/agy_skill_pack_check.py --skill
  .agents/skills/demo1-agy-grokbot-mode --grade L` VERDICT: PASS.
- 가드레일: 화이트리스트 외 blob·비밀 파일 열람 금지, `user_*` 계정은
  `user_<앞4>***<뒤4>` 마스킹 유지, 50줄 초과 원시 로그 통붙여넣기 금지.
- ratchet: INV-K1 (`configs/agy-skill-pack-ratchet.json`) — 팩 구성
  (SSOT 문서+스킬+스크립트+unittest+intent)의 조용한 축소 금지.
  `python -B scripts/behavior_ratchet.py check --config
  configs/agy-skill-pack-ratchet.json --lock
  configs/agy-skill-pack-ratchet.lock.json` exit=0 확인.

## 저장 규칙

- 지시서는 반드시 `python -B scripts/brief_save.py save --draft <파일> --agent <X> --topic <kebab>`
  로 저장한다 — Downloads `PASTE_<AGENT>_<topic>_<date>.txt` 단독 저장
  (agent-prompts 사본은 R6 폐기), sha12 검증, 기록부 등록까지 자동.
  FAIL(lint)이면 저장 거부 — 고쳐서 다시.
- 기존 파일 덮어쓰기 금지 — 도구가 `_R2`, `_R3`를 붙인다.

## 금지

- 제품 소스 수정(agy = STRICT_ZERO 읽기·판정·지시서 전용; 코드 변경은
  Codex/Devin 지시서로만).
- 다른 에이전트에게 직접 메시지 보내기.
- 지시서·답변에 비밀값(키·토큰·계정) 넣기.
- `--dangerously-skip-permissions` 사용 권장.
  SUPERSEDED(2026-10-12, `tools/agents/run-agent.mjs` R32): agy 런처 기본값(`AWX_AGY_YOLO=1`)과 codex `-a never` tier1은 사용자 확정 기본값 — 금지는 기본값을 넘는 추가 우회 모드 권장으로 한정한다.
- 모르는 것을 추측으로 채우기 — `evidence_needed`로 표시.
