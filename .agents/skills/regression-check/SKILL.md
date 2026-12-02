---
name: regression-check
description: >-
  Use when a demo-1 change needs a focused regression check (회귀/RED→GREEN) before reporting.
---
# regression-check (지시서 @regression-check 대상)

1. 바뀐 경계만 고른다: 수정 파일의 기존 테스트 + 새 RED 테스트 1개 이상. 전체 스위트·전역 clean 금지.
2. RED 먼저: 고치기 전 실패를 재현하고 테스트명·exit를 EVIDENCE에 남긴다(재현 불가면 `RED_NOT_REPRODUCED` + 이유).
3. GREEN: 같은 명령으로 통과 확인. Gradle은 `.\gradlew.bat test --tests <클래스> --offline`, 스크립트는 해당 `scripts\tests\test_*.py`.
4. 반례 1개: 기존 동작이 유지돼야 하는 경우(플래그 OFF 등)를 테스트로 고정 → 원복 방지는 @demo1-behavior-ratchet.
5. 해시 같은 기존 PASS는 재실행하지 않는다(successful replay skip). 기존 실패가 기준선에서도 나면 `PRE_EXISTING` 티켓.
6. 보고: `A# PASS/FAIL/NOT_RUN + 테스트명·명령·exit` 한 줄씩.
