# D08 증분 동기화·재처리 조건 분석

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 서버 재시작 0, git write 0

> 결론: 입력이 그대로여도 `sync`는 JSON 해시와 JSON/DOC/RULE 세 출력 mtime을 매번 갱신하므로 파일 변경 기반 watcher·rule reload가 있으면 중복 작업 신호로 오인될 수 있다.
> `full` 모드도 이전 인덱스를 재사용해 강제 재처리 경로가 없고, 스캔 중 쓰기·보존된 mtime은 stale 세션을 남길 수 있다.
> 단일 파일 교체는 원자적이지만 3개 출력 파일의 세대 원자성과 crash durability는 없다.

## 검증한 근거

| 근거 | 결과 | 명령/앵커 |
|---|---|---|
| 기존 회귀 테스트 | `IncrementalSyncTests` 4/4 pass | `python -B -m unittest scripts.test_grokbot_memory_kit.IncrementalSyncTests` -> exit 0 |
| 실제 인덱스 읽기 | 164 sessions/19 topics/25 prompts, duplicate session id 0, duplicate prompt row 0, 핵심 필드 누락 0 | stdin `python -B -` live-index count -> exit 0; `data/agent-handoff/grokbot/sessions_index.json` sha256 `10ebaa6f82d8d2e7bccb2a75f468967e6de26f932bafaaf1472f7fd2fc2232f8` |
| 무변경 갱신 | full 2회차 `changed=0,reused=3`, incremental `changed=0,reused=3`; JSON sha는 두 비교 모두 변경, 세 출력 mtime은 6/6 비교에서 증가 | stdin `python -B -` fixture matrix -> exit 0; `scripts/grok_to_agy_memory_bridge.py:329`, `:518`, `:524`, `:530` |
| full 재사용 | full 모드도 같은 reuse 조건을 타서 강제 재처리가 아님 | `scripts/grok_to_agy_memory_bridge.py:151`, `:487-490` |
| 스캔 중 쓰기 반례 | mutation mtime <= first `generatedAtUtc`가 확인됐지만 즉시 full과 `--window-hours 0`은 stale 유지, 24h 창은 `changed=1,reused=2`로 교정 | stdin `python -B -` watermark race -> exit 0; `scripts/grok_to_agy_memory_bridge.py:139`, `:151`, `:329` |
| backdated mtime 반례 | 내용 변경 후 mtime을 48시간 전으로 되돌리면 incremental/full 모두 `changed=0,reused=3`, 이전 prompt 유지; fresh mtime은 `changed=1,reused=2` | stdin `python -B -` fixture matrix -> exit 0; `scripts/grok_to_agy_memory_bridge.py:103-116`, `:151` |
| 단일 파일 writer positive | 20/20 payload 정확, temp 잔여 0 | stdin `python -B -` fixture matrix -> exit 0; `scripts/grok_to_agy_memory_bridge.py:303-323` |
| 다중 출력 실패 반례 | DOC 실패 주입 시 JSON은 mutation을 포함한 새 세대, DOC/RULE은 구세대 유지 | stdin `python -B -` fixture matrix -> exit 0; `scripts/grok_to_agy_memory_bridge.py:518`, `:524`, `:530` |
| missing-root positive | sessions root 부재 시 `indexPreserved=true`, 세 출력 mtime 불변 | stdin `python -B -` missing-root control -> exit 0; `scripts/grok_to_agy_memory_bridge.py:471-480` |
| 중복 prompt | 같은 row 2개+다른 row 1개 입력 시 indexedRows=3, exactDuplicateExtraRows=1 | stdin `python -B -` fixture matrix -> exit 0; `scripts/grok_to_agy_memory_bridge.py:274`, `:340`, `scripts/agent_signal_digest.py:216-220` |
| always-on 연결 | 생성 규칙은 `trigger: always_on`이고 `Synced:` 시각/건수를 가진다 | `.agents/rules/grokbot-session-memory.md:1-7`, `scripts/grok_to_agy_memory_bridge.py:428-448` |
| anchor 검증 | 지정 marker 24/24 verified, `schemaVersion` occurrence 1/validation 0, `hashlib`/`sha256`/`fingerprint`/`fsync` occurrence 0 | stdin `python -B -` static anchor verifier -> exit 0 |

## 긍정 / 한계 / 반례

- 긍정: `_write_text_atomic()`은 같은 디렉터리 temp + `os.replace`라서 단일 파일의 reader-visible partial write는 막는 구조다 (`scripts/grok_to_agy_memory_bridge.py:307-318`).
- 긍정: sessions root가 사라지면 기존 index/doc/rule을 덮어쓰지 않는다 (`scripts/grok_to_agy_memory_bridge.py:471-480`).
- 한계: 파일 `fsync`가 0건이라 crash durability는 보장하지 않는다. replace 성공 후 무조건 `os.unlink(tmp)`를 호출해 재사용된 temp 이름을 지울 수 있는 counterexample도 재현했다 (`scripts/grok_to_agy_memory_bridge.py:319-323`).
- 한계: scoped consumer에서는 prompt를 자동 task로 만드는 경로를 확인하지 못했다. `agent_signal_digest`는 최근 ask를 표시만 한다 (`scripts/agent_signal_digest.py:303-305`). 따라서 중복 작업은 confirmed live incident가 아니라 재발 가능 메커니즘이다.
- 반례: mtime 보존/되돌림, 스캔 중 쓰기, schema/extraction logic 변경은 현재 reuse 조건이 감지하지 못한다.

## 실행 가능한 발견

1. `incremental=False`에서는 `prev_index=None`을 넘기거나 명시 `--force-reprocess`를 추가해 full이 실제 전량 재스캔이 되게 한다.
2. 전역 `generatedAtUtc` high-water mark 대신 scan-start watermark와 세션별 `mtime_ns+size+sha256` 또는 extraction version을 저장한다. 최소한 schema/extraction version 불일치는 무조건 재스캔한다.
3. always-on rule과 DOC에서 wall-clock sync 시각을 분리하고, semantic bytes가 같으면 replace를 건너뛴다. JSON은 진단 시각을 별도 sidecar/manifest로 분리하거나 content digest 비교 후에만 갱신한다.
4. JSON/DOC/RULE에 같은 `syncGenerationId`를 넣고 마지막 commit pointer를 원자적으로 갱신한다. 최소한 machine index JSON을 마지막에 써서 mixed generation 소비를 줄인다.
5. `_write_text_atomic`에 파일/디렉터리 fsync와 `replaced` flag를 추가해 성공 후 unlink를 하지 않는다.
6. prompt row에는 stable row hash와 processed cursor/semantic task key를 둬서 같은 ask가 반복 표시돼도 active task가 중복 생성되지 않게 한다.

## 실행하지 않은 항목(NOT_RUN)

- 실제 `~/.grok` 대상 `sync` 실행: live 산출물(`.agents/rules`, docs, data index)을 덮어쓰므로 분석 전용 지시 범위상 NOT_RUN.
- `.agents/hooks.json` 및 watcher 구성 열람: 외래/보호 파일이라 NOT_RUN. 따라서 실제 hook이 memory mtime을 task trigger로 쓰는지는 미확인이다.
- OS crash 중 durability, 실제 다중 프로세스 temp-name 충돌: NOT_RUN. 대신 주입 실험으로 논리 반례만 확인했다.
- Gradle, 전체 테스트 스위트, 서버 재시작, live `/chat`, 유료 외부 API, git write: 지시서 범위 밖 NOT_RUN.

상세 수치와 JSON 원본: `var/agy-skill-mem-git-20261206/workers/d08-idempotent-refresh-and-reprocess/summary.json`
