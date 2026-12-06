**SOL 3 V2 결론. 세션 간 재분석을 줄이는 최소 변경은 검증된 읽기 전용 결과를 `scope + preimage`로 찾아 기존 `existing_run_id`에 연결하는 것입니다.** d07의 43.61%는 1,417개 task 중 목표 또는 경로가 겹친 618개의 비율입니다. 실제로 생략할 수 있는 작업량은 `NOT_RUN`입니다. d04가 확인한 공백은 정확한 run ID를 모를 때의 완료 결과 검색입니다. (`d07-cross-session-dedupe.md:4–11,53–60`, `d04-handoff-result-transfer.md:14–19,25–35`, `devin_fleet_progress.py:496–501`)

### 1. 실행 흔적 6분류

| 분류 | 적용 대상·버전 | 성공·실패 조건과 재검증 계기 |
|---|---|---|
| **직접 재사용** | **5~10월** `cat-file --batch` 단일 리더. **11~12월** exact-ID 결과 회수와 검증 영수증. | 과거 배치 리더는 현재 구현과 결과 동등성 검사가 남아 있습니다. 결과 회수는 ID·검사 목록·PASS 증거가 모두 일치할 때 통과합니다. 입력 또는 검증기 변경 시 재검증합니다. (`session_trace_corpus.json:173–186,188–201`, `git_publish_review.py:91–101`, `test_git_publish_review.py:276–285`, `devin_fleet_progress.py:776–806`) |
| **조건부 재사용** | **11~12월** AGY wave, Codex 변경 흡수, SOL 검증 결과. d11의 source→offload→swe21 및 lease→충돌 처리 연결. | 현재 HEAD·범위 해시·독립 검증 영수증이 일치하면 해당 검사만 계승합니다. 범위·소유권·postimage 변경 시 다시 확인합니다. 구현과 수락 역할은 각 영수증에 유지합니다. (`agy_continuous_engine.py:733–769,1003–1108`, `d11-skill-overlap-orchestration.md:45–51`) |
| **응용 가능** | **5~10월** 배치 읽기 패턴 → **11~12월** MCP 배치·eye 커서·공용 스냅샷. | 12세션 표본에는 yield가 0회여도 pulse가 55회인 사례가 있습니다. 결정 시점의 delta 조회로 바꾸고, stale·강제 갱신은 별도 확인합니다. d09·d12 경로를 재검증하고 d13의 lock 안 조회 반복과 함께 봅니다. (`session_trace_corpus.json:2,60–72`, `agy_fleet_mcp.py:489–524,699–742`, `snapshot_bus.py:307–355`, `d09-mcp-tool-surface-latency.md:37–58`, `d12-agent-eye-concurrency.md:50–69`, `d13-coordinator-claim-contention.md:57–64`) |
| **재검증 필요** | **12월** 훅·MCP 스키마·fair-share. | d10 한 transcript에서 yield 183회, 별도 corpus 항목에서 218회가 기록됐습니다. 훅은 같은 판단의 반복을 재생 검사하고, MCP는 초기화 후 노출 인자를 대조합니다. SOL-5 1~3차 REJECT를 반영해 fair-share는 기본 OFF로 둡니다. 예약·동명 wave·stale·처리량을 재검증한 뒤 활성화를 판정합니다. (`d10-hook-overhead-multi-session.md:40–48`, `session_trace_corpus.json:18–43`, `agy_fleet_mcp.py:324–339`, `REPORT.md:148–159`, `devin_fleet_supervisor_helper.py:1040–1043`, `ext_verified_excerpts.json:4,7–8`) |
| **폐기 후보** | 과거 4-worker launcher의 신규 진입, **11~12월** 저장소 의존 작업의 `mcp_cli` 폴백. | d14의 `fallback_exited` 57건 중 52건이 `mcp_cli`였습니다. 저장소·도구 능력이 필요한 작업은 발사 전에 걸러 기존 대기를 유지합니다. 실제 권한과 독립 수락 영수증을 갖춘 경우에만 재평가합니다. (`orchestration-legacy-registry.json:140–155`, `d14-preimage-conflict-root-cause.md:30–33,54–57`, `provider_fallback.py:112–140,1099`) |
| **미확인** | **11~12월** 전체 클라이언트의 스킬 호출, 5세션 상시 확대 효과. | d11의 Codex 구조화 스킬 호출은 `NOT_RUN`입니다. d17의 5+는 관측 fleet 구간입니다. 같은 작업·검수 계약에서 시작, 수락, 대기 시간을 분리한 짝 비교로 재검증합니다. (`d11-skill-overlap-orchestration.md:53–56`, `d17-session-scaling-metrics.md:3–7`, `REPORT.md:89–99`) |

