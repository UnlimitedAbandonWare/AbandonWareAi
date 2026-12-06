**최종 판정: 동적 포트·실행 엔진 Wave-2 코드 범위는 `ACCEPT`입니다.** 1차 블로킹 반례 B1·B2·B3와 추가 지적 3건의 해소를 확인했으며, 이번 재심 범위에서 **신규 블로킹 코드 반례는 0건**입니다. **MAIN 18180 전체 운영 승격은 별도 게이트로 보류**합니다.

판정 대상은 직접 확인한 HEAD `7d2937464549e25d288ab669dc69fcac3265c53d`와 지정된 파일의 디스크 내용입니다. 지정 8개 파일의 SHA-256은 제시값과 모두 일치했고, 공통 영수증의 pre/post 해시 22개도 현재 디스크와 일치했습니다. 마지막 재확인에서도 변경된 postimage는 0개였습니다.

이번 세션에서는 소스·원시 영수증·원본 JUnit XML을 직접 읽고, 파일 쓰기·프로세스 시작·HTTP 호출 없이 메모리 모의 검사를 수행했습니다. **200개 전체 테스트와 실제 Windows 정션 테스트의 통과는 저장된 실행 영수증으로 확인했으며, 이번 세션에서 재실행한 결과와 구분합니다.**

## 1. 최종 독립 수락 판정 요약표

| 대상 | 최종 판정 | 확인 근거와 적용 범위 |
|---|---|---|
| **WP5-2 — 영수증 신뢰·리스너·세대 펜싱** | **ACCEPT** | 루트부터 조상 경로 검사, G2 호환 영수증의 role·exe 요구, IPv6 nonzero 실패 처리, `start()` 예외 경로의 소유권·세대 확인을 검증했습니다. B1·B2·B3 해소. |
| **WP5-3 — allocator 격리·7상태 분류** | **ACCEPT** | `occupied_external`을 실제로 채우는 경로와 회귀 테스트가 존재합니다. 기존 6상태의 격리·재사용 검사도 유지됩니다. |
| **WP5-5 — 런처 경로 검증·마스킹** | **ACCEPT** | 컴포넌트별 리파스 검사와 최종 경로 포함 관계를 확인했습니다. 현재 `mask()`의 canary·정상 인자 검사가 통과했고, 저장 코퍼스 22개를 현재 함수에 재적용한 출력도 모두 일치했습니다. |
| **WP5-6 — 복구→DEV 관리 경로** | **ACCEPT** | `desktop-dev → manage.py ensure-dev`, 수동 정지 래치, 기존 DEV의 `graceful=True` 종료 경로를 확인했습니다. |
| **WP5-7 — Python worker 제어** | **ACCEPT** | 18182 등을 포함한 보호 포트, stop 이전 입력 검증, 포트 잠금 내부의 소유권 조회·stop→start 순서를 확인했습니다. |
| **파츠 조합성** | **ACCEPT** | 공통 엔진의 기존 블로킹 반례가 해소됐고, 관련 14개 테스트 파일을 포함한 영수증은 200개 통과·실패 0·스킵 0입니다. 코드·테스트 postimage 22개가 일치합니다. |
| **DEV 최신성·OAuth** | **ACCEPT — 기록된 실행 시점에 한정** | **2026-12-06 00:28:40 KST** 영수증의 artifact/live JVM build ID 일치, `FRESH`, `/chat` 200, OAuth 모델·공급자의 wire 관측과 HTTP 200을 수락합니다. 현재 HEAD 전체에 대한 새 실행 증거는 `not_observed`입니다. |
| **동적 포트·실행 엔진 Wave-2 코드 승격** | **ACCEPT** | 지정된 WP 범위의 코드 수락 조건을 충족했습니다. 이 판정 자체가 배포나 Git 반영을 수행했다는 뜻은 아닙니다. |
| **MAIN 18180 전체 운영 승격** | **HOLD — 별도 게이트** | Java 제품 코드의 현재 빌드 귀속 검증과 보호 엔드포인트·RAG 검증은 별도입니다. 저장된 403·408을 성공으로 합산하지 않습니다. |

