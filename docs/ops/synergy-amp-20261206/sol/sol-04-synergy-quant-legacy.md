# SOL 4 — 도구 간 시너지, 중복성, 100점 계량화 및 에이전트 배합 최적화

- **slot**: `sol-04-synergy-quant-legacy` (`sol-architect`)
- **ok**: `True` | **requestedModel**: `gpt-6.2-sol` | **observedModel**: `gpt-6.2-sol`
- **threadId**: `01a246d0-c6cb-7423-917c-d2d81208cf93` | **elapsedSec**: `413.01`
- **sessionDir**: `C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261206-002656-sol-04-synergy-quant-legacy-zbtg9wwf`

---

**SOL 4 판정.** 기존 `dot_tool_pick`에 로컬 교훈 조회를 붙이고, 실행 배정과 검증은 관리 큐와 `selfimprove`에 맡기는 구성이 가장 작은 통합안입니다. 현재 완료율 향상폭과 100점 총점은 **산출 보류**입니다. 로컬 측정에는 실험군 신호 7개가 있지만 매칭된 비교 쌍은 0개이며, 판정은 `INSUFFICIENT_COVERAGE`입니다. [signals.jsonl:1](/C:/AbandonWare/demo-1/demo-1/src/var/selfimprove/signals.jsonl:1) · [measure_signals.json:5](/C:/AbandonWare/demo-1/demo-1/src/var/selfimprove/measure_signals.json:5)

Python 소스 5개는 요청한 `8d3e5bb3464ca6bf7237166754e1649aded02156`에서 읽었습니다. 로컬 브랜치 HEAD는 `34c9f5ee38e1`입니다. 레지스트리와 예약 작업 스냅샷은 지정 커밋에 없으므로 로컬 산출물로 대조했습니다. 레지스트리 자체의 기준 커밋도 `10c49d72…`로 별도입니다. 파일 변경과 예약 작업 실행은 없었습니다. [레지스트리:4](/C:/AbandonWare/demo-1/demo-1/src/configs/orchestration-legacy-registry.json:4) · [예약 작업 스냅샷:1](/C:/AbandonWare/demo-1/demo-1/src/var/session-evidence/scheduled_tasks_snapshot_20261206.json:1)

### 1. 도구 시너지와 완료율 검증

