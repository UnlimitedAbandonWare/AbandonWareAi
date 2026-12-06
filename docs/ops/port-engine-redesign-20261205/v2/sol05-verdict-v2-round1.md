# SOL-05 — Wave-2 최종 독립 수락 판정서

**RESULT: PARTIAL — WP5 전체 승격은 `REJECT`입니다. 새 블로킹 코드 반례 3건과 공통 영수증 형식 결함 1건을 확인했습니다.** WP5-5 마스킹은 현재 함수로 **22/22 PASS**를 재확인했으며, DEV 빌드 최신성·OAuth 호출·MAIN 및 시스템 Caddy 보존은 **저장된 실행 시점의 증거**로 확인했습니다.

본 판정은 직접 읽은 소스, 디스크 SHA-256, 원시 영수증, 파일·프로세스를 변경하지 않은 메모리 모의 검사에 근거합니다. 전체 196개 테스트와 운영 HTTP 요청은 이번 검수에서 재실행하지 않았습니다. 마지막 사용자 지시에 따라 추가 도구 호출 없이 판정서를 확정합니다.

**판정 대상 고정:** 검수 중 직접 확인한 HEAD는 `34c9f5ee38e1017ab8883c1baa5a00e3cc9d6ceb`이며, 지정된 8개 파일의 해시는 제시값과 모두 일치했습니다. 마지막 메시지의 공유 digest에 나타난 `d8c7c487b7d2`는 직접 재검증하지 않았으므로, 이 판정을 그 리비전 전체에 확장하지 않습니다.

## 1. 최종 독립 수락 판정 요약

| 대상 | 판정 | 독립 검수 결과 |
|---|---|---|
| **WP5-2 — 영수증 신뢰·리스너·종료·세대 펜싱** | **REJECT** | 일반 `dict`·루트 밖 경로 거부, 프로세스 신원 검사, 정상 경로의 세대 펜싱은 구현되어 있습니다. 그러나 **상위 정션 경계 누락**, **IPv6 조회 실패의 완전 스냅샷 처리**, **`start()` 예외 경로의 새 세대 덮어쓰기**를 재현했습니다. |
| **WP5-3 — allocator 격리·상태 분류** | **CONDITIONAL_ACCEPT** | `{}` 등 불완전 레코드의 무점유 통과는 차단합니다. 색인이 있으면 해당 포트를 격리하고, 미색인 손상은 exit 3으로 거부합니다. 다만 `inspect_lease_store()`의 **`occupied_external` 분류를 실제로 채우는 경로는 확인되지 않아**, “7개 상태가 모두 동작한다”는 주장은 수락하지 않습니다. |
| **WP5-5 — 런처 경로 검증·마스킹** | **ACCEPT** | 컴포넌트별 `lstat`, 리파스 비트 `0x400`, symlink, 형제 프리픽스 차단과 제한된 `@../java.args` 처리를 확인했습니다. 현재 `mask()`에 저장 코퍼스를 적용해 **22/22 PASS**했습니다. 실제 파일 symlink 생성 검증과 동등하다고 주장하지 않습니다. |
| **WP5-6 — 복구→DEV 관리 경로** | **ACCEPT** | 검수 요청의 복구·DEV 관리 범위에서 `desktop-dev → manage.py ensure-dev`, 수동 정지 래치, `graceful=True`를 확인했습니다. |
| **WP5-7 — Python worker 제어** | **ACCEPT** | 요청된 보호 포트, 재시작 전 입력 검증, 포트별 단일비행 잠금과 잠금 안의 stop→start 순서를 확인했습니다. |
| **파츠 조합성** | **REJECT** | 복구·DEV·worker의 연결은 확인되지만, 공통 포트 엔진의 신뢰 및 세대 경계에 블로킹 반례가 남아 있습니다. |
| **DEV 최신성·실호출** | **CONDITIONAL_ACCEPT** | **2026-12-05 15:28:40 UTC 영수증 시점**의 `FRESH`, 빌드 ID 일치, OAuth HTTP 200을 수락합니다. 현재 실행 상태와 마지막 공유 digest의 HEAD에 대한 최신성은 `not_observed`입니다. |
| **WP5 전체 승격** | **REJECT** | 블로킹 코드 반례 3건이 남고, 공통 영수증 전체 파일이 엄격한 JSON 파싱에 실패합니다. MAIN 승격 수락 근거로 사용할 수 없습니다. |

