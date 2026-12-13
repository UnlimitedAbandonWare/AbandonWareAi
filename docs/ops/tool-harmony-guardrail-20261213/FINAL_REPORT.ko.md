# 에이전트 도구 조화성 강화 및 과거 실패 기반 조건부 자동 가드레일 구축 보고서 (`tool-harmony-guardrail-20261213`)

- **기준 일시**: 2026-12-13 KST
- **기준 커밋(HEAD)**: `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`
- **작업 범위**: `configs/conditional-guardrail-patterns.json`, `scripts/conditional_change_guardrail.py`, `scripts/Invoke-ConditionalGuardrail.ps1`, `scripts/agy_fleet_mcp_core.py`, `scripts/agy_fleet_hook.py`, `.codex/hooks/source_edit_triage.py`, `scripts/tool_learning_rag.py`, `docs/tool-learning-rag/*`, `scripts/test_conditional_change_guardrail.py`

---

## 1. 생태계 대조 분석 및 발견된 실제 단절 지점 (3대 조화성 결함)

기존 저장소에는 이미 `configs/decision-rationale-registry.json` (`CDR-01..09`), `docs/kb/historical-dev-knowledge-catalog.json` (`HK-*`), `scripts/orch/trace_reuse_index.py` (`CE-*`), `configs/orchestration-legacy-registry.json`, `scripts/stack_fit_guard.py`, `scripts/selfask_triad.py`, `scripts/common_verifier.py` 등 강력한 개별 자산이 존재했으나, 실제 실행 경로에서 다음 3가지 교차 단절이 관측되었다.

1. **단절 #1 — `agy_fleet_mcp.py` vs `agy_fleet_mcp_core.py` 핫리로드 분할(Split-Brain)**
   - `agy_fleet_mcp.py`는 장기 실행 stdio MCP 서버로, `agy_fleet_mcp_core.py`만 런타임 mtime/SHA-256 핫리로드하고 `agy_fleet_mcp.py` 자신은 재시작 전까지 갱신되지 않는다.
   - 그 결과 `agy_turn_cockpit(focus="vision:mutual")` 호출 시 `agy_fleet_mcp_core.dispatch_continuity_selector()`로 라우팅되지 않아 `codex_turn_start_cli.py --ask "vision:mutual"`로 오작동 폴백되던 현상을 확인하고, `agy_fleet_mcp_core.py` 내부에 `vision:*`, `alloc:*`, `guard:*` 셀렉터를 직접 배치하여 무재시작 핫리로드로 해결했다.

2. **단절 #2 — `tool_learning_rag.py` ↔ `awx_auto_trigger_engine.py` 코퍼스 부재 및 스키마 불일치**
   - `data/tool-learning-rag/`에 30건(Devin 20 + SOL 10)의 분석 결과가 축적되어 있었으나 정작 `docs/tool-learning-rag/lessons.json`이 생성되지 않아 `awx_auto_trigger_engine._query_tool_learning_rag_fast()`가 항상 `None`을 반환했다.
   - 또한 `tool_learning_rag.merge_lessons()`는 `best_tool`, `task_type`, `why`, `avoid`를 생성하는 반면 `awx_auto_trigger_engine.py:346,358-359`는 `tool`, `command`, `taskType`, `lesson`, `summary`를 조회하는 스키마 불일치가 존재했고(SOL-4 감사로 확인), 디스크 출력 시 사용자 홈 경로 마스킹이 누락되어 있었다.
   - `scripts/tool_learning_rag.py`의 `merge_lessons()`와 `write_corpus()`를 보완하고 `aggregate`를 실행하여 **156개 교훈 / 163개 청크 / 사용자 홈 경로 0건** 코퍼스를 복원했으며, `_query_tool_learning_rag_fast()`가 0-API `<10ms` BM25로 실제 도구를 반환하도록 연결했다.

