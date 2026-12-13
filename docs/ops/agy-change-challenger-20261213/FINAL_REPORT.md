# Antigravity Desktop — Carbon Change Challenger 성능 증폭 최종 보고서 (`agy-change-challenger-20261213`)

- 기준 HEAD: `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`
- 종료 불변조건: `실호출(유료) 0`, `비밀 열람 0`, `제품 런타임(main/java·resources) diff 0`, `종료 시 점유 lease 0`
- 최종 검증 판정: `Common Verifier` **`VERIFIED_PENDING_APPROVAL`** (`127 passed`, `skipped=0`, `failures=0`, `digestMatches=true`)

---

## 1. 목표 전환 및 Carbon 런타임 정체성 확립

이번 작업은 Antigravity Desktop을 Codex Desktop의 보조 도구에서 **수업 및 Carbon(`Gemini 4 Carbon (High)`) 중심의 독립·지휘형 엔지니어링 환경(Change Challenger)**으로 전환하고, 실제 병목 제거와 에이전트 오케스트레이션 증폭을 코드·훅·MCP·스킬·테스트 수준까지 적용·검증하는 데 목적이 있었습니다.

실제 Brain 트랜스크립트 실측을 통해 Antigravity Desktop의 2단계 모델 실행 구조를 확인했습니다.
- **단계 0 (사용자 설정 선택)**: `<USER_SETTINGS_CHANGE>Model Selection ... Gemini 4 Carbon (High)</USER_SETTINGS_CHANGE>`가 기록됩니다.
- **기획 턴**: `PLANNER_RESPONSE.model = "gemini-4-carbon-high"`가 실행됩니다.
- **실행 턴 (`exit_plan_mode` 이후)**: `PLANNER_RESPONSE.model = "gemini-4-hydrogen-high"`가 실행됩니다.

기존 `agy_native_policy.py`·`agy_fleet_hook.py`는 트랜스크립트가 `64 KiB`를 넘기면 초기 `Carbon` 선택을 유실해 실행 턴의 `Hydrogen` 관측만으로 Codex 주지휘 전환을 오탐하고, 한국어 멀티에이전트 지시(`도구 개선`, `SOL 6.2`, `Devin`)까지 `bounded_support`로 오분류해 Carbon 주권을 훼손하고 있었습니다. 이를 근본 수정해 실전 환경에서 `gemini-4-carbon-high` 기획과 `gemini-4-hydrogen-high` 실행이 안전하게 공존하도록 만들었습니다.

---

## 2. 기존 세션 실증 대조 및 재사용 자산 감사

| 비교 항목 | Antigravity Desktop (14d, 30파일) | Codex Desktop (7d, 24세션) | Carbon 이식·개선 시사점 |
| --- | --- | --- | --- |
| 결정 도구/명령 성공률 | `3,839 / 3,882 = 98.89%` (`read_file` 에러 29, `RUNNING` 미해결 287건 제외) | `612 / 699 = 87.55%` (`rg` 53/303 실패=17.49%, 14건 인코딩 에러) | `RUNNING` 종결 회수·결정/전체 비율 분리 보고 및 `agy_batch_slice` 우선 사용 |
| 반복·재열람 낭비 | 동일 인수 반복 `33건` (`read_file` 23, `run_command` 10), 후반 드리프트 `1.43x` | 문서 재열람 `46건 / 39,960 B`, 잘린 출력 `597,137 tokens` | 해시 검증 배치 슬라이스(`agy_batch_slice`) + `trace_reuse_index` 선조회 |
| 컨텍스트·시스템 오버헤드 | `system_message_bytes = 1,379,645 B` (`888건`, 전체의 `8.94%`), 캐시 비중 `95.69%` | 단일 패스 스캔, 세션 시작 지연 평균 `96.44s` | 턴당 반복 훅 주입 제거(`20→1`) 및 `challenger:status` `≤1320B` 슬림 패킷 |
| 병렬·위임 활용 | `run_workflow = 0건` (미활용) | 위임 비중 `0.14%`, 직렬 대기 12건 | 네이티브 `/run-workflow` 3-레인 병렬(`91.08s`) + SOL 5 + Devin ≤20 동적 배치 |

### 자산 재사용 분류 (`d04` 전수 감사: 스킬 64개, 플러그인 2개)
- **`DIRECT_REUSE` (28개 스킬 + `agy_fleet` MCP + `trace_reuse_index` + `memsync` + `LIVE_STATE.md`)**: 검증·리스·압축·검색·인계 기본기 직접 재사용.
- **`CONSOLIDATE` (7개 스킬 + 레거시 일회성 디스패처 + 5종 메모리 회수기)**: `agy-carbon-change-challenger` 단일 퍼사드 및 `devin_dispatch.ps1`/`devin_sub` 단일 큐로 일원화 권장.
- **`CARBON_ADAPT` (29개 스킬)**: 제품 표면(`/chat`, Meta Display, H2 DB) 결합은 수업·일반 프로젝트용으로 매개변수 분리해 활용.

---

