**판정: WP5-5와 DEV 부분 갱신은 Wave-2 보완 설계를 확정할 수 있지만, 현재 구현의 최종 수락은 HOLD입니다.** 이번 검토에서 파일 수정·삭제, 서비스 재시작, 예약 작업 변경, Caddy 설정 변경은 실행하지 않았습니다. 아래 패치 계약과 명령은 후속 구현·검증용이며, 실행하지 않은 항목은 `NOT_RUN`으로 표시합니다.

현재 확인한 브랜치는 `codex/owned-runtime-browser-restart`, HEAD는 `10c49d72fd2f97d4b49db69bac68a1a276ace27d`입니다. 사용자가 마지막으로 제공한 `dirty=4152`는 공유 작업트리의 상태 신호로만 취급하며, 그 변경을 이 검토의 변경으로 귀속하지 않습니다.

이번 Wave-2의 핵심 진전은 다음 다섯 가지입니다.

1. **경로 검증은 argfile뿐 아니라 영수증 파일과 모든 중간 디렉터리를 포함해야 합니다.** `resolve()` 후 검사만으로는 원래 경로의 junction을 찾을 수 없고, `lstat()` 순회만으로도 동시 교체 경쟁을 완전히 제거하지 못합니다.
2. **DEV의 기존 `STALE_BUILD_ID`에는 비교 대상 JAR 선택 문제가 포함돼 있습니다.** 실행 중인 DEV의 build ID는 기록된 DEV release JAR과 일치했습니다. 그러나 현재 소스가 더 최신이라는 별도 문제는 남아 있습니다.
3. **`stop_dev()` 한 곳의 변경으로 graceful refresh가 완성되지 않습니다.** 실제 `refresh_dev()`와 `ensure_dev(restart=True)`에도 비 graceful 종료 경로가 있습니다.
4. **현재 STATIC 경로는 overlay sync 구현이 아닙니다.** 디스크 검증만 하며, DEV의 실제 제공 자산을 입증하는 계약도 충분하지 않습니다.
5. **현재 `18310`은 inspect-only입니다.** router의 재시작 명령을 그대로 실행하는 방식은 기존 보호 계약과 충돌합니다.

---

**1. 현재 근거와 보존 범위**

이번 세션에서 직접 관측한 결과입니다. 과거 Wave-1 측정과 구분합니다.

| 확인 대상 | 이번 세션 결과 | 증거의 한계 |
|---|---|---|
| MAIN `18180–18182` | 세 포트 모두 PID `30908` | `netstat`의 listener 관측이며 프로세스 생성 시각·실행 파일 경로까지 재검증한 것은 아님 |
| 시스템 Caddy `80/443` | 두 포트 모두 PID `13496` | 동일 |
| DEV `18190–18192` | 세 포트 모두 PID `3396` | 동일 |
| DEV `18191/actuator/info` | HTTP `200`, `10c49d72-dirty-20261205-062412` | build ID 관측이며 소스 전체 최신성 증명은 아님 |
| CIM 소켓 조회 | 권한 거부 | 실패를 PASS로 계산하지 않음. 별도 `netstat` 조회는 성공 |
| 주요 Python 파일 7개 | 메모리 내 AST 파싱 PASS | 실행·회귀·런타임 성공을 뜻하지 않음 |
| WP5-5 경로 반례 | 외부로 해석되는 G2 경로의 합성 영수증 수락 재현 | 파일시스템 API를 mock한 합성 검사. 실제 junction 생성 실험은 `NOT_RUN` |
| `mask()` 비밀 입력 11개 | **9개 노출**, 2개 차단 | 합성 canary 검사 |
| benign 입력 5개 | 2개 보존, **3개 과잉 마스킹** | 합성 검사 |
| router manual-only 실행 | 실행 0개·스킵 1개인데 `ok=true` | 메모리 내 runner 검사. 서비스 명령 실행 없음 |

현재 SHA-12도 다음과 같이 확인했습니다.

| 파일 | SHA-12 |
|---|---|
| `scripts/runtime_launcher_classify.py` | `97efeb23a75e` |
| `scripts/scoped_reload_router.py` | `6aa2af95f739` |
| `scripts/python_worker_ctl.py` | `de6cf5b6721f` |
| `run/g2-runtime/manage.py` | `91a47ca1d660` |
| `scripts/post_boot_recover.py` | `8edb1854c7d8` |
| `scripts/agent_port_lease.py` | `74264811cfcf` |
| `proc-toolkit/pex/ports/ports.py` | `ffb278375582` |
| `scripts/port_reload/port_registry.json` | `88179bf079c7` |
| `configs/orchestration-zones.yaml` | `b139c48eeb8a` |

`main/java/**`, `fixed_core`, MAIN, 시스템 Caddy를 변경하는 작업은 실행하지 않았습니다. 다만 **다른 작업자의 동시 변경까지 없었다는 주장이나 `main/java/**` 전체의 Wave-1 preimage 일치 주장은 하지 않습니다.**

v1 `lookup_port_owner`의 보존 대상은 정확히 다음 8개 키입니다.

```text
port, owner, session, service, pid, state, leaseId, expiresAtUtc
```

기존 회귀가 이 집합을 명시합니다. 이번 설계에서 보충할 분류·갱신 근거는 별도 영수증에 두고 v1 반환값에 추가하지 않습니다. 근거: [`scripts/test_port_engine_redesign_wp5.py:119`](/C:/AbandonWare/demo-1/demo-1/src/scripts/test_port_engine_redesign_wp5.py:119), [`scripts/test_port_engine_redesign_wp5.py:136`](/C:/AbandonWare/demo-1/demo-1/src/scripts/test_port_engine_redesign_wp5.py:136).

---

**2. WP5-5 경로 경계: 해석된 경로의 포함 관계와 원래 경로의 reparse 검사는 별개입니다.**

현재 `_verify_g2_argfile_receipt()`는 `g2_dir`, `runs_dir`를 먼저 resolve하고, argfile이 그 `runs_dir` 안에 있는지 확인합니다. 이때 기준 디렉터리 자체가 checkout 밖으로 이동하면 argfile도 함께 외부 경로 안에 들어가는 구조입니다. 영수증 `<role>.json`도 `is_file()` 후 바로 읽습니다.

근거: [`scripts/runtime_launcher_classify.py:80`](/C:/AbandonWare/demo-1/demo-1/src/scripts/runtime_launcher_classify.py:80), [`scripts/runtime_launcher_classify.py:85`](/C:/AbandonWare/demo-1/demo-1/src/scripts/runtime_launcher_classify.py:85), [`scripts/runtime_launcher_classify.py:90`](/C:/AbandonWare/demo-1/demo-1/src/scripts/runtime_launcher_classify.py:90), [`scripts/runtime_launcher_classify.py:110`](/C:/AbandonWare/demo-1/demo-1/src/scripts/runtime_launcher_classify.py:110).

이번 합성 검사에서는 `root/run/g2-runtime`의 해석 결과를 sibling 영역의 외부 디렉터리로 매핑하고, PID·포트·역할·생성 시각·SHA가 일치하는 합성 영수증을 제공했습니다. **현재 함수가 이를 수락했습니다.** 반면 `_is_within(src2/…, src)` 자체는 거부했습니다. 따라서 기존 결함을 “현재 코드가 단순 문자열 prefix 비교를 한다”라고 설명하면 부정확합니다. **현재 포함 관계 비교의 기준점이 외부로 이동할 수 있다는 것이 재현된 결함입니다.**

