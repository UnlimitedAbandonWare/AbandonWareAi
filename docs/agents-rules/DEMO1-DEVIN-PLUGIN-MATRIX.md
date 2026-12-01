# DEMO1-DEVIN-PLUGIN-MATRIX (T1, 2026-11-17) — Devin 동적 플러그인/스킬 프로파일러

배경: 데빈 실행 빈도 증가 + 11/30까지 무제한 운용(사용자 지시 "최대치로 장착"). 획일적 스킬 나열 대신 작업 성격별로 최적화된 플러그인/스킬 번들을 자동 선정·주입한다.

도구 SSOT: `scripts/devin_plugin_profiler.py` — 이 문서의 매트릭스가 코드의 `SPECIALIZED_MODES`와 1:1 대응한다. 한쪽만 바꾸지 않는다.

## 사용법

```
python -B scripts/devin_plugin_profiler.py --purpose "<작업 목적>"
python -B scripts/devin_plugin_profiler.py --brief <브리프 파일 경로>
python -B scripts/devin_plugin_profiler.py --purpose "<t>" --json     # JSON 전체 매핑
python -B scripts/devin_plugin_profiler.py --purpose "<t>" --verify   # 검증 실패 시 exit 1
python -B scripts/devin_plugin_profiler.py --list-modes               # 모드 표만 출력
```

- `--brief`: 파일에서 `# OBJECTIVE`(또는 `objective:`·`목적:`) 블록을 우선 추출, 없으면 파일 본문(≤20000자)으로 점수화한다.
- 출력 `full_directive_header`: 베이스 18 + 선택 모드 특화 스킬(중복 제거)을 공백 결합 — 디스패치 헤더 태그 라인에 그대로 붙여 쓴다.

## [Core Stack] 표준 18개 베이스 프리셋 역할 매핑

모든 Devin 디스패치에 공통 장착. 모드 선택과 무관하게 항상 포함된다.

| 프리셋 태그 | 역할 |
|---|---|
| `@objective-executor` | 목표 실행 루프 구동(acceptance 추적) |
| `@demo1-devin-source-orchestrator` | 멀티심 소스 브리프 오케스트레이션 |
| `@demo1-vibe-max-agency` | 최대 자율성 바이브 실행 |
| `@demo1-core-request-router` | 요청 유형 1차 라우팅 |
| `@meta-rayban-display` | Meta Ray-Ban 디스플레이 도메인 진입 |
| `@demo1-meta-display-simple-caption` | 단순 캡션 출력 규약 |
| `@demo1-meta-display-resume` | 디스플레이 세션 재개 |
| `@frontend-display-debug` | 프런트엔드/디스플레이 디버깅 |
| `@demo1-conversate-hint-context` | 대화 힌트·맥락 주입 |
| `@demo1-evidence-debugging` | 증거 기반 디버깅 |
| `@demo1-repairing-from-live-evidence` | 라이브 증거 기반 복구 |
| `@rag-search-diagnosis` | RAG 검색 진단 |
| `@search-zero-result-recovery` | 검색 0건 복구 |
| `@safe-source-edit` | 안전 소스 편집 가드 |
| `@compile-verify-smoke` | 컴파일→검증→스모크 사이클 |
| `@start-rag-reload` | RAG 재기동·리로드 |
| `@positive-negative-neutral-judge` | 긍정/부정/중립 3자 판정 |
| `@SKILL.md` | 스킬 인덱스 진입점 |

## [Specialized Modules]

키워드 점수제: purpose/브리프 텍스트에서 모드별 키워드 히트 수를 계산해 최고점 모드를 장착한다. 동점이면 선언 순서(Mode-A 우선)로 결정, 전부 0점이면 Mode-A가 기본값이다(소스 변경이 가장 게이트가 무거우므로 보수적 기본값).

### Mode-A (Source Modification) — `source_modification`

소스 코드 수정·리팩토링·버그 수정·패치 적용.

