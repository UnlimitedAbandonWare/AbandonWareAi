# Antigravity Desktop 장시간 세션 컨텍스트 최적화 · 오염 방지 · 연속성 고도화 최종 보고서

`실호출(유료 API) 0, 비밀 열람 0, 제품 소스(Java/Frontend) diff 0, Gradle 0, 종료 시 lease 0`

- **캠페인 ID / 대화 ID**: `agy-ctx-opt-20261206` / `70028db7-12cb-4187-83ec-fb9d2e4465c1` (`executionOwner="agy"`)
- **기준 커밋**: `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`
- **독립 공통 검증기 영수증**: [common_verifier_receipt.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-context-opt-20261206/common_verifier_receipt.json) — `VERIFIED_PENDING_APPROVAL` (`testCount=210, skipped=2, failures=0, digestMatches=true`)
- **독립 반례·수락 검증 (`SOL-05`)**: [sol-05-independent-verifier.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-context-opt-20261206/sol/sol-05-independent-verifier.md) — `Overall Verdict: PASS` (`63/63` 통과, 잔여 결함 `0건`, 스레드 `01a24a65-5f48-71c1-89dd-60b8378f2218`)

---

## 1. 핵심 결론 요약

1. **실제 원인 규명 (431개 Antigravity 세션 · 76개 전체 CHECKPOINT · 38개 심층 전후 창 · 24개 Codex 롤아웃 실측)**: Antigravity Desktop의 장시간(2~9.5시간) 품질 저하는 단순 토큰 누적이 아니라 **(a)** 매 툴 호출마다 주입되던 훅 역할 모순(`yield to Codex` 세션당 최대 `1,196회`, 전체 바이트의 최대 `21.5%`)이 약 `517K` 토큰 시점의 네이티브 `CHECKPOINT` 산문 요약 내부로 영구 고착(`4/6` 세션)되는 **요약 내 오염 고착**, **(b)** `CHECKPOINT` 산문 요약의 `64-hex SHA-256` 보존율 `51.02%`(2차 압축 이후 `0%` 사례 확인) 및 `compact transcript`(`truncated_fields`) 중간 절단으로 `Task Overview`/`Key Findings`/`Active Context`가 `0%`(`0/38`)만 남는 **기술 근거 소실**(압축 직후 10턴 `read_file` 오류 `8.01배`, 정확 반복 읽기 `2.15배` 급증), **(c)** 백그라운드 태스크 reactive wakeup 시 호스트가 `invocationNum=0`으로 재호출하며 발생하던 초기 배너 재주입, **(d)** 장수명 `stdio` MCP(`agy_fleet_mcp.py`)의 코드 미갱신과 다중 에이전트 전수 폴링(`1.39MB/3h`)에서 비롯되었습니다.
2. **자체 설계·구현 아키텍처 (`Anchor-Delta-Tombstone` + 3계층 증거 격리 + 델타 게이트키퍼)**: 외부 불변 앵커·단조 `instructionEpoch` CAS 체인·무효화 Tombstone·SHA-256 검증 원장을 `<=2,400B`(`<=512B` 참조 폴백 포함)로 합성하는 [agy_context_sentinel.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_context_sentinel.py)와 무부작용 핫리로드 코어 [agy_fleet_mcp_core.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp_core.py)를 신규 구축하고, [agy_fleet_hook.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py), [awx_auto_trigger_engine.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/awx_auto_trigger_engine.py), [agy_fleet_mcp.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py), [devin_sol_evidence_packet.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/devin_sol_evidence_packet.py), [continuity_handoff.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/orch/dyn/continuity_handoff.py), [agy_continuous_engine.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py), [agy_desktop_session_patterns.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_desktop_session_patterns.py), [agy_websearch_hook.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_websearch_hook.py) 총 11개 파일(테스트 포함)을 고도화했습니다.
3. **실제 세션·리플레이 정량 검증 및 라이브 입증**: 12개 장시간 세션(`49`개 `CHECKPOINT`) 리플레이에서 `<SYSTEM_MESSAGE>` 훅 주입량이 `7,726,353B -> 55,304B`(`-99.28%`), 역할 모순이 `4,668회 -> 0회`(`-100%`), 웹검색 리마인더가 `721회 -> 26회`(`-96.39%`), 압축 후 `64-hex SHA-256` 보존율이 `51.02% -> 100.0%`로 개선되었으며, 25에이전트 3시간 폴링 비용은 `1,388,220B(15s) -> 7,938B`(`-99.43%`, 중복 폴링 `699회` `0B` 억제)로 감소했습니다. 특히 **약 2시간 지속된 본 지휘 세션 자체(`70028db7-12cb-4187-83ec-fb9d2e4465c1`)에서 실제 네이티브 컴팩션(`16:24:55 KST`)이 발생했고, 직후 `[AGY-REANCHOR ckpt=1]`(`350B`) 단 1회 자동 주입 및 후속 호출 `0B` 무중복 동작이 라이브로 실증**되었습니다.

