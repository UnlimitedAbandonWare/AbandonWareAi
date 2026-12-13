# SOL-01 (sol-01-kernel-vss-architecture)

- **Model Requested**: `gpt-6.2-sol`
- **Model Observed**: `gpt-6.2-sol`
- **Thread ID**: `01a24ea1-8729-7ba3-b7ec-83badd2502bd`
- **Session Dir**: `C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261207-130105-exec-resume-n_3k3qe7`
- **OK**: `True` (`elapsedSec=135.4`)

---

# SOL-01 기술 분석 보고서 | `agy-aomei-backup-stability-20261207`

**세 BSOD 사례의 백업 로그 모두에서 AOMEI 자체 스냅샷 경로 진입이 확인됐습니다.** `IsUseSysVss=1` 기록부터 `CreateMultVSSDevice`까지 걸린 시간은 **5분 05초, 44분 47초, 5분 18초**였습니다. 11월 9일과 18일에는 전환 직후 USB `G:\`에 UUID 형식의 파일이 생성됐고, 두 사례 모두 Windows가 `0xB8 ATTEMPTED_SWITCH_FROM_DPC`를 기록했습니다. 이 시간 관계는 AOMEI 폴백을 우선 조사할 근거입니다. **실패한 DPC 루틴, 해당 I/O 요청, 원인 모듈은 덤프 접근 거부로 미확정입니다.**

시각은 별도 표기가 없으면 KST입니다. 기존 파일과 이벤트를 읽기 전용으로 조사했습니다.

## 1. PE 헤더와 import 테이블

`driver\amd64`, `BrVol.dll`, `ABCore.exe`의 기준 경로는 `C:\Program Files (x86)\AOMEI\AOMEI Backupper\6.6.0`입니다. 표의 시각은 PE COFF 헤더의 `TimeDateStamp`를 UTC로 변환한 값입니다. 5개 `.sys` 모두 `Machine=0x8664`, `Magic=0x020B`인 AMD64 PE32+이며, `Subsystem=0x0001`입니다. [Microsoft PE 형식](https://learn.microsoft.com/en-us/windows/win32/debug/pe-format)

| 파일 | 크기 | COFF 타임스탬프 UTC | 진입점 RVA | Import directory RVA / 크기 |
|---|---:|---|---:|---:|
| `C:\Windows\System32\ambakdrv.sys` | 51,120 B | `0x50D967EB` · 2012-12-25 08:46:35 | `0x9008` | `0x9064 / 0x3C` |
| `driver\amd64\ambakdrv.sys` | 51,120 B | `0x50D967EB` · 2012-12-25 08:46:35 | `0x9008` | `0x9064 / 0x3C` |
| `driver\amd64\ammntdrv.sys` | 171,952 B | `0x50D967ED` · 2012-12-25 08:46:37 | `0x25008` | `0x25064 / 0x28` |
| `driver\amd64\amwrtdrv.sys` | 38,320 B | `0x50D967EE` · 2012-12-25 08:46:38 | `0x6008` | `0x6064 / 0x28` |
| `driver\amd64\amwrtdrv10.sys` | 32,176 B | `0x6046CDC0` · 2021-03-09 01:22:08 | `0x5064` | `0x5084 / 0x28` |
| `BrVol.dll` | 117,808 B | `0x611B8692` · 2021-08-17 09:51:14 | `0xE654` | `0x12B44 / 0x140` |
| `ABCore.exe` | 912,432 B | `0x611B8982` · 2021-08-17 10:03:46 | `0x266B0` | `0x83B94 / 0x1E0` |

| 바이너리 | 확인한 import 근거 |
|---|---|
| `ambakdrv.sys` 두 사본 | `ntoskrnl.exe` 50개와 `HAL.dll` 1개(`KeQueryPerformanceCounter`). `IoAttachDeviceToDeviceStack`, `IofCallDriver`, `IofCompleteRequest`, `KeAcquireSpinLockRaiseToDpc`, `KeReleaseSpinLock`, `KeWaitForSingleObject`, `KeInitializeMutex`, `KeReleaseMutex`, `IoBuildSynchronousFsdRequest`, `ZwCreateFile`, `PsCreateSystemThread`, `KeBugCheckEx` 포함. |
| `ammntdrv.sys` | `ntoskrnl.exe` 72개. `ZwReadFile`, `ZwWriteFile`, `ZwCreateFile`, `ZwFsControlFile`, `KeWaitForSingleObject`, `PsCreateSystemThread`, `MmGetSystemRoutineAddress`, `KeBugCheckEx` 포함. |
| `amwrtdrv.sys` | `ntoskrnl.exe` 32개. `IoBuildAsynchronousFsdRequest`, `IoBuildDeviceIoControlRequest`, `IofCallDriver`, `IofCompleteRequest`, `KeWaitForSingleObject`, `KeBugCheckEx` 포함. |
| `amwrtdrv10.sys` | `ntoskrnl.exe` 20개. `IoBuildSynchronousFsdRequest`, `IoBuildDeviceIoControlRequest`, `IofCallDriver`, `IofCompleteRequest`, `KeWaitForSingleObject`, `KeBugCheckEx` 포함. |
| `BrVol.dll` | x86 PE32(`0x014C` / `0x010B`). `Comn.dll!GetVSSFixObject`, `KERNEL32.dll!CreateFileW`, `DeviceIoControl`, `HeapAlloc`, `CreateFileMappingW`, `MapViewOfFile`, `LoadLibraryW`, `GetProcAddress`, `ole32.dll!CoCreateInstance`, `RPCRT4.dll!UuidCreate`, `UuidToStringW` 확인. Export는 `CreateObjectBrVol`과 C++ 런타임 심볼 1개. `VSSAPI.dll`의 정적 및 지연 import는 관측되지 않았고, 코드에서 `vss.dll`과 `CreateVSSDevice`를 동적으로 조회하는 참조를 확인했습니다. |

**현재 설치 파일과 서비스의 대응도 확인했습니다.** 두 `ambakdrv.sys`의 SHA-256은 `f47146dbcba9cca89425405cf8cf2894bd4fee5b9e650bfa9be1e19b6405188a`로 같습니다. SCM은 `ambakdrv`를 `\SystemRoot\system32\ambakdrv.sys`에서 `BOOT_START`, 현재 `RUNNING`으로 보고했습니다. `ammntdrv`와 `amwrtdrv`도 현재 `RUNNING`입니다. 특히 **System32의 `amwrtdrv.sys`는 패키지의 `amwrtdrv10.sys`와 동일**합니다. SHA-256은 `2790e94e4e875ae66f7fbfa46b1083782bdc6c3efbee6e14190d93dff367bff9`이며, SCM에 `amwrtdrv10`이라는 별도 서비스는 없었습니다(`1060`). 이 조회 시점의 상태로 장애 당시 스택을 귀속할 수는 없습니다.

## 2. 성공 사례와 세 차례 폴백 비교

| AOMEI 로그 | `IsUseSysVss=1` 기록 | `CreateMultVSSDevice` → `BakDrvApi::Open` | 결과 |
|---|---|---|---|
| [ABCore177.txt](<C:/Program Files (x86)/AOMEI/AOMEI Backupper/6.6.0/log/ABCore177.txt:328>) · 11-06 | `19:58:19`, L84 | 2개 호출 모두 기록 없음 | `22:45:57`, L328 `[C] backup successed.` `brlog.xml`의 같은 작업 `Disk Backup(185)`도 `ResultCode=0`. |
| [ABCore178.txt](<C:/Program Files (x86)/AOMEI/AOMEI Backupper/6.6.0/log/ABCore178.txt:326>) · 11-07 | `10:51:12`, L84 | `10:56:17`, L326 → `10:56:18`, L327. 설정 기록부터 **5분 05초** | `C:` 완료 기록 없이 종료. System WER 1001 레코드 `800755`, `11:00:33.260`, **`0x0000001E`**. |
| [ABCore181.txt](<C:/Program Files (x86)/AOMEI/AOMEI Backupper/6.6.0/log/ABCore181.txt:327>) · 11-09 | `22:39:29`, L85 | `23:24:16`, L327 → `23:24:22`, L328. **44분 47초** | `23:24:31`, L329 `BrVol.cpp(1093)` `Des&&InDesLen>=DesLen`, `0x04451002`. System WER 1001 레코드 `802831`, `23:30:08.696`, **`0x000000B8`**. |
| [ABCore185.txt](<C:/Program Files (x86)/AOMEI/AOMEI Backupper/6.6.0/log/ABCore185.txt:325>) · 11-18 | `21:01:22`, L83 | `21:06:40`, L325 → `21:06:54`, L326. **5분 18초** | `C:` 완료 기록 없이 종료. System WER 1001 레코드 `805929`, `21:08:34.587`, **`0x000000B8`**. |

세 폴백의 `Open` 대상은 모두 `\\.\Volume{ed23c24c-b2a7-448b-a10a-ee2fb3aa8014}`입니다. `mountvol C:\ /L`로 현재 `C:`의 동일 GUID를 확인했습니다. `BrVol.dll`에도 `BakDrvApi.cpp`(`0x10498`), `%s: Open=%s`(`0x104DC`), `CreateMultVSSDevice` 로그 문자열(`0x10B10`), `\\.\Volume%s` 형식(`0x10B2C`)이 있습니다. 오프셋은 파일 기준입니다.

**Microsoft VSS에서 관측한 사실**

- **11-06 성공 작업 `177`**에서도 `19:58:21.048`과 `19:59:23.056`에 VSS `8194 / 0x80070005`가 발생했습니다(레코드 `150664`, `150665`). `IVssWriterCallback`을 조회하던 System Writer의 접근 거부입니다. 백업 성공, 시스템 VSS 설정, 폴백 기록 부재는 Microsoft VSS 경로와 일치합니다. 해당 작업에 귀속되는 스냅샷 ID나 공급자 성공 이벤트는 확인되지 않았습니다. `8194` 단독으로 작업 실패를 판정할 수 없습니다.
- **11-07 `178`**에서는 `10:51:14.131`과 `10:54:04.794`에 `8194 / 0x80070005`가 발생했습니다(레코드 `150973`, `150975`). **11-18 `185`**에서는 `21:01:24.658`에 `8194`(레코드 `154771`), `21:04:02.791`부터 `8193 / 0x80010108`이 발생했습니다(레코드 `154773`, `154775`, `154777`). 11월 18일 이벤트에는 `DoSnapshotSet` 중 `IMultiInterfaceEventControl::GetSubscriptions`의 COM 연결 단절이 기록됐습니다. [Microsoft COM 오류 코드](https://learn.microsoft.com/en-us/windows/win32/com/com-error-codes-3)
- **11-09 `181`** 쪽 시작 구간에서는 `22:39:31.367`에 `8194 / 0x80070005`가 관측됐습니다(레코드 `151902`). 같은 날 `20:20:00.364`의 이벤트 `11 / 0x80080005`는 `IVssCoordinatorEx2` COM 서버 시작 실패입니다(레코드 `151797`). 이어 `8193 / 0x80080005`, `8193 / 0x80010108`이 기록됐습니다(`151798`, `151799`, `151801`). 이 `20:20` 이벤트군은 폴백 전환이 `20:20:00`에 기록된 **별도 작업 `ABCore180.txt`**와 시간상 일치합니다.
- **Volsnap `6`·`15`**는 11-09 `19:40:21.690`에 `C:` 스냅샷용 새 페이지드 힙 생성 실패(`802467`), `19:40:36.619`에 페이지드 힙 부족으로 스냅샷 중단(`802468`)을 기록했습니다. **Volsnap `25`**는 11-23 `08:57:25.682`에 차등 저장소가 제때 확장되지 않아 `C:` 섀도 복사본이 삭제된 별도 이벤트입니다(`808054`).

**판정:** 관측값은 설정 기록에서 폴백 로그까지의 경과 시간입니다. VSS 호출 하나의 대기 시간이나 제품 내부의 고정 300초 타이머는 확인되지 않았습니다. `181`의 44분 47초와 `180`의 44분 57초는 전체 전환 시간이 작업별로 달랐음을 보여줍니다.

## 3. USB 파일과 BSOD의 증거 범위

현재 볼륨에 대해 `IOCTL_STORAGE_QUERY_PROPERTY`로 `C:`는 **Fanxiang S790 2TB, NVMe `BusType=17`**, `G:`는 **WD Elements 2620, USB `BusType=7`**임을 확인했습니다. 네 AOMEI 로그의 디스크 모델과 볼륨 매핑도 일치합니다.

| `G:\` 루트에서 확인한 파일 | 생성 시각 | 마지막 쓰기 | 크기 |
|---|---|---|---:|
| `f531b8ac-426b-4969-a807-81530ab6d4e8.000` | 11-09 `23:24:31.587` | `23:24:35.752` | 419,430,400 B |
| `f531b8ac-426b-4969-a807-81530ab6d4e8.001` | 11-09 `23:24:35.872` | `23:24:39.971` | 360,710,144 B |
| `6fc2da9c-ae38-4e09-a9ab-7f31088cadb7.000` | 11-18 `21:07:07.221` | `21:07:07.221` | 8,388,608 B |

`BrVol.dll`에는 UTF-16 파일명 형식 `%s\%s.%03d`가 파일 오프셋 `0x118A4`에 있으며 코드가 그 주소를 참조합니다. UUID 생성·문자열 변환 import, 같은 UUID의 `.000` → `.001` 증가, 폴백 직후의 생성 시각을 종합하면 **AOMEI 폴백의 CoW 캐시 분할 파일이라는 해석이 유력**합니다. 생성 프로세스를 기록한 이벤트, 캐시 내부 블록 형식, 개별 NVMe 쓰기와 USB 파일 쓰기의 대응은 확인되지 않았습니다.

| 날짜 | System WER 1001 원문 파라미터 |
|---|---|
| 11-07 | `0x0000001E (0xFFFFFFFFC0000046, 0x0000000000000000, 0xFFFFCE07A48C25A0, 0xFFFFCE07A48C2640)` |
| 11-09 | `0x000000B8 (0xFFFFAB877F0DD040, 0xFFFFCB80A5B21640, 0x0000000000000000, 0x0000000000000000)` |
| 11-18 | `0x000000B8 (0xFFFFC70235D87280, 0xFFFFDD8009152640, 0x0000000000000000, 0x0000000000000000)` |

- **`0x1E`**의 첫 인자는 `STATUS_MUTANT_NOT_OWNED`(`0xC0000046`)로, 소유하지 않은 뮤텍스를 해제하려 한 예외와 일치합니다. 두 번째 인자인 예외 주소가 `0x0`이므로 이 이벤트로 호출자를 특정할 수 없습니다. `ambakdrv.sys`에 `KeReleaseMutex` import가 있다는 사실만으로 해당 예외를 그 드라이버에 귀속할 수 없습니다. [Microsoft Bug Check 0x1E](https://learn.microsoft.com/en-us/windows-hardware/drivers/debugger/bug-check-0x1e--kmode-exception-not-handled), [커널 뮤텍스 소유권](https://learn.microsoft.com/en-us/windows-hardware/drivers/kernel/introduction-to-mutex-objects)
- **`0xB8`**은 DPC에서 대기, 프로세스 attach 또는 yield와 같은 금지된 동작이 시도됐음을 뜻합니다. Windows의 I/O 완료 루틴은 `DISPATCH_LEVEL`에서 실행될 수 있으며, 그 IRQL에서는 블로킹 `KeWaitForSingleObject`가 허용되지 않습니다. 따라서 **AOMEI 폴백 중 스토리지 완료 경로에서 IRQL 제약을 위반했을 가능성**은 조사 가설로 성립합니다. 실제 `C:` 쓰기 완료의 IRQL, `ambakdrv.sys`의 콜백 실행, 호출된 API와 그 인자는 모두 미확인입니다. [Microsoft Bug Check 0xB8](https://learn.microsoft.com/en-us/windows-hardware/drivers/debugger/bug-check-0xb8--attempted-switch-from-dpc), [I/O 완료 루틴](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/wdm/nc-wdm-io_completion_routine), [KeWaitForSingleObject의 IRQL 조건](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/wdm/nf-wdm-kewaitforsingleobject)
- **덤프 한계.** [MEMORY.DMP](<C:/Windows/MEMORY.DMP>)는 `16,393,041,318` B, 마지막 수정 `2026-11-18 21:08:30`입니다. 읽기 전용 열기는 `System.UnauthorizedAccessException`으로 거부됐습니다. 11월 18일에는 WER가 같은 덤프 경로를 기록하는 한편, `volmgr/161` 두 건(`805867`, `805868`)이 덤프 생성 오류를 기록했습니다. 현재 파일의 헤더, 해당 크래시와의 대응, 덤프 완전성은 확인되지 않았습니다. WER 시각은 재부팅 후 기록 시각이며, EventLog `6008`의 이전 비정상 종료 시각은 각 백업 로그와 순서가 맞지 않아 정확한 크래시 순간으로 채택하지 않았습니다.

## 4. `brlog.xml`의 `4105`와 WoW64

**`4105`는 별도 작업 `Disk Backup(188)`에 귀속됩니다.** [brlog.xml](<C:/ProgramData/AomeiBR/brlog.xml:1524>) L1524–1529에는 작업 시작과 일치하는 Unix 값 `1794220503`(`2026-11-09 19:35:03`), `Partition Full Backup`, `ResultCode=4105`, `Failed`, `Not enough memory to process this command.`가 있습니다. [ABCore180.txt](<C:/Program Files (x86)/AOMEI/AOMEI Backupper/6.6.0/log/ABCore180.txt:329>)의 L98은 같은 작업 이름을, L25는 `IsWow64: 1`을 기록합니다. [AOMEI 오류 코드 설명](https://www.ubackup.com/fr/help/error-code.html)

1. `20:25:39`, L329–330에서 `FileMapping.cpp(60)`의 `Size<=m_MaxSize`와 L153의 `Extend(m_WriteOff+BufLen)`이 `0x003C100A`를 기록했습니다.
2. `20:26:40`, L331–332에서 `BrVol.cpp(695)`의 `NULL!=Blk.Bmp` 검사 실패가 `0x02B71009`로 기록되고 `BackupData()`가 같은 코드를 반환했습니다. `0x02B7`은 695이고 하위 16비트 `0x1009`는 **4105**입니다. `BrVol.dll` 파일 오프셋 `0x4497`에서도 상수의 리틀엔디언 바이트 `09 10 B7 02`를 확인했습니다.
3. `ABCore.exe`는 x86 PE32이고 `Characteristics=0x0123`에 `IMAGE_FILE_LARGE_ADDRESS_AWARE` 비트 `0x0020`이 있습니다. x64 Windows의 WoW64에서 이 실행 파일의 사용자 가상 주소 공간 상한은 **4 GiB**입니다. 작업 시작 로그에는 물리 메모리 `65,456 MB`, 가용 `31,262 MB`가 표시됐습니다. 해당 시점의 시스템 커밋, 프로세스의 최대 연속 빈 주소 범위, 매핑 요청 크기는 확인되지 않았습니다. [Microsoft WoW64 메모리 동작](https://learn.microsoft.com/en-us/windows/win32/winprog64/performance-and-memory-consumption)

**판정:** `4105`를 직접 뒷받침하는 근거는 `Blk.Bmp`의 NULL 검사 실패와 그에 앞선 매핑 확장 한도 기록입니다. 제품 자체의 매핑 한도, 연속 가상 주소 공간 부족, 커밋 부족 가운데 어느 조건이 최종 실패를 일으켰는지는 현재 증거로 구분할 수 없습니다. 이 오류를 세 BSOD의 원인으로 연결할 근거도 확보되지 않았습니다.

`LOOP_CHECKS`의 9개 검증 항목 중 PE/import, 네 로그 비교, 폴백 타이밍 및 이벤트, 볼륨과 파일 메타데이터, BugCheck 기록, `4105` 귀속을 확인했습니다. `177`의 요청별 Microsoft VSS 성공 영수증, 고정 300초 타이머, 덤프 기반 원인 귀속은 미확인입니다.

LOOP_CHECKS: 6/9