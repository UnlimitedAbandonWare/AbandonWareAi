> **[HISTORICAL / ARCHIVE — DEPRECATE_ARCHIVE]** 2026-11-01 당시 한도 인시던트 대응 기록. 고정 cap 20/12/4 규칙은 폐기됨. 999는 2026-11-16/18 당시 기록이며 현행 정본은 `data/agent-handoff/LIVE_STATE.md`의 `maxConcurrent=20`, `hardCapAbsolute=20`, `standingTargetDevin=20` (`swe-2-1-max`) & `docs/agents-rules/DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md`.

# DEMO1-DEVIN-SCALE-20261101 (devinopt-1101, 2026-11-01 12:40 KST)
- 사용자 하드캡: 모든 Devin 런처 합산 20 (thinkboost/demoreview/assist 모두 devin_dispatch.ps1 경유 → 같은 cap). 코드 clamp 1..20.
- 증거: 12:18~12:31 KST 25~29개 run 이 "Error: Agent error: Reached free model rate limit. Upgrade to Max ... reset in N minutes (at 03:36 UTC)" 로 즉시 FAILED. 12:26 에 10개가 15초 안에 동시 시작(thundering herd).
- 변경(devin_dispatch.ps1, 'devinopt-1101'): (1) runs\*\stdout.txt 최근 60분 스캔 → 리셋시각+90s 까지 신규 dispatch 중단(reason=ratelimit_cooldown, 상태파일 devin-dispatch\ratelimit-cooldown.json) (2) 한도 히트 후 60분간 cap 12 (3) 5분 tick 당 최대 4개 시작, 시작 간 20s+jitter.
- 설정: dispatch.config.json maxStartsPerTick/startStaggerSec/capAfterRateLimit/rateLimitLookbackMin/rateLimitPadSec. 2026-12-01 과금 시작 → maxConcurrent 를 예산값으로.
- 한도로 죽은 brief 는 해시 dedupe 때문에 자동 재실행 안 됨(429 재시도 금지 규칙). 재실행은 사용자/dot 결정.
- 되돌리기: devin_dispatch.ps1.bak-devinopt-* / dispatch.config.json.bak-devinopt-* 복사.

## 에이전트별 공정 배분 (devinopt-fair, 2026-11-01 12:48 KST, 사용자 pt2u)
- brief 첫 15줄에 `요청자: <봇이름>` (또는 `owner:` / `agent:` / `requester:`) 한 줄을 넣는다. 공백 없는 영문 소문자 권장 (예: `요청자: abara`, `요청자: toolopt`, `요청자: dot`).
- 없으면 파일명 태그 `PASTE_DEVIN_<tag>-...` 의 tag(예: assist, skillopt, thinkboost, demoreview, searchlane)가 owner, 그것도 없으면 unknown.
- 실행 중 0개인 owner 가 먼저(라운드로빈). owner 당 1슬롯은 예약(perOwnerGuaranteed=1): 2번째부터는 대기 중인 다른 owner 수만큼 슬롯을 남겨둔 뒤에만 시작. owner 당 최대 perOwnerMax=4. 전체 20 / 레이트리밋 후 축소 cap 안에서만.
- live owner 집계 = devin-dispatch\locks\<hash12>.json. 드라이런: devin_dispatch.ps1 -Watch -DryRun 의 ownerPlan.

## 레이트리밋 실패 brief 재시도 (devinopt-rq1, 2026-11-01 12:51 KST, 사용자 결정 12:49 KST)
- 레이트리밋으로 실패한 brief 는 자동 재시도 정확히 1회(rateLimitRequeueMax=1, 기존 loopopt-261101-rl 은 3회). 2번째 레이트리밋 실패 = giveup.
- requeueOnlyAfterCooldown=true: ratelimit-cooldown.json active 또는 loopopt pause 중에는 재시도 brief 를 후보에서 뺌. 쿨다운 끝난 뒤에만, 스태거·owner 공정배분·cap 그대로 적용.
- 카운트 = rl-requeue.json counts(레이트리밋 실패 횟수). 12:44~12:45 재시작된 nova-wake-aliases/assist-launcher-fix/assist-silentcatch-next10/assist-live-smoke 는 counts=1 이고 pending 에서 빠짐 → 재시도 소진, 다시 실패하면 giveup.
