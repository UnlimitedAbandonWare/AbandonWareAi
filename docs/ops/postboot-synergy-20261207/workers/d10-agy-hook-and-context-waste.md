# d10 — Antigravity hook contradiction·context waste 분석

## 결론 (3줄 이내)
1. `1,791,401B` system message는 대부분 native `SYSTEM`(1,245,590B)이라 전체를 hook waste로 부르면 오류지만, `SYSTEM_SDK` 545,811B 안에 exact duplicate 주입 폐기물이 확실히 있다.
2. `hook_contradiction_records=80`은 10개 distinct hash뿐이고 최대 38회/파일 반복이다. 원인은 실행 판정 mismatch + prompt-hash/TTL 기반 억제의 한계이며, 현재 패치 후에도 completion identity는 같은 파일에서 3회 더 반복됐다.
3. `ULTRA_TEXT_HINT`는 09:23 KST 스냅샷 기준 Korean/Carbon/slash 계열을 상당히 보강했으나 hyphen·comma 형태와 `계정` false positive가 남았고, `port_conflict`는 “18180 정상 사용 중”을 여전히 충돌로 오탐한다.

## 검증된 근거

### 1) 실측 aggregate
- 명령: `python -B scripts/agy_desktop_session_patterns.py --days 7 --max-files 24 --max-bytes-per-file 1048576` (cache 미사용) → exit 0.
- 표본: registered 74, eligible 65, selected/read 24, bytes_read 18,596,526, files_cut 14, user_steps 13.
- system message: 1,352 records / **1,791,401B**, share 0.0963. ephemeral record는 0이다.
- hook contradiction: **80**, checkpoint compaction 17. 세부 수치와 input SHA는 `var/postboot-synergy-20261207/workers/d10-agy-hook-and-context-waste/summary.json`의 `empiricalObservations`에 있다.

### 2) 1.79MB의 반례 — 전부 hook waste는 아니다
- source split: `SYSTEM` 504 records / 1,245,590B / 22 files, `SYSTEM_SDK` 848 records / 545,811B / 24 files.
- 집계기는 `source`나 `created_at`, producer hook id를 나누지 않고 raw line byte만 더한다: `scripts/agy_desktop_session_patterns.py:268-278`, `:449-453`.
- 따라서 “1.72-1.79MB = Antigravity hook 낭비”는 부정확하다. 다만 SDK 절반 내 exact duplicate는 실제 폐기물이다.

### 3) 반복은 실제이며 매우 강하다
- same-file duplicate excess: completion identity 226, yield 230, auto_trigger 89, ultra 86.
- yield는 241 records / 157,068B, 한 파일에서 같은 hash 최대 158회다.
- completion identity는 251 records / 140,110B, 한 파일 같은 hash 최대 28회다.
- 80 contradiction은 모두 `SYSTEM_SDK`; 날짜는 2026-12-05 48건, 2026-12-06 32건. distinct hash는 10개, 최대 그룹은 38회/24,206B다.

### 4) 원인 체인 — 측정·실행·dedupe가 어긋남
- 측정기는 orchestrator intent 이후 `yield to Codex`/`handoff_only=true`만 본다: `scripts/agy_desktop_session_patterns.py:59-62`, `:273-278`. intent는 한 번 true가 되면 리셋되지 않아 후속 정당한 handoff도 contradiction처럼 셀 수 있다.
- 실행기는 현재 quote/negation-aware custom matcher를 쓴다: `scripts/agy_fleet_hook.py:74-112`. 그러나 측정기 intent regex와 다르므로 Carbon/SOL-N 문구의 numerator/denominator가 어긋난다.
- `_session_once_reserved`는 slot+prompt hash만 보고 transcript 검증 실패 시 False(중복 아님)로 fail-open한다: `scripts/agy_fleet_hook.py:294-319`.
- TTL dedupe는 `namespace:session:turn_key`의 수초 창이다: `scripts/awx_auto_trigger_engine.py:719-772`. invocation이 바뀌거나 몇 분이 지나면 같은 내용을 다시 주입할 수 있다.

