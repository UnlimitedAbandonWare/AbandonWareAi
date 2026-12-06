# SOL-04 — Wave-2 성능·복구·레거시 경로 고도화 검토

**판정: 세 수정 지점의 최소 변경안은 특정되었지만, 런처 교체·graceful 인자 추가·파일 잠금만으로 전체 수락 조건이 충족되지는 않습니다.** Wave-2에는 DEV 중지 의사의 지속성, 잠금 순서, 조회 실패와 실제 부재의 구분, 세대가 바뀐 비동기 결과의 폐기, 동일 조건의 짝지은 계량 계약이 함께 필요합니다.

이번 산출물은 **읽기 전용 기술 검토 및 패치·검증 계약**입니다. 파일 수정·생성, 서비스 종료·기동, 예약 작업 삭제·비활성화는 수행하지 않았습니다. 추가 도구 호출 없이 이미 확보한 근거로 작성했습니다. 코드 블록은 **미적용 제안**이며, 실행하지 않은 검증은 `NOT_RUN`입니다.

## 1. 기준과 증거의 유효 범위

현재 작업 디렉터리에서 다음을 재확인했습니다.

| 항목 | 확인 결과 |
|---|---|
| 저장소 | `C:\AbandonWare\demo-1\demo-1\src` |
| 브랜치 | `codex/owned-runtime-browser-restart` |
| HEAD | `10c49d72fd2f97d4b49db69bac68a1a276ace27d` |
| 전달받은 핵심 소스 9개 | 아래 SHA-12와 모두 일치, 조사 종료 시 재대조도 일치 |
| 루트 BAT | **50개** 존재 재확인 |
| 예약 작업 현재 상태 | 조회 시 접근 거부. Wave-1의 25개 작업 영수증과 현재 상태를 구분해야 함 |
| 보호 포트 현재 PID | 실시간 소켓 조회 시 접근 거부. Wave-1 PID를 현재 관측값으로 재사용하지 않음 |
| 합성 함수 실행 | Python 실행 래퍼 단계에서 실패하여 테스트 본문 `NOT_RUN` |
| 파일·작업·서비스 변경 | 본 세션 수행 0건 |

| 파일 | 확인 SHA-12 |
|---|---|
| `scripts/agent_port_lease.py` | `74264811cfcf` |
| `scripts/multiagent_sandbox_allocator.py` | `abc7d2fbf65a` |
| `scripts/runtime_launcher_classify.py` | `97efeb23a75e` |
| `proc-toolkit/pex/ports/ports.py` | `ffb278375582` |
| `scripts/port_reload/port_registry.json` | `88179bf079c7` |
| `run/g2-runtime/manage.py` | `91a47ca1d660` |
| `scripts/post_boot_recover.py` | `8edb1854c7d8` |
| `scripts/python_worker_ctl.py` | `de6cf5b6721f` |
| `scripts/scoped_reload_router.py` | `6aa2af95f739` |

`configs/orchestration-zones.yaml`도 `b139c48eeb8a`로 확인했습니다. `fixed_core` 선언의 근거는 `configs/orchestration-zones.yaml:7`입니다. `main/java/**` 전체의 Wave-1 직전 preimage 대조는 수행하지 않았습니다.

요청의 다섯 산출물은 다음과 같이 정리합니다.

1. DEV 감시 간섭 제거와 세 수정 지점의 최소 패치 계약.
2. 재부팅 후 상태 재조정 순서와 격리·보존 규칙.
3. BAT 50개·예약 작업 25개의 실행 경로 거버넌스.
4. 동일 조건의 성능 비교와 F15 이후 결함 주입.
5. 각 주요 메커니즘에 대한 긍정·부정·역발상 분석.

---

## 2. Watchdog와 DEV 복구: 호출 경로를 통합하되 중지 의사와 writer gate를 함께 보존

### 2.1 현재 결함과 최소 변경

현재 PostBoot의 `desktop-dev`는 `vibe_chat_autorefresh.py initialize-dev`를 호출합니다.

- 분기와 호출: `scripts/post_boot_recover.py:1494`
- 실제 인자: `scripts/post_boot_recover.py:1498`
- `initialize()`는 baseline을 저장하고 반환: `scripts/vibe_chat_autorefresh.py:546`
- 독립 DEV 초기화도 해당 함수로 위임: `scripts/vibe_chat_autorefresh.py:566`

따라서 현재 호출은 **DEV JVM 복구와 동등하지 않습니다.** 특히 baseline이 이미 존재하면 `initialize()`는 writer 검사 전에 반환합니다. 근거는 `scripts/vibe_chat_autorefresh.py:547`, `scripts/vibe_chat_autorefresh.py:551`입니다.

최소 경로 수정은 다음과 같습니다.

```diff
--- a/scripts/post_boot_recover.py
+++ b/scripts/post_boot_recover.py
@@ desktop-dev recovery_argv branch
     if spec.recovery == "desktop-dev":
-        script = Path(root) / "scripts" / "vibe_chat_autorefresh.py"
+        script = Path(root) / "run" / "g2-runtime" / "manage.py"
         if not script.is_file():
             return None, 0, "desktop-dev-launcher-missing"
-        return [sys.executable, "-B", str(script), "initialize-dev"], 180, None
+        return [sys.executable, "-B", str(script), "ensure-dev"], 180, None
```

현재 `ensure-dev` CLI는 `operation.lock`을 사용하고, 최대 30초의 잠금 대기를 적용합니다. 근거는 `run/g2-runtime/manage.py:1687`, `run/g2-runtime/manage.py:1691`, `run/g2-runtime/manage.py:1724`입니다.

**단, 이 변경만으로 중지 래치와 writer gate가 생기지는 않습니다.** `ensure_dev()`는 검증된 DEV 선택을 읽은 다음 소유권·리스너·준비 상태를 확인하지만 DEV 수동 중지 검사는 없습니다. 근거는 `run/g2-runtime/manage.py:1588`입니다.

### 2.2 DEV 중지 의사의 소유권

MAIN의 `manual_stop_active()`는 MAIN marker와 `rag-backend-18180` guard를 확인합니다. 이를 DEV에 그대로 적용하면 MAIN과 DEV의 중지 의사가 결합됩니다.

- MAIN marker: `run/g2-runtime/manage.py:43`
- guard의 MAIN 서비스 키: `run/g2-runtime/manage.py:50`
- PostBoot DEV 서비스 키는 별도로 `spring-dev`: `scripts/post_boot_recover.py:295`

**제안 계약**

- DEV 중지 의사의 정본은 DEV lifecycle owner가 관리합니다.
- 가장 작은 독립 표현은 `run/g2-runtime/dev-manual-stop.json`과 같은 **역할 전용 marker**입니다. 이는 제안된 런타임 상태 파일이며 현재 생성하지 않았습니다.
- marker의 `active`, 요청 시각, 역할, 의도 버전을 원자적으로 저장합니다.
- `stop-dev`는 종료 신호 전에 `active=true`를 저장합니다.
- `ensure-dev`, 자동 `refresh-dev`, PostBoot 복구는 marker를 해제하지 않습니다.
- 재부팅이나 TTL 만료도 marker를 해제하지 않습니다.
- 해제는 권한이 확인된 명시적 DEV 시작·재개 동작에서만 `active=false`로 기록합니다. 삭제를 해제 수단으로 사용하지 않습니다.
- marker가 손상되었거나 읽을 수 없으면 DEV 자동 복구만 HOLD합니다.
- MAIN marker와 `fixed_core`에는 쓰지 않습니다.

이미 있는 `save()`는 임시 파일 기록·flush·fsync·replace를 수행하므로 상태 저장 메커니즘을 추가로 만들 필요가 없습니다. 근거는 `run/g2-runtime/manage.py:28`입니다.

### 2.3 PostBoot guard를 직접 호출하면 생기는 잠금 역전

PostBoot는 전역 단일 실행 잠금을 보유한 채 자식 복구를 호출합니다.

- PostBoot 잠금: `scripts/post_boot_recover.py:2028`
- 자식 복구 실행: `scripts/post_boot_recover.py:1779`
- `set_manual_stop()`도 같은 계열의 단일 실행 잠금을 획득: `scripts/post_boot_recover.py:2192`

따라서 다음 연결은 피해야 합니다.

