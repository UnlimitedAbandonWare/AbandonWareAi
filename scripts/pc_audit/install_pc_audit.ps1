#requires -Version 5.1
<#
.SYNOPSIS
  Install / status / uninstall the DEMO1PcAudit, DEMO1PcJanitor, DEMO1PcDigest timer tasks.
.DESCRIPTION
  Same pattern as mouse-nudge / stale-proc-reaper: user-level registration
  (RunLevel Limited, no admin), time-triggered short runs that exit (nothing
  resident). MultipleInstances=IgnoreNew.
    - audit   : every 30 min (Once + 30min repetition, duration 3650d ~ indefinite)
    - janitor : daily 04:17, StartWhenAvailable
    - digest  : daily 23:47
  If registration is denied, no elevation is attempted; an admin command block
  is written to var\pc-audit\ADMIN_INSTALL.txt instead.
#>
[CmdletBinding()]
param(
    [ValidateSet('install', 'status', 'uninstall')]
    [string]$Action = 'status',
    [string]$Root = ''
)
$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($Root)) { $Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
$rootPath = [IO.Path]::GetFullPath($Root)
$outDir = Join-Path $rootPath 'var\pc-audit'
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

$TaskAudit = 'DEMO1PcAudit'
$TaskJanitor = 'DEMO1PcJanitor'
$TaskDigest = 'DEMO1PcDigest'
$TaskNames = @($TaskAudit, $TaskJanitor, $TaskDigest)

function Resolve-Pythonw {
    $py = (Get-Command python.exe -ErrorAction SilentlyContinue)
    if (-not $py) { return $null }
    $pyw = Join-Path (Split-Path -Parent $py.Source) 'pythonw.exe'
    if (Test-Path $pyw) { return $pyw }
    $pyw2 = $py.Source -replace 'python\.exe$', 'pythonw.exe'
    if (Test-Path $pyw2) { return $pyw2 }
    return $py.Source  # fallback: python.exe (task window is hidden anyway)
}

function New-PyAction([string]$script, [string]$extraArgs) {
    $pyw = Resolve-Pythonw
    if (-not $pyw) { throw 'python.exe not found on PATH' }
    $arg = '-B "{0}" --root "{1}" {2}' -f (Join-Path $rootPath $script), $rootPath, $extraArgs
    return New-ScheduledTaskAction -Execute $pyw -Argument $arg.Trim() -WorkingDirectory $rootPath
}

function Get-PcSettings([int]$hours) {
    $s = New-ScheduledTaskSettingsSet -Hidden -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -MultipleInstances IgnoreNew -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours $hours)
    try { $s.Priority = 9 } catch {}  # BelowNormal when supported (light I/O)
    return $s
}

function Write-AdminInstall([string]$reason) {
    $pyw = Resolve-Pythonw
    $lines = @()
    $lines += '# DEMO1 PC AUDIT - run this block in an elevated PowerShell (fallback path for denied registration)'
    $lines += '# reason: ' + $reason
    $lines += '$root = ''{0}''' -f $rootPath
    $lines += '$py  = ''{0}''' -f $pyw
    $lines += '$a1 = New-ScheduledTaskAction -Execute $py -Argument ''-B "$root\scripts\pc_audit\audit.py" --root "$root"'' -WorkingDirectory $root'
    $lines += '$a2 = New-ScheduledTaskAction -Execute $py -Argument ''-B "$root\scripts\pc_audit\janitor.py" --root "$root"'' -WorkingDirectory $root'
    $lines += '$a3 = New-ScheduledTaskAction -Execute $py -Argument ''-B "$root\scripts\pc_audit\audit.py" --root "$root" --digest-only'' -WorkingDirectory $root'
    $lines += '$t1 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes 30) -RepetitionDuration (New-TimeSpan -Days 3650)'
    $lines += '$t2 = New-ScheduledTaskTrigger -Daily -At 04:17'
    $lines += '$t3 = New-ScheduledTaskTrigger -Daily -At 23:47'
    $lines += '$s  = New-ScheduledTaskSettingsSet -Hidden -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -StartWhenAvailable'
    $lines += '$p  = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited'
    $lines += 'Register-ScheduledTask -TaskName DEMO1PcAudit   -Action $a1 -Trigger $t1 -Settings $s -Principal $p -Force'
    $lines += 'Register-ScheduledTask -TaskName DEMO1PcJanitor -Action $a2 -Trigger $t2 -Settings $s -Principal $p -Force'
    $lines += 'Register-ScheduledTask -TaskName DEMO1PcDigest  -Action $a3 -Trigger $t3 -Settings $s -Principal $p -Force'
    $path = Join-Path $outDir 'ADMIN_INSTALL.txt'
    [IO.File]::WriteAllText($path, ($lines -join "`r`n"), [Text.UTF8Encoding]::new($false))
    return $path
}