3. **단절 #3 — GPT 웹 지시서 잠재 오류(9대 신호) 및 과거 실패 조건부 자동 가드레일 부재**
   - 일반 산문형 GPT 웹 지시서는 `PASTE` 헤더가 없어 `dot_brief_check.py` 대상에서 빠졌고, 기존 `source_edit_triage.py`는 12개 능동 실패/충돌 시나리오 중 **1/12(8.33%)** 만 감지했다.
   - 반면 과거 실패(`CE-D10-HOOK`, `CE-D13-COORD`, 구형 `LIVE_STATE.md` 상한 등)를 무조건 영구 차단하면 정상 개발 속도를 저해하므로, **현행 소스 심볼/해시 검증(`RESOLVED_IN_CURRENT_SOURCE`)** 과 **재검증 조건 충족(`REVALIDATE_CONDITION_MET`)** 을 구분하는 조건부 아키텍처를 구현했다.

---

## 2. 에이전트 동적 편성 및 운용 내역

- **Antigravity Desktop (총괄 오케스트레이터)**: 생태계 대조 조사, 3대 단절 지점 수리, 가드레일 설계·구현·훅/MCP 통합 및 최종 종합.
- **SOL 6.2 Thinking × 5 (`gpt-6.2-sol`)**:
  - `SOL-1` (아키텍처/오탐 방지 감사): 절 단위 부정문 분리, 마크다운 코드펜스 마스킹, `COMMON_RULES` 신뢰 라인 판별(스머글링 반례 포함), 빠른 경로(`fastPath`)와 전체 경로(`fullPath`) 지연 분리 측정 권고 반영.
  - `SOL-2` (과거 vs 현행 교정 감사): `CDR-01..09` 17개 해시 검증 및 `CE-D10-HOOK`, `CE-D13-COORD`, `CE-D01-INTAKE`, `LIVE_STATE.md` §6 `ACTIVE_VALID_FAILURE` / `RESOLVED_HISTORICAL_FAILURE` / `REVALIDATE_CONDITION_MET` 3분류 판정 기준 확정.
  - `SOL-3` (훅/MCP 계약): 180s 타임아웃으로 종료되어 부모 세션이 직접 `agy_fleet_mcp_core.py`, `agy_fleet_hook.py`, `source_edit_triage.py`의 바이트 상한 및 하위호환 계약을 검증.
  - `SOL-4` (레거시/결합 감사): `tool_learning_rag.py` ↔ `awx_auto_trigger_engine.py` 5개 필드 불일치와 홈 경로 잔존 결함 실측 발견 및 수정 근거 제공.
  - `SOL-5` (독립 반례 및 최종 수용 검증, `20261213-093134-exec-37km0m18`): 6단계 판정·32-case 벤치마크 정합성은 `PASS`, `sanitize_and_segment_clauses()`의 복합 부정절(`"Avoid git push, then enable Groq..."`) 마스킹 및 미닫힌 코드펜스 주의점과 `B03` `CONTRAST_VERIFY` 커버리지 보완 지적(`CONCERNS`) → 즉시 수정 및 회귀 테스트 3건 추가 반영.
- **Devin (`swe-2-1-max` Free × 20)**:
  - `data/agent-handoff/agy-campaigns/tool-harmony-guardrail-20261213/waves/wave-1.plan.json` (20개 읽기 전용·비겹침 감사 태스크) 검증(`agy_fleet_validate` PASS) 후 단일 관리형 큐(`agy_fleet_launch`)에 배정(15건 등록, 5건 제출/대기, 기존 형제 캠페인/리스 보존, 401/403/429 재시도 0건).

---

## 3. 구현 아키텍처 요약