```text
PostBoot: PostBoot 잠금 → manage.py operation.lock 대기
stop-dev: operation.lock → PostBoot set_manual_stop() 잠금 대기
```

시간 제한이 있더라도 잠금 역전으로 실패와 긴 지연을 만들 수 있습니다. **`stop-dev` 안에서 PostBoot CLI를 동기 호출해 중지 의사를 기록하는 방식은 기각**합니다. DEV owner가 marker를 저장하고 PostBoot가 이를 읽는 연결이 더 단순합니다.

### 2.4 writer gate를 연결할 정확한 위치

기존 writer 판정은 다음 위치에 있습니다.

- 소스 리스 충돌: `scripts/rag_lifecycle_concurrency.py:1162`
- 통합 충돌 검사: `scripts/rag_lifecycle_concurrency.py:1298`
- 배포 단계의 중앙 authority·writer 검사: `scripts/chat_patch_verify_cycle.py:304`
- 경로별 writer 충돌 판정: `scripts/chat_patch_verify_cycle.py:380`

다만 `check_agent_conflicts(ROOT, "ensure-dev", ...)`를 호출하는 것만으로는 충분하지 않습니다. 기존 lifecycle action 집합은 `start`, `stop`, `restart`, `reflect`, `manual-stop`, `clear-manual-stop`, `deploy`이며 `ensure-dev`가 포함되지 않습니다. 근거는 `scripts/rag_lifecycle_concurrency.py:101`, `scripts/rag_lifecycle_concurrency.py:1030`입니다.

**필수 연결 계약**

1. `ensure-dev`를 기존 판정의 의미상 `start`에 대응시킵니다.
2. 호출자를 자동 복구 주체로 명시하고 사용자 권한으로 가장하지 않습니다.
3. `operation.lock` 획득 전 충돌을 선별합니다.
4. 잠금 획득 후 DEV marker와 선택된 release를 다시 확인합니다.
5. 실제 기동 직전 writer·release 증거를 재검증합니다.
6. 자기 자신이 보유한 runtime lock을 외부 작업으로 오인하지 않도록, 잠금 내부에서는 필요한 writer·authority 판정만 적용합니다.
7. 소스에서 새 artifact를 만드는 작업은 기존 배포의 writer fence를 사용합니다. 단순한 두 번의 조회를 원자적 fence라고 부르지 않습니다.
8. `ensure-dev`는 이미 검증된 immutable release의 복구만 담당하고 새 소스 baseline 생성이나 빌드를 수행하지 않습니다.

`verified_dev_selection()`은 release와 검증 시각을 확인하지만, 현재 작업트리와 served build의 freshness 통과를 의미하지는 않습니다. 근거는 `run/g2-runtime/manage.py:1050`입니다.

### 2.5 세 관점

| 관점 | 분석과 채택 조건 |
|---|---|
| **긍정 관점** | PostBoot와 `AWX-G2-Dev-Recovery`가 모두 `manage.py ensure-dev`로 수렴하면 runtime identity·release 검증·operation lock을 공유합니다. PostBoot는 조건 판정과 요청, manage는 상태 전이의 소유자가 됩니다. |
| **부정 관점** | 래치 없는 통합은 의도적 중지를 자동으로 되돌립니다. writer 검사의 action 이름 불일치, 잠금 내부 자기 충돌, PostBoot guard 재호출에 따른 잠금 역전도 방어해야 합니다. `manualStopped=true` 응답을 exit 0이라는 이유로 `START_PENDING`으로 분류해서도 안 됩니다. 현재 pending 분류와 결과 처리는 `scripts/post_boot_recover.py:1648`, `scripts/post_boot_recover.py:1813`에 있습니다. |
| **역발상 관점** | 감시기를 하나 더 만드는 것보다 기존 두 스케줄러가 동일 owner에 요청하도록 하는 편이 낫습니다. 두 스케줄러를 즉시 삭제·비활성화할 필요도 없습니다. owner가 중복 요청과 중지 의사를 처리하면 기존 트리거를 보존하면서 간섭을 줄일 수 있습니다. |

**수락 조건:** 수동 중지, writer 점유, foreign listener, 잠금 경합 각각에서 추가 JVM 기동 0회. `ensure-dev`가 복구한 release와 freshness 판정은 별도 필드로 보고합니다.

---

## 3. `stop_dev(graceful=True)`: 최소 패치와 종료 트랜잭션의 완결성

### 3.1 정확한 최소 패치

현재 `stop_dev()`는 `stop(recorded)`를 호출하여 기본 force 경로에 들어갑니다.

- 함수: `run/g2-runtime/manage.py:1078`
- 문제 호출: `run/g2-runtime/manage.py:1101`
- graceful·force 분기: `run/g2-runtime/manage.py:566`

```diff
--- a/run/g2-runtime/manage.py
+++ b/run/g2-runtime/manage.py
@@
-def stop_dev():
+def stop_dev(graceful=True):
@@
-        stop(recorded)
+        stop(recorded, graceful=graceful)
```

CLI의 기존 `stop_dev()` 호출은 기본값에 따라 graceful 경로를 사용하게 됩니다. 근거는 `run/g2-runtime/manage.py:1721`입니다.

현재 graceful 경로는 private console에 신호를 보내고, 부모 프로세스 종료·descendant 종료·포트 drain을 확인합니다.

- identity 확인과 console 신호: `run/g2-runtime/manage.py:281`
- graceful 대기와 pending 예외: `run/g2-runtime/manage.py:571`
- descendant 정리와 포트 drain: `run/g2-runtime/manage.py:583`

### 3.2 두 줄 변경 외에 필요한 방어 계약

| 단계 | 계약 |
|---|---|
| 종료 요청 접수 | DEV 중지 marker를 신호 전에 저장 |
| 소유권 확인 | 기존 role·port·PID·생성 시각·exe·command hash 검사를 유지 |
| foreign 점유 | DEV 세 포트 중 하나라도 외부 소유면 종료하지 않음 |
| 신호 | 검증된 private console만 사용 |
| console 사용 불가 | `graceful-shutdown-unavailable`로 종료. 자동 force 전환 금지 |
| drain 초과 | `GracefulStopPending`을 완료로 바꾸지 않음 |
| descendant 증거 | 신호 전에 확보한 descendant identity를 pending 상태로 보존할 수 있어야 함 |
| 성공 확정 | 부모 종료, 검증된 descendant 종료, DEV 세 포트 drain을 모두 확인 |
| 실패·중단 | marker와 pending 정리 증거를 유지. 다음 watchdog이 새 JVM을 시작하지 않음 |

현재 `stop_dev()`는 `DescendantStopTimeout`일 때 pending descendant를 저장합니다. 근거는 `run/g2-runtime/manage.py:1105`입니다. 그러나 graceful 경로는 descendant 정리 전에 `GracefulStopPending`을 발생시킬 수 있습니다. **graceful 전환 후에도 종료 도중 재실행이 완결되는지는 별도 수락 항목**입니다.

또한 `ensure_dev(restart=True)`의 기존 `stop(recorded)` 호출은 이 패치의 영향을 받지 않습니다. 근거는 `run/g2-runtime/manage.py:1600`입니다. 따라서 위 패치를 “모든 DEV 재시작이 graceful로 전환됨”으로 보고하면 안 됩니다.

### 3.3 세 관점

| 관점 | 분석과 채택 조건 |
|---|---|
| **긍정 관점** | 이미 구현된 private-console 종료 경로를 사용하므로 새로운 종료 도구 없이 기존 요청·스트림의 배출 기회를 확보합니다. |
| **부정 관점** | graceful은 완료 보장이 아닙니다. console 부재, drain 초과, 부모 종료 뒤 descendant 생존을 각각 보존·보고해야 합니다. 종료 중 marker가 사라지면 watchdog이 배출 중 새 JVM을 만들 수 있습니다. |
| **역발상 관점** | 모든 종료 경로를 한꺼번에 새 상태 머신으로 교체할 필요는 없습니다. 먼저 `stop-dev`의 두 줄 변경과 의도·pending 증거를 완성하고, 강제 정리는 소유권이 증명된 별도 작업으로 남기는 편이 검증하기 쉽습니다. |

**검증 상태:** 실제 DEV graceful 종료, SSE 배출, 재시작 후 freshness는 모두 `NOT_RUN`입니다.

