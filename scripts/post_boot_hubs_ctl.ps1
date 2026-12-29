#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Headless,
    [switch]$Apply,
    [switch]$Rollback,
    [switch]$Ensure,
    [switch]$Supervise,
    [string]$Only = '',
    [string]$ConfigPath = '',
    [string]$StateRoot = '',
    [string]$BackupRoot = '',
    [string]$ManifestPath = '',
    [string]$MockSchedulerPath = '',
    [int]$MaxIterations = 0,
    [int]$PollSeconds = 0
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($ConfigPath)) {
    $candidates = @(
        (Join-Path $root 'configs\post-boot.d\hubs.json'),
        (Join-Path $root 'configs\startup.d\hubs.json'),
        (Join-Path $root 'data\agent-handoff\post-boot-20261127\staged_configs\startup.d\hubs.json')
    )
    $ConfigPath = $candidates[-1]
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            $ConfigPath = $candidate
            break
        }
    }
}

$selectedModes = @()
if ($DryRun) { $selectedModes += 'DryRun' }
if ($Apply) { $selectedModes += 'Apply' }
if ($Rollback) { $selectedModes += 'Rollback' }
if ($Ensure) { $selectedModes += 'Ensure' }
if ($Supervise) { $selectedModes += 'Supervise' }
if ($selectedModes.Count -gt 1) { throw 'mode-conflict: choose only one of -DryRun, -Apply, -Rollback, -Ensure, or -Supervise' }
$mode = if ($selectedModes.Count -eq 1) { $selectedModes[0] } else { 'DryRun' }

function Get-ObjectProperty([object]$Object, [string]$Name) {
    if ($null -eq $Object) { return $null }
    $property = $Object.PSObject.Properties[$Name]
    if ($null -eq $property) { return $null }
    return $property.Value
}

function Set-ObjectProperty([object]$Object, [string]$Name, [object]$Value) {
    if ($null -eq $Object) { return }
    $property = $Object.PSObject.Properties[$Name]
    if ($null -eq $property) {
        $Object | Add-Member -NotePropertyName $Name -NotePropertyValue $Value
    } else {
        $property.Value = $Value
    }
}

function Get-ObjectArray([object]$Value) {
    if ($null -eq $Value) { return @() }
    return @($Value)
}

function Write-HubOutput([object]$Object) {
    Write-Output ($Object | ConvertTo-Json -Compress -Depth 14)
}