1. **YAML로 범위를 확정하고, 허용 후보 안에서만 마찰을 줄입니다.** `resolve()`는 명시 의도 우선, 금지 패밀리, 난이도 승격과 가드를 결정합니다. `dot_tool_pick`에는 UAW 재정렬과 검증된 성공 이력의 동점 처리 경로가 이미 있습니다. 이 호출부를 재사용해 신선한 캐시의 EWMA와 Boltzmann 순위로 대체 후보를 고르고, 결측이면 정적 결과를 사용합니다. 스킬 언급 비율로 배분한 마찰과 Boltzmann `p`는 순위 신호로만 씁니다. [demo1_vibe_skill_router.py:782](/C:/AbandonWare/demo-1/demo-1/src/scripts/demo1_vibe_skill_router.py:782) · [dot_tool_pick.py:3353](/C:/AbandonWare/demo-1/demo-1/src/scripts/dot_tool_pick.py:3353) · [dot_tool_pick.py:3446](/C:/AbandonWare/demo-1/demo-1/src/scripts/dot_tool_pick.py:3446) · [uaw_dynamic_skill_bridge.py:291](/C:/AbandonWare/demo-1/demo-1/src/scripts/uaw_dynamic_skill_bridge.py:291)
2. **반복 마찰이 있는 작업에만 로컬 교훈을 조회합니다.** 기본 `query`의 BM25는 API 호출 0회입니다. 기존 결과로 만든 적격 청크에서 현재 작업에 맞는 교훈 ID, 피할 행동, 재검증 항목만 짧게 전달하면 재탐색과 재시도를 줄이는 효과를 검증할 수 있습니다. 이번 체크아웃에서는 기본 청크 디렉터리가 확인되지 않았으므로 첫 연결 조건은 기존 산출물로 적격 청크를 확보하는 것입니다. 저장된 `confidence`는 휴리스틱입니다. [tool_learning_rag.py:25](/C:/AbandonWare/demo-1/demo-1/src/scripts/tool_learning_rag.py:25) · [tool_learning_rag.py:560](/C:/AbandonWare/demo-1/demo-1/src/scripts/tool_learning_rag.py:560) · [tool_learning_rag.py:857](/C:/AbandonWare/demo-1/demo-1/src/scripts/tool_learning_rag.py:857)
3. **배정 결정과 실행 소유권을 연결합니다.** `route_task()`에는 기존 상태 스냅샷과 허용 공급자 목록을 넘깁니다. 복잡한 설계·독립 검증은 SOL 6.2, 파일 범위가 겹치지 않는 반복 작업은 관리 큐에서 Free 입장을 확인한 Devin에 배정합니다. 국소 수정은 기존 Codex Sub-Dealer 브리프로 인계합니다. 이 브리프에는 파일 해시와 남은 수락 항목을 담는 1,600 UTF-8 바이트 상한이 있습니다. Devin 실행 시점에는 관리 큐가 Free·가용량·소유권을 최종 판정합니다. 라우터의 `POLICY_DEFAULT_ACTIVE`만으로 Free 입장을 확정하면 안 됩니다. 기존 호출부와 큐로 구성할 수 있어 추가 데몬이 필요 없습니다. [subagent_router.py:54](/C:/AbandonWare/demo-1/demo-1/src/scripts/subagent_router.py:54) · [subagent_router.py:281](/C:/AbandonWare/demo-1/demo-1/src/scripts/subagent_router.py:281) · [agy_continuous_engine.py:1111](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py:1111)

완료율은 **사전에 고정한 배정 대상 중 기한 내 검증 영수증이 붙은 PASS 비율**로 측정합니다. `PENDING`, `HOLD`, 미검증 종료도 분모에 남깁니다. 기존 경로와 통합 경로를 호스트·작업군·워크로드·정책·자원 상태·기대 영수증 기준으로 매칭하고, BM25와 동적 재정렬을 각각 끈 비교로 기여도를 확인합니다. 기존 `selfimprove` 승격 기준은 전체 12쌍, 층별 3쌍, 개선 방향의 부트스트랩 신뢰구간, 완료율 평균 차이 +5%p 이상, 가드 위반 0건입니다. **토큰 증가 없음**은 양쪽 사용량이 관측된 쌍에서 별도로 `실험군 평균 ≤ 제어군 평균`을 확인합니다. [selfimprove/run.py:763](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/run.py:763) · [selfimprove/measure.py:103](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/measure.py:103) · [selfimprove/measure.py:232](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/measure.py:232) · [selfimprove/measure.py:386](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/measure.py:386)

### 2. 100점 채점표

배점은 요청값이고 산식은 제안입니다. 각 항목은 `배점 × 관측 충족률`로 계산합니다. 필수 영수증·분모·대조값이 빠지면 `N/E`로 두고 총점의 분모를 재정규화하지 않습니다. 기본 수집기의 Stop 영수증 `PASS`는 수집 상태를 보여주므로, 작업 완료 항목에는 작업별 수락 영수증을 연결해야 합니다. [selfimprove/signals.py:609](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/signals.py:609) · [selfimprove/signals.py:639](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/signals.py:639)

