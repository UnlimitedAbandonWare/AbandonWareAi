# AOMEI Backupper 6.6.0 GUI 백업 블루스크린(BSOD) 원인 분석 및 안정화 종합 보고서

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

- **캠페인 ID**: `agy-aomei-backup-stability-20261207`
- **배치 인력**: **SOL 6.2 (`gpt-6.2-sol`) 5개** (`SOL-01`~`SOL-05`) + **Devin (`swe-2-1-max` Free) 20개** (`D01`~`D20`)
- **조사 기간**: `2026-09-01` ~ `2026-12-07 KST` (보존된 AOMEI 로그 전체 `2026-08-18`~`2026-12-07` 포함)

---

## 1. 확인된 원인 (Root Cause)

1. **확인된 직전 이벤트 시퀀스 및 유력 원인 메커니즘 (Windows VSS 스냅샷 실패/중지 → `BrVol.dll`의 `BakDrvApi` 폴백 관측 직후 수 분 내 BugCheck `0x1E`/`0xB8` 발생; 덤프 콜스택 미확인으로 커널 결함 모듈 단정은 보류)**:
   - AOMEI Backupper `6.6.0`의 `BrVol.dll`(`CBrVol::CreateSnapshot`, RVA `0x3410`, D14 바이너리 분석)은 `IsUseSysVss=1` 설정 시 Microsoft VSS(`CMulVss` → `volsnap.sys`)를 우선 호출하며, 성공 시 자체 커널 드라이버(`ambakdrv.sys`)의 Copy-on-Write(CoW) 경로를 전혀 열지 않습니다.
   - 실제로 보존된 `ABCore117.txt`~`ABCore185.txt` 총 **69개 로그**(및 `brlog.xml` 9~11월 69건: 성공 46, 실패 18, 취소 5) 전수 대조 결과, `CreateMultVSSDevice` / `BakDrvApi` 폴백이 없었던 **60개 로그**(C: 백업 완료 문구 44건 포함, 예: `2026-11-06` `ABCore177.txt` → `Disk Backup(185).adi` `628.051 GB`) 중 **보존된 Windows `System` 이벤트 로그 기간(`2026-10-12 01:14` ~ `2026-12-07`, D08 확인) 내 실행에서는 BugCheck `1001` 블루스크린이 0건**이었습니다(`10-12` 이전 `System` 로그는 20 MB 크기 제한으로 회전되어 OS 이벤트 기준 미확인).
   - 반면 `C:` 사용량 증가(약 `1.15 TB` 사용, `%LOCALAPPDATA%\Temp` 상위 항목 `47,931`개) 및 동시 작업 부하 구간에서 Windows VSS `DoSnapshotSet` 지연·실패(`VSS 11/8193 0x80080005 CO_E_SERVER_EXEC_FAILURE: CPU 고부하`, `Volsnap 6/15/25`)와 함께 `Ntfs Event ID 98` 섀도 볼륨 마운트 완료 **5~20초 직전**(`11-17 09:54:20`, `11-18 21:04:02`)에 `VSS` 서비스 중지(`VSS Event ID 8225`) 및 `vssvc.exe` 연결 단절(`VSS 8193 0x80010108`, `12291 0x80042302`, `EventSystem 4609` 18건 — SOL-01, D07 확인; AOMEI `Comn.dll`의 `CVSSFix`/`ControlService` 문자열과 시각이 맞물리나 `8225` 직접 발신 주체는 이벤트 로그만으로 단정할 수 없어 유력 메커니즘 추론으로 구분)이 발생했습니다.
   - 재시도마저 실패하면 AOMEI는 사용자 경고 없이 `BrVol.cpp(461): CreateMultVSSDevice` → `BakDrvApi.cpp(49): Open=\\.\Volume{ed23c24c-...}`로 폴백해 `HKLM\...\Class\{71a27cdd-...}\UpperFilters = ambakdrv,volsnap`에 등록된 **`2012-12-25` 빌드(Windows 8.0 시절) 커널 드라이버 `C:\Windows\System32\ambakdrv.sys`**(`KeAcquireSpinLockRaiseToDpc`, `KeWaitForSingleObject`, `KeReleaseMutex` 임포트 — D04)의 CoW 추적을 활성화하고 대상 디스크 루트에 `<UUID>.000/.001`(`RCRD` 매직) 스필 파일을 기록했습니다.
   - 이 `BakDrvApi.cpp(49)` 폴백이 발생한 **9개 `ABCore` 실행에서는 C: 백업 완료 문구가 0건(0/9)**이었고, 그중 3건은 폴백 관측 수 분 내 `System Event ID 1001` 블루스크린과 시간상 근접해 기록되었습니다(`MEMORY.DMP`·`Report.wer` 열람 제한으로 폴백 드라이버의 직접 결함 여부는 유력 메커니즘 추론이며 확정 범위는 시간상 근접 시퀀스까지임):
     - `2026-11-07 10:56` 폴백(`ABCore178`) → `11:00:33` **BugCheck `0x0000001E` (`0xFFFFFFFFC0000046 STATUS_MUTANT_NOT_OWNED`)**
     - `2026-11-09 23:24` 폴백(`ABCore181`, `G:\f531b8ac-*.000/.001` `744 MB` 생성) → `23:30:08` **BugCheck `0x000000B8` (`ATTEMPTED_SWITCH_FROM_DPC`)**
     - `2026-11-18 21:06` 폴백(`ABCore185`, `G:\6fc2da9c-*.000` `8 MB` 생성) → `21:08:34` **BugCheck `0x000000B8` (`ATTEMPTED_SWITCH_FROM_DPC`, `MEMORY.DMP` 생성)**
     - `2026-11-09 20:20` 폴백(`ABCore180`) → 32비트 WoW64 비트맵 할당 실패 `ResultCode 4105 (NULL!=Blk.Bmp)` 기록(이후 `20:48` `Kernel-Power 41` 존재, `BugCheck 1001` 없음)
     - 나머지 5개 폴백 로그(`ABCore154`, `ABCore179`, `ABCore182`, 내장 `D:` 대상 `ABCore183`·`ABCore184`) 역시 C: 백업 완료 문구 없이 중단·실패했습니다.
