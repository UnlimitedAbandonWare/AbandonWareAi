# AOMEI Backupper GUI BSOD Root-Cause Analysis & Backup Stabilization Campaign (2026-12-07)

- **Campaign ID**: `agy-aomei-backup-stability-20261207`
- **Controller**: Antigravity Main Orchestrator (`Gemini 4 Carbon High`)
- **Fleet Allocation**: **SOL 6.2 (`gpt-6.2-sol`) × 5** + **Devin (`swe-2-1-max` Free) × 20**
- **Scope**: Existing AOMEI Backupper 6.6.0 GUI backup (`C:` Fanxiang S790 2TB NVMe -> `G:` WD Elements 2620 USB HDD) intermittent BSOD root-cause analysis, Self-Ask neutral cross-verification, minimal reversible stabilization during concurrent dev-agent patching, and backup/image integrity verification.

## Initial Forensic Anchors Verified by Commander
1. **AOMEI Version & Kernel Filter Stack**:
   - Installed: `C:\Program Files (x86)\AOMEI\AOMEI Backupper\6.6.0` (32-bit WoW64 binaries from `2021-08-18`).
   - Kernel drivers active: `ambakdrv.sys` (`Boot`, `C:\Windows\System32\ambakdrv.sys`, timestamp `2019-05-14`), `ammntdrv.sys` (`2016-12-21`), `amwrtdrv.sys` (`2021-05-06` / `2025-02-23`).
   - `HKLM\SYSTEM\CurrentControlSet\Control\Class\{71a27cdd-812a-11d0-bec7-08002be2092f}` (`Volume`): `UpperFilters = ambakdrv,volsnap`.
2. **Exact Crash Correlation (`ABCore*.txt` <-> `BugCheck 1001` / `Kernel-Power 41` / `G:\*.000`)**:
   - Successful runs (e.g. `ABCore177.txt` on `2026-11-06 19:58~22:45`, `Disk Backup(185)`): `IsUseSysVss=1` succeeds in ~65s via Microsoft `volsnap`; `BakDrvApi.cpp` is **never** called.
   - Crashing runs (`ABCore178.txt` `2026-11-07 10:51`, `ABCore181.txt` `2026-11-09 22:39`, `ABCore182/183` `2026-11-11`, `ABCore184` `2026-11-17`, `ABCore185.txt` `2026-11-18 21:01`): Microsoft VSS fails after ~5 min (`VSS 8194 0x80070005`, `VSS 8193 0x80010108`, `VSS 11 0x80080005`, `Volsnap 6/15/25`), causing AOMEI to fall back to `BrVol.cpp(461): CreateMultVSSDevice` -> `BakDrvApi.cpp(49): Open=\\.\Volume{ed23c24c-b2a7-448b-a10a-ee2fb3aa8014}` (`ambakdrv.sys`), spilling CoW blocks `<UUID>.000` to `G:\` (`6fc2da9c-...000` at `21:07`, `f531b8ac-...000/.001` at `23:24`) and immediately triggering **BugCheck `0x000000B8` (`ATTEMPTED_SWITCH_FROM_DPC`)** or **`0x0000001E (0xC0000046 STATUS_MUTANT_NOT_OWNED)`** (`C:\Windows\MEMORY.DMP`, `2026-11-18 21:08:30`).

## Fleet Allocation Matrix
- **SOL 6.2 × 5**:
  - `SOL-01`: Kernel driver (`ambakdrv.sys`) PE/import & VSS-fallback BSOD (`0xB8` / `0x1E`) architecture analysis.
  - `SOL-02`: Sept–Dec 2026 complete multi-log timeline cross-correlation (separating AOMEI BSODs from Dec 2–7 non-BugCheck `41/6008` & GPU TDR `0x141`).
  - `SOL-03`: Hermes, `stale_proc_reaper.ps1`, `zombie-watch`, `janitor.py`, and 20-Devin/Gradle I/O & CPU contention audit.
  - `SOL-04`: Minimal reversible stabilization & AOMEI GUI-preserving operational architecture.
  - `SOL-05`: Independent adversarial counterexample, Self-Ask neutral judge & final acceptance verifier (`read-only`).
- **Devin × 20 (`D01`–`D20`)**:
  - `D01`–`D04`: AOMEI logs (`brlog.xml`, `ABCore*.txt`, `tasks2.2.xml`, `BackupRecovery.ini`, `SRV001_*.log`) & driver PE forensics.
  - `D05`–`D08`: Windows System/Application Event Logs, WER `Report.wer`, VSS/COM/Volsnap, NVMe & USB storage stack forensics.
  - `D09`–`D12`: `stale_proc_reaper`, `zombie-watch`, `Hermes`/Scheduled Tasks, and `devin_dispatch` concurrent load audit.
  - `D13`–`D16`: Existing `G:\` `.adi` inventory, `BrVol.dll`/`AMBackup.exe` binary behavior, and Self-Ask counterexample audits #1 & #2.
  - `D17`–`D20`: VSS remediation boundary, reaper/dispatcher backup-window guard design, AOMEI state hygiene, and safe backup/integrity verification protocol.