WP5-6·7은 이 지시서가 지정한 구현 범위를 기준으로 판정했습니다. 별도 WP 계약 전체를 확인했다는 의미는 아닙니다.

## 2. 긍정·부정·역발상 3원 분석

### 긍정 관점 — 실제로 확인된 개선

소스와 검증 대상의 연결은 상당 부분 확인됩니다. 지정한 8개 파일은 검수 시작과 종료 때 모두 제시된 SHA-256과 일치했습니다. 공통 영수증 **첫 줄의 JSON 객체**에 기록된 postimage **22개도 현재 디스크와 전부 일치**했고, 기록된 pre/post 간 해시 차이는 0건이었습니다. `specDigest`도 JSON 객체를 `sort_keys=True`로 직렬화한 해시와 일치했습니다. 따라서 단순히 파일 원문 해시가 다르다는 이유로 spec 변조를 의심할 근거는 없습니다.

방어 경로도 실제 코드에 존재합니다. `register_bound()`는 일반 `dict`를 거부하고, 프로세스 생성 시각과 실행 파일을 대조하며, 불완전·외부 리스너 상태를 거부하는 분기를 갖고 있습니다. `health()`는 외부 probe 전후로 세대·PID·생성 시각을 비교합니다. allocator는 잘못된 레코드를 조용히 free로 취급하지 않습니다.

마스킹은 보고서 주장에 머물지 않았습니다. 저장된 합성 코퍼스 22개를 **현재 디스크의 `mask()` 함수로 메모리에서 재평가**해 비밀 canary 누출과 정상 인자 훼손이 모두 0건임을 확인했습니다.

### 부정 관점 — 통과 증거가 덮지 못한 경계

핵심 문제는 **정상 경로의 방어와 실패 경로의 방어가 균일하지 않다는 점**입니다.

- 리스너 조회의 timeout 예외는 불완전으로 처리하지만, 두 번째 IPv6 조회의 **비정상 종료 코드**는 무시합니다.
- 영수증 파일 아래의 경로 컴포넌트는 검사하지만, 그 기준 디렉터리보다 위에 있는 **`root/run` 또는 `root/var` 조상**은 해당 검사에서 빠집니다.
- `start()`의 정상 완료 경로에는 세대 확인이 있지만, **`Popen` 실패 예외 경로**에는 같은 확인이 없습니다.

또한 원시 증거는 범위를 나눠 읽어야 합니다. 저장된 E2E에는 OAuth 200과 동시에 RAG 408, LangGraph replay 403, Graph learn dry-run 403이 있습니다. 이를 제품 전 기능의 종단 PASS로 합산할 수 없습니다.

### 역발상 관점 — “막았으니 안전하다”, “FAIL이니 취약하다”도 그대로 수용하지 않음

이번 반례는 기존 PASS 조건의 입력 표현이나 실패 방식을 바꾸어 찾았습니다. 파일 자체가 symlink인지 대신 **상위 디렉터리가 정션인지**, 예외 발생 대신 **명령이 nonzero로 종료하는지**, 정상 실행 중 세대 변경 대신 **프로세스 생성 실패 직전 세대가 변경되는지**를 확인했습니다.

반대로 Devin의 `CURRENT_IMPLEMENTATION_VULNERABLE` 판정도 그대로 채택하지 않았습니다. `d01` 원자료는 7/10 통과·3건 실패를 기록하지만, `untrustedKillAllowedReproduced=false`이고 일부 실패 fixture는 현재 허용되지 않는 `synthetic-receipt.json`·`synthetic-issued.json`을 정상 수락 대상으로 기대합니다. 그 실패만으로 현재 취약성을 입증할 수 없습니다. **이번 REJECT는 별도로 재현한 아래 3건에 근거합니다.**