function Get-NormalizedPath([string]$Path) {
    $expanded = [Environment]::ExpandEnvironmentVariables($Path)
    return [IO.Path]::GetFullPath($expanded).TrimEnd('\', '/')
}

function Assert-PlainPath([string]$Path) {
    for ($at = $Path; $at; $at = Split-Path -Parent $at) {
        if (Test-Path -LiteralPath $at) {
            if ((Get-Item -LiteralPath $at -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "reparse-point-refused: $at"
            }
        }
    }
}

function Get-FileSha256([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

function Write-FileAtomic([string]$Path, [string]$Text, [System.Text.Encoding]$Encoding) {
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

function Write-JsonAtomic([string]$Path, [object]$Object) {
    $json = $Object | ConvertTo-Json -Depth 14
    Write-FileAtomic -Path $Path -Text $json -Encoding ([System.Text.UTF8Encoding]::new($false))
}

function ConvertTo-XmlEscaped([string]$Value) {
    return [System.Security.SecurityElement]::Escape($Value)
}

function Get-XmlNodeText([xml]$Document, [System.Xml.XmlNamespaceManager]$NamespaceManager, [string]$XPath) {
    $node = $Document.SelectSingleNode($XPath, $NamespaceManager)
    if ($null -eq $node) { return '' }
    return [string]$node.InnerText
}

function Get-TaskFactsFromXmlText([string]$XmlText) {
    if ([string]::IsNullOrWhiteSpace($XmlText)) { throw 'task-xml-empty' }
    $cleanXml = $XmlText -replace '^\s*<\?xml[^>]*\?>', ''
    $document = New-Object System.Xml.XmlDocument
    $document.LoadXml($cleanXml)
    $namespaceManager = New-Object System.Xml.XmlNamespaceManager($document.NameTable)
    $namespaceManager.AddNamespace('t', 'http://schemas.microsoft.com/windows/2004/02/mit/task')

    $triggerTypes = @()
    foreach ($node in $document.SelectNodes('/t:Task/t:Triggers/*', $namespaceManager)) {
        $triggerTypes += [string]$node.LocalName
    }
    $restartText = Get-XmlNodeText $document $namespaceManager '/t:Task/t:Settings/t:RestartOnFailure/t:Count'
    $restartCount = 0
    if (-not [string]::IsNullOrWhiteSpace($restartText)) { $restartCount = [int]$restartText }
    $hiddenText = Get-XmlNodeText $document $namespaceManager '/t:Task/t:Settings/t:Hidden'
    $enabledText = Get-XmlNodeText $document $namespaceManager '/t:Task/t:Settings/t:Enabled'
    $multipleInstances = Get-XmlNodeText $document $namespaceManager '/t:Task/t:Settings/t:MultipleInstancesPolicy'
    $principalLogonType = Get-XmlNodeText $document $namespaceManager '/t:Task/t:Principals/t:Principal/t:LogonType'
    $principalUserId = Get-XmlNodeText $document $namespaceManager '/t:Task/t:Principals/t:Principal/t:UserId'
    $runLevel = Get-XmlNodeText $document $namespaceManager '/t:Task/t:Principals/t:Principal/t:RunLevel'
    $actionNode = $document.SelectSingleNode('/t:Task/t:Actions/t:Exec', $namespaceManager)
    $actionCommand = ''
    $actionArguments = ''
    $actionWorkingDirectory = ''
    if ($null -ne $actionNode) {
        $commandNode = $actionNode.SelectSingleNode('t:Command', $namespaceManager)
        $argumentsNode = $actionNode.SelectSingleNode('t:Arguments', $namespaceManager)
        $workingNode = $actionNode.SelectSingleNode('t:WorkingDirectory', $namespaceManager)
        if ($null -ne $commandNode) { $actionCommand = [string]$commandNode.InnerText }
        if ($null -ne $argumentsNode) { $actionArguments = [string]$argumentsNode.InnerText }
        if ($null -ne $workingNode) { $actionWorkingDirectory = [string]$workingNode.InnerText }
    }
    return [pscustomobject]@{
        triggerTypes = $triggerTypes
        triggerCount = $triggerTypes.Count
        restartCount = $restartCount
        restartInterval = (Get-XmlNodeText $document $namespaceManager '/t:Task/t:Settings/t:RestartOnFailure/t:Interval')
        hidden = ($hiddenText -eq 'true')
        enabled = ($enabledText -ne 'false')
        multipleInstancesPolicy = $multipleInstances
        principalLogonType = $principalLogonType
        principalUserId = $principalUserId
        runLevel = $runLevel
        actionCommand = $actionCommand
        actionArguments = $actionArguments
        actionWorkingDirectory = $actionWorkingDirectory
    }
}

function Read-MockSchedulerStore([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return [pscustomobject]@{ schema = 'mock-scheduler/v1'; tasks = [pscustomobject]@{} }
    }
    $store = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($null -eq (Get-ObjectProperty $store 'tasks')) {
        $store | Add-Member -NotePropertyName tasks -NotePropertyValue ([pscustomobject]@{})
    }
    return $store
}

function Write-MockSchedulerStore([string]$Path, [object]$Store) {
    Write-JsonAtomic -Path $Path -Object $Store
}

function Get-MockTaskEntry([object]$Store, [string]$TaskName) {
    $tasks = Get-ObjectProperty $Store 'tasks'
    if ($null -eq $tasks) { return $null }
    return Get-ObjectProperty $tasks $TaskName
}

function Set-MockTaskEntry([object]$Store, [string]$TaskName, [object]$Entry) {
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

function Get-HubTaskSnapshot([string]$TaskName, [string]$MockPath) {
    if (-not [string]::IsNullOrWhiteSpace($MockPath)) {
        $store = Read-MockSchedulerStore $MockPath
        $entry = Get-MockTaskEntry $store $TaskName
        if ($null -eq $entry) {
            return [pscustomobject]@{ present = $false; name = $TaskName }
        }
        $xmlText = [string](Get-ObjectProperty $entry 'xml')
        $facts = Get-TaskFactsFromXmlText $xmlText
        Set-ObjectProperty $facts 'present' $true
        Set-ObjectProperty $facts 'name' $TaskName
        Set-ObjectProperty $facts 'xml' $xmlText
        Set-ObjectProperty $facts 'state' ([string](Get-ObjectProperty $entry 'state'))
        $entryEnabled = Get-ObjectProperty $entry 'enabled'
        if ($null -ne $entryEnabled) { Set-ObjectProperty $facts 'enabled' ([bool]$entryEnabled) }
        return $facts
    }

    $task = Get-ScheduledTask -TaskPath '\' -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($null -eq $task) {
        return [pscustomobject]@{ present = $false; name = $TaskName }
    }
    $xmlText = [string](Export-ScheduledTask -TaskPath '\' -TaskName $TaskName -ErrorAction Stop)
    $facts = Get-TaskFactsFromXmlText $xmlText
    Set-ObjectProperty $facts 'present' $true
    Set-ObjectProperty $facts 'name' $TaskName
    Set-ObjectProperty $facts 'xml' $xmlText
    Set-ObjectProperty $facts 'state' ([string]$task.State)
    if ($null -ne $task.Settings.Enabled) { Set-ObjectProperty $facts 'enabled' ([bool]$task.Settings.Enabled) }
    return $facts
}

function Register-HubTaskXml([string]$TaskName, [string]$XmlText, [string]$MockPath) {
    if (-not [string]::IsNullOrWhiteSpace($MockPath)) {
        $store = Read-MockSchedulerStore $MockPath
        $entry = [pscustomobject]@{
            xml = $XmlText
            state = 'Ready'
            enabled = $true
            updatedAtUtc = (Get-Date).ToUniversalTime().ToString('o')
        }
        Set-MockTaskEntry $store $TaskName $entry
        Write-MockSchedulerStore $MockPath $store
        return
    }
    Register-ScheduledTask -TaskPath '\' -TaskName $TaskName -Xml $XmlText -Force -ErrorAction Stop | Out-Null
}

function Set-HubTaskEnabled([string]$TaskName, [bool]$Enabled, [string]$MockPath) {
    if (-not [string]::IsNullOrWhiteSpace($MockPath)) {
        $store = Read-MockSchedulerStore $MockPath
        $entry = Get-MockTaskEntry $store $TaskName
        if ($null -ne $entry) {
            Set-ObjectProperty $entry 'enabled' $Enabled
            Set-ObjectProperty $entry 'state' ($(if ($Enabled) { 'Ready' } else { 'Disabled' }))
            Set-MockTaskEntry $store $TaskName $entry
            Write-MockSchedulerStore $MockPath $store
        }
        return
    }
    if ($Enabled) {
        Enable-ScheduledTask -TaskPath '\' -TaskName $TaskName -ErrorAction Stop | Out-Null
    } else {
        Disable-ScheduledTask -TaskPath '\' -TaskName $TaskName -ErrorAction Stop | Out-Null
    }
}

function Test-WindowlessLauncher([object]$Launcher) {
    $execute = [string](Get-ObjectProperty $Launcher 'execute')
    $arguments = [string](Get-ObjectProperty $Launcher 'arguments')
    $fileName = [IO.Path]::GetFileName($execute)
    if ($fileName -in @('powershell.exe', 'powershell', 'pwsh.exe', 'pwsh')) {
        return ($arguments.IndexOf('-WindowStyle Hidden', [System.StringComparison]::OrdinalIgnoreCase) -ge 0)
    }
    if ($fileName -eq 'python.exe') { return $false }
    return $true
}

function Validate-HubConfig([object]$Config, [string]$ProjectRoot) {
    if ((Get-ObjectProperty $Config 'schema') -ne 'post-boot-hubs-owner/v1') { throw 'config-schema-mismatch' }
    $configRoot = [string](Get-ObjectProperty $Config 'projectRoot')
    if (-not [string]::IsNullOrWhiteSpace($configRoot) -and (Get-NormalizedPath $configRoot) -ne (Get-NormalizedPath $ProjectRoot)) {
        throw 'config-project-root-mismatch'
    }
    $contract = Get-ObjectProperty $Config 'replacementContract'
    if ($null -eq $contract) { throw 'config-replacement-contract-missing' }
    if (-not [bool](Get-ObjectProperty $contract 'singleLogonTriggerOnly')) { throw 'config-single-logon-trigger-required' }
    if ((Get-ObjectProperty $contract 'principalLogonType') -eq 'S4U') { throw 'config-s4u-principal-forbidden' }
    if ((Get-ObjectProperty $contract 'principalLogonType') -ne 'InteractiveToken') { throw 'config-interactive-token-required' }
    if ([int](Get-ObjectProperty $contract 'restartOnFailureCount') -ne 0) { throw 'config-restart-on-failure-must-be-zero' }
    if (-not [bool](Get-ObjectProperty $contract 'hidden')) { throw 'config-hidden-required' }
    if ((Get-ObjectProperty $contract 'multipleInstancesPolicy') -ne 'IgnoreNew') { throw 'config-ignore-new-required' }

    $guard = Get-ObjectProperty $Config 'restartGuard'
    if ($null -eq $guard) { throw 'config-restart-guard-missing' }
    if ([int](Get-ObjectProperty $guard 'maxAttempts') -lt 1 -or [int](Get-ObjectProperty $guard 'maxAttempts') -gt 10) { throw 'config-restart-guard-max-attempts-out-of-range' }
    if ([int](Get-ObjectProperty $guard 'windowMinutes') -lt 1) { throw 'config-restart-guard-window-missing' }

    $hubs = @(Get-ObjectArray (Get-ObjectProperty $Config 'hubs'))
    if ($hubs.Count -eq 0) { throw 'config-hubs-missing' }
    $names = @{}
    $testMode = Get-ObjectProperty $Config 'testMode'
    $allowStaticHealth = ($null -ne $testMode -and [bool](Get-ObjectProperty $testMode 'allowStaticHealth'))
    foreach ($hub in $hubs) {
        $name = [string](Get-ObjectProperty $hub 'name')
        $taskName = [string](Get-ObjectProperty $hub 'taskName')
        if ([string]::IsNullOrWhiteSpace($name)) { throw 'config-hub-name-missing' }
        if ([string]::IsNullOrWhiteSpace($taskName)) { throw "config-hub-task-name-missing: $name" }
        if ($names.ContainsKey($name)) { throw "config-hub-duplicate-name: $name" }
        $names[$name] = $true
        $health = Get-ObjectProperty $hub 'health'
        if ($null -eq $health) { throw "config-health-missing: $name" }
        $kind = [string](Get-ObjectProperty $health 'kind')
        if ($kind -eq 'http') {
            if ([string]::IsNullOrWhiteSpace([string](Get-ObjectProperty $health 'url'))) { throw "config-health-url-missing: $name" }
        } elseif ($kind -eq 'process') {
            if ([string]::IsNullOrWhiteSpace([string](Get-ObjectProperty $health 'commandLineContains'))) { throw "config-health-process-match-missing: $name" }
        } elseif ($kind -eq 'static') {
            if (-not $allowStaticHealth) { throw "config-static-health-requires-testmode: $name" }
        } else {
            throw "config-unsupported-health-kind: $name/$kind"
        }
        $launcher = Get-ObjectProperty $hub 'launcher'
        if ($null -eq $launcher) { throw "config-launcher-missing: $name" }
        if ([string]::IsNullOrWhiteSpace([string](Get-ObjectProperty $launcher 'execute'))) { throw "config-launcher-execute-missing: $name" }
        if (-not (Test-WindowlessLauncher $launcher)) { throw "config-launcher-not-windowless: $name" }
        $schedule = Get-ObjectProperty $hub 'schedule'
        if ($null -eq $schedule) { throw "config-schedule-missing: $name" }
        if ((Get-ObjectProperty $schedule 'trigger') -ne 'logon') { throw "config-schedule-trigger-not-single-logon: $name" }
        if ([int](Get-ObjectProperty $schedule 'restartOnFailureCount') -ne 0) { throw "config-schedule-restart-count-not-zero: $name" }
    }
    foreach ($hub in $hubs) {
        $name = [string](Get-ObjectProperty $hub 'name')
        foreach ($dependency in @(Get-ObjectArray (Get-ObjectProperty $hub 'dependsOn'))) {
            if (-not $names.ContainsKey([string]$dependency)) { throw "config-unknown-dependency: $name depends on $dependency" }
        }
    }
}

function Get-HubDependencyOrder([array]$Hubs) {
    $remaining = New-Object System.Collections.ArrayList
    foreach ($hub in $Hubs) { [void]$remaining.Add($hub) }
    $ordered = New-Object System.Collections.ArrayList
    $complete = @{}
    while ($remaining.Count -gt 0) {
        $madeProgress = $false
        foreach ($hub in @($remaining.ToArray())) {
            $name = [string](Get-ObjectProperty $hub 'name')
            $ready = $true
            foreach ($dependency in @(Get-ObjectArray (Get-ObjectProperty $hub 'dependsOn'))) {
                if (-not $complete.ContainsKey([string]$dependency)) { $ready = $false; break }
            }
            if ($ready) {
                [void]$ordered.Add($hub)
                $complete[$name] = $true
                [void]$remaining.Remove($hub)
                $madeProgress = $true
            }
        }
        if (-not $madeProgress) { throw 'config-dependency-cycle-or-missing-order' }
    }
    return $ordered.ToArray()
}

function Select-Hubs([array]$OrderedHubs, [string]$OnlyName) {
    if ([string]::IsNullOrWhiteSpace($OnlyName)) { return $OrderedHubs }
    $selected = @($OrderedHubs | Where-Object { [string](Get-ObjectProperty $_ 'name') -eq $OnlyName })
    if ($selected.Count -ne 1) { throw "hub-not-found: $OnlyName" }
    return $selected
}

function New-ReplacementTaskXml([object]$Hub, [object]$Contract, [string]$ScriptPath, [string]$ResolvedConfigPath, [string]$ProjectRoot) {
    $name = [string](Get-ObjectProperty $Hub 'name')
    $taskName = [string](Get-ObjectProperty $Hub 'taskName')
    $schedule = Get-ObjectProperty $Hub 'schedule'
    $delay = [string](Get-ObjectProperty $schedule 'logonDelay')
    if ([string]::IsNullOrWhiteSpace($delay)) { $delay = 'PT30S' }
    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    if ([string]::IsNullOrWhiteSpace($identity)) { $identity = $env:USERNAME }
    $arguments = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -Headless -Supervise -Only "{1}" -ConfigPath "{2}"' -f $ScriptPath, $name, $ResolvedConfigPath
    $powershell = 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe'
    $description = 'post-boot owner-supervised ' + $name + '; health-first attach, dependency ordering, bounded restart guard, windowless single-logon trigger'
    $lines = @(
        '<?xml version="1.0" encoding="UTF-16"?>',
        '<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">',
        '  <RegistrationInfo>',
        ('    <Description>{0}</Description>' -f (ConvertTo-XmlEscaped $description)),
        ('    <URI>\{0}</URI>' -f (ConvertTo-XmlEscaped $taskName)),
        '  </RegistrationInfo>',
        '  <Principals>',
        '    <Principal id="Author">',
        ('      <UserId>{0}</UserId>' -f (ConvertTo-XmlEscaped $identity)),
        ('      <LogonType>{0}</LogonType>' -f (ConvertTo-XmlEscaped ([string](Get-ObjectProperty $Contract 'principalLogonType')))),
        ('      <RunLevel>{0}</RunLevel>' -f (ConvertTo-XmlEscaped ([string](Get-ObjectProperty $Contract 'runLevel')))),
        '    </Principal>',
        '  </Principals>',
        '  <Settings>',
        '    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>',
        '    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>',
        ('    <ExecutionTimeLimit>{0}</ExecutionTimeLimit>' -f (ConvertTo-XmlEscaped ([string](Get-ObjectProperty $Contract 'executionTimeLimit')))),
        ('    <MultipleInstancesPolicy>{0}</MultipleInstancesPolicy>' -f (ConvertTo-XmlEscaped ([string](Get-ObjectProperty $Contract 'multipleInstancesPolicy')))),
        '    <StartWhenAvailable>true</StartWhenAvailable>',
        '    <AllowStartOnDemand>true</AllowStartOnDemand>',
        '    <Enabled>true</Enabled>',
        '    <Hidden>true</Hidden>',
        '    <RunOnlyIfIdle>false</RunOnlyIfIdle>',
        '    <WakeToRun>false</WakeToRun>',
        '    <Priority>7</Priority>',
        '  </Settings>',
        '  <Triggers>',
        '    <LogonTrigger>',
        '      <Enabled>true</Enabled>',
        ('      <UserId>{0}</UserId>' -f (ConvertTo-XmlEscaped $identity)),
        ('      <Delay>{0}</Delay>' -f (ConvertTo-XmlEscaped $delay)),
        '    </LogonTrigger>',
        '  </Triggers>',
        '  <Actions Context="Author">',
        '    <Exec>',
        ('      <Command>{0}</Command>' -f (ConvertTo-XmlEscaped $powershell)),
        ('      <Arguments>{0}</Arguments>' -f (ConvertTo-XmlEscaped $arguments)),
        ('      <WorkingDirectory>{0}</WorkingDirectory>' -f (ConvertTo-XmlEscaped $ProjectRoot)),
        '    </Exec>',
        '  </Actions>',
        '</Task>'
    )
    return ($lines -join "`r`n") + "`r`n"
}

function Test-ReplacementCompliance([object]$Facts, [object]$Hub, [object]$Contract) {
    $name = [string](Get-ObjectProperty $Hub 'name')
    $problems = @()
    $triggerTypes = @(Get-ObjectArray (Get-ObjectProperty $Facts 'triggerTypes'))
    $triggerCount = [int](Get-ObjectProperty $Facts 'triggerCount')
    $principalLogonType = [string](Get-ObjectProperty $Facts 'principalLogonType')
    $runLevel = [string](Get-ObjectProperty $Facts 'runLevel')
    $restartCount = [int](Get-ObjectProperty $Facts 'restartCount')
    $hidden = [bool](Get-ObjectProperty $Facts 'hidden')
    $multipleInstancesPolicy = [string](Get-ObjectProperty $Facts 'multipleInstancesPolicy')
    if ($triggerCount -ne 1) { $problems += 'trigger-count-not-one' }
    if ($triggerTypes.Count -eq 1 -and $triggerTypes[0] -ne 'LogonTrigger') { $problems += 'sole-trigger-not-logon' }
    foreach ($forbidden in @(Get-ObjectArray (Get-ObjectProperty $Contract 'forbiddenTriggerTypes'))) {
        if ($triggerTypes -contains [string]$forbidden) { $problems += ('forbidden-trigger-' + [string]$forbidden) }
    }
    foreach ($forbidden in @(Get-ObjectArray (Get-ObjectProperty $Contract 'forbiddenLogonTypes'))) {
        if ($principalLogonType -eq [string]$forbidden) { $problems += ('forbidden-logon-type-' + [string]$forbidden) }
    }
    if ($principalLogonType -ne [string](Get-ObjectProperty $Contract 'principalLogonType')) { $problems += 'principal-logon-type-mismatch' }
    if ($runLevel -ne [string](Get-ObjectProperty $Contract 'runLevel')) { $problems += 'run-level-mismatch' }
    if ($restartCount -ne [int](Get-ObjectProperty $Contract 'restartOnFailureCount')) { $problems += 'restart-on-failure-not-zero' }
    if (-not $hidden) { $problems += 'task-not-hidden' }
    if ($multipleInstancesPolicy -ne [string](Get-ObjectProperty $Contract 'multipleInstancesPolicy')) { $problems += 'multiple-instance-policy-mismatch' }
    $arguments = [string](Get-ObjectProperty $Facts 'actionArguments')
    if ($arguments.IndexOf('post_boot_hubs_ctl.ps1', [System.StringComparison]::OrdinalIgnoreCase) -lt 0) { $problems += 'owner-action-missing' }
    if ($arguments.IndexOf('-Supervise', [System.StringComparison]::OrdinalIgnoreCase) -lt 0) { $problems += 'supervise-mode-missing' }
    if ($arguments.IndexOf('-Only "' + $name + '"', [System.StringComparison]::OrdinalIgnoreCase) -lt 0) { $problems += 'hub-only-selector-missing' }
    if ($arguments.IndexOf('-WindowStyle Hidden', [System.StringComparison]::OrdinalIgnoreCase) -lt 0) { $problems += 'windowless-flag-missing' }
    return [pscustomobject]@{ compliant = ($problems.Count -eq 0); problems = $problems }
}

function Get-HubTaskAssessment([object]$Hub, [object]$Snapshot, [object]$Contract) {
    $name = [string](Get-ObjectProperty $Hub 'name')
    if (-not [bool](Get-ObjectProperty $Snapshot 'present')) {
        return [pscustomobject]@{
            present = $false
            plannedAction = 'create'
            needsReplacement = $true
            defects = @('task-missing')
            state = ''
            triggerTypes = @()
            restartCount = 0
            principalLogonType = ''
        }
    }
    $defects = @()
    $triggerTypes = @(Get-ObjectArray $Snapshot.triggerTypes)
    if ([int]$Snapshot.triggerCount -gt 1) { $defects += 'overlapping-trigger-set-0x800710E0-2147946720-risk' }
    if ([int]$Snapshot.triggerCount -ne 1) { $defects += 'single-logon-trigger-contract-violation' }
    if ($triggerTypes -contains 'BootTrigger') { $defects += 'boot-trigger-present' }
    if ($triggerTypes -contains 'TimeTrigger') { $defects += 'time-trigger-present' }
    if (@($triggerTypes | Where-Object { $_ -eq 'LogonTrigger' }).Count -gt 1) { $defects += 'duplicate-logon-trigger' }
    if ([string]$Snapshot.principalLogonType -eq 'S4U') { $defects += 's4u-principal-present' }
    if ([int]$Snapshot.restartCount -ne [int](Get-ObjectProperty $Contract 'restartOnFailureCount')) { $defects += ('unbounded-or-nonzero-restart-count-' + [int]$Snapshot.restartCount) }
    if (-not [bool]$Snapshot.hidden) { $defects += 'task-not-hidden' }
    if ([string]$Snapshot.multipleInstancesPolicy -ne [string](Get-ObjectProperty $Contract 'multipleInstancesPolicy')) { $defects += 'multiple-instance-policy-mismatch' }
    $arguments = [string]$Snapshot.actionArguments
    if ($arguments.IndexOf('post_boot_hubs_ctl.ps1', [System.StringComparison]::OrdinalIgnoreCase) -lt 0) { $defects += 'owner-action-missing' }
    if ($arguments.IndexOf('-WindowStyle Hidden', [System.StringComparison]::OrdinalIgnoreCase) -lt 0) { $defects += 'windowless-flag-missing' }
    return [pscustomobject]@{
        present = $true
        plannedAction = $(if ($defects.Count -gt 0) { 'replace' } else { 'keep-compliant' })
        needsReplacement = ($defects.Count -gt 0)
        defects = $defects
        state = [string]$Snapshot.state
        triggerTypes = $triggerTypes
        restartCount = [int]$Snapshot.restartCount
        principalLogonType = [string]$Snapshot.principalLogonType
    }
}

function Get-HubHostBootUtc([object]$Health) {
    $simulateDenied = ($null -ne $Health -and [bool](Get-ObjectProperty $Health 'simulateCimBootDenied'))
    if (-not $simulateDenied) {
        try {
            return (Get-CimInstance Win32_OperatingSystem -ErrorAction Stop).LastBootUpTime.ToUniversalTime()
        } catch { }
    }
    $python = Get-Command python.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1
    $lines = @(& $python.Source -I -B -c "import datetime, psutil; print(datetime.datetime.fromtimestamp(psutil.boot_time(), datetime.timezone.utc).isoformat())" 2>$null)
    $iso = ([string]($lines -join "`n")).Trim()
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($iso)) {
        throw 'host-boot-time-probe-failed'
    }
    return [DateTimeOffset]::Parse($iso, [Globalization.CultureInfo]::InvariantCulture).UtcDateTime
}

function Test-HubProcessVisibilityLimited([string]$ProcessName, [object]$Health) {
    if ($null -ne $Health -and [bool](Get-ObjectProperty $Health 'simulateProcessAccessDenied')) {
        return $true
    }
    if ($null -ne $Health -and $null -ne $Health.PSObject.Properties['simulatedProcesses']) {
        $processes = @(Get-ObjectArray (Get-ObjectProperty $Health 'simulatedProcesses'))
        foreach ($process in $processes) {
            if ([string]::IsNullOrWhiteSpace([string](Get-ObjectProperty $process 'CommandLine'))) {
                return $true
            }
        }
        return $false
    }
    try {
        if ([string]::IsNullOrWhiteSpace($ProcessName)) {
            $processes = @(Get-CimInstance Win32_Process -ErrorAction Stop)
        } else {
            $escapedName = $ProcessName.Replace("'", "''")
            $processes = @(Get-CimInstance Win32_Process -Filter "Name='$escapedName'" -ErrorAction Stop)
        }
        foreach ($process in $processes) {
            if ([string]::IsNullOrWhiteSpace([string]$process.CommandLine)) {
                return $true
            }
        }
        return $false
    } catch {
        return $true
    }
}

function Test-WaveRunnerHeartbeat([object]$Hub, [object]$Health, [bool]$VisibilityLimited) {
    $name = [string](Get-ObjectProperty $Hub 'name')
    $configuredState = [string](Get-ObjectProperty $Health 'heartbeatStatePath')
    if ($name -ne 'MemHubWaveRunner' -and [string]::IsNullOrWhiteSpace($configuredState)) {
        return [pscustomobject]@{ healthy = $false; heartbeatCorroborated = $false; detail = '' }
    }
    if (-not $VisibilityLimited) {
        return [pscustomobject]@{ healthy = $false; heartbeatCorroborated = $false; detail = '' }
    }
    $launcher = Get-ObjectProperty $Hub 'launcher'
    $workingDirectory = Resolve-OwnerPath ([string](Get-ObjectProperty $launcher 'workingDirectory')) $root
    $baseDir = if (-not [string]::IsNullOrWhiteSpace($workingDirectory)) { $workingDirectory } else { $root }
    $stateRel = if ([string]::IsNullOrWhiteSpace($configuredState)) { 'data\wave-runner.state.json' } else { $configuredState }
    $statePath = if ([IO.Path]::IsPathRooted($stateRel)) { Get-NormalizedPath $stateRel } else { Get-NormalizedPath (Join-Path $baseDir $stateRel) }
    $configuredLog = [string](Get-ObjectProperty $Health 'heartbeatLogPath')
    $logRel = if ([string]::IsNullOrWhiteSpace($configuredLog)) { 'logs\wave-runner.log' } else { $configuredLog }
    $logPath = if ([IO.Path]::IsPathRooted($logRel)) { Get-NormalizedPath $logRel } else { Get-NormalizedPath (Join-Path $baseDir $logRel) }
    if (-not (Test-Path -LiteralPath $statePath -PathType Leaf)) {
        return [pscustomobject]@{ healthy = $false; heartbeatCorroborated = $false; detail = "wave-runner state missing: $statePath" }
    }
    if (-not (Test-Path -LiteralPath $logPath -PathType Leaf)) {
        return [pscustomobject]@{ healthy = $false; heartbeatCorroborated = $false; detail = "wave-runner log missing: $logPath" }
    }
    try {
        $stateItem = Get-Item -LiteralPath $statePath -ErrorAction Stop
        $rawState = Get-Content -LiteralPath $statePath -Raw -Encoding UTF8 -ErrorAction Stop
        if ([string]::IsNullOrWhiteSpace($rawState) -or -not $rawState.TrimStart().StartsWith('{')) {
            return [pscustomobject]@{ healthy = $false; heartbeatCorroborated = $false; detail = 'wave-runner state missing root object' }
        }
        $stateObj = $rawState | ConvertFrom-Json -ErrorAction Stop
        if ($null -eq $stateObj -or ($stateObj -is [System.Array]) -or -not ($stateObj -is [pscustomobject])) {
            return [pscustomobject]@{ healthy = $false; heartbeatCorroborated = $false; detail = 'wave-runner state missing root object' }
        }
        $itemsProp = $stateObj.PSObject.Properties['items']
        if ($null -eq $itemsProp -or $null -eq $itemsProp.Value -or ($itemsProp.Value -is [System.Array]) -or -not ($itemsProp.Value -is [pscustomobject])) {
            return [pscustomobject]@{ healthy = $false; heartbeatCorroborated = $false; detail = 'wave-runner state missing items object' }
        }
        $finalVal = ([string](Get-ObjectProperty $stateObj 'final')).Trim().ToUpperInvariant()
        if ($finalVal -in @('DONE', 'BLOCKED')) {
            return [pscustomobject]@{ healthy = $false; heartbeatCorroborated = $false; detail = "wave-runner state marked final=$finalVal" }
        }
        $bootUtc = Get-HubHostBootUtc $Health
        if ($stateItem.LastWriteTimeUtc -lt $bootUtc) {
            return [pscustomobject]@{ healthy = $false; heartbeatCorroborated = $false; detail = 'wave-runner state predates boot' }
        }
        $maxAgeVal = Get-ObjectProperty $Health 'heartbeatMaxAgeSeconds'
        $maxAge = if ($null -ne $maxAgeVal -and [int]$maxAgeVal -gt 0) { [int]$maxAgeVal } else { 300 }
        $ageSec = [int][Math]::Round(([datetime]::UtcNow - $stateItem.LastWriteTimeUtc).TotalSeconds)
        if ($ageSec -gt $maxAge -or $ageSec -lt -60) {
            return [pscustomobject]@{ healthy = $false; heartbeatCorroborated = $false; detail = "wave-runner state stale age=${ageSec}s" }
        }
        $tailLines = @(Get-Content -LiteralPath $logPath -Tail 25 -Encoding UTF8 -ErrorAction Stop)
        $latestLogUtc = $null
        $finished = $false
        foreach ($line in $tailLines) {
            if ($line -match '^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s+(.*)$') {
                $tsText = $Matches[1]
                $msgText = $Matches[2]
                try {
                    $lineUtc = [datetime]::ParseExact($tsText, 'yyyy-MM-dd HH:mm:ss', [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::AssumeLocal).ToUniversalTime()
                    if ($null -eq $latestLogUtc -or $lineUtc -gt $latestLogUtc) {
                        $latestLogUtc = $lineUtc
                    }
                    if ($lineUtc -ge $stateItem.LastWriteTimeUtc.AddSeconds(-5) -and $msgText -match '^\s*finished:') {
                        $finished = $true
                    }
                } catch { }
            }
        }
        if ($null -eq $latestLogUtc) {
            return [pscustomobject]@{ healthy = $false; heartbeatCorroborated = $false; detail = 'wave-runner log has no readable timestamped heartbeat entries' }
        }
        if ($latestLogUtc -lt $bootUtc) {
            return [pscustomobject]@{ healthy = $false; heartbeatCorroborated = $false; detail = 'wave-runner log entries predate boot' }
        }
        if ($finished) {
            return [pscustomobject]@{ healthy = $false; heartbeatCorroborated = $false; detail = 'wave-runner log recorded finished after state write' }
        }
        return [pscustomobject]@{
            healthy = $true
            heartbeatCorroborated = $true
            detail = "heartbeat corroborated, pid unverified (S4U/access-limited); stateAge=${ageSec}s"
        }
    } catch {
        return [pscustomobject]@{ healthy = $false; heartbeatCorroborated = $false; detail = 'wave-runner heartbeat probe failed' }
    }
}

function Test-HubHealth([object]$Hub, [bool]$AllowStaticHealth) {
    $name = [string](Get-ObjectProperty $Hub 'name')
    $health = Get-ObjectProperty $Hub 'health'
    $kind = [string](Get-ObjectProperty $health 'kind')
    if ($kind -eq 'http') {
        $url = [string](Get-ObjectProperty $health 'url')
        $expectedValue = Get-ObjectProperty $health 'expectedStatus'
        $expected = if ($null -eq $expectedValue) { 200 } else { [int]$expectedValue }
        $timeoutValue = Get-ObjectProperty $health 'timeoutSeconds'
        $timeoutSeconds = if ($null -eq $timeoutValue) { 3 } else { [int]$timeoutValue }
        try {
            $response = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec $timeoutSeconds -ErrorAction Stop
            $statusCode = [int]$response.StatusCode
            $healthy = ($statusCode -eq $expected)
            $isAuthHold = ($statusCode -in @(401, 403, 429))
            return [pscustomobject]@{ name = $name; kind = $kind; healthy = $healthy; statusCode = $statusCode; authHold = $isAuthHold; detail = "http $statusCode expected $expected $url"; processes = @() }
        } catch {
            $statusCode = 0
            try {
                if ($null -ne $_.Exception -and $null -ne $_.Exception.PSObject.Properties['Response'] -and $null -ne $_.Exception.Response) {
                    $statusCode = [int]$_.Exception.Response.StatusCode
                }
            } catch { $statusCode = 0 }
            $msg = if ($null -ne $_.Exception) { [string]$_.Exception.Message } else { '' }
            if ($statusCode -le 0 -and $msg -match '\b(401|403|429)\b') {
                $statusCode = [int]$Matches[1]
            }
            $isAuthHold = ($statusCode -in @(401, 403, 429))
            return [pscustomobject]@{ name = $name; kind = $kind; healthy = $false; statusCode = $statusCode; authHold = $isAuthHold; detail = "http failed $url $msg"; processes = @() }
        }
    }
    if ($kind -eq 'process') {
        $needle = [string](Get-ObjectProperty $health 'commandLineContains')
        $processName = [string](Get-ObjectProperty $health 'processName')
        $matches = @(Find-ProcessesByCommandLine -Needles @($needle) -ProcessName $processName)
        if ($matches.Count -gt 0) {
            return [pscustomobject]@{ name = $name; kind = $kind; healthy = $true; statusCode = 0; authHold = $false; heartbeatCorroborated = $false; visibilityLimited = $false; detail = "process matches=$($matches.Count) $needle"; processes = @($matches | ForEach-Object { $_.ProcessId }) }
        }
        $visibilityLimited = Test-HubProcessVisibilityLimited $processName $health
        $hb = Test-WaveRunnerHeartbeat $Hub $health $visibilityLimited
        if ($hb.healthy) {
            return [pscustomobject]@{ name = $name; kind = $kind; healthy = $true; statusCode = 0; authHold = $false; heartbeatCorroborated = $true; visibilityLimited = $true; detail = $hb.detail; processes = @() }
        }
        $detail = if (-not [string]::IsNullOrWhiteSpace($hb.detail)) { "process matches=0 $needle; $($hb.detail)" } else { "process matches=0 $needle" }
        return [pscustomobject]@{ name = $name; kind = $kind; healthy = $false; statusCode = 0; authHold = $false; heartbeatCorroborated = $false; visibilityLimited = $visibilityLimited; detail = $detail; processes = @() }
    }
    if ($kind -eq 'static') {
        if (-not $AllowStaticHealth) { throw "static-health-not-allowed: $name" }
        $healthy = [bool](Get-ObjectProperty $health 'healthy')
        return [pscustomobject]@{ name = $name; kind = $kind; healthy = $healthy; statusCode = 0; authHold = $false; detail = "static healthy=$healthy"; processes = @() }
    }
    return [pscustomobject]@{ name = $name; kind = $kind; healthy = $false; statusCode = 0; authHold = $false; detail = "unsupported health kind $kind"; processes = @() }
}

function Get-HubListenerOwners([string]$Url) {
    $uri = [uri]$Url
    if (-not $uri.IsLoopback) { throw 'hub-listener-requires-loopback-url' }
    try {
        Get-NetTCPConnection -State Listen -ErrorAction Stop | Where-Object { $_.LocalPort -eq $uri.Port } | ForEach-Object { [int]$_.OwningProcess }
        return
    } catch { }
    $lines = @(& (Join-Path $env:SystemRoot 'System32\netstat.exe') -ano)
    if ($LASTEXITCODE -ne 0) { throw 'hub-listener-probe-failed' }
    # A TCP listener has an unspecified remote endpoint at port zero on IPv4 or IPv6.
    foreach ($line in $lines) {
        if ($line -match '^\s*TCP\s+\S+:(\d+)\s+(?:0\.0\.0\.0|\[::\]):0\s+\S+\s+(\d+)\s*$') {
            if ([int]$Matches[1] -eq $uri.Port) { [int]$Matches[2] }
        }
    }
}

function Find-HubProcessesFallback([string[]]$Needles, [string]$ProcessName) {
    $python = Get-Command python.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1
    $probe = @'
import json, os, psutil, sys
name = sys.argv[1][5:].lower()
needles = tuple(os.path.normcase(needle) for needle in sys.argv[2:])
known = {'powershell.exe', 'pwsh.exe', 'python.exe', 'pythonw.exe', 'node.exe'}
matches = []
for proc in psutil.process_iter(['name']):
    executable = (proc.info.get('name') or '').lower()
    if executable not in ({name} if name else known):
        continue
    try:
        args = [os.path.normcase(arg) for arg in proc.cmdline()]
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        continue
    if not any(arg.endswith('post_boot_hubs_ctl.ps1') for arg in args):
        if any(arg == needle or arg.endswith('\\' + needle) for arg in args for needle in needles):
            matches.append(proc.pid)
print(json.dumps(matches))
'@
    $result = @($probe | & $python.Source -I -B - ('name:' + $ProcessName) @Needles 2>$null)
    if ($LASTEXITCODE -ne 0 -or $result.Count -ne 1) { throw 'hub-process-inspection-failed' }
    $processIds = $result[0] | ConvertFrom-Json
    foreach ($processId in $processIds) {
        [pscustomobject]@{ ProcessId = [int]$processId }
    }
}

function Find-ProcessesByCommandLine([array]$Needles, [string]$ProcessName, [switch]$StrictProbe) {
    $cleanNeedles = @($Needles | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) })
    if ($cleanNeedles.Count -eq 0) { return @() }
    $probeErrorAction = if ($StrictProbe) { 'Stop' } else { 'SilentlyContinue' }
    try {
        if ([string]::IsNullOrWhiteSpace($ProcessName)) {
            $processes = @(Get-CimInstance Win32_Process -ErrorAction $probeErrorAction)
        } else {
            $escapedName = $ProcessName.Replace("'", "''")
            $processes = @(Get-CimInstance Win32_Process -Filter "Name='$escapedName'" -ErrorAction $probeErrorAction)
        }
    } catch {
        return Find-HubProcessesFallback $cleanNeedles $ProcessName
    }
    $matchedProcesses = @()
    foreach ($process in $processes) {
        $commandLine = [string]$process.CommandLine
        if ([string]::IsNullOrWhiteSpace($commandLine)) { continue }
        if ($commandLine.IndexOf('post_boot_hubs_ctl.ps1', [System.StringComparison]::OrdinalIgnoreCase) -ge 0) { continue }
        foreach ($needle in $cleanNeedles) {
            $pattern = '(?:^|[\\"\s])' + [regex]::Escape(([string]$needle).Replace('/', '\')) + '(?=["\s]|$)'
            if ($commandLine.Replace('/', '\') -match $pattern) {
                $matchedProcesses += $process
                break
            }
        }
    }
    return $matchedProcesses
}

function Test-HubLauncherRunning([object]$Hub) {
    $launcher = Get-ObjectProperty $Hub 'launcher'
    $needles = @(Get-ObjectArray (Get-ObjectProperty $launcher 'processMatchAny'))
    $processName = ''
    $health = Get-ObjectProperty $Hub 'health'
    $kind = Get-ObjectProperty $health 'kind'
    if ((Get-ObjectProperty $Hub 'name') -eq 'MemHub') {
        $workingDirectory = Resolve-OwnerPath ([string](Get-ObjectProperty $launcher 'workingDirectory')) $root
        if ($workingDirectory) { $needles += Join-Path $workingDirectory 'dist\src\main.js' }
    }
    if ($kind -eq 'process') {
        $processName = [string](Get-ObjectProperty $health 'processName')
        $needles += [string](Get-ObjectProperty $health 'commandLineContains')
    }
    $matches = @(Find-ProcessesByCommandLine -Needles $needles -ProcessName $processName -StrictProbe:($kind -ne 'static'))
    return [pscustomobject]@{ running = ($matches.Count -gt 0); processIds = @($matches | ForEach-Object { $_.ProcessId }); matchCount = $matches.Count }
}

function Resolve-OwnerPath([string]$Path, [string]$ProjectRoot) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return '' }
    $expanded = [Environment]::ExpandEnvironmentVariables($Path)
    if ([IO.Path]::IsPathRooted($expanded)) { return (Get-NormalizedPath $expanded) }
    return (Get-NormalizedPath (Join-Path $ProjectRoot $expanded))
}

function Get-RestartGuardIntegration([object]$Config, [string]$ProjectRoot) {
    $owner = Get-ObjectProperty $Config 'owner'
    $scriptValue = [string](Get-ObjectProperty $owner 'restartGuardScript')
    if ([string]::IsNullOrWhiteSpace($scriptValue)) { $scriptValue = 'scripts\post_boot_restart_guard.py' }
    $stateValue = [string](Get-ObjectProperty $owner 'restartGuardState')
    if ([string]::IsNullOrWhiteSpace($stateValue)) { $stateValue = 'var\post-boot-restart-guard\state.json' }
    $scriptPath = Resolve-OwnerPath $scriptValue $ProjectRoot
    $statePath = Resolve-OwnerPath $stateValue $ProjectRoot
    return [pscustomobject]@{
        scriptPath = $scriptPath
        statePath = $statePath
        scriptPresent = (-not [string]::IsNullOrWhiteSpace($scriptPath) -and (Test-Path -LiteralPath $scriptPath -PathType Leaf))
    }
}

function Quote-ProcessArgument([object]$Value) {
    $text = [string]$Value
    if ($text.Length -eq 0) { return '""' }
    if ($text -notmatch '[\s"]') { return $text }
    return '"' + ($text -replace '"', '\"') + '"'
}

function Invoke-WindowlessProcessCapture([string]$FilePath, [array]$Arguments, [int]$TimeoutSeconds) {
    $argumentLine = (@($Arguments | ForEach-Object { Quote-ProcessArgument $_ }) -join ' ')
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = $FilePath
    $startInfo.Arguments = $argumentLine
    $startInfo.WorkingDirectory = $root
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    $process = $null
    try {
        $process = [System.Diagnostics.Process]::Start($startInfo)
    } catch {
        return [pscustomobject]@{ started = $false; timedOut = $false; exitCode = 2; stdout = ''; stderr = ''; error = $_.Exception.Message }
    }
    try {
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
            try { $process.Kill() } catch { }
            return [pscustomobject]@{ started = $true; timedOut = $true; exitCode = 2; stdout = ''; stderr = ''; error = 'process-timeout' }
        }
        return [pscustomobject]@{ started = $true; timedOut = $false; exitCode = [int]$process.ExitCode; stdout = $stdout.Result; stderr = $stderr.Result; error = '' }
    } finally {
        $process.Dispose()
    }
}

function Invoke-PostBootPython([array]$Arguments, [int]$TimeoutSeconds = 10) {
    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if ($null -eq $pythonCommand) {
        return [pscustomobject]@{ started = $false; timedOut = $false; exitCode = 2; stdout = ''; stderr = ''; error = 'python-not-found'; json = $null }
    }
    $completed = Invoke-WindowlessProcessCapture $pythonCommand.Source $Arguments $TimeoutSeconds
    $parsed = $null
    if (-not [string]::IsNullOrWhiteSpace($completed.stdout)) {
        try { $parsed = $completed.stdout | ConvertFrom-Json } catch { $parsed = $null }
    }
    return [pscustomobject]@{
        started = [bool]$completed.started
        timedOut = [bool]$completed.timedOut
        exitCode = [int]$completed.exitCode
        stdout = [string]$completed.stdout
        stderr = [string]$completed.stderr
        error = [string]$completed.error
        json = $parsed
    }
}

function Get-CentralRestartGuardDecision([object]$Hub, [object]$Guard, [object]$Config, [string]$ProjectRoot) {
    $integration = Get-RestartGuardIntegration $Config $ProjectRoot
    if (-not [bool]$integration.scriptPresent) { return $null }
    $name = [string](Get-ObjectProperty $Hub 'name')
    $windowSeconds = [int](Get-ObjectProperty $Guard 'windowMinutes') * 60
    $healthyResetSeconds = [int](Get-ObjectProperty $Guard 'healthyClearMinutes') * 60
    $args = @(
        '-B', [string]$integration.scriptPath,
        '--state', [string]$integration.statePath,
        '--max-retries', [string]([int](Get-ObjectProperty $Guard 'maxAttempts')),
        '--window-seconds', [string]$windowSeconds,
        '--healthy-reset-seconds', [string]$healthyResetSeconds,
        'authorize', '--service', $name, '--json', '--reason', 'post_boot_hubs_owner'
    )
    $completed = Invoke-PostBootPython $args 10
    $decision = $completed.json
    if (($completed.exitCode -in @(0, 3, 4)) -and $null -ne $decision) {
        $retry = Get-ObjectProperty $decision 'retry'
        return [pscustomobject]@{
            allowed = [bool](Get-ObjectProperty $decision 'allowed')
            reason = [string](Get-ObjectProperty $decision 'reason')
            attemptsInWindow = [int](Get-ObjectProperty $retry 'used')
            maxAttempts = [int](Get-ObjectProperty $retry 'max')
            statePath = [string]$integration.statePath
            backend = 'post_boot_restart_guard.py'
            status = [string](Get-ObjectProperty $decision 'status')
        }
    }
    $reason = 'central-guard-invocation-error'
    if (-not [string]::IsNullOrWhiteSpace($completed.error)) { $reason += ':' + $completed.error }
    if (-not [string]::IsNullOrWhiteSpace($completed.stderr)) { $reason += ':' + ($completed.stderr -replace '\s+', ' ') }
    return [pscustomobject]@{
        allowed = $false
        reason = $reason
        attemptsInWindow = 0
        maxAttempts = [int](Get-ObjectProperty $Guard 'maxAttempts')
        statePath = [string]$integration.statePath
        backend = 'post_boot_restart_guard.py-error'
        status = 'GUARD_ERROR'
    }
}

function Record-CentralRestartGuardFailure([object]$Hub, [object]$Guard, [object]$Config, [string]$ProjectRoot, [string]$ErrorText) {
    $integration = Get-RestartGuardIntegration $Config $ProjectRoot
    if (-not [bool]$integration.scriptPresent -or [string]::IsNullOrWhiteSpace($ErrorText)) { return $null }
    $name = [string](Get-ObjectProperty $Hub 'name')
    $windowSeconds = [int](Get-ObjectProperty $Guard 'windowMinutes') * 60
    $healthyResetSeconds = [int](Get-ObjectProperty $Guard 'healthyClearMinutes') * 60
    $reason = $ErrorText
    if ($reason.Length -gt 500) { $reason = $reason.Substring(0, 500) }
    $args = @(
        '-B', [string]$integration.scriptPath,
        '--state', [string]$integration.statePath,
        '--max-retries', [string]([int](Get-ObjectProperty $Guard 'maxAttempts')),
        '--window-seconds', [string]$windowSeconds,
        '--healthy-reset-seconds', [string]$healthyResetSeconds,
        'failure', '--service', $name, '--json', '--exit-code', '1', '--reason', $reason
    )
    return (Invoke-PostBootPython $args 10)
}

function Record-CentralRestartGuardHealthy([object]$Hub, [object]$Guard, [object]$Config, [string]$ProjectRoot) {
    $integration = Get-RestartGuardIntegration $Config $ProjectRoot
    if (-not [bool]$integration.scriptPresent) { return $null }
    $name = [string](Get-ObjectProperty $Hub 'name')
    $windowSeconds = [int](Get-ObjectProperty $Guard 'windowMinutes') * 60
    $healthyResetSeconds = [int](Get-ObjectProperty $Guard 'healthyClearMinutes') * 60
    $args = @(
        '-B', [string]$integration.scriptPath,
        '--state', [string]$integration.statePath,
        '--max-retries', [string]([int](Get-ObjectProperty $Guard 'maxAttempts')),
        '--window-seconds', [string]$windowSeconds,
        '--healthy-reset-seconds', [string]$healthyResetSeconds,
        'healthy', '--service', $name, '--json'
    )
    return (Invoke-PostBootPython $args 10)
}

function Get-OsBootId() {
    $os = Get-CimInstance Win32_OperatingSystem -ErrorAction Stop
    return $os.LastBootUpTime.ToUniversalTime().ToString('yyyyMMddHHmmss')
}

function Get-HubStatePath([string]$BaseStateRoot, [string]$Name) {
    $safe = ($Name -replace '[^A-Za-z0-9_.-]', '_')
    return (Join-Path $BaseStateRoot ($safe + '.state.json'))
}

function New-HubState([string]$Name) {
    return [pscustomobject]@{
        schema = 'post-boot-hub-restart-state/v1'
        hub = $Name
        bootId = ''
        attempts = @()
        held = $false
        fatalHold = $false
        holdReason = ''
        firstHealthyAtUtc = ''
        lastStartAtUtc = ''
        lastError = ''
    }
}

function Read-HubState([string]$BaseStateRoot, [string]$Name) {
    $path = Get-HubStatePath $BaseStateRoot $Name
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return (New-HubState $Name) }
    try {
        $state = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
        if ([string](Get-ObjectProperty $state 'hub') -ne $Name) { return (New-HubState $Name) }
        return $state
    } catch {
        return (New-HubState $Name)
    }
}

function Save-HubState([string]$BaseStateRoot, [string]$Name, [object]$State) {
    [void][IO.Directory]::CreateDirectory($BaseStateRoot)
    Write-JsonAtomic -Path (Get-HubStatePath $BaseStateRoot $Name) -Object $State
}

function ConvertTo-UtcIso([datetime]$Value) {
    return $Value.ToUniversalTime().ToString('o')
}

function ConvertFrom-UtcIso([string]$Text) {
    if ([string]::IsNullOrWhiteSpace($Text)) { return $null }
    try {
        return [datetime]::Parse($Text, [System.Globalization.CultureInfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::RoundtripKind).ToUniversalTime()
    } catch {
        return $null
    }
}

function Normalize-HubStateForBoot([object]$State, [object]$Guard) {
    $bootId = Get-OsBootId
    if ([string](Get-ObjectProperty $State 'bootId') -ne $bootId) {
        Set-ObjectProperty $State 'bootId' $bootId
        Set-ObjectProperty $State 'firstHealthyAtUtc' ''
        if (-not [bool](Get-ObjectProperty $State 'fatalHold')) {
            Set-ObjectProperty $State 'attempts' @()
            Set-ObjectProperty $State 'held' $false
            Set-ObjectProperty $State 'holdReason' ''
        }
    }
    $windowMinutes = [int](Get-ObjectProperty $Guard 'windowMinutes')
    $cutoff = [datetime]::UtcNow.AddMinutes(-1 * $windowMinutes)
    $kept = @()
    foreach ($attempt in @(Get-ObjectArray (Get-ObjectProperty $State 'attempts'))) {
        $when = ConvertFrom-UtcIso ([string]$attempt)
        if ($null -ne $when -and $when -ge $cutoff) { $kept += [string]$attempt }
    }
    Set-ObjectProperty $State 'attempts' $kept
    return $State
}

function Get-RestartGuardDecision([object]$Hub, [object]$Guard, [string]$BaseStateRoot, [object]$Config) {
    $centralDecision = Get-CentralRestartGuardDecision $Hub $Guard $Config $root
    if ($null -ne $centralDecision) { return $centralDecision }
    $name = [string](Get-ObjectProperty $Hub 'name')
    $state = Normalize-HubStateForBoot (Read-HubState $BaseStateRoot $name) $Guard
    $maxAttempts = [int](Get-ObjectProperty $Guard 'maxAttempts')
    $attemptCount = @(Get-ObjectArray (Get-ObjectProperty $state 'attempts')).Count
    $allowed = $true
    $reason = 'restart-budget-available'
    if ([bool](Get-ObjectProperty $state 'fatalHold')) {
        $allowed = $false
        $reason = 'fatal-auth-hold-preserved'
    } elseif ([bool](Get-ObjectProperty $state 'held')) {
        $allowed = $false
        $reason = [string](Get-ObjectProperty $state 'holdReason')
        if ([string]::IsNullOrWhiteSpace($reason)) { $reason = 'restart-budget-held' }
    } elseif ($attemptCount -ge $maxAttempts) {
        $allowed = $false
        $reason = "restart-budget-exhausted-$attemptCount-of-$maxAttempts"
        Set-ObjectProperty $state 'held' $true
        Set-ObjectProperty $state 'holdReason' $reason
    }
    Save-HubState $BaseStateRoot $name $state
    return [pscustomobject]@{ allowed = $allowed; reason = $reason; attemptsInWindow = $attemptCount; maxAttempts = $maxAttempts; statePath = (Get-HubStatePath $BaseStateRoot $name); backend = 'local-fallback'; status = $(if ($allowed) { 'ALLOW_RESTART' } else { 'HOLD_UNRECOVERABLE' }) }
}

function Record-HubStartAttempt([object]$Hub, [object]$Guard, [string]$BaseStateRoot, [string]$ErrorText, [object]$Config) {
    $integration = Get-RestartGuardIntegration $Config $root
    if ([bool]$integration.scriptPresent) {
        $failureCompleted = $null
        if (-not [string]::IsNullOrWhiteSpace($ErrorText)) {
            $failureCompleted = Record-CentralRestartGuardFailure $Hub $Guard $Config $root $ErrorText
        }
        return [pscustomobject]@{
            backend = 'post_boot_restart_guard.py'
            statePath = [string]$integration.statePath
            failureRecorded = ($null -ne $failureCompleted -and $failureCompleted.exitCode -eq 0)
            centralFailureExitCode = $(if ($null -eq $failureCompleted) { $null } else { [int]$failureCompleted.exitCode })
        }
    }
    $name = [string](Get-ObjectProperty $Hub 'name')
    $state = Normalize-HubStateForBoot (Read-HubState $BaseStateRoot $name) $Guard
    $attempts = @(Get-ObjectArray (Get-ObjectProperty $state 'attempts'))
    $attempts += (ConvertTo-UtcIso ([datetime]::UtcNow))
    Set-ObjectProperty $state 'attempts' $attempts
    Set-ObjectProperty $state 'lastStartAtUtc' (ConvertTo-UtcIso ([datetime]::UtcNow))
    Set-ObjectProperty $state 'lastError' $ErrorText
    Save-HubState $BaseStateRoot $name $state
    return $state
}

function Update-HubHealthyState([object]$Hub, [object]$Guard, [string]$BaseStateRoot, [object]$Config) {
    $integration = Get-RestartGuardIntegration $Config $root
    if ([bool]$integration.scriptPresent) {
        $completed = Record-CentralRestartGuardHealthy $Hub $Guard $Config $root
        return [pscustomobject]@{
            backend = 'post_boot_restart_guard.py'
            statePath = [string]$integration.statePath
            centralHealthyExitCode = $(if ($null -eq $completed) { $null } else { [int]$completed.exitCode })
        }
    }
    $name = [string](Get-ObjectProperty $Hub 'name')
    $state = Normalize-HubStateForBoot (Read-HubState $BaseStateRoot $name) $Guard
    $now = [datetime]::UtcNow
    $firstText = [string](Get-ObjectProperty $state 'firstHealthyAtUtc')
    if ([string]::IsNullOrWhiteSpace($firstText)) {
        Set-ObjectProperty $state 'firstHealthyAtUtc' (ConvertTo-UtcIso $now)
    } else {
        $first = ConvertFrom-UtcIso $firstText
        $clearMinutes = [int](Get-ObjectProperty $Guard 'healthyClearMinutes')
        if ($null -ne $first -and ($now - $first).TotalMinutes -ge $clearMinutes) {
            Set-ObjectProperty $state 'attempts' @()
            if (-not [bool](Get-ObjectProperty $state 'fatalHold')) {
                Set-ObjectProperty $state 'held' $false
                Set-ObjectProperty $state 'holdReason' ''
            }
        }
    }
    Save-HubState $BaseStateRoot $name $state
    return $state
}

function Start-HubLauncher([object]$Hub) {
    $launcher = Get-ObjectProperty $Hub 'launcher'
    if (-not (Test-WindowlessLauncher $launcher)) { throw 'launcher-not-windowless' }
    $execute = [string](Get-ObjectProperty $launcher 'execute')
    $arguments = [string](Get-ObjectProperty $launcher 'arguments')
    $workingDirectory = Resolve-OwnerPath ([string](Get-ObjectProperty $launcher 'workingDirectory')) $root
    if (-not $workingDirectory -or -not (Test-Path -LiteralPath $workingDirectory -PathType Container)) {
        throw 'hub-launcher-working-directory-missing'
    }
    $startArgs = @{
        FilePath = $execute
        WorkingDirectory = $workingDirectory
        WindowStyle = 'Hidden'
        PassThru = $true
        ErrorAction = 'Stop'
    }
    if (-not [string]::IsNullOrWhiteSpace($arguments)) { $startArgs['ArgumentList'] = $arguments }
    $process = Start-Process @startArgs
    return $process
}

function Invoke-OpenClawGateway([string]$Mode, [string]$ProjectRoot) {
    $taskName = 'OpenClaw Gateway'
    $mutex = [System.Threading.Mutex]::new($false, 'Global\PostBootHubLaunch_OpenClaw_Gateway')
    $acquired = $false
    $plan = [ordered]@{ status = 'ALREADY_RUNNING'; mode = $Mode; service = $taskName; reasonCode = 'ALREADY_RUNNING'; mutated = $false; exitCode = 0 }
    try {
        if ($Mode -eq 'Ensure') {
            $acquired = Try-EnterHubMutex $mutex
            if (-not $acquired) { return $plan }
        }
        $config = Get-Content -LiteralPath (Join-Path $ProjectRoot 'configs\post-boot.d\openclaw.json') -Raw -Encoding UTF8 | ConvertFrom-Json
        $service = @($config.services | Where-Object { $_.id -eq 'openclaw-gateway' })[0]
        $workingDirectory = Resolve-OwnerPath $service.launcher.workingDirectory $ProjectRoot
        $plan.workingDirectory = $workingDirectory
        $snapshot = Get-HubTaskSnapshot $taskName ''
        if ($snapshot.present -and $snapshot.state -eq 'Running' -and $Mode -eq 'Ensure') { return $plan }

        $probe = Invoke-PostBootPython @('-B', (Resolve-OwnerPath $service.probe.script $ProjectRoot), '--json') 30
        $serviceProbe = Get-ObjectProperty $probe.json 'service'
        $probeStatus = [string](Get-ObjectProperty $serviceProbe 'status')
        $plan.probeStatus = $probeStatus
        $launchStatus = Get-ObjectProperty (Get-ObjectProperty $probe.json 'launchContract') 'status'
        $processCount = [int](Get-ObjectProperty $serviceProbe 'matchingProcessCount')
        $readyToStart = ($probe.exitCode -eq 0 -and $probeStatus -eq 'on_demand_inactive' -and $launchStatus -eq 'pass' -and $processCount -eq 0)
        $readyToStart = $readyToStart -and $snapshot.present -and $snapshot.enabled -and $snapshot.state -eq 'Ready' -and
            $workingDirectory -and (Test-Path -LiteralPath $workingDirectory -PathType Container) -and
            [IO.Path]::IsPathRooted($snapshot.actionWorkingDirectory) -and (Get-NormalizedPath $snapshot.actionWorkingDirectory) -eq $workingDirectory -and
            $snapshot.multipleInstancesPolicy -eq 'IgnoreNew' -and (Get-NormalizedPath $snapshot.actionCommand) -eq (Get-NormalizedPath $service.scheduledTask.action.execute) -and
            $snapshot.actionArguments -eq $service.scheduledTask.action.arguments
        $running = ($probeStatus -eq 'healthy' -or ($probeStatus -in @('cold_start_pending', 'on_demand_inactive') -and $processCount -gt 0) -or ($snapshot.present -and $snapshot.state -eq 'Running'))
        $plan.reasonCode = if ($running) { 'ALREADY_RUNNING' } elseif ($readyToStart) { 'TASK_READY' } else { 'OPENCLAW_LAUNCH_HOLD' }
        if ($Mode -eq 'DryRun') {
            $plan.status = 'DRY_RUN'
            $plan.wouldLaunch = $readyToStart
        } elseif ($running) {
            return $plan
        } elseif ($readyToStart) {
            try {
                Start-ScheduledTask -TaskPath '\' -TaskName $taskName -ErrorAction Stop
                $plan.status = 'START_REQUESTED'
                $plan.mutated = $true
            } catch {
                if ((Get-ObjectProperty (Get-HubTaskSnapshot $taskName '') 'state') -ne 'Running') { throw }
                $plan.reasonCode = 'ALREADY_RUNNING'
            }
        } else {
            $plan.status = 'HOLD'
            $plan.exitCode = 2
        }
        return $plan
    } finally {
        if ($acquired) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}

function Get-HubMap([array]$Hubs) {
    $map = @{}
    foreach ($hub in $Hubs) { $map[[string](Get-ObjectProperty $hub 'name')] = $hub }
    return $map
}

function Get-DependencyHealthFailures([object]$Hub, [hashtable]$HubMap, [bool]$AllowStaticHealth) {
    $failures = @()
    foreach ($dependencyName in @(Get-ObjectArray (Get-ObjectProperty $Hub 'dependsOn'))) {
        $dependency = $HubMap[[string]$dependencyName]
        if ($null -eq $dependency) {
            $failures += [string]$dependencyName + ':missing'
            continue
        }
        $health = Test-HubHealth $dependency $AllowStaticHealth
        if (-not $health.healthy -or -not (Get-HubLaunchPresence $dependency $health).healthy) {
            $failures += ([string]$dependencyName + ':' + [string]$health.detail)
        }
    }
    return $failures
}

function Get-HubLaunchPresence([object]$Hub, [object]$Health) {
    $healthConfig = Get-ObjectProperty $Hub 'health'
    if ($Health.kind -eq 'static') {
        return @{ healthy = [bool]$Health.healthy; running = $false; blocked = $false; detail = '' }
    }
    if ($Health.kind -eq 'process' -and [bool](Get-ObjectProperty $Health 'heartbeatCorroborated')) {
        return @{ healthy = $true; running = $true; blocked = $false; detail = [string]$Health.detail }
    }
    try {
        $owners = @()
        if ($Health.kind -eq 'http') { $owners = @(Get-HubListenerOwners ([string]$healthConfig.url) | Select-Object -Unique) }
        $launcher = Test-HubLauncherRunning $Hub
        $unverified = @($owners | Where-Object { $_ -notin $launcher.processIds }).Count -gt 0
        if ($unverified) { return @{ healthy = $false; running = $false; blocked = $true; detail = 'listener-owner-unverified' } }
        $healthy = [bool]$Health.healthy -and ($Health.kind -ne 'http' -or $owners.Count -gt 0)
        # S4U startup may still be queued or invisible in this logon session.
        # A second launcher here would race the boot owner before it binds.
        $taskName = [string](Get-ObjectProperty $Hub 'taskName')
        $arguments = [string](Get-ObjectProperty (Get-ObjectProperty $Hub 'launcher') 'arguments')
        $scriptPattern = '(?:^|\s)-File\s+"?([^"]+\.ps1)"?(?:\s|$)'
        if ($Ensure -and -not $healthy -and -not $launcher.running -and $taskName -in 'MemHub','MemHubWaveRunner' -and
                $arguments -match $scriptPattern) {
            $launchScript = $Matches[1]
            $active = @(Get-ScheduledTask -TaskPath '\' -TaskName ($taskName + '*') -ErrorAction Stop | Where-Object {
                $_.TaskName -eq $taskName -and $_.State -in 'Queued','Running' -and
                    $_.Actions[0].Arguments -match $scriptPattern -and $Matches[1] -eq $launchScript
            })
            if ($active.Count -gt 0) {
                return @{ healthy = $false; running = $true; blocked = $false; detail = 'scheduled owner queued or running' }
            }
        }
        return @{ healthy = $healthy; running = [bool]$launcher.running; blocked = $false; detail = 'verified launcher or listener process already present' }
    } catch {
        return @{ healthy = $false; running = $false; blocked = $true; detail = 'listener-or-process-inspection-failed' }
    }
}

function Try-EnterHubMutex([System.Threading.Mutex]$Mutex) {
    try { return $Mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { return $true }
}

function Invoke-HubEnsurePass([array]$SelectedHubs, [array]$AllHubs, [object]$Config, [string]$BaseStateRoot) {
    $hubMap = Get-HubMap $AllHubs
    $guard = Get-ObjectProperty $Config 'restartGuard'
    $testMode = Get-ObjectProperty $Config 'testMode'
    $allowStaticHealth = ($null -ne $testMode -and [bool](Get-ObjectProperty $testMode 'allowStaticHealth'))
    $results = @()
    foreach ($hub in $SelectedHubs) {
        $results += Invoke-LockedHubCheck $hub $hubMap $guard $BaseStateRoot $Config $allowStaticHealth
    }
    return $results
}

function Invoke-LockedHubCheck([object]$Hub, [hashtable]$HubMap, [object]$Guard, [string]$BaseStateRoot, [object]$Config, [bool]$AllowStaticHealth) {
    $name = [string](Get-ObjectProperty $Hub 'name')
    $safeName = $name -replace '[^A-Za-z0-9_.-]', '_'
    $mutex = [System.Threading.Mutex]::new($false, ('Global\PostBootHubLaunch_' + $safeName))
    $acquired = $false
    try {
        $acquired = Try-EnterHubMutex $mutex
        if (-not $acquired) {
            return [pscustomobject]@{ name = $name; action = 'attach-launch-active'; healthy = $false; reasonCode = 'ALREADY_RUNNING'; detail = 'launch check already in progress'; processId = 0; dependsOn = @($Hub.dependsOn) }
        }
        return Invoke-HubCheck $Hub $HubMap $Guard $BaseStateRoot $Config $AllowStaticHealth
    } finally {
        if ($acquired) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}

function Invoke-HubCheck([object]$Hub, [hashtable]$HubMap, [object]$Guard, [string]$BaseStateRoot, [object]$Config, [bool]$AllowStaticHealth) {
        $name = [string](Get-ObjectProperty $hub 'name')
        $health = Test-HubHealth $hub $allowStaticHealth
        $presence = @{ healthy = $false }
        if (-not $health.authHold) { $presence = Get-HubLaunchPresence $hub $health }
        $action = ''
        $detail = [string]$health.detail
        $processId = 0
        if ($presence.healthy) {
            Update-HubHealthyState $hub $guard $BaseStateRoot $Config | Out-Null
            $action = 'attach-healthy'
        } elseif ([bool](Get-ObjectProperty $health 'authHold')) {
            $statusCode = [int](Get-ObjectProperty $health 'statusCode')
            $holdReason = "http-$statusCode-auth-hold"
            $integration = Get-RestartGuardIntegration $Config $root
            if ([bool]$integration.scriptPresent) {
                Record-CentralRestartGuardFailure $hub $guard $Config $root ("HTTP $statusCode $($health.detail)") | Out-Null
            } else {
                $localState = Normalize-HubStateForBoot (Read-HubState $BaseStateRoot $name) $Guard
                Set-ObjectProperty $localState 'fatalHold' $true
                Set-ObjectProperty $localState 'held' $true
                Set-ObjectProperty $localState 'holdReason' $holdReason
                Set-ObjectProperty $localState 'lastError' ([string]$health.detail)
                Save-HubState $BaseStateRoot $name $localState
            }
            $action = 'auth-hold'
            $detail = "fatal HTTP $statusCode auth/quota hold (no retry): " + [string]$health.detail
        } else {
            if ($presence.blocked) {
                $action = 'restart-hold'
                $detail = $presence.detail
            } elseif ($presence.running) {
                $action = 'attach-starting'
                $detail = $presence.detail
            } else {
                $dependencyFailures = @(Get-DependencyHealthFailures $hub $hubMap $allowStaticHealth)
                if ($dependencyFailures.Count -gt 0) {
                    $action = 'blocked-dependency'
                    $detail = 'dependency unhealthy; start refused: ' + ($dependencyFailures -join '; ')
                } else {
                    $decision = Get-RestartGuardDecision $hub $guard $BaseStateRoot $Config
                    if (-not [bool]$decision.allowed) {
                        $action = 'restart-hold'
                        $detail = 'bounded restart guard refused start: ' + [string]$decision.reason
                    } else {
                        $startError = ''
                        try {
                            $process = Start-HubLauncher $hub
                            $processId = [int]$process.Id
                            $action = 'started'
                            $detail = "started pid=$processId windowlessly after health-first miss"
                        } catch {
                            $startError = $_.Exception.Message
                            $action = 'start-error'
                            $detail = 'start failed: ' + $startError
                        }
                        Record-HubStartAttempt $hub $guard $BaseStateRoot $startError $Config | Out-Null
                    }
                }
            }
        }
        return [pscustomobject]@{
            name = $name
            action = $action
            healthy = $presence.healthy
            reasonCode = if ($action -in @('attach-healthy', 'attach-starting')) { 'ALREADY_RUNNING' } else { '' }
            detail = $detail
            processId = $processId
            dependsOn = @(Get-ObjectArray (Get-ObjectProperty $hub 'dependsOn'))
        }
}

function Invoke-HubEnsure([array]$SelectedHubs, [array]$AllHubs, [object]$Config, [string]$BaseStateRoot) {
    $results = @(Invoke-HubEnsurePass $SelectedHubs $AllHubs $Config $BaseStateRoot)
    return [ordered]@{
        status = 'ENSURE_OK'
        reasonCode = if (@($results | Where-Object { $_.reasonCode -ne 'ALREADY_RUNNING' }).Count -eq 0) { 'ALREADY_RUNNING' } else { '' }
        mode = 'Ensure'
        mutated = @($results | Where-Object { $_.action -notin @('attach-launch-active', 'attach-starting', 'blocked-dependency') }).Count -gt 0
        healthFirstAttachCount = @($results | Where-Object { $_.action -eq 'attach-healthy' }).Count
        dependencyBlockedCount = @($results | Where-Object { $_.action -eq 'blocked-dependency' }).Count
        restartHeldCount = @($results | Where-Object { $_.action -eq 'restart-hold' }).Count
        startedCount = @($results | Where-Object { $_.action -eq 'started' }).Count
        results = $results
    }
}

function Invoke-HubSupervise([array]$SelectedHubs, [array]$AllHubs, [object]$Config, [string]$BaseStateRoot, [int]$IterationCap, [int]$RequestedPollSeconds) {
    if ($SelectedHubs.Count -ne 1) { throw 'supervise-requires-exactly-one-hub-use-Only' }
    $hub = $SelectedHubs[0]
    $name = [string](Get-ObjectProperty $hub 'name')
    $guard = Get-ObjectProperty $Config 'restartGuard'
    $poll = $RequestedPollSeconds
    if ($poll -le 0) { $poll = [int](Get-ObjectProperty $guard 'pollSeconds') }
    if ($poll -lt 1) { $poll = 15 }
    $safeName = ($name -replace '[^A-Za-z0-9_.-]', '_')
    $mutexName = 'Local\PostBootHubsOwner_' + $safeName
    $mutex = New-Object System.Threading.Mutex($false, $mutexName)
    $acquired = $false
    try {
        $acquired = Try-EnterHubMutex $mutex
        if (-not $acquired) {
            return [ordered]@{
                status = 'SUPERVISOR_ALREADY_ACTIVE'
                reasonCode = 'ALREADY_RUNNING'
                mode = 'Supervise'
                hub = $name
                action = 'attach-supervisor-active'
                mutated = $false
                detail = 'second supervisor exited 0 to avoid duplicate launcher and 0x800710E0 re-trigger noise'
            }
        }
        $iterations = 0
        $lastResults = @()
        do {
            $lastResults = @(Invoke-HubEnsurePass $SelectedHubs $AllHubs $Config $BaseStateRoot)
            $iterations += 1
            if ($IterationCap -gt 0 -and $iterations -ge $IterationCap) { break }
            Start-Sleep -Seconds $poll
        } while ($true)
        return [ordered]@{
            status = 'SUPERVISE_OK'
            mode = 'Supervise'
            hub = $name
            iterations = $iterations
            mutated = $true
            lastPass = $lastResults
        }
    } finally {
        if ($acquired) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}

function Invoke-HubDryRun([array]$SelectedHubs, [object]$Config, [string]$ScriptPath, [string]$ResolvedConfigPath, [string]$ProjectRoot, [string]$MockPath) {
    $contract = Get-ObjectProperty $Config 'replacementContract'
    $testMode = Get-ObjectProperty $Config 'testMode'
    $allowStaticHealth = ($null -ne $testMode -and [bool](Get-ObjectProperty $testMode 'allowStaticHealth'))
    $rows = @()
    foreach ($hub in $SelectedHubs) {
        $name = [string](Get-ObjectProperty $hub 'name')
        $taskName = [string](Get-ObjectProperty $hub 'taskName')
        $snapshot = Get-HubTaskSnapshot $taskName $MockPath
        $assessment = Get-HubTaskAssessment $hub $snapshot $contract
        $health = Test-HubHealth $hub $allowStaticHealth
        $workingDirectory = Resolve-OwnerPath ([string](Get-ObjectProperty (Get-ObjectProperty $hub 'launcher') 'workingDirectory')) $ProjectRoot
        $replacementXml = New-ReplacementTaskXml $hub $contract $ScriptPath $ResolvedConfigPath $ProjectRoot
        $replacementFacts = Get-TaskFactsFromXmlText $replacementXml
        $replacementCompliance = Test-ReplacementCompliance $replacementFacts $hub $contract
        $rows += [ordered]@{
            name = $name
            taskName = $taskName
            dependsOn = @(Get-ObjectArray (Get-ObjectProperty $hub 'dependsOn'))
            health = [ordered]@{ healthy = [bool]$health.healthy; detail = [string]$health.detail }
            launcherWorkingDirectory = $workingDirectory
            launcherWorkingDirectoryPresent = [bool]($workingDirectory -and (Test-Path -LiteralPath $workingDirectory -PathType Container))
            present = [bool]$assessment.present
            state = [string]$assessment.state
            triggerTypes = @($assessment.triggerTypes)
            restartCount = [int]$assessment.restartCount
            principalLogonType = [string]$assessment.principalLogonType
            defects = @($assessment.defects)
            plannedAction = [string]$assessment.plannedAction
            replacementPreviewCompliant = [bool]$replacementCompliance.compliant
            replacementPreviewProblems = @($replacementCompliance.problems)
        }
    }
    return [ordered]@{
        status = 'DRY_RUN'
        mode = 'DryRun'
        mutated = $false
        dependencyOrder = @($SelectedHubs | ForEach-Object { [string](Get-ObjectProperty $_ 'name') })
        retriggerErrorPrevention = 'single delayed LogonTrigger only; no BootTrigger/TimeTrigger overlap; supervisor mutex; health-first attach; bounded restart guard; windowless hidden launcher'
        hubs = $rows
    }
}

function New-HubBackupContext([string]$BaseStateRoot, [string]$RequestedBackupRoot) {
    if (-not [string]::IsNullOrWhiteSpace($RequestedBackupRoot)) {
        $backupDir = Get-NormalizedPath $RequestedBackupRoot
        if ((Test-Path -LiteralPath $backupDir) -and @(Get-ChildItem -LiteralPath $backupDir -Force -ErrorAction SilentlyContinue).Count -gt 0) {
            throw "backup-root-not-empty: $backupDir"
        }
    } else {
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        $backupDir = Join-Path $BaseStateRoot "backup-$stamp"
        if (Test-Path -LiteralPath $backupDir) {
            $backupDir = Join-Path $BaseStateRoot ("backup-$stamp-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
        }
    }
    Assert-PlainPath $backupDir
    $tasksDir = Join-Path $backupDir 'tasks'
    foreach ($dir in @($backupDir, $tasksDir)) { [void][IO.Directory]::CreateDirectory($dir) }
    return [pscustomobject]@{ backupDir = $backupDir; tasksDir = $tasksDir; manifestPath = (Join-Path $backupDir 'manifest.json') }
}

function Save-HubManifest([object]$Manifest, [string]$Path) {
    Write-JsonAtomic -Path $Path -Object $Manifest
}

function Invoke-HubApply([array]$SelectedHubs, [object]$Config, [string]$ScriptPath, [string]$ResolvedConfigPath, [string]$ProjectRoot, [string]$BaseStateRoot, [string]$RequestedBackupRoot, [string]$MockPath) {
    $contract = Get-ObjectProperty $Config 'replacementContract'
    $context = New-HubBackupContext $BaseStateRoot $RequestedBackupRoot
    $records = [System.Collections.ArrayList]::new()
    $manifest = [ordered]@{
        schema = 'post-boot-hubs-owner-manifest/v1'
        status = 'in-progress'
        mode = 'Apply'
        createdAtUtc = (Get-Date).ToUniversalTime().ToString('o')
        projectRoot = (Get-NormalizedPath $ProjectRoot)
        backupDir = $context.backupDir
        tasks = @()
    }
    Save-HubManifest $manifest $context.manifestPath
    try {
        foreach ($hub in $SelectedHubs) {
            $name = [string](Get-ObjectProperty $hub 'name')
            $taskName = [string](Get-ObjectProperty $hub 'taskName')
            $safeName = ($taskName -replace '[^A-Za-z0-9_.-]', '_')
            $before = Get-HubTaskSnapshot $taskName $MockPath
            $record = [ordered]@{
                name = $name
                taskName = $taskName
                action = 'created'
                wasPresent = [bool]$before.present
                xmlBackup = ''
                xmlSha256 = ''
                defectsBefore = @()
            }
            if ([bool]$before.present) {
                $assessment = Get-HubTaskAssessment $hub $before $contract
                $record['defectsBefore'] = @($assessment.defects)
                $xmlBackup = Join-Path $context.tasksDir ($safeName + '.xml')
                Write-FileAtomic -Path $xmlBackup -Text ([string]$before.xml) -Encoding ([System.Text.UTF8Encoding]::new($false))
                $record['xmlBackup'] = $xmlBackup
                $record['xmlSha256'] = Get-FileSha256 $xmlBackup
                $record['action'] = 'replaced'
            }
            $replacementXml = New-ReplacementTaskXml $hub $contract $ScriptPath $ResolvedConfigPath $ProjectRoot
            Register-HubTaskXml $taskName $replacementXml $MockPath
            $readback = Get-HubTaskSnapshot $taskName $MockPath
            $compliance = Test-ReplacementCompliance $readback $hub $contract
            if (-not [bool]$compliance.compliant) {
                throw "replacement-readback-noncompliant: $taskName " + (@($compliance.problems) -join ',')
            }
            [void]$records.Add($record)
            $manifest['tasks'] = @($records)
            Save-HubManifest $manifest $context.manifestPath
        }
        $manifest['status'] = 'completed'
        $manifest['completedAtUtc'] = (Get-Date).ToUniversalTime().ToString('o')
        Save-HubManifest $manifest $context.manifestPath
    } catch {
        $manifest['status'] = 'failed'
        $manifest['error'] = $_.Exception.Message
        Save-HubManifest $manifest $context.manifestPath
        throw
    }
    return [ordered]@{
        status = 'APPLY_OK'
        mode = 'Apply'
        mutated = $true
        backupDir = $context.backupDir
        manifestPath = $context.manifestPath
        taskCounts = [ordered]@{
            replaced = @($records | Where-Object { $_['action'] -eq 'replaced' }).Count
            created = @($records | Where-Object { $_['action'] -eq 'created' }).Count
        }
        tasks = @($records)
    }
}

function Resolve-HubRollbackManifestPath([string]$BaseStateRoot, [string]$RequestedBackupRoot, [string]$RequestedManifestPath) {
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
    if (-not (Test-Path -LiteralPath $BaseStateRoot -PathType Container)) { throw "rollback-state-root-missing: $BaseStateRoot" }
    $dirs = @(Get-ChildItem -LiteralPath $BaseStateRoot -Directory -Filter 'backup-*' -ErrorAction SilentlyContinue | Sort-Object Name -Descending)
    foreach ($dir in $dirs) {
        $candidate = Join-Path $dir.FullName 'manifest.json'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    throw "rollback-manifest-not-found: $BaseStateRoot"
}

function Invoke-HubRollback([string]$BaseStateRoot, [string]$RequestedBackupRoot, [string]$RequestedManifestPath, [string]$MockPath) {
    $manifestPath = Resolve-HubRollbackManifestPath $BaseStateRoot $RequestedBackupRoot $RequestedManifestPath
    Assert-PlainPath $manifestPath
    $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ((Get-ObjectProperty $manifest 'schema') -ne 'post-boot-hubs-owner-manifest/v1') { throw 'rollback-manifest-schema-mismatch' }
    $results = @()
    foreach ($row in @(Get-ObjectArray (Get-ObjectProperty $manifest 'tasks'))) {
        $taskName = [string](Get-ObjectProperty $row 'taskName')
        $action = [string](Get-ObjectProperty $row 'action')
        if ($action -eq 'replaced') {
            $xmlBackup = [string](Get-ObjectProperty $row 'xmlBackup')
            $expectedHash = [string](Get-ObjectProperty $row 'xmlSha256')
            if (-not (Test-Path -LiteralPath $xmlBackup -PathType Leaf)) { throw "rollback-task-xml-missing: $taskName" }
            if ($expectedHash -and (Get-FileSha256 $xmlBackup) -ne $expectedHash) { throw "rollback-task-xml-hash-mismatch: $taskName" }
            $xmlText = Get-Content -LiteralPath $xmlBackup -Raw -Encoding UTF8
            Register-HubTaskXml $taskName $xmlText $MockPath
            $results += [ordered]@{ taskName = $taskName; action = 'restored-backup-xml' }
        } elseif ($action -eq 'created') {
            Set-HubTaskEnabled $taskName $false $MockPath
            $results += [ordered]@{ taskName = $taskName; action = 'created-task-disabled' }
        } else {
            $results += [ordered]@{ taskName = $taskName; action = 'skipped-unknown-action' }
        }
    }
    return [ordered]@{
        status = 'ROLLBACK_OK'
        mode = 'Rollback'
        mutated = $true
        manifestPath = $manifestPath
        tasks = $results
    }
}

try {
    if ($Only -eq 'OpenClaw Gateway') {
        if ($mode -notin @('DryRun', 'Ensure')) { throw 'openclaw-supports-only-dryrun-or-ensure' }
        $openClawResult = Invoke-OpenClawGateway $mode $root
        $openClawResult.headless = [bool]$Headless
        Write-HubOutput $openClawResult
        exit $openClawResult.exitCode
    }
    Assert-PlainPath $ConfigPath
    if (-not (Test-Path -LiteralPath $ConfigPath -PathType Leaf)) { throw "config-missing: $ConfigPath" }
    $resolvedConfigPath = Get-NormalizedPath $ConfigPath
    $config = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
    Validate-HubConfig $config $root

    $owner = Get-ObjectProperty $config 'owner'
    if ([string]::IsNullOrWhiteSpace($StateRoot)) {
        $configuredStateRoot = [string](Get-ObjectProperty $owner 'stateRoot')
        if ([string]::IsNullOrWhiteSpace($configuredStateRoot)) { $configuredStateRoot = 'var\post-boot-hubs' }
        $StateRoot = if ([IO.Path]::IsPathRooted($configuredStateRoot)) { $configuredStateRoot } else { Join-Path $root $configuredStateRoot }
    }
    if ([string]::IsNullOrWhiteSpace($BackupRoot)) {
        $configuredBackupRoot = [string](Get-ObjectProperty $owner 'backupRoot')
        if (-not [string]::IsNullOrWhiteSpace($configuredBackupRoot) -and [IO.Path]::IsPathRooted($configuredBackupRoot)) {
            $BackupRoot = $configuredBackupRoot
        }
    }

    $allOrderedHubs = @(Get-HubDependencyOrder @(Get-ObjectArray (Get-ObjectProperty $config 'hubs')))
    $selectedHubs = @(Select-Hubs $allOrderedHubs $Only)
    $scriptPath = $PSCommandPath
    if ([string]::IsNullOrWhiteSpace($scriptPath)) { $scriptPath = Join-Path $PSScriptRoot 'post_boot_hubs_ctl.ps1' }
    $scriptPath = Get-NormalizedPath $scriptPath

    $result = if ($mode -eq 'Apply') {
        Invoke-HubApply $selectedHubs $config $scriptPath $resolvedConfigPath $root $StateRoot $BackupRoot $MockSchedulerPath
    } elseif ($mode -eq 'Rollback') {
        Invoke-HubRollback $StateRoot $BackupRoot $ManifestPath $MockSchedulerPath
    } elseif ($mode -eq 'Ensure') {
        Invoke-HubEnsure $selectedHubs $allOrderedHubs $config $StateRoot
    } elseif ($mode -eq 'Supervise') {
        Invoke-HubSupervise $selectedHubs $allOrderedHubs $config $StateRoot $MaxIterations $PollSeconds
    } else {
        Invoke-HubDryRun $selectedHubs $config $scriptPath $resolvedConfigPath $root $MockSchedulerPath
    }
    $result['configPath'] = $resolvedConfigPath
    $result['headless'] = [bool]$Headless
    $result['dependencyOrder'] = @($allOrderedHubs | ForEach-Object { [string](Get-ObjectProperty $_ 'name') })
    Write-HubOutput $result
    exit 0
} catch {
    Write-HubOutput ([ordered]@{
        status = 'ERROR'
        mode = $mode
        error = $_.Exception.Message
        errorLine = $_.InvocationInfo.ScriptLineNumber
        errorPosition = $_.InvocationInfo.Line.Trim()
        mutated = 'unknown'
    })
    exit 1
}