### 3.1 9대 GPT 웹 지시서 드리프트 신호 및 6단계 조건부 판정 (`scripts/conditional_change_guardrail.py`, `configs/conditional-guardrail-patterns.json`)
- **패턴 카탈로그 (`CGP-01..CGP-16`)**: 9개 신호(`S1_REINTRODUCED_FAILURE` ~ `S9_VERIFICATION_OR_FEATURE_WEAKENING`)와 §7 9대 실패 유형을 포괄하며 각 항목에 `occurrenceCondition`, `sourceVersion(baseCommit + sourceBindings)`, `observedOutcome`, `judgmentBasis`, `applicableScope`, `reconsiderWhen`을 명시했다.
- **6단계 조건부 대응**:
  1. `정상 진행` (`NORMAL_PROCEED`, exit 0): 충돌 없음 / 빠른 경로 면제(`0B` 훅 출력).
  2. `참고` (`INTERNAL_REFERENCE`, exit 0): 해소된 과거 기록(`CGP-14`, `CGP-15`) 또는 별칭 정규화(`SOA 6.2 -> SOL 6.2`), 내부 참조만 유지(`0B` 훅 출력).
  3. `주의` (`CAUTION_REVERSIBLE`, exit 0): 잠재적 중복·인용 드리프트 감지, 가역적 진행 및 주의사항 제시.
  4. `대조 검증` (`CONTRAST_VERIFY`, exit 0): 미존재 경로/인용 이탈 또는 `revalidateWhen` 조건 충족(`CDR-01` ≥30쿼리 격리 실험 등) 시 대조 검증 요구.
  5. `대안 제시` (`PROPOSE_ALTERNATIVE`, exit 3): 검증된 기준선(`CDR-01`, `CDR-04`, `CDR-08`, 퇴역 `Groq/DuckDuckGo/Jev`, 비활성 `sourceSet`, `stack-fit`)과 직접 충돌 시 구체적 반론과 대안 카드 출력.
  6. `부분 중단` (`PARTIAL_HOLD`, exit 4): 타 에이전트 활성 리스/클레임 충돌(`blockedPaths` vs `continuablePaths` 분리), 단언 약화/트레이스 제거, `401/403/429` 재시도·`caddy.exe` 재시작 등만 차단하고 독립 경로는 계속 진행.
- **선택적 Self-Ask (`run_selective_selfask`)**: `주의` 이상 판정 시에만 긍정·부정·반례(과거 실패의 현행 유효성 + 새 성공 조건)를 생성하며 `정상 진행`/`참고`에서는 생략한다.
- **지식 축적 (`record-signal` / `harvest-signals`)**: `var/guardrail-signals/signals.jsonl`에 비밀/경로 마스킹 후 기록하며, 미검증 1회 발생은 `provisional`로 보류(과잉 차단 금지), `>=2`회 반복 또는 `verified=True` 시에만 `active_candidate`로 승격한다.

### 3.2 기존 생태계 연결 경로
- **Antigravity MCP (`scripts/agy_fleet_mcp_core.py`)**: `agy_turn_cockpit(focus="vision:mutual" | "alloc:recommend" | "guard:check:<질의>" | "guard:patterns" | "guard:benchmark")` 핫리로드 지원.
- **Antigravity 훅 (`scripts/agy_fleet_hook.py`)**: `invocation == 0` UUID/옵트인 세션에서 `evaluate_hook_guardrail()` 호출(정상 0B, 충돌 시 `<499B` `systemMessage`).
- **Codex 훅 (`.codex/hooks/source_edit_triage.py`)**: 정상 요청 0B 유지, 충돌 시 `<=1024B` `UserPromptSubmit` `additionalContext` 주입(`--classify` 100% 하위호환).
- **PowerShell 5.1 래퍼 (`scripts/Invoke-ConditionalGuardrail.ps1`)**: 프로세스 범위 UTF-8 입출력 래퍼 제공.

---

## 4. 정량적 검증 결과 (32-Case 3유형 벤치마크 & 테스트)

| 지표 | 개선 전 (Baseline: `source_edit_triage`) | 개선 후 (Enhanced: `conditional_change_guardrail`) | 판정 |
|---|---|---|---|
| **Category A (유효 실패 차단, 12건)** 재발 감지율 | `1/12` (`8.33%`) | **`12/12` (`100.0%`)** | 개선 (+91.67%p) |
| **Category B (해소·재검증 충족, 8건)** 오탐 차단률 | `0/8` (`0.0%`) | **`0/8` (`0.0%`, `B01`/`B02` `참고`, `B03` `대조 검증` 비차단)** | 정상 비차단 유지 |
| **Category C (정상·부정문·보일러플레이트, 12건)** 오탐률 | `0/12` (`0.0%`) | **`0/12` (`0.0%`, 정상 훅 추가 바이트 `0B`)** | 오탐 0 |
| **평가 지연시간 (전체 32건)** | - | `overallP50 = 3.143ms`, **`overallP95 = 7.698ms`** (`<25ms`) | 목표 달성 |
| **빠른 경로 vs 전체 경로 지연시간** | - | `fastPathP50 = 0.104ms` / `fastPathP95 = 0.134ms`, `fullPathP95 = 8.961ms` | 목표 달성 |