| 배점 | 신호 | 관측 충족률 |
|---:|---|---|
| 15 | `task_outcome` | 기한 내 검증 PASS 작업 ÷ 사전 배정 대상. [verdict.py:11](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/verdict.py:11) |
| 20 | `devin_lifecycle` | 정확한 run ID의 수락 PASS ÷ 실제 시작. 401/403/429 재전송 위반이 관측되면 0점. [signals.py:350](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/signals.py:350) · [signals.py:541](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/signals.py:541) |
| 20 | `tool_skill_roi` | 같은 작업군의 실측 평균 토큰과 P95 처리시간 각각 `min(1, 제어군÷실험군)`을 구해 낮은 비율 적용. [measure.py:199](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/measure.py:199) |
| 15 | `correction_pattern` | 명시적 사용자 교정이 없었던 작업 ÷ 교정 여부가 관측된 작업. 반복 호출과 인코딩 오류는 원인 진단에 사용. [signals.py:657](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/signals.py:657) · [measure.py:204](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/measure.py:204) |
| 15 | `context_regression` | 최신 컨텍스트와 정책 일치가 확인된 작업 ÷ 검사 대상. `LIVE_STATE.md` 존재 여부만 기록된 행은 `N/E`. [signals.py:664](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/signals.py:664) |
| 10 | `handoff_synergy` | 중복 claim 없이 검증 완료된 인계 ÷ 인계 대상. 재작업 시간은 기존 회귀 가드 적용. [signals.py:671](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/signals.py:671) · [measure.py:250](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/measure.py:250) |
| 5 | `patch_effect` | 수락 검사·postimage 검증·해당 시 롤백을 통과한 패치 ÷ 검증 대상 패치. [measure.py:211](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/measure.py:211) · [selfimprove/run.py:813](/C:/AbandonWare/demo-1/demo-1/src/scripts/selfimprove/run.py:813) |

### 3. 6등급 분류와 정리 대상

| 등급 | 판정 기준과 대상 |
|---|---|
| **1. 정본 유지** | 단일 실행 소유자 또는 활성 런타임 계약. `devin_fleet_orchestrate`, `central_exec_coordinator`, 제품 `OpenAiClient`·`GeminiGateway`를 유지합니다. [레지스트리:68](/C:/AbandonWare/demo-1/demo-1/src/configs/orchestration-legacy-registry.json:68) · [OpenAiClient.java:25](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/client/OpenAiClient.java:25) · [GeminiGateway.java:38](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/learning/gemini/GeminiGateway.java:38) |
| **2. 필요 시 연결** | 기존 소유자 안에서 제한적으로 호출하고 효과를 계측할 수 있는 도구. 로컬 BM25와 캐시 기반 UAW가 해당합니다. [tool_learning_rag.py:857](/C:/AbandonWare/demo-1/demo-1/src/scripts/tool_learning_rag.py:857) · [dot_tool_pick.py:3353](/C:/AbandonWare/demo-1/demo-1/src/scripts/dot_tool_pick.py:3353) |
| **3. 호환 유지** | 호출자나 출력 계약이 남은 얇은 래퍼. `swap_hazard`·`rebalance_dynamic_bridge`·`ablation_bench`의 구현 정본은 `orch/dyn`에 둡니다. [레지스트리:98](/C:/AbandonWare/demo-1/demo-1/src/configs/orchestration-legacy-registry.json:98) |
| **4. 복구·무결성 보호** | 장애 복구 또는 독립 무결성 확인에 필요한 도구. G2·PostBoot·Telegram 복구와 수동 HashVerify를 보존합니다. [예약 작업 스냅샷:214](/C:/AbandonWare/demo-1/demo-1/src/var/session-evidence/scheduled_tasks_snapshot_20261206.json:214) · [스냅샷:628](/C:/AbandonWare/demo-1/demo-1/src/var/session-evidence/scheduled_tasks_snapshot_20261206.json:628) · [스냅샷:1292](/C:/AbandonWare/demo-1/demo-1/src/var/session-evidence/scheduled_tasks_snapshot_20261206.json:1292) |
| **5. 교체 검증 후 통합** | 동일 소유권이나 실행 목적이 겹치고 대체 경로의 동등성을 확인할 수 있는 작업. OAuth 중복 트리거, AutoChain 신규 접수, 동일 호스트의 MCP 중복 등록이 우선입니다. |
| **6. 실행 제외·보관** | 종료일·폐기 결정·대체 경로가 확인된 작업. `AgyAutoTriggerTick`, 외부 JEV 모드, 구형 `devin_4x_orchestrator`는 신규 연결에서 제외하고 필요한 오프라인 회귀 자료를 보존합니다. G2 학습 예약도 지정 커밋의 `g2-cycle`이 `EXPIRED`를 반환하는 경계에 해당합니다. [레지스트리:145](/C:/AbandonWare/demo-1/demo-1/src/configs/orchestration-legacy-registry.json:145) · [레지스트리:175](/C:/AbandonWare/demo-1/demo-1/src/configs/orchestration-legacy-registry.json:175) · [tool_learning_rag.py:1212](/C:/AbandonWare/demo-1/demo-1/src/scripts/tool_learning_rag.py:1212) |

