# SOL-04 (sol-04-stabilization-design)

- **Model Requested**: `gpt-6.2-sol`
- **Model Observed**: `gpt-6.2-sol`
- **Thread ID**: `01a24ea1-8727-7100-9184-b388474ed3f9`
- **Session Dir**: `C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261207-130105-exec-resume-51qb6b7e`
- **OK**: `True` (`elapsedSec=134.85`)

---

# SOL-04 · AOMEI Backupper 6.6.0 GUI 백업 안정화 설계

`agy-aomei-backup-stability-20261207` · 2026-12-07 KST · 읽기 전용 분석

**Microsoft VSS를 유지하고, 기존 GUI에서 Backup을 누르기 전에 신규 고부하 개발 작업을 대기시키는 방식이 최소 변경안입니다.** 이미 실행 중인 에이전트는 현재 패치를 안전한 지점까지 마치고, 백업 중에는 가벼운 편집과 검토를 계속할 수 있습니다. AOMEI와 VSS 프로세스는 reaper의 명시적 보호 대상으로 지정합니다.

**현재 GUI 백업 실행 판정은 `HOLD`입니다.** 오늘 `12:35:20`에 VSS Coordinator가 `0x80070005`로 실패했고, 이 세션에서는 권한 제한으로 writer, provider, shadow storage 상태를 확인할 수 없었습니다. 부하 완화는 I/O 경합 위험을 낮추지만, Coordinator 접근 거부를 해결하거나 BSOD 방지를 보장하지는 않습니다.

## 1. 확정 사실

### AOMEI 상태와 백업 자산

