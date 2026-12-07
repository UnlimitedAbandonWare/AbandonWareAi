# D01 Boot DAG/drop-in audit — startup/post-boot 포트·중복 선언

## 결론 (3줄)
1. `11438` 충돌은 오타가 아니라 Rule Breaker의 복합 readiness 의도에서 나왔지만, exclusive port schema와 unified Ollama 소유 계약에 동시에 어긋난 실제 SSOT 결함이다.
2. `rulecheck-autolaunch` 중복은 runtime 이중 실행이 아니라 `startup_manifest` 사각지대를 메우던 `startup.d` projection이 남아 drift한 결함이다.
3. 최소 수정은 `11438`을 Rule Breaker 단일 소유로 확정하고, rulecheck는 post-boot runtime canonical을 유지한 채 manifest 선언만 `startup.json`으로 흡수하는 것이다.

## 검증된 근거

### 계수·동작 (실행 근거)
- `python -B scripts/startup_manifest.py --compact` → exit 0, errors=0, services=33, executionOrder active=27. 단 sources는 `configs/startup.json` + `configs/startup.d/rulecheck-autolaunch.json` 2개뿐이라 `post-boot.d`를 보지 않는다.
- `audit_dropin_manifests` inline 실행 → exit 0, `alwaysOn=6`, `onDemand=8`, `portCollisions=1`, `duplicateServiceDeclarations=1`, Antigravity violations=0.
- first-win simulation → raw extracted=15, accepted=14, skipped duplicate=1; `rulecheck-autolaunch`는 `configs/post-boot.d/desktop-helpers.json`에서 채택되고 `configs/startup.d/rulecheck-autolaunch.json`은 skip된다.
- `load_manifest_dropins(root, default_specs())` → base=10, dropin=14, merged=23. `Ollama-11438 observeOnly=True`, `rule-breaker observeOnly=False`, `rulecheck-autolaunch observeOnly=True`.
- read-only live probe → `18290` node.exe PID 24264, `11438` ollama.exe PID 13296, `11437` ollama.exe PID 19560. `C:/AbandonWare/rule-breaker/var/logs/ollama-neutral.pid:1`도 `13296`이다.

### 파일 앵커
- 충돌 선언: `configs/post-boot.d/rule-breaker.json:3-11` vs `configs/post-boot.d/ollama.json:14-18`, `:56-67`, `:101-116`.
- validator 사각지대: `scripts/startup_manifest.py:426-444`는 `startup.d`만 읽고, `:525-543`은 active port ownership conflict를 오류로 정의한다.
- runtime first-win: `scripts/post_boot_recover.py:256-287`; mixed endpoint ownerManaged 변환은 `:122-125`, observe-only 판정은 `:219-224`다.
- 복합 readiness 동기: generic TCP probe는 선언 포트 전부가 열려야 healthy다(`scripts/post_boot_recover.py:1433-1436`). 현재 `healthUrl`은 파싱되지 않는다(`configs/post-boot.d/rule-breaker.json:9`, `scripts/post_boot_recover.py:186-197`).
- 의도성/반례: overlap fixture가 exact triple을 고정한다(`scripts/test_post_boot_recover_hardening.py:58-84`).
- Rule Breaker GPU 계약: `rule-breaker/ops/start-ollama-gpu.ps1:10-21`, `:80-98`, `:120-155`.
- unified 11438 계약 부재: `C:/Users/nninn/AppData/Local/Ollama/Start-OllamaUnifiedEndpoints.ps1:11-14`에는 `11438` GPU mapping이 없고 env는 `:61-68`에서만 조건부 설정된다.
- rulecheck 두 선언: `configs/post-boot.d/desktop-helpers.json:192-267`과 `configs/startup.d/rulecheck-autolaunch.json:6-80`. helper launcher는 post-boot copy를 우선한다(`scripts/post_boot_helpers.ps1:574-595`).
- drift: post-boot copy만 `readinessProbeHint`를 가진다(empirical diff exit 0); sha256은 각각 `3bb5e7e1…36ac` / `1adfce2f…35ec4`.

## 정확한 최소 수정 제안

### 1. `11438`: Rule Breaker 단일 소유로 확정
1. `configs/post-boot.d/ollama.json`에서 top-level `ports`의 `11438`, `selection.onDemandPorts`의 `11438`, endpoint object `Ollama-11438`을 제거한다.
2. `configs/startup.json`의 `ollama-gpu-11438` object(현재 `:917-966`)를 retire/delete한다.
3. ops 동기화로 `C:/Users/nninn/AppData/Local/Ollama/Start-OllamaUnifiedEndpoints.ps1:1-4`의 ValidateSet/default에서도 `11438`을 제거한다.
4. `configs/post-boot.d/rule-breaker.json`의 `[18290,11437,11438]`은 이번 최소 패치에서는 유지한다. `/health` JSON `ready` 판정을 recovery가 배우기 전에 줄이면 branch-down 상태를 `ATTACHED`로 오인한다.

### 2. `rulecheck-autolaunch`: runtime canonical 유지 + manifest 흡수
1. `configs/post-boot.d/desktop-helpers.json`은 그대로 둔다.
2. 그 안의 rulecheck object(`readinessProbeHint` 포함)를 `configs/startup.json`의 `mouse-nudge` 다음 service로 이식한다.
3. 같은 patch에서만 `configs/startup.d/rulecheck-autolaunch.json`을 삭제한다. 단독 삭제는 manifest `services 33→32`, active `27→26` 회귀라서 금지다.

## NOT_RUN / 해석 경계
- Gradle, 전체 test suite, config 실패치, 서버/Ollama/Rule Breaker restart, Scheduled Task mutation: brief의 analysis/evidence mode라 실행하지 않음.
- secret/env/auth 파일 열람 0건, git write 0건, live process mutation 0건.
- 위 최소 수정은 제안이다. 이번 run에서는 허용된 report/summary 외 repo config를 변경하지 않았다.

machine-readable 원본: `var/postboot-synergy-20261207/workers/d01-boot-dag-and-dropins/summary.json`.