---

## 4. Python 워커의 포트별 single-flight 잠금

### 4.1 잠금이 보호해야 하는 전체 구간

현재 `restart_worker()`는 다음 순서로 실행됩니다.

```text
리스너 조회 → 소유자 종료 → 포트 drain → 새 워커 시작 → health·소유권 확인
```

근거는 `scripts/python_worker_ctl.py:704`입니다.

다음 구간 전체를 포트별 잠금 하나로 감싸야 합니다.

```text
var/python-workerctl/locks/port-<port>.lock

잠금 획득
  → 최신 리스너·identity 재조회
  → start/stop/restart 수행
  → health·drain·실패 cleanup 확정
잠금 해제
```

**`restart_worker()`만 잠그면 불완전합니다.** 직접 호출되는 `start_worker()`와 `stop_verified_worker()`도 같은 잠금을 사용해야 합니다. CLI 분기는 각각 `scripts/python_worker_ctl.py:887`, `scripts/python_worker_ctl.py:898`, `scripts/python_worker_ctl.py:908`입니다.

### 4.2 최소 구조 변경

공개 함수의 인자 계약은 유지하고, 현재 구현 본문을 잠금 내부 전용 함수로 분리합니다.

| 현재 공개 진입점 | 변경 후 |
|---|---|
| `start_worker()` — `scripts/python_worker_ctl.py:619` | 포트 잠금 → `_start_worker_locked()` |
| `stop_verified_worker()` — `scripts/python_worker_ctl.py:449` | 포트 잠금 → `_stop_verified_worker_locked()` |
| `restart_worker()` — `scripts/python_worker_ctl.py:704` | 포트 잠금 → 내부 stop·start를 직접 순차 호출 |

`restart` 내부에서 공개 `stop`·`start`를 다시 호출하여 동일 파일 잠금을 중첩 획득하지 않습니다. 같은 포트 잠금은 **한 번만 획득**합니다.

기존 저장소에는 byte-range lock과 유한 대기가 이미 있습니다.

- runtime 잠금: `run/g2-runtime/manage.py:107`
- 공통 byte lock: `scripts/rag_lifecycle_concurrency.py:497`
- 유한 대기의 handle 획득: `scripts/rag_lifecycle_concurrency.py:520`

따라서 새 잠금 프레임워크나 데몬은 불필요합니다. 포트별 경로와 오류 변환을 담당하는 작은 context manager면 충분합니다.

```python
# 설계 형태 — 미적용.
# 아래 _locked 함수는 같은 포트 잠금이 이미 획득된 내부 경로에서만 호출한다.

def restart_worker(...):
    port_value = ensure_mutable_port(port)
    validated = validate_start_request(...)  # 기존 start 검증을 추출·재사용
    with port_operation_lock(port_value, timeout_s=30.0):
        # 큐 대기 전 관측을 재사용하지 않는다.
        return _restart_worker_locked(
            port_value,
            validated,
            expected_pid=expected_pid,
            expected_create_time=expected_create_time,
            ...
        )
```

이 코드의 `validate_start_request`와 내부 함수들은 제안된 분리 지점이며 현재 존재하는 API라고 주장하지 않습니다.

### 4.3 잠금 파일의 정확한 계약

- 잠금 위치는 `PROJECT_ROOT`에 고정합니다. `cwd`, `--log-dir`, label로 결정하지 않습니다.
- 포트를 검증·정규화한 뒤 파일명을 생성합니다.
- 기존 `ensure_mutable_port()`의 보호 검사를 잠금 파일 생성보다 먼저 실행합니다.
- 고정된 byte range를 잠그며 lock 파일 존재 여부를 소유권으로 간주하지 않습니다.
- 잠금 파일을 unlink·replace·rename하지 않습니다.
- 잠금 handle은 자식 워커에 상속하지 않습니다. 기존 기동은 `close_fds=True`입니다. 근거는 `scripts/python_worker_ctl.py:674`입니다.
- 대기는 monotonic deadline을 사용하며 기본 30초 후 명시적인 busy 결과를 반환합니다.
- 잠금 획득 실패 시 프로세스 신호·기동은 0회입니다.
- 다른 포트는 독립적으로 진행합니다.
- 잠금 대기의 공정성이나 FIFO는 보장한다고 쓰지 않습니다.