---

## 2. 실제 세션 및 소스 기반 포렌식 분석

### 2.1 Antigravity 네이티브 컴팩션(`CHECKPOINT`) 및 토큰·캐시 물리 특성
- **조사 표본**: `demo-1` 관련 Antigravity Desktop 트랜스크립트 **431개**(`120분+` 64개, `180분+` 35개, 연속 고밀도 16개 평균 `175.0분` / `274.5턴`), 토큰 계측 트랜스크립트 **185개**(`76개` 실제 `CHECKPOINT`), Devin `d01` 정밀 표본 **10개 세션 / 38개 `CHECKPOINT`**([d01-agy-checkpoint-mechanics.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-context-opt-20261206/workers/d01-agy-checkpoint-mechanics.md)), Codex Desktop 롤아웃 **24개**(`46.09M` 토큰).
- **컴팩션 임계치 및 캐시 절벽**:
  - `input_tokens + cache_read_tokens` 합산 **중앙값 `517,100.5` 토큰**(범위 `502,456~554,520`, `32/38`이 `500K~530K` 구간)에서 호스트가 `type="CHECKPOINT", source="SYSTEM", status="DONE"` 레코드(`# Resuming from a compaction` 헤더, 평균 `37,382B`)를 생성합니다.
  - 직후 첫 `PLANNER_RESPONSE`는 **중앙값 `42,853` uncached input 토큰**(`34/38`에서 `cache_read=0`)으로 재시작하며, 두 번째 턴부터 다시 약 `42.9K` `cache_read`가 형성되어 다음 `CHECKPOINT` 전까지 프롬프트 캐시 적중률 **`90.6%~97.2%`**(40세션 평균 `95.86%`)를 유지합니다.
- **성공 세션 vs 품질 저하 세션의 결정적 차이 (`SOL-02` & `d01` 교차 규명)**:
  - **성공 장시간 세션**(`5e5792c7` 219분 오류율 `0.6%->0.0%`, `72c26669` 244분 반복률 `6.1%->1.1%`): 훅 역할 모순 `0회`, 검증 상태를 외부 파일(`state.json`/체크포인트)에 먼저 고정하고 `CHECKPOINT` 직후 외부 상태 아티팩트를 읽어 복원.
  - **품질 저하 장시간 세션**(`0eba3ae0` 250분 오류율 `+125%`, `eadcff57` 373분 오류율 `+157%`·반복률 `4.1%->13.0%`, `7a57c20d` 모순 `1,196회`):
    1. **훅 스팸의 요약 고착**: 자연어 한국어 지휘서가 `ULTRA_TEXT_HINT`에 매칭되지 않아 매 턴 `yield to Codex`가 주입되었고, 이 문구가 네이티브 `CHECKPOINT` 요약 본문에 그대로 박혀 컴팩션 후에도 지휘 권한 혼선을 유발했습니다.
    2. **컴팩션 직후 근거 증발**: `CHECKPOINT` 전후 10턴 비교(`38`개 체크포인트)에서 전체 툴 오류율은 `0.71% -> 2.03%`(`2.87배`), `read_file` 오류율은 `0.31% -> 2.50%`(`8.01배`), 동일 인자 재읽기는 `2.19% -> 4.69%`(`2.15배`)로 급증했습니다. 또한 `transcript.jsonl`(`compact`)은 중간 `33.3KB`를 잘라내어 `Task Overview`·`Key Findings`·`Active Context`가 `0/38`(`0%`)만 남기 때문에 compact 로그만 읽는 도구는 핵심 맥락을 복구할 수 없었습니다.
    3. **지시사항 덮어쓰기 부재**: 네이티브 `# User Requests`는 과거 요청을 단순 시간순 나열하여, 중반 이후 변경된 제약·목표가 초기 지시와 충돌할 때 우선순위 판별 표식이 없었습니다.
    4. **하위 에이전트 대량 보고·검증 허점**: `devin_sol_evidence_packet.py`에서 다중 변경 파일 중 1개만 해시가 맞아도 `declaredSha256Match=True`가 되던 `any()` 결함, 잘못된 줄 번호(`"²"`, `5,000자리 숫자`)에서 `ValueError`로 중단되던 결함, `continuity_handoff.py`에서 역순/비정수/동일 ID 재기록 `instructionEpoch`가 최신 포인터를 오염시킬 수 있는 경계 결함이 확인되었습니다.

