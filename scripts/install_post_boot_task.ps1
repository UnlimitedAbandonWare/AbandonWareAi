#Requires -Version 5.1
<#
.PARAMETER IncludeWatchdog
AWX-PostBootRecovery runs the backoff-aware watchdog every five minutes by
default. Use -IncludeWatchdog:$false to opt out. Custom task names opt in.
.PARAMETER IncludeRuleBreaker
Also plan or register AWX-RuleBreakerEnsure at logon +25 seconds. The main
AWX-PostBootRecovery task already loads configs/post-boot.d/rule-breaker.json.
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Apply,
    [switch]$Rollback,
    [switch]$AuditAll,
    [switch]$IncludeWatchdog,
    [switch]$IncludeRuleBreaker,
    [switch]$EnsureDevinSubLogon,
    [ValidateNotNullOrEmpty()]
    [string]$TaskName = 'AWX-PostBootRecovery',
    [string]$Root = '',
    [string]$PythonwPath = '',
    [string]$User = '',
    [string]$BackupRoot = '',
    [string]$ManifestPath = '',
    [string]$MockSchedulerPath = '',
    [ValidateRange(5, 240)]
    [int]$ExecutionTimeLimitMinutes = 30
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$script:PostBootInstallerMutation = [ordered]@{
    task = $false
    backup = $false
    backupPath = ''
    devinSubTask = $false
    devinSubBackup = $false
    devinSubBackupPath = ''
    auditTask = $false
    auditBackup = $false
    auditBackupPath = ''
    ruleBreakerTask = $false
    ruleBreakerBackupPath = ''
}
$watchdogEnabled = if ($PSBoundParameters.ContainsKey('IncludeWatchdog')) { [bool]$IncludeWatchdog } else { $TaskName -eq 'AWX-PostBootRecovery' }

function Write-InstallerOutput([object]$Object) {
    [Console]::Out.WriteLine(($Object | ConvertTo-Json -Compress -Depth 12))
}