## 3. 항목별 독립 코드·원자료 대조

### WP5-2 — 영수증 신뢰와 소유 프로세스 바인딩

`issue_launch_receipt()`에는 다음 검사가 구현되어 있습니다.

- 실제 `subprocess.Popen` 인스턴스 및 생존 여부 확인.
- launcher 생성 시각 확인과 소유 PID 트리 계산.
- 리스너 스냅샷 및 소유 트리 밖 리스너 거부.
- 대상 리스너 PID·생성 시각·실행 파일, owner/session을 영수증에 기록.

근거: [agent_port_lease.py:1703](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1703), [agent_port_lease.py:1750](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1750).

일반 `dict`는 `_load_trusted_launch_receipt()`에서 즉시 `receipt-untrusted`로 거부합니다. 발급형 영수증은 schema·rootKey·owner·session을 비교합니다. 다만 G2 호환 영수증에는 같은 메타데이터 비교가 적용되지 않으며, `exe` 비교도 영수증에 값이 있을 때만 강제됩니다. 따라서 이 경로는 **파일 위치의 신뢰 경계에 더 크게 의존**합니다.

근거: [agent_port_lease.py:1776](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1776), [agent_port_lease.py:1870](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1870), [agent_port_lease.py:1931](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1931).

**판정:** 직접 `dict`·일반 루트 밖 경로 거부는 확인했습니다. 정션을 포함한 전체 신뢰 경계의 안전성은 반례 1로 기각합니다.

### WP5-2 — 리스너·Access Denied·실행 파일·핸들 종료

다음 방어는 실제 존재합니다.

| 경계 | 확인한 구현 |
|---|---|
| 불완전 리스너 스냅샷 | `complete=False`이면 등록·종료 거부 |
| 외부 복수 리스너 | 소유 PID 트리 밖 리스너가 있으면 `ambiguous-listener` |
| `ERROR_ACCESS_DENIED` | 프로세스 상태를 `unknown`으로 분류하고 종료 거부 |
| 실행 파일 불일치 | `processExe`와 현재 exe가 다르면 `pid-reused` |
| Win32 핸들 고정 | root 핸들을 연 상태에서 생성 시각·exe를 확인하고 `TerminateProcess(handle, …)` 호출 |

근거: [agent_port_lease.py:476](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:476), [agent_port_lease.py:527](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:527), [agent_port_lease.py:1094](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1094), [agent_port_lease.py:1126](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1126).

그러나 `_inspect_listeners()`가 IPv6 조회 실패를 완전한 결과로 올리는 반례가 있으므로, 위 거부 분기가 **모든 불완전 스냅샷에 도달한다는 주장은 성립하지 않습니다.**

Win32 종료는 이번 검수에서 실제 프로세스를 종료해 재검증하지 않았습니다. 자식 핸들 재획득 과정까지 모든 PID 재사용 경쟁에 안전하다는 포괄적 보증도 하지 않습니다.

### WP5-2 — 세대 펜싱·세대 저장소·CLI

- `health()`는 probe 전후로 `expected_generation`, `snap_gen`, PID, 생성 시각을 비교합니다. [agent_port_lease.py:1469](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1469)
- `verify()`의 command 정상 완료 경로에도 같은 재확인이 있습니다. [agent_port_lease.py:1561](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1561)
- `start()` 정상 완료 경로에는 세대 비교가 있습니다. **`Popen` 예외 경로에는 없습니다.** [agent_port_lease.py:1355](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1355), [agent_port_lease.py:1408](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1408)
- 잘못된 JSON 및 dict가 아닌 `generations.json`은 `generation-store-corrupt`로 거부합니다. 모든 dict 내부 값까지 완전 검증한다고는 확인하지 않았습니다. [agent_port_lease.py:728](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:728)
- 서브파서 `--root`의 `argparse.SUPPRESS`, 관련 CLI의 `--expected-generation`을 확인했습니다. [agent_port_lease.py:2295](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:2295)

**판정:** 정상 경로의 개선은 수락하되, “`start()` 전체의 2단계 펜싱 완료”는 반례 3으로 기각합니다.