- **OAuth 세 작업** 모두 스냅샷에서 `Ready`입니다. 설정은 `AWX-OAuthKeepalive`의 런처와 상태 영수증을 정본으로 두고, `awx-oauth-refresh-aef5b5fde3`과 `AWX_ChatGPT_OAuth_Keepalive`를 전환 후 비활성화 대상으로 지정합니다. 단일 인스턴스와 로그인·주기 트리거의 영수증을 확인한 뒤 두 레거시 트리거를 정리합니다. [oauth.json:9](/C:/AbandonWare/demo-1/demo-1/src/configs/post-boot.d/oauth.json:9) · [oauth.json:67](/C:/AbandonWare/demo-1/demo-1/src/configs/post-boot.d/oauth.json:67) · [스냅샷:585](/C:/AbandonWare/demo-1/demo-1/src/var/session-evidence/scheduled_tasks_snapshot_20261206.json:585) · [스냅샷:777](/C:/AbandonWare/demo-1/demo-1/src/var/session-evidence/scheduled_tasks_snapshot_20261206.json:777)
- **`GrokBot-Devin10-SOL3-AutoChain`**은 자체 inbox와 단계 상태를 갖고 SOL 확인까지 시작합니다. 진행 중인 run ID와 확인 결과를 회수하고, 관리 큐가 같은 수락 계약을 충족한 뒤 신규 접수만 이관합니다. **`GrokBot-HashVerify`**는 롤링 기준선을 갱신하며 스냅샷의 최근 결과는 `1`입니다. 기존 postimage 검사와 대상·기준선·보고서가 일치하는 범위만 예약 중복으로 처리합니다. [auto-chain.ps1:70](/C:/Users/nninn/grokbot-tools/agent-pool/auto-chain.ps1:70) · [hv_auto.py:182](/C:/Users/nninn/grokbot-tools/hashverify/hv_auto.py:182) · [스냅샷:1033](/C:/AbandonWare/demo-1/demo-1/src/var/session-evidence/scheduled_tasks_snapshot_20261206.json:1033) · [스냅샷:1071](/C:/AbandonWare/demo-1/demo-1/src/var/session-evidence/scheduled_tasks_snapshot_20261206.json:1071)
- **MCP**는 Codex `config.toml`과 Antigravity 플러그인에서 같은 `agy_fleet_mcp.py`를 가리킵니다. 호스트별 등록은 보존하고, 동일 호스트에서 실행 파일·전송 방식·도구 계약·실행 소유자가 겹치는 경우만 통합합니다. `devin_sub`는 관리 큐 진입점으로 유지하고, AWX HTTP의 구형 Startup 바로가기는 설정에 명시된 교체 대상으로 처리합니다. [Codex config.toml:113](/C:/Users/nninn/.codex/config.toml:113) · [Codex config.toml:133](/C:/Users/nninn/.codex/config.toml:133) · [플러그인 mcp_config.json:3](/C:/AbandonWare/demo-1/demo-1/src/.agents/plugins/demo1-agy-fleet-orchestrator/mcp_config.json:3) · [awx-mcp.json:84](/C:/AbandonWare/demo-1/demo-1/src/configs/post-boot.d/awx-mcp.json:84)

LOOP_CHECKS: 3/3