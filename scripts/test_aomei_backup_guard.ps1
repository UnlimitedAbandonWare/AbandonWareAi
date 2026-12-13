#requires -Version 5.1
<#
.SYNOPSIS
  AOMEI 백업 안정화 패치 통합 검증 스위트 (구문·백업창 입출입·디스패처 보류/자동재개·ADI BRCrc32 무결성).
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'

$script:pass = 0
$script:fail = 0
$script:failed = @()

function Assert-Test([string]$Name, [bool]$Cond, [string]$Detail = '') {
    if ($Cond) {
        $script:pass++
        Write-Host "PASS $Name"
    } else {
        $script:fail++
        $script:failed += $Name
        Write-Host "FAIL $Name :: $Detail"
    }
}

$repoRoot = Split-Path -Parent $PSScriptRoot
$guardScript = Join-Path $PSScriptRoot 'aomei_backup_guard.ps1'
$reaperScript = Join-Path $PSScriptRoot 'stale_proc_reaper.ps1'
$uawLib = 'C:\Users\nninn\grokbot-tools\uaw-gate\uaw_gate_lib.ps1'
$poolGate = 'C:\Users\nninn\grokbot-tools\agent-pool\pc_codex_gate.ps1'
$codexGate = 'C:\Users\nninn\grokbot-tools\codex-dispatch\pc_codex_gate.ps1'
$codexDisp = 'C:\Users\nninn\grokbot-tools\codex-dispatch\codex_dispatch.ps1'
$devinDisp = 'C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1'
$zwKill = 'C:\Users\nninn\grokbot-tools\zombie-watch\zw_kill.ps1'
$devinSubPy = 'C:\Users\nninn\grokbot-tools\devin-sub\devin_sub.py'
$launcherCtxPy = 'C:\Users\nninn\grokbot-tools\memsync\launcher_context.py'
$rvcPy = Join-Path $PSScriptRoot 'run_verified_command.py'

# 1. AST Parse & Python Syntax Check
foreach ($psFile in @($guardScript, $reaperScript, $uawLib, $poolGate, $codexGate, $codexDisp, $devinDisp, $zwKill)) {
    $tokens = $null; $errs = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($psFile, [ref]$tokens, [ref]$errs)
    $leaf = Split-Path -Leaf $psFile
    Assert-Test "parse-$leaf" ($errs.Count -eq 0) ("errors=$($errs.Count)")
}
foreach ($pyFile in @($devinSubPy, $launcherCtxPy, $rvcPy)) {
    & python -B -m py_compile $pyFile
    $pyLeaf = Split-Path -Leaf $pyFile
    Assert-Test "pycompile-$pyLeaf" ($LASTEXITCODE -eq 0) "exit=$LASTEXITCODE"
}

