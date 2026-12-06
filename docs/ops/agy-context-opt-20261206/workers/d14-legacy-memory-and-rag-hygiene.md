# d14 legacy memory / RAG hygiene 감사 (2026-12-06)

`외부 호출 0, Gradle 0, 서버 재시작 0, 제품 소스 diff 0, ~/.gemini diff 0`

## 요약 (3줄)

1. **ACTIVE_SAFE는 1개뿐**이다: `configs/orchestration-legacy-registry.json`은 캠페인 base commit과 같은 날짜의 현재 분류표라서 3시간 Antigravity 세션의 레거시 부활을 막는 조회용 자산이다.
2. **STALE_POLLUTION_RISK는 4개**다: Grok memory bridge는 always-on 규칙으로 11월 기억을 직접 주입하고, memsync digest는 전송 계층은 건강하지만 오래된 GOAL/DECISION/ASK를 “현재”처럼 보여주며, UAW cache는 TTL을 우회해 읽히고, tool-learning RAG는 정본 corpus가 사라져 fail-closed 상태다.
3. 가장 급한 위생 조치는 **always-on Grok memory rule의 신선도 게이트/격리**다. 이 파일만이 다섯 대상 중 현재 세션 컨텍스트에 자동으로 들어가는 직접 오염 경로다.

## 기준선 재사용 경계

- 전체 brain/세션 corpus는 다시 스캔하지 않고 캠페인 검증값을 재사용했다: `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:12-24`.
- 장시간 오염 감축과 남은 NOT_RUN 경계는 캠페인 최종 보고의 측정표를 따른다: `docs/ops/agy-context-opt-20261206/REPORT.md:83-95`.
- AGY5 기준선에서는 hook spam cap, `vsr.resolve` 복구, stale reap 조회 수정, 스킬 정합화가 이미 반영됐고 fair-share 카나리 등은 미완료로 남아 있다: `docs/ops/agy5-parallel-20261206/REPORT.md:182-194`.
- hook 반복 비용은 d10, 스킬 overlap/사용량은 d11을 재사용했다: `docs/ops/agy5-parallel-20261206/workers/d10-hook-overhead-multi-session.md:21-29`, `docs/ops/agy5-parallel-20261206/workers/d11-skill-overlap-orchestration.md:22-31`.
- 분류 기준: **ACTIVE_SAFE**는 3시간 세션에서 활성 사용 가능할 만큼 신선하고 bounded라는 뜻이다. 단순히 현재 주입이 없다고 safe로 보지 않았다.

## 컴포넌트 위생 매트릭스

| 컴포넌트 | 판정 | 위험 | 핵심 근거 | 3시간 세션 영향 |
|---|---|---|---|---|
| `configs/orchestration-legacy-registry.json` | **ACTIVE_SAFE** | 낮음 | 스키마·`updatedAtUtc=2026-12-06T02:45Z`·baseCommit이 캠페인 base와 일치: `configs/orchestration-legacy-registry.json:2-4`. canonical/compat/deprecated/disabled가 분리돼 있다: `:48-119`, `:140-173`, `:212-215`. Antigravity 역할 절이 이 파일을 정본으로 가리킨다: `GEMINI.md:80-83`. | 242줄 lookup table이므로 반복 누적형 메모리가 아니다. deprecated orchestrator 부활을 막는 positive guard다. 다만 실행 enforcement는 아니므로 baseCommit이 달라지면 재검증해야 한다. |
| `scripts/memsync.py` | **STALE_POLLUTION_RISK** | 중간 | transport는 견고하다: atomic write `scripts/memsync.py:124-158`, OS lock `:240-314`, redaction `:380-402`, digest 8KiB cap `:1023-1043`, fresh heartbeat `data/agent-handoff/shared-memory/heartbeat.json:2-19`. 그러나 GOAL/DECISION/OPEN 선택은 마지막 N개 historical entry를 expiry/tombstone 없이 고른다: `scripts/memsync.py:997-1001`, digest에 포함된다: `:1046-1083`. 실제 digest는 10~11월 항목을 “현재 목표/결정/열린 질문” 아래 보여준다: `data/agent-handoff/MEMORY_FOR_DOT.md:32-58`; 최신 API_FAIL조차 11-11이다: `:6-8`. | canonical agy 경로는 `status`만 권장하고(`scripts/agent_tool_find.py:143-147`), cockpit은 `--skip-memsync`를 쓴다(`scripts/agy_fleet_mcp.py:270-277`). 그래서 직접 hook flood는 아니지만, 장시간 세션이나 subagent가 `MEMORY_FOR_*`를 읽으면 구 결정·구 차단·구 API 실패를 현재 사실로 오인할 수 있다. |
| `scripts/grok_to_agy_memory_bridge.py` | **STALE_POLLUTION_RISK** | 높음 | bridge는 index/doc/rule 3종을 생성한다: `scripts/grok_to_agy_memory_bridge.py:4-9`; 생성 rule은 `trigger: always_on`이다: `:427-437`. live rule은 2026-11-27 동기화 상태다: `.agents/rules/grokbot-session-memory.md:1-8`, 내부 topic/session도 10~11월 정적 자료다: `:15-31`. index도 2026-11-27, 114 sessions/11 topics다: `docs/GROKBOT_MEMORY_INDEX.md:1-8`, `data/agent-handoff/grokbot/sessions_index.json:1-8`. 선행 검증은 114개 세션이 현재 base 대비 332~882커밋 뒤처이고 prompt excerpt가 비어 있었다고 확인했다: `docs/ops/exp-absorb-uaw-20261206/sol/sol-02-report.md:13`. | 다섯 대상 중 가장 직접적인 stale-context 주입이다. recall-only 경고가 있어도 always-on project rule이라 세션 시작 컨텍스트에 들어가며, 3시간 세션에서는 오래된 ownership/status가 반복 재사용될 수 있다. |
| `data/agent-handoff/uaw_skill_cache.json` | **STALE_POLLUTION_RISK** | 중간 | cache는 2026-12-04 생성, `observedSessions=60`, `totalUses=38009`다: `data/agent-handoff/uaw_skill_cache.json:1`. TTL은 300초다: `scripts/uaw_dynamic_skill_bridge.py:14`, `:54`, freshness 계산은 `:367-371`. canonical rank path는 stale면 refresh한다: `:464-476`. 그러나 auto-trigger는 freshness 검사 없이 직접 읽는다: `scripts/awx_auto_trigger_engine.py:207-221`, `circuitOpen`이면 demote하고 `:464-470`, hook hint에 `(warn:cb)`를 넣는다: `:555-556`. 감사 시점 비교 명령은 exit 0, cache age 약 45.7시간, live skill 107개 중 32개가 cache에 없었다. | 현재 cache에는 circuitOpen이 0개라 직접 오판은 아직 작지만, freshness contract가 우회돼 있다. 미래의 stale circuitOpen은 좋은 스킬을 몇 시간 동안 잘못 강등할 수 있고, 신규 스킬은 warm-cache 판단에서 빠진다. |
| `docs/tool-learning-rag/lessons.json` | **STALE_POLLUTION_RISK** | 낮음~중간 | 파일과 디렉터리가 없다: `Test-Path ... -> exit 0 (both MISSING)`, `find_file_by_name **/lessons.json -> no files found`. 그러나 corpus는 committable 정본으로 설계돼 있다: `scripts/tool_learning_rag.py:12-17`, aggregate가 `lessons.json`을 쓴다: `:651-660`. query는 chunks가 없으면 `no chunks`를 반환한다: `:857-874`; 실제 `python -B scripts/tool_learning_rag.py query "legacy memory hygiene" -k 1 -> exit 1`, stdout `no chunks`. auto-trigger는 이 파일을 찾고 missing/empty면 None이다: `scripts/awx_auto_trigger_engine.py:224-235`. workspace의 마지막 성장 상태는 2026-11-10이다: `data/tool-learning-rag/state.json:34-38`. 선행 d19도 정본 docs corpus 부재와 30개 result 기반 재구성을 확인했다: `docs/ops/synergy-amp-20261206/workers/d19-before-after-perf-bench.md:16`, production lookup 부재는 `:40`. | 지금은 fail-closed라서 stale lesson 자체는 주입되지 않는다. 위험은 반복 `no chunks` 탐색 noise와, 신선도 표시 없이 11월 workspace를 재수화할 경우 month-old tool lesson이 장시간 라우팅 힌트로 들어오는 것이다. 따라서 활성 사용 가능한 safe 자산으로 볼 수 없다. |