2. **Self-Ask 반례 검증 결과 (헤르메스·프로세스 정리기·외장 USB 관련성)**:
   - **외장 USB(`G:`) 단독 불량 아님**: `11-11`(`ABCore183`)·`11-17`(`ABCore184`)에는 외장 USB `G:`가 아니라 **내장 SATA SSD `D:`**를 대상으로 했으나 동일하게 `BakDrvApi.cpp(49)` 폴백 후 완료되지 못했습니다(같은 날 `13:04`, `10:03`에 `Kernel-Power 41` 존재, `BugCheck 1001`은 없어 재부팅 직접 인과는 보류 — D02, SOL-02).
   - **헤르메스·Reaper 직접 살해 증거 없음**: `PC Janitor`(`10-13`), `Hermes_Gateway`(`11-09 19:47`), `zombie-watch`(`11-10`) 도입 시기가 장애 시기와 실제로 겹쳤으나, `zombie-watch`는 `"autoKill": false`(살해 0건 / 1,117회 리포트), `stale_proc_reaper.ps1`은 `candidate_names`에 AOMEI/VSS가 없어 직접 종료가 불가능합니다(D09, D10, D11).
   - **디스패처 고부하 경합 구조 확인**: 반면 `devin_dispatch.ps1`(CPU/RAM만 검사)와 `codex_dispatch.ps1`/`pc_codex_gate.ps1`(`$cpuPeg=101`)은 디스크 I/O 및 AOMEI 백업 실행 여부를 전혀 감지하지 않아, 소스 패치 중 백업 실행 시 신규 고부하 에이전트/빌드가 계속 유입되어 VSS 지연 위험을 키우는 구조였습니다(D12, SOL-03).
   - **주의 (절대 금지 사항)**: AOMEI 설정에서 `UseVSS=0`("Use AOMEI Backup Service")으로 바꾸면 매번 `ambakdrv.sys`로 직행해 크래시 위험이 극대화되므로 **반드시 Microsoft VSS(`UseVSS=1`)를 유지**해야 합니다(D14, SOL-04).

---

## 2. 적용한 최소 수정 사항 (가역·비침습, 제품 Java 소스 수정 0)

모든 수정 전 원본 백업과 SHA-256 해시를 `var/aomei-backup-stability-20261207/backups/preimage_manifest.json` 및 `postimage_manifest.json`에 보존했습니다.

1. **자동 프로세스 정리기(Reaper / Zombie-Watch)의 AOMEI·VSS 명시적 구조 보호**:
   - `configs/stale-proc-reaper.yaml`, `scripts/stale_proc_reaper.ps1`: `Backupper`, `ABCore`, `ABCorehlp`, `AMBackup`, `ABService`, `vsscom`, `VSSVC` 본체·자손·조상을 프로세스 순서와 무관하게(`$backupVss`) 일반 후보·tick·tracked helper(`structural`)·tracked test-server(`trackedActivity`) 전 경로에서 구조적으로 보호하도록 보강했습니다.
   - `C:\Users\nninn\grokbot-tools\zombie-watch\config.json`, `zw_kill.ps1`: `protectNames`/`protectCmdRegex`에 AOMEI·VSS를 추가하고(`autoKill: false` 유지), 수동 종료 스크립트(`zw_kill.ps1`)가 빈 보호 맵(`-Protected @{}`)으로 호출되더라도 AOMEI/VSS 하위 트리가 포함되면 전체 종료를 거부하도록 보강했습니다.
