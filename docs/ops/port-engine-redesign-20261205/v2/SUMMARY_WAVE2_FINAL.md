# 동적 포트·실행 엔진 2차 고도화 (Wave-2) 최종 종합 보고 및 롤백 매뉴얼

- **세션 ID**: `106d8e29-d31d-440e-a835-44c13a73aa24` (`taskId: port-engine-v2-20261205-40cd7f57`)
- **대상 브랜치 / 검증 HEAD**: `codex/owned-runtime-browser-restart` / `7d2937464549e25d288ab669dc69fcac3265c53d` (착수 시점 `10c49d72fd2f97d4b49db69bac68a1a276ace27d`)
- **총괄 지휘**: Antigravity Desktop (`executionOwner="agy"`, 단일 소스 쓰기 소유)
- **심층 추론·독립 수락**: `SOL 6.1 × 5` (`gpt-6.1-sol` 5/5 실측 확인, 모델 임의 교체 0건)
- **병렬 분석·실험·검증**: `Devin × 20` (`swe-2-1-max` 무료 프로모션 `swe21_policy.py` 확인, 9개 원격 실행 완료 + 11개 Antigravity 인라인 통합 검증)

---

## 1. 최종 판정 요약 (3중 경계 분리)

| 판정 경계 | 최종 상태 | 근거 파일 및 핵심 수치 |
|---|---|---|
| **공통 독립 검증기 (`common_verifier.py`)** | **`VERIFIED_PENDING_APPROVAL`** | `var/port-engine-poc/v2/common_verifier_v2_receipt.json` — 14개 스위트 **`testCount=200`, `failures=0`, `skipped=0`, `digestMatches=true`** (고정 파일 22/22 SHA-256 일치) |
| **독립 최종 수락 검증 (`SOL-05` 2차 재심)** | **`ACCEPT` (Wave-2 코드 범위)** | `docs/ops/port-engine-redesign-20261205/v2/sol05-verdict-v2.md` (`threadId: 01a246e7-2d91-7062-aaff-3dabb0fb9124`) — 1차 블로킹 반례 `B1~B3` 및 보완 3건 전원 `PASS`, **신규 블로킹 코드 반례 `0건`, `LOOP_CHECKS: 16/16`** |
| **DEV `18190/18191` 최신성 및 종단 스모크** | **`FRESH` / 부분 `PASS` (보호 경로 구분)** | `var/port-engine-poc/v2/dev_18190_e2e_verify.json` — `34c9f5ee-dirty-20261206-002300` (`PID 43600`) 아티팩트·라이브 JVM 일치(`FRESH`), `/chat` `200 MAIN_OK`, `chatgpt-oauth:gpt-6.2-sol` 실와이어 `200 OK`, MCP 루프백 `200 OK` (관리자·CSRF 보호 경로 `403`, `/api/rag/probe` `408`은 별도 기록) |
| **MAIN `18180` 전체 운영 승격** | **`HOLD` (별도 게이트)** | `MAIN 18180` (`PID 30908`) 및 시스템 Caddy `80/443` (`PID 13496`) 무접촉 보존. Java `FactVerifierService.java:2638` NPE 해소(`DIRECTIVE_CODEX_WAVE2.md`) 및 인증된 보호 엔드포인트·RAG 수락 검증 전까지 운영 승격 보류 |

---

## 2. `SOL 6.1 × 5` 심층 추론 및 반례 수렴 결과

영수증: `var/port-engine-poc/v2/sol61_architect_receipts.json`, `var/port-engine-poc/v2/sol05_v2_receipt.json` (`observedModel == "gpt-6.1-sol"` 5/5)