## 우선순위 해석

1. **P0 — Grok memory always-on rule 격리**: `.agents/rules/grokbot-session-memory.md`는 항상 로드된다. 최소한 generatedAt/baseCommit/stale-unless-reverified가 보이는 1KB freshness card로 줄이거나 always-on을 끄고 on-demand search로 내려야 한다.
2. **P1 — memsync digest semantic expiry**: journal/lock/redaction/heartbeat는 유지하되, 일반 GOAL/DECISION/ASK는 promotion처럼 expiry/superseded/tombstone이 없으면 “current” 섹션에 올리지 않아야 한다. Antigravity는 계속 `status`/`--skip-memsync`만 쓰는 것이 안전하다.
3. **P1 — UAW direct consumer TTL 강제**: `_load_uaw_skill_boost`는 canonical bridge와 같은 `generatedEpoch` TTL 검사를 하거나 expired면 `skill_health=unknown_stale`로 neutralize해야 한다.
4. **P2 — tool-learning RAG 복구 또는 명시적 retire**: 지금은 fail-closed이므로 남겨도 직접 오염은 없지만, 반복 조회를 막고 재생성 시 `generatedAt/baseCommit/evidenceAge`를 요구해야 한다.
5. **유지 — orchestration legacy registry**: 현재 분류표는 active safe다. 단 매번 전체를 prompt에 넣지 말고 필요한 row만 조회한다.

## Acceptance mapping

| Acceptance | 결과 | 근거 |
|---|---|---|
| `var/agy-context-opt-20261206/d14-legacy-memory-and-rag-hygiene/summary.json with component hygiene matrix` | PASS | `var/agy-context-opt-20261206/d14-legacy-memory-and-rag-hygiene/summary.json:1-137`; `python -B -m json.tool ... -> exit 0` |
| `docs/ops/agy-context-opt-20261206/workers/d14-legacy-memory-and-rag-hygiene.md Korean report` | PASS | 본 파일 |

## NOT_RUN / 한계

- Gradle, server restart, live 18180 probe: NOT_RUN(분석 전용 브리프, 소스 변경 없음).
- paid/live external API: NOT_RUN(브리프 금지).
- `memsync.py tick/status` 실행: NOT_RUN(status도 읽기 중심이지만 tick/heartbeat/materialized 파일 갱신 가능성이 있어 strict write boundary 밖으로 나갈 수 있음). 대신 heartbeat와 코드를 읽기 전용으로 대조했다.
- `grok_to_agy_memory_bridge.py sync`: NOT_RUN(docs/.agents/data 출력을 다시 쓰기 때문).
- 전체 brain/640 session rescan: NOT_RUN(CAMPAIGN 기준선 재사용 지시).