2. **소스 패치 병행 시 백업 창(`backup_window_active`) 신규 고부하 유입 자동 보류·즉시 재개**:
   - `C:\Users\nninn\grokbot-tools\uaw-gate\uaw_gate_lib.ps1`, `devin_dispatch.ps1`, `devin_sub.py`, `codex_dispatch.ps1`, 양쪽 `pc_codex_gate.ps1`, 공용 런처 `launcher_context.py`, `scripts/run_verified_command.py`:
     - 실제 백업 엔진(`ABCore.exe`, `AMBackup.exe`)이 실행 중이거나 백업 창 마커(`%LOCALAPPDATA%\AbandonWare\backup-window.json`)가 활성일 때만 **신규 고부하 Devin/Codex 프로세스 생성을 입장 경계 및 실제 Popen/Job 생성 직전 경계에서 일시 대기(`reason='backup_window_active'`, `queued=true`, `nextEligibleAtUtc=+5s`, 지수 백오프 없음)**시킵니다.
     - 이미 실행 중인 소스 패치 에이전트는 강제 종료하지 않고 안전하게 작업을 마치며, 가벼운 대화형 편집이나 단순 AOMEI GUI 창(`Backupper.exe`)·상시 서비스(`ABService.exe`)만 켜진 상태에서는 개발 작업을 전혀 막지 않습니다. 백업이 끝나면 **5초 이내 자동 재개**됩니다.
3. **안전 백업 가드 및 무부하 `.adi` 무결성 검증 도구 (`scripts/aomei_backup_guard.ps1`)**:
   - GUI에서 백업 버튼을 누르기 전 신규 유입을 미리 잠그는 `-Action enter`(완료 후 `-Action exit`, 안전 경로·스키마 및 현재 사용자 `ownerUser` 일치 검증 포함 — 타 사용자 마커나 `.adi` 등 비마커 파일 덮어쓰기/삭제 원천 차단), 상태 점검 `-Action status`, 그리고 600 GB 전체 디스크 읽기 부하 없이 32비트 WoW64 PowerShell로 AOMEI 고유 `Encrypt.dll!BRCrc32`를 호출해 `.adi` 헤더(`BIFH` 1,628 B)·테일(`BIFT` 1,652 B)·GUID 쌍 일치 여부를 0.2초 만에 검증하는 `-Action verify-adi`를 추가했습니다.

---

## 3. 검증 결과