| 관점 | Wave-2 설계·방어 계약 |
|---|---|
| **긍정 관점** | 신뢰된 `root.resolve(strict=True)`를 고정하고, 그 지점부터 `run → g2-runtime → runs → <run> → java.args`의 **원래 경로 각 성분**을 `os.lstat()`으로 검사합니다. `stat.S_ISLNK(st_mode)` 또는 `st_file_attributes & 0x400`이면 거부합니다. 영수증 `<role>.json`에도 동일한 경계를 적용합니다. 이후 해석된 최종 경로에 Windows case 정규화를 적용한 component 기반 `relative_to(root)`를 수행합니다. |
| **부정 관점** | 경로를 먼저 resolve하면 junction 흔적이 사라집니다. 마지막 파일만 `is_symlink()`로 검사하면 중간 junction을 놓칩니다. `lstat()` 검사 후 파일을 다시 경로로 열면 그 사이 교체하는 TOCTOU가 남습니다. 접근 거부·미존재·순환 링크·예상하지 못한 객체 형식은 성공으로 축약하지 않고 검증 불가로 반환해야 합니다. |
| **역발상 관점** | classifier는 읽기 전용 분류기입니다. 모든 검증 불확실성을 `UNKNOWN`으로 반환하고, 기존 종료 도구가 독립적으로 소유권을 검증하도록 유지하는 편이 새로운 범용 파일시스템 권한 계층을 만드는 것보다 단순합니다. `MAIN_LAUNCHER` 분류 결과를 종료 권한으로 사용하지 않는 계약이 우선입니다. |