## 3. 동적 에이전트 배치 (`SOL 6.2 ×5` + `Devin ≤20` + 네이티브 `/run-workflow`)

작업 난도와 의존성에 따라 4-Tier 동적 라우팅(`build_dynamic_plan`)을 적용해 일괄 대량 실행을 피하고 적재적소에 배치했습니다.
- **SOL 6.2 ×5 (`gpt-6.2-sol`, read-only)**:
  - `SOL-1` (`01a26c8c-1a37-75a2-a8e3-7faac032cde7`, `249.94s`): Carbon 정책 및 스푸핑 반례 설계 (`DONE`)
  - `SOL-2` (`01a26c8c-1a3e-74f3-961e-f7f1a2527851`, `138.48s`): `agy_challenger_engine.py`, MCP 핫리로드, 9-KPI 무추정 규칙 설계 (`DONE`)
  - `SOL-3` (`240s` 타임아웃 / 타 세션 `codex-harmony-amp-20261213` 리스로 무효화)
  - `SOL-4` (`01a26c8c-215e-7921-ac1d-c1292c9c32c5`, `108.91s`): 수업용 T1/T2 워크플로우 및 `/run-workflow`+`agy_batch_slice` 조합 설계 (`DONE`)
  - `SOL-5` (`20261213-084056-exec-prp4gvfd`, `253s`): 제작 비관여 독립 검증자로 4가지 실제 결함(미종결 꼬리, `envelopeVerified` 신뢰·이벤트 덮어쓰기, `C3` 무포스트이미지 CAS 우회, `_read_json` UTF-16LE·KPI-1/5 빈 분모 오판) 적발 → 전원 수정 후 `Common Verifier 127/127 PASS`로 봉인!
- **Devin Free (`swe-2-1-max`, `reasoningEffort=max`, `paidFallbackBlocked=true`, 비용 `$0`)**:
  - 공개 웹서치 1기 (`20261213-080958-public-web-research-23cacb`, `PASS`)
  - 12-작업 2-Wave DAG (`data/agent-handoff/devin-fleet/agy-challenger-20261213.fleet-progress.json`, 감독 `pid=52152`): `d02, d03, d04, d05` `DONE/PASS`(`trace_reuse_index.py backfill` `indexedCount=4`), `d01` `NEEDS_CONFIRM/PARTIAL`, `d06` `DONE/FAIL`(엄격 9-KPI 분모·UTF-16LE 감시 기여), Wave-2 `d07, d11` 실행 중(`d09, d10` 등록 미관측, `d08` 대기, `d12` `d06` 의존 대기).
- **네이티브 `/run-workflow`**: `carbon_challenger_verify_workflow.py` 3개 Flash 에이전트 병렬 실행(`91.08s`, 1 워크플로우 턴).

---

## 4. C1–C5 적용 내역 및 CAS 롤백 안전성

| 변경 ID | 대상 및 핵심 개선 | 채택 근거 및 검증 | 변경별 CAS 롤백 |
| --- | --- | --- | --- |
| **C1** | `~/.gemini/config/hooks/agy_websearch_hook.py` 동기화 (`--profile uaw`) | 20스텝 리플레이 주입 `20 → 1` (`-95.0%`), 훅 컨텍스트 블로트 제거 | `rollback --change-id C1 --apply` |
| **C2** | `agy_native_policy.py`, `agy_fleet_hook.py`: `>64KB` 접두 스캔, `None/Auto` 리셋, 한국어 멀티에이전트 제외, 미종결 EOF 꼬리 무시, 정본 트랜스크립트 우선·`envelopeVerified` 차단 | Carbon 주권 보존, 스푸핑 차단, `test_01..05, test_12` + 실세션 `PreInvocation` 확인 | `rollback --change-id C2 --apply` (`dry_run ok=true`) |
| **C3** | 타 세션(`codex-harmony-amp-20261213`) 리스 보존(무수정) + `cas_rollback`의 `missing_postimage_digest` 차단 | 코디네이터 클레임 `52 → 9`, 타 세션 상태 역덮어쓰기 원천 차단 | **CAS 차단 검증됨** (`missing_postimage_digest`) |
| **C4** | `agy_challenger_engine.py`, `agy_fleet_mcp_core.py` (`challenger:` + `st_mtime_ns` 핫리로드), `.agents/skills/agy-carbon-change-challenger/SKILL.md` | IDE 무재시작 MCP 핫리로드(`challenger:status`, `metrics`, `plan`) 및 4-Tier 자동 배분 실증 | `rollback --change-id C4 --apply` |
| **C5** | `agy_desktop_session_patterns.py` (`planner_models`), `agy_challenger_engine.py` (UTF-16LE BOM·KPI-1/5 분모 가드·CAS Write-Before-Check), `test_agy_challenger_engine.py` | 모델별(`carbon` vs `hydrogen`) 토큰·에러 분리 계측 + `127/127` pytest 통과 | `rollback --change-id C5 --apply` |

---

## 5. 개선 전후 9대 정량지표 (KPI-1 ~ KPI-9)