1. **자동화 회귀·통합 검증 (총 124개 항목 PASS, 실패 0)**:
   - `scripts/test_stale_proc_reaper.ps1 -UnitOnly`: **`83/83 PASS`** (조상 패턴 순서 역전 케이스 포함 AOMEI/VSS 보호 검증)
   - `scripts/test_stale_proc_reaper.ps1 -IdentityOnly`: **`5/5 PASS`**
   - `scripts/test_aomei_backup_guard.ps1`: **`36/36 PASS`** (구문 검사 11종, 유휴/GUI 단독 허용, `ABCore` 활성 시 보류 및 5초 `nextEligibleAtUtc`, 실제 `devin_dispatch`/`codex_dispatch` 보류, 공용 `launcher_context.py` 보류 시 예약 소모 없이 동일 `--task` 재실행 성공 검증, `run_verified_command.py` 백업 중 자식 생성 0회 후 마커 해제 시 정확히 1회 실행 검증, 타 사용자 `ownerUser`·비정상 `.adi` 경로 거부, `zw_kill` 보호, 실제 `G:\` `.adi` 검증)
   - `python -B scripts/doc_tier_check.py`: **`ERROR=0 WARN=0`**
2. **기존 백업 이미지 및 설정 보존·무결성 검증 (`var/aomei-backup-stability-20261207/adi_brcrc32_receipt.json`)**:
   - **정상 완료 백업 3개 무결성 PASS (`VALID_BRCRC32_HEAD_TAIL`)**:
     - `G:\Disk Backup(182)\Disk Backup(182).adi` (`505.551 GB`, `headCrc=0x17074290`, `tailCrc=0x04a18bcc`, GUID 쌍 일치)
     - `G:\Disk Backup(184)\Disk Backup(184).adi` (`620.136 GB`, `headCrc=0xb420a167`, `tailCrc=0xe8f45dd7`, GUID 쌍 일치)
     - `G:\Disk Backup(185)\Disk Backup(185).adi` (`628.051 GB`, `headCrc=0xcd1286cf`, `tailCrc=0xc12146ca`, GUID 쌍 일치)
   - **과거 중단된 불완전 스텁 3개 및 CoW 조각 식별·원형 보존**: `Disk Backup(189/190/193).adi`(`16~25 MB`, 테일 미기록) 및 `G:\*.000/.001`, `G:\AbandonWare-CoreSource-Backups\*.zip` 25개(`PK\x03\x04` 확인), `C:\ProgramData\AomeiBR\tasks2.2.xml`(SHA-256 `708897bb77d5...`) 모두 손상·삭제 없이 보존했습니다.

---

## 4. 평소 소스 패치 중 안전하게 AOMEI GUI 백업하는 방법

1. **(권장) 백업 버튼 클릭 직전**: 터미널에서 아래 한 줄을 실행하면 이미 돌고 있는 패치는 유지한 채 신규 무거운 에이전트 시작만 즉시 대기 상태로 전환됩니다(생략하더라도 백업 시작 후 `ABCore.exe`가 뜨면 자동 감지하여 신규 유입을 보류하지만, 클릭 직전 선제 실행이 가장 안전합니다):
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File C:\AbandonWare\demo-1\demo-1\src\scripts\aomei_backup_guard.ps1 -Action enter
   ```
2. **AOMEI GUI 실행 및 확인**:
   - 기존 작업의 **Backup Options → Backup Service**가 **`Use Microsoft VSS`**로 되어 있는지, 그리고 저장 경로가 정상(`C:\ProgramData\AomeiBR\BackupRecovery.ini`에 깨진 문자열 `G:isk Backup(188)FLBackupType=0`이 남아 있으므로 새 백업 또는 기존 정상 경로 확인)인지 확인한 뒤 백업 버튼을 누릅니다.
3. **백업 완료 후 무부하 무결성 확인 및 큐 재개**:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File C:\AbandonWare\demo-1\demo-1\src\scripts\aomei_backup_guard.ps1 -Action verify-adi -AdiPath "G:\Disk Backup(<번호>)\Disk Backup(<번호>).adi"
   powershell -NoProfile -ExecutionPolicy Bypass -File C:\AbandonWare\demo-1\demo-1\src\scripts\aomei_backup_guard.ps1 -Action exit
   ```

---

## 5. 미확인 사항 및 한계 (정직한 경계 보고)

1. **`MEMORY.DMP` 및 `WER Report.wer` 내부 콜스택 심볼 미확인**: `C:\Windows\MEMORY.DMP`(`16.39 GB`)와 `C:\ProgramData\Microsoft\Windows\WER\ReportArchive\*\Report.wer` 본문은 표준 사용자 세션에서 관리자 ACL(`Access denied`)로 열람이 제한되며, 권한 우회 금지 원칙에 따라 열지 않았습니다. 따라서 `ambakdrv.sys`가 크래시 직전 활성화된 사실과 타임라인·임포트 정황은 확정되었으나, 덤프 내 정확한 결함 명령어 주소는 관리자 WinDbg 확인 전까지 미확정입니다.
2. **실제 관리자 UAC AOMEI GUI 실백업 및 628 GB 전체 블록 스캔 미실행**: `Backupper.exe`/`AMBackup.exe`는 `requireAdministrator` 매니페스트를 가지며, 저장장치 과부하 및 BSOD 무리한 재현 금지 지시에 따라 본 세션에서 수백 GB 실백업이나 전체 데이터 블록을 읽는 GUI `Tools → Check Image`는 실행하지 않았습니다(헤더·테일 `BRCrc32` 및 GUID 쌍 무결성까지 검증 완료). 또한 관리자 전용 `vssadmin list writers / shadowstorage` 상태는 추후 관리자 PowerShell에서 1회 점검을 권장합니다.
3. **12월 2~7일 6회 무덤프 예기치 않은 재부팅(`Kernel-Power 41` + `6008`, `BugcheckCode=0`) 및 `10-12` 이전 OS 이벤트 로그**: 12월 2~7일 6회 리셋 구간에는 `ABCore`/`SRV001` 백업 실행 로그와 `BugCheck 1001`이 모두 관측되지 않았으나(0건), 부팅 상주 커널 드라이버(`ambakdrv.sys` 포함)·전원·하드웨어 등 실제 리셋 원인은 덤프 부재로 확정 배제할 수 없어 미확인 사항으로 둡니다. 또한 Windows `System` 이벤트 로그는 `2026-10-12 01:14`부터 보존되어 있어 그 이전 구간의 OS 이벤트는 확인 불가합니다.
4. **11월 장애 당일 프로세스별 실시간 부하 수치**: `var/stale-proc-reaper` 등 일별 프로세스 로그는 7일 보존 주기로 회전되어 11월 7·9·18일 크래시 초 단위의 개별 에이전트 CPU/I/O 점유율은 보존되지 않았습니다.