| 대상 | 직접 확인한 상태 | 처리 판단 |
|---|---|---|
| `C:\ProgramData\AomeiBR\` 및 아래 상태 파일 4개 | 디렉터리의 `Users` ACE에는 읽기·실행과 일부 생성 권한이 있습니다. 기존 파일 4개는 모두 `BUILTIN\Administrators` 소유이며, 상속 ACL은 `SYSTEM`·`Administrators`에 `F`, `Users`에 `RX`를 부여합니다. | 일반 사용자 작업은 조회와 제품 GUI를 통한 확인으로 제한합니다. |
| `C:\ProgramData\AomeiBR\CurTaskState.ini:2` | `StateValue=1`, 마지막 수정 `2026-11-18 21:05:20`. 조사 시 `ABCore`와 `AMBackup`은 프로세스 조회에 나타나지 않았습니다. | 오래된 실행 상태의 후보입니다. `1`의 내부 의미와 지원되는 초기화 방법은 미확인입니다. |
| `C:\ProgramData\AomeiBR\BackupRecovery.ini:38–39` | `UseVSS=1`. `SaveImagePath="G:isk Backup(188)FLBackupType=0"`이며 마지막 수정은 `2026-12-05 09:58:07`입니다. `G:\` 절대 경로 형식이 깨져 있습니다. | GUI에서 실제 작업의 목적지를 확인합니다. |
| `C:\ProgramData\AomeiBR\CompleteSettings.ini:2` | `CheckIntegrity=0`, 마지막 수정 `2026-11-18 21:01:18`. | 전역 설정은 유지하고 검증 대상 복원 지점을 GUI의 `Check Image`로 직접 확인합니다. |
| `C:\ProgramData\AomeiBR\tasks2.2.xml` 및 `.bak` | 두 파일 모두 XML 파싱 성공, 각각 `515,756`바이트, SHA-256 앞 12자리 `708897BB77D5`. XML `:9546`에 `Disk Backup(188)`, `:9553`에 `G:\Disk Backup(188)\`가 있으며 조사 시 해당 디렉터리는 없었습니다. | 작업 카탈로그와 `.bak`을 보존합니다. 정상 XML과 깨진 INI의 차이는 확인했지만, 6.6.0이 Backup 클릭 시 어느 값을 우선하는지는 미확인입니다. |

G:의 세 파일은 `Hidden, System, Archive`이고 ACL에서 `Authenticated Users`에 `Modify`가 표시됩니다. 변경 권한과 삭제 안전성은 별개입니다. 백업 카탈로그와의 참조 관계, 열린 핸들, 공급업체의 정리 조건이 확인되기 전까지 세 파일을 원위치에 보존합니다. 조사 당시 G: 여유 공간은 약 **2.12 TB**였습니다. 기존 `G:\Disk Backup(185)\Disk Backup(185).adi`는 **674,364,118,184바이트**로 확인했습니다.

| 경로 | 크기 | 마지막 수정 KST |
|---|---:|---|
| `G:\6fc2da9c-ae38-4e09-a9ab-7f31088cadb7.000` | 8,388,608 B | 11-18 `21:07:07` |
| `G:\f531b8ac-426b-4969-a807-81530ab6d4e8.000` | 419,430,400 B | 11-09 `23:24:35` |
| `G:\f531b8ac-426b-4969-a807-81530ab6d4e8.001` | 360,710,144 B | 11-09 `23:24:39` |

### VSS와 AOMEI 자체 경로

- **11월 6일 성공 사례.** `C:\Program Files (x86)\AOMEI\AOMEI Backupper\6.6.0\log\ABCore177.txt:84`에 `IsUseSysVss=1`, `:328`에 C: 백업 성공이 기록돼 있습니다. 해당 로그에서 `BakDrvApi` 진입 표시는 발견되지 않았습니다.
- **11월 9일과 18일 실패 사례.** `ABCore181.txt:327–328`에서 `CreateMultVSSDevice`와 `BakDrvApi::Open`이 `23:24:16`과 `23:24:22`에 기록됐습니다. 직후 G: 조각이 생성됐고, WER `1001`에 `0x000000B8`이 `23:30:08`에 기록됐습니다. 11월 18일에는 `ABCore185.txt:83`의 `IsUseSysVss=1` 이후 VSS `8194/0x80070005`, `8193/0x80010108`, `12291/0x80042302`가 발생했습니다. `:325–326`에서 `21:06:40`과 `21:06:54`에 같은 자체 경로가 관측됐고, G: 조각은 `21:07:07`, WER `1001/0x000000B8`은 `21:08:34`에 기록됐습니다.
- **현재 드라이버와 서비스.** `ambakdrv`와 `volsnap`은 모두 `RUNNING`입니다. Volume 클래스 `UpperFilters`는 `ambakdrv,volsnap`이고, `ambakdrv`는 `BOOT_START`입니다. `C:\Windows\System32\ambakdrv.sys`의 마지막 수정 시각은 `2019-05-14 11:28:20`입니다. `Backupper Service`, `EventSystem`, `RpcSs`는 실행 중이었고, `VSS`와 `swprv`는 `Manual/Stopped`였습니다. 이 서비스 스냅샷만으로 writer 건강 상태를 판정할 수 없습니다.
- **부하와 권한의 근거가 따로 있습니다.** 11월 23일 `Volsnap 25`는 C: 섀도 복사본 저장소가 제때 확장되지 않았다고 기록했습니다. 11월 18일 `21:00–21:15`에는 `Volsnap` 이벤트가 조회되지 않았습니다. 12월 7일 VSS `13`은 Coordinator COM 시작의 접근 거부를 기록했습니다. 따라서 I/O 경합 완화와 COM 접근 실패 진단이 각각 필요합니다. [Microsoft VSS 구조와 시스템 공급자](https://learn.microsoft.com/windows-server/storage/file-server/volume-shadow-copy-service)

**추론과 한계.** AOMEI 문서는 Disk/System/Partition 백업에서 Microsoft VSS를 끄면 자체 기술을 사용하고, VSS 실패 시 자체 서비스로 전환할 수 있다고 설명합니다. 이 PC의 동일한 Disk Backup에서 `UseVSS=0`은 Microsoft 경로를 건너뛰어 과거 크래시 직전 관측된 `BakDrvApi` 경로에 직접 노출될 가능성이 높습니다. 조사한 최근 로그에는 `IsUseSysVss=0` 대조 실행이 없었습니다. 모든 백업 유형이 매번 동일한 드라이버 함수를 호출한다는 주장, `ambakdrv.sys`가 두 크래시의 정확한 결함 모듈이라는 주장, 개발 부하가 VSS 접근 거부의 원인이라는 주장은 미확인입니다. VSS가 성공해도 볼륨 필터에 로드된 `ambakdrv.sys`는 남아 있습니다. [AOMEI Backup Service 옵션](https://www.aomeitech.com/ab/help/backup-options.html) · [AOMEI 오류 4182와 fallback](https://www.aomeitech.com/ab/help/error-code.html)

## 2. 최소 구현안

### ① AOMEI 상태 정리 · 일반 사용자 범위

- 기존 작업의 GUI에서 **Microsoft VSS, 소스, 목적지, 보존 정책**을 확인합니다. 기존 이미지 체인에 연결된 작업은 경로를 보존합니다. 목적지가 깨진 INI 또는 존재하지 않는 `G:\Disk Backup(188)\`로 표시되면 그 작업의 실행을 보류합니다. 검증용 백업이 필요하면 GUI에서 **새 로컬 폴더를 지정한 별도의 일회성 Disk/Partition 작업**을 사용하고, 기존 이미지에 대한 덮어쓰기와 보존 정리가 없는지 확인합니다.
- `CurTaskState.ini`를 근거로 개발 dispatcher를 멈추거나 재개하지 않습니다. `StateValue=0` 덮어쓰기, INI 삭제·이름 변경, XML 재생성, ACL 변경 없이 진행합니다. GUI가 실제로 오래된 상태 때문에 막히면 그 증상과 제품이 지원하는 정리 방법을 확인한 뒤 별도 작업으로 처리합니다.
- **롤백**은 검증용 작업을 기존 작업과 독립시킨 데서 시작합니다. 운영 작업의 목적지를 GUI에서 수정해야 하는 경우에는 먼저 기존 값을 기록하고, 문제 시 같은 GUI에서 그 값으로 돌립니다. 새 ADI가 생기면 원본 체인과 함께 보존합니다. [AOMEI 구성 가져오기·내보내기](https://www.aomeitech.com/ab/help/import.html)

### ② Reaper · AOMEI/VSS 프로세스와 자식 보호

- `configs\stale-proc-reaper.yaml:72`에 **실행 파일 이름을 정확히 비교하는 보호 목록**을 추가합니다. 1차 목록은 `Backupper.exe`, `ABCore.exe`, `AMBackup.exe`, `ABService.exe`, `VSSVC.exe`입니다. `swprv`는 서비스 이름이며 `dllhost.exe` 전체를 보호하면 다른 COM 작업까지 포함됩니다. 실제 `swprv` 서비스 PID를 신뢰할 수 있게 조회한 경우에만 해당 PID와 생성 시각을 보호 근거로 사용합니다.
- `scripts\stale_proc_reaper.ps1:207`의 `Get-ProtectedSet`에서 해당 프로세스와 확인 가능한 자식을 **구조적 보호**로 등록합니다. 현재 `:221–235`의 일반 이름/명령줄 매칭은 구조적 보호에서 제외됩니다. `:740–745`의 tracked helper는 구조적 보호를 보고, tracked test-server는 별도의 `trackedActivity` 조건을 봅니다. 따라서 양쪽에 앞서 적용되는 보호 판정을 두어야 합니다. 기존 후보 목록에 AOMEI 실행 파일은 없으므로, 이 변경은 일반 후보 선택과 tracked·자식 경로를 함께 막는 예방 조치입니다. 실제 reaper가 AOMEI를 종료했다는 증거는 확보하지 못했습니다. 예약 작업의 실제 등록 상태도 미확인입니다.
- **검증과 롤백.** `scripts\test_stale_proc_reaper.ps1:250`과 `:309`의 합성 스냅샷 패턴을 재사용합니다. AOMEI PID, 명령줄이 비공개인 `VSSVC` PID, 그 자식이 모두 보호되고 무관한 stale helper의 기존 판정은 유지돼야 합니다. 후보 적용, tick, tracked helper, tracked test-server 경로 각각에서 보호 대상 종료 호출이 0회인지 확인합니다. 롤백은 YAML과 스크립트의 해당 변경만 사전 이미지로 복원합니다. [보호 설정](<C:/AbandonWare/demo-1/demo-1/src/configs/stale-proc-reaper.yaml:72>) · [보호 집합](<C:/AbandonWare/demo-1/demo-1/src/scripts/stale_proc_reaper.ps1:207>) · [Tracked 판정](<C:/AbandonWare/demo-1/demo-1/src/scripts/stale_proc_reaper.ps1:740>)

### ③ Devin/Codex · Backup 클릭 전 대기, 종료 후 자동 재개

**신규 고부하 시작만 일시 보류합니다.** 기존 run ID, 큐 순서, lease를 보존하고 실행 중인 프로세스를 강제 종료하거나 suspend하지 않습니다. 이미 동작 중인 빌드·테스트·대량 쓰기는 정상 완료시킵니다. 가벼운 소스 편집과 리뷰는 계속할 수 있습니다.

- **클릭 전 경쟁 구간.** 기존 launcher들이 읽는 사용자 전용 표시 파일 한 개를 제안합니다. 경로는 `C:\Users\nninn\AppData\Local\AbandonWare\backup-window.json`입니다. 사용자가 GUI 버튼을 누르기 전에 표시를 설정하고, 양쪽 admission에서 대기가 확인된 뒤 이미 실행 중인 고부하 작업이 가라앉았을 때 클릭합니다. GUI나 상시 실행 중인 `Backupper Service`의 존재만으로는 대기시키지 않습니다.
- **자동 감지와 해제.** 실제 작업 수명과 일치하는 것으로 검증된 `ABCore.exe`·`AMBackup.exe`의 프로세스 증거가 있으면 표시가 없어도 신규 고부하 시작을 보류합니다. 관리자 프로세스 경로를 조회할 수 없으면 `idle`로 단정하지 않습니다. 해당 실행 파일이 GUI 유휴 중에도 상주하는 것으로 확인되면 프로세스 이름만으로 상태를 판정하지 않고, 명시적 표시와 신뢰할 수 있는 작업 시작·종료 증거를 사용합니다. GUI 성공 또는 취소 완료와 엔진 유휴를 확인한 뒤 표시를 해제합니다. **30초 간격 두 번 유휴**는 첫 검증용 기본값입니다. 시간 만료만으로 진행 중인 백업의 대기를 해제하지 않습니다.
- **큐 계약.** 새 사유 `backup_window_active`는 정상 대기이며 `queued=true`, `providerAttempts=0`입니다. 예약 후 백업이 감지됐으면 해당 generation의 미실행 영수증으로 자기 예약만 정리하고 같은 항목을 대기 상태로 돌립니다. 백업 종료 후에는 기존 pacing을 통해 재개합니다. 기존 모델·과금·CPU·RAM 제한은 그대로 적용합니다.

| 적용 위치 | 필요한 확인 |
|---|---|
| `C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1` | `Invoke-One :3001`의 초기 검사 `:3080`과 예약 전 재검사 `:3315`에서 대기 판정을 연결합니다. 공유 경로 `:3406–3412`, 자식 runner `:3652`, 부모 `Start-Process :3892`의 경합도 검증합니다. 기존 cooldown 영수증은 백업 대기와 구분합니다. |
| `C:\Users\nninn\grokbot-tools\codex-dispatch\codex_dispatch.ps1` | 초기 admission `:139–165`, 공유 adapter `:552`, 자식 실행 `:725`, `:745`, `:747`을 확인합니다. `pc_codex_gate.ps1:29`만 바꾸면 초기 검사 이후와 자식 실행 사이의 구간이 남습니다. 백업 대기는 `pc_codex_cap`과 별도 사유로 반환합니다. |
| 공용 native 경로 | `C:\Users\nninn\grokbot-tools\memsync\launcher_context.py:989–992`와 `C:\AbandonWare\demo-1\demo-1\src\scripts\run_verified_command.py:1307`은 실제 생성 경계입니다. 필요 시 관리형 Devin/Codex 실행에만 적용되는 최종 재검사를 붙입니다. 무관한 도구 실행에는 적용 범위를 넓히지 않습니다. |

**검증은 가짜 자식 실행기로 먼저 합니다.** `idle → 시작 1회`, `표시 활성 → 시작 0회`, `예약 직후 활성 → 시작 0회 및 동일 작업 재대기`, `GUI만 열림 → 정상`, `작업 중 표시 만료 또는 조회 실패 → 대기 유지`, `종료 후 → 동일 큐 항목 1회 재개`가 기대 결과입니다. 공유 경로와 직접 경로를 모두 확인합니다. **롤백**은 백업 종료를 확인한 뒤 소유한 표시 파일만 해제하고, 각 launcher의 변경분을 사전 이미지와 대조해 복원합니다. 큐·run 기록과 타 작업자의 변경은 유지합니다. [Devin 실행 경계](<C:/Users/nninn/grokbot-tools/devin-dispatch/devin_dispatch.ps1:3315>) · [Codex 실행 경계](<C:/Users/nninn/grokbot-tools/codex-dispatch/codex_dispatch.ps1:725>) · [공유 launcher](<C:/Users/nninn/grokbot-tools/memsync/launcher_context.py:989>)

## 3. GUI 실행 전후 수락 절차

아래는 **후속 승인된 검증용 명령**입니다. 현재 세션에서는 파일 수정, 가드 배포, GUI 백업, ADI 검사를 실행하지 않았습니다.

```powershell
# 일반 사용자 PowerShell에서 클릭 직전 실행
$backupStartedAt = Get-Date
Get-Service VSS,swprv,EventSystem,RpcSs,'Backupper Service'
sc.exe query volsnap
sc.exe query ambakdrv
Get-Process -Name ABCore,AMBackup,Backupper,VSSVC -ErrorAction SilentlyContinue |
  Select-Object ProcessName,Id,StartTime
