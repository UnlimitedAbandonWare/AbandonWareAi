# SOL 3 — PC 전원·부팅·프로세스·포트·서버 자동 복구 구조 설계

- **slot**: `sol-03-power-boot-recovery` (`sol-architect`)
- **ok**: `True` | **requestedModel**: `gpt-6.2-sol` | **observedModel**: `gpt-6.2-sol`
- **threadId**: `01a246d0-bb9e-7f83-b90a-f94f3a2dedf8` | **elapsedSec**: `278.5`
- **sessionDir**: `C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261206-002653-sol-03-power-boot-recovery-i7m7mfw8`

---

# SOL 3 — PC 전원·부팅·서비스 자동 복구 설계

**전원 복귀는 외부 장치와 UEFI가 담당하고, Windows 복구는 대상 세션과 서비스 소유권을 확인한 뒤 시작합니다.** 현재 예약 작업 스냅샷에는 BootTrigger가 0개이며 활성 작업 45개 중 44개의 `RestartCount`가 0입니다. `AWX-PostBootRecovery`는 대화형 사용자 계정에서 로그온·시간 트리거로 실행되므로, 로그인 전 복구를 보장하지 않습니다. [예약 작업 스냅샷](C:/AbandonWare/demo-1/demo-1/src/var/session-evidence/scheduled_tasks_snapshot_20261206.json:628) · [예약 작업 설치 코드](C:/AbandonWare/demo-1/demo-1/src/scripts/install_post_boot_task.ps1:155)

요청 기준은 `8d3e5bb3464c`이고, 읽기 시점의 같은 브랜치 HEAD는 `34c9f5ee38e1`입니다. 지정한 JSON 9개와 `post_boot_recover.py`의 1–320행은 요청 기준과 일치합니다. 아래 `env_session_ensure.py`와 포트 소유권 앵커는 현재 작업 트리 기준입니다. 파일·예약 작업·전원 설정 변경 없이 검토했습니다.

## 1. 일곱 상태와 복구 범위