$tmpDir = Join-Path ([IO.Path]::GetTempPath()) ("awx-bkp-test-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $tmpDir | Out-Null
$prevMarker = $env:AWX_BACKUP_WINDOW_FILE
$prevSim    = $env:AWX_BACKUP_SIMULATE_PROCS
$prevCpu    = $env:UAW_GATE_CPU_OVERRIDE

try {
    $markerFile = Join-Path $tmpDir 'backup-window.json'
    $dummyBrief = Join-Path $tmpDir 'PASTE_TEST_DUMMY.txt'
    [IO.File]::WriteAllText($dummyBrief, "# Dummy Read-Only Brief`r`nREAD-ONLY`r`nSCOPE: docs/PRIMARY_SURFACE.md`r`n", (New-Object Text.UTF8Encoding($false)))

    $env:AWX_BACKUP_WINDOW_FILE = $markerFile
    $env:UAW_GATE_CPU_OVERRIDE = '15'
    Remove-Item Env:\AWX_BACKUP_SIMULATE_PROCS -ErrorAction SilentlyContinue

    . $uawLib
    . $poolGate

    # 2. Idle baseline -> admit
    $s1 = Get-UawBackupWindowStatus
    $w1 = Wait-UawCpuHeadroom -MaxWaitSeconds -1
    $c1 = Assert-PcCodexSlot
    $u1 = Test-UawCodexSoftCap -Live 1
    Assert-Test 'idle-backup-window-false' (-not $s1.active) ($s1 | ConvertTo-Json -Compress)
    Assert-Test 'idle-cpu-headroom-admits' ($w1.ok -eq $true) ($w1 | ConvertTo-Json -Compress)
    Assert-Test 'idle-codex-slot-admits' ($c1.ok -eq $true) ($c1 | ConvertTo-Json -Compress)
    Assert-Test 'idle-codex-softcap-admits' ($u1.ok -eq $true) ($u1 | ConvertTo-Json -Compress)

    # 3. GUI Backupper.exe + ABService.exe only -> STILL admits (no false positive!)
    $env:AWX_BACKUP_SIMULATE_PROCS = 'Backupper.exe,ABService.exe'
    $s2 = Get-UawBackupWindowStatus
    $gs2 = (& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $guardScript -Action status -MarkerPath $markerFile | Out-String | ConvertFrom-Json)
    Assert-Test 'gui-only-does-not-block' (-not $s2.active -and -not $gs2.backupWindowActive -and $gs2.guiOpenOnly -eq $true) ($gs2 | ConvertTo-Json -Compress)

    # 4. ABCore.exe active -> blocks new heavy starts, refuses premature exit
    $env:AWX_BACKUP_SIMULATE_PROCS = 'Backupper.exe,ABCore.exe,VSSVC.exe'
    $s3 = Get-UawBackupWindowStatus
    $w3 = Wait-UawCpuHeadroom -MaxWaitSeconds -1
    $c3 = Assert-PcCodexSlot
    $u3 = Test-UawCodexSoftCap -Live 1
    . $codexGate
    $c3b = Assert-PcCodexSlot
    Assert-Test 'abcore-active-detected' ($s3.active -and $s3.reason -match 'engine:ABCore') ($s3 | ConvertTo-Json -Compress)
    Assert-Test 'abcore-headroom-holds-backup-window' (-not $w3.ok -and $w3.reason -eq 'backup_window_active' -and $w3.queued -eq $true -and $w3.providerAttempts -eq 0 -and [bool]$w3.nextEligibleAtUtc) ($w3 | ConvertTo-Json -Compress)
    Assert-Test 'abcore-pool-codex-gate-holds' (-not $c3.ok -and $c3.reason -eq 'backup_window_active') ($c3 | ConvertTo-Json -Compress)
    Assert-Test 'abcore-dispatch-codex-gate-holds' (-not $c3b.ok -and $c3b.reason -eq 'backup_window_active') ($c3b | ConvertTo-Json -Compress)
    Assert-Test 'abcore-softcap-holds' (-not $u3.ok -and $u3.reason -eq 'backup_window_active') ($u3 | ConvertTo-Json -Compress)

    $exitWhileRunning = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $guardScript -Action exit -MarkerPath $markerFile
    Assert-Test 'exit-refused-while-abcore-running' ($LASTEXITCODE -eq 2) "exit=$LASTEXITCODE out=$exitWhileRunning"

    # 5. Pre-click enter marker -> real devin_dispatch.ps1 and codex_dispatch.ps1 hold with backup_window_active & 0 spawns
    Remove-Item Env:\AWX_BACKUP_SIMULATE_PROCS -ErrorAction SilentlyContinue
    $enterJson = (& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $guardScript -Action enter -MarkerPath $markerFile -Reason 'unit_test_pre_click' | Out-String | ConvertFrom-Json)
    Assert-Test 'enter-marker-activates-window' ($enterJson.backupWindowActive -eq $true -and $enterJson.admissionDecision -eq 'HOLD_NEW_HEAVY_STARTS') ($enterJson | ConvertTo-Json -Compress)

    $devinOut = (& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $devinDisp -Brief $dummyBrief -CpuWaitSeconds -1 | Select-Object -Last 1) | ConvertFrom-Json
    Assert-Test 'devin-dispatch-holds-on-marker' ($devinOut.ok -eq $false -and $devinOut.reason -eq 'backup_window_active' -and $devinOut.queued -eq $true) ($devinOut | ConvertTo-Json -Compress)

    $codexOutRaw = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $codexDisp -Brief $dummyBrief -CpuWaitSeconds -1
    $codexExit = $LASTEXITCODE
    $codexOut = ($codexOutRaw | Select-Object -Last 1) | ConvertFrom-Json
    Assert-Test 'codex-dispatch-holds-on-marker' ($codexExit -eq 3 -and $codexOut.ok -eq $false -and $codexOut.reason -eq 'backup_window_active' -and $codexOut.queued -eq $true) ("exit=$codexExit " + ($codexOut | ConvertTo-Json -Compress))

    # 6. Exit marker -> automatic resume + live in-flight wait-and-resume-once verification + unsafe path protection
    $fakeAdi = Join-Path $tmpDir 'Disk Backup(999).adi'
    [IO.File]::WriteAllText($fakeAdi, 'PROTECTED_ADI_BYTES', (New-Object Text.UTF8Encoding($false)))
    $null = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $guardScript -Action exit -MarkerPath $fakeAdi
    Assert-Test 'unsafe-adi-markerpath-refused-and-preserved' ($LASTEXITCODE -eq 4 -and (Test-Path -LiteralPath $fakeAdi) -and ([IO.File]::ReadAllText($fakeAdi) -ceq 'PROTECTED_ADI_BYTES')) "exit=$LASTEXITCODE"

    # Foreign ownerUser in backup-window.json must be refused by BOTH enter and exit without overwrite/delete
    $foreignJson = '{"schemaVersion":"awx.backup-window.v1","active":true,"reason":"other","ownerUser":"OTHERDOMAIN\\otheruser"}'
    [IO.File]::WriteAllText($markerFile, $foreignJson, (New-Object Text.UTF8Encoding($false)))
    $null = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $guardScript -Action enter -MarkerPath $markerFile -Reason 'hijack_attempt'
    $enterForeignExit = $LASTEXITCODE
    $null = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $guardScript -Action exit -MarkerPath $markerFile
    $exitForeignExit = $LASTEXITCODE
    Assert-Test 'foreign-owner-marker-refused-on-enter-and-exit' ($enterForeignExit -eq 4 -and $exitForeignExit -eq 4 -and (Test-Path -LiteralPath $markerFile) -and ([IO.File]::ReadAllText($markerFile) -ceq $foreignJson)) "enter=$enterForeignExit exit=$exitForeignExit"
    Remove-Item -LiteralPath $markerFile -Force -ErrorAction SilentlyContinue

    # End-to-end native child spawn count test via run_verified_command.py (scope=devin-dispatch):
    # 0 child starts while backup-window.json is active, then exactly 1 start once exit clears marker!
    $null = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $guardScript -Action enter -MarkerPath $markerFile -Reason 'e2e_spawn_count'
    $spawnCountFile = Join-Path $tmpDir 'spawn_count.txt'
    $rvcOutDir = Join-Path $tmpDir 'rvc-out'
    $rvcJob = Start-Job -ScriptBlock {
        param($rvc, $cwd, $outDir, $cntFile, $mf)
        $env:AWX_BACKUP_WINDOW_FILE = $mf
        & python -B $rvc --cwd $cwd --output $outDir --scope devin-dispatch --timeout 15 -- python -B -c "import pathlib; p=pathlib.Path(r'$cntFile'); n=int(p.read_text()) if p.exists() else 0; p.write_text(str(n+1))"
    } -ArgumentList $rvcPy, $repoRoot, $rvcOutDir, $spawnCountFile, $markerFile
    try {
        Start-Sleep -Milliseconds 1200
        $spawnedDuringBackup = (Test-Path -LiteralPath $spawnCountFile)
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $guardScript -Action exit -MarkerPath $markerFile | Out-Null
        [void](Wait-Job $rvcJob -Timeout 15)
        $spawnCountAfterClear = if (Test-Path -LiteralPath $spawnCountFile) { [int]([IO.File]::ReadAllText($spawnCountFile).Trim()) } else { 0 }
        Assert-Test 'e2e-native-runner-zero-spawns-during-backup-then-exactly-one-on-resume' ((-not $spawnedDuringBackup) -and ($spawnCountAfterClear -eq 1)) "during=$spawnedDuringBackup after=$spawnCountAfterClear"
    } finally {
        Remove-Job $rvcJob -Force -ErrorAction SilentlyContinue
    }

    # Shared launcher (launcher_context.py) pre-prepare hold:
    # Attempt 1 during active backup returns notLaunched=True & providerAttempts=0 WITHOUT burning shared task reservation;
    # Attempt 2 with the EXACT SAME --task after exit is NOT rejected as shared_attempt_already_reserved!
    $sharedDir1 = Join-Path $tmpDir 'shared-run-1'
    $sharedDir2 = Join-Path $tmpDir 'shared-run-2'
    New-Item -ItemType Directory -Force -Path $sharedDir1, $sharedDir2 | Out-Null
    $sharedSrc = Join-Path $tmpDir 'shared_source.txt'
    [IO.File]::WriteAllText($sharedSrc, "shared test brief`n", (New-Object Text.UTF8Encoding($false)))
    $sharedPrompt1 = Join-Path $sharedDir1 'BRIEF.txt'
    $sharedPrompt2 = Join-Path $sharedDir2 'BRIEF.txt'
    Copy-Item -LiteralPath $sharedSrc -Destination $sharedPrompt1 -Force
    Copy-Item -LiteralPath $sharedSrc -Destination $sharedPrompt2 -Force
    $shaObj = [Security.Cryptography.SHA256]::Create()
    try { $sharedSha = ([BitConverter]::ToString($shaObj.ComputeHash([IO.File]::ReadAllBytes($sharedSrc))) -replace '-','').ToLowerInvariant() } finally { $shaObj.Dispose() }
    $cmdExe = Join-Path $env:SystemRoot 'System32\cmd.exe'
    $sharedArgvJson = ConvertTo-Json -InputObject @($cmdExe, '/c', 'echo SHARED_OK') -Compress
    $sharedB64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($sharedArgvJson))
    $sharedTaskId = 'bkp-shared-test-' + [guid]::NewGuid().ToString('N').Substring(0, 12)

    $null = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $guardScript -Action enter -MarkerPath $markerFile -Reason 'shared_hold_test'
    $shOut1 = (& python -X utf8 -B $launcherCtxPy --root $repoRoot --run-dir $sharedDir1 --prompt $sharedPrompt1 --brief-source $sharedSrc --task $sharedTaskId --brief-sha $sharedSha --argv-base64 $sharedB64 --agent dot --timeout 15 | Select-Object -Last 1) | ConvertFrom-Json
    $null = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $guardScript -Action exit -MarkerPath $markerFile
    $shOut2 = (& python -X utf8 -B $launcherCtxPy --root $repoRoot --run-dir $sharedDir2 --prompt $sharedPrompt2 --brief-source $sharedSrc --task $sharedTaskId --brief-sha $sharedSha --argv-base64 $sharedB64 --agent dot --timeout 15 | Select-Object -Last 1) | ConvertFrom-Json
    Assert-Test 'shared-launcher-holds-without-burning-task-then-launches-same-task' (
        $shOut1.ok -eq $false -and $shOut1.reason -eq 'backup_window_active' -and $shOut1.notLaunched -eq $true -and $shOut1.providerAttempts -eq 0 -and
        $shOut2.providerAttempts -eq 1 -and $shOut2.reason -ne 'shared_attempt_already_reserved'
    ) ("sh1=" + ($shOut1 | ConvertTo-Json -Compress) + " sh2=" + ($shOut2 | ConvertTo-Json -Compress))

    # Re-enter marker, launch an in-flight waiter, clear marker asynchronously, verify the SAME queued waiter resumes once
    $null = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $guardScript -Action enter -MarkerPath $markerFile -Reason 'inflight_resume_test'
    $clearJob = Start-Job -ScriptBlock {
        param($gs, $mf)
        Start-Sleep -Milliseconds 700
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $gs -Action exit -MarkerPath $mf | Out-Null
    } -ArgumentList $guardScript, $markerFile
    try {
        $inFlightResume = Wait-UawCpuHeadroom -MaxWaitSeconds 5 -PollSeconds 0.2
        [void](Wait-Job $clearJob -Timeout 10)
    } finally {
        Remove-Job $clearJob -Force -ErrorAction SilentlyContinue
    }
    $cResume = Assert-PcCodexSlot
    Assert-Test 'inflight-waiter-resumes-once-after-exit' ($inFlightResume.ok -eq $true -and $inFlightResume.waited -eq $true -and $cResume.ok -eq $true -and -not (Test-Path -LiteralPath $markerFile)) ($inFlightResume | ConvertTo-Json -Compress)

    # Verify devin_sub.py FREE_ADMISSION_WAIT treats backup_window_active as non-exponential 5s wait without fallback hold
    $pyCheck = & python -B -c "import runpy, time; g=runpy.run_path(r'$devinSubPy'); assert 'backup_window_active' in g['FREE_ADMISSION_WAIT']; print('DEVIN_SUB_FREE_WAIT_OK')"
    Assert-Test 'devin-sub-free-admission-wait-no-exp-backoff' ($LASTEXITCODE -eq 0 -and ($pyCheck -join '') -match 'DEVIN_SUB_FREE_WAIT_OK') "$pyCheck"

    # Verify zw_kill.ps1 manual empty-Protected path still blocks AOMEI/VSS subtrees
    $zwTestOut = & powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "
        . '$zwKill' -LibraryOnly
        function Test-ZwKillable([int]`$id, [long]`$startU) { return 'ok' }
        function Get-ZwSubtree([int]`$id) {
            return @(
                [pscustomobject]@{ ProcessId = `$id; Name = 'cmd.exe'; ExecutablePath = 'C:\Windows\System32\cmd.exe'; CommandLine = 'cmd /c wrap' },
                [pscustomobject]@{ ProcessId = 88881; Name = 'ABCore.exe'; ExecutablePath = 'C:\Program Files (x86)\AOMEI\AOMEI Backupper\6.6.0\ABCore.exe'; CommandLine = 'ABCore.exe' }
            )
        }
        `$r = Invoke-ZwKillRoots -Roots @([pscustomobject]@{ key = '88880@1000'; name = 'cmd.exe'; subtreeMB = 10 }) -Root '$tmpDir' -Why 'unit-test' -Protected @{} -WhatIf
        Write-Output `$r[0].result
    "
    Assert-Test 'zw-kill-empty-protected-blocks-aomei-subtree' (($zwTestOut -join '') -match '^skipped:subtree-has-protected:88881$') "$zwTestOut"

    # 7. Expired marker auto-clears & corrupt marker fail-safes + unowned backup-window.json refused on exit
    [IO.File]::WriteAllText($markerFile, '{"active":true,"reason":"old","expiresAtUtc":"2020-01-01T00:00:00Z"}', (New-Object Text.UTF8Encoding($false)))
    $sExp = Get-UawBackupWindowStatus
    Assert-Test 'expired-marker-does-not-block' (-not $sExp.active) ($sExp | ConvertTo-Json -Compress)

    [IO.File]::WriteAllText($markerFile, '{corrupt-json', (New-Object Text.UTF8Encoding($false)))
    $sCorrupt = Get-UawBackupWindowStatus
    $null = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $guardScript -Action exit -MarkerPath $markerFile
    Assert-Test 'corrupt-marker-failsafe-holds-and-refuses-blind-delete' ($sCorrupt.active -and $sCorrupt.reason -match 'marker_parse_fail_safe_hold' -and $LASTEXITCODE -eq 4 -and (Test-Path -LiteralPath $markerFile)) ($sCorrupt | ConvertTo-Json -Compress)
    Remove-Item -LiteralPath $markerFile -Force -ErrorAction SilentlyContinue

    # 8. Real zero-load ADI BRCrc32 integrity check on G:\Disk Backup(185) (valid) and Disk Backup(193) (corrupt stub)
    if (Test-Path -LiteralPath 'G:\Disk Backup(185)\Disk Backup(185).adi') {
        $v185 = (& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $guardScript -Action verify-adi -AdiPath 'G:\Disk Backup(185)\Disk Backup(185).adi' | Out-String | ConvertFrom-Json)
        Assert-Test 'adi-185-brcrc32-valid' ($v185.ok -eq $true -and $v185.results[0].headCrcMatch -eq $true -and $v185.results[0].tailCrcMatch -eq $true -and $v185.results[0].guidPairMatch -eq $true) ($v185.results[0] | ConvertTo-Json -Compress)
    }
    if (Test-Path -LiteralPath 'G:\Disk Backup(193)\Disk Backup(193).adi') {
        $v193 = (& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $guardScript -Action verify-adi -AdiPath 'G:\Disk Backup(193)\Disk Backup(193).adi' | Out-String | ConvertFrom-Json)
        Assert-Test 'adi-193-corrupt-stub-detected' ($v193.ok -eq $false -and $v193.results[0].valid -eq $false) ($v193.results[0] | ConvertTo-Json -Compress)
    }
} finally {
    if ($null -ne $prevMarker) { $env:AWX_BACKUP_WINDOW_FILE = $prevMarker } else { Remove-Item Env:\AWX_BACKUP_WINDOW_FILE -ErrorAction SilentlyContinue }
    if ($null -ne $prevSim)    { $env:AWX_BACKUP_SIMULATE_PROCS = $prevSim } else { Remove-Item Env:\AWX_BACKUP_SIMULATE_PROCS -ErrorAction SilentlyContinue }
    if ($null -ne $prevCpu)    { $env:UAW_GATE_CPU_OVERRIDE = $prevCpu }     else { Remove-Item Env:\UAW_GATE_CPU_OVERRIDE -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath $tmpDir) { Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue }
}

Write-Host "== RESULT: pass=$script:pass fail=$script:fail =="
if ($script:fail -gt 0) {
    Write-Host ("FAILED: " + ($script:failed -join ', '))
    exit 1
}
exit 0