---

## 3. SOL 6.2 × 5 및 Devin × 20 적재적소 지휘 결과

단순 출격 횟수가 아니라 상위 컨텍스트 비오염과 채택 가능한 고품질 설계·반례 검증을 기준으로 역할을 분리 배치했습니다.

### 3.1 SOL 6.2 Thinking (`gpt-6.2-sol`) 5세션 전수 완료 (`5/5 PASS`)
| 슬롯 | 역할 (`read-only` 격리) | 스레드 ID | 산출물 및 채택 결과 |
| --- | --- | --- | --- |
| `SOL-01` | 컨텍스트 압축·불변 앵커 아키텍트 | `01a24a0d-c160-7520-ba1a-a519efc799ef` | [sol-01-context-architecture.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-context-opt-20261206/sol/sol-01-context-architecture.md) — `Anchor-Delta-Tombstone` `<=2,400B` 카드 + `<=512B` 참조 전용 폴백 채택 |
| `SOL-02` | 장시간 세션 실증 포렌식 분석가 | `01a24a0d-c012-72c0-be1a-b026765852dc` | [sol-02-empirical-forensics.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-context-opt-20261206/sol/sol-02-empirical-forensics.md) — 5대 오염 벡터 및 Early/Late 드리프트 KPI 채택 |
| `SOL-03` | 대규모 에이전트 델타 게이트키퍼 설계 | `01a24a0d-c16e-75c3-88f5-25387ab2c98c` | [sol-03-fleet-digest-gatekeeper.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-context-opt-20261206/sol/sol-03-fleet-digest-gatekeeper.md) — `0B` 무변경 억제·`<=1,199B` 델타·`24KB/h` 예산·동적 감속 채택 |
| `SOL-04` | 훅·MCP 핫리로드·Codex↔AGY 연속성 | `01a24a0d-c16e-72c0-b59c-a09bb6cca3b6` | [sol-04-hooks-mcp-continuity.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-context-opt-20261206/sol/sol-04-hooks-mcp-continuity.md) — reactive wakeup 1회 디듀프, `agy_fleet_mcp_core.py` 분리, 단조 epoch 펜스 채택 |
| `SOL-05` | **독립 반례·최종 수락 검증관** (구현 불참) | `01a24a65-5f48-71c1-89dd-60b8378f2218` | [sol-05-independent-verifier.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-context-opt-20261206/sol/sol-05-independent-verifier.md) — R1~R7 적대적 반례 감사로 총 **14건의 심층 경계 결함**을 색출·전량 교정한 뒤 **`63/63 PASS` (`Overall Verdict: PASS`)** 확정 (아카이브: `sol-05-r1..r6-verdict.md`) |

