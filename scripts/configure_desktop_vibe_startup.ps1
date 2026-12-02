#Requires -Version 5.1
[CmdletBinding()]
param([ValidateSet('Plan','Install','Status','Rollback')][string]$Action = 'Plan')

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$stateDir = Join-Path $root 'var\desktop-vibe-startup'
$backup = Join-Path $stateDir 'before-20261127'
$appStartup = Join-Path $env:LOCALAPPDATA 'AbandonWareAI\startup'
$launcher = Join-Path $appStartup 'Start-Demo1ExistingService.ps1'
$duplicate = Join-Path ([Environment]::GetFolderPath('Startup')) 'Demo1-CoreServicesAutostart.cmd'
$scriptHash = 'D2680313EAC0D7C9256CE25F46C5DC525684B50EBCF1F37221597532B82901F5'
$duplicateHash = '60E6E7471A3D1A1245D1860B61A0CE218DDE6CABFAB379EEC08BF3F86C871FCC'
$proxy = 'Demo1-ExistingService-AtLogon'
$main = 'AWX-G2-Main-Recovery'
$manager = Join-Path $root 'run\g2-runtime\manage.py'
$worker = Join-Path $PSScriptRoot 'desktop_vibe_recovery.py'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$windowsShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$python = Join-Path $env:LOCALAPPDATA 'hermes\hermes-agent\venv\Scripts\python.exe'

function Get-WindowlessPython {
    # The virtual environment's pythonw.exe can be a console-subsystem shim.
    $base = & $python -I -B -c 'import sys; print(sys.base_prefix)'
    if ($LASTEXITCODE -ne 0 -or -not ($base -is [string]) -or -not [IO.Path]::IsPathRooted($base)) {
        throw 'python-base-unavailable'
    }
    $exe = Join-Path $base 'pythonw.exe'
    $reader = [IO.BinaryReader]::new([IO.File]::OpenRead($exe))
    try {
        [void]$reader.BaseStream.Seek(60, [IO.SeekOrigin]::Begin)
        $peOffset = $reader.ReadUInt32()
        [void]$reader.BaseStream.Seek($peOffset, [IO.SeekOrigin]::Begin)
        if ($reader.ReadUInt32() -ne 0x4550) { throw 'pythonw-pe-signature-invalid' }
        [void]$reader.BaseStream.Seek($peOffset + 92, [IO.SeekOrigin]::Begin)
        if ($reader.ReadUInt16() -ne 2) { throw 'pythonw-console-subsystem-refused' }
    } finally {
        $reader.Dispose()
    }
    return $exe
}
$pythonw = Get-WindowlessPython

function Get-HashOrEmpty([string]$Path) {
    if (Test-Path -LiteralPath $Path -PathType Leaf) {
        return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    }
    return ''
}