- key skills: `@demo1-source-edit-three-way-preflight`, `@demo1-chat-deploy-verify`, `@demo1-core-request-router`
- tools (`tool_capability_registry` 실측 ID): `codex_safe_search`, `central_exec_coordinator`, `chat_patch_verify_cycle`
- keywords: source, refactor, patch, fix, edit, compile, java, code, 소스, 수정, 리팩토링, 패치, 버그, 구현
- 필수 게이트: 소스 쓰기 전 three-way preflight·lease, compile green 후에만 서버 재기동(FREE).

### Mode-B (Concurrency & Signals) — `concurrency_signal`

다중 에이전트 동시성·lease·파일 신호 검증.

- key skills: `@demo1-evidence-debugging`, `@demo1-devin-source-orchestrator`, `@awx-cooperative-verification`
- tools: `central_exec_coordinator`, `agy_fleet`, `devin_sub`
- keywords: signal, concurrency, concurrent, atomic, lease, parallel, race, 동시성, 신호, 병렬, 검증, 리스
- 주의: lease 충돌·dirty-overlap 시 HOLD — 재시도 대신 소유자 신호 확인.

### Mode-C (Architecture & Context) — `architecture_context`

아키텍처 문서화·ADR·맥락 정리·면접/철학 문서.

- key skills: `@agy-light-work`, `@demo1-long-think-goal-composer`, `@demo1-agy-report-review`
- tools: `doc_tier_check`, `codex_sol`, `deepwiki`
- keywords: adr, doc, docs, readme, architecture, design, 문서, 아키텍처, 설계, 면접, 철학, 정리

### Mode-D (High-Throughput Vibe) — `high_throughput_vibe`

자율 루프·Zero-Approval 가드레일·벤치마크/대량 처리. 성능 극대화 레인.

- key skills: `@demo1-devin-offload-orchestrator`, `@demo1-vibe-selfask-judge-auto`, `@demo1-core-request-router`
- tools: `agy_fleet`, `devin_swe_flash_max`, `codex_batch_exec`
- keywords: benchmark, bench, throughput, performance, perf, autonomous, vibe, batch, bulk, sweep, 벤치마크, 성능, 자율, 대량, 측정
- 가드레일: `DEMO1-TIMEOUT-AUTO-APPROVE`(30초 타임아웃 자동 승인), `DEMO1-NO-QUESTION-AUTO`(기본값 표로 결정·기록 후 계속), HOLD 목록 불변(.env/secrets 읽기·git 쓰기·401/403/429 재시도 금지).

### Aux Mode-E (Ledger Maintenance) — `ledger_maintenance`

작업대장·stale lock·journal 정리 유지보수 레인(구 `ledger_maintenance` 프로파일 호환).

- key skills: `@demo1-work-ledger`, `@demo1-lease-conflict-autoflow`
- tools: `central_exec_coordinator`, `work_journal`, `safe_edit`
- keywords: ledger, lock, stale, barrier, journal, checkpoint, 대장, 저널, 잠금, 정리

## 검증 명령

```
python -B scripts/devin_plugin_profiler.py --purpose "benchmark and refactor source" --verify
# 기대: Mode-A 선택(source·refactor 2점 = benchmark·bench 2점 동점 → 선언 순 Mode-A 우선), VERIFY: PASS
```

- `verify_matrix`: 베이스 프리셋 정확히 18개·중복 없음, Mode A~D 존재, 각 모드 `key_skills`가 실제 `.agents/skills/<name>/SKILL.md`에 존재, 각 모드 `recommended_plugins`가 `KNOWN_REAL_TOOLS` 실존 도구 ID인지 검증, 선택 모드 유효 — `--verify` 시 실패하면 exit 1.
- 변경 시 체크: 본 문서 표 ↔ `SPECIALIZED_MODES` 대응 유지, `--verify` PASS 확인 후 완료 주장.