공통 실행 근거는 [common_verifier_v2_receipt.json:10](C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/v2/common_verifier_v2_receipt.json:10), 실행 대상은 [common_verifier_v2_spec.json:33](C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/v2/common_verifier_v2_spec.json:33), 해시 연결은 [common_verifier_v2_receipt.json:57](C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/v2/common_verifier_v2_receipt.json:57)에서 확인했습니다.

## 2. 1차 지적사항 6건 재심 결과

| 지적사항 | 결과 | 정확한 코드·원자료 근거와 재검증 결과 |
|---|---|---|
| **B1 — 영수증 상위 정션 우회·G2 호환 영수증 검증** | **PASS** | `_verify_jailed_regular_file()`은 기준 디렉터리와 각 하위 컴포넌트를 `os.lstat()`으로 검사하고, symlink·리파스 비트 `0x400`을 거부한 뒤 `resolve(strict=True)`의 포함 관계를 재확인합니다. 두 영수증 경로 모두 **`self.root`를 기준으로 호출**합니다. [agent_port_lease.py:142](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:142), [1823](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1823), [1833](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1833). G2 호환 영수증은 허용 role과 비어 있지 않은 exe를 요구하고 live exe와 대조합니다. [1905](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1905), [1961](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1961). 메모리 검사에서 `run`, `var`, `var/agent-port-lease`, `receipts` 각 조상의 리파스 주입 **4/4 거부**. 실제 `mklink /J` 테스트도 추가되어 공통 통과 영수증의 실행 대상에 포함됩니다. [test_port_engine_redesign_v2.py:581](C:/AbandonWare/demo-1/demo-1/src/scripts/test_port_engine_redesign_v2.py:581), [604](C:/AbandonWare/demo-1/demo-1/src/scripts/test_port_engine_redesign_v2.py:604). |
| **B2 — IPv6 netstat nonzero를 완전 스냅샷으로 처리** | **PASS** | 두 번째 조회도 `rc != 0`이면 즉시 `False`를 반환하며 이미 관측한 PID만 진단용으로 보존합니다. [agent_port_lease.py:329](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:329), [341](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:341). 현재 함수의 메모리 실행에서 IPv4 성공·IPv6 exit 1 입력은 **`complete=False, pids=[12345]`**였습니다. 회귀 테스트: [test_port_engine_redesign_v2.py:628](C:/AbandonWare/demo-1/demo-1/src/scripts/test_port_engine_redesign_v2.py:628). |
| **B3 — `Popen` 실패 시 새 세대 덮어쓰기·카운터 타입 검증** | **PASS** | `except OSError`에서 잠금을 다시 잡고 `_owned`, `_check_expected_generation`, `snap_gen`을 확인한 뒤에만 실패 상태를 저장합니다. [agent_port_lease.py:1371](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:1371). 메모리 재현에서 spawn 직전 generation을 2로 바꾸자 **`stale-generation`을 반환하고 generation 2·running·PID 55555를 보존**했습니다. 회귀 테스트: [test_port_engine_redesign_v2.py:644](C:/AbandonWare/demo-1/demo-1/src/scripts/test_port_engine_redesign_v2.py:644). 카운터는 모든 값에 `int >= 0`, `not bool`을 요구합니다. [agent_port_lease.py:753](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:753). 잘못된 값 7종은 모두 `generation-store-corrupt`, exit 3으로 거부했고 write 호출은 0회였습니다. |
| **WP5-3 — `occupied_external` 미충전** | **PASS** | `_record_external_if_busy()`가 OS 포트 probe 실패를 `byState["occupied_external"]`에 기록합니다. 종료된 lease의 포트와 명시적 `probe_ports` 양쪽에서 호출됩니다. [multiagent_sandbox_allocator.py:542](C:/AbandonWare/demo-1/demo-1/src/scripts/multiagent_sandbox_allocator.py:542), [653](C:/AbandonWare/demo-1/demo-1/src/scripts/multiagent_sandbox_allocator.py:653), [684](C:/AbandonWare/demo-1/demo-1/src/scripts/multiagent_sandbox_allocator.py:684). 실제 소켓 점유 테스트가 추가됐습니다. [test_port_engine_redesign_v2.py:670](C:/AbandonWare/demo-1/demo-1/src/scripts/test_port_engine_redesign_v2.py:670). 별도 메모리 검사에서도 **7개 상태 키와 지정 busy port의 외부 점유 분류**를 확인했습니다. |
| **공통 영수증 — 단일 JSON 형식 결함** | **PASS** | 전체 파일이 `json.loads()`를 통과하는 단일 객체입니다. `testCount=200`, `failures=0`, `skipped=0`, `digestMatches=true`, 명령 exit 0을 확인했습니다. [common_verifier_v2_receipt.json:10](C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/v2/common_verifier_v2_receipt.json:10). **실제 파일에는 최상위 `pinnedCount` 키가 없습니다.** 다만 `digests.pre`·`post`의 항목 수가 각각 22이고 디스크와 전부 일치하므로, 22개 고정 대상이라는 실질 주장은 확인됩니다. |
| **`FinalVerifierRuntimeContractTest` — 빌드 귀속 XML 근거 부족** | **PASS — 증거 귀속 충족** | 증빙 JSON의 `xmlPath`가 가리키는 원본 XML을 직접 파싱했습니다. suite 속성이 전부 일치하고, **tests 96·failures 2·errors 0** 및 두 실패의 이름·타입·스택 첫 5줄이 JSON과 정확히 일치했습니다. [d08_stale_root_cause_xml_proof.json:3](C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/v2/d08_stale_root_cause_xml_proof.json:3), [원본 JUnit XML](C:/AbandonWare/demo-1/demo-1/src/build/restart-verify-vibe-chat-0d294670f354/test-results/test/TEST-com.example.lms.service.FinalVerifierRuntimeContractTest.xml). 이는 **해당 빌드의 NPE 실패 증거가 확보됐다는 PASS**이며 Java 결함 수정 완료 판정은 아닙니다. |