### WP5-3 — 불완전 레코드·포트별 격리·7개 상태

`inspect_lease_store()`는 lease ID와 파일 stem 일치, 비어 있지 않은 owner/session/service, 알려진 state, 유효 port를 요구합니다. `{}`가 들어오면:

- `port-index.json`으로 포트를 찾을 수 있을 때 해당 포트를 `corrupt_or_incomplete`로 격리.
- 포트를 찾을 수 없으면 `lease-store-unreadable`, exit 3.
- 색인 포트와 문서 포트가 다르면 exit 3.

근거: [multiagent_sandbox_allocator.py:580](C:/AbandonWare/demo-1/demo-1/src/scripts/multiagent_sandbox_allocator.py:580), [multiagent_sandbox_allocator.py:615](C:/AbandonWare/demo-1/demo-1/src/scripts/multiagent_sandbox_allocator.py:615).

`cleanup_pending`, `released_clean`, `ownership_unprovable`, `expired_pending_reap`, `active_in_use` 분기도 확인했습니다. 다만 7개 이름의 초기 선언과 별개로, 직접 읽은 함수에는 `occupied_external`을 채우는 분기가 없습니다. **OS bind 충돌을 피하는 것과 그 상태를 이 분류 결과로 보고하는 것은 별도 수락 조건**입니다.

근거: [multiagent_sandbox_allocator.py:527](C:/AbandonWare/demo-1/demo-1/src/scripts/multiagent_sandbox_allocator.py:527), [multiagent_sandbox_allocator.py:629](C:/AbandonWare/demo-1/demo-1/src/scripts/multiagent_sandbox_allocator.py:629).

저장된 contention 영수증은 **20프로세스, explicit 승자 1, auto 성공 18, grant 19, unique 19, duplicate 0**을 기록합니다. 이는 저장된 실험 결과이며 이번 검수에서 재실행하지 않았습니다. [wave2_benchmarks_faults_caddy.json:13](C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/v2/wave2_benchmarks_faults_caddy.json:13)

### WP5-5 — 경로 검증과 마스킹

경로 검증은 문자열 prefix 대신 경로 컴포넌트를 비교하고, 각 컴포넌트의 `lstat`에서 symlink 및 `0x400`을 검사합니다. `..`, UNC, drive-relative·ADS 위험 문법을 거부합니다. `@../java.args`는 검증된 `work` 디렉터리의 부모 파일과 영수증 argfile이 정확히 일치하는 경우에 제한해 허용합니다.

근거: [runtime_launcher_classify.py:106](C:/AbandonWare/demo-1/demo-1/src/scripts/runtime_launcher_classify.py:106), [runtime_launcher_classify.py:135](C:/AbandonWare/demo-1/demo-1/src/scripts/runtime_launcher_classify.py:135), [runtime_launcher_classify.py:243](C:/AbandonWare/demo-1/demo-1/src/scripts/runtime_launcher_classify.py:243), [runtime_launcher_classify.py:263](C:/AbandonWare/demo-1/demo-1/src/scripts/runtime_launcher_classify.py:263).

마스킹 결과는 다음과 같습니다.

```text
FRESH_MASK_CORPUS
total=22
passed=22
failedIds=[]
```

현재 함수는 CLI 비밀 인자, 인증 헤더, URL userinfo, JVM 비밀 속성 등을 순차 마스킹합니다. 저장된 결과도 `totalCases=22`, `passedCases=22`, `failedCases=0`입니다.

근거: [runtime_launcher_classify.py:300](C:/AbandonWare/demo-1/demo-1/src/scripts/runtime_launcher_classify.py:300), [mask_test_results.json:3](C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/v2/d07-wp5-5-redaction-guard/mask_test_results.json:3).

### 실행 엔진 조합성