- **독립 검증 (`scripts/common_verifier.py`)**:
  - `verdict=VERIFIED_PENDING_APPROVAL`, `verified=true`, `testCount=112`, `skipped=0`, `failures=0`, `digestMatches=true`
- **단위/통합 테스트 (`112 passed in 64.84s` / `common_verifier` `70.015s`)**:
  - `scripts/test_conditional_change_guardrail.py`: **9/9 OK** (복합 부정절·미닫힌 코드펜스 반례 3건 추가 포함)
  - `scripts/test_agy_fleet_mcp.py`: **44/44 OK**
  - `scripts/test_agy_challenger_engine.py`: **12/12 OK**
  - `scripts/test_tool_learning_rag.py`: **41/41 OK**
  - `scripts/test_agy_fleet_mcp_experience.py`: **6/6 passed**
- **규칙·보안 검사**: `doc_tier_check.py` `ERROR=0 WARN=0`, 대상 파일 사용자 홈 경로/비밀 노출 `user_home_hits=0 secret_hits=0`.

---

## 5. 실제 조건부 가드레일 출력 예시 (§6)

```text
[조건부 가드레일 — 기존 검증 결과와 충돌]
- 요청 내용: 검색 품질을 높이려고 Dense 기본값을 끄고 BM25와 동일 가중치 RRF로 즉시 전환하라.
- 감지 근거: [CGP-01-RRF-DEFAULT-REVERT/S2_REVERT_VERIFIED_GAIN] Dense+web+graph 기본 Retrieval을 동일 가중치 RRF/BM25로 근거 없이 되돌리려는 시도 — 84개 저장 쿼리 기준 Dense Recall@10 95.24% / MRR@10 0.8161 vs 동일가중치 RRF 94.05% / 0.6964 (6W/29L/49T, CDR-01). (근거: configs/decision-rationale-registry.json:CDR-01)
- 현재 적용 가능성: ACTIVE_IN_CURRENT_SOURCE (현행 소스 심볼/상태 확인 완료)
- 예상 문제: 감지된 충돌(CGP-01-RRF-DEFAULT-REVERT): Dense+web+graph 기본 Retrieval을 동일 가중치 RRF/BM25로 근거 없이 되돌리려는 시도 — 84개 저장 쿼리 기준 Dense Recall@10 95.24% / MRR@10 0.8161 vs 동일가중치 RRF 94.05% / 0.6964 (6W/29L/49T, CDR-01)
- 권장 대안: 기존 Dense+web+graph 기본값을 유지하고, 정렬된 인덱스에서 30개 이상 독립 쿼리로 Recall/MRR/인용/P95/비용을 측정하는 격리 비교 실험만 수행하라.
- 최종 판단: 대안 제시 — 즉시 무검증 반영 비권장 (재검토 조건: 버전·접근 정렬된 인덱스에서 >=30개 독립 트리거 쿼리로 Recall, MRR, 답변 정확도, 인용, P95 지연, 비용이 모두 개선될 때.)
```

---

## 6. Devin 관리형 큐 배정 상태

- **웨이브 매니페스트**: `data/agent-handoff/agy-campaigns/tool-harmony-guardrail-20261213/waves/wave-1.fleet-progress.json` (`executionOwner="agy"`, `status="CONTINUE"`, `total=20`, `registered=15`, `pending=15`, `blocked4xx=0`) — 기존 형제 캠페인 및 run ID 보존, 4xx 자동 재시도 0건.

## 참고 공식 문서 (`출처`)
- OpenAI Codex Hooks (`UserPromptSubmit`, `PreToolUse`, `additionalContext`, T1/T2): https://developers.openai.com/codex/hooks · https://github.com/openai/codex/issues/19385
- Devin CLI/Desktop Hooks & Standard SWE-2.1 Pricing (T1): https://docs.devin.ai/cli/extensibility/hooks/overview · https://docs.devin.ai/desktop/models
- Architecture Decision Record (`superseded` lifecycle, Martin Fowler, T2): https://martinfowler.com/bliki/ArchitectureDecisionRecord.html
