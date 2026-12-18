# DEMO1-CODEX-MODEL-STAMINA-ORCHESTRATION (2026-12-13, Codex Desktop SSOT)

Codex Desktop 활성 모델에 따라 지휘·위임·스태미나·컨텍스트 전략을 자동 분리하고,
SOL 6.2가 주도하는 캠페인에서만 `SOL 6.2 (<=20)` + `Devin (<=5)` 풀을 의존성·가용량·파일 비겹침·ROI 기준으로 동적 배정한다. 일반 기준선과 Astra 배정은 §5와 SWE21/SOL 정책을 따른다.
단일 정본 정책 엔진: `scripts/codex_model_stamina_policy.py` · 홈 동기화: `scripts/sync_codex_model_stamina_home.py`.

## 1. 모델별 차등 운영 전략

| 구분 | Codex 6.3 Astra (`gpt-6.3-astra`) | SOL 6.2 (`gpt-6.2-sol`) | 미식별 (`UNIDENTIFIED`) |
|---|---|---|---|
| 전략 ID | `ASTRA_COMMAND_DELEGATION` | `SOL62_FULL_LOAD` | `UNIDENTIFIED_CONSERVATIVE` |
| 운영 방향 | 지휘·위임 중심 (핵심 판단 집중) | 성능 극대화 풀로드 (`astraConservationIsolated=True`) | 보수적 유지 (임의 모델 추정 금지) |
| 직접 작업 | 설계·우선순위·충돌 해결·최종 통합 | 직접 소스 분석·구현·다각도 반례 검증 적극 수행 | 좁은 안전 범위 확인만 |
| 하위 에이전트 | 비핵심 탐색·구현·테스트·조사 적극 위임 (`gpt-6.2-sol` / `swe-2-1-max`) | 병렬 교차 검증·적대적 반례 탐색 적극 활용 (ROI 필터 적용) | 대규모 팬아웃 보류 |
| 컨텍스트 한도 | 창 `272k` → 자동 압축 `160k` (`CONSERVE`/`CRITICAL` `144k`) | 창 `500k` → 자동 압축 `372k` (Astra 절약 제한 미적용) | 런타임 기본값 유지 |
| 추론 노력도 | `NORMAL`: `medium`/`high` (`ultra`는 결정적 난제만), `CRITICAL(>=80%)`: `low`/`high` | `high`/`ultra` 적극 활성 (단순 기계적 작업만 `medium`/`low`) | `medium` |
| 재분석 방지 | 3-Pack(`<=1200`자) + `postimageSha256` 디스크 일치 시 원시 파일 재열람 생략 | 동일 3-Pack 영수증으로 독립 검증 결과 인수 | 직접 검증 후 채택 |

## 2. 활성 모델 식별 및 추정 금지 불변식

- 식별 우선순위: (1) 검증된 런타임 인자(`runtime-verified`), (2) 훅 stdin `event.model`, (3) `event.transcript_path` 또는 정확한 `session_id`에 바인딩된 `rollout-*-<session_id>.jsonl` 말미의 `turn_context.model` + `token_count.rate_limits`.
- 위 런타임/세션 신호가 없으면 `config.toml` 기본값이나 최신 `mtime` 파일로 활성 모델을 **절대 추측하지 않고** `UNIDENTIFIED_CONSERVATIVE`로 동작한다.
- `.codex/hooks.json`의 `SessionStart` + `UserPromptSubmit` (`codex_turn_start_cli.py --hook ...`)가 매 턴 활성 모델에 맞는 `stamina:` 지침을 1197B 와이어 예산 내에 자동 주입한다.

## 3. 공급자 독립성 및 실질 절감 판정 규칙

- `gpt-6.3-astra`와 `gpt-6.2-sol`은 동일한 OpenAI Codex 주간 한도(`rate_limits.limit_id="codex"`)를 공유한다.
- **Devin (`swe-2-1-max` Standard Free)** 은 독립된 Cognition 풀을 사용하므로 OpenAI `codex` 주간 한도를 소모하지 않는다 (`ASTRA_COMMAND_DELEGATION`에서 우선 오프로드 대상).
- 위임 건수 자체는 사용량 절감의 증거가 아니다. 부모 스레드의 누적 컨텍스트 재과금을 피하고 `부모 절감분 > 하위 SOL 소모 합계`가 검증되거나 독립 공급자(`Devin Free`)로 오프로드한 경우에만 실질 절감으로 인정하며, 미관측 실사용 수치는 `NOT_OBSERVED`로 둔다.

## 4. 3-Pack 위임·수거 계약 및 중단 복구

- 발신 패킷(`<=2000`자): 목표 1문장 + 파일 범위 + 확인된 사실 + 금지 제약 + 검증 명령만 전달(전체 대화·원시 로그 첨부 금지).
- 수신 3-Pack(`<=1200`자): (1) 결론 `<=3`줄, (2) `file:line` 또는 실행 영수증 + `postimageSha256`, (3) 핵심 diff/에러 `<=10`줄.
- 서브에이전트 상속 방지: `.codex/config.toml` 및 `~/.codex/config.toml` `[agents]`에 `default_subagent_model = "gpt-6.2-sol"` (`medium`)과 `.codex/agents/sol62_{fast_scout,architect,implementer,deep_challenger}.toml`, `assist_*.toml` 모델 핀을 유지한다.
- 세션 중단/압축 복구: `work_journal.py handoff --resume-card RESUME.md` + `continuity_handoff.filter_remaining_acceptance` + `PreCompact`/`PostCompact`/`SessionStart(resume)` 훅으로 완료된 검증 영수증(`baseCommit`+`postimageSha256`)은 재사용하고 미완료 항목만 이어서 실행한다.

## 5. Desktop에서 배정 및 재개할 때 우선 적용할 정정 (2026-12-14)

- **역할 수와 동시 실행 수**. §1과 도입부의 20/5는 SOL 캠페인에 적용한다. `scripts/codex_model_stamina_policy.py:60`에서 Astra는 SOL 5·Devin 20, SOL은 SOL 20·Devin 5까지 계획한다. 미식별 시 자동 배정을 보류한다. 사용자 상한, 파일 리스, 호스트 슬롯 및 현재 Free 자격이 실제 실행을 제한한다. Antigravity의 Carbon·Hydrogen·Neon에는 이 표를 적용하지 않는다.
- **압축 시점**. §1의 160k·144k·372k와 훅의 `target`은 내부 권고값이다. `scripts/sync_codex_model_stamina_home.py:31`의 정적 설정 180k와 구별한다. §2의 훅 등록만으로 실행을 확정하지 않는다. 해당 턴의 모델·유효 창·실제 압축 설정과 이벤트를 각각 확인한다. 공급자 한도와 사용량 절감률은 별도 근거가 필요하다.
- **재개 순서**. 같은 작업 ID의 `runId`와 현재 상태·수락 결과를 먼저 조회한다. `allocate`의 `retainedRunIds`는 원래 ID로 결과를 회수한다. `overflowTaskIds`는 재출격 목록으로 쓰지 않는다. 현재 실행과 충돌하지 않는 동일 계약·원본·결과 해시의 `DIRECT_REUSE`만 선행 조건을 충족한다. 미완료 의존성은 대기하고, 편집 전 소유권·Git 잠금·변경 지문을 다시 확인한다.