- `desktop-dev` 복구는 `manage.py ensure-dev`를 호출합니다. [post_boot_recover.py:1494](C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_recover.py:1494)
- DEV 수동 정지 marker가 손상되면 거부하고, 활성 marker가 있으면 자동 ensure가 재기동하지 않습니다. [manage.py:62](C:/AbandonWare/demo-1/demo-1/src/run/g2-runtime/manage.py:62), [manage.py:1617](C:/AbandonWare/demo-1/demo-1/src/run/g2-runtime/manage.py:1617)
- `stop_dev()`·`refresh_dev()`의 기본 graceful 동작과 `ensure_dev()` 재시작의 `graceful=True`를 확인했습니다. [manage.py:1105](C:/AbandonWare/demo-1/demo-1/src/run/g2-runtime/manage.py:1105), [manage.py:1633](C:/AbandonWare/demo-1/demo-1/src/run/g2-runtime/manage.py:1633)
- worker 제어는 보호 포트를 먼저 거부하고, 입력 검증 후 포트별 잠금 안에서 재시작합니다. [python_worker_ctl.py:129](C:/AbandonWare/demo-1/demo-1/src/scripts/python_worker_ctl.py:129), [python_worker_ctl.py:458](C:/AbandonWare/demo-1/demo-1/src/scripts/python_worker_ctl.py:458), [python_worker_ctl.py:843](C:/AbandonWare/demo-1/demo-1/src/scripts/python_worker_ctl.py:843)

### DEV·OAuth·MAIN 보존 및 남은 검증

원시 E2E 영수증에서 확인한 값은 다음과 같습니다.

| 항목 | 원시 기록 | 수락 범위 |
|---|---|---|
| DEV 최신성 | `FRESH`, artifact/live JVM build ID 모두 `34c9f5ee-dirty-20261206-002300`, PID `43600` | 영수증 시점 |
| OAuth 실호출 | selected `chatgpt-oauth:gpt-6.2-sol`, HTTP `200`, observed model `gpt-6.2-sol`, provider `chatgpt_oauth`, source `wire` | 기록된 smoke 요청 |
| MAIN 보존 | PID `30908`, `mainPidUnchanged30908=true` | 기록된 전후 관측 |
| 시스템 Caddy 보존 | PID `13496`, `systemCaddyUnchanged13496=true` | 기록된 전후 관측 |
| RAG | HTTP `408` | PASS로 수락하지 않음 |
| LangGraph replay | HTTP `403` | PASS로 수락하지 않음 |
| Graph learn dry-run | HTTP `403` | PASS로 수락하지 않음 |

근거: [dev_18190_e2e_verify.json:3](C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/v2/dev_18190_e2e_verify.json:3), [동일 영수증:79](C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/v2/dev_18190_e2e_verify.json:79), [동일 영수증:98](C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/v2/dev_18190_e2e_verify.json:98).

별도의 `dev_18190_freshness_receipt.json`은 앞선 시각의 **`STALE_JAR`·`STALE_CLASSES`, exit 6**을 기록합니다. 뒤의 E2E가 `FRESH`로 전환된 기록이라는 시간 구분은 가능하지만, 앞선 실패 영수증을 삭제하거나 PASS로 재해석해서는 안 됩니다.

`FinalVerifierRuntimeContractTest`의 **“기존 더티 워크트리 NPE 2건”이라는 원인과 기존성은 이번 직접 열람 자료로 확인하지 못했습니다.** 직접 찾은 기본 XML은 이전 실행의 `tests=96, failures=0, errors=0`이며 해당 후보 빌드의 증거가 아닙니다. 필요한 것은 **문제의 빌드 ID에 귀속된 실패 XML·실행 명령·원인 대조**입니다. [기본 XML:2](C:/AbandonWare/demo-1/demo-1/src/build/test-results/test/TEST-com.example.lms.service.FinalVerifierRuntimeContractTest.xml:2)

## 4. 새로 발견한 블로킹 반례 — 코드 3건

### B1. 상위 정션을 통과한 외부 G2 영수증으로 `killAllowed=True`

**재현 조건:** `root/run`이 외부 디렉터리로 향하는 정션이고, 그 아래 `g2-runtime/main.json`에 현재 리스너의 PID·port·생성 시각을 담은 JSON이 존재합니다.