Windows `_locking`은 현재 파일 위치부터 지정한 byte 범위를 잠그므로 매 획득·해제 시 동일 offset을 사용해야 합니다. 프로세스 종료 뒤 OS가 잠금을 해제하지만 해제 지연이 있을 수 있으므로, crash 뒤에도 즉시 성공을 가정하지 않습니다. [Microsoft `_locking` 문서](https://learn.microsoft.com/en-us/cpp/c-runtime-library/reference/locking?view=msvc-170), [Microsoft `UnlockFile` 문서](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-unlockfile)

### 4.4 직렬화와 병합은 다른 기능

**기본안은 유한 대기를 통한 안전한 직렬화입니다.**

동시에 들어온 요청이 모두 “restart”여도 다음이 다를 수 있습니다.

- 기대 PID·생성 시각
- 실행 command·cwd·환경
- 목표 build
- health 경로
- 중간에 들어온 명시적 stop

따라서 첫 restart가 끝났다는 이유로 후속 요청을 자동 성공 처리하면 안 됩니다.

가장 단순한 안전 동작은 다음입니다.

1. 첫 요청이 기존 identity를 종료하고 새 워커를 시작합니다.
2. 후속 요청은 잠금 획득 후 identity를 다시 확인합니다.
3. 요청이 이전 identity를 지목하면 stale identity로 거부합니다.
4. 새 PID로 기대값을 몰래 바꾸지 않습니다.
5. 별도로 확인된 새 identity를 지정한 후속 요청은 별개의 정상 작업으로 직렬 처리할 수 있습니다.

병합을 추가하려면 목표 command·artifact·환경 및 완료 receipt가 같은 요청임을 증명해야 합니다. 시간 근접성이나 동일 포트만으로는 부족합니다.

### 4.5 single-flight만으로 해결되지 않는 두 반례

**첫째, 잘못된 restart 요청이 기존 워커를 먼저 종료할 수 있습니다.** 현재 restart는 stop 이후 `start_worker()`에 진입하며, Python command 검증과 health URL 검증은 start 안에 있습니다.

- stop 후 start 호출: `scripts/python_worker_ctl.py:728`
- command 검증: `scripts/python_worker_ctl.py:630`
- health URL 검증: `scripts/python_worker_ctl.py:659`

따라서 순수 입력 검증을 destructive stop 이전으로 이동해야 합니다. 해당 검증을 복제하지 말고 기존 검증을 추출하여 start와 restart가 공유합니다.

**둘째, 포트 잠금은 같은 PID가 여러 포트를 제공하는 문제를 해결하지 않습니다.** 현재 소유권 검사는 대상 포트의 PID·생성 시각·명령 토큰·Python 여부를 확인합니다. 다른 서비스 포트도 같은 PID가 제공하는지는 이 함수에서 확인하지 않습니다. 근거는 `scripts/python_worker_ctl.py:286`입니다.

동일 PID가 다른 서비스의 리스너를 보유하면 단일 포트 restart를 거부하거나 명시적인 다중 포트 서비스 계약을 요구해야 합니다. 프로세스 트리 전체 종료로 해결해서는 안 됩니다.

추가로 현재 `PROTECTED_PORTS`에는 `18182`가 빠져 있습니다. 근거는 `scripts/python_worker_ctl.py:45`입니다. MAIN `18180–18182` 보존을 완결하려면 향후 패치에서 `18182`도 명시적으로 차단해야 합니다. 이번 검토에서는 해당 포트에 동작을 수행하지 않았습니다.

### 4.6 세 관점

| 관점 | 분석과 채택 조건 |
|---|---|
| **긍정 관점** | 기존 identity 검증을 유지하면서 포트 단위 경쟁을 제거합니다. 전체 워커를 잠그지 않으므로 형제 포트의 병렬성도 유지됩니다. |
| **부정 관점** | 공개 함수의 중첩 잠금, 서로 다른 lock 경로, crash 뒤 남은 자식, 동일 PID의 다중 서비스, 입력 검증 전 stop을 방어해야 합니다. 잠금은 OS 포트 예약이나 종료 권한의 증명이 아닙니다. |
| **역발상 관점** | 자동 병합 receipt와 캐시를 즉시 추가하는 것보다 직렬화 후 stale identity를 거부하는 방식이 작고 검증하기 쉽습니다. 큐에 들어온 모든 요청을 성공시킬 필요는 없습니다. |

---

## 5. 재부팅 후 상태 재조정: 부팅 증거·프로세스 identity·리스너·의도를 분리

### 5.1 Wave-1에서 더 전진해야 하는 지점

현재 PostBoot는 boot ID를 얻고 runtime-state healer를 실행한 뒤 서비스 복구로 이동합니다.

- boot ID: `scripts/post_boot_recover.py:2039`
- healer 호출: `scripts/post_boot_recover.py:2091`
- 서비스 복구: `scripts/post_boot_recover.py:2105`

그러나 healer의 G2 대상은 candidate와 transaction 등이며, agent-port lease의 `reap-stale` 통합과 같지 않습니다.

- healer 대상: `scripts/post_boot_runtime_state.py:1189`
- agent lease reaper: `scripts/agent_port_lease.py:1367`

따라서 “재부팅 상태 정리가 있다”와 “두 allocator 및 lifecycle이 동일한 재조정 결과를 따른다”는 별개입니다.

### 5.2 서로 다른 시간 필드를 직접 비교하지 말 것

| 필드 | 현재 의미 | 계약 |
|---|---|---|
| PostBoot `boot_id` | `LastBootUpTime.UTC.Ticks` | 부팅 시각 증거 |
| agent lease `bootTicks` | Windows에서는 `time.time() - uptime`을 반올림한 **Unix epoch 초 추정값** | 이름만 보고 FILETIME ticks로 취급 금지 |
| `processCreateTime` | agent lease Windows 경로에서는 생성 FILETIME 정수 | PID 재사용 판정 |
| worker `create_time` | psutil 기반 초 단위 시각 | agent lease FILETIME과 변환 없이 비교 금지 |
| runtime `created` | UTC 문자열 | 명시적인 정규화 후 비교 |

근거는 `scripts/post_boot_recover.py:2049`, `scripts/agent_port_lease.py:456`, `scripts/agent_port_lease.py:364`, `scripts/python_worker_ctl.py:198`, `run/g2-runtime/manage.py:100`입니다.

추가로 `_current_boot_ticks()`는 `GetTickCount64()`의 반환형을 명시하지 않습니다. 이 함수의 Windows 반환형은 `ULONGLONG`이고, ctypes 함수의 기본 반환형은 C `int`입니다. 따라서 장시간 uptime에서 반환값 절단 위험을 제거하도록 해당 호출의 `restype`를 명시해야 합니다. 이는 **현재 호스트에서 오판이 발생했다는 실측 주장이 아니라 소스와 API 계약의 불일치**입니다. [Microsoft `GetTickCount64`](https://learn.microsoft.com/en-us/windows/win32/api/sysinfoapi/nf-sysinfoapi-gettickcount64), [Python ctypes 반환형 문서](https://docs.python.org/3/library/ctypes.html#return-types)

부팅 시각 추정값은 wall clock 조정에도 영향을 받을 수 있습니다. `bootTicks` 불일치는 재조정의 단서이며 종료 권한이 아닙니다.

### 5.3 제안하는 end-to-end 순서

1. **진입 범위 고정**
   - 정본 root와 허용 lease store를 확인합니다.
   - MAIN·Caddy·`fixed_core`는 관측 범위로만 둡니다.
   - PostBoot 전체 watchdog을 무조건 실행하는 검증은 사용하지 않습니다.

2. **부팅 증거 확보**
   - boot source·단위·관측 시각을 기록합니다.
   - 알 수 없는 부팅 증거를 “새 부팅”으로 합성하지 않습니다.

3. **중지 의사 먼저 확인**
   - DEV marker, 기존 수동 중지 guard, `cleanup_pending`을 읽습니다.
   - reboot를 의도 해제 사건으로 취급하지 않습니다.

4. **잠금 실체 확인**
   - lock 파일의 나이나 존재가 아니라 OS 잠금 획득 결과로 판정합니다.
   - 기존 healer도 coordination lock 보존을 명시합니다. 근거는 `scripts/post_boot_runtime_state.py:953`입니다.

5. **리스 schema 검사**
   - JSON 파싱 후 필수 키·타입·port 범위·state를 검사합니다.
   - `{}`를 free로 처리하지 않습니다.

6. **현재 프로세스와 리스너 증거 수집**
   - PID, 생성 시각, 정규화 exe, 필요한 command hash, 모든 리스너 PID 집합을 수집합니다.
   - 조회 성공 여부를 결과와 함께 유지합니다.

7. **`reap-stale` 재조정**
   - kill이 아니라 증명된 stale 예약의 상태 정리입니다.
   - 세대·identity가 바뀌면 해당 행을 다시 읽거나 stale 결과를 반환합니다.
   - 다른 소유자의 프로세스는 종료하지 않습니다.

8. **owner 경로로 복구**
   - 비어 있음이 증명되고, 중지 의사·writer·pending 정리가 없는 서비스만 요청합니다.
   - DEV는 `manage.py ensure-dev`로 위임합니다.

9. **새 identity와 결과 확정**
   - 선택 release, 새 PID·생성 시각·exe, health, freshness를 구분하여 기록합니다.
   - 복구 성공과 최신 빌드 제공 성공을 별개로 판정합니다.

### 5.4 상태별 결정표

아래 일곱 분류는 **판정 결과**입니다. v1 lease state에 무조건 새 값을 추가하자는 뜻이 아닙니다.

| 분류 | 필요한 증거 | 허용 동작 |
|---|---|---|
| `ACTIVE_IN_USE` | 정상 schema, 현재 identity·리스너와 일치 | 유지·관측 |
| `CLEAN_RELEASED` | 정상 종료·해제 상태이며 모순되는 생존 증거 없음 | 정상 할당 후보 |
| `EXPIRED_NEEDS_REAP` | TTL 또는 부팅 불일치, 생존·점유 여부 재검증 필요 | 재조정 전 할당 금지 |
| `CLEANUP_PENDING` | 명시적 미완료 정리 | TTL·reboot와 무관하게 보존 |
| `QUARANTINED` | 손상·필수 키 누락·타입 불일치·모순된 기록 | 원본 유지, 권한 부여·재할당 금지 |
| `EXTERNAL_OCCUPIED` | OS 리스너 존재, 해당 lease 소유권 증명 실패 | attach·kill 금지 |
| `OWNERSHIP_UNPROVEN` | 조회 실패·접근 거부·증거 부족 | 빈 포트로 처리 금지 |

특히 `QUARANTINED`는 보고 계층에서 명시하고, lease 원본을 삭제·이동하거나 `state="released"`로 바꿔 증거를 없애지 않습니다. 유효한 port가 있으면 해당 port를 보류하고, `{}`처럼 port를 특정할 수 없으면 해당 lease store를 사용하는 allocation lane을 보류합니다. 독립 store와 서비스까지 멈추지는 않습니다.

### 5.5 새로 확인한 구조적 실패 경계

**A. 조회 실패가 빈 리스너 집합으로 반환됩니다.**

`listen_owners()`는 첫 netstat 호출의 예외에서 `[]`를 반환하고, 두 번째 프로토콜 조회 실패는 건너뜁니다. 근거는 `scripts/agent_port_lease.py:244`입니다.

`reap_stale()`는 빈 집합이면 lease를 `released`로 바꿀 수 있습니다. 근거는 `scripts/agent_port_lease.py:1414`, `scripts/agent_port_lease.py:1430`입니다.

따라서 다음 구분이 필수입니다.

```text
조회 성공 + owners=[]       → 그 관측 범위에서 리스너 없음
조회 실패 + owners unknown → 부재 미증명
```

**B. TTL 만료와 프로세스 종료는 동의어가 아닙니다.**

현재 reaper는 부팅 불일치·PID 불일치·TTL 만료 중 하나가 참이면 재조정 후보로 삼습니다. 근거는 `scripts/agent_port_lease.py:1403`입니다. 만료된 프로세스가 살아 있지만 아직 listen하지 않는 경우도 있으므로 TTL 하나만으로 예약을 해제하지 않습니다.

**C. 생성 시각 누락을 동일 프로세스로 받아들이는 경로가 있습니다.**

`_same_process()`는 양쪽 생성 시각이 모두 있을 때만 비교하고, 그렇지 않으면 `True`를 반환할 수 있습니다. 근거는 `scripts/agent_port_lease.py:481`입니다. 관측 편의와 종료 권한 판정에서 같은 함수를 무비판적으로 재사용하면 안 됩니다.

**D. 한 개의 잘못된 행이 전체 sweep를 깨뜨릴 수 있습니다.**

reaper의 `int(port)` 변환은 JSON 파싱 예외 처리 바깥에 있습니다. 근거는 `scripts/agent_port_lease.py:1418`입니다. 필드 타입 검사를 행 단위로 수행하고, 잘못된 행은 격리 보고한 뒤 독립 행 처리를 계속해야 합니다.

### 5.6 세 관점

| 관점 | 분석과 채택 조건 |
|---|---|
| **긍정 관점** | 기존 PostBoot DAG·healer·lease reaper를 순서 있게 결합하면 별도 복구 엔진 없이 boot·process·socket·intent 증거를 모을 수 있습니다. |
| **부정 관점** | 단위 혼동, 조회 실패의 빈 집합 변환, 부분 프로토콜 관측, TTL 기반 생존 프로세스 해제, 손상 행의 전체 sweep 중단을 막아야 합니다. 부팅 불일치로 프로세스 종료 권한을 얻을 수는 없습니다. |
| **역발상 관점** | 재부팅 때 모든 상태를 정리하는 것보다 정상 생존 프로세스를 재사용하고 불명확한 행을 남기는 편이 안전합니다. 새 영구 상태 머신보다 기존 상태에 근거·reason code·세대 검사를 보강하는 편이 작습니다. |

---

## 6. BAT 50개와 예약 작업 25개의 실행 경로 거버넌스

### 6.1 분류 원칙

파일명이나 task의 `IgnoreNew`만으로 단일 owner가 증명되지는 않습니다. `IgnoreNew`는 같은 task의 중복 실행 정책이며, 다른 task·BAT·수동 호출과의 경쟁까지 해결하지 않습니다.

분류는 다음을 사용합니다.

- **정본 진입점:** 현재 owner로 위임하는 정상 경로.
- **호환 경로:** 유지하되 owner 위임과 fallback 범위를 검증할 경로.
- **위험·중복 경로:** 소유권·중지 의사·잠금 경계를 우회할 가능성이 있는 경로.
- **별도 서비스·관측·도구:** MAIN lifecycle 권한을 부여하지 않을 경로.
- **기존 비활성 stub:** 그대로 보존하며 재활성화하지 않을 경로.

### 6.2 루트 BAT 50개: 누락 없는 집합 분류

현재 이름 집합과 50개 수를 재확인했습니다. 개별 경로 분류의 기존 근거는 `data/agent-handoff/devin-sub/20261205-160046-read-only-audit-server-port-proc-232514/result.md:48`입니다. 각 BAT를 이번에 전부 다시 실행하거나 전체 본문을 재감사한 것은 아닙니다.

| 분류 | 수 | 대상 | 조치 계약 |
|---|---:|---|---|
| 정본 MAIN 진입점 | 2 | `Start-RAG.bat`, `ForceRestart-RAG.bat` | managed-main·bridge 위임 유지. ForceRestart fallback도 별도 검증 |
| 정본으로 향하는 간접 메뉴 | 2 | `Vibe.bat`, `Start-Vibe.bat` | 간접 호출로 분류하고 자체 lifecycle 권한을 부여하지 않음 |
| 호환·legacy·역할 한정 | 4 | `Port-Aware-Reload.bat`, `Close-RAG.bat`, `Start-Meta-Display.bat`, `Close-Meta-Display.bat` | 호출 옵션별 실제 owner를 확인. MAIN과 dev/wear를 혼동하지 않음 |
| 별도 surface·수동 handoff | 3 | `Start-G2-Display.bat`, `Close-G2-Display.bat`, `Start-G2-Owner-Token.bat` | MAIN 복구 경로로 승격 금지. `18790` 등의 실제 점유를 별도 확인 |
| 진단·검증 진입점 | 11 | `Debug-G2-Display.bat`, `Debug-Meta-Display.bat`, `Debug-RAG.bat`, `Debug-Session.bat`, `Read-RAG-Debug.bat`, `Status-RAG.bat`, `Verify-Chat-Fast.bat`, `Verify-Codex-Hotspots.bat`, `Verify-G2-Display.bat`, `Verify-Meta-Display.bat`, `Verify-RAG.bat` | alive·compile·freshness·제품 성공을 구분. 실행 비용과 부수효과는 각 명령에 따름 |
| 기존 비활성 stub | 4 | `Agy-Auth.bat`, `Start-Agy-CLI.bat`, `Start-Agy-CLI-Yolo.bat`, `Start-Agy-GrokBot.bat` | 보존. 외부 Antigravity 자동 실행 경로로 복구 금지 |
| 빌드 primitive | 1 | `gradlew.bat` | 빌드 도구로 유지. `bootRun`을 canonical runtime으로 간주하지 않음 |
| 도구·에이전트·정리·관측 | 23 | `Agent-Port.bat`, `Agent-Scope.bat`, `Bombard-Agents.bat`, `Doctor-Agents.bat`, `Doctor-Scripts.bat`, `Git-Guard-Fast.bat`, `Git-Ship-Easy.bat`, `Git-Ship-Main.bat`, `Git-Ship.bat`, `Ops-Surface-Thin.bat`, `Pack-GPTPro.bat`, `Reclaim-Lease.bat`, `Run-Dot-Session-Manager.bat`, `Safe-Cleanup.bat`, `Signal-Digest.bat`, `Start-Codex-CLI.bat`, `Start-Grok-CLI.bat`, `Start-GrokBot-Memory.bat`, `Sub-Tool.bat`, `Vibe-Check.bat`, `Vibe-Max-Agency.bat`, `Watch-Agents.bat`, `Watch-Rtx3090.bat` | 이 분류는 실행 승인이나 무부수효과 보증이 아님. 현재 작업에서는 실행하지 않음 |
| **합계** | **50** | | 삭제·비활성화 0건 |

주요 경로의 근거:

- Start-RAG 정본 연결: 위 inventory `result.md:86`
- ForceRestart bridge 및 fallback: 같은 파일 `result.md:63`
- Port-Aware-Reload의 대체 경로: 같은 파일 `result.md:71`
- Close-RAG의 dev 기본 역할: 같은 파일 `result.md:56`
- G2 별도 surface: 같은 파일 `result.md:81`

### 6.3 예약 작업 25개: owner와 후속 조치

아래 `D03:<행>`은 정확히 `docs/ops/port-engine-redesign-20261205/workers/d03-ps-bat-schedtask-deps.md:<행>`을 뜻합니다. 표는 **Wave-1 조회 영수증 기반**이며 현재 Enabled·Running·action 일치는 확인하지 못했습니다.

| 작업 | 분류·정본 owner | Wave-2 조치 계약 | 근거 |
|---|---|---|---|
| `AWX-G2-Dev-Recovery` | 정본 DEV 요청 → manage | DEV 래치·writer gate를 manage에서 강제 | `D03:18` |
| `AWX-G2-Main-Recovery` | MAIN 복구 요청 → desktop recovery | 보호 범위. 변경·실행하지 않음 | `D03:19` |
| `AWX-PostBootRecovery` | 복구 DAG·위임 | DEV 분기 수정. 보호 서비스까지 실행하는 검증 금지 | `D03:20` |
| `AWX-Preview-Refresh` | preview owner | preview 잠금·예약 포트 유지 | `D03:21` |
| `AWX-HermesEnsure` | Hermes ensure | 기존 생존 gateway 재사용 | `D03:22` |
| `AWX-HubsEnsure` | hub별 ensure | 외부 supervisor와 소유권 대조 | `D03:23` |
| `AWX-RuleBreakerEnsure` | RuleBreaker owner | 기존 mutex·범위 유지 | `D03:24` |
| `GrokBot-ZombieWatch-Watchdog` | 관측, 조건부 kill 가능 | 현재 `autoKill` 값 미확인. 관측 전용이라고 단정 금지 | `D03:25` |
| `MemHubWatchdog` | 외부 감시·task 재시작 가능 | heartbeat 하나로 task stop/start하는 권한 경계 검토 | `D03:26` |
| `GrokTelegramBridge-Recovery` | bridge owner | 기존 잠금·중지 래치 보존 | `D03:27` |
| `AWX-Chat-Source-Refresh` | 소스 기반 DEV 배포 | build·freshness·writer fence는 이 경로가 담당 | `D03:28` |
| `AWX-G2-Main-Daily-Refresh` | manage promote/ensure | 보호 범위. 이번 작업에서 변경하지 않음 | `D03:29` |
| `Demo1-ExistingService-AtLogon` | proxy 복구 요청 | 시스템 Caddy 보호. 이번 검증에서 호출하지 않음 | `D03:30` |
| `Demo1-ElevatedReload` | 위험 legacy 대체 경로 | 정본 잠금 이전 종료 동작 검토. 실행·disable 금지 | `D03:31` |
| `Demo1-StaleProcReaper` | 추적 프로세스 종료 전용 | restart owner로 사용하지 않음 | `D03:32` |
| `Hermes_Gateway` | 직접 CMD, ensure와 중복 가능 | ensure 위임 가능성을 검토하되 현재 정의 보존 | `D03:33` |
| `MemHub` | MemHub supervisor | 자체 mutex·자식 소유권을 owner로 유지 | `D03:34` |
| `MemHubWaveRunner` | 별도 worker task | MemHub HTTP 서버와 별도 실행 identity로 관리 | `D03:35` |
| `GrokBot-RationaleHub` | RationaleHub owner | `18310`은 workerctl에서 inspect-only 유지 | `D03:36` |
| `OpenClaw Gateway` | 별도 task owner | 선언된 보호 경계 유지. launcher 본문·자격자료 조사로 확대 금지 | `D03:37` |
| `TwinOllama-11435-3060` | 중복 가능 direct launcher | 임베딩 생존 listener 재사용. 전환 증거 전 disable 금지 | `D03:38` |
| `AWX-OAuthKeepalive` | 승인 keepalive 후보 경로 | 레거시·PostBoot와 동일 작업 여부 확인 | `D03:39` |
| `AWX_ChatGPT_OAuth_Keepalive` | 레거시 중복 후보 | 권한·갱신 요청 중복을 확인. 삭제·disable 금지 | `D03:40` |
| `DevinSubTick` | ticker 요청 | PostBoot ticker와 동일 owner·단일 실행 증거 확인 | `D03:41` |
| `DevinDispatchWatch` | 관리 queue 감시 | 서비스 포트 종료 권한과 분리 | `D03:42` |

### 6.4 특별 관리가 필요한 다섯 경로

| 경로 | 위험 근거 | 적용할 거버넌스 |
|---|---|---|
| `orphan_port_releaser.py --apply` | PID에 `taskkill /F /T` 사용: `scripts/orphan_port_releaser.py:71` | canonical 복구·benchmark에서 호출 금지. 파일 보존. detector 결과를 종료 권한으로 취급하지 않음 |
| `Demo1-ElevatedReload` | 직접 DevWatch·Spring 종료 후 Start-RAG 호출 기록: `D03:31` | 현재 action readback과 정본 위임·잠금 순서 확인 전 실행 금지 |
| `TwinOllama-11435-3060` | listener 유무 위주의 직접 시작 기록: `D03:38` | 정본의 정상 attach·복구 증거와 rollback 경로 확보 후에만 disable 제안 |
| 중복 OAuth keepalive | 같은 대상의 두 task 기록: `D03:39`, `D03:40` | scheduler 중복 방지와 실제 token 갱신 중복 방지를 구분. 401/403/429 재시도 금지 |
| `MemHubWatchdog` | stale heartbeat에 task stop/start 가능: `D03:26` | supervisor가 현재 자식 identity·health·의도를 확인하고 복구 결정을 소유하도록 설계 |

### 6.5 세 관점

| 관점 | 분석과 채택 조건 |
|---|---|
| **긍정 관점** | BAT와 task를 없애지 않고 최종 mutation owner를 명시하면 호환성과 복구력을 유지하면서 실행 권한을 정리할 수 있습니다. |
| **부정 관점** | “legacy”라는 이름만으로 disable하면 부팅·수동 복구의 유일 경로를 잃을 수 있습니다. 외부 task, fallback, 트리거, action hash의 현재 증거가 필요합니다. |
| **역발상 관점** | task 수를 줄이는 것 자체가 성능 개선은 아닙니다. 정상 시 attach 후 빠르게 종료하는 여러 요청자가, 새 통합 감시 데몬 하나보다 단순하고 복구가 쉬울 수 있습니다. |

---

## 7. 동일 조건의 성능 계량 계약

### 7.1 Wave-1 수치로 말할 수 있는 범위

| 기존 관측 | 유효한 해석 | 직접 비교하면 안 되는 대상 |
|---|---|---|
| F01: `probe-then-launch` median **4.988ms**, 충돌 **39/100**; `bind-then-register` **2.995ms**, 충돌 **0/100** | 해당 격리 harness의 경쟁 결과 | 실제 Spring 기동·완전한 v2 엔진 성능 |
| F04: stop+rebind **538.922ms**, blue/green **516.037ms**, 각 N=10 | Python fixture 전환 시간 | 실제 JAR 재시작 |
| F12 worker hot-swap **1,294.29ms**, N=1 | 단일 관측 | 안정적인 median·p95 또는 개선율 |
| D16 build→FRESH median **65,385.037ms**, p95 **113,482.250ms**, worst **123,199.682ms**, N=5 | 실제 JAR baseline | v2와 짝지어진 성능 개선 |
| D10 HTTP 실패 **0/298** | 해당 Spring B/G 실험 | 장애 확률 0의 증명 |
| Post-WP5 20프로세스 중복 0건 | 파일 저장소 경합 검증 | 실제 OS bind 경쟁 0건 |

Post-WP5 측정은 `port_bindable`과 `listen_owners`를 모의 처리합니다. 근거는 `var/port-engine-poc/agy-commander-harness/measure_post_wp5.py:48`, `var/port-engine-poc/agy-commander-harness/measure_post_wp5.py:62`입니다.

또한 p95 계산법이 다릅니다.

- D16은 선형 보간: `docs/ops/port-engine-redesign-20261205/workers/d16-baseline-metrics.md:30`
- Post-WP5는 인덱스 선택: `var/port-engine-poc/agy-commander-harness/measure_post_wp5.py:28`

**기존 표를 그대로 합쳐 개선율을 산출하면 안 됩니다.**

### 7.2 비교군을 고정하는 방법

- **A:** pre-redesign 구현을 정확한 source hash와 설정 manifest로 고정한 격리 실행본.
- **B:** Wave-2 구현을 같은 방식으로 고정한 격리 실행본.
- 현재 dirty 작업트리를 HEAD만으로 A라고 부르지 않습니다.
- 실행 엔진 비교에서는 **동일 JAR SHA-256**을 사용합니다.
- 빌드 성능 비교는 별도 실험으로 분리합니다.
- MAIN, 시스템 Caddy, 기존 임베딩 listener를 실험 대상으로 삼지 않습니다.
- 현재 세션에서는 비교용 파일 복제·빌드·실험을 수행하지 않았습니다.

### 7.3 호스트 조건과 짝지음

각 pair에 다음을 기록합니다.

```text
pairId, armOrder, bootEvidence, sourceHashes, artifactSha256,
Python/JDK/Gradle version, JVM args, dependency-cache condition,
CPU/background-load summary, available RAM, disk free space,
port slot, workload seed, timeout budget, initial identity
```

권장 순서는 warm 실험 40 pairs에서 **AB 20회·BA 20회**를 사전 고정 seed로 섞는 방식입니다.

- A 다음에 항상 B를 실행하지 않습니다.
- warm·cold·artifact reuse·full build를 서로 섞지 않습니다.
- 다른 세션이나 GPU 설정을 임의로 변경하지 않습니다.
- pair 시작 조건은 미리 정하고, 결과가 느리다는 이유로 표본을 사후 제거하지 않습니다.
- 외부 간섭이 확인되면 pair 전체를 표시하고 attempted N과 제외 사유를 남깁니다.

### 7.4 정확한 실험 표

아래 N은 **제안된 실험 설계값**이며 실행 결과가 아닙니다.

| 실험 | A/B 공통 조건 | N | 주요 측정과 수락 조건 |
|---|---|---:|---|
| P01 무변경 ensure | 같은 정상 release·identity·health | 1,000 pairs | 실행시간·조회 수·쓰기 수. 새 PID 0, 불필요 상태 쓰기 최소화 |
| P02 allocator 경합 | 같은 lease 집합·실제 OS bind, 동시 2/10/20 callers | 수준별 100 batches/arm | 중복 성공 0, 보호 포트 선택 0, allocation latency |
| P03 worker restart | 같은 command·기대 identity·health 조건 | 100 pairs | lock wait·stop·drain·spawn·ready 분리, 형제 워커 불변 |
| P04 restart storm | 같은 기존 identity로 20개 동시 요청 | 100 batches/arm | 첫 전환 외 중복 교체 0, stale·busy 결과를 성공과 구분 |
| P05 JAR warm recovery | 동일 JAR·JVM args·cache 조건 | 40 pairs | launch→ready, stopped→ready, RSS·CPU |
| P06 JAR cold 조건 | cold의 정의를 명시하고 동일하게 적용 | 10 pairs | 기술 통계 보고. 작은 N의 p95를 강한 tail 보장으로 사용하지 않음 |
| P07 build→served-FRESH | 동일 소스·cache 범주·빌드 명령 | 범주별 20 pairs | build·launch·served build identity를 각각 측정 |
| P08 재부팅 재조정 | 동일 fixture manifest·부팅 조건 | 모의 100회/arm, 실제 reboot 5회/arm | 잘못된 회수·중지 의사 해제·중복 기동 0 |
| P09 HTTP·SSE 연속성 | 동일 요청률·payload·연결 수·deadline | 10분×10 blocks/arm | HTTP 오류, SSE 누락·중복·단절·완료 시간 |
| P10 crash 회복 | 동일 중단 지점·동일 초기 상태 | 지점별 100회/arm | pending 보존·재진입 수렴·외부 PID 신호 0 |

실제 채팅·RAG·SSE의 provider 호출은 별도 승인·인증·모델 정책을 따릅니다. synthetic stream 성공을 제품 RAG 성공으로 승격하지 않습니다.

### 7.5 통계와 receipt

각 arm에 `median / p95 / worst / N`을 반드시 기록합니다. p95는 모든 실험에서 같은 선형 보간법을 사용합니다.

```text
정렬값 x[0..n-1]
h = 0.95 × (n - 1)
k = floor(h)
p95 = x[k] + (h-k) × (x[min(k+1,n-1)] - x[k])
```

함께 보고할 항목:

- `attemptedN`, `successN`, `failureN`, `timeoutN`, `excludedPairN`
- pair별 `B_i - A_i`와 해당 차이의 median
- 실패 reason별 수
- lifecycle mutation·신호·기동 수
- identity·generation 변경 수
- CPU 시간·RSS·subprocess·socket 조회 수
- timeout budget와 측정 정밀도

실패·timeout 표본을 성공 latency 표에서 조용히 빼지 않습니다. timeout이 있으면 성공 표본의 p95라는 한계를 명시하고 실패율을 같은 표에 둡니다.

### 7.6 세 관점

| 관점 | 분석과 채택 조건 |
|---|---|
| **긍정 관점** | pair·동일 artifact·단계별 시간 분해를 통해 엔진 개선과 빌드·cache·호스트 효과를 구분합니다. |
| **부정 관점** | A의 cold compile과 B의 artifact reuse, 서로 다른 p95, N=1, 모의 bind, coordinated omission은 개선율을 왜곡합니다. 안전 실패율을 latency 개선으로 상쇄할 수 없습니다. |
| **역발상 관점** | 새 대시보드보다 작은 원시 receipt와 고정된 통계 함수가 먼저입니다. 무변경 ensure의 불필요 쓰기·조회 감소가 복잡한 전환 엔진보다 실제 운영 비용에 더 큰 효과를 줄 수 있습니다. |

**Wave-2 성능 측정 결과:** 전 항목 `NOT_RUN`. 현재 자료로 “v2가 몇 % 빨라졌다”는 결론은 내리지 않습니다.

---

## 8. F15 이후 결함 주입과 zero-defect 수락 계약

아래는 실행 설계입니다. **모두 `NOT_RUN`**입니다.

| ID | 주입 조건 | 필수 결과·관측 | 근거 지점 |
|---|---|---|---|
| **F15 다중 리스너 탈취 시도** | 같은 포트의 서로 다른 주소 계열·주소에 두 PID를 구성하고 한 PID의 receipt로 등록 | `killAllowed=true` 부여 0. 두 listener 생존. 등록 후 두 번째 listener가 생기는 stop 경합도 거부 | `scripts/agent_port_lease.py:1318`, `scripts/agent_port_lease.py:1324`, `scripts/agent_port_lease.py:744` |
| **F16 `{}` schema-less lease** | `{}`, 필수 키 누락, 잘못된 타입·state·port | free 처리 금지. 원본 hash 보존. port 미상은 해당 store allocation HOLD | `scripts/multiagent_sandbox_allocator.py:495`, `scripts/agent_port_lease.py:1385` |
| **F17 junction escape argfile** | `run`, `g2-runtime`, `runs`, 중간 run 디렉터리의 junction/reparse 및 검증 중 교체 | root 밖 receipt·argfile 신뢰 금지. 파일·task 변경 없음. 단순 최종 파일 symlink 검사만으로 PASS 금지 | `scripts/runtime_launcher_classify.py:85`, `scripts/runtime_launcher_classify.py:110` |
| **F18 restart storm** | 같은 기존 PID·생성 시각으로 20 callers, 다른 포트 형제 워커 동작 | 포트당 in-flight mutation ≤1. 후속 stale·busy는 명시 거부. 형제 identity·health 불변 | `scripts/python_worker_ctl.py:704` |
| **F19 stale-generation health** | G1 probe 진행 중 G2로 전환, G1 응답은 성공·실패 각각 지연 | G2 상태·health 덮어쓰기 0. 응답과 trace에 stale 결과 명시 | `scripts/agent_port_lease.py:1059` |
| **F20 controller crash 후 자식 생존** | spawn 후 또는 ready 후 controller를 중단 | OS lock 재획득 뒤 기존 listener를 재조정. 명령 토큰이 같다는 이유로 외부 listener 종료 금지 | `scripts/python_worker_ctl.py:667`, `scripts/python_worker_ctl.py:584` |
| **F21 잘못된 restart 입력** | 비 Python command, 잘못된 URL, 비유한·음수 timeout | 기존 워커에 신호 0, identity 불변 | `scripts/python_worker_ctl.py:630`, `scripts/python_worker_ctl.py:728` |
| **F22 같은 PID의 형제 서비스** | 한 PID가 서로 다른 서비스 포트를 제공 | 단일 포트 restart 거부 또는 명시적 다중 포트 계약 요구 | `scripts/python_worker_ctl.py:286` |
| **F23 listener 조회 실패** | 첫·두 번째 protocol 조회의 timeout·오류·접근 거부 | 부재로 변환 금지. lease release·신규 기동·신호 0 | `scripts/agent_port_lease.py:244`, `scripts/agent_port_lease.py:1414` |
| **F24 clock·uptime 경계** | wall clock 이동, 긴 uptime 값, boot source 실패 | 시간 단위 혼동·반환형 절단에 의한 회수 0. 불명확하면 HOLD | `scripts/agent_port_lease.py:456`, `scripts/post_boot_recover.py:2039` |
| **F25 DEV 중지·writer 경합** | ensure와 stop 동시 실행, 첫 검사 후 writer 등장 | stop 확정 이후 자동 시작 0. writer fence 유효성·잠금 역전 없음 | `run/g2-runtime/manage.py:1588`, `scripts/rag_lifecycle_concurrency.py:1162` |
| **F26 graceful 미완료** | console 부재, 긴 drain, 부모 종료 후 descendant 생존 | force fallback 0. 완료 오보고 0. marker·pending 증거 보존 | `run/g2-runtime/manage.py:566`, `run/g2-runtime/manage.py:1105` |
| **F27 poisoned reaper 행** | 정상 행 사이에 `port="bad"` 등 schema 오류 삽입 | 오류 행만 격리. 정상 독립 행 재조정 지속. 원본 보존 | `scripts/agent_port_lease.py:1379`, `scripts/agent_port_lease.py:1418` |
| **F28 reboot 후 cleanup_pending** | 이전 boot의 pending·active·released·외부 점유를 혼합 | pending 보존, 외부 점유 격리, 증명된 stale만 해제 | `scripts/agent_port_lease.py:1393`, `scripts/agent_port_lease.py:1422` |
| **F29 공백형 비밀 flag** | 합성 `--token value`, `--api-key "value"`, `--password value`, `-p value` | 진단·trace·실패 receipt에 원문 값 0. 실제 비밀 사용 금지 | `scripts/runtime_launcher_classify.py:34` |

### 8.1 F19의 구현 계약

`health()`는 HTTP 요청 중 allocation lock을 오래 보유하지 않되, 다음 순서를 지켜야 합니다.

1. 잠금 아래 owner·lease·generation·PID·생성 시각 등 snapshot을 확보합니다.
2. 잠금을 놓고 probe합니다.
3. 잠금을 다시 얻어 snapshot과 현재 identity·generation을 비교합니다.
4. 다르면 성공·실패 모두 **현재 세대의 결과로 귀속하지 않습니다.**
5. CLI `--expected-generation`이 제공되면 최초 검사와 최종 commit 검사 모두 적용합니다.
6. `verify()`의 위임도 같은 계약을 따릅니다.

현재 코드는 실패 probe 뒤 owner와 `state=="running"`만 확인하여 새 세대의 상태를 `unhealthy`로 바꿀 수 있는 구조입니다. 근거는 `scripts/agent_port_lease.py:1069`입니다.

### 8.2 조합 검증

단독 fault PASS만으로 composability를 수락하지 않습니다.

| 조합 | 확인할 경계 |
|---|---|
| F18 → F20 | restart storm의 첫 controller crash 뒤 중복 launch 방지 |
| F25 → F26 | 중지 래치가 있는 graceful pending을 watchdog이 복구하지 않는지 |
| F16 + F23 | 손상 lease와 OS 관측 실패를 동시에 free로 오인하지 않는지 |
| F19 + release/reacquire | 이전 세대의 성공 응답까지 새 lease에 귀속되지 않는지 |
| F17 + F15 | 경로 신뢰·복수 listener 중 하나라도 실패하면 kill 권한을 부여하지 않는지 |
| F28 + F27 | reboot·손상 행이 있어도 pending 보존과 독립 행 처리가 양립하는지 |

### 8.3 세 관점

| 관점 | 분석과 채택 조건 |
|---|---|
| **긍정 관점** | 각 경계를 명시적인 mutation 수·identity·hash·reason으로 검증하여 “거부해야 할 때 아무것도 하지 않았다”는 증거를 남깁니다. |
| **부정 관점** | mock이 OS 다중 listener나 reparse 경합을 대신할 수 없습니다. 한 fault의 거부가 다른 서비스의 복구를 전역 차단하는지도 확인해야 합니다. |
| **역발상 관점** | 기존 focused suite에 재현 가능한 반례를 추가하는 편이 거대한 새 chaos 도구보다 낫습니다. OS가 허용하지 않는 fixture를 억지로 만드는 대신, 합성 계약 검사와 실제 OS 가능성 검사를 분리합니다. |

“zero-defect”는 무한한 무결함 보장이 아니라 **정의된 수락 표에서 안전 위반이 0건이어야 한다는 릴리스 조건**으로 사용합니다.

---

## 9. 보존 계약과 적용 순서

### 9.1 변경 금지·호환 계약

| 대상 | 보존 계약 |
|---|---|
| MAIN `18180–18182` | 종료·재시작·재바인딩·전환 실험 금지 |
| 시스템 Caddy `80/443` | reload·config patch·route 변경 금지 |
| `configs/orchestration-zones.yaml` | `fixed_core` 수정 금지 |
| `main/java/**` | 이번 패치 범위에서 변경 금지 |
| v1 `lookup_port_owner()` | 정확한 8키 유지 |
| 파일·예약 작업 | 삭제·비활성화 0건 |
| `cleanup_pending` | TTL·reboot로 자동 해제 금지 |
| 기존 정상 서비스 | identity가 불명확하면 종료하지 않음 |

v1 8키는 다음과 같습니다.

```text
port, owner, session, service, pid, state, leaseId, expiresAtUtc
```

근거는 `scripts/agent_port_lease.py:1631`, `scripts/agent_port_lease.py:1637`, `scripts/agent_port_lease.py:1646`입니다. 세대·부팅·격리 설명은 기존 opt-in v2 또는 별도 receipt에 두며 기본 반환값을 확장하지 않습니다.

### 9.2 향후 적용의 최소 순서

1. **workerctl 잠금과 입력 검증**
   - 포트별 직렬화, 중첩 잠금 제거, stop 전 입력 검증, `18182` 보호.
2. **DEV 종료 의사와 graceful stop**
   - marker의 지속성·실패 보존을 먼저 구현하고 실제 종료를 검증.
3. **PostBoot DEV 위임**
   - `ensure-dev`의 gate가 완성된 뒤 런처를 교체.
4. **리스 재조정**
   - schema·관측 실패·세대 검사를 완성한 뒤 부팅 순서에 연결.
5. **짝지은 성능 측정**
   - 안전 fault 수락 이후 동일 artifact·호스트 조건으로 실행.
6. **레거시 전환 검토**
   - 정본의 복구·rollback 증거와 현재 task readback을 확보한 뒤 별도 승인 대상으로 제안.

PostBoot의 런처 교체를 먼저 적용하면 중지·writer gate가 없는 `ensure-dev`에 새 요청자가 추가됩니다. 이 순서는 피해야 합니다.

---

## 10. 검증 현황과 최종 수락 경계

| 검사 | 이번 상태 | 증거 또는 다음 검증 |
|---|---|---|
| 기준 브랜치·HEAD·핵심 소스 hash | **PASS** | 전달 기준과 현재 디스크 일치 |
| 세 수정 지점과 실제 호출 경계 조사 | **PASS** | 본문에 현재 `file:line` 제시 |
| 루트 BAT 50개 집합 확인·분류 | **PASS** | 현재 50개, 기존 개별 inventory와 대응 |
| 25개 작업의 영수증 기반 거버넌스 | **PASS** | D03의 25행에 owner·조치 계약 부여 |
| 세 관점·paired benchmark·fault·보존 계약 작성 | **PASS** | 본 산출물 |
| 예약 작업 현재 정의·상태 재대조 | **NOT_RUN** | 조회 접근 거부로 현재 증거 확보 실패 |
| 보호 포트 현재 identity 재대조 | **NOT_RUN** | 소켓 조회 접근 거부로 현재 증거 확보 실패 |
| 합성 반례 테스트 본문 | **NOT_RUN** | 실행 래퍼 단계 실패 |
| 변경 후 focused regression | **NOT_RUN** | 패치 미적용 |
| 실제 worker restart storm·crash 회복 | **NOT_RUN** | 격리 포트·실제 OS listener 검증 필요 |
| DEV graceful·freshness·동일 세대 SSE | **NOT_RUN** | 역할 marker·graceful 패치 후 검증 필요 |
| 실제 reboot 재조정 | **NOT_RUN** | 격리 상태 manifest와 부팅 영수증 필요 |
| A/B 성능 실험 | **NOT_RUN** | 고정된 두 구현과 동일 artifact 필요 |

**Wave-2 구현 승격은 아직 수락할 수 없습니다.** 수락을 막는 핵심은 DEV 의도·writer gate의 부재, 잠금만으로 해결되지 않는 stale 요청·형제 서비스 경계, 그리고 schema·OS 관측 실패를 free와 구분하지 못하는 복구 경로입니다. 위 계약을 적용한 뒤 F15–F29와 조합 검증에서 외부 프로세스 신호·보호 대상 변경·잘못된 재할당이 모두 0건이어야 합니다.

LOOP_CHECKS: 5/13