### 3.2 Devin (`swe-2-1-max` Free) 20워커 파일 비겹침 출격 및 오염 없는 관제
- **매니페스트 / 감독기**: [agy-94811bb3261771a605cdbc11.plan.json](file:///C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/devin-fleet/agy-94811bb3261771a605cdbc11.plan.json) / [agy-94811bb3261771a605cdbc11.fleet-progress.json](file:///C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/devin-fleet/agy-94811bb3261771a605cdbc11.fleet-progress.json) (`executionOwner="agy"`, `costTier="Free"`, 유료/Ultrafast/`--cloud` 차단 검증 완료).
- **실시간 상태 및 채택**:
  - `d01-agy-checkpoint-mechanics` (`20261206-153022-inspect-native-checkpoint-resumi-5eb16f`): **`PASS:DONE`** 완료 및 독립 실측 보고서([d01-agy-checkpoint-mechanics.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy-context-opt-20261206/workers/d01-agy-checkpoint-mechanics.md), [summary.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-context-opt-20261206/d01-agy-checkpoint-mechanics/summary.json)) 검증 채택(`sha256Verified=1`).
  - `d04-subagent-report-bloat-audit`: `ACTIVE:RUNNING` 실행 중.
  - `d02`, `d03`: 공급자 Free 회복 대기(`RATE_LIMITED`) 감지 즉시 `429` 자동 재시도 `0회` 원칙에 따라 `ACCESS_HOLD`로 안전 격리.
  - `d05~d19` (`15개`): 글로벌 Free 큐 페이싱(`ACTIVE:PENDING`, `free_recovery_wait`) 중이며 백그라운드 감독기가 상위 세션 컨텍스트 오염 없이 순차 인계(`d20`은 `d01, d06` 후속 `READY`).
  - **상위 세션 보호 실측**: `sentinel_delta_pulse` 라이브 호출 시 최초 스냅샷 `1,185B` -> 무변경 재폴링 **`0B` (`unchanged_suppressed`)** -> `d01` 완료 및 `d02..d04` 상태 전이 시 **`670B` (`seq=2`)**만 상위 모델에 전달됨을 확인했습니다.

---

## 4. 구현된 고도화 메커니즘 및 변경 파일 명세

| 파일 | 구분 | 핵심 기술 고도화 내용 |
| --- | --- | --- |
| [agy_context_sentinel.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_context_sentinel.py) | 신규 | `Anchor-Delta-Tombstone` `<=2,400B` 카드(`<=512B` 한글 80자 안전 폴백), 단조 `instructionEpoch` CAS 체인 및 무효화 Tombstone, 하위 에이전트 3계층 증거 격리(`OBSERVED_RETURN` / `SHA256_VERIFIED` / `SOL5_ACCEPTED`), 파일 1바이트 변조·삭제 시 `STALE_PASS`/`EVIDENCE_UNAVAILABLE` 즉시 강등, `transcript.jsonl` 바이트 커서 기반 `SYSTEM` `CHECKPOINT` 감지 및 `<=899B` 1회 자동 재앵커링(`USER_INPUT` 스푸핑 및 반쪽 줄 방어), 25워커 델타 펄스 게이트키퍼(`0B` 무변경 억제, `<=1,199B`/`<=400B` 유니코드 안전 상한, 무절단 `401/403/429` 즉시 우회), 동적 지휘 강도 감속기(`recommend_command_intensity`) |
| [agy_fleet_mcp_core.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp_core.py) | 신규 | 장수명 `stdio` MCP 무중단 갱신을 위한 무부작용 코어 모듈: `continuity:<binding>[:<rev>]`, `commander_digest`(`agy`·`codex` 공용), `sentinel_delta_pulse` |
| [agy_fleet_hook.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py) | 수정 | 한국어 자연어 지휘서 `ULTRA_TEXT_HINT` 확장, 프롬프트 예산 산정 시 `# Resuming from a compaction` 블록 제외, reactive wakeup 시 동일 `USER_INPUT` `invocationNum==0` 중복 배너 차단(`_session_once_reserved`), 네이티브 컴팩션 직후 `_try_checkpoint_reanchor` 연동 |
| [awx_auto_trigger_engine.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/awx_auto_trigger_engine.py) | 수정 | 깨진 `subagent_router.py --status` -> `health` 교정, 장시간 컨텍스트 요청의 `demo1-codex-context-compaction` 정확 라우팅, 백틱 균형 보존 필드 단위 `<=379B` 절단 |
| [agy_fleet_mcp.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py) | 수정 | `agy_fleet_mcp_core.py` SHA-256 + 인터페이스 검증 핫리로드(문법 오류 시 `HOLD` 격리 및 원본 복구 시 즉시 해제), `continuity:<binding>`·`sentinel:<binding>` 연결 |
| [devin_sol_evidence_packet.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/devin_sol_evidence_packet.py) | 수정 | 다중 파일 부분 해시 일치 결함(`any()->all()`) 수정, 선언된 `anchor`/`line`/`evidence` 줄 참조 실패 시 `"verified"` 승격 차단, 유니코드 숫자(`"²"`, `"٢"`)·5,000자리 줄 번호 입력 시 `ValueError` 없이 `"unverified"` 반환 |
| [continuity_handoff.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/orch/dyn/continuity_handoff.py) | 수정 | 엄격 정수 `instructionEpoch` 검증(`_strict_epoch_or_none`, `_packet_strict_epoch`, `_packet_epoch_shape`), 이전/문자열/불리언/실수 epoch의 `PASS` 재사용 원천 차단, 빈 원장 및 동일 `handoffId` 재기록 시 epoch 우회 차단, 손상된 `taskIdentity` 비사전 형태 조회 시 `AttributeError` 없는 `None` 반환 |
| [agy_continuous_engine.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_continuous_engine.py) | 수정 | Codex 서브딜러 브리프(`<=1.6KB`)에 `instructionEpoch`·`preimageSha256` 바인딩, 미검증 외부 변경이 `baselineHashes`를 덮어쓰지 못하도록 펜스 추가 |
| [agy_desktop_session_patterns.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_desktop_session_patterns.py) | 수정 | `checkpointCompactions`, `systemMessageByteShare`, `hookContradictionCount`, 초반 1/3 대비 후반 1/3 `repeatDriftRatio`·`errorDriftRatio` 장시간 내구성 KPI 추가 |
| [agy_websearch_hook.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_websearch_hook.py) | 수정 | `devin_search_plugin.py research` 실행 인식(`echo` 스푸핑 배제) 및 UUID 세션의 동일 `USER_INPUT` 당 웹검색 리마인더 1회 상한 (전역 `~/.gemini` 직접 수정 금지 가드레일 준수; 검증 후보본 [agy_websearch_hook.candidate.py](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-context-opt-20261206/agy_websearch_hook.candidate.py) 스테이징) |
| [test_agy_context_sentinel.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_agy_context_sentinel.py) | 신규 | 초기 설계 + `SOL-05` R1~R6 반례 전체를 고정한 단위·통합·적대적 회귀 테스트 **29건** (`1.24s` 전수 통과) |

---

## 5. 7대 평가 항목 개선 전후 정량 검증 및 미실행(`NOT_RUN`) 경계

근거 아티팩트: [benchmark_results.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-context-opt-20261206/benchmark_results.json), [live_session_patterns_post_upgrade.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-context-opt-20261206/live_session_patterns_post_upgrade.json), [common_verifier_receipt.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-context-opt-20261206/common_verifier_receipt.json), [global_hook_unchanged_proof.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-context-opt-20261206/global_hook_unchanged_proof.json).

| 평가 항목 | 개선 전 (실측 기준선) | 개선 후 (리플레이 · 하네스 · 본 세션 라이브 실측) | 판정 및 검증 방법 |
| --- | --- | --- | --- |
| 1. 컨텍스트 오염 발생 여부 | 12개 장시간 세션 훅 `<SYSTEM_MESSAGE>` **`7,726,353B`**; `yield to Codex` 역할 모순 **`4,668회`**(`4/6` 체크포인트 요약 내 영구 유입); 등록 40세션 시스템 메시지 비중 `13.06%`(`3,920회` 모순) | 동일 12개 세션 리플레이 훅 주입 **`55,304B` (`-99.28%`)**; 역할 모순 **`0회` (`-100.0%`)**; 웹검색 리마인더 **`721 -> 26회` (`-96.39%`)**; Tombstone 필터 및 미검증 주장 `claimQuarantine` 격리 | **실측 검증 완료** (12세션 리플레이 + 본 세션 라이브 wakeup 무중복 확인) |
| 2. 중요 정보 보존 수준 | 네이티브 `CHECKPOINT` 49개 기준 `64-hex SHA-256` 보존율 **`51.02%` (`25/49`)**, `compact` 로그 핵심 섹션 가시성 **`0%` (`0/38`)** | `Anchor-Delta-Tombstone` 카드(`<=2,400B`) 및 스냅샷 바인딩 시 `64-hex SHA-256`·`instructionEpoch`·`runId` 보존율 **`100.0%` (`49/49`)**; 본 세션 실제 컴팩션 직후 `[AGY-REANCHOR ckpt=1]`(`350B`) 1회 자동 주입 성공 | **실측 + 라이브 검증 완료** (49개 체크포인트 + 본 세션 실제 컴팩션 발생 시 입증) |
| 3. 사용자 지시사항 준수 정확도 | `# User Requests` 시간순 단순 병합으로 과거 제약 부활 및 비정수/역순 epoch 혼입 가능 | 단조 증가 `instructionEpoch` CAS 체인 + `supersededTombstones`로 구 지시 명시적 무효화; 문자열/실수/불리언/동일 ID 재기록 우회 **`0건`** (`SOL-05` R1~R7 전 경계 통과) | **실측 검증 완료** (`SOL-05` `63/63 PASS` + 회귀 테스트) |
| 4. 잘못된 판단·불필요한 재작업 변화 | `subagent_router.py --status` 인자 오류 반복, 부분 해시(`1/2`) `verified` 오판, 압축 직후 10턴 `read_file` 오류 `8.01배`·반복 읽기 `2.15배`, 전체 40세션 후반 반복률 `3.04배`(`1.01% -> 3.07%`) | `--status -> health` 수정 완료, 1바이트 파일 변경 즉시 `STALE_PASS` 강등, 부분 해시·잘못된 줄 번호 `"verified"` 승격 **`0건`**. *단, 패치 적용 이후 신규 3시간 인간 대화 코호트의 초반 대비 후반 반복 읽기 비율 변화는 아래 `NOT_RUN` 참조* | **원인 차단 완료 / 신규 3h 코호트 추세는 `NOT_RUN` (관측 대기)** |
| 5. 에이전트 지휘·작업 인계 정확도 | 장시간 세션에서 `16~20/20` `run_id` 유실 사례 확인, Codex 미검증 편집이 기준 해시를 덮어쓸 위험 존재 | `SOL 6.2 × 5` 전수 `PASS` 영수증 바인딩, `Devin d01` 완료 산출물 `SHA256_VERIFIED` 자동 승격, `ContinuityLedger` 손상 데이터·동일 ID 변조 방어(`100%`), Codex 서브딜러 브리프 `<=1,600B` + 검증 전 `baselineHashes` 보호 | **실측 검증 완료** (`210` 테스트 + 라이브 캠페인 영수증) |
| 6. 컨텍스트 사용량·작업 소요시간 | 25에이전트 3시간 전수 폴링 **`1,388,220B` (15s)** / **`346,970B` (60s)** | `sentinel_delta_pulse` 적용 시 3시간 **`7,938B`** (**`-99.43%`** vs 15s, **`-97.71%`** vs 60s; `21회` 전이만 전달, `699회` `0B` 억제); 라이브 플릿 재폴링 **`0B`**·상태 전이 **`670B`** 확인 | **실측 + 라이브 검증 완료** |
| 7. 실제 작업 완료율·결과물 품질 | 자체 `exit=0` 주장만으로는 엣지 케이스 결함 잔존 가능 | `common_verifier.py` **`210 passed, 0 failed, digestMatches=true`** (`VERIFIED_PENDING_APPROVAL`) + 독립 `SOL-05` 반례 검증 7라운드 거쳐 **`63/63 PASS` (잔여 결함 `0건`)** 달성 | **실측 검증 완료** |

### 명시적 경계 및 미실행(`NOT_RUN` / 관측 대기) 구분
1. **패치 배포 이후 신규 3시간+ 인간 대화 세션 코호트의 Early-vs-Late 반복 읽기 비율 실측**: **`NOT_RUN (라이브 관측 대기)`** — 과거 12개 장시간 세션 리플레이와 본 세션(약 2시간, 실제 네이티브 컴팩션 1회 통과)에서는 `[AGY-REANCHOR]` 1회 주입(`350B`)과 중복 억제(`0B`)가 실증되었으나, 다수 신규 3시간 세션의 장기 `repeatDriftRatio` 통계는 향후 세션 누적 후 `python -B scripts/agy_desktop_session_patterns.py`로 재집계해야 하므로 추정치로 보고하지 않습니다.
2. **이미 기동된 `stdio` MCP 프로세스의 최초 1회 재시작 경계**: 본 세션 시작 전 이미 메모리에 올라와 있던 `agy_fleet` `stdio` 프로세스는 구 `__main__` 엔트리포인트를 유지하고 있었음을 라이브 호출로 확인했습니다. [agy_fleet_mcp.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py)가 1회 재기동된 이후부터는 [agy_fleet_mcp_core.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp_core.py) 변경이 IDE 재시작 없이 즉시 핫리로드됩니다(기동 전에는 `python -B scripts/agy_context_sentinel.py` CLI로 동일 기능 즉시 사용 가능).
3. **전역 `~/.gemini/config/hooks/agy_websearch_hook.py` 직접 덮어쓰기**: **`NOT_RUN (가드레일 준수)`** — `~/.gemini` 직접 수정 금지 규칙을 엄격히 준수하여 원본(`sha256: 15a36b9a...`, `mtime: 2026-11-27`)을 보존([global_hook_unchanged_proof.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-context-opt-20261206/global_hook_unchanged_proof.json))하고, 레포 본체([agy_websearch_hook.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_websearch_hook.py)) 및 검증된 스테이징 후보본([agy_websearch_hook.candidate.py](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-context-opt-20261206/agy_websearch_hook.candidate.py))으로 제공했습니다.
4. **Devin 20워커 중 잔여 큐 대기 워커(`d02~d20`)**: `d01`은 `PASS:DONE` 완료·채택되었으며, 나머지 워커는 공급자 Free 회복 창(`RATE_LIMITED` 무재시도 격리 2건, `PENDING` 15건, `RUNNING` 1건, `READY` 1건)에서 백그라운드 감독기가 계속 처리 중이므로 미완료 워커를 완료로 집계하지 않습니다.

---

## 6. 장시간 세션 재사용 운영 가이드

- **컴팩션 직후 복원**: `[AGY-REANCHOR]` 시스템 메시지가 표시되면 전체 대화 기록이나 대용량 로그를 다시 읽지 말고 `agy_turn_cockpit(focus="continuity:<bindingId>")`(또는 `python -B scripts/agy_context_sentinel.py card --binding <bindingId>`)로 `<=2.4KB` 앵커 카드를 먼저 조회합니다.
- **중간 지시사항 변경 반영**: 사용자의 범위·제약 변경 시 `python -B scripts/agy_context_sentinel.py supersede --binding <bindingId> --directive "<새 지시 요약>"`으로 `instructionEpoch`와 `supersededTombstones`를 전진시켜 구 지시의 재유입을 차단합니다.
- **다중 에이전트 관제**: 전수 상태 덤프 대신 `agy_fleet_pulse(manifest_path="sentinel:<manifest>")`를 사용하여 변경된 전이만 수신(`0B` 무변경 억제)하고, `recommend_command_intensity`가 `DOWNSHIFT`를 권고할 때는 신규 파생 출격을 멈추고 검증·통합에 집중합니다.