### 2. 새 DB 없는 최소 패치

1. **수락 결과만 색인.** `collect()`가 원본 run을 `PASS`로 저장한 뒤, 잠금으로 직렬화한 append-only JSONL에 중복 없이 기록합니다. 키는 `repo + baseCommit + 정규화 분석 경로별 SHA-256 + 목표/입력 해시 + acceptance 해시`, 값은 원본 run ID와 결과·검증 영수증 해시입니다. 읽기 전용은 `allowed_paths`가 비워지고 `registration_binding()`도 편집만 해시하므로, 분석 경로와 실제 읽은 소스 버전을 별도로 증명할 수 있는 작업부터 색인합니다. (`devin_fleet_progress.py:623–636,976–1004`, `devin_offload_cli.py:112–129`, `d04-handoff-result-transfer.md:52–67`)
2. **신규 계획을 고정하기 전에 조회.** 현재 범위 해시와 권한을 재확인하고, 유일한 정확 일치와 유효한 원본 영수증이 있으면 의존성 없는 읽기 전용 task에 `existing_run_id`를 설정합니다. 기존 `collect()`가 수락을 재판정합니다. 드리프트·손상·모호한 결과는 시드 없이 정상 경로로 보내고, 기존 활성 작업과 접근 차단은 각각의 소유권·차단 상태를 유지합니다. 등록된 plan hash는 보존합니다. (`devin_fleet_progress.py:496–501,776–806,1377–1417,1716–1719`, `d07-cross-session-dedupe.md:69–74`)
3. **후보 안내와 수락 근거를 분리.** `commander_state.py`의 활성 `taskKey`와 scope·acceptance 컬럼은 충돌 확인과 후보 좁히기에 씁니다. `intent.py`→`know.py`의 topic·sha12는 관련 자료를 제안하는 데 씁니다. Codex/SOL 산출물은 자체 검증 영수증을 유지하고 Devin run ID 시드는 실제 Devin 결과에만 사용합니다. 정확 일치·해시 불일치·다중 hit·동시 append 검증은 `NOT_RUN`입니다. (`commander_state.py:701–715,825–875`, `intent.py:428–458`, `know.py:25–44`, `devin_fleet_progress.py:496–501,915–920`)

### 3. 훅·스킬 최소 변경

- **반복 yield 차단과 역할 정본.** `forced`와 기본 yield를 동일한 발화 가드에 연결합니다. 세션·턴·manifest 소유자/범위 리비전·사유 조합마다 한 번 발화하고, 새 사유나 소유권 변경 시 다시 알립니다. 호출 번호별 단기 dedupe는 그대로 사용합니다. 기존 manifest 소유자를 우선하고, 신규는 명시된 지휘/인계 모드를 따릅니다. 자유문 판정은 안내에만 씁니다. (`agy_fleet_hook.py:134–165,238–300`, `task_completion_gate.py:238–265`, `devin_fleet_progress.py:1673–1691`)
- **AUTO_TRIGGER 복구.** `resolve_ask` 호출을 `vsr.resolve(vsr.load_index(root, vsr.DEFAULT_INDEX), clean, root=root)`로 교체합니다. 영문 multi-wave 입력의 의도·primary 결과와 누락 인덱스의 안전한 처리에 회귀 검사를 둡니다. 기존 4xx 차단 분기를 보존합니다. (`awx_auto_trigger_engine.py:442–451`, `demo1_vibe_skill_router.py:490–495,782–802`, `agy_fleet_hook.py:250–260`, `d10-hook-overhead-multi-session.md:46–56`)
- **문서 중복 정리.** Commander에는 AGY 주도·명시적 Codex 인계·현재 Free 정책을 적습니다. symmetric의 80 헤더를 코드의 120 후보 계약에 맞추고, shared-vision §5는 정본 링크로 줄입니다. 실행 admission은 `LIVE_STATE`를 참조합니다. APF의 흐름 분리, SRE의 과부하·카나리, AWS의 지터는 shadow 비교와 읽기 폴링에 응용합니다. `refresh_strategy=bool(ok)`가 있는 helper 755–762행은 패치 범위 밖입니다. (`demo1-agy-fleet-commander/SKILL.md:33–41`, `demo1-symmetric-vision/SKILL.md:3,15–19`, `demo1-shared-vision-orchestrator/SKILL.md:53–60`, `commander_state.py:42–45`, `LIVE_STATE.md:12,17–37`, `ext_verified_excerpts.json:2–6`, `devin_fleet_supervisor_helper.py:755–762`)

읽기 전용 검토입니다. 저장 집계 재계산, 패치 적용 및 효과 측정은 `NOT_RUN`입니다.

LOOP_CHECKS: 3/3


