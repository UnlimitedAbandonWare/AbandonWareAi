# Self-Ask 중립 교차 검증 판정서 (`demo1-vibe-selfask-judge-auto`)

- **Task ID**: `agy-aomei-backup-stability-20261207`
- **시각**: `2026-12-07 KST`
- **질문 (Question)**: 2026년 9~10월경부터 AOMEI Backupper 6.6.0 GUI 백업 시 간헐적으로 발생하는 블루스크린(BSOD)·강제 종료의 근본 원인은 무엇이며, 기존 백업/설정/개발 기능을 해치지 않는 최소 수정 범위는 어디까지인가?

---

## 1. POSITIVE (주 가설 및 뒷받침 로컬 증거)

1. **주 가설 (고부하 구간의 Windows VSS 스냅샷 실패/중지 및 `BrVol.dll` → `BakDrvApi` 폴백 관측 직후 BugCheck `0x1E`/`0xB8` 근접 발생; 덤프 스택 미확인으로 커널 결함 모듈 단정은 보류)**:
   - AOMEI 6.6.0의 `BrVol.dll`(`CBrVol::CreateSnapshot`, RVA `0x3410`, D14 역공학 확인)은 `IsUseSysVss=1`일 때 Microsoft VSS(`CMulVss` → `volsnap.sys`)를 먼저 시도하며, 성공 시 `ambakdrv.sys`의 CoW(`IOCTL_AMBAK_OPEN`)를 전혀 활성화하지 않는다.
   - `ABCore117.txt`~`ABCore185.txt` 총 69개 로그 및 `brlog.xml`(9~11월 69건: **성공 46건, 실패 18건, 취소 5건**, D01·D02·SOL-05 확인) 전수 대조 결과:
     - `CreateMultVSSDevice` / `BakDrvApi` 폴백 표식이 없는 **60개 `ABCore` 로그**(이 중 C: 백업 완료 문구 확인 **44건**, 나머지는 취소·부분·기타 작업) 중, **현재 보존된 Windows `System` 이벤트 로그 범위(`2026-10-12 01:14:48` ~ `2026-12-07`, D08 확인)에 속한 비폴백 실행에서는 BugCheck `1001` 블루스크린과 겹친 사례가 0건**이었다(대표 성공: `2026-11-06 19:58~22:45` `ABCore177.txt`, `Disk Backup(185).adi` `628.051 GB`). 단, `2026-10-12` 이전의 Windows `System` 이벤트 로그는 크기 상한(`20 MB`)으로 회전되어 OS 이벤트 기준 부재 여부는 **미확인(로그 회전)**이다.
   - 반면 C: 사용량 급증(>1.15 TB, `%LOCALAPPDATA%\Temp` 상위 항목 47,931개) 및 시스템 부하 구간에서 Windows VSS 스냅샷이 지연·실패(`VSS 11/8193 0x80080005 CO_E_SERVER_EXEC_FAILURE`, `Volsnap 6/15/25`)하고 `Ntfs Event ID 98` 섀도 볼륨 마운트 직전(5~20초 차이: `11-17 09:54:20`, `11-18 21:04:02`)에 `VSS` 서비스 중지(`VSS Event ID 8225`) 및 `vssvc.exe` 연결 단절(`VSS 8193 0x80010108`, `12291 0x80042302`, `EventSystem 4609` 18건 — SOL-01·D07 확인; AOMEI `Comn.dll` 내 `CVSSFix`/`ControlService` 문자열이 확인되나 `8225` 종료 제어의 직접 발신 주체는 이벤트 로그만으로 확정 불가하므로 **유력 메커니즘 추론**으로 분류)이 일어났다.
   - 그 직후 AOMEI가 `BrVol.cpp(461): CreateMultVSSDevice` → `BakDrvApi.cpp(49): Open=\\.\Volume{ed23c24c-...}`로 무음 폴백하여 2012-12-25 빌드 커널 볼륨 상위 필터 `ambakdrv.sys`(`KeAcquireSpinLockRaiseToDpc` + `KeWaitForSingleObject` / 뮤텍스 조합)를 활성화한 **9개 `ABCore` 로그에서는 C: 백업 완료 문구가 0건(0/9)**이었다. 확인된 개별 귀속은 다음과 같다(미확인 항목은 강제 분류하지 않음):
     - `2026-11-07 10:56` 폴백(`ABCore178`) → `11:00:33` **BugCheck `0x0000001E (0xFFFFFFFFC0000046 STATUS_MUTANT_NOT_OWNED)`** (`System Event 1001`, RecordID `800755`)
     - `2026-11-09 23:24` 폴백(`ABCore181`, `G:\f531b8ac-*.000/.001` 744 MB CoW 조각 생성) → `23:30:08` **BugCheck `0x000000B8 (ATTEMPTED_SWITCH_FROM_DPC)`** (`System Event 1001`, RecordID `802831`)
     - `2026-11-18 21:06` 폴백(`ABCore185`, `G:\6fc2da9c-*.000` 8 MB CoW 조각 생성) → `21:08:34` **BugCheck `0x000000B8 (ATTEMPTED_SWITCH_FROM_DPC)`** (`System Event 1001`, RecordID `805929`, `MEMORY.DMP` 생성 `21:08:30`)
     - `2026-11-09 20:20` 폴백(`ABCore180`) → 32비트 WoW64 비트맵 할당 실패 `ResultCode 4105 (NULL!=Blk.Bmp)` 기록; 이후 `20:48` `Kernel-Power 41` 존재(BugCheck `1001` 없음, 직접 인과 보류).
     - 나머지 5개 폴백 로그(`ABCore154`, `ABCore179`, `ABCore182`, 내장 `D:` 대상 `ABCore183`·`ABCore184`) 역시 C: 백업 완료 문구 없이 중단·실패했다.
