# DEMO1-CODEX-BG-EXEC-AND-REUSE — Codex Desktop 백그라운드 실행·재사용 전략 [uaw:codex-bg-exec-reuse]

> 2026-11-26 작성. UAW.txt `[uaw:strategy-selection]`의 관측→선택→실행→비교→반영
> 흐름을 Codex Desktop 도구 실행 레이어에 적용한 규칙 문서다. 대상은 제품 소스가
> 아니라 에이전트가 BAT/PS1/python 헬퍼를 띄우는 로컬 실행 경로다.

## 1. 관측 (Observe)

측정 기준선(2026-11-26 devin20 fleet 측정, 당시 스냅샷 값 — 현재 값은
`scripts/codex_desktop_efficiency_bench.py`의 `liveMeasurements.headlessReuse`
재측정이 정본이다):

- `scripts/*.py`의 subprocess spawn 사이트 492개 중 430개가 `CREATE_NO_WINDOW`
  없이 호출됐다 → 에이전트 턴마다 콘솔 창이 팝업돼 포커스 탈취·플래시가 발생.
- `scripts/*.ps1` + 루트 `*.bat`의 창 팝업 spawn 사이트 557개 중 328개가 숨김
  플래그(`-WindowStyle Hidden`, `start /b`, `/min`, `wShowWindow=0`) 없이 실행.
- 루트 BAT 42개 중 34개가 `CODEX_THREAD_ID` no-pause 가드를 놓쳐 자동화 실행에서
  `pause` 대기로 멈출 수 있었다.
- `scripts/bat_run_hook.cmd`는 BAT 1회 실행당 python을 최대 3회( newrun, begin
  append, end append )콜드 스폰했다 — 동일 파이썬 인터프리터 재기동 비용이
  호출마다 반복됐다.

## 2. 선택 (Select)

기존 경로와의 비교 대상은 세 가지다:

1. **숨김 스폰 표준**: `scripts/owned_windows_process.py`의
   `headless_popen_kwargs(detach=False)` — `CREATE_NO_WINDOW` +
   `STARTUPINFO(SW_HIDE)`를 한 군데서 제공한다. 파이프 캡처가 필요한 자식은
   `DETACHED_PROCESS`가 아니라 `CREATE_NO_WINDOW`만 쓴다(detach는 std 핸들을
   끊는다). 모듈 부재 시 인라인 폴백(`os.name == "nt"` → `creationflags`)으로
   fail-soft 한다 — `scripts/vibe_auto_approve.py`의 `_hidden_run_kwargs`
   패턴과 동일.
   근거 — `scripts/owned_windows_process.py:316`, `scripts/vibe_auto_approve.py:177`,
   `scripts/agent_scope_lease.py:180`
2. **실행 러너 재사용**: 생 `.bat`/`.ps1` 호출 대신 `scripts/dot_bat_run.py`
   (headless 기본, 타임아웃, UTF-8 가드, `--dedupe-sec` 재사용, per-run 로그 +
   `var/bat-runs/traces.jsonl` NDJSON 영수증, 비차단 알림 창)과
   `scripts/codex_batch_exec.py`(파일 slice/exists/hash N건을 in-process 1콜로)
   를 추천한다. `scripts/subagent_tool_dispatcher.py`는 raw BAT/CMD/PS1 선행
   명령을 헤드리스 러너 형태로 재작성해 내보낸다.
   근거 — `scripts/dot_bat_run.py:151`, `scripts/dot_bat_run.py:467`,
   `scripts/codex_batch_exec.py:63`, `scripts/subagent_tool_dispatcher.py`
   `_headless_wrap_cmd`
3. **부가 가드**: 새 루트 BAT에는 `CODEX_THREAD_ID` no-pause 가드를 넣는다
   (`if "%CODEX_THREAD_ID%"=="" pause` 패턴). 자식 환경에는 `AWX_HEADLESS=1`
   ·`AWX_NONINTERACTIVE=1`·`AWX_RAG_NO_PAUSE=1`을 심는다
   (`dot_bat_run.build_safe_env`, `scripts/dot_bat_run.py:127`).

## 3. 실행 (Execute)

- **Python subprocess 호출**: Windows에서 `subprocess.run/Popen`에
  `creationflags=CREATE_NO_WINDOW`(가능하면 `_owp.headless_popen_kwargs()`
  언패킹)를 붙인다. `input=`을 쓰는 호출에는 `stdin=DEVNULL`를 섞지 않는다
  (충돌로 ValueError).
- **BAT/CMD 호출**: `python -B scripts/dot_bat_run.py <bat-or-alias> [-- args...]`
  — `--` 뒤 인자는 BAT에 그대로 전달된다. 읽기 전용 status/verify BAT는
  `--dedupe-sec N`으로 신선 결과를 재사용해 재스폰을 줄인다. 디버그가 필요하면
  `--show-window`로만 콘솔을 연다.
- **PS1 호출**: `powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle
  Hidden -File <ps1>` 형태를 추천한다(dot_bat_run은 .bat/.cmd만 해석한다).
- **다중 파일 조사**: 반복 `Get-Content`/`Test-Path`/`Get-FileHash` 대신
  `python -B scripts/codex_batch_exec.py --slice <path:start:end> [--exists
  PATH ...] [--hashes PATH ...]` 1콜로 묶는다(시크릿 경로는 내부에서 차단).
- **훅·영수증 경로**: `bat_run_hook.cmd`류 훅에서 python 재스폰이 반복되면
  ledger 집계를 in-process(`bat_run_ledger.py` 함수 호출 또는
  `codex_batch_exec` 스타일 배치)로 옮기는 것을 우선 검토한다.