| 상태 | 판정과 허용 동작 |
|---|---|
| **1. S5 완전 종료** | 완전 종료 증거와 대기전원을 확인합니다. 검증된 펌웨어 WoL 또는 스마트플러그의 AC 복귀로 전원을 올리고 **3번**으로 전환합니다. Fast Startup을 통한 종료는 `hybrid-shutdown`으로 별도 기록하고, 전원이 돌아오면 역시 **3번**으로 전환합니다. |
| **2. S3 절전 / 명시적 S4 최대 절전** | WoL로 기존 Windows 세션을 복귀시킵니다. 복귀 이벤트를 부팅 ID와 별도로 기록하고 NIC·포트·기존 PID를 다시 확인합니다. 로그인 세션이 살아 있으면 **5–7번**을 재판정합니다. 잠금 화면은 로그아웃과 구분합니다. |
| **3. Windows 부팅 후 로그인 전** | 신규 `AtStartup` 진입점은 전용 최소 권한 계정에서 네트워크·디스크·소유권을 확인합니다. 서비스 계정으로 설정·인증서·저장소 접근이 입증된 코어 서비스만 기동합니다. 사용자 프로필이나 OAuth가 필요한 항목은 `WAIT_LOGON`으로 넘깁니다. [Microsoft BootTrigger](https://learn.microsoft.com/en-us/windows/win32/taskschd/boottrigger) |
| **4. 로그인 직후** | 대상 사용자 세션에서 기존 `AWX-PostBootRecovery`가 실행됩니다. **3번**에서 올라온 서비스는 기존 PID에 연결하고, 사용자 환경과 승인된 브리지를 확인합니다. 부팅 ID와 로그온 세션 ID로 해당 초기화의 완료를 기록합니다. |
| **5. OS 정상 / 개발 서비스 전체 중단** | 초기화가 끝난 OS에서 코어 3개가 모두 내려갔다는 증거가 있으면, 코어 소유 런처를 의존성 순서로 호출합니다. 전원 조작이나 Windows 재부팅은 이 경로의 동작에 포함하지 않습니다. |
| **6. Codex·Antigravity만 종료** | 코어와 활성 MCP가 정상이라면 서버 조치는 생략합니다. Codex는 기존 시작 소유자와 사용자 시작 정책을 따르고 의도적 종료를 존중합니다. Antigravity IDE·CLI는 사용자가 공식 앱에서 직접 시작하며, 자동 복구는 인계 자료의 상태까지만 처리합니다. [데스크톱 도우미 정책](C:/AbandonWare/demo-1/demo-1/src/configs/post-boot.d/desktop-helpers.json:4) |
| **7. 부분 서버·MCP 장애** | 코어 일부 또는 사용 중인 MCP의 기능 검사만 실패하면 해당 구성요소와 의존 경로만 복구합니다. 미사용 On-Demand 서비스는 `INACTIVE_ON_DEMAND`, 외부 소유 포트나 불명확한 프로세스는 `HOLD`로 기록합니다. |

전원·부팅·로그온 상태를 먼저 결정하고, 정상 실행 구간에서 **5 → 7 → 6** 순으로 판정합니다. 한 번의 네트워크 타임아웃만 관측되면 `UNKNOWN`으로 기록합니다.

## 2. 이 PC의 WoL·스마트플러그 전제

- **공통 하드웨어.** 실기에서 `Gigabyte X570 AORUS ELITE / BIOS F39`를 확인했습니다. 매뉴얼 기준 UEFI `Settings → Platform Power`에서 `Wake on LAN=Enabled`, `ErP=Disabled`로 설정하고 `IO Ports → Onboard LAN Controller=Enabled`를 확인합니다. PSU 대기전원과 I211 유선 링크를 유지하고, 동일 LAN이나 VPN 뒤의 상시 가동 릴레이에서 I211 MAC으로 Magic Packet을 보냅니다. 현재 UEFI 메뉴 값은 미확인입니다. [GIGABYTE 보드 매뉴얼](https://download.gigabyte.com/FileList/Manual/mb_manual_x570-aorus-elite-wifi_1002_e_v1.pdf#page=29)
- **S3 / 명시적 S4.** I211의 `WakeOnMagicPacket=Enabled`와 Windows 장치의 깨우기 허용이 필요합니다. 현재 `powercfg /devicequery wake_armed`에 I211이 표시됩니다. Magic Packet 전용 정책을 쓰려면 Windows 전원 관리에서 해당 옵션을 선택하고 `WakeOnPattern`을 끄며, `WakeOnLink`는 Disabled로 둡니다. `wake_armed`는 무장 상태의 단서입니다. S3와 명시적 S4에서 각각 패킷을 보내 실제 복귀와 `powercfg /lastwake`를 확인해야 합니다. [Intel 원격 깨우기](https://www.intel.com/content/www/us/en/support/articles/000005793/ethernet-products.html) · [Microsoft powercfg](https://learn.microsoft.com/en-us/windows-hardware/design/device-experiences/powercfg-command-line-options)
- **S5 / Fast Startup 함정.** 현재 `EnablePME=Disabled`는 Intel이 안내하는 종료 상태 Magic Packet 경로의 전제 미충족입니다. S5 WoL을 채택하려면 `Enable PME=Enabled`와 펌웨어의 S5 지원을 확인한 뒤 `shutdown.exe /s /t 0`으로 들어간 실제 S5에서 검증합니다. Windows 10의 일반 종료는 Fast Startup이 켜져 있으면 하이브리드 S4로 들어가며 Windows가 NIC를 WoL용으로 무장하지 않습니다. 명시적 S4 최대 절전과 다른 경로입니다. Fast Startup을 끄거나 PME를 켜는 조치만으로 S5 성공을 판정할 수 없습니다. [Microsoft WoL 동작](https://learn.microsoft.com/en-us/troubleshoot/windows-client/setup-upgrade-and-drivers/wake-on-lan-feature) · [Microsoft 완전 종료 명령](https://learn.microsoft.com/en-us/troubleshoot/windows-client/setup-upgrade-and-drivers/fast-startup-causes-hibernation-shutdown-fail) · [Intel PME 설정](https://www.intel.com/content/www/us/en/support/articles/000005793/ethernet-products.html)
- **스마트플러그.** S5가 확인된 뒤 PC 전원만 차단해 G3로 들어간 다음 재인가합니다. UEFI의 `AC BACK=Always On`, PC와 독립적으로 가동되는 공유기·플러그 제어 경로, 정전 후 플러그 출력 복원 정책이 필요합니다. 실제 AC 차단·재인가 후 로그인 화면까지 도달하는지 수락 검사합니다. S3나 실행 중인 PC에서 플러그를 끄는 동작은 자동 복구에서 제외합니다. [GIGABYTE AC BACK 설정](https://download.gigabyte.com/FileList/Manual/mb_manual_x570-aorus-elite-wifi_1002_e_v1.pdf#page=29) · [Microsoft S5·G3 정의](https://learn.microsoft.com/en-us/windows/win32/power/system-power-states)

## 3. 소유권을 보존하는 7단계 복구 DAG

현재 코드는 `health → resume` 순서이며, `resume`은 재개 후보를 수집해 영수증에 담습니다. 실제 작업 재개는 별도 진입점에서 수행합니다. 기존 로더는 `phase=bridges`만 별도로 분기하며 `dependsOn`과 `order`로 DAG를 구성하지 않으므로, **기존 glob 밖의 동반 정책 파일과 진단 진입점**에 아래 일곱 단계를 둡니다. `port-engine-v2` 리스에 속한 두 파일은 읽기 전용으로 참조하고, 서비스 시작은 이미 지정된 소유자에게 넘깁니다. [현재 DAG](C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_recover.py:34) · [드롭인 단계 매핑](C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_recover.py:230) · [재개 영수증](C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_recover.py:2128)

| 단계 | 실행 조건과 통과 증거 |
|---|---|
| **1. Network / Env** | 부팅 ID·복귀 이벤트·대상 세션, NIC·DNS·필요 저장소와 환경 변수의 **존재 여부**를 확인합니다. 외부 네트워크 대기는 외부 의존 경로에만 적용합니다. `env_session_ensure.py --json`의 TCP·영수증 결과를 초기 진단에 쓰고, `--ensure`의 비동기 `RECOVERY_SPAWNED`는 시작 요청으로 기록합니다. [환경 검사와 트리거](C:/AbandonWare/demo-1/demo-1/src/scripts/env_session_ensure.py:773) |
| **2. Process / Port Ownership** | 부팅·로그온·복귀·시간 트리거는 하나의 조정 경로로 들어갑니다. 소유 예약 작업의 `IgnoreNew`에 더해, 서비스별로 세션을 넘나드는 잠금을 잡고 PID·생성 시각·실행 경로·세션·리스 세대를 다시 확인합니다. 일치하면 연결, 비어 있고 시작 중인 소유자가 없으면 시작, 외부·불명확 소유면 `HOLD`입니다. [포트 소유자 조회](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_port_lease.py:2253) · [Microsoft IgnoreNew](https://learn.microsoft.com/en-us/windows/win32/taskschd/taskschedulerschema-multipleinstancespolicy-settingstype-element) |
| **3. Core Backend** | **Always-On**은 Caddy `443`, Spring `18180`, Ollama 임베딩 `11435`입니다. `11435` 준비는 `/api/tags`와 소유 PID로 확인하고, Spring이 그 임베딩 경로를 요구할 때 해당 준비 상태를 적용합니다. `18180/chat`과 TLS를 거친 Caddy→Spring 라우트가 모두 확인돼야 코어 경로를 정상으로 판정합니다. [코어 기본 목록](C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_recover.py:290) · [Ollama 준비 조건](C:/AbandonWare/demo-1/demo-1/src/configs/post-boot.d/ollama.json:118) |
| **4. MCP / CLI / Embed / Search** | **On-Demand**는 AWX MCP `8765`, OpenClaw, Hermes, Ollama `11434/11438`, 승인된 CLI와 작업형 도우미입니다. 활성 요청이 있을 때 지정 소유자를 통해 연결하고, MCP는 초기화, OpenClaw는 WebSocket Upgrade, Hermes는 PID·명령행·상태 영수증으로 확인합니다. 검색·임베딩은 요청이 사용하는 경로만 검사합니다. Rule Breaker도 `11438`을 선언하므로 해당 포트에서 두 런처의 동시 시작을 보류하고 검증된 소유자에게만 연결합니다. [AWX MCP](C:/AbandonWare/demo-1/demo-1/src/configs/post-boot.d/awx-mcp.json:6) · [OpenClaw](C:/AbandonWare/demo-1/demo-1/src/configs/post-boot.d/openclaw.json:89) · [Hermes](C:/AbandonWare/demo-1/demo-1/src/configs/post-boot.d/hermes.json:61) · [Rule Breaker](C:/AbandonWare/demo-1/demo-1/src/configs/post-boot.d/rule-breaker.json:6) |
| **5. Codex / AGY Bridge** | 로그인 후 승인된 Codex 인계 경로와 기존 OAuth·허브 소유자의 영수증을 확인합니다. `MemHub → Wave Runner` 의존성은 기존 허브 소유자가 적용합니다. SandboxDoctor·Rulecheck는 기존 예약 작업에 귀속하고, `rulecheck-autolaunch`가 두 JSON에 등장해도 같은 작업으로 취급합니다. Antigravity는 공식 앱에서 사용자가 인계 자료를 엽니다. [허브 의존성](C:/AbandonWare/demo-1/demo-1/src/configs/post-boot.d/hubs.json:86) · [데스크톱 Rulecheck 선언](C:/AbandonWare/demo-1/demo-1/src/configs/post-boot.d/desktop-helpers.json:192) · [Rulecheck 시작 설정](C:/AbandonWare/demo-1/demo-1/src/configs/startup.d/rulecheck-autolaunch.json:6) |
| **6. Interrupted Task Resume** | 필요한 서비스의 준비 확인을 통과한 `RESUMABLE` 항목만 대상으로 합니다. 기존 run ID·소유권·파일 해시·완료 영수증을 다시 대조하고, 중복 방지 키로 원자적으로 재개 권한을 획득한 뒤 미완료 단계부터 이어갑니다. 실행 중·완료·소유권 불명 항목과 `401/403/429`는 재전송하지 않습니다. [체크포인트 소유권 검사](C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_checkpoint_resume.py:483) · [현행 재시도 금지 조건](C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_recover.py:49) |
| **7. Live Health Probe** | 같은 복구 실행에 귀속된 소유 PID, 코어 HTTP/TLS, 활성 MCP 프로토콜, 브리지·재개 영수증을 새로 확인합니다. 수락 기준은 **서비스별 활성 소유자 1개, 동시 트리거·PID 재사용 시 추가 서비스 프로세스 0개, 외부 소유 포트에서 시작 0회, 동일 체크포인트 중복 재개 0회**입니다. |

정적 설계와 소스 근거를 검증했습니다. 실기 WoL·스마트플러그, 무로그인 부팅, 동시 트리거 복구는 실행 수락 전 확인 항목입니다.

LOOP_CHECKS: 3/3