보완 사항의 인접 경로도 확인했습니다. WP5-6의 복구 연결은 [post_boot_recover.py:1494](C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_recover.py:1494), DEV 수동 정지·정상 종료는 [manage.py:1617](C:/AbandonWare/demo-1/demo-1/src/run/g2-runtime/manage.py:1617)에 있습니다. WP5-7의 보호 포트는 [python_worker_ctl.py:46](C:/AbandonWare/demo-1/demo-1/src/scripts/python_worker_ctl.py:46), 사전 검증·잠금·stop→start는 [827](C:/AbandonWare/demo-1/demo-1/src/scripts/python_worker_ctl.py:827)에 있습니다.

## 3. 긍정·부정·역발상 3원 분석

**긍정 관점 — 이전 거부 사유가 실제 구현에서 해소됐습니다.**  
정상 경로에만 있던 방어가 이번에는 누락됐던 경계까지 이어집니다. 영수증 검사는 루트부터 시작하고, IPv6 명령의 비정상 종료도 불완전으로 처리하며, 프로세스 생성 실패 후 상태 저장에도 세대 확인을 적용합니다. allocator 역시 외부 점유 상태를 실제 결과로 보고합니다. 추가된 네 회귀 테스트가 포함된 200개 테스트 영수증과 현재 postimage가 일치하므로, 다른 소스에 대한 과거 GREEN을 그대로 수락한 경우가 아닙니다.