## 4. 비교 (Compare)

측정은 `python -B scripts/codex_desktop_efficiency_bench.py`의
`liveMeasurements.headlessReuse`가 담당한다 — 동일 스캔 규칙으로 기준선과
후보를 비교하고 미실행 항목은 NOT_RUN으로 남긴다:

- `winSpawnCoverage`: `scripts/*.py`의 subprocess spawn 사이트 대비
  CREATE_NO_WINDOW 커버리지(호출식 창 단위 검사, 헬퍼 언패킹 포함 인정).
  `baselineMissing=430` 대비 `deltaMissing`이 감소 방향이어야 개선이다.
- `psHideCoverage`: `scripts/*.ps1` + 루트 `*.bat`의 창 팝업 spawn 사이트
  (`Start-Process`/`start`) 대비 숨김 플래그 커버리지 + `codexThreadGuard`
  (루트 BAT의 `CODEX_THREAD_ID` 가드 수). `baselineMissing=328`·`guard
  baseline=34/42`와 비교.
- `inprocVsColdSpawnSpeedup`: in-process 슬라이스 읽기(`codex_batch_exec`
  `read_slice_entry`) 평균 ms 대 콜드 `python -B -c` 스폰 평균 ms의 배속.
- `traceLogReadiness`: `var/bat-runs/`·`logs/` 생성 가능, probe 쓰기 성공,
  `traces.jsonl` 최근 400행 윈도우 — `--dedupe-sec` 재사용의 전제 조건.

비교 결과가 엇갈리면 범위를 좁혀 재측정하고, 회귀하면 검증된 기준선(아래 §7
롤백)으로 복귀한다.

## 5. 반영 (Apply)

- **TraceFilter 정합 redaction**: 실행 영수증·트레이스에는 상관 ID·결과·
  지속시간만 남기고 공개 진단값에는 해시·redaction을 적용한다 — 앱의
  `main/java/com/example/lms/web/TraceFilter.java`(X-Request-Id/세션 헤더·
  쿠키 → MDC 상관 ID, 공개값 해시)와 같은 계약을 로컬 실행 로그에도 적용한다.
  `owned_windows_process._redact`가 token/secret 형태를 마스킹하고
  `dot_bat_run` 트레이스는 raw 출력 대신 tail·errorSummary만 기록한다.
  근거 — `main/java/com/example/lms/web/TraceFilter.java`,
  `scripts/owned_windows_process.py:302`, `scripts/dot_bat_run.py:345`
- **비차단 바이브 자동 승인 + 가시 알림 창**: 정상 자동화는 조용히 지나가고,
  `HOLD`/`ERROR`/`APPROVAL_SIGNAL` 이벤트만 구조화된 신호 행을 남기고
  비차단 가시 창을 하나 띄운다 — `vibe_auto_approve`의 130초 타임아웃 자동
  승인 정책·`SIGNAL_WINDOW_KINDS`와 `dot_bat_run.maybe_alert`가 같은 계약을
  공유한다. `AWX_SUPPRESS_UI_ALERTS=1`·`--no-alert`·`VIBE_SIGNAL_WINDOW=0`
  은 창만 끄고 트레이스는 남긴다(절대 차단 금지 — 대기로 멈추지 않는다).
  근거 — `scripts/vibe_auto_approve.py:78`, `scripts/dot_bat_run.py:313`
- **디스패치 반영**: `subagent_tool_dispatcher.py`의 `headlessExec` 필드가
  `batRunner`/`fileInspector`/`policy`/`wrapped`/`rawPreDebugCommand`를
  싣고, 3행 inject 블록의 `pre-debug:` 줄이 이미 헤드리스 형태다.
- **측정 반영**: bench의 `headlessReuse` 섹션을 주기적으로 실행해 커버리지
  추이를 기록한다. 지표가 내려가면 원인 파일(`topMissingFiles`)부터 고친다.

## 6. 유지 조건

- 새 스크립트의 subprocess 호출은 기본적으로 `_owp.headless_popen_kwargs()`
  또는 동등한 `CREATE_NO_WINDOW` 경로를 택한다 — 플래그 없는 생 spawn은
  감사 `missingSites`로 다시 잡힌다.
- 새 루트 BAT는 `CODEX_THREAD_ID` no-pause 가드를 포함한다.
- 사용자가 명시한 대화형 디버그(`--show-window`, 콘솔 직접 확인)만 창을 띄운다.

## 7. 롤백 (Rollback)

이 전략은 추천 계층이다 — 어떤 단계든 되돌려도 기존 경로는 그대로 동작한다:

1. `subagent_tool_dispatcher.py`의 `_headless_wrap_cmd` 반환을
   `return cmd, False`로 바꾸면 raw 명령 추천으로 즉시 복귀한다
   (`headlessExec` 필드는 참고용으로 남겨도 무방).
2. `_hidden_spawn_kwargs()`를 `{}` 반환으로 바꾸면 창 팝업이 있는 이전 spawn
   동작으로 돌아간다 — 기능 상실이 아니라 가시성 차이다.
3. `dot_bat_run` 경유가 특정 BAT에서 깨지면 그 BAT만 직접 `cmd /c`로 되돌리고
   `traces.jsonl`의 실패 행(`verdict=ERROR`, `errorSummary`)을 근거로 좁힌다.
4. 감사 지표 자체가 문제면 `headlessReuse` 섹션을 끄지 말고 baseline 상수를
   현재 측정값으로 재고정한다 — 지표 제거는 회귀 추적을 끊는다.
5. 임계값·타임아웃(예: gradlew `--timeout 900`)이 작으면 명령 행의 숫자만
   올린다 — 러너 구조는 유지한다.
