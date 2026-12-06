[CODEX GPT-6.2-SOL SUCCESS] Session: C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261206-153224-exec-5ebzwgqn

--- Output ---
25개 에이전트를 지휘할 때 부모 컨텍스트의 주요 비용은 에이전트 수보다 **같은 상태의 반복 주입**이다. 일반 상태 응답 1,733B를 12–15초마다 넣으면 2–3시간에 **831,840–1,559,700B**가 쌓인다.  
`decision_since`는 현재 소스에서 `agy`와 `codex`를 모두 지원한다. 다만 변경 시 전체 판단 스냅샷을 반환하며, 합성 HOLD 25개에서 **1,491B**였다. 두 소유자에 동일한 `sinceSeq` 전이 스트림과 **1,199B** 상한을 적용한다.  
부모의 완료 기록은 **`SOL5_ACCEPTED`** 영수증으로만 갱신한다. 5 SOL + 20 Devin은 캠페인 전체 상한으로 두고, 이전 웨이브의 **독립 수락 항목 수 / 부모에 주입된 바이트**로 확장을 결정한다.

### 증폭 경로와 규모

| 경로 | 정량 근거 |
|---|---|
| 폴링 | 보고서의 **서버 보충 주기** 12–15초를 부모가 그대로 따르면 **480–900회**, 60–120초 백오프에서도 **60–180회**다. 캠페인 매니페스트와 고정된 합성 감독 상태로 현재 함수를 실행한 결과는 일반 **1,733B**, 무커서 `commander` **547B**, 커서 변경 **369B**, 무변경 **76B**였다. 무변경 응답도 매번 모델에 넣으면 **36,480–68,400B**다. 실제 25인 세션의 토큰 총량은 관측되지 않았다. 별도 실측 코퍼스에서 반복 도구 호출률은 세션 초반 **5.0% → 후반 10.8%**였다. [REPORT.md:94](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy5-parallel-20261206/REPORT.md:94) · [agy_fleet_mcp.py:423](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py:423) · [devin_fleet_supervisor_helper.py:427](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:427) · [CAMPAIGN.md:17](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-context-opt-20261206/CAMPAIGN.md:17) |
| 상세 결과 | Devin 20건을 건별 기본 예산으로 수거하면 **48,000B**, 배치는 **12,000B** 예산이다. 이전 캠페인에 남은 Devin 보고서 14개와 SOL 최종본 5개의 파일 크기 합은 **186,531B**였다. 원문을 한 번씩 붙일 때의 분량이며, 실제 부모 주입량은 별도다. [agy_fleet_mcp.py:577](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py:577) · [agy_fleet_mcp.py:699](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py:699) · [REPORT.md:4](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy5-parallel-20261206/REPORT.md:4) |
| 미복구 실패·중복·허위 완료 | `unrepairedFailures`는 복구 전까지 유지되며 준비 상태를 막는다. 무커서 응답은 이 카운트를 반복하고, 커서 응답도 다른 항목이 바뀔 때 기존 `attention`을 재전송한다. 7일간 1,417개 계획 작업 중 **602개(42.48%)**가 웨이브 계보를 제외한 교차 플릿 정확 중복 신호에 걸렸다. 이는 전체 작업의 중복 노출 지표다. 미검증 `DONE`은 이미 `VERIFY_UNCONFIRMED_DONE`으로 분류된다. 합성 입력에서는 파일 두 개 중 해시 한 개만 일치하고 앵커가 실패해도 패킷이 `verified`를 반환했다. [devin_fleet_supervisor_helper.py:189](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:189) · [devin_fleet_supervisor_helper.py:458](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:458) · [d07-cross-session-dedupe.md:56](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy5-parallel-20261206/workers/d07-cross-session-dedupe.md:56) · [devin_fleet_rebalancer.py:664](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_rebalancer.py:664) · [devin_sol_evidence_packet.py:188](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_sol_evidence_packet.py:188) |

### Delta-Cursor & Claim-Quarantine Gatekeeper

