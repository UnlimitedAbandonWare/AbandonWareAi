#requires -Version 5.1
<#
.SYNOPSIS
  'Demo1-StaleProcReaper' 사용자 권한 예약 작업 등록/제거.
.DESCRIPTION
  기본: 로그온 시 시작 + 5분 반복, 사용자 권한(RunLevel Limited, 관리자 불필요),
  창 숨김, 배터리 조건 무시, 이미 실행 중이면 새 인스턴스 건너뜀(IgnoreNew).
  실행 본체: powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden
             -File <root>\scripts\stale_proc_reaper.ps1 -Tick -ReapTracked
  tracked30은 30분 호환 모드, tick30은 관찰 전용, apply10h는 명시적으로 선택할 때만 사용.
  -Uninstall 로 제거. -WhatIf 는 계획만 출력.
#>
[CmdletBinding()]
param(
    [switch]$Uninstall,
    [switch]$Restore,
    [switch]$WhatIf,
    [ValidateSet('tracked5', 'tracked30', 'tick30', 'apply10h')]
    [string]$Profile = 'tracked5',
    [string]$TaskName = 'Demo1-StaleProcReaper',
    [string]$Root = ''
)
$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($Root)) { $Root = Split-Path -Parent $PSScriptRoot }
$rootPath = [IO.Path]::GetFullPath($Root)
$script = Join-Path $rootPath 'scripts\stale_proc_reaper.ps1'
if (-not (Test-Path -LiteralPath $script)) { Write-Error "reaper not found: $script"; exit 2 }

if ($Uninstall) {
    $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $t) { Write-Output "NOT_INSTALLED $TaskName"; exit 0 }
    if ($WhatIf) { Write-Output "WHATIF uninstall $TaskName"; exit 0 }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Output "UNINSTALLED $TaskName"; exit 0
}

if ($Restore) {
    # 최근 백업 xml 로 원래 작업 복원
    $bak = Get-ChildItem -LiteralPath (Join-Path $rootPath 'var\stale-proc-reaper') -Filter 'task-backup-*.xml' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
    if (-not $bak) { Write-Output "RESTORE-FAIL no backup xml"; exit 2 }
    $backupXml = Get-Content -LiteralPath $bak.FullName -Raw
    $backupAction = @(([xml]$backupXml).Task.Actions.Exec)
    $safeArgs = '^-NoProfile(?: -NonInteractive)? -ExecutionPolicy Bypass -WindowStyle Hidden -File "' +
        [regex]::Escape($script) + '" -Tick(?: -ReapTracked)?$'
    if ($backupAction.Count -ne 1 -or $backupAction[0].Command -ine 'powershell.exe' -or
        $backupAction[0].WorkingDirectory -ine $rootPath -or $backupAction[0].Arguments -notmatch $safeArgs) {
        Write-Output 'RESTORE-FAIL backup is not an observation or tracked-only task'; exit 2
    }
    if ($WhatIf) { Write-Output "WHATIF restore $TaskName from $($bak.Name)"; exit 0 }
    Register-ScheduledTask -TaskName $TaskName -Xml $backupXml -Force | Out-Null
    Write-Output "RESTORED $TaskName from $($bak.Name)"; exit 0
}

if ($Profile -in 'tracked5','tracked30','tick30') {
    $minutes = if ($Profile -eq 'tracked5') { 5 } else { 30 }
    $trackedArg = if ($Profile -ne 'tick30') { ' -ReapTracked' } else { '' }
    $arg = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}" -Tick{1}' -f $script, $trackedArg
    if ($WhatIf) { Write-Output "WHATIF install $TaskName profile=$Profile trigger=Once+PT${minutes}M+AtLogOn action=powershell.exe $arg"; exit 0 }
    $bakDir = Join-Path $rootPath 'var\stale-proc-reaper'
    if (-not (Test-Path -LiteralPath $bakDir)) { New-Item -ItemType Directory -Path $bakDir -Force | Out-Null }
    $cur = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($cur) {
        $bakXml = Join-Path $bakDir ("task-backup-{0}.xml" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
        Export-ScheduledTask -TaskName $TaskName | Set-Content -LiteralPath $bakXml -Encoding Unicode
        Write-Output "BACKUP $bakXml"
    }
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arg -WorkingDirectory $rootPath
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $t1 = New-ScheduledTaskTrigger -AtLogOn -User $user
    $t2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes $minutes)
    $settings = New-ScheduledTaskSettingsSet -Hidden `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 20) `
        -StartWhenAvailable
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($t1, $t2) -Settings $settings -Principal $principal -Description "demo-1 $minutes-minute stale-proc $Profile" -Force | Out-Null
    $check = Get-ScheduledTask -TaskName $TaskName
    $rep = ($check.Triggers | Where-Object { $_.Repetition.Interval }).Repetition.Interval | Select-Object -First 1
    Write-Output ("INSTALLED {0} profile={1} state={2} rep={3} runlevel={4} action={5}" -f $TaskName, $Profile, $check.State, $rep, $check.Principal.RunLevel, $check.Actions[0].Arguments)
    exit 0
}

$arg = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}" -Apply' -f $script
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arg -WorkingDirectory $rootPath
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
# 10시간 반복 — Duration 미지정 = 무기한
$rep = (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Hours 10)).Repetition
$trigger.Repetition = $rep
$settings = New-ScheduledTaskSettingsSet -Hidden `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2) `
    -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

if ($WhatIf) {
    Write-Output "WHATIF install $TaskName user=$env:USERDOMAIN\$env:USERNAME runlevel=Limited trigger=AtLogOn+PT10H action=powershell.exe $arg"
    exit 0
}
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description 'demo-1 10~20h 잔여 프로세스·기록 자동 정리 (scripts\stale_proc_reaper.ps1 -Apply)' -Force | Out-Null
$check = Get-ScheduledTask -TaskName $TaskName
$tinfo = $check.Triggers[0]
Write-Output ("INSTALLED {0} state={1} trigger={2} rep={3} runlevel={4}" -f $TaskName, $check.State, $tinfo.CimClass.CimClassName, $tinfo.Repetition.Interval, $check.Principal.RunLevel)
exit 0