function Get-NormalizedPath([string]$Path) {
    $expanded = [Environment]::ExpandEnvironmentVariables($Path)
    return [IO.Path]::GetFullPath($expanded).TrimEnd('\', '/')
}

function Resolve-ProjectRoot([string]$RequestedRoot) {
    if (-not [string]::IsNullOrWhiteSpace($RequestedRoot)) {
        return Get-NormalizedPath $RequestedRoot
    }
    $scriptDir = $PSScriptRoot
    if ([string]::IsNullOrWhiteSpace($scriptDir)) {
        $scriptDir = Split-Path -Parent ([IO.Path]::GetFullPath($MyInvocation.MyCommand.Path))
    }
    return Get-NormalizedPath (Split-Path -Parent $scriptDir)
}

function Resolve-PythonwPath([string]$RequestedPath) {
    $candidate = [string]$RequestedPath
    if ([string]::IsNullOrWhiteSpace($candidate)) {
        $candidate = [string][Environment]::GetEnvironmentVariable('AWX_POST_BOOT_PYTHONW', 'Process')
    }
    if (-not [string]::IsNullOrWhiteSpace($candidate)) {
        $expanded = [Environment]::ExpandEnvironmentVariables($candidate.Trim().Trim('"', "'"))
        if ([IO.Path]::IsPathRooted($expanded)) {
            if (-not (Test-Path -LiteralPath $expanded -PathType Leaf)) {
                throw "pythonw-not-found: $expanded"
            }
            return [IO.Path]::GetFullPath($expanded)
        }
        $requestedCommand = Get-Command $expanded -ErrorAction SilentlyContinue
        if ($null -ne $requestedCommand -and (Test-Path -LiteralPath $requestedCommand.Source -PathType Leaf)) {
            return [IO.Path]::GetFullPath($requestedCommand.Source)
        }
        throw "pythonw-not-found: $expanded"
    }

    $localAppData = [Environment]::GetFolderPath('LocalApplicationData')
    if ($env:LOCALAPPDATA) { $localAppData = $env:LOCALAPPDATA }
    if ($localAppData) {
        $hermes = Join-Path $localAppData 'hermes\hermes-agent\venv\Scripts\pythonw.exe'
        if (Test-Path -LiteralPath $hermes -PathType Leaf) { return [IO.Path]::GetFullPath($hermes) }
    }
    $command = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($null -ne $command -and (Test-Path -LiteralPath $command.Source -PathType Leaf)) {
        return [IO.Path]::GetFullPath($command.Source)
    }
    $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($null -ne $pythonCommand) {
        $sibling = Join-Path (Split-Path -Parent $pythonCommand.Source) 'pythonw.exe'
        if (Test-Path -LiteralPath $sibling -PathType Leaf) {
            return [IO.Path]::GetFullPath($sibling)
        }
    }
    throw 'pythonw-not-found: install Python or pass -PythonwPath / AWX_POST_BOOT_PYTHONW'
}

function Resolve-TaskUser([string]$RequestedUser) {
    if (-not [string]::IsNullOrWhiteSpace($RequestedUser)) {
        $user = $RequestedUser
    } else {
        try {
            $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
        } catch {
            $user = [string]$env:USERNAME
        }
    }
    if ([string]::IsNullOrWhiteSpace($user)) {
        throw 'task-user-unresolved'
    }
    if ($user.IndexOf('\') -lt 0) {
        $domain = [string]$env:USERDOMAIN
        if ([string]::IsNullOrWhiteSpace($domain)) { $domain = [string]$env:COMPUTERNAME }
        if (-not [string]::IsNullOrWhiteSpace($domain)) { $user = $domain + '\' + $user }
    }
    return $user
}

function Get-ObjectProperty([object]$Object, [string]$Name) {
    if ($null -eq $Object) { return $null }
    $property = $Object.PSObject.Properties[$Name]
    if ($null -eq $property) { return $null }
    return $property.Value
}

function Get-ScheduledTriggerTypeName([object]$Trigger) {
    $className = [string]$Trigger.CimClass.CimClassName
    if ($className -eq 'MSFT_TaskLogonTrigger') { return 'AtLogOn' }
    if ($className -eq 'MSFT_TaskTimeTrigger') { return 'Time' }
    if ($className -eq 'MSFT_TaskBootTrigger') { return 'Boot' }
    if ($className -eq 'MSFT_TaskDailyTrigger') { return 'Daily' }
    return (($className -replace '^MSFT_Task', '') -replace 'Trigger$', '')
}

function Get-InstallerTask([string]$Name) {
    try {
        return Get-ScheduledTask -TaskPath '\' -TaskName $Name -ErrorAction Stop
    } catch {
        if ($_.FullyQualifiedErrorId -match '^CmdletizationQuery_NotFound|\b0x80070002\b' -or
            $_.Exception -is [System.IO.FileNotFoundException]) { return $null }
        throw
    }
}

function New-PostBootTriggerSet {
    param(
        [string]$TaskUser,
        [bool]$IncludeWatchdogTrigger
    )

    $logonTrigger = New-ScheduledTaskTrigger -AtLogOn -User $TaskUser
    $logonTrigger.Delay = 'PT15S'
    if (-not $IncludeWatchdogTrigger) {
        return @($logonTrigger)
    }
    $repeatTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes 5)
    return @($logonTrigger, $repeatTrigger)
}

function Get-DevinSubLogonPlan([string]$TaskUser, [bool]$IsDryRun) {
    $devinSubTaskName = 'DevinSubTick'
    $task = $null
    $lookupStatus = 'observed'
    try { $task = Get-InstallerTask $devinSubTaskName } catch {
        if (-not $IsDryRun) { throw }
        $lookupStatus = 'unavailable'
    }
    $present = ($null -ne $task)
    $hasLogonTrigger = $false
    $hasFiveMinuteRepetition = $false
    $triggerCount = 0
    if ($present) {
        foreach ($trigger in @($task.Triggers)) {
            $triggerCount += 1
            if ((Get-ScheduledTriggerTypeName $trigger) -eq 'AtLogOn') { $hasLogonTrigger = $true }
            $repetition = Get-ObjectProperty $trigger 'Repetition'
            if ([string](Get-ObjectProperty $repetition 'Interval') -eq 'PT5M') { $hasFiveMinuteRepetition = $true }
        }
    }
    $canEnsure = ($present -and $hasFiveMinuteRepetition)
    return [ordered]@{
        taskName = $devinSubTaskName
        present = $present
        lookupStatus = $lookupStatus
        user = $TaskUser
        triggerCount = $triggerCount
        hasLogonTrigger = $hasLogonTrigger
        hasFiveMinuteRepetition = $hasFiveMinuteRepetition
        canEnsure = $canEnsure
        mutationNeeded = ($canEnsure -and -not $hasLogonTrigger)
        alreadySatisfied = ($canEnsure -and $hasLogonTrigger)
        preserveExistingRepetition = $true
        willExportBackupFirst = ($canEnsure -and -not $hasLogonTrigger)
    }
}

function Get-PbtGuiAction([string]$ProjectRoot, [string]$Name, [string]$Child) {
    # Use the same PE, venv and reparse checks as the scheduled entry point.
    $entry = Join-Path $PSScriptRoot 'windowless_task.py'
    $venv = Join-Path $env:LOCALAPPDATA 'hermes\hermes-agent\venv'
    $expected = Join-Path $venv 'Scripts\pythonw.exe'
    if ($Child -ine $expected -or $ProjectRoot -ine (Split-Path -Parent $PSScriptRoot) -or
        -not (Test-Path -LiteralPath (Join-Path $venv 'pyvenv.cfg') -PathType Leaf)) { return }
    $probe = 'import json,runpy,sys; w=runpy.run_path(sys.argv[1]); print(json.dumps([str(p) for p in w[''interpreters'']()]))'
    $result = & python.exe -I -S -B -c $probe $entry
    if ($LASTEXITCODE -ne 0) { throw 'windowless-interpreter-check-failed' }
    $pair = ConvertFrom-Json -InputObject $result
    if ($pair.Count -ne 2 -or $pair[1] -ine $expected) { throw 'windowless-child-mismatch' }
    if ($Name -eq 'AWX-PostBootRecovery') {
        $arguments = '-I -S -B "{0}" "{1}" -B "{2}" --watchdog-tick' -f $entry, $expected, (Join-Path $PSScriptRoot 'post_boot_recover.py')
    } elseif ($Name -eq 'AWX-RuleBreakerEnsure') {
        $arguments = '-I -S -B "{0}" AWX-RuleBreakerEnsure' -f $entry
    } else { throw 'windowless-job-unsupported' }
    return [ordered]@{ execute = $pair[0]; arguments = $arguments; workingDirectory = $ProjectRoot; usesPythonwNoConsole = $true }
}

function New-PostBootTaskPlan {
    param(
        [string]$Mode,
        [string]$Name,
        [string]$ProjectRoot,
        [string]$Pythonw,
        [string]$TaskUser,
        [bool]$IncludeWatchdogTrigger,
        [int]$LimitMinutes
    )

    $recoverScript = Join-Path $ProjectRoot 'scripts\post_boot_recover.py'
    $actionScript = if ($Name -eq 'AWX-PostBootRecovery') { $recoverScript } else { 'scripts/post_boot_recover.py' }
    $actionArguments = '-B "{0}"' -f $actionScript
    if ($IncludeWatchdogTrigger) {
        $actionArguments = '{0} --watchdog-tick' -f $actionArguments
    }
    $gui = $null
    if ($IncludeWatchdogTrigger -and $Name -eq 'AWX-PostBootRecovery') {
        $gui = Get-PbtGuiAction $ProjectRoot $Name $Pythonw
        if ($gui) { $Pythonw = $gui.execute; $actionArguments = $gui.arguments }
    }
    # Plan construction must work even when the scheduler CIM provider is unavailable.
    $existing = $null
    $lookupStatus = 'observed'
    try { $existing = Get-InstallerTask $Name } catch {
        if ($Mode -eq 'Apply') { throw }
        $lookupStatus = 'unavailable'
    }
    $plan = [ordered]@{
        status = $(if ($Mode -eq 'Apply') { 'APPLY_PENDING' } else { 'DRY_RUN' })
        mode = $Mode
        taskName = $Name
        mutated = $false
        recoverScript = $recoverScript
        recoverScriptPresent = (Test-Path -LiteralPath $recoverScript -PathType Leaf)
        existingTaskPresent = ($null -ne $existing)
        existingTaskLookupStatus = $lookupStatus
        action = [ordered]@{
            execute = $Pythonw
            arguments = $actionArguments
            workingDirectory = $ProjectRoot
            usesPythonwNoConsole = ($null -ne $gui)
        }
        trigger = [ordered]@{
            type = 'AtLogOn'
            user = $TaskUser
            delay = 'PT15S'
            startWhenAvailable = $true
        }
        settings = [ordered]@{
            multipleInstances = 'IgnoreNew'
            hidden = $true
            allowStartIfOnBatteries = $true
            dontStopIfGoingOnBatteries = $true
            startWhenAvailable = $true
            executionTimeLimit = [System.Xml.XmlConvert]::ToString((New-TimeSpan -Minutes $LimitMinutes))
            executionTimeLimitMinutes = $LimitMinutes
            runLevel = 'Limited'
        }
        taskDefinition = [ordered]@{
            triggerObject = 'MSFT_TaskLogonTrigger'
            settingsObject = 'MSFT_TaskSettings'
        }
        ruleBreakerCoverage = 'AWX-PostBootRecovery loads configs/post-boot.d/rule-breaker.json'
    }
    if ($IncludeWatchdogTrigger) {
        $plan['triggers'] = @(
            [ordered]@{ type = 'AtLogOn'; cimClass = 'MSFT_TaskLogonTrigger'; enabled = $true; delay = 'PT15S'; user = $TaskUser }
            [ordered]@{ type = 'Time'; cimClass = 'MSFT_TaskTimeTrigger'; enabled = $true; repetition = [ordered]@{ interval = 'PT5M'; duration = '' } }
        )
    }
    return $plan
}

function Save-ExistingTaskBackup([string]$Name, [string]$ProjectRoot, [string]$BackupKind = 'primary') {
    $existing = Get-InstallerTask $Name
    if ($null -eq $existing) { return '' }
    $backupDir = Join-Path $ProjectRoot 'var\post-boot-recovery\installer-backups'
    [void][IO.Directory]::CreateDirectory($backupDir)
    $safeName = ($Name -replace '[^A-Za-z0-9_.-]', '_')
    $backupPath = Join-Path $backupDir ("{0}-{1}.xml" -f $safeName, (Get-Date -Format 'yyyyMMdd-HHmmss'))
    if (Test-Path -LiteralPath $backupPath) {
        $backupPath = Join-Path $backupDir ("{0}-{1}-{2}.xml" -f $safeName, (Get-Date -Format 'yyyyMMdd-HHmmss'), [guid]::NewGuid().ToString('N').Substring(0, 8))
    }
    $xml = Export-ScheduledTask -TaskPath '\' -TaskName $Name -ErrorAction Stop
    [IO.File]::WriteAllText($backupPath, [string]$xml, [System.Text.Encoding]::Unicode)
    if ($BackupKind -eq 'devinSub') {
        $script:PostBootInstallerMutation.devinSubBackup = $true
        $script:PostBootInstallerMutation.devinSubBackupPath = $backupPath
    } elseif ($BackupKind -eq 'ruleBreaker') {
        $script:PostBootInstallerMutation.ruleBreakerBackupPath = $backupPath
    } else {
        $script:PostBootInstallerMutation.backup = $true
        $script:PostBootInstallerMutation.backupPath = $backupPath
    }
    return $backupPath
}

function Test-RegisteredTaskReadback([object]$Task, [object]$Plan, [bool]$ExpectWatchdogTrigger = $false) {
    $errors = @()
    if ($null -eq $Task) { return @('task-missing-after-register') }
    $action = @($Task.Actions)[0]
    if ($null -eq $action) {
        $errors += 'action-missing'
    } else {
        if (-not ([string]$action.Execute).Equals([string]$Plan.action.execute, [System.StringComparison]::OrdinalIgnoreCase)) {
            $errors += 'action-execute-mismatch'
        }
        if ([string]$action.Arguments -ne [string]$Plan.action.arguments) {
            $errors += 'action-arguments-mismatch'
        }
        if (-not ([string]$action.WorkingDirectory).Equals([string]$Plan.action.workingDirectory, [System.StringComparison]::OrdinalIgnoreCase)) {
            $errors += 'action-working-directory-mismatch'
        }
    }
    $settings = $Task.Settings
    if ([string]$settings.MultipleInstances -ne 'IgnoreNew') { $errors += 'multiple-instances-not-IgnoreNew' }
    if (-not [bool]$settings.Hidden) { $errors += 'hidden-not-true' }
    if ([bool]$settings.DisallowStartIfOnBatteries) { $errors += 'allow-start-if-on-batteries-not-true' }
    if ([bool]$settings.StopIfGoingOnBatteries) { $errors += 'dont-stop-if-going-on-batteries-not-true' }
    if (-not [bool]$settings.StartWhenAvailable) { $errors += 'start-when-available-not-true' }

    $registeredTriggers = @($Task.Triggers)
    $logonTriggers = @($registeredTriggers | Where-Object { (Get-ScheduledTriggerTypeName $_) -eq 'AtLogOn' })
    if ($logonTriggers.Count -ne 1) { $errors += 'logon-trigger-count-not-one' }
    if ($logonTriggers.Count -ge 1 -and [string](Get-ObjectProperty $logonTriggers[0] 'Delay') -ne $Plan.trigger.delay) { $errors += ('logon-trigger-delay-not-' + $Plan.trigger.delay) }
    $pt5mTriggers = @($registeredTriggers | Where-Object {
        $repetition = Get-ObjectProperty $_ 'Repetition'
        (Get-ScheduledTriggerTypeName $_) -eq 'Time' -and $_.Enabled -and [string](Get-ObjectProperty $repetition 'Interval') -eq 'PT5M'
    })
    if ($ExpectWatchdogTrigger) {
        if ($registeredTriggers.Count -ne 2) { $errors += 'watchdog-trigger-count-not-two' }
        if ($pt5mTriggers.Count -ne 1) { $errors += 'watchdog-pt5m-trigger-missing' }
    } elseif ($registeredTriggers.Count -ne 1) {
        $errors += 'default-trigger-count-not-one'
    }
    return $errors
}

function Test-DevinSubLogonReadback([object]$Task) {
    $errors = @()
    if ($null -eq $Task) { return @('devinsubtick-missing-after-update') }
    $registeredTriggers = @($Task.Triggers)
    $logonTriggers = @($registeredTriggers | Where-Object { (Get-ScheduledTriggerTypeName $_) -eq 'AtLogOn' })
    if ($logonTriggers.Count -lt 1) { $errors += 'devinsubtick-logon-trigger-missing' }
    $delayedLogonTriggers = @($logonTriggers | Where-Object { [string](Get-ObjectProperty $_ 'Delay') -eq 'PT30S' })
    if ($logonTriggers.Count -ge 1 -and $delayedLogonTriggers.Count -lt 1) { $errors += 'devinsubtick-logon-trigger-delay-not-PT30S' }
    $pt5mTriggers = @($registeredTriggers | Where-Object {
        $repetition = Get-ObjectProperty $_ 'Repetition'
        [string](Get-ObjectProperty $repetition 'Interval') -eq 'PT5M'
    })
    if ($pt5mTriggers.Count -lt 1) { $errors += 'devinsubtick-pt5m-repetition-not-preserved' }
    return $errors
}

function Ensure-DevinSubLogonTrigger {
    param(
        [string]$ProjectRoot,
        [string]$TaskUser,
        [object]$Plan
    )

    if ([bool]$Plan.alreadySatisfied) {
        return [ordered]@{
            status = 'ALREADY_SATISFIED'
            mutated = $false
            backupPath = ''
            preserveExistingRepetition = $true
        }
    }

    $backupPath = Save-ExistingTaskBackup -Name 'DevinSubTick' -ProjectRoot $ProjectRoot -BackupKind 'devinSub'
    if ([string]::IsNullOrWhiteSpace($backupPath)) {
        throw 'devinsubtick-backup-missing'
    }

    $task = Get-ScheduledTask -TaskPath '\' -TaskName 'DevinSubTick' -ErrorAction Stop
    $triggerCountBefore = @($task.Triggers).Count
    $triggerList = @($task.Triggers)
    $devinSubLogonTrigger = New-ScheduledTaskTrigger -AtLogOn -User $TaskUser
    $devinSubLogonTrigger.Delay = 'PT30S'
    $triggerList += $devinSubLogonTrigger
    $settingsInput = $task.Settings
    $settingsInput.StartWhenAvailable = $true
    $settingsInput.DisallowStartIfOnBatteries = $false
    $settingsInput.StopIfGoingOnBatteries = $false
    $settingsInput.MultipleInstances = 'IgnoreNew'
    Set-ScheduledTask -TaskPath '\' -TaskName 'DevinSubTick' -Trigger $triggerList -Settings $settingsInput -ErrorAction Stop | Out-Null
    $script:PostBootInstallerMutation.devinSubTask = $true

    $check = Get-ScheduledTask -TaskPath '\' -TaskName 'DevinSubTick' -ErrorAction Stop
    $readbackErrors = @(Test-DevinSubLogonReadback $check)
    if ($readbackErrors.Count -gt 0) {
        throw ('devinsubtick-readback-failed: ' + ($readbackErrors -join ', '))
    }

    return [ordered]@{
        status = 'UPDATED'
        mutated = $true
        backupPath = $backupPath
        triggerCountBefore = $triggerCountBefore
        triggerCountAfter = @($check.Triggers).Count
        preserveExistingRepetition = $true
    }
}

$script:PbtTaskXmlNamespace = 'http://schemas.microsoft.com/windows/2004/02/mit/task'

function Get-PbtObjectArray([object]$Value) {
    if ($null -eq $Value) { return @() }
    return @($Value)
}

function Get-PbtFileSha256([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

function Write-PbtFileAtomic([string]$Path, [string]$Text, [System.Text.Encoding]$Encoding) {
    $parent = Split-Path -Parent $Path
    if (-not [string]::IsNullOrWhiteSpace($parent)) { [void][IO.Directory]::CreateDirectory($parent) }
    $tmp = $Path + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
    try {
        [IO.File]::WriteAllText($tmp, $Text, $Encoding)
        if (Test-Path -LiteralPath $Path -PathType Leaf) {
            [IO.File]::Replace($tmp, $Path, [Management.Automation.Language.NullString]::Value)
        } else {
            [IO.File]::Move($tmp, $Path)
        }
    } finally {
        if (Test-Path -LiteralPath $tmp -PathType Leaf) {
            Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
        }
    }
}

function Write-PbtJsonAtomic([string]$Path, [object]$Object) {
    Write-PbtFileAtomic -Path $Path -Text ($Object | ConvertTo-Json -Depth 14) -Encoding ([System.Text.UTF8Encoding]::new($false))
}

function Assert-PbtPlainPath([string]$Path) {
    for ($at = $Path; $at; $at = Split-Path -Parent $at) {
        if (Test-Path -LiteralPath $at) {
            if ((Get-Item -LiteralPath $at -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "reparse-point-refused: $at"
            }
        }
    }
}

function Get-PbtXmlDocument([string]$XmlText) {
    if ([string]::IsNullOrWhiteSpace($XmlText)) { throw 'task-xml-empty' }
    $cleanXml = $XmlText -replace '^\s*<\?xml[^>]*\?>', ''
    $document = New-Object System.Xml.XmlDocument
    $document.PreserveWhitespace = $true
    $document.LoadXml($cleanXml)
    return $document
}

function New-PbtXmlNamespaceManager([System.Xml.XmlDocument]$Document) {
    $namespaceManager = New-Object System.Xml.XmlNamespaceManager($Document.NameTable)
    $namespaceManager.AddNamespace('t', $script:PbtTaskXmlNamespace)
    return ,$namespaceManager
}

function Get-PbtXmlChildElement([System.Xml.XmlNode]$Parent, [string]$Name) {
    if ($null -eq $Parent) { return $null }
    foreach ($child in $Parent.ChildNodes) {
        if ($child.NodeType -eq [System.Xml.XmlNodeType]::Element -and $child.LocalName -eq $Name) { return $child }
    }
    return $null
}

function Get-PbtXmlChildText([System.Xml.XmlNode]$Parent, [string]$Name) {
    $child = Get-PbtXmlChildElement $Parent $Name
    if ($null -eq $child) { return '' }
    return [string]$child.InnerText
}

function Set-PbtXmlChildText([System.Xml.XmlDocument]$Document, [System.Xml.XmlNode]$Parent, [string]$Name, [string]$Value) {
    $child = Get-PbtXmlChildElement $Parent $Name
    if ($null -eq $child) {
        $child = $Document.CreateElement($Name, $script:PbtTaskXmlNamespace)
        [void]$Parent.AppendChild($child)
    }
    $child.InnerText = $Value
}

function Test-PbtPowerShellExecutable([string]$Execute) {
    $clean = [string]$Execute
    $clean = $clean.Trim().Trim('"', "'")
    if ([string]::IsNullOrWhiteSpace($clean)) { return $false }
    $fileName = [IO.Path]::GetFileName($clean)
    return ($fileName -in @('powershell.exe', 'powershell', 'pwsh.exe', 'pwsh'))
}

function Test-PbtExecutionPolicyBypassPresent([string]$Arguments) {
    if ([string]::IsNullOrWhiteSpace($Arguments)) { return $false }
    return [regex]::IsMatch($Arguments, '(?i)(^|\s)-ExecutionPolicy(\s+|=)\s*"?Bypass"?(?=\s|$)')
}

function Get-PbtTaskFactsFromXmlText([string]$XmlText) {
    $document = Get-PbtXmlDocument $XmlText
    $namespaceManager = New-PbtXmlNamespaceManager $document
    $taskNode = $document.SelectSingleNode('/t:Task', $namespaceManager)
    if ($null -eq $taskNode) { throw 'task-xml-root-missing' }
    $settingsNode = Get-PbtXmlChildElement $taskNode 'Settings'
    $triggerRows = @()
    $triggerTypes = @()
    $logonDelays = @()
    $logonCount = 0
    $triggersNode = Get-PbtXmlChildElement $taskNode 'Triggers'
    if ($null -ne $triggersNode) {
        foreach ($triggerNode in $triggersNode.ChildNodes) {
            if ($triggerNode.NodeType -ne [System.Xml.XmlNodeType]::Element) { continue }
            $type = [string]$triggerNode.LocalName
            $triggerTypes += $type
            $delay = Get-PbtXmlChildText $triggerNode 'Delay'
            $repetitionNode = Get-PbtXmlChildElement $triggerNode 'Repetition'
            $repetitionInterval = ''
            if ($null -ne $repetitionNode) { $repetitionInterval = Get-PbtXmlChildText $repetitionNode 'Interval' }
            if ($type -eq 'LogonTrigger') {
                $logonCount += 1
                $logonDelays += $delay
            }
            $triggerRows += [pscustomobject]@{
                type = $type
                enabled = ((Get-PbtXmlChildText $triggerNode 'Enabled') -ne 'false')
                delay = $delay
                repetitionInterval = $repetitionInterval
                userId = (Get-PbtXmlChildText $triggerNode 'UserId')
            }
        }
    }

    $actionRows = @()
    foreach ($execNode in $document.SelectNodes('/t:Task/t:Actions/t:Exec', $namespaceManager)) {
        $command = Get-PbtXmlChildText $execNode 'Command'
        $arguments = Get-PbtXmlChildText $execNode 'Arguments'
        $workingDirectory = Get-PbtXmlChildText $execNode 'WorkingDirectory'
        $isPowerShell = Test-PbtPowerShellExecutable $command
        $actionRows += [pscustomobject]@{
            execute = $command
            arguments = $arguments
            workingDirectory = $workingDirectory
            isPowerShell = $isPowerShell
            executionPolicyBypassPresent = (Test-PbtExecutionPolicyBypassPresent $arguments)
            workingDirectoryEmpty = [string]::IsNullOrWhiteSpace($workingDirectory)
        }
    }

    $startWhenAvailableText = if ($null -ne $settingsNode) { Get-PbtXmlChildText $settingsNode 'StartWhenAvailable' } else { '' }
    $disallowBatteryText = if ($null -ne $settingsNode) { Get-PbtXmlChildText $settingsNode 'DisallowStartIfOnBatteries' } else { '' }
    $stopBatteryText = if ($null -ne $settingsNode) { Get-PbtXmlChildText $settingsNode 'StopIfGoingOnBatteries' } else { '' }
    $multipleInstancesText = if ($null -ne $settingsNode) { Get-PbtXmlChildText $settingsNode 'MultipleInstancesPolicy' } else { '' }
    $enabledText = if ($null -ne $settingsNode) { Get-PbtXmlChildText $settingsNode 'Enabled' } else { '' }
    $hiddenText = if ($null -ne $settingsNode) { Get-PbtXmlChildText $settingsNode 'Hidden' } else { '' }
    $principalNode = $document.SelectSingleNode('/t:Task/t:Principals/t:Principal', $namespaceManager)
    return [pscustomobject]@{
        triggerTypes = $triggerTypes
        triggerCount = $triggerTypes.Count
        triggers = $triggerRows
        logonTriggerCount = $logonCount
        logonDelays = $logonDelays
        hasBootTrigger = ($triggerTypes -contains 'BootTrigger')
        hasTimeTrigger = ($triggerTypes -contains 'TimeTrigger')
        hasLogonTrigger = ($logonCount -gt 0)
        startWhenAvailableText = $startWhenAvailableText
        disallowStartIfOnBatteriesText = $disallowBatteryText
        stopIfGoingOnBatteriesText = $stopBatteryText
        multipleInstancesPolicy = $multipleInstancesText
        enabledText = $enabledText
        enabled = ($enabledText -ne 'false')
        hidden = ($hiddenText -eq 'true')
        principalUserId = $(if ($null -ne $principalNode) { Get-PbtXmlChildText $principalNode 'UserId' } else { '' })
        principalLogonType = $(if ($null -ne $principalNode) { Get-PbtXmlChildText $principalNode 'LogonType' } else { '' })
        runLevel = $(if ($null -ne $principalNode) { Get-PbtXmlChildText $principalNode 'RunLevel' } else { '' })
        actions = $actionRows
    }
}

function Convert-PbtXmlDocumentToText([System.Xml.XmlDocument]$Document, [string]$OriginalXml) {
    $body = $Document.OuterXml
    if ($OriginalXml -match '^\s*<\?xml') {
        return '<?xml version="1.0" encoding="UTF-16"?>' + "`r`n" + $body + "`r`n"
    }
    return $body + "`r`n"
}

function Read-PbtMockSchedulerStore([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return [pscustomobject]@{ schema = 'mock-scheduler/v1'; tasks = [pscustomobject]@{} }
    }
    $store = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($null -eq (Get-ObjectProperty $store 'tasks')) {
        if ($null -ne $store.PSObject.Properties['tasks']) {
            $store.tasks = [pscustomobject]@{}
        } else {
            $store | Add-Member -NotePropertyName tasks -NotePropertyValue ([pscustomobject]@{})
        }
    }
    return $store
}

function Write-PbtMockSchedulerStore([string]$Path, [object]$Store) {
    Write-PbtJsonAtomic -Path $Path -Object $Store
}

function Get-PbtMockTaskEntry([object]$Store, [string]$TaskName) {
    $tasks = Get-ObjectProperty $Store 'tasks'
    if ($null -eq $tasks) { return $null }
    return Get-ObjectProperty $tasks $TaskName
}

function Set-PbtMockTaskEntry([object]$Store, [string]$TaskName, [object]$Entry) {
    $tasks = Get-ObjectProperty $Store 'tasks'
    if ($null -eq $tasks) {
        $tasks = [pscustomobject]@{}
        $Store | Add-Member -NotePropertyName tasks -NotePropertyValue $tasks
    }
    if ($null -ne $tasks.PSObject.Properties[$TaskName]) {
        $tasks.PSObject.Properties.Remove($TaskName)
    }
    $tasks | Add-Member -NotePropertyName $TaskName -NotePropertyValue $Entry
}

function Get-PbtTaskSnapshot([string]$TaskName, [string]$MockPath) {
    if (-not [string]::IsNullOrWhiteSpace($MockPath)) {
        $store = Read-PbtMockSchedulerStore $MockPath
        $entry = Get-PbtMockTaskEntry $store $TaskName
        if ($null -eq $entry) {
            return [pscustomobject]@{ present = $false; name = $TaskName }
        }
        $xmlText = [string](Get-ObjectProperty $entry 'xml')
        $facts = Get-PbtTaskFactsFromXmlText $xmlText
        $facts | Add-Member -NotePropertyName present -NotePropertyValue $true
        $facts | Add-Member -NotePropertyName name -NotePropertyValue $TaskName
        $facts | Add-Member -NotePropertyName xml -NotePropertyValue $xmlText
        $facts | Add-Member -NotePropertyName state -NotePropertyValue ([string](Get-ObjectProperty $entry 'state'))
        $facts | Add-Member -NotePropertyName lastTaskResult -NotePropertyValue (Get-ObjectProperty $entry 'lastTaskResult')
        $entryEnabled = Get-ObjectProperty $entry 'enabled'
        if ($null -ne $entryEnabled) { $facts.enabled = [bool]$entryEnabled }
        return $facts
    }

    try {
        $task = Get-InstallerTask $TaskName
    } catch {
        return [pscustomobject]@{ present = $false; name = $TaskName; lookupStatus = 'unavailable' }
    }
    if ($null -eq $task) {
        return [pscustomobject]@{ present = $false; name = $TaskName }
    }
    $xmlText = [string](Export-ScheduledTask -TaskPath '\' -TaskName $TaskName -ErrorAction Stop)
    $facts = Get-PbtTaskFactsFromXmlText $xmlText
    $facts | Add-Member -NotePropertyName present -NotePropertyValue $true
    $facts | Add-Member -NotePropertyName name -NotePropertyValue $TaskName
    $facts | Add-Member -NotePropertyName xml -NotePropertyValue $xmlText
    $facts | Add-Member -NotePropertyName state -NotePropertyValue ([string]$task.State)
    $facts | Add-Member -NotePropertyName lastTaskResult -NotePropertyValue $null
    try {
        $info = $task | Get-ScheduledTaskInfo -ErrorAction Stop
        $facts.lastTaskResult = [int64]$info.LastTaskResult
    } catch { }
    if ($null -ne $task.Settings.Enabled) { $facts.enabled = [bool]$task.Settings.Enabled }
    return $facts
}

function Register-PbtTaskXml([string]$TaskName, [string]$XmlText, [string]$MockPath) {
    if (-not [string]::IsNullOrWhiteSpace($MockPath)) {
        $store = Read-PbtMockSchedulerStore $MockPath
        $facts = Get-PbtTaskFactsFromXmlText $XmlText
        $entry = [pscustomobject]@{
            xml = $XmlText
            state = $(if ($facts.enabled) { 'Ready' } else { 'Disabled' })
            enabled = [bool]$facts.enabled
            updatedAtUtc = (Get-Date).ToUniversalTime().ToString('o')
        }
        Set-PbtMockTaskEntry $store $TaskName $entry
        Write-PbtMockSchedulerStore $MockPath $store
        return
    }
    Register-ScheduledTask -TaskName $TaskName -TaskPath '\' -Xml $XmlText -Force -ErrorAction Stop | Out-Null
    $script:PostBootInstallerMutation.auditTask = $true
}

function Get-PbtAuditTargetSpecs {
    return @(
        [pscustomobject]@{ name = 'AWX-PostBootRecovery'; requireLogon = $true; expectedLogonDelay = 'PT15S'; normalizeSettings = $true; requireWorkingDirectory = $true; requireExecutionPolicyBypass = $false; overlapRepair = $false; missingIsDrift = $true; repairWhenPresent = $true }
        [pscustomobject]@{ name = 'DevinDispatchWatch'; requireLogon = $true; expectedLogonDelay = 'PT30S'; normalizeSettings = $true; requireWorkingDirectory = $true; requireExecutionPolicyBypass = $true; overlapRepair = $false; missingIsDrift = $true; repairWhenPresent = $true }
        [pscustomobject]@{ name = 'DevinSubTick'; requireLogon = $true; expectedLogonDelay = 'PT30S'; normalizeSettings = $true; requireWorkingDirectory = $true; requireExecutionPolicyBypass = $false; overlapRepair = $false; missingIsDrift = $true; repairWhenPresent = $true }
        [pscustomobject]@{ name = 'GrokTelegramBridge-Recovery'; requireLogon = $false; expectedLogonDelay = ''; normalizeSettings = $true; requireWorkingDirectory = $true; requireExecutionPolicyBypass = $true; overlapRepair = $false; missingIsDrift = $false; repairWhenPresent = $true }
        [pscustomobject]@{ name = 'GrokBot-RationaleHourly'; requireLogon = $false; expectedLogonDelay = ''; normalizeSettings = $true; requireWorkingDirectory = $true; requireExecutionPolicyBypass = $true; overlapRepair = $false; missingIsDrift = $false; repairWhenPresent = $true }
        [pscustomobject]@{ name = 'GrokBot-RationaleHub'; requireLogon = $true; expectedLogonDelay = 'PT45S'; normalizeSettings = $true; requireWorkingDirectory = $true; requireExecutionPolicyBypass = $true; overlapRepair = $true; missingIsDrift = $false; repairWhenPresent = $true }
        [pscustomobject]@{ name = 'MemHub'; requireLogon = $true; expectedLogonDelay = 'PT30S'; normalizeSettings = $true; requireWorkingDirectory = $true; requireExecutionPolicyBypass = $true; overlapRepair = $true; missingIsDrift = $false; repairWhenPresent = $true }
        [pscustomobject]@{ name = 'MemHubWaveRunner'; requireLogon = $true; expectedLogonDelay = 'PT2M'; normalizeSettings = $true; requireWorkingDirectory = $true; requireExecutionPolicyBypass = $true; overlapRepair = $true; missingIsDrift = $false; repairWhenPresent = $true }
        [pscustomobject]@{ name = 'AWX-OAuthKeepalive'; requireLogon = $true; expectedLogonDelay = ''; normalizeSettings = $true; requireWorkingDirectory = $true; requireExecutionPolicyBypass = $true; overlapRepair = $false; missingIsDrift = $false; repairWhenPresent = $true }
        [pscustomobject]@{ name = 'AWX_ChatGPT_OAuth_Keepalive'; requireLogon = $false; expectedLogonDelay = ''; normalizeSettings = $false; requireWorkingDirectory = $false; requireExecutionPolicyBypass = $false; overlapRepair = $false; missingIsDrift = $false; repairWhenPresent = $false }
        [pscustomobject]@{ name = 'Hermes_Gateway'; requireWorkingDirectory = $true; repairWhenPresent = $false }
        [pscustomobject]@{ name = 'Demo1-ElevatedReload'; repairWhenPresent = $false }
        [pscustomobject]@{ name = 'AWX-RuleBreakerEnsure'; requireLogon = $true; expectedLogonDelay = 'PT25S'; requireWorkingDirectory = $true; repairWhenPresent = $false }
    )
}

function Add-PbtStringOnce([System.Collections.ArrayList]$List, [string]$Value) {
    if (-not $List.Contains($Value)) { [void]$List.Add($Value) }
}

function Get-PbtTaskResultClass([string]$Name, [object]$Snapshot, [int]$EnabledTriggerCount) {
    $result = Get-ObjectProperty $Snapshot 'lastTaskResult'
    if ($null -eq $result) { return 'not_observed' }
    $code = [int64]$result -band 4294967295L
    if ($code -eq 0) { return 'success' }
    if ($code -eq 2147946720L -and
        $Name -in @('MemHub', 'MemHubWaveRunner', 'GrokBot-RationaleHub') -and
        $EnabledTriggerCount -gt 1 -and $Snapshot.enabled -and
        $Snapshot.state -eq 'Running' -and $Snapshot.multipleInstancesPolicy -eq 'IgnoreNew') {
        return 'benign_ignorenew_collision'
    }
    if ($code -in (267008..267016)) { return 'scheduler_status' }
    return 'failure'
}

function Test-PbtAbsoluteActionPath([string]$Path) {
    return ([Environment]::ExpandEnvironmentVariables($Path.Trim('"')) -match '^(?:[A-Za-z]:[\\/]|\\\\)')
}

function Get-PbtTaskAuditRow([object]$Spec, [object]$Snapshot, [string]$ProjectRoot) {
    $name = [string](Get-ObjectProperty $Spec 'name')
    $defects = New-Object System.Collections.ArrayList
    $repairOperations = New-Object System.Collections.ArrayList
    $present = [bool](Get-ObjectProperty $Snapshot 'present')
    if (-not $present) {
        $lookupUnavailable = (Get-ObjectProperty $Snapshot 'lookupStatus') -eq 'unavailable'
        if ($lookupUnavailable) { Add-PbtStringOnce $defects 'scheduler-lookup-unavailable' }
        elseif ([bool](Get-ObjectProperty $Spec 'missingIsDrift')) { Add-PbtStringOnce $defects 'task-missing' }
        return [ordered]@{
            name = $name
            present = $false
            lookupStatus = if ($lookupUnavailable) { 'unavailable' } else { 'missing' }
            state = ''
            enabled = $false
            defects = @($defects)
            repairOperations = @()
            needsRepair = $false
            triggerTypes = @()
            logonDelays = @()
            settings = [ordered]@{}
            actions = @()
            lastTaskResult = $null
        }
    }

    $triggerTypes = @(Get-PbtObjectArray (Get-ObjectProperty $Snapshot 'triggerTypes'))
    $logonDelays = @(Get-PbtObjectArray (Get-ObjectProperty $Snapshot 'logonDelays'))
    $actions = @(Get-PbtObjectArray (Get-ObjectProperty $Snapshot 'actions'))
    $enabledTriggers = @($Snapshot.triggers | Where-Object { $_.enabled })
    $notices = @()
    $triggerClassification = 'scheduled'
    if ($enabledTriggers.Count -eq 0) {
        $triggerClassification = if ($triggerTypes.Count -eq 0) { 'no_triggers' } else { 'no_enabled_triggers' }
        if ($name -eq 'Demo1-ElevatedReload' -and $triggerTypes.Count -eq 0) {
            $notices += 'Manual/on-demand task.'
        }
    }
    if ($name -eq 'GrokTelegramBridge-Recovery') {
        $notices += 'HOLD_FATAL requires manual investigation. Do not auto-retry while the fatal hold is active.'
    }
    if ($name -eq 'AWX-PostBootRecovery') {
        $watchdogTriggers = @($enabledTriggers | Where-Object { $_.type -eq 'TimeTrigger' -and $_.repetitionInterval -eq 'PT5M' })
        $gui = $null
        if (@($actions | Where-Object { $_.arguments -like '-I -S -B *' }).Count) {
            $gui = Get-PbtGuiAction $ProjectRoot $name (Resolve-PythonwPath '')
        }
        $watchdogActions = @($actions | Where-Object {
            ($gui -and $_.execute -ieq $gui.execute -and $_.arguments -ceq $gui.arguments -and
                $_.workingDirectory -ieq $ProjectRoot) -or
            $_.arguments -match '^(?i)\s*-B\s+(?:"[^"]+"|\S+)\s+--watchdog-tick(?:\s|$)'
        })
        if ($watchdogTriggers.Count -eq 0 -or $watchdogActions.Count -eq 0) {
            Add-PbtStringOnce $defects 'missing-watchdog'
        }
        foreach ($action in $actions) {
            $scriptPath = ''
            if ($action.arguments -match '^(?i)\s*-B\s+(?:"([^"]+)"|(\S+))') {
                $scriptPath = $Matches[1] + $Matches[2]
            }
            if (-not (Test-PbtAbsoluteActionPath $action.execute) -or
                ($scriptPath -and -not (Test-PbtAbsoluteActionPath $scriptPath)) -or
                ($action.workingDirectory -and -not (Test-PbtAbsoluteActionPath $action.workingDirectory))) {
                Add-PbtStringOnce $defects 'relative-action-path'
            }
        }
        if ($defects.Contains('missing-watchdog') -or $defects.Contains('relative-action-path')) {
            $notices += 'Use install_post_boot_task.ps1 -Apply for the full AWX-PostBootRecovery definition.'
        }
    }
    if ([bool](Get-ObjectProperty $Spec 'requireLogon')) {
        if ([int](Get-ObjectProperty $Snapshot 'logonTriggerCount') -lt 1) {
            Add-PbtStringOnce $defects 'missing-logon-trigger'
            Add-PbtStringOnce $repairOperations 'ensure-logon-trigger'
        } elseif ([int](Get-ObjectProperty $Snapshot 'logonTriggerCount') -gt 1) {
            Add-PbtStringOnce $defects 'duplicate-logon-trigger'
            Add-PbtStringOnce $repairOperations 'ensure-single-logon-trigger'
        }
        $expectedDelay = [string](Get-ObjectProperty $Spec 'expectedLogonDelay')
        if (-not [string]::IsNullOrWhiteSpace($expectedDelay) -and [int](Get-ObjectProperty $Snapshot 'logonTriggerCount') -ge 1 -and ($logonDelays -notcontains $expectedDelay)) {
            Add-PbtStringOnce $defects ('logon-delay-missing-or-mismatch-expected-' + $expectedDelay)
            Add-PbtStringOnce $repairOperations ('normalize-logon-delay-' + $expectedDelay)
        }
    }
    if ([bool](Get-ObjectProperty $Spec 'normalizeSettings')) {
        if ([string](Get-ObjectProperty $Snapshot 'startWhenAvailableText') -ne 'true') {
            Add-PbtStringOnce $defects 'start-when-available-not-true'
            Add-PbtStringOnce $repairOperations 'normalize-scheduler-settings'
        }
        if ([string](Get-ObjectProperty $Snapshot 'disallowStartIfOnBatteriesText') -ne 'false') {
            Add-PbtStringOnce $defects 'disallow-start-if-on-batteries-not-false'
            Add-PbtStringOnce $repairOperations 'normalize-scheduler-settings'
        }
        if ([string](Get-ObjectProperty $Snapshot 'stopIfGoingOnBatteriesText') -ne 'false') {
            Add-PbtStringOnce $defects 'stop-if-going-on-batteries-not-false'
            Add-PbtStringOnce $repairOperations 'normalize-scheduler-settings'
        }
        if ([string](Get-ObjectProperty $Snapshot 'multipleInstancesPolicy') -ne 'IgnoreNew') {
            Add-PbtStringOnce $defects 'multiple-instances-not-IgnoreNew'
            Add-PbtStringOnce $repairOperations 'normalize-scheduler-settings'
        }
    }
    if ([bool](Get-ObjectProperty $Spec 'requireExecutionPolicyBypass')) {
        $missingBypass = $false
        foreach ($action in $actions) {
            if ([bool](Get-ObjectProperty $action 'isPowerShell') -and -not [bool](Get-ObjectProperty $action 'executionPolicyBypassPresent')) { $missingBypass = $true }
        }
        if ($missingBypass) {
            Add-PbtStringOnce $defects 'missing-executionpolicy-bypass'
            Add-PbtStringOnce $repairOperations 'add-process-scope-executionpolicy-bypass'
        }
    }
    if ([bool](Get-ObjectProperty $Spec 'requireWorkingDirectory')) {
        $emptyWorkingDirectory = $false
        foreach ($action in $actions) {
            if ([bool](Get-ObjectProperty $action 'workingDirectoryEmpty')) { $emptyWorkingDirectory = $true }
        }
        if ($emptyWorkingDirectory) {
            Add-PbtStringOnce $defects 'empty-working-directory'
            Add-PbtStringOnce $repairOperations 'infer-and-set-working-directory'
        }
    }
    if ([bool](Get-ObjectProperty $Spec 'overlapRepair')) {
        if ([bool](Get-ObjectProperty $Snapshot 'hasBootTrigger') -and [bool](Get-ObjectProperty $Snapshot 'hasLogonTrigger')) {
            Add-PbtStringOnce $defects 'overlapping-boot-logon-triggers-0x800710E0-risk'
            Add-PbtStringOnce $repairOperations 'remove-boot-trigger-overlap'
        }
        if ([bool](Get-ObjectProperty $Snapshot 'hasTimeTrigger') -and [bool](Get-ObjectProperty $Snapshot 'hasLogonTrigger')) {
            Add-PbtStringOnce $defects 'overlapping-logon-time-triggers-0x800710E0-risk'
            Add-PbtStringOnce $repairOperations 'remove-time-trigger-overlap'
        }
    }

    $actionRows = @()
    foreach ($action in $actions) {
        $actionRows += [ordered]@{
            execute = [string](Get-ObjectProperty $action 'execute')
            workingDirectory = [string](Get-ObjectProperty $action 'workingDirectory')
            isPowerShell = [bool](Get-ObjectProperty $action 'isPowerShell')
            executionPolicyBypassPresent = [bool](Get-ObjectProperty $action 'executionPolicyBypassPresent')
            workingDirectoryEmpty = [bool](Get-ObjectProperty $action 'workingDirectoryEmpty')
        }
    }
    $needsRepair = ($repairOperations.Count -gt 0 -and [bool](Get-ObjectProperty $Spec 'repairWhenPresent'))
    return [ordered]@{
        name = $name
        present = $true
        state = [string](Get-ObjectProperty $Snapshot 'state')
        enabled = [bool](Get-ObjectProperty $Snapshot 'enabled')
        defects = @($defects)
        repairOperations = @($repairOperations)
        needsRepair = $needsRepair
        triggerTypes = $triggerTypes
        triggerClassification = $triggerClassification
        notices = $notices
        logonDelays = $logonDelays
        settings = [ordered]@{
            startWhenAvailable = [string](Get-ObjectProperty $Snapshot 'startWhenAvailableText')
            disallowStartIfOnBatteries = [string](Get-ObjectProperty $Snapshot 'disallowStartIfOnBatteriesText')
            stopIfGoingOnBatteries = [string](Get-ObjectProperty $Snapshot 'stopIfGoingOnBatteriesText')
            multipleInstancesPolicy = [string](Get-ObjectProperty $Snapshot 'multipleInstancesPolicy')
        }
        actions = $actionRows
        lastTaskResult = (Get-ObjectProperty $Snapshot 'lastTaskResult')
        lastTaskResultClassification = (Get-PbtTaskResultClass $name $Snapshot $enabledTriggers.Count)
    }
}

function Get-PbtAuditReport([string]$ProjectRoot, [string]$MockPath) {
    $rows = @()
    $rowMap = @{}
    foreach ($spec in @(Get-PbtAuditTargetSpecs)) {
        $name = [string](Get-ObjectProperty $spec 'name')
        $snapshot = Get-PbtTaskSnapshot $name $MockPath
        $row = Get-PbtTaskAuditRow $spec $snapshot $ProjectRoot
        $rows += $row
        $rowMap[$name] = $row
    }

    $duplicateStatus = 'not-active'
    $duplicateDetail = 'canonical or legacy OAuth keepalive task is absent or legacy is already disabled'
    $legacyRow = $rowMap['AWX_ChatGPT_OAuth_Keepalive']
    $canonicalRow = $rowMap['AWX-OAuthKeepalive']
    if ($null -ne $legacyRow -and $null -ne $canonicalRow -and [bool]$legacyRow['present'] -and [bool]$canonicalRow['present'] -and [bool]$legacyRow['enabled'] -and [bool]$canonicalRow['enabled']) {
        $duplicateStatus = 'DUPLICATE_ACTIVE'
        $duplicateDetail = 'both AWX_ChatGPT_OAuth_Keepalive and AWX-OAuthKeepalive are present and enabled'
        $legacyDefects = @($legacyRow['defects'])
        if ($legacyDefects -notcontains 'duplicate-oauth-keepalive') { $legacyRow['defects'] = $legacyDefects + 'duplicate-oauth-keepalive' }
        $legacyOperations = @($legacyRow['repairOperations'])
        if ($legacyOperations -notcontains 'disable-duplicate-oauth-keepalive') { $legacyRow['repairOperations'] = $legacyOperations + 'disable-duplicate-oauth-keepalive' }
        $legacyRow['needsRepair'] = $true
    }
    $duplicateGroups = @([ordered]@{
        name = 'oauth-keepalive'
        canonicalTask = 'AWX-OAuthKeepalive'
        legacyTask = 'AWX_ChatGPT_OAuth_Keepalive'
        status = $duplicateStatus
        detail = $duplicateDetail
    })

    $driftedTaskCount = 0
    $repairableTaskCount = 0
    $unrepairableDriftCount = 0
    $totalDefectCount = 0
    foreach ($row in $rows) {
        $count = @($row['defects']).Count
        $totalDefectCount += $count
        if ($count -gt 0) {
            $driftedTaskCount += 1
            if ([bool]$row['needsRepair']) { $repairableTaskCount += 1 } else { $unrepairableDriftCount += 1 }
        }
    }
    return [ordered]@{
        status = 'AUDIT_DRY_RUN'
        mode = 'AuditAllDryRun'
        readOnly = $true
        mutated = $false
        projectRoot = $ProjectRoot
        mockScheduler = (-not [string]::IsNullOrWhiteSpace($MockPath))
        summary = [ordered]@{
            taskCount = $rows.Count
            driftedTaskCount = $driftedTaskCount
            repairableTaskCount = $repairableTaskCount
            unrepairableDriftCount = $unrepairableDriftCount
            totalDefectCount = $totalDefectCount
        }
        tasks = $rows
        duplicateGroups = $duplicateGroups
        antigravityProtection = 'apply refuses to register or repair any task action containing Antigravity'
    }
}

function Get-PbtPowerShellFileArgument([string]$Arguments) {
    if ([string]::IsNullOrWhiteSpace($Arguments)) { return '' }
    $match = [regex]::Match($Arguments, '(?i)-File\s+(?:"(?<q>[^"]+)"|(?<u>\S+))')
    if (-not $match.Success) { return '' }
    $quoted = [string]$match.Groups['q'].Value
    if (-not [string]::IsNullOrWhiteSpace($quoted)) { return $quoted }
    return [string]$match.Groups['u'].Value
}

function Test-PbtUnderRoot([string]$Path, [string]$ProjectRoot) {
    try {
        $full = Get-NormalizedPath $Path
        $base = Get-NormalizedPath $ProjectRoot
    } catch { return $false }
    if ($full.Equals($base, [System.StringComparison]::OrdinalIgnoreCase)) { return $true }
    return $full.StartsWith($base + [IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)
}

function Resolve-PbtWorkingDirectory([string]$Arguments, [string]$ProjectRoot) {
    $scriptPath = Get-PbtPowerShellFileArgument $Arguments
    if (-not [string]::IsNullOrWhiteSpace($scriptPath) -and [IO.Path]::IsPathRooted($scriptPath)) {
        if (Test-PbtUnderRoot $scriptPath $ProjectRoot) { return (Get-NormalizedPath $ProjectRoot) }
        $parent = Split-Path -Parent $scriptPath
        if (-not [string]::IsNullOrWhiteSpace($parent)) { return (Get-NormalizedPath $parent) }
    }
    return (Get-NormalizedPath $ProjectRoot)
}

function Add-PbtExecutionPolicyBypass([string]$Arguments) {
    if (Test-PbtExecutionPolicyBypassPresent $Arguments) { return $Arguments }
    $clean = [string]$Arguments
    $fileIndex = $clean.IndexOf('-File', [System.StringComparison]::OrdinalIgnoreCase)
    if ($fileIndex -ge 0) {
        $prefix = $clean.Substring(0, $fileIndex).TrimEnd()
        $suffix = $clean.Substring($fileIndex).TrimStart()
        if ([string]::IsNullOrWhiteSpace($prefix)) { return '-ExecutionPolicy Bypass ' + $suffix }
        return $prefix + ' -ExecutionPolicy Bypass ' + $suffix
    }
    if ([string]::IsNullOrWhiteSpace($clean)) { return '-ExecutionPolicy Bypass' }
    return $clean.TrimEnd() + ' -ExecutionPolicy Bypass'
}

function New-PbtLogonTriggerElement([System.Xml.XmlDocument]$Document, [string]$UserId, [string]$Delay) {
    $trigger = $Document.CreateElement('LogonTrigger', $script:PbtTaskXmlNamespace)
    Set-PbtXmlChildText $Document $trigger 'Enabled' 'true'
    if (-not [string]::IsNullOrWhiteSpace($UserId)) { Set-PbtXmlChildText $Document $trigger 'UserId' $UserId }
    if (-not [string]::IsNullOrWhiteSpace($Delay)) { Set-PbtXmlChildText $Document $trigger 'Delay' $Delay }
    return $trigger
}

function Set-PbtSettingsChildTextOrdered([System.Xml.XmlDocument]$Document, [System.Xml.XmlNode]$SettingsNode, [string]$Name, [string]$Value) {
    $existing = Get-PbtXmlChildElement $SettingsNode $Name
    if ($null -ne $existing) {
        $existing.InnerText = $Value
        return
    }
    $child = $Document.CreateElement($Name, $script:PbtTaskXmlNamespace)
    $child.InnerText = $Value
    $exportOrder = @('DisallowStartIfOnBatteries', 'StopIfGoingOnBatteries', 'ExecutionTimeLimit', 'Hidden', 'MultipleInstancesPolicy', 'StartWhenAvailable', 'Enabled', 'RestartOnFailure', 'IdleSettings', 'UseUnifiedSchedulingEngine')
    $childOrder = [array]::IndexOf($exportOrder, $Name)
    foreach ($sibling in $SettingsNode.ChildNodes) {
        if ($sibling.NodeType -ne [System.Xml.XmlNodeType]::Element) { continue }
        $siblingOrder = [array]::IndexOf($exportOrder, [string]$sibling.LocalName)
        if ($childOrder -ge 0 -and $siblingOrder -gt $childOrder) {
            [void]$SettingsNode.InsertBefore($child, $sibling)
            return
        }
    }
    [void]$SettingsNode.AppendChild($child)
}

function Repair-PbtTaskXmlText([string]$XmlText, [object]$Spec, [string]$ProjectRoot, [bool]$DisableTask) {
    $document = Get-PbtXmlDocument $XmlText
    $namespaceManager = New-PbtXmlNamespaceManager $document
    $taskNode = $document.SelectSingleNode('/t:Task', $namespaceManager)
    if ($null -eq $taskNode) { throw 'task-xml-root-missing' }
    $operations = New-Object System.Collections.ArrayList

    $settingsNode = Get-PbtXmlChildElement $taskNode 'Settings'
    if ($null -eq $settingsNode) {
        $settingsNode = $document.CreateElement('Settings', $script:PbtTaskXmlNamespace)
        $triggersExisting = Get-PbtXmlChildElement $taskNode 'Triggers'
        if ($null -ne $triggersExisting) { [void]$taskNode.InsertBefore($settingsNode, $triggersExisting) } else { [void]$taskNode.AppendChild($settingsNode) }
    }
    if ([bool](Get-ObjectProperty $Spec 'normalizeSettings')) {
        Set-PbtSettingsChildTextOrdered $document $settingsNode 'DisallowStartIfOnBatteries' 'false'
        Set-PbtSettingsChildTextOrdered $document $settingsNode 'StopIfGoingOnBatteries' 'false'
        Set-PbtSettingsChildTextOrdered $document $settingsNode 'MultipleInstancesPolicy' 'IgnoreNew'
        Set-PbtSettingsChildTextOrdered $document $settingsNode 'StartWhenAvailable' 'true'
        Add-PbtStringOnce $operations 'normalized-startwhenavailable-battery-multipleinstances-settings'
    }
    if ($DisableTask) {
        Set-PbtSettingsChildTextOrdered $document $settingsNode 'Enabled' 'false'
        Add-PbtStringOnce $operations 'disabled-duplicate-oauth-keepalive'
    }

    $triggersNode = Get-PbtXmlChildElement $taskNode 'Triggers'
    if ($null -eq $triggersNode) {
        $triggersNode = $document.CreateElement('Triggers', $script:PbtTaskXmlNamespace)
        $actionsNode = Get-PbtXmlChildElement $taskNode 'Actions'
        if ($null -ne $actionsNode) { [void]$taskNode.InsertBefore($triggersNode, $actionsNode) } else { [void]$taskNode.AppendChild($triggersNode) }
    }
    if ([bool](Get-ObjectProperty $Spec 'overlapRepair')) {
        foreach ($triggerNode in @($triggersNode.ChildNodes)) {
            if ($triggerNode.NodeType -ne [System.Xml.XmlNodeType]::Element) { continue }
            if ($triggerNode.LocalName -in @('BootTrigger', 'TimeTrigger')) {
                $type = [string]$triggerNode.LocalName
                [void]$triggersNode.RemoveChild($triggerNode)
                Add-PbtStringOnce $operations ('removed-overlap-trigger-' + $type)
            }
        }
    }
    if ([bool](Get-ObjectProperty $Spec 'requireLogon')) {
        $logonNodes = @($triggersNode.ChildNodes | Where-Object { $_.NodeType -eq [System.Xml.XmlNodeType]::Element -and $_.LocalName -eq 'LogonTrigger' })
        $existingUserId = ''
        $existingDelay = ''
        if ($logonNodes.Count -gt 0) {
            $existingUserId = Get-PbtXmlChildText $logonNodes[0] 'UserId'
            $existingDelay = Get-PbtXmlChildText $logonNodes[0] 'Delay'
        }
        $facts = Get-PbtTaskFactsFromXmlText $XmlText
        $userId = $existingUserId
        if ([string]::IsNullOrWhiteSpace($userId)) { $userId = [string]$facts.principalUserId }
        if ([string]::IsNullOrWhiteSpace($userId)) {
            try { $userId = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name } catch { $userId = [string]$env:USERNAME }
        }
        $expectedDelay = [string](Get-ObjectProperty $Spec 'expectedLogonDelay')
        $delay = if (-not [string]::IsNullOrWhiteSpace($expectedDelay)) { $expectedDelay } else { $existingDelay }
        $replacement = New-PbtLogonTriggerElement $document $userId $delay
        if ($logonNodes.Count -eq 0) {
            $firstTrigger = $null
            foreach ($child in $triggersNode.ChildNodes) {
                if ($child.NodeType -eq [System.Xml.XmlNodeType]::Element) { $firstTrigger = $child; break }
            }
            if ($null -ne $firstTrigger) { [void]$triggersNode.InsertBefore($replacement, $firstTrigger) } else { [void]$triggersNode.AppendChild($replacement) }
            Add-PbtStringOnce $operations 'added-missing-logon-trigger'
        } else {
            [void]$triggersNode.ReplaceChild($replacement, $logonNodes[0])
            if ($logonNodes.Count -gt 1) { Add-PbtStringOnce $operations 'collapsed-duplicate-logon-triggers' }
            if (-not [string]::IsNullOrWhiteSpace($expectedDelay) -and $existingDelay -ne $expectedDelay) { Add-PbtStringOnce $operations ('normalized-logon-delay-' + $expectedDelay) }
            for ($index = 1; $index -lt $logonNodes.Count; $index++) { [void]$triggersNode.RemoveChild($logonNodes[$index]) }
        }
    }

    foreach ($execNode in $document.SelectNodes('/t:Task/t:Actions/t:Exec', $namespaceManager)) {
        $command = Get-PbtXmlChildText $execNode 'Command'
        $arguments = Get-PbtXmlChildText $execNode 'Arguments'
        if ([bool](Get-ObjectProperty $Spec 'requireExecutionPolicyBypass') -and (Test-PbtPowerShellExecutable $command) -and -not (Test-PbtExecutionPolicyBypassPresent $arguments)) {
            Set-PbtXmlChildText $document $execNode 'Arguments' (Add-PbtExecutionPolicyBypass $arguments)
            Add-PbtStringOnce $operations 'added-process-scope-executionpolicy-bypass'
        }
        if ([bool](Get-ObjectProperty $Spec 'requireWorkingDirectory')) {
            $workingDirectory = Get-PbtXmlChildText $execNode 'WorkingDirectory'
            if ([string]::IsNullOrWhiteSpace($workingDirectory)) {
                Set-PbtXmlChildText $document $execNode 'WorkingDirectory' (Resolve-PbtWorkingDirectory $arguments $ProjectRoot)
                Add-PbtStringOnce $operations 'inferred-and-set-working-directory'
            }
        }
    }
    return [pscustomobject]@{ xml = (Convert-PbtXmlDocumentToText $document $XmlText); operations = @($operations) }
}

function Test-PbtRepairedTaskCompliance([object]$Facts, [object]$Spec, [bool]$ExpectDisabled) {
    $problems = @()
    if ($ExpectDisabled -and [bool](Get-ObjectProperty $Facts 'enabled')) { $problems += 'duplicate-task-still-enabled' }
    if ([bool](Get-ObjectProperty $Spec 'requireLogon')) {
        if ([int](Get-ObjectProperty $Facts 'logonTriggerCount') -ne 1) { $problems += 'logon-trigger-count-not-one-after-repair' }
        $expectedDelay = [string](Get-ObjectProperty $Spec 'expectedLogonDelay')
        if (-not [string]::IsNullOrWhiteSpace($expectedDelay) -and (@(Get-PbtObjectArray (Get-ObjectProperty $Facts 'logonDelays')) -notcontains $expectedDelay)) {
            $problems += 'logon-delay-not-repaired'
        }
    }
    if ([bool](Get-ObjectProperty $Spec 'normalizeSettings')) {
        if ([string](Get-ObjectProperty $Facts 'startWhenAvailableText') -ne 'true') { $problems += 'start-when-available-not-true-after-repair' }
        if ([string](Get-ObjectProperty $Facts 'disallowStartIfOnBatteriesText') -ne 'false') { $problems += 'disallow-start-if-on-batteries-not-false-after-repair' }
        if ([string](Get-ObjectProperty $Facts 'stopIfGoingOnBatteriesText') -ne 'false') { $problems += 'stop-if-going-on-batteries-not-false-after-repair' }
        if ([string](Get-ObjectProperty $Facts 'multipleInstancesPolicy') -ne 'IgnoreNew') { $problems += 'multiple-instances-not-IgnoreNew-after-repair' }
    }
    $actions = @(Get-PbtObjectArray (Get-ObjectProperty $Facts 'actions'))
    if ([bool](Get-ObjectProperty $Spec 'requireExecutionPolicyBypass')) {
        foreach ($action in $actions) {
            if ([bool](Get-ObjectProperty $action 'isPowerShell') -and -not [bool](Get-ObjectProperty $action 'executionPolicyBypassPresent')) { $problems += 'executionpolicy-bypass-still-missing' }
        }
    }
    if ([bool](Get-ObjectProperty $Spec 'requireWorkingDirectory')) {
        foreach ($action in $actions) {
            if ([bool](Get-ObjectProperty $action 'workingDirectoryEmpty')) { $problems += 'working-directory-still-empty' }
        }
    }
    if ([bool](Get-ObjectProperty $Spec 'overlapRepair')) {
        if ([bool](Get-ObjectProperty $Facts 'hasBootTrigger')) { $problems += 'boot-trigger-still-present' }
        if ([bool](Get-ObjectProperty $Facts 'hasTimeTrigger')) { $problems += 'time-trigger-still-present' }
    }
    return $problems
}

function Test-PbtFactsAntigravity([object]$Facts) {
    foreach ($action in @(Get-PbtObjectArray (Get-ObjectProperty $Facts 'actions'))) {
        $execute = [string](Get-ObjectProperty $action 'execute')
        $arguments = [string](Get-ObjectProperty $action 'arguments')
        if ($execute.IndexOf('antigravity', [System.StringComparison]::OrdinalIgnoreCase) -ge 0) { return $true }
        if ($arguments.IndexOf('antigravity', [System.StringComparison]::OrdinalIgnoreCase) -ge 0) { return $true }
    }
    return $false
}

function New-PbtRepairBackupContext([string]$ProjectRoot, [string]$RequestedBackupRoot) {
    if (-not [string]::IsNullOrWhiteSpace($RequestedBackupRoot)) {
        $backupDir = Get-NormalizedPath $RequestedBackupRoot
        if ((Test-Path -LiteralPath $backupDir) -and @(Get-ChildItem -LiteralPath $backupDir -Force -ErrorAction SilentlyContinue).Count -gt 0) {
            throw "backup-root-not-empty: $backupDir"
        }
    } else {
        $base = Join-Path $ProjectRoot 'var\post-boot-recovery\installer-backups'
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        $backupDir = Join-Path $base "repair-$stamp"
        if (Test-Path -LiteralPath $backupDir) {
            $backupDir = Join-Path $base ("repair-$stamp-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
        }
    }
    Assert-PbtPlainPath $backupDir
    $tasksDir = Join-Path $backupDir 'tasks'
    foreach ($dir in @($backupDir, $tasksDir)) { [void][IO.Directory]::CreateDirectory($dir) }
    return [pscustomobject]@{ backupDir = $backupDir; tasksDir = $tasksDir; manifestPath = (Join-Path $backupDir 'manifest.json') }
}

function Test-PbtAccessDeniedError([object]$ErrorRecord) {
    if ($null -eq $ErrorRecord) { return $false }
    $ex = $ErrorRecord.Exception
    while ($null -ne $ex) {
        if ($ex -is [System.UnauthorizedAccessException]) { return $true }
        try {
            if ($ex.HResult -eq -2147024891) { return $true }
        } catch { }
        $msg = [string]$ex.Message
        if ($msg -match 'Access is denied|0x80070005|UnauthorizedAccess|액세스가 거부되었습니다') { return $true }
        $ex = $ex.InnerException
    }
    return $false
}

function Invoke-PbtAuditApply([object]$AuditBefore, [string]$ProjectRoot, [string]$RequestedBackupRoot, [string]$MockPath) {
    $taskRows = @($AuditBefore['tasks'])
    $rowsToRepair = @($taskRows | Where-Object { [bool]$_['needsRepair'] -and [bool]$_['present'] })
    $unrepairableRows = @($taskRows | Where-Object { @($_['defects']).Count -gt 0 -and -not [bool]$_['needsRepair'] })
    if ($rowsToRepair.Count -eq 0) {
        return [ordered]@{
            status = 'APPLY_OK'
            mode = 'AuditAllApply'
            mutated = $false
            backupDir = ''
            manifestPath = ''
            tasks = @()
            permissionDeniedTasks = @()
            elevationHint = ''
            unrepairableDrift = $unrepairableRows
            detail = 'no present repairable drift; missing tasks are reported but never created by AuditAll repair'
        }
    }

    foreach ($row in $rowsToRepair) {
        $facts = Get-PbtTaskSnapshot ([string]$row['name']) $MockPath
        if (Test-PbtFactsAntigravity $facts) { throw ('antigravity-task-registration-refused: ' + [string]$row['name']) }
    }

    $context = New-PbtRepairBackupContext $ProjectRoot $RequestedBackupRoot
    $records = [System.Collections.ArrayList]::new()
    $permissionDenied = [System.Collections.ArrayList]::new()
    $repairedCount = 0
    $manifest = [ordered]@{
        schema = 'post-boot-task-repair-manifest/v1'
        status = 'in-progress'
        mode = 'AuditAllApply'
        createdAtUtc = (Get-Date).ToUniversalTime().ToString('o')
        projectRoot = (Get-NormalizedPath $ProjectRoot)
        backupDir = $context.backupDir
        mockScheduler = (-not [string]::IsNullOrWhiteSpace($MockPath))
        tasks = @()
        permissionDeniedTasks = @()
    }
    Write-PbtJsonAtomic -Path $context.manifestPath -Object $manifest
    $script:PostBootInstallerMutation.auditBackup = $true
    $script:PostBootInstallerMutation.auditBackupPath = $context.backupDir
    try {
        $specMap = @{}
        foreach ($spec in @(Get-PbtAuditTargetSpecs)) { $specMap[[string](Get-ObjectProperty $spec 'name')] = $spec }
        foreach ($row in $rowsToRepair) {
            $name = [string]$row['name']
            $spec = $specMap[$name]
            if ($null -eq $spec) { throw "repair-spec-missing: $name" }
            $before = Get-PbtTaskSnapshot $name $MockPath
            if (-not [bool](Get-ObjectProperty $before 'present')) { throw "repair-task-disappeared: $name" }
            $safeName = ($name -replace '[^A-Za-z0-9_.-]', '_')
            $xmlBackup = Join-Path $context.tasksDir ($safeName + '.xml')
            Write-PbtFileAtomic -Path $xmlBackup -Text ([string]$before.xml) -Encoding ([System.Text.Encoding]::Unicode)
            $xmlHash = Get-PbtFileSha256 $xmlBackup
            $disableDuplicate = (@($row['defects']) -contains 'duplicate-oauth-keepalive')
            $repair = Repair-PbtTaskXmlText ([string]$before.xml) $spec $ProjectRoot $disableDuplicate
            $repairedFacts = Get-PbtTaskFactsFromXmlText ([string]$repair.xml)
            if (Test-PbtFactsAntigravity $repairedFacts) { throw "antigravity-task-registration-refused: $name" }
            try {
                Register-PbtTaskXml $name ([string]$repair.xml) $MockPath
            } catch {
                if (Test-PbtAccessDeniedError $_) {
                    [void]$permissionDenied.Add($name)
                    $deniedRecord = [ordered]@{
                        name = $name
                        action = 'skipped-permission-denied'
                        reason = 'elevation-required'
                        defectsBefore = @($row['defects'])
                        operations = @()
                        xmlBackup = $xmlBackup
                        xmlSha256 = $xmlHash
                        wasEnabled = [bool](Get-ObjectProperty $before 'enabled')
                        error = 'access-denied-elevation-required'
                    }
                    [void]$records.Add($deniedRecord)
                    $manifest['tasks'] = @($records)
                    $manifest['permissionDeniedTasks'] = @($permissionDenied)
                    Write-PbtJsonAtomic -Path $context.manifestPath -Object $manifest
                    continue
                }
                throw
            }
            $readback = Get-PbtTaskSnapshot $name $MockPath
            $problems = @(Test-PbtRepairedTaskCompliance $readback $spec $disableDuplicate)
            if ($problems.Count -gt 0) { throw "repair-readback-failed: $name " + ($problems -join ',') }
            $repairedCount++
            $record = [ordered]@{
                name = $name
                action = $(if ($disableDuplicate -and @($row['defects']).Count -eq 1) { 'disabled-duplicate' } else { 'repaired' })
                defectsBefore = @($row['defects'])
                operations = @($repair.operations)
                xmlBackup = $xmlBackup
                xmlSha256 = $xmlHash
                wasEnabled = [bool](Get-ObjectProperty $before 'enabled')
            }
            [void]$records.Add($record)
            $manifest['tasks'] = @($records)
            Write-PbtJsonAtomic -Path $context.manifestPath -Object $manifest
        }
        $manifest['status'] = if ($permissionDenied.Count -gt 0 -and $repairedCount -eq 0) { 'permission_denied' } elseif ($permissionDenied.Count -gt 0) { 'completed_partial' } else { 'completed' }
        $manifest['completedAtUtc'] = (Get-Date).ToUniversalTime().ToString('o')
        Write-PbtJsonAtomic -Path $context.manifestPath -Object $manifest
    } catch {
        $manifest['status'] = 'failed'
        $manifest['error'] = $_.Exception.Message
        Write-PbtJsonAtomic -Path $context.manifestPath -Object $manifest
        throw
    }

    $auditAfter = Get-PbtAuditReport $ProjectRoot $MockPath
    $applyStatus = if ($permissionDenied.Count -gt 0 -and $repairedCount -eq 0) { 'APPLY_PERMISSION_DENIED' } elseif ($permissionDenied.Count -gt 0) { 'APPLY_PARTIAL' } else { 'APPLY_OK' }
    $elevationHint = if ($permissionDenied.Count -gt 0) { 'Run install_post_boot_task.ps1 -AuditAll -Apply from an elevated PowerShell prompt to repair elevated/protected tasks.' } else { '' }
    return [ordered]@{
        status = $applyStatus
        mode = 'AuditAllApply'
        mutated = ($repairedCount -gt 0)
        backupDir = $context.backupDir
        manifestPath = $context.manifestPath
        tasks = @($records)
        permissionDeniedTasks = @($permissionDenied)
        elevationHint = $elevationHint
        unrepairableDrift = $unrepairableRows
        auditAfter = $auditAfter
    }
}

function Resolve-PbtRepairManifestPath([string]$ProjectRoot, [string]$RequestedBackupRoot, [string]$RequestedManifestPath) {
    if (-not [string]::IsNullOrWhiteSpace($RequestedManifestPath)) {
        if (-not (Test-Path -LiteralPath $RequestedManifestPath -PathType Leaf)) { throw "rollback-manifest-missing: $RequestedManifestPath" }
        return (Get-NormalizedPath $RequestedManifestPath)
    }
    if (-not [string]::IsNullOrWhiteSpace($RequestedBackupRoot)) {
        if (Test-Path -LiteralPath $RequestedBackupRoot -PathType Leaf) { return (Get-NormalizedPath $RequestedBackupRoot) }
        $candidate = Join-Path $RequestedBackupRoot 'manifest.json'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return (Get-NormalizedPath $candidate) }
        throw "rollback-manifest-missing-in-backup-root: $RequestedBackupRoot"
    }
    $base = Join-Path $ProjectRoot 'var\post-boot-recovery\installer-backups'
    if (-not (Test-Path -LiteralPath $base -PathType Container)) { throw "rollback-backup-root-missing: $base" }
    $dirs = @(Get-ChildItem -LiteralPath $base -Directory -Filter 'repair-*' -ErrorAction SilentlyContinue | Sort-Object Name -Descending)
    foreach ($dir in $dirs) {
        $candidate = Join-Path $dir.FullName 'manifest.json'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    throw "rollback-manifest-not-found: $base"
}

function Invoke-PbtAuditRollback([string]$ProjectRoot, [string]$RequestedBackupRoot, [string]$RequestedManifestPath, [string]$MockPath) {
    $manifestPath = Resolve-PbtRepairManifestPath $ProjectRoot $RequestedBackupRoot $RequestedManifestPath
    Assert-PbtPlainPath $manifestPath
    $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ((Get-ObjectProperty $manifest 'schema') -ne 'post-boot-task-repair-manifest/v1') { throw 'rollback-manifest-schema-mismatch' }
    $results = @()
    $rows = @(Get-PbtObjectArray (Get-ObjectProperty $manifest 'tasks'))
    for ($index = $rows.Count - 1; $index -ge 0; $index--) {
        $row = $rows[$index]
        $name = [string](Get-ObjectProperty $row 'name')
        $action = [string](Get-ObjectProperty $row 'action')
        if ($action -notin @('repaired', 'disabled-duplicate')) {
            $results += [ordered]@{ name = $name; action = 'skipped-not-changed-by-apply' }
            continue
        }
        $xmlBackup = [string](Get-ObjectProperty $row 'xmlBackup')
        $expectedHash = [string](Get-ObjectProperty $row 'xmlSha256')
        if (-not (Test-Path -LiteralPath $xmlBackup -PathType Leaf)) { throw "rollback-task-xml-missing: $name" }
        if ($expectedHash -and (Get-PbtFileSha256 $xmlBackup) -ne $expectedHash) { throw "rollback-task-xml-hash-mismatch: $name" }
        $xmlText = Get-Content -LiteralPath $xmlBackup -Raw
        Register-PbtTaskXml $name $xmlText $MockPath
        $readback = Get-PbtTaskSnapshot $name $MockPath
        if (-not [bool](Get-ObjectProperty $readback 'present')) { throw "rollback-readback-missing: $name" }
        $results += [ordered]@{ name = $name; action = 'restored-backup-xml'; xmlBackup = $xmlBackup; xmlSha256 = $expectedHash }
    }
    return [ordered]@{
        status = 'ROLLBACK_OK'
        mode = 'AuditAllRollback'
        mutated = $true
        manifestPath = $manifestPath
        tasks = $results
    }
}

function Test-PbtSameIdentity([string]$Actual, [string]$Expected) {
    if (-not $Actual.Trim() -or -not $Expected.Trim()) { return $false }
    if ($Actual -eq $Expected) { return $true }
    try {
        $ids = foreach ($name in @($Actual, $Expected)) {
            if ($name -match '^S-1-') { [Security.Principal.SecurityIdentifier]::new($name).Value }
            else { [Security.Principal.NTAccount]::new($name).Translate([Security.Principal.SecurityIdentifier]).Value }
        }
        return ($ids.Count -eq 2 -and $ids[0] -eq $ids[1])
    } catch { return $false }
}

function New-RuleBreakerPlan([string]$ProjectRoot, [string]$TaskUser, [bool]$IsDryRun) {
    $name = 'AWX-RuleBreakerEnsure'
    $launcher = Join-Path $ProjectRoot 'scripts\post_boot_rule_breaker.ps1'
    $lookupStatus = 'observed'
    $existing = $null
    try { $existing = Get-InstallerTask $name } catch {
        if (-not $IsDryRun) { throw }
        $lookupStatus = 'unavailable'
    }
    $plan = [ordered]@{
        taskName = $name
        launcher = $launcher
        launcherPresent = (Test-Path -LiteralPath $launcher -PathType Leaf)
        existingTaskPresent = ($null -ne $existing)
        existingTaskLookupStatus = $lookupStatus
        action = [ordered]@{
            execute = (Join-Path $PSHOME 'powershell.exe')
            arguments = ('-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -Headless' -f $launcher)
            workingDirectory = $ProjectRoot
        }
        trigger = [ordered]@{ type = 'AtLogOn'; user = $TaskUser; delay = 'PT25S' }
        alreadySatisfied = $false
    }
    $gui = Get-PbtGuiAction $ProjectRoot $name (Resolve-PythonwPath '')
    if ($gui) { $plan.action = $gui }
    if ($null -ne $existing) {
        $plan.alreadySatisfied = (@(Test-RegisteredTaskReadback $existing $plan).Count -eq 0 -and
            $existing.Settings.Enabled -and $existing.Triggers[0].Enabled -and
            (Test-PbtSameIdentity $existing.Principal.UserId $TaskUser) -and
            (Test-PbtSameIdentity $existing.Triggers[0].UserId $TaskUser) -and
            [string]$existing.Principal.LogonType -eq 'Interactive' -and
            [string]$existing.Principal.RunLevel -eq 'Limited')
    }
    return $plan
}

function Register-RuleBreakerTask([object]$Plan, [object]$Settings, [object]$Principal) {
    if ($Plan.alreadySatisfied) { return }
    $name = $Plan.taskName
    $projectRoot = $Plan.action.workingDirectory
    $Plan['backupPath'] = Save-ExistingTaskBackup -Name $name -ProjectRoot $projectRoot -BackupKind 'ruleBreaker'
    $action = New-ScheduledTaskAction -Execute $Plan.action.execute -Argument $Plan.action.arguments -WorkingDirectory $projectRoot
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $Plan.trigger.user
    $trigger.Delay = $Plan.trigger.delay
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $Settings -Principal $Principal `
        -Description 'Optional Rule Breaker logon ensure. AWX-PostBootRecovery also loads the rule-breaker drop-in.' -Force | Out-Null
    $script:PostBootInstallerMutation.ruleBreakerTask = $true
    $check = Get-InstallerTask $name
    $errors = @(Test-RegisteredTaskReadback $check $Plan)
    if ($errors.Count -gt 0) { throw ('rule-breaker-register-readback-failed: ' + ($errors -join ', ')) }
    $Plan['registered'] = $true
}

function Invoke-PostBootInstaller {
    $selectedModes = @()
    if ($DryRun) { $selectedModes += 'DryRun' }
    if ($Apply) { $selectedModes += 'Apply' }
    if ($Rollback) { $selectedModes += 'Rollback' }
    if ($selectedModes.Count -gt 1) { throw 'mode-conflict: choose only one of -DryRun, -Apply, or -Rollback' }
    if ($TaskName.IndexOf('\') -ge 0 -or $TaskName.IndexOf('/') -ge 0) {
        throw 'task-name-path-separator-refused'
    }
    if ($IncludeRuleBreaker -and ($AuditAll -or $Rollback -or $TaskName -eq 'AWX-RuleBreakerEnsure')) {
        throw 'include-rule-breaker-mode-conflict'
    }
    $mode = if ($Apply) { 'Apply' } elseif ($Rollback) { 'Rollback' } else { 'DryRun' }
    $rootPath = Resolve-ProjectRoot $Root
    if (-not (Test-Path -LiteralPath $rootPath -PathType Container)) {
        throw "project-root-missing: $rootPath"
    }

    if ($mode -eq 'Rollback') {
        Write-InstallerOutput (Invoke-PbtAuditRollback -ProjectRoot $rootPath -RequestedBackupRoot $BackupRoot -RequestedManifestPath $ManifestPath -MockPath $MockSchedulerPath)
        return 0
    }
    if ($AuditAll) {
        $auditBefore = Get-PbtAuditReport -ProjectRoot $rootPath -MockPath $MockSchedulerPath
        if ($mode -eq 'Apply') {
            Write-InstallerOutput (Invoke-PbtAuditApply -AuditBefore $auditBefore -ProjectRoot $rootPath -RequestedBackupRoot $BackupRoot -MockPath $MockSchedulerPath)
        } else {
            Write-InstallerOutput $auditBefore
        }
        return 0
    }

    $pythonw = Resolve-PythonwPath $PythonwPath
    $taskUser = Resolve-TaskUser $User
    $plan = New-PostBootTaskPlan -Mode $mode -Name $TaskName -ProjectRoot $rootPath -Pythonw $pythonw -TaskUser $taskUser -IncludeWatchdogTrigger $watchdogEnabled -LimitMinutes $ExecutionTimeLimitMinutes
    if ($IncludeRuleBreaker) {
        $plan['ruleBreakerEnsure'] = New-RuleBreakerPlan $rootPath $taskUser ($mode -eq 'DryRun')
    }
    $devinSubPlan = $null
    if ($EnsureDevinSubLogon) {
        $devinSubPlan = Get-DevinSubLogonPlan $taskUser ($mode -eq 'DryRun')
        $plan['devinSubLogon'] = $devinSubPlan
    }

    if ($mode -eq 'DryRun') {
        Write-InstallerOutput $plan
        return 0
    }

    if (-not $plan.recoverScriptPresent) {
        throw "recover-script-missing: $($plan.recoverScript); install only after scripts/post_boot_recover.py exists"
    }
    if ($IncludeRuleBreaker -and -not $plan.ruleBreakerEnsure.launcherPresent) {
        throw "rule-breaker-launcher-missing: $($plan.ruleBreakerEnsure.launcher)"
    }
    if ($EnsureDevinSubLogon) {
        if (-not [bool]$devinSubPlan.present) { throw 'devinsubtick-missing' }
        if (-not [bool]$devinSubPlan.hasFiveMinuteRepetition) { throw 'devinsubtick-pt5m-repetition-missing' }
    }

    if ($TaskName -match 'antigravity|^AgyAutoTriggerTick$' -or
        $plan.action.execute -match 'antigravity' -or $rootPath -match 'antigravity') {
        throw "antigravity-task-registration-refused: $TaskName"
    }
    $backupPath = Save-ExistingTaskBackup -Name $TaskName -ProjectRoot $rootPath
    $action = New-ScheduledTaskAction -Execute $plan.action.execute -Argument ([string]$plan.action.arguments) -WorkingDirectory $rootPath
    $triggers = @(New-PostBootTriggerSet -TaskUser $taskUser -IncludeWatchdogTrigger $watchdogEnabled)
    $settings = New-ScheduledTaskSettingsSet -Hidden `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -MultipleInstances IgnoreNew -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Minutes $ExecutionTimeLimitMinutes)
    $principal = New-ScheduledTaskPrincipal -UserId $taskUser -LogonType Interactive -RunLevel Limited

    if (([string]$action.Execute).IndexOf('antigravity', [System.StringComparison]::OrdinalIgnoreCase) -ge 0 -or
        ([string]$action.Arguments).IndexOf('antigravity', [System.StringComparison]::OrdinalIgnoreCase) -ge 0) {
        throw "antigravity-task-registration-refused: $TaskName"
    }
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Settings $settings -Principal $principal `
        -Description 'demo-1 unified hidden post-boot recovery orchestrator (pythonw.exe -B scripts/post_boot_recover.py)' -Force | Out-Null
    $script:PostBootInstallerMutation.task = $true

    $check = Get-ScheduledTask -TaskPath '\' -TaskName $TaskName -ErrorAction Stop
    $readbackErrors = @(Test-RegisteredTaskReadback -Task $check -Plan $plan -ExpectWatchdogTrigger $watchdogEnabled)
    if ($readbackErrors.Count -gt 0) {
        throw ('register-readback-failed: ' + ($readbackErrors -join ', '))
    }

    if ($EnsureDevinSubLogon) {
        $devinSubApplyResult = Ensure-DevinSubLogonTrigger -ProjectRoot $rootPath -TaskUser $taskUser -Plan $devinSubPlan
        $devinSubPlan['applyResult'] = $devinSubApplyResult
        $devinSubPlan['hasLogonTrigger'] = $true
        $devinSubPlan['mutationNeeded'] = $false
        $devinSubPlan['alreadySatisfied'] = $true
    }
    if ($IncludeRuleBreaker) {
        Register-RuleBreakerTask $plan.ruleBreakerEnsure $settings $principal
    }

    $plan.status = 'APPLY_OK'
    $plan.mutated = $true
    $plan.backupPath = $backupPath
    $plan.readback = [ordered]@{
        state = [string]$check.State
        runLevel = [string]$check.Principal.RunLevel
        multipleInstances = [string]$check.Settings.MultipleInstances
        hidden = [bool]$check.Settings.Hidden
        allowStartIfOnBatteries = (-not [bool]$check.Settings.DisallowStartIfOnBatteries)
        dontStopIfGoingOnBatteries = (-not [bool]$check.Settings.StopIfGoingOnBatteries)
    }
    Write-InstallerOutput $plan
    return 0
}

try {
    exit (Invoke-PostBootInstaller)
} catch {
    $errorOutput = [ordered]@{
        status = 'ERROR'
        mutated = [bool]($script:PostBootInstallerMutation.task -or $script:PostBootInstallerMutation.backup -or $script:PostBootInstallerMutation.devinSubTask -or $script:PostBootInstallerMutation.devinSubBackup -or $script:PostBootInstallerMutation.auditTask -or $script:PostBootInstallerMutation.auditBackup -or $script:PostBootInstallerMutation.ruleBreakerTask -or $script:PostBootInstallerMutation.ruleBreakerBackupPath)
        taskMutated = [bool]$script:PostBootInstallerMutation.task
        backupMutated = [bool]$script:PostBootInstallerMutation.backup
        backupPath = [string]$script:PostBootInstallerMutation.backupPath
        auditTaskMutated = [bool]$script:PostBootInstallerMutation.auditTask
        auditBackupMutated = [bool]$script:PostBootInstallerMutation.auditBackup
        auditBackupPath = [string]$script:PostBootInstallerMutation.auditBackupPath
        error = $_.Exception.Message
    }
    if ($EnsureDevinSubLogon) {
        $errorOutput['devinSubTaskMutated'] = [bool]$script:PostBootInstallerMutation.devinSubTask
        $errorOutput['devinSubBackupMutated'] = [bool]$script:PostBootInstallerMutation.devinSubBackup
        $errorOutput['devinSubBackupPath'] = [string]$script:PostBootInstallerMutation.devinSubBackupPath
    }
    if ($IncludeRuleBreaker) {
        $errorOutput['ruleBreakerTaskMutated'] = $script:PostBootInstallerMutation.ruleBreakerTask
        $errorOutput['ruleBreakerBackupPath'] = $script:PostBootInstallerMutation.ruleBreakerBackupPath
    }
    Write-InstallerOutput $errorOutput
    exit 1
}