2. **에이전트 오케스트레이션/프로세스 정리와의 구조적 경합 위험 및 보존 기록 한계**:
   - `devin_dispatch.ps1`(동시 최대 20, CPU/RAM만 검사)와 `codex_dispatch.ps1`/`pc_codex_gate.ps1`(`$cpuPeg=101`) 모두 디스크 I/O 및 `ABCore.exe`/`AMBackup.exe` 백업 실행 여부를 전혀 감지하지 않는 구조임이 코드로 확인되었다(SOL-03·D12). 단, 11월 크래시 시각 당일의 프로세스별 CPU/I/O 텔레메트리는 7일 보존 주기로 회전되어 당시 개발 에이전트 부하의 정량적 기여도는 **구조적 경합 메커니즘(직접 로그 미보존)**으로 구분해 기록한다.
   - `stale_proc_reaper.ps1`, `zombie-watch` 설정 및 `zw_kill.ps1` 수동 종료 경로에 AOMEI/VSS 명시적 보호가 없었음이 확인되었다(D09·D18·SOL-05).

---

## 2. NEGATIVE (과잉 해석·위험한 수정에 대한 반박)

1. **덤프 심볼 단정 금지**: `C:\Windows\MEMORY.DMP` 및 `C:\ProgramData\Microsoft\Windows\WER\ReportArchive\*\Report.wer` 본문은 표준 사용자 권한에서 `Access denied`로 열람 불가하다. 커널 타임라인·PE 임포트(`KeAcquireSpinLockRaiseToDpc` + `KeWaitForSingleObject` / `KeReleaseMutex`)·CoW 파일 생성 시각이 `0xB8`/`0x1E`와 초 단위로 일치하더라도, `MEMORY.DMP` 콜스택 심볼 자체는 **미확인(관리자 권한 필요)**으로 분리 보고해야 한다.
2. **위험한 설정/드라이버 변경 금지**:
   - `UseVSS=0`("Use AOMEI Backup Service")으로 변경하면 `CMulVss`를 건너뛰고 항상 `BakDrvApi.cpp`(`ambakdrv.sys`)로 직행하므로(D14 바이너리 검증), 오히려 BSOD 경로를 100% 강제하게 된다. 절대 금지.
   - `HKLM\...\Class\{71a27cdd-...}\UpperFilters` 정리 없이 `ambakdrv.sys`를 삭제·중지하면 `INACCESSIBLE_BOOT_DEVICE (0x7B)` 부팅 불능이 발생한다. 절대 금지.
   - `C:\ProgramData\AomeiBR\CurTaskState.ini`(`StateValue=1`), `BackupRecovery.ini`, `tasks2.2.xml` 및 `G:\`의 미완성 스텁/CoW 조각(`189/190/193.adi`, `*.000/.001`)을 임의 삭제·변조하지 않고 보존한다(SOL-04·D13).

---

## 3. COUNTEREXAMPLE (반례 교차 검증)

1. **반례 1 — "외장 USB 하드(`G:`) 또는 USB 컨트롤러 불량 때문인가?" → 단독 원인 가설 기각**:
   - `ABCore183.txt`(`2026-11-11 10:48`)와 `ABCore184.txt`(`2026-11-17 09:51`)는 외장 USB `G:`가 아니라 **내장 SATA SSD `D:\Disk Backup(191)\`, `D:\Disk Backup(192)\`**를 대상으로 했으나 동일하게 VSS 실패 후 `BakDrvApi.cpp(49)`로 폴백되어 완료되지 못했다(같은 날 `13:04`, `10:03`에 `Kernel-Power 41`이 기록되었으나 `BugCheck 1001`이 없어 재부팅 직접 원인 귀속은 보류). 따라서 VSS 실패 → `BakDrvApi` 폴백 자체는 외장 USB `G:`에만 국한되지 않는다.
2. **반례 2 — "헤르메스(Hermes)나 자동 프로세스 정리기(Reaper/Zombie-Watch)가 AOMEI나 VSS를 직접 강제 종료했는가?" → 직접 살해 증거 없음(기각), 예방적 보호·유입 보류 적용**:
   - `zombie-watch`(2026-11-10 배포)는 `"autoKill": false`로 살해 이력 0건(`1,117`회 리포트 전수 확인)이고, `stale_proc_reaper.ps1`은 `candidate_names`에 AOMEI/VSS 실행 파일이 없어 직접 선택 불가능하며 보존된 아카이브에서도 10월 11일 `java.exe` 6건 외 살해 기록이 없다. `Hermes_Gateway` 작업은 `2026-11-09 19:47`에 등록되었으나 프로세스 종료 로직이 없으며, `post_boot_hermes_launch.ps1`·`post_boot_rule_breaker.ps1`은 11월 말~12월 초에 도입되어 11월 BSOD 이후다(SOL-03·D09·D10·D11). 다만 향후 오작동 방지를 위한 명시적 구조 보호(`stale_proc_reaper`, `zombie-watch`, `zw_kill.ps1`)와 디스패처 백업 창 유입 보류는 필수 예방 조치로 반영한다.
3. **반례 3 — "`VSS Event ID 8194 (0x80070005)` 또는 오늘 `12:35:20`의 `VSS Event ID 13`이 GUI 백업의 VSS를 막고 있는가?" → 단독 차단 근거 아님(단, SYSTEM VSS 건강 상태는 관리자 점검 필요)**:
   - `VSS 8194`(`CryptSvc` `NETWORK SERVICE`의 `System Writer`)는 9월 13일 이후 128회 기록되었으며 폴백 표식이 없었던 60개 `ABCore` 실행(C: 완료 문구 44건, `11-06 ABCore177` 포함) 및 `brlog.xml` 성공 46건 기간에도 반복 기록되었으므로 단독 치명 원인이 아니다(D07).
   - 보존된 Application 로그의 `VSS Event ID 13`(`Coordinator 0x80070005`) 2건(`11-16 17:53`, `12-07 12:35:20`)은 이벤트 XML `<Binary>` 디코딩 결과 모두 비관리자 셸(`DESKTOP-M5NOV6K\nninn`)의 `vssadmin.exe` 호출에 귀속되며 `ABService`/`SYSTEM` 기원 `Event ID 13`은 관측되지 않았다. 단, 현재 `SYSTEM`/관리자 컨텍스트에서의 실제 VSS writer·shadowstorage 건강 상태는 비관리자 세션에서 조회 불가하므로 **미확인(관리자 `vssadmin` 점검 필요)**으로 둔다.
4. **반례 4 — "12월 2~7일의 6회 예기치 않은 종료(`Kernel-Power 41` + `6008`)나 8~10월 GPU TDR(`0x141/0x117/0x193`)도 AOMEI 백업 실행 중 발생했는가?" → 백업 실행 증거 없음(원인 미확인으로 분리)**:
   - 8~10월 `LiveKernelEvent 0x141/0x117/0x193`은 재부팅 없는 GPU TDR이며 11월 BSOD 시각과 겹치지 않는다(D15).
   - 12월 2~7일 6회 강제 재부팅(`BugcheckCode=0`) 구간에는 `ABCore`/`SRV001` 백업 실행 로그와 `BugCheck 1001`이 모두 **관측되지 않았다(0건)**(`12-05` `Backupper104.txt`는 `09:47` 재부팅 후 `09:58`에 GUI만 열림 — SOL-02·D03·D16). 단, 부팅 시 상주하는 커널 드라이버(`ambakdrv.sys` 포함)나 전원/하드웨어 등 실제 리셋 원인은 무덤프(`BugcheckCode=0`) 상태이므로 단정 배제하지 않고 **미확인 사항**으로 분리한다.

---

## 4. NEUTRAL JUDGE (최종 중립 판정)

- **판정**: **`AUTO: minimal-reversible-backup-stabilization`** (제품 Java/Spring 소스 변경 0, OS 레지스트리/드라이버 변경 0, 기존 백업·설정 삭제 0)
- **적용할 최소 가역 수정 3가지**:
  1. **Reaper / Zombie-Watch 명시적 AOMEI·VSS 구조적 보호 추가**:
     - `configs/stale-proc-reaper.yaml` (`protected_match_patterns`), `scripts/stale_proc_reaper.ps1` (`Get-ProtectedSet` 구조적/활동 보호에 AOMEI·VSS 추가), `C:\Users\nninn\grokbot-tools\zombie-watch\config.json` (`protectNames` 추가, `autoKill: false` 유지).
  2. **Devin / Codex(SOL) 디스패처 백업 창 신규 고부하 유입 자동 보류 가드 (`backup_window_active`)**:
     - 공용 게이트 라이브러리 `C:\Users\nninn\grokbot-tools\uaw-gate\uaw_gate_lib.ps1`에 `Get-UawBackupWindowStatus` / `Wait-UawCpuHeadroom` 연동을 추가하고, `devin_dispatch.ps1`(`Get-FreeLaunchGate` 및 시작 경계), `pc_codex_gate.ps1`(양쪽 경로), `codex_dispatch.ps1`에서 실제 백업 엔진(`ABCore.exe`, `AMBackup.exe`) 실행 중이거나 사용자 백업 창 표시 파일(`%LOCALAPPDATA%\AbandonWare\backup-window.json`)이 활성일 때만 **신규 시작을 대기(`queued=true, reason='backup_window_active'`)**시키고 백업 종료 후 자동 재개한다. (유휴 `Backupper.exe` GUI나 상시 `ABService.exe`만 떠 있을 때는 절대 차단하지 않으며, 이미 실행 중인 패치 에이전트는 강제 종료하지 않음.)
  3. **무부하 백업 준비·모니터링 및 `.adi` `BRCrc32` 무결성 검증 도구 제공 (`scripts/aomei_backup_guard.ps1`)**:
     - 백업 전후 백업 창 표시(`enter`/`exit`/`status`), `BakDrvApi.cpp` 폴백 실시간 감시, 그리고 600 GB 전체 읽기 부하 없이 AOMEI 고유 `Encrypt.dll!BRCrc32`로 `.adi` 헤더(`BIFH` 1,628 B)·테일(`BIFT` 1,652 B)·GUID 쌍 일치 여부를 0.2초 만에 검증하는 비관리자 안전 도구를 제공하고 단위/통합 테스트로 검증한다.