### 5) ULTRA probe
- PASS positive: `Antigravity Desktop 지휘서`, `Carbon 중심으로 SOL-5 Devin-20 배정`, `SOL-5 / Devin-20`, `SOL 6.2 5개와 Devin 20개 배정`, `주력 지휘 모델 Carbon 중심으로 SOL 6.2 5개, Devin 20개 운용`.
- PASS negative: quoted/번역/설명만/만들지 마/도움말 계정 읽기/`배정하지 마`.
- 남은 miss: `SOL-5-Devin-20`, `SOL-2, Devin-20` → `_ultra_all_rounder_active` false.
- 남은 false positive: `SOL-5 / Devin-20 계정` → true.
- 앵커: `scripts/agy_fleet_hook.py:74-113`, `:191-202`.

### 6) port_conflict probe와 18180
- PASS: `EADDRINUSE`, `BindException ... port 18190`, `포트 18190 충돌`, `port 18180 is in use`, `포트 18180 충돌 없음, 포트 18190 충돌`은 각각 발화하고 포트 선택도 맞다.
- PASS negative: `충돌 없음`, `health HTTP 200`, `conflict: none`, `EADDRINUSE 없음`, `no EADDRINUSE observed`, `port 18180 is not in use`.
- FAIL counterexample: `포트 18180 사용 중, health HTTP 200`, `포트 18180 정상 사용 중`, `포트 18180 이미 열려 있음` 모두 `port_conflict` 발화.
- 실측 힌트: 한 파일에서 18180 힌트 6회, 같은 hash 1개, 모두 2026-12-05. 현재 18180은 TCP 연결 true, `/chat` HTTP 200, `/actuator/health` 404다.
- 앵커: `scripts/awx_auto_trigger_engine.py:67-80`, `:146-178`, `:563-569`.

### 7) hook 배선
- `.agents/hooks.json:4-9`는 managed-pre, `:24-29`는 task-completion agy-intake를 같은 PreInvocation에 둔다. Stop에는 3개 프로세스가 더 있다: `:31-45`.
- plugin SessionStart는 `agy_fleet_hook.py` 배너를 주입한다: `.agents/plugins/demo1-agy-fleet-orchestrator/hooks.json:2-8`, `scripts/agy_fleet_hook.py:457-493`.
- task-completion identity는 systemMessage로 반환한다: `scripts/task_completion_gate.py:268-274`. managed-pre와 별도 프로세스/별도 dedupe 진입이다.

## NOT_RUN / 미확인
- Gradle/test suite: 브리프의 분석 모드상 NOT_RUN. synthetic import probe만 실행했다.
- 최신 09:21/09:23 스냅샷 이후 contradiction 재발 여부: NOT_RUN(표본 부족). 12-07 도달 파일 1개, post-patch explicit user input 0. 다만 completion identity는 09:08 패치 iteration 이후 00:12:26/00:17:56/00:19:34 UTC 3회 반복이 확인됐다.
- exact model token 비용: NOT_RUN. JSONL bytes는 prompt token이 아니다.
- 2026-12-05 힌트 발생 순간의 18180 health: NOT_RUN. 현재 UP(`/chat` 200)와 과거 건강 상태를 직접 연결하는 evidence는 없다.

## 권고 (상세는 summary.json)
1. analyzer에 source/day/hash/producer split과 duplicate excess를 추가한다.
2. yield/default/ultra/completion identity를 prompt hash가 아니라 conversation+turn+message-class content idempotency로 바꾼다.
3. ULTRA compact hyphen/comma는 imperative 또는 commander metadata가 있을 때만 인정하고 `계정` 반례를 막는다.
4. port_conflict는 hard bind/명시 conflict로 제한하고 정상 사용 중·health 200·live owner 확인 시 suppress한다. unknown port를 자동 18180으로 바꾸지 않는다.

## 스냅샷 drift 메모
- 분석 중 두 스크립트가 여러 번 바뀌었다. 최종 probe는 `agy_fleet_hook.py` sha256 `a6bfbe3c...`, `awx_auto_trigger_engine.py` sha256 `d09be790...` 기준이며, 열거한 positive/negative/counterexample 결과는 직전 스냅샷과 동일했다.
5. PreInvocation managed-pre + agy-intake를 merge하거나 lock namespace를 분리하고 SessionStart env probe를 30-60초 공유 캐시로 묶는다.