function Assert-PlainPath([string]$Path) {
    for ($at = $Path; $at; $at = Split-Path -Parent $at) {
        if (Test-Path -LiteralPath $at) {
            if ((Get-Item -LiteralPath $at -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw 'reparse-point-refused'
            }
        }
    }
}

function Get-OwnedTask([string]$Name) {
    $task = Get-ScheduledTask -TaskPath '\' -TaskName $Name
    $principal = $task.Principal
    $sid = if ($principal.UserId -like 'S-1-*') {
        $principal.UserId
    } else {
        [Security.Principal.NTAccount]::new($principal.UserId).Translate(
            [Security.Principal.SecurityIdentifier]).Value
    }
    if ($sid -ne $identity.User.Value -or $principal.LogonType -ne 'Interactive' -or
        $principal.RunLevel -ne 'Limited' -or $task.Settings.MultipleInstances -ne 'IgnoreNew' -or
        @($task.Actions).Count -ne 1) { throw "task-owner-mismatch $Name" }
    return $task
}

function Get-TaskMode($Task, [string]$Role) {
    $current = $Task.Actions[0]
    if ($current.Execute -ieq $pythonw -and
        $current.Arguments -ceq ('-B "{0}" {1}' -f $worker, $Role) -and
        $current.WorkingDirectory -ieq $root) { return 'managed' }
    if ($Role -eq 'proxy' -and $current.Execute -ieq $windowsShell -and
        $current.Arguments -ceq ('-NoProfile -NonInteractive -WindowStyle Hidden -File "{0}"' -f $launcher) -and
        $current.WorkingDirectory -ieq $appStartup) { return 'original' }
    if ($Role -eq 'main' -and $current.Execute -ieq $python -and
        $current.Arguments -ceq ('-B "{0}" ensure' -f $manager) -and
        $current.WorkingDirectory -ieq $root) { return 'original' }
    throw "task-action-mismatch $Role"
}

function Get-ProxyLauncherText([string]$Path) {
    $source = [IO.File]::ReadAllText($Path)
    $newline = if ($source.Contains("`r`n")) { "`r`n" } else { "`n" }
    $anchor = '(?m)^    \$occupied = @\(Get-NetTCPConnection -State Listen[^\r\n]+'
    if ([regex]::Matches($source, $anchor).Count -ne 1) { throw 'proxy-launcher-anchor-mismatch' }
    $gate = @(
        '    if ($ProxyOnly) {'
        "        Note 'Caddy is ready; managed main is independent'"
        '        exit 0'
        '    }'
    ) -join $newline
    $candidate = ('param([switch]$ProxyOnly)' + $newline + [regex]::Replace(
        $source, $anchor, { param($m) $gate + $newline + $m.Value }))
    $parseErrors = $null
    [void][Management.Automation.Language.Parser]::ParseInput($candidate, [ref]$null, [ref]$parseErrors)
    if ($parseErrors) { throw 'proxy-launcher-parse-failed' }
    return $candidate
}

function Get-BaselineTaskXml([string]$Name) {
    $xmlPath = Join-Path $backup "$Name.xml"
    Assert-PlainPath $xmlPath
    [xml]$xml = Get-Content -LiteralPath $xmlPath -Raw
    $exec = $xml.Task.Actions.Exec
    $principal = $xml.Task.Principals.Principal
    $runLevel = $principal.SelectSingleNode("*[local-name()='RunLevel']")
    $validProxy = $Name -eq $proxy -and $exec.Command -ieq $windowsShell -and
        $exec.Arguments -ceq ('-NoProfile -NonInteractive -WindowStyle Hidden -File "{0}"' -f $launcher) -and
        $exec.WorkingDirectory -ieq $appStartup
    $validMain = $Name -eq $main -and $exec.Command -ieq $python -and
        $exec.Arguments -ceq ('-B "{0}" ensure' -f $manager) -and $exec.WorkingDirectory -ieq $root
    if ((-not $validProxy -and -not $validMain) -or $principal.UserId -ne $identity.User.Value -or
        $principal.LogonType -ne 'InteractiveToken' -or ($runLevel -and $runLevel.InnerText -ne 'LeastPrivilege')) {
        throw 'task-backup-identity-mismatch'
    }
    return $xml
}

function Restore-Baseline {
    $original = Join-Path $backup 'Start-Demo1ExistingService.ps1'
    $savedDuplicate = Join-Path $backup 'Demo1-CoreServicesAutostart.cmd'
    Assert-PlainPath $original
    Assert-PlainPath $savedDuplicate
    if ((Get-HashOrEmpty $original) -ne $scriptHash) { throw 'rollback-launcher-backup-mismatch' }
    $current = [IO.File]::ReadAllText($launcher)
    if ((Get-HashOrEmpty $launcher) -ne $scriptHash -and $current -cne (Get-ProxyLauncherText $original)) {
        throw 'rollback-launcher-drift'
    }
    if (Test-Path -LiteralPath $savedDuplicate) {
        if ((Get-HashOrEmpty $savedDuplicate) -ne $duplicateHash -or (Test-Path -LiteralPath $duplicate)) {
            throw 'rollback-startup-entry-conflict'
        }
    }
    $snapshots = @{}
    foreach ($name in @($proxy, $main)) { $snapshots[$name] = Get-BaselineTaskXml $name }
    foreach ($name in @($proxy, $main)) {
        $role = if ($name -eq $proxy) { 'proxy' } else { 'main' }
        if ((Get-TaskMode (Get-OwnedTask $name) $role) -eq 'managed') {
            Register-ScheduledTask -TaskPath '\' -TaskName $name -Xml $snapshots[$name].OuterXml -Force | Out-Null
        }
    }
    Copy-Item -LiteralPath $original -Destination $launcher -Force
    if (Test-Path -LiteralPath $savedDuplicate) {
        [IO.File]::Move($savedDuplicate, $duplicate)
    }
    Write-Output 'ROLLED_BACK'
}

function Get-InstalledTaskXml([string]$Name) {
    $xml = Get-BaselineTaskXml $Name
    $role = if ($Name -eq $proxy) { 'proxy' } else { 'main' }
    $exec = $xml.Task.Actions.Exec
    $exec.SelectSingleNode("*[local-name()='Command']").InnerText = [string]$pythonw
    $exec.SelectSingleNode("*[local-name()='Arguments']").InnerText = ('-B "{0}" {1}' -f $worker, $role)
    $exec.SelectSingleNode("*[local-name()='WorkingDirectory']").InnerText = [string]$root
    if ($role -eq 'proxy') {
        # Reuse the exact repetition schema that is already registered for main.
        $existingMain = Get-BaselineTaskXml $main
        $timer = $xml.ImportNode($existingMain.Task.Triggers.TimeTrigger, $true)
        $timer.SelectSingleNode("*[local-name()='StartBoundary']").InnerText = (Get-Date).AddMinutes(1).ToString('yyyy-MM-ddTHH:mm:ss')
        [void]$xml.Task.Triggers.AppendChild($timer)
        $settings = $xml.ImportNode($existingMain.Task.Settings, $true)
        $settings.SelectSingleNode("*[local-name()='ExecutionTimeLimit']").InnerText = 'PT3M'
        [void]$xml.Task.ReplaceChild($settings, $xml.Task.Settings)
    }
    return $xml
}

foreach ($path in @($root, $appStartup, $launcher, $duplicate, $backup, $worker)) { Assert-PlainPath $path }
$proxyTask = Get-OwnedTask $proxy
$mainTask = Get-OwnedTask $main
$proxyMode = Get-TaskMode $proxyTask 'proxy'
$mainMode = Get-TaskMode $mainTask 'main'

if ($Action -in 'Plan','Status') {
    [pscustomobject]@{
        action = $Action
        proxy = $proxyMode
        proxyEnabled = $proxyTask.Settings.Enabled
        main = $mainMode
        mainEnabled = $mainTask.Settings.Enabled
        workerPresent = Test-Path -LiteralPath $worker -PathType Leaf
        duplicateStartup = (Get-HashOrEmpty $duplicate) -eq $duplicateHash
        rollbackPresent = Test-Path -LiteralPath $backup -PathType Container
    } | ConvertTo-Json -Compress
    exit 0
}
if ($Action -eq 'Rollback') { Restore-Baseline; exit 0 }
if ($proxyMode -eq 'managed' -and $mainMode -eq 'managed' -and -not (Test-Path -LiteralPath $duplicate) -and
    (Get-HashOrEmpty (Join-Path $backup 'Demo1-CoreServicesAutostart.cmd')) -eq $duplicateHash -and
    [IO.File]::ReadAllText($launcher) -ceq (Get-ProxyLauncherText (Join-Path $backup 'Start-Demo1ExistingService.ps1'))) {
    Write-Output 'ALREADY_INSTALLED'
    exit 0
}
if ($proxyMode -ne 'original' -or $mainMode -ne 'original' -or
    -not $proxyTask.Settings.Enabled -or -not $mainTask.Settings.Enabled -or
    -not (Test-Path -LiteralPath $worker -PathType Leaf) -or
    -not (Test-Path -LiteralPath (Join-Path $root 'run\g2-runtime\current.json') -PathType Leaf) -or
    (Get-HashOrEmpty $launcher) -ne $scriptHash -or (Get-HashOrEmpty $duplicate) -ne $duplicateHash) {
    throw 'startup-preimage-mismatch'
}

if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) { throw 'pythonw-missing' }
$candidate = Get-ProxyLauncherText $launcher
$logon = @($proxyTask.Triggers | Where-Object { $_.CimClass.CimClassName -eq 'MSFT_TaskLogonTrigger' })
if ($logon.Count -ne 1 -or @($proxyTask.Triggers).Count -ne 1) { throw 'proxy-trigger-drift' }
if (-not (Test-Path -LiteralPath $backup)) { [void][IO.Directory]::CreateDirectory($backup) }
$savedLauncher = Join-Path $backup 'Start-Demo1ExistingService.ps1'
if (-not (Test-Path -LiteralPath $savedLauncher)) {
    [IO.File]::Copy($launcher, $savedLauncher)
}
if ((Get-HashOrEmpty $savedLauncher) -ne $scriptHash) { throw 'existing-backup-mismatch' }
$savedDuplicate = Join-Path $backup 'Demo1-CoreServicesAutostart.cmd'
if (Test-Path -LiteralPath $savedDuplicate) { throw 'duplicate-backup-conflict' }
foreach ($name in @($proxy,$main)) {
    $xmlPath = Join-Path $backup "$name.xml"
    [xml]$liveXml = Export-ScheduledTask -TaskPath '\' -TaskName $name
    if (Test-Path -LiteralPath $xmlPath) {
        $savedXml = Get-BaselineTaskXml $name
        foreach ($part in @('Actions','Triggers','Settings','Principals')) {
            if ($savedXml.Task.$part.OuterXml -cne $liveXml.Task.$part.OuterXml) {
                throw 'task-backup-preimage-changed'
            }
        }
    } else {
        Set-Content -LiteralPath $xmlPath -Value $liveXml.OuterXml -Encoding Unicode
        $null = Get-BaselineTaskXml $name
    }
}
$proxyXml = Get-InstalledTaskXml $proxy
$mainXml = Get-InstalledTaskXml $main