Python의 Windows `lstat()`은 symbolic link와 directory junction 같은 name-surrogate reparse point를 대상으로 동작하며, Windows 속성에는 `st_file_attributes`가 제공됩니다. 실행 환경은 이번 검사에서 Python `3.11.15`였습니다. 근거: [Python 3.11 `os` 공식 문서](https://docs.python.org/3.11/library/os.html#os.lstat).

구체적 패치 계약은 다음과 같습니다.

- **경로 문법 검증:** drive-relative 경로, 허용하지 않은 UNC/device namespace, alternate data stream, `..` 성분을 통한 우회를 거부합니다. 명령행 argfile token과 영수증 argfile 모두 검사합니다.
- **검사 순서:** 원래 경로의 성분 검사 → 최종 resolve → case 정규화된 component 포함 관계 검사 → 파일 종류·크기 확인 → 동일하게 검증된 파일의 바이트 읽기·SHA 검사 순서로 고정합니다.
- **영수증 경계:** `main.json`, `dev.json`, `candidate.json`도 일반 파일이어야 합니다. 영수증 symlink를 통해 외부 JSON을 읽는 경우를 차단합니다.
- **크기 제한:** 현재 `512 KiB` argfile 제한을 유지합니다. 영수증 JSON에도 별도의 작은 상한을 둡니다.
- **오류 출력:** 경로 검증 실패 때 원문 명령행이나 영수증 내용을 예외에 넣지 않습니다. 실패 단계와 reason code만 출력합니다.
- **경쟁 방어 수준 명시:** pre/post `lstat()` 재검사는 변경 탐지 보강입니다. **적대적 동시 교체까지 제거했다는 증거는 아닙니다.** 그 수준이 수락 조건이면 Windows handle 기반 최종 경로·파일 식별 확인과 필요한 부모 경로 고정까지 검증해야 합니다. 그 구현이 없으면 해당 경쟁 검증을 `NOT_RUN` 또는 미충족으로 남깁니다.
- **권한 분리:** argfile SHA와 영수증 일치는 내용 일관성 근거입니다. 동일 사용자 권한의 임의 작성자가 양쪽을 위조할 수 있는 상황에서 독립적인 권한 증명이 되지는 않습니다. WP5-2의 trusted receipt 문제를 WP5-5 분류 강화로 해결했다고 보고하면 안 됩니다.

필수 반례는 다음과 같습니다.

| 입력·장애 | 기대 결과 |
|---|---|
| 정상 checkout 내부 일반 파일 | 기존 PID·역할·포트·시간·SHA 조건을 모두 만족할 때만 수락 |
| `src2` sibling | 거부 |
| `run`, `g2-runtime`, `runs`, `<run>`, `java.args` 각각의 symlink/reparse | 각각 거부 |
| `<role>.json` symlink/reparse | 거부 |
| checkout 내부 다른 위치를 가리키는 junction | reparse 금지 계약에 따라 거부 |
| 검사 도중 파일·디렉터리 교체 | 변경 감지 시 거부. 적대적 경쟁 완전 방어는 별도 증명 |
| 접근 거부·깨진 링크·순환 링크·과대 파일 | 검증 불가 또는 거부, 비밀값 출력 0건 |

후속 구현에서는 기존 테스트 메서드에 위 반례를 추가한 뒤 다음 명령으로 확인합니다. **현재 `NOT_RUN`이며, 기존 메서드만 재실행해도 신규 반례 전체가 자동 포함되는 것은 아닙니다.**

```powershell
python -B -m unittest scripts.test_port_engine_redesign_wp5.TestPortEngineRedesignWP5.test_runtime_launcher_classify_receipt_and_counterexamples
```

---

**3. CLI 비밀값 마스킹: 비밀 이름의 부분 문자열 탐색을 줄이고, 인자 경계를 정확히 구분해야 합니다.**

현재 `SECRETISH`는 `Bearer`와 `key=value`·`key:value` 계열에 집중합니다. `mask()`는 이를 치환한 뒤 classifier의 명령행 출력에 사용됩니다.

근거: [`scripts/runtime_launcher_classify.py:34`](/C:/AbandonWare/demo-1/demo-1/src/scripts/runtime_launcher_classify.py:34), [`scripts/runtime_launcher_classify.py:153`](/C:/AbandonWare/demo-1/demo-1/src/scripts/runtime_launcher_classify.py:153), [`scripts/runtime_launcher_classify.py:228`](/C:/AbandonWare/demo-1/demo-1/src/scripts/runtime_launcher_classify.py:228), [`scripts/runtime_launcher_classify.py:246`](/C:/AbandonWare/demo-1/demo-1/src/scripts/runtime_launcher_classify.py:246).

이번 합성 결과는 다음과 같습니다. 표의 값은 실제 자격증명이 아닌 canary입니다.

| 입력 형태 | 현재 결과 |
|---|---|
| `--token VALUE` | 노출 |
| `--api-key "VALUE WITH SPACE"` | 노출 |
| `--secret VALUE` | 노출 |
| `--password VALUE` | 노출 |
| `--client-secret VALUE` | 노출 |
| `-p VALUE` | 노출 |
| `-H "Authorization: Basic VALUE"` | **Basic payload 노출** |
| `-H "Authorization: Bearer VALUE"` | 차단 |
| `curl -u USER:PASS` | 노출 |
| `https://USER:PASS@host` | 노출 |
| `-Dspring.datasource.password=VALUE` | 차단 |
| `--server.port=18180` | 보존 |
| `--token-budget 500` | 보존 |
| `--token-budget=500` | **과잉 마스킹** |
| `--monkey=banana` | **과잉 마스킹** |
| `--public-key=public.pem` | **과잉 마스킹** |

`Authorization: Basic …`에서는 scheme만 가리고 payload를 남길 수 있으므로, “Authorization 문자열이 치환됐다”는 검사로 충분하지 않습니다. **비밀 canary 자체가 최종 직렬화 출력에서 사라졌는지** 검사해야 합니다.

저장소 caller 조사에서도 구분이 필요했습니다.

| 실제 확인한 사용 | 설계에 주는 의미 |
|---|---|
| `scripts/local_debug_token.py:300`의 `--token` | 공백 분리 CLI 비밀값 처리 필요 |
| `scripts/dynamic_rag_jev_pipeline.py:701`의 `--api-key` | Python CLI의 실제 비밀 옵션 |
| `scripts/g2_agent_probe.ps1:157`의 Authorization header 구성 | header 전체 payload 처리 필요 |
| `run/g2-runtime/manage.py:777`의 Spring password 인자 | Spring property 문법 처리 필요 |
| `scripts/domain_optional_https.ps1:463`, `:834`의 Caddy `--config`, `--adapter` | 일반 설정 인자를 비밀값으로 오인하지 않아야 함 |
| `scripts/rag_server_coord.py:823`의 `--user-requested` | `--user` prefix 정규식이 benign flag를 삼키면 안 됨 |

`-u`, URL userinfo, `--client-secret`, `-p` 등은 요구된 수락 입력에 포함하되, **모두가 이번 조사에서 실제 운영 caller로 확인됐다고 주장하지 않습니다.**

| 관점 | Wave-2 설계·방어 계약 |
|---|---|
| **긍정 관점** | 인자 span을 보존하면서 정확한 옵션명과 값 영역을 식별합니다. 긴 비밀 옵션, Authorization 계열 header, curl 인증, URL userinfo, Spring property를 단계적으로 마스킹합니다. 마지막에 알려진 raw token 형식 보강 검사를 수행하고, **마스킹 완료 후** 출력 길이를 자릅니다. |
| **부정 관점** | `key`·`token` 부분 문자열 탐색은 `monkey`, `token-budget`을 오인합니다. 반대로 값 길이·문자 집합 제한은 짧은 비밀번호와 공백·특수문자 비밀값을 놓칩니다. 닫히지 않은 따옴표, 중복 옵션, shell wrapper, JSON payload는 단일 정규식의 한계입니다. 해석 불가 시 원문을 그대로 출력하면 안 됩니다. |
| **역발상 관점** | 진단에 전체 cmd가 필수인 것은 아닙니다. 실행 파일명, 검증된 role·port, receipt 검증 결과만 allowlist로 출력하면 오탐과 누출 가능성을 함께 줄일 수 있습니다. 저장소의 기존 `redact_cmdline()`도 재사용 후보지만, 그대로 대체하기 전에 같은 반례표를 통과시켜야 합니다. |

기존 helper는 URL userinfo·공백 분리 비밀 key·raw token 등을 처리하지만 quoted value와 header 전체 payload까지 완전하다는 근거는 없습니다. 근거: [`scripts/agent_eye/contracts.py:21`](/C:/AbandonWare/demo-1/demo-1/src/scripts/agent_eye/contracts.py:21), [`scripts/agent_eye/contracts.py:169`](/C:/AbandonWare/demo-1/demo-1/src/scripts/agent_eye/contracts.py:169).

권장 정규식·해석 계약은 다음과 같습니다. 아래는 **설계용 패턴이며 현재 적용된 코드가 아닙니다.**

```text
긴 비밀 옵션명:
(?i)(?<!\S)--(?:token|api[-_]key|secret|password|passwd|client[-_]secret|access[-_]token)(?==|\s|$)

Spring/JVM property 이름:
(?i)(?<!\S)(?:-D|--)[A-Za-z0-9_.-]*[.-](?:password|passwd|secret|token|api[-_]?key)=

인증 header 이름:
(?i)^(?:authorization|proxy-authorization|cookie|x-api-key)\s*:

URL userinfo:
scheme://userinfo@host
→ userinfo 전체를 마스킹하고 scheme·host만 보존
```

이 패턴은 비밀값의 위치를 찾는 출발점입니다. 실제 값 소비는 다음 규칙을 적용해야 합니다.

- `--token=VALUE`와 `--token VALUE`를 모두 처리하되 `--token-budget`, `--token-path`를 같은 옵션으로 보지 않습니다.
- `-H`·`--header`의 값이 인증 header이면 **scheme을 포함한 payload 전체**를 마스킹합니다. `Content-Type` 같은 일반 header는 보존할 수 있습니다.
- curl의 `-u`·`--user`, `-U`·`--proxy-user`, `--oauth2-bearer`는 정확한 옵션 경계로 처리합니다.
- `-p`는 실행 도구에 따라 의미가 다릅니다. 도구별 비밀 옵션으로 확인된 경우에만 그 의미로 처리하고, 도구를 판별할 수 없는 진단은 원문 cmd 생략을 안전 기본값으로 둡니다.
- 비밀값에 최소 길이를 두지 않습니다. 숫자 비밀번호도 마스킹합니다.
- `--password=` 같은 빈 값이 다음 benign 옵션을 삼키지 않아야 합니다.
- curl의 `--data*`, `--json` 같은 임의 payload는 내용을 안전하게 해석할 수 없으면 전체 payload를 생략합니다. `@file`을 따라 파일을 열어 비밀을 탐색하지 않습니다.
- Windows command line과 Python `argv`가 동일한 quoting 문법이라는 가정을 하지 않습니다. `shlex.split()`만으로 Windows 명령행 전체를 처리하지 않습니다.
- 마스킹을 분류 로직의 입력 변형으로 사용하지 않습니다. 내부 판정과 출력 정제를 분리하고, 출력 직전에 정제합니다.
- stdout뿐 아니라 `chain[].cmd`, `foreignLaunchers[].cmd`, 예외 문자열 등 모든 출력 경계를 검사합니다.

후속 구현 후 실행할 정확한 기존 회귀 명령은 다음과 같습니다. **`NOT_RUN`**입니다.

```powershell
python -B -m unittest scripts.test_port_engine_redesign_wp5.TestPortEngineRedesignWP5.test_runtime_launcher_classify_receipt_and_counterexamples
```

신규 수락 기준은 **비밀 canary 잔존 0건**, benign flag 변경 0건, 중복·quoted·빈 값·malformed quoting 처리 확인입니다. 현재 기존 회귀는 equals 형태 quoted secret과 Bearer 사례를 포함하지만, 위 공백 분리·Basic·userinfo 반례 전체를 포함하지 않습니다. 근거: [`scripts/test_port_engine_redesign_wp5.py:491`](/C:/AbandonWare/demo-1/demo-1/src/scripts/test_port_engine_redesign_wp5.py:491).

---

**4. DEV 최신성: 비교 대상 선택, 소스 최신성, 실행 동일성을 세 축으로 분리해야 합니다.**

이번 조사에서 확인한 시간과 ID입니다.

| 대상 | 현재 확인값 |
|---|---|
| `NaverSearchService.java` mtime | `2026-12-05T12:41:10.501962+00:00` |
| 기본 `build/libs/src111_merge15.jar` mtime | `2026-12-04T19:17:53.159804+00:00` |
| 기본 JAR build ID | `unknown-dirty-20261205-041744` |
| DEV 기록 release | `run/g2-runtime/releases/boot-b5b492363ae46ec13060` |
| DEV release `app.jar` build ID | `10c49d72-dirty-20261205-062412` |
| DEV live `/actuator/info` build ID | **동일한 `10c49d72-dirty-20261205-062412`** |

DEV의 PID·역할·release·검증 시각은 [`run/g2-runtime/dev.json:4`](/C:/AbandonWare/demo-1/demo-1/src/run/g2-runtime/dev.json:4), [`run/g2-runtime/dev.json:14`](/C:/AbandonWare/demo-1/demo-1/src/run/g2-runtime/dev.json:14), [`run/g2-runtime/dev.json:37`](/C:/AbandonWare/demo-1/demo-1/src/run/g2-runtime/dev.json:37)에 있습니다.

따라서 기존 결과는 다음처럼 해석해야 정확합니다.

- **사실 A:** 기본 JAR은 현재 소스보다 오래됐습니다.
- **사실 B:** 기본 JAR과 DEV live build ID는 다릅니다.
- **사실 C:** 기록된 DEV release JAR과 DEV live build ID는 일치합니다.
- **미증명:** 현재 소스 전체가 그 DEV JAR에 반영됐는지, 실제 실행 JAR의 SHA까지 동일한지.

기존 probe는 기본 `build/libs`에 JAR이 있으면 split output 탐색을 제한합니다. `auto`에서는 artifact mtime으로 JAR/classes 중 최신값을 쓰면서 identity는 JAR에서 선택할 수 있고, live ID 불일치가 최종 verdict를 `STALE_BUILD_ID`로 덮어쓸 수 있습니다. 근거: [`scripts/build_freshness_probe.py:255`](/C:/AbandonWare/demo-1/demo-1/src/scripts/build_freshness_probe.py:255), [`scripts/build_freshness_probe.py:284`](/C:/AbandonWare/demo-1/demo-1/src/scripts/build_freshness_probe.py:284), [`scripts/build_freshness_probe.py:569`](/C:/AbandonWare/demo-1/demo-1/src/scripts/build_freshness_probe.py:569).

또한 현재 `classes` 탐색은 `build/classes` 전체를 순회합니다. 기존 영수증의 newest class는 `chatUiTest` 산출물이었습니다. **제품 main classes와 테스트 classes를 섞은 최신 mtime으로 실행 제품을 신선하다고 판정해서는 안 됩니다.** 기존 기록: [`var/port-engine-poc/agy-commander-harness/dev_preview_verify.json:127`](/C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/agy-commander-harness/dev_preview_verify.json:127).

| 관점 | Wave-2 설계·방어 계약 |
|---|---|
| **긍정 관점** | build receipt가 지정한 정확한 JAR 경로·SHA·build ID·입력 fingerprint를 연결합니다. `artifact-kind=jar`로 packaged runtime을 검증하고, source→artifact와 artifact→live를 별도 필수 조건으로 유지합니다. |
| **부정 관점** | mtime은 파일 복사·시계·소스 touch에 영향받습니다. build ID 일치만으로 전체 소스 포함을 증명할 수 없습니다. `/actuator/info`가 비어 있거나 막혔을 때도 기존 코드가 반드시 FAIL하지는 않습니다. `--warn-only`는 verdict와 무관하게 exit 0이므로 승격 조건으로 쓰면 안 됩니다. |
| **역발상 관점** | 자동으로 가장 최신 JAR을 찾는 범위를 늘리기보다, 기존 build receipt의 정확한 출력 디렉터리를 `--build-dir`로 지정하는 편이 작고 예측 가능합니다. 일반 진단 probe와 엄격한 갱신 수락 gate를 구분하면 기존 관측 도구의 호환성을 지킬 수 있습니다. |

현재 `read_live_build_id()`는 누락·오류 시 `None`을 반환하고, 최종 mismatch 검사도 양쪽 ID가 있을 때만 작동합니다. 따라서 **기존 `freshnessPassed=true`만으로 strict identity 확인이 끝났다고 볼 수 없습니다.** 근거: [`scripts/build_freshness_probe.py:315`](/C:/AbandonWare/demo-1/demo-1/src/scripts/build_freshness_probe.py:315), [`scripts/build_freshness_probe.py:573`](/C:/AbandonWare/demo-1/demo-1/src/scripts/build_freshness_probe.py:573), [`scripts/build_freshness_probe.py:625`](/C:/AbandonWare/demo-1/demo-1/src/scripts/build_freshness_probe.py:625).

후속 수락은 다음 논리곱으로 정의하는 것이 적절합니다.

```text
DEV_REFRESH_ACCEPTED =
  요청된 입력 fingerprint가 검증 시점에도 동일
  AND 테스트 실제 실행 수 > 0
  AND 테스트 실패·오류 = 0
  AND 선택된 Boot JAR이 정확히 1개
  AND build receipt SHA = 검증 JAR SHA = staged JAR SHA
  AND artifact build ID가 비어 있지 않음
  AND live build ID가 비어 있지 않으며 artifact ID와 일치
  AND DEV listener와 관리 영수증의 프로세스 동일성이 검증됨
  AND DEV health·필수 자산 검증 통과
  AND MAIN·시스템 Caddy 보호 대상에 변경 없음
```

소스 입력에는 Java뿐 아니라 resources, 빌드 스크립트와 dependency lock 등 빌드에 영향을 주는 항목을 포함해야 합니다. active source 선언은 [`build.gradle.kts:910`](/C:/AbandonWare/demo-1/demo-1/src/build.gradle.kts:910), split output 경로는 [`build.gradle.kts:30`](/C:/AbandonWare/demo-1/demo-1/src/build.gradle.kts:30)에 있습니다. 이 검토에서 해당 설정이나 `main/java/**`를 수정할 필요는 없습니다.

---

**5. DEV 갱신 순서: 기존 연결을 살리되, 검증 콜백을 실제 수락 경계로 사용해야 합니다.**

현재 `vibe_chat_refresh.build()`는 split output으로 focused test와 `bootJar`를 만들고, 테스트 실행 수·실패·JAR 개수·SHA를 확인한 뒤 곧바로 apply합니다. `before_apply` 콜백은 이미 존재합니다.

근거: [`scripts/vibe_chat_refresh.py:324`](/C:/AbandonWare/demo-1/demo-1/src/scripts/vibe_chat_refresh.py:324), [`scripts/vibe_chat_refresh.py:340`](/C:/AbandonWare/demo-1/demo-1/src/scripts/vibe_chat_refresh.py:340), [`scripts/vibe_chat_refresh.py:353`](/C:/AbandonWare/demo-1/demo-1/src/scripts/vibe_chat_refresh.py:353), [`scripts/vibe_chat_refresh.py:377`](/C:/AbandonWare/demo-1/demo-1/src/scripts/vibe_chat_refresh.py:377).

권장 연결 순서는 다음과 같습니다.

```text
변경 입력·target=dev 고정
→ focused test 선택
→ split output build
→ build receipt와 정확한 JAR SHA 검증
→ before_apply에서 source/JAR binding 및 격리 smoke 검증
→ 입력 fingerprint 재확인
→ manage.py refresh-dev
→ DEV 소유권·build ID·health·자산 확인
→ 실제 제공 결과를 포함한 최종 영수증
```

| 관점 | Wave-2 설계·방어 계약 |
|---|---|
| **긍정 관점** | 기존 `before_apply`와 `manage.py refresh-dev`를 연결해 검증 실패 시 기존 DEV를 종료하기 전에 멈춥니다. 새 orchestration daemon 없이 기존 단계의 책임을 명확히 할 수 있습니다. |
| **부정 관점** | 현재 build receipt에는 smoke가 요구하는 source/classes/assets binding 전체가 없습니다. 단순히 smoke 명령을 추가하면 완성되는 연결이 아닙니다. 빌드 중 다른 작업자가 소스를 바꾸거나, 검증 후 JAR을 바꾸는 경쟁도 차단해야 합니다. |
| **역발상 관점** | binding 생성 계약이 준비되지 않았다면 `manage.py`의 기존 candidate 검증과 명시적 JAR·ID 검증부터 강화하는 단계적 접근이 더 작습니다. 불완전한 binding을 자동 생성해 검증된 것처럼 표시하는 것보다 미충족 경계를 그대로 남기는 편이 낫습니다. |

`smoke_isolated_jar.py`는 smoke 모드에서 `--binding-file`을 요구하며, binding에는 source/build manifest, sources·classes·assets가 필요합니다. 또한 live ID가 **존재하고 다를 때** mismatch를 발생시키므로, strict gate에서는 누락 ID도 따로 거부해야 합니다.

근거: [`scripts/smoke_isolated_jar.py:293`](/C:/AbandonWare/demo-1/demo-1/src/scripts/smoke_isolated_jar.py:293), [`scripts/smoke_isolated_jar.py:321`](/C:/AbandonWare/demo-1/demo-1/src/scripts/smoke_isolated_jar.py:321), [`scripts/smoke_isolated_jar.py:659`](/C:/AbandonWare/demo-1/demo-1/src/scripts/smoke_isolated_jar.py:659), [`scripts/smoke_isolated_jar.py:976`](/C:/AbandonWare/demo-1/demo-1/src/scripts/smoke_isolated_jar.py:976).

후속 실행 명령은 다음과 같습니다. **모두 `NOT_RUN`이며, 쓰기 가능한 후속 구현 세션에서만 사용합니다.** 특히 현재 첫 번째 명령은 build 후 DEV apply까지 진행하므로, `before_apply` 검증 연결을 먼저 완료해야 합니다.

```powershell
# 기본 테스트 두 개를 명시한 DEV build/refresh 경로.
python -B scripts/vibe_chat_refresh.py build `
  --test com.example.lms.service.ChatWorkflowFinalVerificationReleaseGateTest `
  --test com.example.lms.service.FinalVerifierRuntimeContractTest

# 아래 변수는 검증된 동일 build receipt에서 가져와야 한다.
# $devJar: receipt.jar
# $devJarSha256: receipt.sha256
# $buildStartedAt: receipt.startedAt
# $binding: 동일 JAR/source manifest를 연결한 검증 binding
# $smokeOutput: 해당 실행 전용 출력 디렉터리
# $mainPid: 실행 직전 다시 확인한 MAIN PID

python -B scripts/smoke_isolated_jar.py `
  --jar $devJar `
  --output $smokeOutput `
  --binding-file $binding `
  --health-static-only `
  --protected-pid $mainPid

python -B run/g2-runtime/manage.py refresh-dev `
  --boot-jar $devJar `
  --sha256 $devJarSha256 `
  --verified-at $buildStartedAt
```

`--verified-at`이라는 이름과 달리 현재 `vibe_chat_refresh.apply()`는 `receipt.startedAt`을 전달합니다. 이 값을 임의로 완료 시각으로 바꾸면 기존 순서 fencing 의미가 달라질 수 있으므로, 의미를 명문화한 뒤 유지해야 합니다. 근거: [`scripts/vibe_chat_refresh.py:419`](/C:/AbandonWare/demo-1/demo-1/src/scripts/vibe_chat_refresh.py:419).

새 build output에 대한 probe는 다음처럼 **정확한 build 디렉터리**를 지정합니다. `$devBuildDir`는 그 JAR의 `libs` 부모이며, 해당 디렉터리에 대상 Boot JAR이 하나라는 선행 검증이 필요합니다.

```powershell
python -B scripts/build_freshness_probe.py `
  --root . `
  --port 18191 `
  --src-root main/java `
  --src-root main/resources `
  --build-dir $devBuildDir `
  --artifact-kind jar `
  --check-live-info `
  --json
```

기대 결과는 exit `0`, `verdict=FRESH`, 선택된 artifact 경로 일치, 비어 있지 않은 artifact/live build ID의 동일성입니다. **`--warn-only`를 붙이지 않습니다.** probe 출력만으로 부족한 SHA·입력 fingerprint·소유권 조건은 상위 수락 gate에서 확인합니다.

---

**6. DEV graceful drain: 최소 세 개의 실제 호출 경로와 미완료 상태 처리가 필요합니다.**

현재 비 graceful 종료 호출은 다음 위치에 있습니다.

| 위치 | 현재 동작 |
|---|---|
| [`run/g2-runtime/manage.py:1101`](/C:/AbandonWare/demo-1/demo-1/src/run/g2-runtime/manage.py:1101) | `stop_dev()` → `stop(recorded)` |
| [`run/g2-runtime/manage.py:1139`](/C:/AbandonWare/demo-1/demo-1/src/run/g2-runtime/manage.py:1139) | `refresh_dev()` → `stop(old)` |
| [`run/g2-runtime/manage.py:1601`](/C:/AbandonWare/demo-1/demo-1/src/run/g2-runtime/manage.py:1601) | `ensure_dev(restart=True)` → `stop(recorded)` |

`stop(..., graceful=True)`는 private console을 통한 signal과 최대 45회 대기를 사용합니다. Spring의 기본 shutdown phase timeout은 `20s`지만 환경 변수로 바뀔 수 있습니다. 따라서 **“graceful=True이므로 정확히 20초 drain”이라는 설명은 성립하지 않습니다.**

근거: [`run/g2-runtime/manage.py:566`](/C:/AbandonWare/demo-1/demo-1/src/run/g2-runtime/manage.py:566), [`run/g2-runtime/manage.py:281`](/C:/AbandonWare/demo-1/demo-1/src/run/g2-runtime/manage.py:281), [`main/resources/application-meta-display.yml:5`](/C:/AbandonWare/demo-1/demo-1/src/main/resources/application-meta-display.yml:5), [`main/resources/application-meta-display.yml:12`](/C:/AbandonWare/demo-1/demo-1/src/main/resources/application-meta-display.yml:12).

| 관점 | Wave-2 설계·방어 계약 |
|---|---|
| **긍정 관점** | DEV의 정상 종료 경로 세 곳을 같은 graceful 계약으로 통일합니다. 종료 신호 전 private console·프로세스 동일성·DEV 세 포트를 확인하고, 종료 후 세 포트 drain을 확인합니다. 새 프로세스 시작은 drain 완료 뒤에만 허용합니다. |
| **부정 관점** | console 부재, 종료되지 않는 SSE, 자식 프로세스 잔존, 포트 재점유가 있으면 drain은 끝나지 않습니다. `GracefulStopPending`을 일반 실패와 함께 처리하면 아직 살아 있는 기존 DEV와 복구 시작이 충돌할 수 있습니다. 강제 종료로 조용히 fallback하면 graceful 수락을 위조하게 됩니다. |
| **역발상 관점** | DEV에 영속 연결이 없는 반복 개발에서는 기존 소유권 검증 stop/start가 빠르고 단순합니다. 다만 graceful이 수락 조건인 이번 경로에서는 명시적 별도 정책으로 유지하고, 일반 실패 cleanup까지 일괄 치환하지 않는 편이 안전합니다. |

구체적 계약은 다음과 같습니다.

- **20초는 Spring request drain 정책**, controller의 전체 종료·포트 해제 대기 상한은 별도 값으로 구분합니다. 설정값과 실제 경과 시간을 영수증에 각각 기록합니다.
- 기존 DEV의 graceful capability를 **후보 검증 전후의 적절한 사전 단계**에서 확인해, 불가능한 종료를 마지막 순간에 발견하지 않도록 합니다.
- `DRAINING` 상태에서는 신규 DEV 시작·새 refresh 수락을 막고, 관측된 동일 프로세스의 종료 확인만 허용합니다.
- 종료 지연은 자동 강제 종료로 변환하지 않습니다. `GracefulStopPending`이면 현재 PID·release·pending 상태를 보존합니다.
- 기존 DEV가 종료됐고 새 DEV 시작이 실패한 경우에만 검증된 이전 release로 rollback합니다.
- 실패한 격리 candidate의 cleanup 정책과 사용자 DEV의 정상 graceful 종료 정책을 구분합니다.
- 기존 전역 `manage.py` lock 안에서 다시 같은 비재진입 lock을 획득하지 않습니다. 현재 CLI가 이미 lock을 취합니다. 근거: [`run/g2-runtime/manage.py:1684`](/C:/AbandonWare/demo-1/demo-1/src/run/g2-runtime/manage.py:1684).

부팅 복구도 별도 정리가 필요합니다. 현재 `desktop-dev`는 `vibe_chat_autorefresh.py initialize-dev`를 호출합니다. `ensure-dev`는 기록된 검증 release 복구이고 최신 소스 build는 아니므로, **부팅 복구와 최신 소스 반영을 다른 책임으로 유지**해야 합니다. 근거: [`scripts/post_boot_recover.py:1494`](/C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_recover.py:1494), [`run/g2-runtime/manage.py:1588`](/C:/AbandonWare/demo-1/demo-1/src/run/g2-runtime/manage.py:1588).

후속 검증 명령은 `manage.py refresh-dev`와 `manage.py ensure-dev`입니다. 현재 CLI에는 **DEV용 `--grace-seconds 20` 수락 인터페이스가 없으므로**, 그 옵션이 DEV에 적용되는 것처럼 명령을 제시하지 않습니다.

```powershell
# 모두 NOT_RUN. graceful 호출·pending 처리를 수정한 뒤 실행.
python -B run/g2-runtime/manage.py ensure-dev

python -B run/g2-runtime/manage.py refresh-dev `
  --boot-jar $devJar `
  --sha256 $devJarSha256 `
  --verified-at $buildStartedAt
```

필수 실험은 정상 완료 요청, 20초를 넘기는 요청, console 부재, identity 변경, 외부 DEV 포트 점유, drain 중 두 번째 refresh, 새 DEV 기동 실패입니다. **강제 종료 0건·중복 DEV 0개·MAIN 변경 0건**이 공통 기대값입니다.

---

**7. 선택적 부분 갱신: 경로 분류 결과를 실제 적용 완료와 구분해야 합니다.**

현재 router는 Java→test picker→DEV refresh, static→`port_aware_reload.ps1`, Python rationale hub→worker controller로 연결합니다.

근거: [`scripts/scoped_reload_router.py:298`](/C:/AbandonWare/demo-1/demo-1/src/scripts/scoped_reload_router.py:298), [`scripts/scoped_reload_router.py:344`](/C:/AbandonWare/demo-1/demo-1/src/scripts/scoped_reload_router.py:344), [`scripts/scoped_reload_router.py:389`](/C:/AbandonWare/demo-1/demo-1/src/scripts/scoped_reload_router.py:389).

하지만 STATIC의 실제 동작은 `VERIFY_ONLY`입니다. sync를 수행하지 않으며 호출 시 changed `Paths`도 verifier에 전달하지 않습니다. 하위 STATIC 검증은 기본 served lane 디렉터리를 비교하고, HTTP 제공 자산을 검사하지 않습니다.

근거: [`scripts/port_aware_reload.ps1:359`](/C:/AbandonWare/demo-1/demo-1/src/scripts/port_aware_reload.ps1:359), [`scripts/port_reload/PostReloadVerify.ps1:70`](/C:/AbandonWare/demo-1/demo-1/src/scripts/port_reload/PostReloadVerify.ps1:70), [`scripts/port_reload/PostReloadVerify.ps1:179`](/C:/AbandonWare/demo-1/demo-1/src/scripts/port_reload/PostReloadVerify.ps1:179).

하위 verifier의 HTTP 기본 주소가 MAIN `18180`인 것도 확인했습니다. 다만 정확히 말하면 **현재 STATIC 분기 자체는 그 주소로 HTTP 요청을 하는 것이 아니라 디스크 검증만 수행합니다.** 이 둘을 혼동하면 안 됩니다. 근거: [`scripts/port_reload/PostReloadVerify.ps1:14`](/C:/AbandonWare/demo-1/demo-1/src/scripts/port_reload/PostReloadVerify.ps1:14), [`scripts/port_reload/PostReloadVerify.ps1:151`](/C:/AbandonWare/demo-1/demo-1/src/scripts/port_reload/PostReloadVerify.ps1:151).

| 관점 | Wave-2 설계·방어 계약 |
|---|---|
| **긍정 관점** | target·runtime identity·실제 served resource 위치를 단계 사이에 전달합니다. static-only는 검증된 DEV overlay에 필요한 파일만 반영하고 HTTP hash까지 확인합니다. Java+static 혼합 변경은 동일 세대 JAR에서 자산을 제공하도록 해 중복 sync를 제거합니다. |
| **부정 관점** | 현재 watcher의 lane 추론을 packaged DEV에 그대로 적용하면 MAIN용 출력 또는 제공되지 않는 디렉터리를 갱신할 수 있습니다. 파일별 순차 복사는 혼합 세대 자산을 노출합니다. Spring 실패 후 static만 갱신하거나, static 수동 검증을 스킵하고 전체 성공으로 반환할 수도 있습니다. |
| **역발상 관점** | 실제 runtime이 외부 overlay를 제공한다는 근거가 없으면 static도 기존 DEV JAR refresh로 처리하는 편이 단순하고 일관됩니다. 더 느리더라도 “복사했지만 제공되지 않는 자산” 문제를 피합니다. overlay는 capability가 검증된 runtime에만 선택적으로 사용해야 합니다. |

기존 sync helper는 `desktop-meta-display`, `desktop-meta-display-wear`, `desktop-rag-launcher` lane을 추론합니다. 이 로직을 DEV release에 그대로 재사용하지 않습니다. 근거: [`scripts/dev_reload_watch.ps1:157`](/C:/AbandonWare/demo-1/demo-1/src/scripts/dev_reload_watch.ps1:157), [`scripts/dev_reload_watch.ps1:176`](/C:/AbandonWare/demo-1/demo-1/src/scripts/dev_reload_watch.ps1:176).

후속 routing 계약은 다음과 같습니다.

| 변경 집합 | 허용 경로 | 수락 증거 |
|---|---|---|
| static-only, DEV overlay capability 확인됨 | 동일 DEV 전용 overlay 적용 | 대상 파일 SHA, HTTP response SHA, PID 불변 |
| static-only, overlay capability 없음 | DEV packaged refresh | 정확한 JAR·live ID·자산 hash |
| 단일 Python worker 코드 | mutable worker만 소유권 검증 교체 | 기존 identity, 종료·새 listener, health |
| Java 또는 Spring config | focused test→검증 JAR→DEV graceful refresh | source/JAR/live 연결 |
| Java+static | 한 build 세대의 JAR 반영 후 자산 검증 | 중복 overlay 적용 없음 |
| owner 미확인·경로 불명 | owner-review/HOLD | 성공으로 축약하지 않음 |

상태 집계도 보완해야 합니다. 현재 `execute_plan()`은 manual-only 작업을 실행하지 않고도 `failed == 0`이면 `ok=true`를 반환합니다. 이번 메모리 검사에서 **executed=0, skipped=1, ok=true**를 재현했습니다. 근거: [`scripts/scoped_reload_router.py:576`](/C:/AbandonWare/demo-1/demo-1/src/scripts/scoped_reload_router.py:576), [`scripts/scoped_reload_router.py:615`](/C:/AbandonWare/demo-1/demo-1/src/scripts/scoped_reload_router.py:615).

따라서 plan 유효성, enqueue 성공, 적용 완료, 검증 완료를 별도로 기록하고, 필수 action의 `manual-verify`, `delegated`, `skipped`를 적용 성공으로 계산하지 않아야 합니다. 기존 `ok`의 호환성을 유지해야 한다면 최종 소비자가 별도 완료 증거를 요구하게 해야 합니다.

아래는 **현재 인터페이스로 가능한 dry-run 명령**입니다. 이 정확한 CLI 조합은 `NOT_RUN`이며, 이번에는 동등한 `build_plan()` 호출을 메모리에서 확인했습니다.

```powershell
python -B scripts/scoped_reload_router.py `
  --target dev --role coordinator --dry-run `
  main/resources/static/js/chat.js

python -B scripts/scoped_reload_router.py `
  --target dev --role coordinator --dry-run `
  scripts/rationale_hub/hub_server.py

python -B scripts/scoped_reload_router.py `
  --target dev --role coordinator --dry-run `
  main/java/com/example/lms/service/NaverSearchService.java `
  main/resources/static/js/chat.js
```

후속 회귀 명령도 `NOT_RUN`입니다.

```powershell
python -B -m unittest scripts.test_scoped_reload_router
```

필수 추가 반례는 **DEV target이 모든 하위 단계에서 유지되는지**, MAIN URL·MAIN served lane으로 fallback하지 않는지, Spring 실패 시 dependent static이 실행되지 않는지, 필수 수동 검증이 전체 완료로 계산되지 않는지입니다.

---

**8. Python worker single-flight: 현재 보호된 `18310`을 열지 않고 교체 기능을 검증해야 합니다.**

현재 worker controller는 `18310`을 `READ_ONLY_PORTS`로 선언합니다. router도 이 정책을 읽어 coordinator의 restart를 거부합니다. 이번 메모리 plan 결과 역시 `execution=denied`, `reason=read-only-port`였습니다.

근거: [`scripts/python_worker_ctl.py:45`](/C:/AbandonWare/demo-1/demo-1/src/scripts/python_worker_ctl.py:45), [`scripts/python_worker_ctl.py:121`](/C:/AbandonWare/demo-1/demo-1/src/scripts/python_worker_ctl.py:121), [`scripts/scoped_reload_router.py:233`](/C:/AbandonWare/demo-1/demo-1/src/scripts/scoped_reload_router.py:233).

`restart_worker()`는 listener 확인→검증 stop→start를 수행하지만, 해당 전체 구간을 감싸는 프로세스 간 single-flight lock이 없습니다. 근거: [`scripts/python_worker_ctl.py:704`](/C:/AbandonWare/demo-1/demo-1/src/scripts/python_worker_ctl.py:704).

| 관점 | Wave-2 설계·방어 계약 |
|---|---|
| **긍정 관점** | root·worker 식별자·port로 정한 동일 lock을 `start`, `stop`, `restart` 모두 사용합니다. lock 안에서 identity를 다시 읽고 종료·port drain·start·health까지 한 번의 교체로 묶습니다. 같은 요청은 기존 결과에 합류시켜 불필요한 연속 재시작을 줄입니다. |
| **부정 관점** | restart만 lock하면 직접 start/stop이 경쟁합니다. public stop/start가 lock을 재획득하면 비재진입 교착이 발생합니다. caller가 다른 worker ID로 같은 port에 접근하면 lock이 분리될 수 있습니다. lock 파일 존재만으로 점유를 판단하면 비정상 종료 후 영구 HOLD가 됩니다. |
| **역발상 관점** | 기존 coordinator만이 모든 호출을 직렬화하고 우회 경로가 없다는 근거가 있으면 추가 lock을 줄일 수 있습니다. 그러나 controller CLI가 직접 노출된 현재 구조에서는 controller 경계의 작은 lock이 더 명확합니다. 새 queue나 daemon은 필요하지 않습니다. |

구체적 계약은 다음과 같습니다.

- 보호 포트 검사는 lock 획득·프로세스 조작 전에 유지합니다.
- 동일 port를 다르게 명명해도 충돌하는 lock key를 사용합니다.
- OS가 프로세스 종료 시 해제하는 lock을 사용하고, 파일 삭제를 lock 해제로 사용하지 않습니다.
- 내부 `_start_locked`, `_stop_locked` 등으로 책임을 나누거나 lock 소유를 명시해 재진입 교착을 피합니다.
- 직렬화만 하면 두 번째 요청이 새 worker를 다시 죽일 수 있습니다. request/generation과 command fingerprint로 동일 요청 합류를 판단합니다.
- lock 안에서도 PID·creation time·명령 식별자·listener를 재검증합니다.
- `18310`의 inspect-only 정책을 제거하지 않습니다. 실제 교체 검증은 별도 task-owned mutable loopback worker에서 수행합니다.
- MAIN 보존 범위에는 `18182`도 포함되지만 현재 worker 보호 상수에는 없습니다. 이 작업의 라우팅·실행 사전 조건에서 **MAIN 세 포트 전체를 금지**하고, 상수 정합성 보완은 별도의 작은 패치 concern으로 검증해야 합니다.

현재 허용되는 read-only 확인 명령입니다. 이 정확한 CLI는 **`NOT_RUN`**입니다.

```powershell
python -B scripts/python_worker_ctl.py status `
  --port 18310 `
  --health-url http://127.0.0.1:18310/healthz
```

교체 회귀는 task-owned fixture의 검증된 인자만 사용합니다. 아래 역시 **`NOT_RUN`**입니다.

```powershell
python -B scripts/python_worker_ctl.py restart `
  --port $workerPort `
  --pid $workerPid `
  --create-time $workerCreateTime `
  --cmd-contains $workerMarker `
  --health-url $workerHealthUrl `
  --log-dir $workerLogDir `
  --label sol03-worker `
  -- $pythonExe -B $workerScript
```

동시 동일 요청, 다른 command의 충돌 요청, 직접 start/stop과의 경쟁, lock 보유자 비정상 종료, 새 worker health 실패를 확인해야 합니다. 기대값은 **중복 교체 0건, 외부 프로세스 종료 0건, 형제 worker identity 불변, bounded wait**입니다.

---

**9. 격리 Caddy 전환: PATCH 수락과 사용자 요청 전환은 서로 다른 증거입니다.**

기존 D09 probe는 별도 loopback Caddy와 합성 backend를 만들고, admin·proxy listener의 child PID를 확인한 뒤 `GET → ETag → PATCH If-Match → readback`을 수행합니다.

근거: [`var/port-engine-poc/d09-caddy-dynamic-routing/probe.py:170`](/C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/d09-caddy-dynamic-routing/probe.py:170), [`var/port-engine-poc/d09-caddy-dynamic-routing/probe.py:199`](/C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/d09-caddy-dynamic-routing/probe.py:199), [`var/port-engine-poc/d09-caddy-dynamic-routing/probe.py:222`](/C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/d09-caddy-dynamic-routing/probe.py:222).

| 관점 | Wave-2 설계·방어 계약 |
|---|---|
| **긍정 관점** | 새 backend를 직접 검증한 뒤, task-owned Caddy의 고정 `@id` 아래 upstream 배열 전체를 한 번의 conditional PATCH로 교체합니다. admin readback과 새 proxy 요청의 backend identity를 모두 확인한 뒤 전환 완료를 기록합니다. |
| **부정 관점** | PATCH 200은 backend health·SSE 완주·WebSocket 보존을 보장하지 않습니다. timeout은 미적용과 적용 후 응답 유실을 구분하지 못합니다. 이전 ETag를 재사용한 rollback은 타 writer의 변경을 덮거나 412가 될 수 있습니다. |
| **역발상 관점** | DEV `18190` 직접 접근만으로 작업 목적이 충족되면 Caddy 전환을 추가할 필요가 없습니다. 사용자 진입점을 유지해야 하는 격리 실험에서만 proxy를 도입하면 관리 상태와 실패 경계가 줄어듭니다. |

Caddy PATCH는 기존 값·배열을 교체하며, multi-request transaction은 제공하지 않습니다. ETag와 `If-Match`로 충돌을 방지할 수 있습니다. 근거: [Caddy 공식 Admin API](https://caddyserver.com/docs/api#patch-configpath), [동시 설정 변경 계약](https://caddyserver.com/docs/api#concurrent-config-changes).

후속 수락 계약은 다음과 같습니다.

- 시스템 `80/443`과 시스템 admin endpoint를 사용하지 않습니다. **기본 `localhost:2019`로 fallback하지 않습니다.**
- proxy·admin·backend 포트는 모두 task-owned loopback이어야 합니다.
- `PATCH /id/<task-owned-id>/upstreams`만 허용하고 전체 `/load`로 확장하지 않습니다.
- `GET`한 ETag는 변경 대상과 일치하는 scope에서 얻습니다.
- HTTP `412`는 동일 PATCH를 무작정 재전송하지 않고 현재 상태를 읽어 충돌로 판정합니다.
- timeout 뒤에는 GET·proxy identity 관측으로 적용 여부를 먼저 확인합니다.
- rollback도 현재 ETag를 새로 얻어 conditional PATCH합니다.
- `401/403/429`는 재전송하지 않습니다.
- PATCH ACK 시간, 첫 새 HTTP 관측 시간, 기존 요청 drain 시간을 별도로 기록합니다.

아래 명령은 **admin listener 소유권·격리 backend 준비를 먼저 검증한 후** 사용하는 실제 API 형식입니다. 이번에는 **`NOT_RUN`**입니다.

```powershell
# $isolatedAdminPort와 $greenPort는 검증된 task-owned loopback 포트.
$upstreamUri = "http://127.0.0.1:$isolatedAdminPort/id/d09-proxy/upstreams"

$before = Invoke-WebRequest -UseBasicParsing -Uri $upstreamUri -Method Get
$etag = $before.Headers['ETag']
if (-not $etag) { throw 'isolated-caddy-etag-missing' }

$payload = ConvertTo-Json -Compress -InputObject @(
    @{ dial = "127.0.0.1:$greenPort" }
)

Invoke-WebRequest -UseBasicParsing `
  -Uri $upstreamUri `
  -Method Patch `
  -ContentType 'application/json' `
  -Headers @{ 'If-Match' = $etag } `
  -Body $payload

Invoke-WebRequest -UseBasicParsing -Uri $upstreamUri -Method Get
```

기존 D09 실험 재실행 명령도 **`NOT_RUN`**입니다. 현재 read-only 세션에서는 실행하면 안 됩니다. 이 probe는 파일과 child process를 생성·정리합니다.

```powershell
python -B var/port-engine-poc/d09-caddy-dynamic-routing/probe.py
```

---

**10. SSE와 WebSocket: `stream_close_delay`를 공통 무중단 보장으로 사용하면 안 됩니다.**

D09의 기존 실험은 **HTTP/1.1의 유한 16-event SSE와 held HTTP**입니다. WebSocket·HTTP/2·HTTP/3·제품 인증 채팅 전체를 검증한 결과가 아닙니다. 기존 보고서도 v2.11.4에서 upgrade stream과 일반 SSE의 처리 경로를 구분합니다.

근거: [`docs/ops/port-engine-redesign-20261205/workers/d09-caddy-dynamic-routing.md:23`](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/port-engine-redesign-20261205/workers/d09-caddy-dynamic-routing.md:23), [`docs/ops/port-engine-redesign-20261205/workers/d09-caddy-dynamic-routing.md:33`](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/port-engine-redesign-20261205/workers/d09-caddy-dynamic-routing.md:33), [`docs/ops/port-engine-redesign-20261205/workers/d09-caddy-dynamic-routing.md:54`](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/port-engine-redesign-20261205/workers/d09-caddy-dynamic-routing.md:54).

| 관점 | Wave-2 설계·방어 계약 |
|---|---|
| **긍정 관점** | 기존 SSE는 A에서 terminal까지, 새 SSE는 B에서 시작하는 계약을 검증합니다. WebSocket은 upgrade 성공·양방향 frame·close code·재접속을 별도 측정합니다. backend drain과 proxy unload 지연을 독립적으로 설정·관측합니다. |
| **부정 관점** | `stream_close_delay`는 기존 연결을 B로 이동시키지 않습니다. A를 먼저 종료하면 proxy 지연만으로 stream을 보존할 수 없습니다. SSE heartbeat만 이어지고 최종 응답이 사라지는 경우도 실패입니다. `flush_interval=-1`은 client disconnect 시 backend 취소 동작에도 영향을 줄 수 있습니다. |
| **역발상 관점** | SSE-only 경로에서는 올바른 `text/event-stream` 응답과 애플리케이션 drain부터 검증하는 편이 단순합니다. 무기한 WebSocket을 모두 완주시키려 하기보다 명시적 close·재접속 계약이 더 유한하고 검증 가능합니다. |

Caddy는 SSE 응답의 즉시 flush와 WebSocket upgrade를 구분합니다. `stream_close_delay`는 config unload 시 stream 강제 종료를 지연시키는 설정이며 upstream 생존이나 세션 이전을 보장하지 않습니다. 근거: [Caddy reverse proxy Streaming 공식 문서](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy#streaming), [Caddy v2.11.4 streaming 구현](https://github.com/caddyserver/caddy/blob/v2.11.4/modules/caddyhttp/reverseproxy/streaming.go).

필수 수락 시나리오는 다음과 같습니다.

| 시나리오 | 기대 결과 |
|---|---|
| A SSE 진행 중 A→B 전환 | 기존 stream은 A 세대로 terminal까지 완료 |
| 전환 후 신규 SSE | B 세대로 시작 |
| SSE 중간 이벤트·terminal 누락 | FAIL |
| A WebSocket 진행 중 전환 | 정한 지연·종료 정책과 일치, 연결이 B로 이주했다고 표시하지 않음 |
| 신규 WebSocket | B에 연결, 양방향 frame 검증 |
| client disconnect | 정한 backend 취소·정리 정책과 일치 |
| drain timeout | 명시적 pending/종료 결과, 무한 대기·조용한 강제 종료 없음 |
| POST 재접속·재전송 | idempotency 근거 없이 자동 replay하지 않음 |

현재 확보된 D09 측정은 **기존 문서에 기록된 과거 실험**입니다. 이번 세션 재측정값이 아닙니다.

- conditional PATCH 9회 HTTP 200.
- stale ETag PATCH 9회 HTTP 412.
- 기존 16-event SSE 완주.
- 일부 설정에서 fresh HTTP 연결 오류가 관측됐으므로 “전환 오류 0”으로 일반화할 수 없음.
- WebSocket 실제 전환·종료 검증은 `NOT_RUN`.

---

**11. 후속 패치 범위와 검증 수락 순서**

한 번에 모든 파일을 묶어 승격하지 않고 원인별로 분리하는 것이 적절합니다.

| 순서 | 패치 concern | 대상 후보 | 필수 수락 |
|---|---|---|---|
| 1 | WP5-5 경로·영수증 boundary | `scripts/runtime_launcher_classify.py`, 기존 WP5 회귀 | 모든 component·receipt reparse 반례 거부 |
| 2 | WP5-5 출력 마스킹 | 같은 classifier와 기존 회귀 | 비밀 canary 0, benign 변경 0 |
| 3 | DEV artifact 선택·strict freshness gate | `scripts/build_freshness_probe.py`, `scripts/vibe_chat_refresh.py`, 관련 회귀 | 정확한 JAR·입력·live 연결 |
| 4 | DEV graceful 호출·pending/rollback | `run/g2-runtime/manage.py`, 관련 회귀 | 세 정상 경로 일관성, drain 중 중복 기동 0 |
| 5 | 부분 갱신의 target·완료 계약 | `scripts/scoped_reload_router.py`, port reload verifier | DEV 종단 귀속, skip/delegation의 완료 오인 0 |
| 6 | worker single-flight | `scripts/python_worker_ctl.py`, 관련 회귀 | 직접 CLI 포함 경쟁 방어, `18310` 보호 유지 |
| 7 | 격리 Caddy·stream 검증 | 기존 격리 harness 범위 | conditional 전환·readback·SSE/WS 별도 증명 |

`main/java/**`, `configs/orchestration-zones.yaml`, 시스템 Caddy 설정, MAIN 포트, v1 owner schema를 수정 대상으로 포함하지 않습니다. 기존 파일·작업의 삭제도 포함하지 않습니다.

후속 구현 후 실행할 focused 회귀 명령입니다. **이번 세션에서는 모두 `NOT_RUN`**입니다. 기존 테스트 내부에는 임시 파일 생성·정리가 있으므로 read-only 작업의 실행 목록에 포함하지 않았습니다.

```powershell
python -B -m unittest scripts.test_build_freshness_probe_identity
python -B -m unittest scripts.test_smoke_isolated_jar_freshness
python -B -m unittest scripts.test_scoped_reload_router

python -B -m unittest `
  scripts.test_port_engine_redesign_wp5.TestPortEngineRedesignWP5.test_runtime_launcher_classify_receipt_and_counterexamples `
  scripts.test_port_engine_redesign_wp5.TestPortEngineRedesignWP5.test_lookup_port_owner_v1_exact_keys_and_missing_store
```

검증 영수증은 다음 등급을 분리해야 합니다.

| 검증 단계 | 이번 결과 |
|---|---|
| 현재 소스·호출 관계·digest 확인 | **PASS — 읽기 전용 분석 근거 확보** |
| 경로 우회·마스킹·router 완료 상태 반례 | **재현 완료 — 현재 구현 결함 확인** |
| DEV live build ID와 기록 JAR ID 비교 | **일치 관측** |
| 현재 소스→새 build→DEV 전체 최신성 수락 | **NOT_RUN** |
| 새 패치 회귀 | **NOT_RUN** |
| DEV graceful 20초 정책·실제 drain | **NOT_RUN** |
| 동시 Python worker 교체 | **NOT_RUN** |
| 격리 Caddy PATCH·rollback 재실행 | **NOT_RUN** |
| 제품 SSE·WebSocket·인증 채팅 종단 검증 | **NOT_RUN** |

**읽기 전용 분석 산출물은 완료했습니다. 구현 승격은 경로·마스킹 반례 제거, 정확한 DEV artifact 귀속, graceful 전 경로 수렴, 부분 갱신의 실제 적용 증거가 확보될 때까지 HOLD입니다.** 아래 집계는 요청된 분석·세 관점·패치 계약·정확한 검증 명령·증거 구분의 5개 보고서 수락 항목이며, 미실행 런타임 검증을 PASS로 포함하지 않습니다.

LOOP_CHECKS: 5/5