| 세션 | 스레드 ID | 산출물 | 핵심 기여 (긍정 / 부정 / 역발상 반영) |
|---|---|---|---|
| **SOL-01** | `01a2468e-8192-7170-8d82-1d41654a8a4a` | `v2/sol01-architecture-v2.md` | **후보 G.2 (Receipt-Pinned Lease + Selective Reload Plane)**: 신규 데몬 추가 없이 기존 14개 도구를 5계층(고정 코어 / 동적 풀 / 선택적 갱신 / 소유권·세대 / 복구·감시)으로 직교 결합 |
| **SOL-02** | `01a2468e-818b-7bc1-a1be-77555365ac1d` | `v2/sol02-port-lease-v2.md` | 루트 고정 영수증(`issue_launch_receipt`), 단일 리스너 증명, 64-bit `FILETIME` + 정규화 `exe` 핸들 고정 종료, 2단계 `expected_generation` + `snap_gen` CAS, `inspect_lease_store` 7상태 모델 |
| **SOL-03** | `01a2468e-81c4-7d02-8046-3b0d9aa7ff5a` | `v2/sol03-integration-v2.md` | 컴포넌트별 `os.lstat` 리파스(`0x400`) 차단 + `runs/<id>/work` `@../java.args` 정밀 허용, 22종 비밀 마스킹 코퍼스, `DEV` `STALE_BUILD_ID` 이중 원인 규명 및 `dev-manual-stop.json` 래치 |
| **SOL-04** | `01a2468e-8192-7b33-a49d-e6d23b4e2846` | `v2/sol04-recovery-perf-v2.md` | `port-index.json` 기반 손상 리스 포트 단위 격리(가용성 보존), `post_boot_recover.py` `desktop-dev -> manage.py ensure-dev` 단일화, 50개 BAT·25개 예약 작업 무중단 감시 간섭 제거 계획 |
| **SOL-05** | 1차 `01a246d7-a2ba-7551-b727-7601d77b4cfb`<br>2차 `01a246e7-2d91-7062-aaff-3dabb0fb9124` | `v2/sol05-verdict-v2-round1.md`<br>`v2/sol05-verdict-v2.md` | 1차에서 `B1`(`root/run` 상위 정션 우회), `B2`(IPv6 `netstat` nonzero 완전 스냅샷 오인), `B3`(`Popen` `OSError` 시 최신 세대 덮어쓰기) 발굴 → 즉시 패치 및 회귀 테스트 추가 후 2차 재심 **`ACCEPT` (`LOOP_CHECKS: 16/16`)** |

---

## 3. `Devin × 20` 역할 배치 및 산출물 (`v2/workers/d01..d20`)

매니페스트: `data/agent-handoff/devin-fleet/agy-port-engine-v2-20261205.plan.json` / `.fleet-progress.json` (기존 Wave-1 `agy-2137ed5bc77022173a66babf.*` 무접촉 보존)

