---
id: e5725a8506
task_type: java-source-fix
tool: devin
tool_detail: codepoint 기반 기검증 패턴 처음 적용 (devin/codex-sol-ultra)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [emoji, java, regex, unicode]
source_session: [20261110-1438/devin-20]
---

# 이모지 등 유니코드 surrogate pair/ZWJ 시퀀스 제거 필터를 구현할 때

- 도구 후보: **devin** (codepoint 기반 기검증 패턴 처음 적용 (devin/codex-sol-ultra))
- 이유: char-range 정규식은 UTF-16 단위라 family·ZWJ 시퀀스 잔여로 3/15 테스트 실패; 실패 후 Temp 프로브에 남은 시간 소모
- 피할 것: ad-hoc char-class 정규식 + Temp 스크래치 실험
- 근거를 보고한 분석: 20261110-1438/devin-20 (devin/TIMEOUT_STOP_UNCONFIRMED)
- 증거: stdout.txt: emoji_areRemovedIncludingSurrogatePairs/zwjSequence_removedFully/emptyOrAllFiltered_returnsDefault FAILED; stdout.txt: EmojiProbe.java write @9m46s