| KPI | 지표명 | 상태 | Before | After | 변화 (Delta) 및 실측 분수/단서 |
| --- | --- | --- | --- | --- | --- |
| **KPI-1** | 작업/도구 완료율·정확도 | `OBSERVED` | `0.9889` (`3,839/3,882`) | `0.9912` (`2,691/2,715`) | `+0.0023` (14d 코호트); **당일 Carbon 1d 코호트 `0.9960` (`745/748`)**; `Common Verifier 127/127 PASS` |
| **KPI-2** | 단위 시간당 검증 처리량 | `PARTIAL` | `NOT_OBSERVED` | `21.70 units/hr` | `17`개 독립 검증 산출물 / `0.7833`시간 (`08:04~08:51 KST`); 사전 시간당 베이스라인 부재로 `PARTIAL` |
| **KPI-3** | 에이전트 병렬 처리 효율 | `OBSERVED` | `0.5261` (14d) | `0.4518` (14d) / `0.5051` (1d) | `run_workflow` **`0 → 1` (`91.08s` 3-레인 병렬)**, `call_mcp_tool` 1d 40회, 턴당 최대 호출 `206→35` 완화 |
| **KPI-4** | 검색 및 근거 확보 품질 | `OBSERVED` | `20`회 / 20스텝 | `1`회 / 20스텝 | **`-19` (`-95.0%`)**; 공식 T1 1차 문서 5건(`plugins`, `dynamic-workflows`, `hooks`, `mcp`, `changelog`) 본문 확인 |
| **KPI-5** | 재시도·재작업·중복 실행 | `OBSERVED` | `33`건 (`33/4,169 = 0.79%`) | `12`건 (`12/2,934 = 0.41%`) | **`-21`건 (`-63.6%`)**; `trace_reuse_index` 4건 영구 백필 |
| **KPI-6** | 처리 지연·컨텍스트 오버헤드 | `OBSERVED` | `0.0894` (`1,379,645 B`) | `0.1069` (`1,121,849 B`) | 시스템 메시지 절대 바이트 **`-257,796 B (-18.7%)`**, 전체 바이트 감소(`15.4MB→10.5MB`)로 비율은 `+0.0175`; `run_workflow=91.08s` |
| **KPI-7** | 관측 사용량 대비 유효 산출물 | `PARTIAL` | `NOT_OBSERVED` | `0.6923` (`9/13` 평가 완료) | Devin Free `31,237,590 tokens` (`$0`), AGY 1d `394 turns` (`Carbon 64`, `Hydrogen 308`). **잔여 쿼터%·달러 과금 `NOT_OBSERVED`** |
| **KPI-8** | Carbon 중심 수행·안정성 | `OBSERVED` | `hijacked = true` | `hijacked = false` | **하이재킹 제거 (`delta=-1`)**; `gemini-4-carbon-high` 64턴 `0 errors` + `hydrogen` 308턴 `0 errors` 실측 |
| **KPI-9** | 장시간 도구·세션 충돌 | `OBSERVED` | `52` claims | `9` claims | **`-43` (`-82.7%`)**; 타 세션 리스 충돌 `0`, **종료 시 자체 점유 lease `0`** |

> **정직한 방법론 주석 (`d06` 감사 반영)**: 현재 `agy_challenger_engine.py`의 `KPI-1/3/5/6/8/9`는 트랜스크립트·코디네이터·훅 리플레이의 정량 프록시 지표이며, `d06`가 정의한 엄격 코호트-영수증 조인(개별 할당 과제별 `frozenAssignments`, `readyToStartSec p50/p95`, `activeWorkerSeconds`)은 차기 v2 업그레이드 대상으로 분리 기록했습니다.

---

## 6. 미해결 경계 및 추가 개선 가능성

1. **Wave-2 백그라운드 Devin 작업 수렴 (`pid=52152`)**: `d07, d11` 실행 중 및 `d08, d09, d10, d12`는 읽기 전용 후속 감사용으로 감독 프로세스가 계속 처리 중입니다(코어 변경 검증은 `SOL-5`와 `Common Verifier 127/127`로 이미 독립 완결).
2. **따옴표·하이픈 수업 프롬프트 정교화 (`d02` 발굴)**: `agy_fleet_hook.py`에 따옴표 내 `"MCP"` 및 하이픈 표기 `change-challenger` 마스킹을 추가하면 개념 질문 오탐을 추가 제거할 수 있습니다.
3. **`challenger:plan` `target_paths` 전달 (`d05` 제안)**: 현재 MCP 셀렉터 `challenger:plan:<goal>`은 CLI와 달리 파일 목록을 직접 받지 않으므로 `target_paths` 인자를 `_dispatch_challenger_selector`로 연결하는 경량 확장이 유효합니다.
4. **9-KPI v2 코호트 해시 조인 (`d06` 제안)**: `fleet_fallback_metrics.py`의 해시 기반 코호트 일관성 검증을 `agy_challenger_engine.py` v2에 통합할 수 있습니다.