**부정 관점 — 운영 수락 범위와 설계 한계는 남습니다.**  
DEV 최신성·OAuth 증거는 저장된 특정 빌드와 실행 시점에 귀속됩니다. 현재 소스 HEAD 전체의 최신 실행을 입증하지 않습니다. OAuth smoke의 HTTP 200·관측 모델 `gpt-6.2-sol`·공급자 `chatgpt_oauth`와 별개로, OAuth recovery는 403입니다. LangGraph replay 403, RAG probe 408, GraphRAG 비활성·dry-run 및 보호 호출 403도 성공으로 확대할 수 없습니다. [dev_18190_e2e_verify.json:5](C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/v2/dev_18190_e2e_verify.json:5), [74](C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/v2/dev_18190_e2e_verify.json:74), [93](C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/v2/dev_18190_e2e_verify.json:93), [321](C:/AbandonWare/demo-1/demo-1/src/var/port-engine-poc/v2/dev_18190_e2e_verify.json:321).

또한 외부 점유 분류는 `probe_system=True`이고 검사 대상 포트가 주어진 범위에서 작동합니다. 모든 OS 포트를 자동으로 열거하는 기능은 아닙니다. 경로 검사와 파일 읽기 전체의 원자성, 모든 PID 재사용 경쟁에 대한 포괄적 안전성까지 이번 검수로 보증하지 않습니다. **이 한계에서 새 우회가 재현된 것은 없습니다.**

MAIN 운영 승격의 다음 검증은 **승격할 Java 산출물에 귀속된 계약 테스트와, 필요한 권한으로 수행한 보호 엔드포인트·RAG 수락 증거 확보**입니다. 이 별도 게이트는 이번 Python 포트·실행 엔진의 코드 수락을 뒤집지 않습니다.

**역발상 관점 — GREEN과 과거 FAIL 모두 입력 계약과 연결해 판단했습니다.**  
B1은 파일 자체 대신 상위 조상의 리파스를, B2는 예외 대신 nonzero 종료를, B3는 정상 완료 대신 spawn 실패 직전의 세대 교체를 검사했습니다. 현재 함수에서 모두 기존 반례를 차단했습니다.

반대로 남아 있는 D01의 `CURRENT_IMPLEMENTATION_VULNERABLE` 문자열도 그대로 최종 반례로 채택하지 않았습니다. 원자료의 실패 3건은 허용되지 않는 `synthetic-receipt.json`·`synthetic-issued.json`의 수락 기대 2건과, 일반 dict에 대한 거부 사유 기대 불일치 1건입니다. 해당 원자료도 `untrustedKillAllowedReproduced=false`를 기록합니다. 이 실패들은 현재 계약을 통과하는 공격 재현 근거가 아닙니다.

검수용 메모리 모형에서 발생한 `os.sep` 누락과 예외 문자열 비교 오류는 수정해 재검증했습니다. 최종 집계는 수정된 모형의 결과이며, 이 중간 오류를 제품 코드 실패로 계산하지 않았습니다.

## 4. 신규 블로킹 코드 반례 및 최종 집계

**신규 블로킹 코드 반례: 0건.** B1·B2·B3를 포함한 지적사항 6건은 모두 재심 `PASS`입니다. **동적 포트·실행 엔진 Wave-2 코드 승격은 `ACCEPT`**, **MAIN 전체 운영 승격은 별도 게이트 `HOLD`**로 확정합니다.

이번 세션의 최종 직접 검사 16건은 조상 리파스 4건, IPv6 nonzero 1건, 시작 실패 세대 보존 1건, 잘못된 카운터 값 7건, 외부 점유 분류 1건, 현재 마스킹 테스트 1건, 최종 postimage 대조 1건입니다. 모두 통과했습니다. 저장된 전체 테스트 **200/200**은 별도의 실행 영수증 근거이며 이 16건에 합산하지 않았습니다.

LOOP_CHECKS: 16/16