[IO.DriveInfo]::new('G:\') | Select-Object Name,IsReady,AvailableFreeSpace

$fragmentPattern = '(?i)^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.\d{3}$'
$beforeFragments = @(Get-ChildItem -LiteralPath 'G:\' -Force -File |
  Where-Object { $_.Name -match $fragmentPattern } |
  Select-Object Name,Length,LastWriteTimeUtc)
```

1. **클릭 전 `GO` 조건.** GUI 작업에 Microsoft VSS가 선택돼 있고, 목적지와 보존 정책이 확인됐으며, 양쪽 큐가 신규 고부하 시작을 보류하고 C: 쓰기 부하가 가라앉아 있어야 합니다. 이번 호스트에서는 최신 Coordinator 접근 거부의 원인을 확인하고 VSS 건강 결과를 확보해야 합니다. 사용 가능한 관리자 진단 결과가 없으면 `HOLD`를 유지합니다.
2. **첫 실행은 한 번.** 기존 6.6.0 GUI에서 같은 백업 유형의 저부하 검증을 수행합니다. 백업 창은 스냅샷 직후 해제하지 않고 이미지 쓰기와 `Check Image`가 끝날 때까지 유지합니다. VSS 실패나 AOMEI 자체 경로 전환 징후가 보이면 GUI가 응답하는 동안 정상 Cancel을 사용하고, 로그를 보존합니다. Cancel이 이미 시작한 드라이버 호출을 차단한다는 보장은 없습니다.
3. **성공 증거.** 같은 실행의 AOMEI 로그에서 **Microsoft VSS 스냅샷 성공과 작업 완료**를 확인합니다. `IsUseSysVss=1`은 선택값이므로 단독 수락 증거로 쓰지 않습니다. 같은 시간대에 `CreateMultVSSDevice`·`BakDrvApi` 진입, 관련 VSS·Volsnap·스토리지 오류, 신규 CoW 조각 또는 BugCheck가 없어야 합니다. 새 `.adi`의 정확한 복원 지점을 **Tools → Check Image**에서 선택해 PASS를 기록합니다. 분할·증분 이미지라면 필요한 체인 파일을 함께 둡니다. `Check Image` PASS는 이미지 무결성 결과이며 실제 복원 시험은 별도로 기록합니다. 첫 저부하 실행이 통과한 뒤에만 가벼운 편집과 병행하는 사용 조건을 검증합니다. [AOMEI Check Image](https://www.aomeitech.com/ab/help/check-image.html)

```powershell
# 종료 후 같은 PowerShell에서 실행 구간의 이벤트와 조각 변화 확인
Get-WinEvent -FilterHashtable @{
  LogName='Application'; ProviderName='VSS'; StartTime=$backupStartedAt; Level=1,2,3
} | Select-Object TimeCreated,Id,ProviderName

Get-WinEvent -FilterHashtable @{
  LogName='System'; StartTime=$backupStartedAt; Level=1,2,3
} | Where-Object {
  $_.ProviderName -match '^(volsnap|disk|stornvme|storahci|storport|Ntfs|Microsoft-Windows-WER-SystemErrorReporting)$' -or
  ($_.Id -eq 41 -and $_.ProviderName -eq 'Microsoft-Windows-Kernel-Power')
} | Select-Object TimeCreated,Id,ProviderName

$afterFragments = @(Get-ChildItem -LiteralPath 'G:\' -Force -File |
  Where-Object { $_.Name -match $fragmentPattern } |
  Select-Object Name,Length,LastWriteTimeUtc)
Compare-Object $beforeFragments $afterFragments -Property Name,Length,LastWriteTimeUtc

$backupLogDir = 'C:\Program Files (x86)\AOMEI\AOMEI Backupper\6.6.0\log'
Get-ChildItem -LiteralPath $backupLogDir -Filter 'ABCore*.txt' -File |
  Where-Object { $_.LastWriteTime -ge $backupStartedAt } |
  Select-String -Pattern 'IsUseSysVss|CreateMultVSSDevice|BakDrvApi|backup successed' |
  Select-Object Path,LineNumber,Pattern
```

### 선택 사항 · 관리자 전용

- **진단부터 진행합니다.** 별도로 승인된 관리자 세션에서 `vssadmin list writers`, `vssadmin list providers`, `vssadmin list shadowstorage`를 조회합니다. 관련 writer의 `Stable / No error`, Microsoft 소프트웨어 공급자 등록, C:의 diff-area 상태를 확인합니다. 현재 분석 세션에서 세 명령은 모두 권한 오류와 종료 코드 `2`를 반환했습니다. Coordinator `0x80070005`가 남으면 이벤트의 호출 계정과 요청 컨텍스트에 근거해 권한 문제를 진단합니다. [Microsoft VssAdmin](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/vssadmin)
- **OS·드라이버 변경은 별도 작업입니다.** Volsnap 저장소 확장 실패가 반복되면 기존 섀도 복사본 보존 계획을 먼저 확보한 뒤 용량·배치를 검토합니다. AOMEI의 지원 버전이나 드라이버 교체는 기존 작업·이미지 호환성, 복구 매체, 복원 경로를 테스트한 뒤 판단합니다. 이번 패키지에는 서비스 시작 유형 변경, COM 권한 일괄 수정, shadow 삭제·resize, boot-start 변경, `UpperFilters` 편집을 포함하지 않습니다.

**검증 집계.** ACL, 상태 파일·XML, G: 조각·기존 ADI 메타데이터, VSS→fallback→BugCheck 시각, reaper·dispatcher 소스 경계, 서비스·드라이버 상태의 여섯 항목을 확인했습니다. 권한이 필요한 VSS 건강 점검과 실제 GUI·ADI 종단 수락은 미완료입니다.

LOOP_CHECKS: 6/8