- **이벤트와 커서.** 기존 감독자 또는 매니페스트 소유자가 작업 상태, 실패 발생·복구, 증거 등급, 다음 조치가 바뀔 때만 단조 증가 `seq`를 기록한다. `agy_fleet_mcp.py`는 `commander:<manifest>`에서 두 소유자에 동일한 읽기 전용 투영을 제공한다. `sinceSeq`와 `decision_since`는 `(manifestId, ownerGeneration, instructionEpoch, seq)`에 바인딩하고, 응답에는 실제 전달한 마지막 `nextSeq`와 `hasMore`를 넣는다. ACK 후 커서를 저장하고 재전송은 `seq`로 중복 제거한다. 범위를 벗어난 커서는 `RESET_REQUIRED`와 상한 내 체크포인트 참조를 반환한다. MCP 세대와 스키마도 확인해 캠페인에서 보고된 구버전 프로세스 응답을 차단한다. [agy_fleet_mcp.py:85](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py:85) · [agy_fleet_mcp.py:490](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py:490) · [devin_fleet_supervisor_helper.py:432](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:432) · [CAMPAIGN.md:23](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-context-opt-20261206/CAMPAIGN.md:23)
- **부모 주입 예산.** 제안 대상 `agy_context_sentinel.py`는 플릿당 구독 하나를 유지하고 무변경 응답을 모델에 넣지 않는다. 부모 펄스는 **60초당 최대 1회**, 최종 모델 가시 UTF-8 표현은 **1,199B 이하**, 시간당 **24,000B 이하**로 제한한다. 2–3시간 예산은 **48–72KB**다. 초과분은 순서대로 보관하고, P0는 첫 전달 가능한 펄스의 헤더에 표시한다. `unrepairedFailures`는 발생·복구 전이와 현재 미해결 개수만 전달한다. 상세 로그·보고서는 담당 SOL이 정확한 영수증 ID로 조회한다. 재개 시 사용자 지시와 범위를 `instructionEpoch`에 고정하고, 취소·무효화된 영수증은 tombstone으로 반영한다. [agy_fleet_mcp.py:165](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py:165) · [CAMPAIGN.md:24](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-context-opt-20261206/CAMPAIGN.md:24)
- **증거 승격.** `OBSERVED_RETURN`은 정확한 `runId`의 반환 관측이다. 부모에는 개수·사유 코드만 전달한다. `SHA256_VERIFIED`는 해당 실행의 정규 `result.json`과 **범위 전체**의 현재 참조 파일 또는 편집 후 해시를 독립 대조한 상태다. `SOL5_ACCEPTED`는 작성에 참여하지 않은 검증자가 동일 지시 세대·계약·해시 묶음에 대해 모든 필수 검사를 PASS로 확인한 상태다. 런타임 검사가 필수면 해당 빌드·요청 영수증도 필요하다. 누락·충돌·부분 실패는 격리하고, 복구는 원 실패에 연결된 동일 계약의 독립 수락으로 닫는다. 격리 수락과 운영 수락 범위는 영수증에 명시한다. [devin_fleet_progress.py:1173](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_progress.py:1173) · [devin_sol_evidence_packet.py:188](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_sol_evidence_packet.py:188) · [sol-05-v2-round7-verdict.md:4](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy5-parallel-20261206/sol/sol-05-v2-round7-verdict.md:4)

### Dynamic Command Intensity

배정 전에 `DIRECT_REUSE`를 조회한다. 읽기 전용 작업의 목표·문맥·수락 조건·허용 경로와 현재 참조 파일 및 정규 결과 해시가 모두 일치하면 기존 영수증을 참조한다. 동일 계약이 진행 중이면 기존 `runId`에 합류한다. 의미 유사도는 참고에만 쓴다. [REPORT.md:74](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy5-parallel-20261206/REPORT.md:74) · [trace_reuse_index.py:387](/C:/AbandonWare/demo-1/demo-1/src/scripts/orch/trace_reuse_index.py:387)

| 모드 | 배정 기준 |
|---|---|
| `direct-local` | **≤2파일**, 단일 원인·소유자, 재현과 수락 검사가 명확하고 현재 세션에서 실행 가능. |
| Codex Sub-Dealer | **≤2파일**, 단일 원인, 교정 권한이나 독립 재검토가 필요. 목표·앵커·기준 해시·실패 검사·수락 조건을 **1,599B 이하**로 전달하고 기존 작업 ID로 회수. |
| `slim wave` | **3–6파일** 또는 국소 작업 조건을 벗어난 작업의 첫 웨이브. SOL 설계 1 + 독립 검증 1, 실제로 실행 가능하고 쓰기 범위가 겹치지 않는 Devin **3–6건**. |
| `full 5+20 multi-wave` | **3개 이상 도메인**, 재사용 제거 후 **7개 이상** 비겹침 `runnable` 작업, 전용 독립 검증 슬롯, 실시간 공급자·리스 여유를 모두 충족. 첫 slim 웨이브에서 독립 수락이 발생하고 P0 미해결·미전달 델타가 없을 때 확장한다. 다음 웨이브의 **고유 필수 검사 신규 수락 수 / 부모 주입 바이트**가 직전 slim보다 낮으면 slim으로 축소한다. 실행 좌석은 건별 재검증하고 `prefetch=0`을 적용한다. `401/403/429`는 재배정 신호로 사용하지 않는다. |

라우팅의 파일 범위와 역할 분담은 기존 보고서를 따랐다. **3도메인·7작업, 60초, 24KB/h**는 이 설계의 제안값이다. 검증은 소스 대조와 로컬 읽기 전용 재현까지 수행했다. 실제 25인 세션의 응답 크기와 수락 효율은 `not_observed`다. [REPORT.md:61](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy5-parallel-20261206/REPORT.md:61) · [REPORT.md:89](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy5-parallel-20261206/REPORT.md:89) · [agy_continuous_engine.py:1135](/C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py:1135) · [devin_fleet_rebalancer.py:598](/C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_rebalancer.py:598)

LOOP_CHECKS: 5/5