$stage = 'preimage-check'
try {
    if ((Get-HashOrEmpty $launcher) -ne $scriptHash -or (Get-HashOrEmpty $duplicate) -ne $duplicateHash -or
        (Get-TaskMode (Get-OwnedTask $proxy) 'proxy') -ne 'original' -or
        (Get-TaskMode (Get-OwnedTask $main) 'main') -ne 'original') { throw 'preimage-changed-before-install' }
    $stage = 'proxy-launcher-patch'
    $tmp = $launcher + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
    try {
        [IO.File]::WriteAllText($tmp, $candidate, [Text.UTF8Encoding]::new($false))
        [IO.File]::Replace($tmp, $launcher, [Management.Automation.Language.NullString]::Value)
    } finally {
        if (Test-Path -LiteralPath $tmp) { [IO.File]::Delete($tmp) }
    }
    $stage = 'proxy-task-settings'
    Register-ScheduledTask -TaskPath '\' -TaskName $proxy -Xml $proxyXml.OuterXml -Force | Out-Null
    $stage = 'main-task-action'
    Register-ScheduledTask -TaskPath '\' -TaskName $main -Xml $mainXml.OuterXml -Force | Out-Null
    $stage = 'scheduler-readback'
    if ((Get-TaskMode (Get-OwnedTask $proxy) 'proxy') -ne 'managed' -or
        (Get-TaskMode (Get-OwnedTask $main) 'main') -ne 'managed' -or
        (Get-HashOrEmpty $duplicate) -ne $duplicateHash) { throw 'installed-readback-mismatch' }
    $stage = 'startup-entry-backup'
    [IO.File]::Move($duplicate, $savedDuplicate)
} catch {
    $failureId = $_.FullyQualifiedErrorId
    Restore-Baseline
    throw "install-failed-and-baseline-restored stage=$stage error=$failureId"
}
Write-Output 'INSTALLED'