if ($Action -eq 'uninstall') {
    foreach ($n in $TaskNames) {
        $t = Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue
        if ($t) { Unregister-ScheduledTask -TaskName $n -Confirm:$false; Write-Output "UNINSTALLED $n" }
        else { Write-Output "NOT_INSTALLED $n" }
    }
    exit 0
}

if ($Action -eq 'status') {
    foreach ($n in $TaskNames) {
        $t = Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue
        if (-not $t) { Write-Output "$n : NOT_INSTALLED"; continue }
        $i = Get-ScheduledTaskInfo -TaskName $n
        Write-Output ("{0} : state={1} lastRun={2} lastResult=0x{3:X8} nextRun={4}" -f `
            $n, $t.State, $i.LastRunTime, $i.LastTaskResult, $i.NextRunTime)
    }
    $latest = Join-Path $outDir 'latest.json'
    if (Test-Path $latest) {
        Write-Output ("latest.json: {0}" -f (Get-Item $latest).LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss'))
    } else { Write-Output 'latest.json: none' }
    # timer-run evidence: today runs-*.jsonl record count + last two rows
    $runs = Get-ChildItem $outDir -Filter 'runs-*.jsonl' -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($runs) {
        $tail = Get-Content $runs.FullName -Tail 2
        Write-Output ("runLog: {0} lines={1}" -f $runs.Name, (Get-Content $runs.FullName).Count)
        foreach ($l in $tail) { Write-Output ("  last: {0}" -f $l.Substring(0, [Math]::Min(160, $l.Length))) }
    } else { Write-Output 'runLog: none' }
    exit 0
}

# install
try {
    $actAudit = New-PyAction 'scripts\pc_audit\audit.py' ''
    $actJan = New-PyAction 'scripts\pc_audit\janitor.py' ''
    $actDigest = New-PyAction 'scripts\pc_audit\audit.py' '--digest-only'

    $trgAudit = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) `
        -RepetitionInterval (New-TimeSpan -Minutes 30) -RepetitionDuration (New-TimeSpan -Days 3650)
    $trgJan = New-ScheduledTaskTrigger -Daily -At '04:17'
    $trgDigest = New-ScheduledTaskTrigger -Daily -At '23:47'
    $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
        -LogonType Interactive -RunLevel Limited

    Register-ScheduledTask -TaskName $TaskAudit -Action $actAudit -Trigger $trgAudit `
        -Settings (Get-PcSettings 1) -Principal $principal -Force `
        -Description 'pc_audit 30min audit (audit.py). non-resident, IgnoreNew' | Out-Null
    Register-ScheduledTask -TaskName $TaskJanitor -Action $actJan -Trigger $trgJan `
        -Settings (Get-PcSettings 4) -Principal $principal -Force `
        -Description 'pc_audit janitor 04:17 (janitor.py). archive-move, dry-run gate' | Out-Null
    Register-ScheduledTask -TaskName $TaskDigest -Action $actDigest -Trigger $trgDigest `
        -Settings (Get-PcSettings 1) -Principal $principal -Force `
        -Description 'pc_audit daily digest 23:47' | Out-Null
} catch {
    $p = Write-AdminInstall $_.Exception.Message
    Write-Output "INSTALL_DENIED -> ADMIN_INSTALL.txt written: $p"
    exit 3
}

# install-meta: janitor dry-run anchor date - preserve FIRST install time (never reset on reinstall)
$metaPath = Join-Path $outDir 'install-meta.json'
if (-not (Test-Path $metaPath)) {
    [IO.File]::WriteAllText($metaPath,
        ('{{"installedAt":"{0}"}}' -f (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz')),
        [Text.UTF8Encoding]::new($false))
}
foreach ($n in $TaskNames) {
    $t = Get-ScheduledTask -TaskName $n
    $i = Get-ScheduledTaskInfo -TaskName $n
    Write-Output ("INSTALLED {0} state={1} nextRun={2} runlevel={3}" -f $n, $t.State, $i.NextRunTime, $t.Principal.RunLevel)
}
exit 0