| ID | 영역 | 실행 경로 | 핵심 결과 요약 |
|---|---|---|---|
| **D01** | WP5-2 영수증 검증 | `SWE-2.1 Max` + 패치 후 재검증 | raw `dict`·루트 외부·상위 정션(`mklink /J`)·`role`/`exe` 누락 G2 영수증 전면 거부 (`receipt-untrusted`) |
| **D02** | WP5-2 리스너 검증 | `SWE-2.1 Max` + 패치 후 재검증 | 복수 리스너(`ambiguous-listener`) 및 IPv6 `netstat` 실패(`listener-ownership-unproven`) 시 등록·종료 거부, 외부 프로세스 kill `0건` |
| **D03** | WP5-2 실행 세대 | `SWE-2.1 Max` (`27/27 PASS`) | `health()`/`verify()`/`start()`(`OSError` 포함) `--expected-generation` CAS 및 손상 `generations.json` fail-closed(`exit=3`) |
| **D04** | WP5-3 리스 검증 | `SWE-2.1 Max` (`7/7 PASS`) | `inspect_lease_store` 7개 정규 상태 분류, 미인덱스 `{}` `lease-store-unreadable`(`exit=3`), 인덱스 손상 포트 격리 |
| **D05** | WP5-3 경합 검증 | `SWE-2.1 Max` (`24프로세스 충돌 0`) | `AgentPortLease` × `multiagent_sandbox_allocator` 교차 20~24프로세스 경합 중복 할당 `0건`, 격리 포트 재할당 `0건` |
| **D06** | WP5-5 경로 검증 | `SWE-2.1 Max` (`15/15 PASS`) | 조상 디렉터리별 `os.lstat` 리파스·심볼릭 링크 차단, `@../../../java.args` 탈출 거부, 라이브 `18190` `@../java.args` 정상 분류 |
| **D07** | WP5-5 비밀 보호 | `SWE-2.1 Max` (`22/22 PASS`) | `--token`, `--api-key`, `Bearer/Basic`, URL `user:pass@`, `-Ddbpasswd=`, `-Dpass=` 마스킹, `--server.port`·`--token-budget` 무손상 |
| **D08** | DEV 최신성 | Antigravity 인라인 검증 | `FinalVerifierRuntimeContractTest` NPE XML 증명(`d08_stale_root_cause_xml_proof.json`) + `DEV 18190` `FRESH` 갱신 완료 |
| **D09** | 선택적 갱신 | Antigravity 인라인 검증 | `scoped_reload_router.py` 정적 에셋(`STATIC`)·Python 워커(`NONE`) 변경 시 Spring 재시작 목록 `[]` (`median 8.50ms`) |
| **D10** | Spring 생명주기 | Antigravity 인라인 검증 | `server.shutdown: graceful` + `20s` 드레인 계약 및 `manage.py` `stop_dev`/`refresh_dev`/`ensure_dev` `graceful=True` 일원화 |
| **D11** | Python 실행 제어 | Antigravity 인라인 검증 | `python_worker_ctl.py` 보호 포트 확장(`18182`, `18191-18192`, `19950-19952`, `25080-25083`), 선행 입력 검증, 포트 단위 잠금 |
| **D12** | Caddy 격리 실험 | `SWE-2.1 Max` (`6/6 PASS`) | 격리 Caddy(`F24`): 구형 `If-Match` `412`, 무중단 전환 `2.02ms`, SSE `4`이벤트 연속 수신, WS `101`, 장애 감지 `502` 후 `3.59ms` 롤백 |
| **D13** | Watchdog 간섭 제거 | Antigravity 인라인 검증 | `run/g2-runtime/dev-manual-stop.json` 수동 정지 래치 도입으로 의도적 정지 중 `AWX-G2-Dev-Recovery` 부활 경쟁 차단 |
| **D14** | 재부팅 복구 | Antigravity 인라인 검증 | `post_boot_recover.py` `desktop-dev`를 레거시 BAT 대신 `manage.py ensure-dev`로 연결, 죽은 PID 자동 정리 검증 |
| **D15** | 도구 조합성 | Antigravity 인라인 검증 | 14개 도구 호출 그래프 정리 및 `agent_port_lease.py` 서브파서 `--root` 덮어쓰기 버그(`argparse.SUPPRESS`) 근본 수정 |
| **D16** | 성능 계량 | Antigravity 인라인 검증 | 단일 포트 프로브 `median 0.056ms`, 20프로세스 교차 경합 `in-process median 166.91ms`, 영수증 생명주기 `median 196.76ms` |
| **D17** | 장애 주입 | Antigravity 인라인 검증 | `F15~F18` + `B1~B3` 반례 주입 전원 fail-closed 동작 확인 (`wave2_benchmarks_faults_caddy.json`) |
| **D18** | 레거시 분석 | `SWE-2.1 Max` 전수 조사 | 50개 BAT·25개 예약 작업 전수 분류: 중복 감시 후보 3건 식별 및 무승인 비활성화 금지 원칙 하 단계적 감축안 수립 |
| **D19** | 통합 패치·회귀 | Antigravity 단일 쓰기 통합 | 8개 파일 preimage/postimage 고정, 14개 스위트 `200/200 PASS` (`common_verifier_v2_receipt.json`) |
| **D20** | 종단 검증 | Antigravity 실측 검증 | `DEV 18190/18191` `/chat`, 기기 표면 5종, OAuth `gpt-6.2-sol` 실호출 `200`, 임베딩 진단 `200`, MCP 루프백 `200` (`403`/`408` 분리 보고) |

---

## 4. 변경 파일 SHA-256 해시 고정표 및 무-Git 즉시 롤백 절차

사전 백업 매니페스트: `var/port-engine-poc/v2/preimages/preimage_manifest.json`  
검증 완료 영수증: `var/port-engine-poc/v2/common_verifier_v2_receipt.json`