검사 함수는 `g2-runtime`을 기준으로 시작하므로 그 위의 `root/run`을 검사하지 않습니다. G2 호환 영수증은 발급형 owner/session 비교도 거치지 않습니다. 파일시스템 상태와 프로세스 관측을 메모리에서 모의한 결과:

```text
loadCause=null
kind=g2-runtime
ancestorReparseQueried=false
register_bound.ok=true
killAllowed=true
```

**근거:** [agent_port_lease.py:142](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:142), [agent_port_lease.py:1791](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1791), [agent_port_lease.py:1870](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1870).

실제 Windows 정션은 생성하지 않았습니다. 이는 **코드 경계와 파일시스템 상태를 모의한 재현**이며, 실제 정션 생성 실험과 구분합니다.

### B2. IPv6 리스너 조회 nonzero를 완전한 스냅샷으로 반환

**재현 조건:** 첫 `netstat -p tcp`는 성공하고, 두 번째 `netstat -p tcpv6`가 `returncode=1`로 종료합니다.

두 번째 명령의 nonzero는 `continue`되고, 함수 끝에서 `True`를 반환합니다.

```text
COUNTEREXAMPLE_IPV6_NONZERO
(True, [12345])
```

IPv6 조회 결과가 없는데도 등록·종료 호출부는 완전한 스냅샷으로 받습니다. 기존 F17의 `complete=False` 거부 시험만으로는 이 실패 형태를 덮지 못합니다.

**근거:** [agent_port_lease.py:325](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:325), [agent_port_lease.py:339](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:339).

### B3. `start()`의 `Popen` 예외가 새 세대 상태를 덮어씀

**재현 조건:** `start(expected_generation=1)`이 최초 검사를 통과한 뒤, `Popen` 실행 시점에 저장소가 generation 2의 `running`으로 전환되고 `Popen`이 `OSError`를 발생시킵니다.

예외 처리부는 현재 lease를 다시 읽고 세대·owner 확인 없이 `failed`를 저장합니다. 메모리 저장소로 재현한 결과:

```text
before: generation=2, state=running
after:  generation=2, state=failed
cause=start-failed
exitCode=4
```

이 경로는 뒤에 있는 정상 완료 경로의 `snap_gen` 비교에 도달하지 않습니다.

**근거:** [agent_port_lease.py:1355](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1355).

## 5. 원시 영수증 결함과 최종 수락 조건

**공통 영수증 전체 파일은 유효한 단일 JSON 문서가 아닙니다.** 첫 줄 JSON 뒤에 다음 요약 텍스트가 추가되어 있습니다.

```text
verified=true verdict=VERIFIED_PENDING_APPROVAL testCount=196 failures=0 digestMatches=true
```

엄격한 `json.loads()` 결과는 **2행 `Extra data`**였습니다. 따라서 첫 줄을 별도로 추출해 대조한 결과와, 원본 파일 자체의 기계 판독 가능성을 구분해야 합니다. [common_verifier_v2_receipt.json:2](C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/v2/common_verifier_v2_receipt.json:2)

첫 줄은 **196 tests, skipped 0, failures 0, exit 0, 69,265ms**를 기록하고, postimage 22개는 디스크와 일치합니다. 이 기록을 허위라고 단정하지 않습니다. 다만 **원본 영수증 형식 PASS 및 이번 독립 재실행 PASS로 승격할 수 없습니다.**

최종적으로 **새 블로킹 코드 반례는 0건이 아닌 3건**입니다. 전체 승격 재심에는 B1~B3 각각의 focused RED→GREEN, 원본 전체가 파싱되는 공통 JSON, `occupied_external` 분류의 실행 근거, 그리고 MAIN 승격 보류 원인에 대한 해당 빌드의 실패 자료가 필요합니다. 이번 요청은 읽기 전용 독립 검수이므로 수정·재기동·승격은 수행하지 않았습니다.

아래 집계는 코드·증거 수락 기준 16개 중 10개 PASS입니다. 코드 반례 3건, JSON 형식 1건, 외부 점유 분류 미확인 1건, NPE 원인·기존성 미확인 1건을 미통과로 포함했습니다.

LOOP_CHECKS: 10/16
