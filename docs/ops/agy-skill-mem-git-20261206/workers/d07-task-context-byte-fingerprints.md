# D07 `task_context.py` byte-fingerprint 감사

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

> 결론: 같은 `HEAD`·branch에서 tracked 파일 바이트만 바뀌어도 `require_current_checkout()`가 재캡처 후 exact 비교로 `checkout-STALE`(code 10)을 낸다.
> `capture_checkout()`은 잠금이 아니라 시점 해시 묶음이므로 사용 직전 `require` 재검증이 필요하다.
> checkout 경로는 좁은 allowlist이고, `binding()`은 더 넓은 safe-path 현재성 검사이므로 둘을 혼동하면 안 된다.

## 검증한 근거

| 근거 | 결과 | 명령/앵커 |
|---|---|---|
| 기존 same-HEAD 회귀 테스트 | 3/3 pass, failures 0, errors 0 | `python -B -m unittest scripts.test_task_context_handoff.HandoffMetadataTests.test_same_head_drift_blocks_import_and_preserves_last_projection scripts.test_task_context_handoff.HandoffMetadataTests.test_uaw_checkout_binding_detects_same_head_drift scripts.test_task_context_handoff.HandoffMetadataTests.test_stale_branch_and_unsafe_scope_are_rejected` -> exit 0 |
| 실제 repo 읽기 전용 capture | `scripts/task_context.py` capture 후 require 통과 | stdin `python -B -` -> exit 0; HEAD `877b779f93aa5cf890aa97a87127e5dc834c1c67`, sha256 prefix `41163cfd6567cfee` |
| synthetic same-HEAD mutation | 단일 파일·다중 파일 각각 code 10, 복원 후 pass | stdin `python -B -` -> exit 0; fake git calls 58, capture당 6 |
| checkout path matrix | positive 8/8 accepted, counterexample 19/19 rejected, unexpected accept 0 | stdin `python -B -` -> exit 0 |
| negative controls | untracked/symlink index mode/nonzero stage/2MiB 초과 4/4 reject | stdin `python -B -` -> exit 0 |
| 구현 앵커 | 경로 정규식·개수/크기·tracked mode·byte hash·exact require 확인 | `scripts/task_context.py:29-38`, `scripts/task_context.py:174-181`, `scripts/task_context.py:199-215`, `scripts/task_context.py:218-248`, `scripts/task_context.py:251-258` |
| 기존 테스트 앵커 | same-HEAD drift, UAW, unsafe scope 회귀 존재 | `scripts/test_task_context_handoff.py:192-243` |

상세 수치와 JSON 원본: `var/agy-skill-mem-git-20261206/workers/d07-task-context-byte-fingerprints/summary.json`

## 정확한 path/scope 제약

1. 허용 checkout 경로는 `scripts/`, `main/java/`, `src/test/`, `docs/` 아래 `.py/.java/.js/.mjs/.cjs/.ts/.md`, exact case `UAW.txt`, `.agents/skills/<one-slug>/SKILL.md`, `.agents/rules/<one-file>.md`다 (`scripts/task_context.py:29-34`).
2. 전역 제약은 1-16개, 각 200자 이하, casefold 중복 없음이며 모든 segment에서 `secret|credential|token|password|private_key` substring이 금지된다 (`scripts/task_context.py:37`, `scripts/task_context.py:174-181`).
3. git 제약은 root==toplevel, 위험한 `GIT_*` namespace override 부재, injected config는 `credential.*`/`http.*`/`safe.directory`만, portable HEAD/branch다 (`scripts/task_context.py:218-235`, `scripts/task_context.py:191-196`).
4. 대상은 `git ls-files --stage`에서 정확히 요청 집합만 mode `100644/100755`, stage `0`인 regular file이어야 한다. untracked, symlink mode `120000`, conflict stage는 거부다 (`scripts/task_context.py:237-241`).
5. 파일은 root 내부 regular file, 2MiB 이하, symlink/reparse chain 없음, read 전후 size/mtime_ns 안정, raw bytes SHA-256이다 (`scripts/task_context.py:38`, `scripts/task_context.py:199-215`).
6. `require_current_checkout()`은 expected key 집합 `{head,branch,files}`, target/file set 일치, 64자 hash 형식을 검증한 뒤 `capture_checkout()` 결과 전체가 다르면 code 10이다 (`scripts/task_context.py:251-258`).

## 긍정 / 한계 / 반례

- 긍정: 같은 `HEAD`에서 byte만 변경해도 hash가 바뀌고 code 10으로 탐지됐다. 원래 바이트 복원 후 같은 expected가 다시 통과했다.
- 긍정: 두 파일 중 하나만 바뀌어도 exact dict 비교가 실패했다.
- 한계: capture는 다중 파일 freeze나 파일시스템 잠금이 아니다. publish/relay처럼 사용 직전 재검증(`scripts/task_context.py:697-701`, `scripts/task_context.py:723-725`, `scripts/task_context.py:814-846`)을 유지해야 한다.
- 한계: byte-exact 비교이므로 newline/encoding/format-only 변경도 drift다.
- 반례: `notes/plain.txt` 같은 checkout 비허용 경로도 `binding()`에서는 true/false 평가가 가능했다. 이는 broader safe-path receipt/checkpoint 현재성 검사이지 checkout 승인이 아니다 (`scripts/task_context.py:123-136`).
- 반례: invalid expected hash와 `.env` 보호 경로는 `binding()`에서 false가 아니라 `currentApplicable=null`이었다.

## 실행하지 않은 항목(NOT_RUN)

- 실제 repo tracked 파일을 수정·복원하는 drift 실험: 제품 소스 diff 0 경계 때문에 NOT_RUN.
- Gradle, 전체 테스트 스위트, 서버 재시작, live `/chat`, 유료 외부 API: 지시서 범위 밖 NOT_RUN.
- git add/commit/push/fetch/pull/checkout/reset 등 git write: 금지로 NOT_RUN.
- Windows filesystem symlink fixture: 권한/쓰기 경계상 생성하지 않고 git index mode `120000` synthetic control로 대체.

## 실행 가능한 발견

1. `capture` 결과를 장기 freshness 증거로 재사용하지 말고 모든 신뢰 경계에서 `require_current_checkout()`을 다시 호출한다.
2. `.agents/**/*.md` 같은 재귀 확장을 하지 말고, 필요하면 positive/negative matrix를 먼저 갱신해 현재 1단계 skill/rule 제약을 보존한다.
3. 문서와 호출부에서 `binding()`과 checkout declaration을 구분한다. `binding()=true`를 tracked checkout 적합성으로 해석하지 않는다.
4. drift는 영구 손상이 아니라 현재 바이트 불일치이므로 복원 후 FRESH 가능성을 보고서에 유지한다.