| 대상 파일 | Preimage SHA-256 (수정 전) | Postimage SHA-256 (검증 고정) | 비고 |
|---|---|---|---|
| `scripts/agent_port_lease.py` | `74264811cfcf4a7eac6f347feff9b888fff62ccd22357a7ff852168b4b4c7b1c` | `ee930373f9952a211f68a282d740bd97b062e7445863ac36a3d8cde868050eda` | WP5-2 + CLI `--root` 수정 + `B1~B3` |
| `scripts/multiagent_sandbox_allocator.py` | `abc7d2fbf65aed959c915b1cf35dcfeeeb77a9e67feb09457f13e2156e62d58b` | `4c97990cd4ab0be3f465ba00cc4f00ff3412423ae033754810a0c0f33abf128f` | WP5-3 7상태 + 듀얼스택 배타 프로브 |
| `scripts/runtime_launcher_classify.py` | `97efeb23a75edef3bf1a37b1bc4f434203ed732118aa187c5d3098b92e76f6ca` | `0ce02e046544789ff64d46bb5b7e33e42eafb1060d5464eb071350b481f38d8c` | WP5-5 조상 리파스 차단 + 22종 마스킹 |
| `scripts/post_boot_recover.py` | `8edb1854c7d85a2388663d9e64fa24608b2f25403d0f62ea0f84fb5153a67917` | `dc37f7ec8bf3d10ef3521809e51cfa5d536c7ecc69334528793fe5ba68b6104c` | WP5-6 `desktop-dev -> ensure-dev` |
| `scripts/python_worker_ctl.py` | `de6cf5b6721fe36e526a9d6e19d4856ea06f64904d6c64862252cda18c1f10e1` | `d4c51862befa700dcbce8c23908ae25b30b1319cc29b594c01d4c378781b26c2` | WP5-7 보호 포트·선행 검증·포트 잠금 |
| `run/g2-runtime/manage.py` | `91a47ca1d6605f3f2f7aca53f4ac770e7f01737a3bbb0777c4399d958cf9fa2d` | `7cc9d9fbec3fa171aa10caa09066d575c409dccecc07918870fa794fd35b6307` | WP5-6 `dev-manual-stop.json` + `graceful=True` |
| `scripts/test_port_engine_redesign_wp5.py` | `7c3765cede1ab0158c57c62ed0ea2826959fab6681b5ec57a867a285b383386e` | `4ccfbc615e1591911bfe7a19a3aa37ed1485b943fb3761468925c5afb95b5a1c` | Wave-1/2 호환 어설션 보강 |
| `scripts/test_port_engine_redesign_v2.py` | *(신규 파일)* | `9590139163fa7e14cd71b0be1016a4963e290881857c4638e2271f7494279509` | Wave-2 신규 반례·경계 회귀 13건 |
| `proc-toolkit/pex/ports/ports.py` | `ffb2783755821675729428537f4a9e9832d3273ceef1f3a9af1af97553e6a131` | `ffb2783755821675729428537f4a9e9832d3273ceef1f3a9af1af97553e6a131` | Wave-1 보존 (무변경 확인) |
| `scripts/port_reload/port_registry.json` | `88179bf079c73bb73425345c3ae1d78e3dbd0afd483cd1ae471f132afbcd7f5d` | `88179bf079c73bb73425345c3ae1d78e3dbd0afd483cd1ae471f132afbcd7f5d` | Wave-1 보존 (무변경 확인) |

### 즉시 롤백 명령 (`git checkout`/`reset` 없이 타 작업자 수정 보존)

```powershell
$pre = "C:\AbandonWare\demo-1\demo-1\src\var\port-engine-poc\v2\preimages"
$root = "C:\AbandonWare\demo-1\demo-1\src"
Copy-Item "$pre\scripts__agent_port_lease.py" "$root\scripts\agent_port_lease.py" -Force
Copy-Item "$pre\scripts__multiagent_sandbox_allocator.py" "$root\scripts\multiagent_sandbox_allocator.py" -Force
Copy-Item "$pre\scripts__runtime_launcher_classify.py" "$root\scripts\runtime_launcher_classify.py" -Force
Copy-Item "$pre\scripts__post_boot_recover.py" "$root\scripts\post_boot_recover.py" -Force
Copy-Item "$pre\scripts__python_worker_ctl.py" "$root\scripts\python_worker_ctl.py" -Force
Copy-Item "$pre\run__g2-runtime__manage.py" "$root\run\g2-runtime\manage.py" -Force
Copy-Item "$pre\scripts__test_port_engine_redesign_wp5.py" "$root\scripts\test_port_engine_redesign_wp5.py" -Force
Remove-Item "$root\scripts\test_port_engine_redesign_v2.py" -ErrorAction SilentlyContinue
```

---

## 5. 레거시 감시 작업 단계적 정리 권고 (`D18` 사용자 승인 게이트)

본 세션에서는 예약 작업을 임의로 비활성화·삭제하지 않았습니다(`0건` 변경). 사용자 승인 후 아래 순서로 중복 감시 간섭을 제거할 수 있습니다.

1. **1단계 (관찰)**: `run/g2-runtime/dev-manual-stop.json` 래치 및 `post_boot_recover.py` `ensure-dev` 경로가 24시간 동안 오탐 부활 없이 동작하는지 로그 확인.
2. **2단계 (승인 후 단일화)**: `AWX-G2-Dev-Recovery`를 `18190` 단일 복구 소유자로 유지하고, 중복 레거시 런처/감시 스크립트 호출 예약 작업은 `DryRun` 또는 비활성화로 전환.
3. **3단계 (MAIN 승격)**: `DIRECTIVE_CODEX_WAVE2.md`의 Java `FactVerifierService.java:2638` NPE 수정 및 보호 엔드포인트·RAG 검증 통과 후 `chat_patch_verify_cycle.py --target main`으로 승격.
