#requires -Version 5.1
<#
.SYNOPSIS
  AOMEI Backupper 6.6.0 백업 창 입출입 제어·상태 점검 및 무부하 .adi BRCrc32 무결성 검증 도구.
.DESCRIPTION
  - status     : 현재 백업 창 활성 여부(ABCore.exe/AMBackup.exe 또는 backup-window.json),
                 디스크 여유 공간, 서비스/드라이버 상태, 최신 ABCore 로그의 BakDrvApi 폴백 흔적 점검.
  - enter      : GUI에서 Backup 클릭 전 backup-window.json 표시를 활성화해 신규 Devin/Codex 고부하 유입을 대기시킴.
  - exit       : 백업 완료 후 엔진 유휴 확인 뒤 backup-window.json 표시를 해제해 큐 유입을 자동 재개함.
  - verify-adi : 32비트 WoW64 PowerShell로 AOMEI 고유 Encrypt.dll!BRCrc32를 호출하여
                 대용량 전체 읽기 부하 없이 .adi 헤더(BIFH 1628B)·테일(BIFT 1652B)·GUID 쌍 무결성을 검증함.
#>
[CmdletBinding()]
param(
    [ValidateSet('status', 'enter', 'exit', 'verify-adi')]
    [string]$Action = 'status',
    [string]$MarkerPath = '',
    [string]$AdiPath = 'G:\Disk Backup(185)\Disk Backup(185).adi',
    [string]$AomeiDir = 'C:\Program Files (x86)\AOMEI\AOMEI Backupper\6.6.0',
    [string]$Reason = 'manual_aomei_gui_backup',
    [ValidateRange(5, 1440)]
    [int]$MaxMinutes = 240,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

if (-not $MarkerPath) {
    $MarkerPath = if ($env:AWX_BACKUP_WINDOW_FILE) {
        $env:AWX_BACKUP_WINDOW_FILE
    } else {
        Join-Path $env:LOCALAPPDATA 'AbandonWare\backup-window.json'
    }
}

function Get-BackupEngineProcesses {
    if ($env:AWX_BACKUP_SIMULATE_PROCS) {
        $out = @()
        foreach ($tok in ($env:AWX_BACKUP_SIMULATE_PROCS -split ',')) {
            $n = ($tok.Trim() -replace '\.exe$', '')
            if ($n) { $out += [pscustomobject]@{ ProcessName = $n; Id = 99990 } }
        }
        return $out
    }
    return @(Get-Process -Name 'ABCore', 'AMBackup', 'Backupper', 'ABService', 'VSSVC' -ErrorAction SilentlyContinue)
}

function Assert-SafeMarkerPath([string]$Path) {
    if (-not $Path) { throw 'unsafe_marker_path_empty' }
    $full = [IO.Path]::GetFullPath($Path)
    $leaf = [IO.Path]::GetFileName($full)
    if ($leaf -ine 'backup-window.json') {
        throw "unsafe_marker_filename:$leaf (must be exactly backup-window.json)"
    }
    $allowedRoots = @(
        ([IO.Path]::GetFullPath($env:LOCALAPPDATA).TrimEnd('\') + '\'),
        ([IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\')
    )
    $underAllowed = $false
    foreach ($root in $allowedRoots) {
        if ($full.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) { $underAllowed = $true; break }
    }
    if (-not $underAllowed) {
        throw "unsafe_marker_location:$full (must reside under LOCALAPPDATA or TEMP)"
    }
    $cur = $full
    while ($cur) {
        if (Test-Path -LiteralPath $cur) {
            $item = Get-Item -LiteralPath $cur -Force -ErrorAction Stop
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "unsafe_marker_reparse_point:$cur"
            }
        }
        $parent = [IO.Directory]::GetParent($cur)
        $cur = if ($parent) { $parent.FullName } else { '' }
    }
    return $full
}

function Read-BackupWindowMarker([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return [ordered]@{ exists = $false; active = $false; expired = $false; reason = ''; enteredAtUtc = $null; expiresAtUtc = $null }
    }
    try {
        $raw = Get-Content -LiteralPath $Path -Raw -Encoding UTF8
        $j = $raw | ConvertFrom-Json
        $active = ($j.active -eq $true)
        $expired = $false
        if ($active -and $j.expiresAtUtc) {
            $exp = [datetimeoffset]::MinValue
            if ([datetimeoffset]::TryParse([string]$j.expiresAtUtc, [ref]$exp) -and [datetimeoffset]::UtcNow -gt $exp) {
                $expired = $true
                $active = $false
            }
        }
        return [ordered]@{
            exists = $true
            active = $active
            expired = $expired
            reason = [string]$j.reason
            enteredAtUtc = $j.enteredAtUtc
            expiresAtUtc = $j.expiresAtUtc
        }
    } catch {
        return [ordered]@{ exists = $true; active = $true; expired = $false; reason = 'marker_parse_fail_safe_hold'; enteredAtUtc = $null; expiresAtUtc = $null }
    }
}

function Get-GuardStatus {
    $procs = @(Get-BackupEngineProcesses)
    $engineProcs = @($procs | Where-Object { $_.ProcessName -match '^(?i)(ABCore|AMBackup)$' })
    $guiProcs    = @($procs | Where-Object { $_.ProcessName -match '^(?i)Backupper$' })
    $svcProcs    = @($procs | Where-Object { $_.ProcessName -match '^(?i)ABService$' })
    $vssProcs    = @($procs | Where-Object { $_.ProcessName -match '^(?i)VSSVC$' })
    $marker      = Read-BackupWindowMarker $MarkerPath

    $windowActive = ($engineProcs.Count -gt 0) -or ($marker.active -eq $true)
    $activeReasons = @()
    if ($engineProcs.Count -gt 0) {
        $activeReasons += ('engine_running:' + (($engineProcs | ForEach-Object { "$($_.ProcessName)($($_.Id))" }) -join ','))
    }
    if ($marker.active -eq $true) {
        $activeReasons += ('marker_active:' + $(if ($marker.reason) { $marker.reason } else { 'backup-window.json' }))
    }

    $drives = [ordered]@{}
    foreach ($drv in @('C:\', 'G:\')) {
        try {
            $di = [IO.DriveInfo]::new($drv)
            if ($di.IsReady) {
                $drives[$drv.Substring(0, 1)] = [ordered]@{
                    ready = $true
                    freeGB = [math]::Round($di.AvailableFreeSpace / 1GB, 2)
                    totalGB = [math]::Round($di.TotalSize / 1GB, 2)
                }
            } else {
                $drives[$drv.Substring(0, 1)] = [ordered]@{ ready = $false }
            }
        } catch {
            $drives[$drv.Substring(0, 1)] = [ordered]@{ ready = $false }
        }
    }

    $latestLogInfo = $null
    $logDir = Join-Path $AomeiDir 'log'
    if (Test-Path -LiteralPath $logDir -PathType Container) {
        $latestAbCore = Get-ChildItem -LiteralPath $logDir -Filter 'ABCore*.txt' -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match '^ABCore\d+\.txt$' } |
            Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
        if ($latestAbCore) {
            $tailLines = @(Get-Content -LiteralPath $latestAbCore.FullName -Tail 80 -ErrorAction SilentlyContinue)
            $joined = $tailLines -join "`n"
            $latestLogInfo = [ordered]@{
                file = $latestAbCore.Name
                lastWriteLocal = $latestAbCore.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss')
                sawBakDrvFallback = ($joined -match 'CreateMultVSSDevice|BakDrvApi\.cpp')
                sawDiskBackupSuccess = ($joined -match 'Disk backup successed|System backup successed|Backup recovery completed')
            }
        }
    }

    return [ordered]@{
        ok = $true
        schemaVersion = 'awx.aomei-backup-guard.v1'
        observedAtUtc = [datetimeoffset]::UtcNow.ToString('o')
        backupWindowActive = $windowActive
        admissionDecision = $(if ($windowActive) { 'HOLD_NEW_HEAVY_STARTS' } else { 'ADMIT_NORMAL' })
        activeReason = ($activeReasons -join ';')
        engineCount = $engineProcs.Count
        enginePids = @($engineProcs | ForEach-Object { [int]$_.Id })
        guiOpenOnly = ($guiProcs.Count -gt 0 -and $engineProcs.Count -eq 0)
        abServiceRunning = ($svcProcs.Count -gt 0)
        vssvcRunning = ($vssProcs.Count -gt 0)
        markerPath = $MarkerPath
        marker = $marker
        drives = $drives
        latestAbCoreLog = $latestLogInfo
    }
}

if ($Action -eq 'status') {
    Write-Output ((Get-GuardStatus) | ConvertTo-Json -Depth 6)
    exit 0
}

if ($Action -eq 'enter') {
    try { $MarkerPath = Assert-SafeMarkerPath $MarkerPath }
    catch {
        Write-Output ([ordered]@{ ok = $false; reason = 'unsafe_marker_path'; detail = $_.Exception.Message; markerPath = $MarkerPath } | ConvertTo-Json -Compress)
        exit 4
    }
    if (Test-Path -LiteralPath $MarkerPath -PathType Leaf) {
        $currentOwner = "$env:USERDOMAIN\$env:USERNAME"
        try {
            $existing = Get-Content -LiteralPath $MarkerPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($existing.schemaVersion -cne 'awx.backup-window.v1' -or ([string]$existing.ownerUser -ine $currentOwner)) {
                throw 'schema_or_owner_mismatch'
            }
        } catch {
            Write-Output ([ordered]@{ ok = $false; reason = 'unowned_existing_marker_file'; markerPath = $MarkerPath } | ConvertTo-Json -Compress)
            exit 4
        }
    }
    $dir = Split-Path -Parent $MarkerPath
    if ($dir -and -not (Test-Path -LiteralPath $dir -PathType Container)) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
    $now = [datetimeoffset]::UtcNow
    $payload = [ordered]@{
        schemaVersion = 'awx.backup-window.v1'
        active = $true
        reason = $Reason
        enteredAtUtc = $now.ToString('o')
        expiresAtUtc = $now.AddMinutes($MaxMinutes).ToString('o')
        ownerUser = "$env:USERDOMAIN\$env:USERNAME"
    }
    $tmp = "$MarkerPath.tmp-$PID"
    [IO.File]::WriteAllText($tmp, ($payload | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding($false)))
    Move-Item -LiteralPath $tmp -Destination $MarkerPath -Force
    Write-Output ((Get-GuardStatus) | ConvertTo-Json -Depth 6)
    exit 0
}

if ($Action -eq 'exit') {
    try { $MarkerPath = Assert-SafeMarkerPath $MarkerPath }
    catch {
        Write-Output ([ordered]@{ ok = $false; reason = 'unsafe_marker_path'; detail = $_.Exception.Message; markerPath = $MarkerPath } | ConvertTo-Json -Compress)
        exit 4
    }
    $st = Get-GuardStatus
    if ($st.engineCount -gt 0 -and -not $Force) {
        Write-Output ([ordered]@{
            ok = $false
            reason = 'backup_engine_still_running'
            enginePids = $st.enginePids
            markerPath = $MarkerPath
        } | ConvertTo-Json -Depth 5)
        exit 2
    }
    if (Test-Path -LiteralPath $MarkerPath -PathType Leaf) {
        $verifiedOwnedMarker = $false
        $currentOwner = "$env:USERDOMAIN\$env:USERNAME"
        try {
            $mj = Get-Content -LiteralPath $MarkerPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($mj.schemaVersion -ceq 'awx.backup-window.v1' -and ([string]$mj.ownerUser -ieq $currentOwner)) {
                $verifiedOwnedMarker = $true
            }
        } catch {}
        if (-not $verifiedOwnedMarker) {
            Write-Output ([ordered]@{ ok = $false; reason = 'unowned_or_non_marker_file_refused'; markerPath = $MarkerPath } | ConvertTo-Json -Compress)
            exit 4
        }
        Remove-Item -LiteralPath $MarkerPath -Force
    }
    Write-Output ((Get-GuardStatus) | ConvertTo-Json -Depth 6)
    exit 0
}

if ($Action -eq 'verify-adi') {
    $wowPs = Join-Path $env:SystemRoot 'SysWOW64\WindowsPowerShell\v1.0\powershell.exe'
    if (-not (Test-Path -LiteralPath $wowPs -PathType Leaf)) {
        Write-Output '{"ok":false,"reason":"syswow64_powershell_missing"}'
        exit 3
    }
    $workerCode = @'
param([string]$TargetAdi, [string]$InstallDir)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $InstallDir
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class AomeiGuardCrc {
    [DllImport("Encrypt.dll", CallingConvention = CallingConvention.Cdecl)]
    public static extern uint BRCrc32(byte[] buf, uint len);
}
"@
$files = @(Get-Item -Path $TargetAdi -ErrorAction Stop | Sort-Object FullName)
$rows = @()
foreach ($f in $files) {
    $fs = [System.IO.File]::OpenRead($f.FullName)
    try {
        $len = $fs.Length
        $head = New-Object byte[] 1628
        $hRead = $fs.Read($head, 0, 1628)
        $headMagic = [System.Text.Encoding]::ASCII.GetString($head, 0, 4)
        $headSize = [BitConverter]::ToUInt32($head, 4)
        $savedHeadCrc = [BitConverter]::ToUInt32($head, 8)
        [Array]::Clear($head, 8, 4)
        $calcHeadCrc = if ($hRead -eq 1628) { [AomeiGuardCrc]::BRCrc32($head, 1628) } else { 1 }
        $headTaskGuid = ([Guid]([byte[]]$head[16..31])).ToString()
        $headSetGuid  = ([Guid]([byte[]]$head[32..47])).ToString()

        $tailMagic = ''; $tailSize = 0; $savedTailCrc = 0; $calcTailCrc = 1
        $tailTaskGuid = ''; $tailSetGuid = ''
        if ($len -ge 3280) {
            [void]$fs.Seek(-1652, [System.IO.SeekOrigin]::End)
            $tail = New-Object byte[] 1652
            $tRead = $fs.Read($tail, 0, 1652)
            $tailMagic = [System.Text.Encoding]::ASCII.GetString($tail, 1652 - 4, 4)
            $tailSize = [BitConverter]::ToUInt32($tail, 1652 - 8)
            $savedTailCrc = [BitConverter]::ToUInt32($tail, 1652 - 12)
            $tailSetGuid  = ([Guid]([byte[]]$tail[(1652-48)..(1652-33)])).ToString()
            $tailTaskGuid = ([Guid]([byte[]]$tail[(1652-32)..(1652-17)])).ToString()
            [Array]::Clear($tail, 1652 - 12, 4)
            $calcTailCrc = if ($tRead -eq 1652) { [AomeiGuardCrc]::BRCrc32($tail, 1652) } else { 1 }
        }
        $valid = ($headMagic -ceq 'BIFH') -and ($headSize -eq 1628) -and ($savedHeadCrc -eq $calcHeadCrc) -and
                 ($tailMagic -ceq 'BIFT') -and ($tailSize -eq 1652) -and ($savedTailCrc -eq $calcTailCrc) -and
                 ($headTaskGuid -eq $tailTaskGuid) -and ($headSetGuid -eq $tailSetGuid)
        $rows += [ordered]@{
            file = $f.FullName
            sizeBytes = $len
            sizeGB = [math]::Round($len / 1GB, 3)
            lastWriteLocal = $f.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss')
            headMagic = $headMagic
            headCrcSaved = ('0x{0:x8}' -f $savedHeadCrc)
            headCrcCalc  = ('0x{0:x8}' -f $calcHeadCrc)
            headCrcMatch = ($savedHeadCrc -eq $calcHeadCrc -and $headMagic -ceq 'BIFH')
            tailMagic = $tailMagic
            tailCrcSaved = ('0x{0:x8}' -f $savedTailCrc)
            tailCrcCalc  = ('0x{0:x8}' -f $calcTailCrc)
            tailCrcMatch = ($savedTailCrc -eq $calcTailCrc -and $tailMagic -ceq 'BIFT')
            guidPairMatch = ($headTaskGuid -eq $tailTaskGuid -and $headSetGuid -eq $tailSetGuid -and $headMagic -ceq 'BIFH' -and $tailMagic -ceq 'BIFT')
            taskGuid = $headTaskGuid
            imageSetGuid = $headSetGuid
            valid = $valid
            verdict = $(if ($valid) { 'VALID_BRCRC32_HEAD_TAIL' } else { 'CORRUPT_OR_INCOMPLETE' })
        }
    } finally {
        $fs.Dispose()
    }
}
[ordered]@{
    ok = (@($rows | Where-Object { -not $_.valid }).Count -eq 0 -and $rows.Count -gt 0)
    checkedCount = $rows.Count
    validCount = @($rows | Where-Object { $_.valid }).Count
    note = 'Header(1628B)/Tail(1652B) BRCrc32 & GUID pair verified without full-disk read; full payload block scan requires GUI Check Image.'
    results = $rows
} | ConvertTo-Json -Depth 6
'@
    $tmpWorker = Join-Path ([IO.Path]::GetTempPath()) ("awx-adi-crc-" + [guid]::NewGuid().ToString('N') + ".ps1")
    try {
        [IO.File]::WriteAllText($tmpWorker, $workerCode, (New-Object Text.UTF8Encoding($false)))
        $out = & $wowPs -NoProfile -ExecutionPolicy Bypass -File $tmpWorker -TargetAdi $AdiPath -InstallDir $AomeiDir
        $code = $LASTEXITCODE
        Write-Output ($out -join "`r`n")
        exit $code
    } finally {
        if (Test-Path -LiteralPath $tmpWorker -PathType Leaf) { Remove-Item -LiteralPath $tmpWorker -Force -ErrorAction SilentlyContinue }
    }
}
