#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$Run,
    [switch]$DryRun,
    [switch]$Headless,
    [string]$ConfigPath = '',
    [string[]]$Helper = @(),
    [string]$TaskXmlRoot = '',
    [string]$StartupFolder = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
if ($Run -and $DryRun) {
    throw 'mode-conflict: choose only one of -Run or -DryRun'
}
$mode = if ($Run) { 'Run' } else { 'DryRun' }

function Get-ObjectProperty([object]$Object, [string]$Name) {
    if ($null -eq $Object) { return $null }
    $property = $Object.PSObject.Properties[$Name]
    if ($null -eq $property) { return $null }
    return $property.Value
}

function Get-ObjectArray([object]$Value) {
    if ($null -eq $Value) { return @() }
    if ($Value -is [array]) { return @($Value) }
    return @($Value)
}

function Write-HelpersOutput([object]$Object) {
    Write-Output ($Object | ConvertTo-Json -Compress -Depth 14)
}

function Expand-HelperText([string]$Text, [string]$Root) {
    if ($null -eq $Text) { return '' }
    $expanded = $Text.Replace('${projectRoot}', $Root)
    return [Environment]::ExpandEnvironmentVariables($expanded)
}

function Resolve-HelperPath([string]$Path, [string]$Root) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return '' }
    $expanded = Expand-HelperText $Path $Root
    if (($expanded -notmatch '[\\/]') -and -not [IO.Path]::IsPathRooted($expanded)) {
        return $expanded
    }
    if ([IO.Path]::IsPathRooted($expanded)) {
        return [IO.Path]::GetFullPath($expanded)
    }
    return [IO.Path]::GetFullPath((Join-Path $Root $expanded))
}

function Resolve-ConfigPath([string]$Path, [string]$Root) {
    $expanded = [Environment]::ExpandEnvironmentVariables($Path)
    if ([IO.Path]::IsPathRooted($expanded)) {
        return [IO.Path]::GetFullPath($expanded)
    }
    return [IO.Path]::GetFullPath((Join-Path $Root $expanded))
}

function ConvertTo-ComparableText([string]$Text) {
    if ($null -eq $Text) { return '' }
    return $Text.Replace('/', '\').ToLowerInvariant()
}

function Quote-ProcessArgument([object]$Value) {
    $text = [string]$Value
    if ($text.Length -eq 0) { return '""' }
    if ($text -notmatch '[\s"]') { return $text }
    return '"' + ($text -replace '"', '\"') + '"'
}

function Test-PlainExecutableAvailable([string]$Executable) {
    if ([string]::IsNullOrWhiteSpace($Executable)) { return $false }
    if ($Executable -match '[\\/]') {
        return [bool](Test-Path -LiteralPath $Executable -PathType Leaf)
    }
    return [bool](Get-Command $Executable -ErrorAction SilentlyContinue)
}

function Find-ProcessesByCommandLine([string]$ProcessName, [array]$Needles) {
    $cleanNeedles = @($Needles | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) })
    if ($cleanNeedles.Count -eq 0) { return @() }
    if ([string]::IsNullOrWhiteSpace($ProcessName)) {
        $processes = @(Get-CimInstance Win32_Process -ErrorAction Stop)
    } else {
        $escapedName = $ProcessName.Replace("'", "''")
        $processes = @(Get-CimInstance Win32_Process -Filter "Name='$escapedName'" -ErrorAction Stop)
    }

    $matchedProcesses = @()
    foreach ($process in $processes) {
        $commandLine = [string]$process.CommandLine
        if ([string]::IsNullOrWhiteSpace($commandLine)) { continue }
        $comparableCommandLine = ConvertTo-ComparableText $commandLine
        $allNeedlesPresent = $true
        foreach ($needle in $cleanNeedles) {
            $comparableNeedle = ConvertTo-ComparableText ([string]$needle)
            if ($comparableNeedle.Length -eq 0) { continue }
            $pattern = '(?:^|[\\"\s])' + [regex]::Escape($comparableNeedle) + '(?=["\s]|$)'
            if ($comparableCommandLine -notmatch $pattern) {
                $allNeedlesPresent = $false
                break
            }
        }
        if ($allNeedlesPresent) {
            $matchedProcesses += [pscustomobject]@{
                pid = [int]$process.ProcessId
            }
        }
    }
    return @($matchedProcesses)
}

function Find-HelperProcessesFallback([string]$ProcessName, [string[]]$Needles) {
    $processIds = @(Get-Process -Name ([IO.Path]::GetFileNameWithoutExtension($ProcessName)) -ErrorAction SilentlyContinue | ForEach-Object { $_.Id })
    if ($processIds.Count -eq 0) { return }
    $python = Get-Command python.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1
    $probe = @'
import json, os, psutil, sys
pids = [int(value) for value in sys.argv[1].split(',')]
needles = [os.path.normcase(value) for value in sys.argv[2:]]
matches = []
for pid in pids:
    try:
        args = [os.path.normcase(value) for value in psutil.Process(pid).cmdline()]
    except psutil.NoSuchProcess:
        continue
    if needles and all(any(arg == needle or arg.endswith('\\' + needle) for arg in args) for needle in needles):
        matches.append(pid)
print(json.dumps(matches))
'@
    $result = @($probe | & $python.Source -I -B - ($processIds -join ',') @Needles 2>$null)
    if ($LASTEXITCODE -ne 0 -or $result.Count -ne 1) { throw 'helper-process-inspection-failed' }
    $matchedIds = $result[0] | ConvertFrom-Json
    foreach ($processId in $matchedIds) { [pscustomobject]@{ pid = [int]$processId } }
}

function Get-XmlNodeText([xml]$Document, [System.Xml.XmlNamespaceManager]$NamespaceManager, [string]$XPath) {
    $node = $Document.SelectSingleNode($XPath, $NamespaceManager)
    if ($null -eq $node) { return '' }
    return [string]$node.InnerText
}

function Get-TaskFactsFromXmlText([string]$XmlText, [string]$TaskName) {
    $facts = [pscustomobject]@{
        name = $TaskName
        exists = $true
        state = ''
        hidden = $false
        hiddenText = ''
        multipleInstancesPolicy = ''
        actionCount = 0
        actions = @()
        triggerTypes = @()
        parseError = ''
        probeError = ''
        source = ''
    }
    try {
        $document = New-Object System.Xml.XmlDocument
        $document.LoadXml($XmlText)
        $namespaceManager = New-Object System.Xml.XmlNamespaceManager($document.NameTable)
        $namespaceManager.AddNamespace('t', 'http://schemas.microsoft.com/windows/2004/02/mit/task')

        $facts.hiddenText = Get-XmlNodeText $document $namespaceManager '/t:Task/t:Settings/t:Hidden'
        $facts.hidden = ($facts.hiddenText -eq 'true')
        $facts.multipleInstancesPolicy = Get-XmlNodeText $document $namespaceManager '/t:Task/t:Settings/t:MultipleInstancesPolicy'

        $triggerTypes = @()
        foreach ($triggerNode in @($document.SelectNodes('/t:Task/t:Triggers/*', $namespaceManager))) {
            $triggerTypes += [string]$triggerNode.LocalName
        }
        $facts.triggerTypes = @($triggerTypes)

        $actions = @()
        foreach ($actionNode in @($document.SelectNodes('/t:Task/t:Actions/t:Exec', $namespaceManager))) {
            $commandNode = $actionNode.SelectSingleNode('t:Command', $namespaceManager)
            $argumentsNode = $actionNode.SelectSingleNode('t:Arguments', $namespaceManager)
            $workingNode = $actionNode.SelectSingleNode('t:WorkingDirectory', $namespaceManager)
            $actions += [pscustomobject]@{
                command = if ($null -ne $commandNode) { [string]$commandNode.InnerText } else { '' }
                arguments = if ($null -ne $argumentsNode) { [string]$argumentsNode.InnerText } else { '' }
                workingDirectory = if ($null -ne $workingNode) { [string]$workingNode.InnerText } else { '' }
            }
        }
        $facts.actions = @($actions)
        $facts.actionCount = $actions.Count
    } catch {
        $facts.parseError = $_.Exception.Message
    }
    return $facts
}

function Get-ScheduledTaskFacts([string]$TaskName, [string]$ProbeRoot) {
    $missing = [pscustomobject]@{
        name = $TaskName
        exists = $false
        state = ''
        hidden = $false
        hiddenText = ''
        multipleInstancesPolicy = ''
        actionCount = 0
        actions = @()
        triggerTypes = @()
        parseError = ''
        probeError = ''
        source = ''
    }

    if (-not [string]::IsNullOrWhiteSpace($ProbeRoot)) {
        $safeName = ($TaskName -replace '[^A-Za-z0-9_.-]', '_')
        $probePath = Join-Path $ProbeRoot ($safeName + '.xml')
        if (-not (Test-Path -LiteralPath $probePath -PathType Leaf)) {
            $missing.probeError = 'task-xml-probe-missing: ' + $probePath
            return $missing
        }
        $facts = Get-TaskFactsFromXmlText ([IO.File]::ReadAllText($probePath)) $TaskName
        $facts.source = $probePath
        return $facts
    }

    try { $output = & schtasks.exe /query /tn $TaskName /xml 2>$null } catch {
        $missing.probeError = 'schtasks-query-unavailable'
        return $missing
    }
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        $missing.probeError = 'schtasks-query-exit-' + [string]$exitCode
        return $missing
    }
    $facts = Get-TaskFactsFromXmlText (($output -join "`n")) $TaskName
    $facts.source = 'schtasks:/query/xml'
    try {
        $scheduledTask = Get-ScheduledTask -TaskName $TaskName -ErrorAction Stop
        $facts.state = [string]$scheduledTask.State
    } catch {
        if ([string]::IsNullOrWhiteSpace($facts.probeError)) {
            $facts.probeError = 'scheduled-task-state-unavailable'
        }
    }
    return $facts
}

function Get-StartupShortcutFacts([object]$ShortcutContract, [string]$Folder) {
    $name = ''
    if ($null -ne $ShortcutContract) { $name = [string](Get-ObjectProperty $ShortcutContract 'name') }
    $record = [pscustomobject]@{
        name = $name
        present = $false
        path = ''
        targetPath = ''
        arguments = ''
        windowStyle = 0
        windowStyle1 = $false
        probeError = ''
    }
    if ([string]::IsNullOrWhiteSpace($name)) { return $record }

    $effectiveFolder = $Folder
    if ([string]::IsNullOrWhiteSpace($effectiveFolder)) {
        $effectiveFolder = [Environment]::GetFolderPath('Startup')
    }
    if ([string]::IsNullOrWhiteSpace($effectiveFolder)) {
        $record.probeError = 'startup-folder-unavailable'
        return $record
    }

    $path = Join-Path $effectiveFolder $name
    $record.path = [IO.Path]::GetFullPath($path)
    if (-not (Test-Path -LiteralPath $record.path -PathType Leaf)) { return $record }
    $record.present = $true

    $shell = $null
    $shortcut = $null
    try {
        $shell = New-Object -ComObject WScript.Shell
        $shortcut = $shell.CreateShortcut($record.path)
        $record.targetPath = [string]$shortcut.TargetPath
        $record.arguments = [string]$shortcut.Arguments
        $record.windowStyle = [int]$shortcut.WindowStyle
        $record.windowStyle1 = ($record.windowStyle -eq 1)
    } catch {
        $record.probeError = $_.Exception.Message
    } finally {
        if ($null -ne $shortcut) { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($shortcut) }
        if ($null -ne $shell) { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($shell) }
    }
    return $record
}

function Get-ShortcutDefects([object]$ShortcutContract, [object]$Facts) {
    $defects = @()
    if ($null -eq $ShortcutContract) { return $defects }
    $mustNotRemain = [bool](Get-ObjectProperty $ShortcutContract 'mustNotRemain')
    if (-not $mustNotRemain) { return $defects }
    if ([bool]$Facts.present) {
        $defects += 'startup-shortcut-duplicate-present'
        if ([bool]$Facts.windowStyle1) {
            $defects += 'startup-shortcut-winstyle1-visible'
        }
    }
    return $defects
}

function Get-TaskContractDefects([object]$HelperDef, [object]$Facts) {
    $defects = @()
    if (-not [bool]$Facts.exists) {
        $defects += 'scheduled-task-missing'
        return $defects
    }
    if (-not [string]::IsNullOrWhiteSpace([string]$Facts.parseError)) {
        $defects += 'scheduled-task-xml-parse-error'
    }
    if ([bool](Get-ObjectProperty $HelperDef 'hidden') -and -not [bool]$Facts.hidden) {
        $defects += 'scheduled-task-not-hidden'
    }
    $requiredPolicy = [string](Get-ObjectProperty $HelperDef 'multipleInstancesPolicy')
    if (-not [string]::IsNullOrWhiteSpace($requiredPolicy) -and [string]$Facts.multipleInstancesPolicy -ne $requiredPolicy) {
        $defects += 'scheduled-task-multiple-instances-policy-mismatch'
    }
    if ([bool](Get-ObjectProperty $HelperDef 'exactlyOneAction') -and [int]$Facts.actionCount -ne 1) {
        $defects += 'scheduled-task-action-count-not-single'
    }

    $action = Get-ObjectProperty $HelperDef 'action'
    if ($null -ne $action) {
        $expectedExecutable = [string](Get-ObjectProperty $action 'executable')
        if (-not [string]::IsNullOrWhiteSpace($expectedExecutable)) {
            $expectedName = [IO.Path]::GetFileName($expectedExecutable)
            $executableMatched = $false
            foreach ($taskAction in @($Facts.actions)) {
                $actualName = [IO.Path]::GetFileName([string]$taskAction.command)
                if ($actualName.Equals($expectedName, [StringComparison]::OrdinalIgnoreCase)) {
                    $executableMatched = $true
                    break
                }
            }
            if (-not $executableMatched) {
                $defects += 'scheduled-task-action-executable-mismatch'
            }
        }

        $combined = ''
        foreach ($taskAction in @($Facts.actions)) {
            $combined += ([string]$taskAction.command + ' ' + [string]$taskAction.arguments + ' ' + [string]$taskAction.workingDirectory + "`n")
        }
        $comparableCombined = ConvertTo-ComparableText $combined
        foreach ($needle in @(Get-ObjectArray (Get-ObjectProperty $action 'commandLineMustInclude'))) {
            $comparableNeedle = ConvertTo-ComparableText ([string]$needle)
            if ($comparableNeedle.Length -eq 0) { continue }
            if (-not $comparableCombined.Contains($comparableNeedle)) {
                $defects += 'scheduled-task-action-missing-' + $comparableNeedle
            }
        }
    }
    return $defects
}

function Invoke-LockedProcessHelper([object]$Service, [object]$HelperDef, [string]$Mode, [string]$Root, [string]$ShortcutFolder) {
    if ($Mode -eq 'DryRun') { return Invoke-ProcessHelper $Service $HelperDef $Mode $Root $ShortcutFolder }
    $safeId = ([string]$Service.id -replace '[^A-Za-z0-9_.-]', '_')
    $mutex = [System.Threading.Mutex]::new($false, ('Global\PostBootHelperLaunch_' + $safeId))
    $acquired = $false
    try {
        try { $acquired = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $acquired = $true }
        if (-not $acquired) {
            return [ordered]@{ id = $Service.id; name = $Service.name; kind = 'pythonw-process'; action = 'reused'; reasonCode = 'ALREADY_RUNNING'; ok = $true; mutated = $false; spawned = $false; reused = $true; pid = 0; windowless = $true }
        }
        return Invoke-ProcessHelper $Service $HelperDef $Mode $Root $ShortcutFolder
    } finally {
        if ($acquired) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}

function Invoke-ProcessHelper([object]$Service, [object]$HelperDef, [string]$Mode, [string]$Root, [string]$ShortcutFolder) {
    $serviceId = [string](Get-ObjectProperty $Service 'id')
    $executable = Resolve-HelperPath ([string](Get-ObjectProperty $HelperDef 'executable')) $Root
    $scriptPath = Resolve-HelperPath ([string](Get-ObjectProperty $HelperDef 'script')) $Root
    $directoryValue = [string](Get-ObjectProperty $HelperDef 'workingDirectory')
    if ([string]::IsNullOrWhiteSpace($directoryValue)) { $directoryValue = [string](Get-ObjectProperty $Service 'workingDirectory') }
    $workingDirectory = if ($directoryValue.Trim()) { Resolve-ConfigPath (Expand-HelperText $directoryValue $Root) $Root } else { '' }
    $processName = [string](Get-ObjectProperty $HelperDef 'processName')
    if ([string]::IsNullOrWhiteSpace($processName)) {
        $processName = [IO.Path]::GetFileName($executable)
    }

    $needles = @(Get-ObjectArray (Get-ObjectProperty $HelperDef 'commandLineMustInclude'))
    if ($scriptPath -and $scriptPath -notin $needles) { $needles += $scriptPath }
    $matchingProcesses = @()
    $inspectionFailed = $false
    try { $matchingProcesses = @(Find-ProcessesByCommandLine $processName $needles) } catch {
        try { $matchingProcesses = @(Find-HelperProcessesFallback $processName $needles) } catch { $inspectionFailed = $true }
    }
    $alreadyRunning = ($matchingProcesses.Count -gt 0)

    $shortcutContract = Get-ObjectProperty $HelperDef 'startupShortcut'
    $shortcutFacts = Get-StartupShortcutFacts $shortcutContract $ShortcutFolder
    $defects = @(Get-ShortcutDefects $shortcutContract $shortcutFacts)

    $executablePresent = Test-PlainExecutableAvailable $executable
    $scriptPresent = (-not [string]::IsNullOrWhiteSpace($scriptPath)) -and (Test-Path -LiteralPath $scriptPath -PathType Leaf)
    $workingDirectoryPresent = [bool]($workingDirectory -and (Test-Path -LiteralPath $workingDirectory -PathType Container))

    if ($alreadyRunning) {
        $plannedAction = 'reuse-existing'
    } elseif ($inspectionFailed) {
        $plannedAction = 'hold-unverified-process'
    } elseif (-not $executablePresent) {
        $plannedAction = 'hold-missing-executable'
    } elseif (-not $scriptPresent) {
        $plannedAction = 'hold-missing-script'
    } elseif (-not $workingDirectoryPresent) {
        $plannedAction = 'hold-missing-working-directory'
    } else {
        $plannedAction = 'launch'
    }

    $argumentValues = @()
    if (-not [string]::IsNullOrWhiteSpace($scriptPath)) { $argumentValues += $scriptPath }
    foreach ($argument in @(Get-ObjectArray (Get-ObjectProperty $HelperDef 'arguments'))) {
        $argumentValues += Expand-HelperText ([string]$argument) $Root
    }

    $row = [ordered]@{
        id = $serviceId
        name = [string](Get-ObjectProperty $Service 'name')
        kind = 'pythonw-process'
        action = $plannedAction
        ok = ($defects.Count -eq 0 -and ($alreadyRunning -or $plannedAction -eq 'launch'))
        mutated = $false
        spawned = $false
        reused = $false
        pid = 0
        executable = $executable
        executablePresent = $executablePresent
        script = $scriptPath
        scriptPresent = $scriptPresent
        arguments = @($argumentValues)
        workingDirectory = $workingDirectory
        workingDirectoryPresent = $workingDirectoryPresent
        processName = $processName
        commandLineMustInclude = @($needles)
        matchingProcessCount = $matchingProcesses.Count
        matchingProcesses = @($matchingProcesses | Select-Object -First 3)
        singleInstance = [bool](Get-ObjectProperty $HelperDef 'singleInstance')
        startupShortcut = $shortcutFacts
        defects = @($defects)
        windowless = $true
    }

    if ($Mode -eq 'DryRun') {
        $row['wouldLaunch'] = ($plannedAction -eq 'launch')
        $row['wouldReuse'] = ($plannedAction -eq 'reuse-existing')
        return $row
    }

    if ($alreadyRunning) {
        $row['action'] = 'reused'
        $row['reasonCode'] = 'ALREADY_RUNNING'
        $row['ok'] = $true
        $row['reused'] = $true
        $row['pid'] = [int]$matchingProcesses[0].pid
        return $row
    }
    if ($plannedAction -ne 'launch') {
        $row['ok'] = $false
        return $row
    }

    $argumentLine = (@($argumentValues | ForEach-Object { Quote-ProcessArgument $_ }) -join ' ')
    $startParameters = @{
        FilePath = $executable
        WorkingDirectory = $workingDirectory
        WindowStyle = 'Hidden'
        PassThru = $true
        ErrorAction = 'Stop'
    }
    if (-not [string]::IsNullOrWhiteSpace($argumentLine)) { $startParameters['ArgumentList'] = $argumentLine }
    $process = Start-Process @startParameters
    if ($null -eq $process -or $process.Id -le 0) {
        throw ('helper-launch-no-process: ' + $serviceId)
    }
    $row['action'] = 'started'
    $row['mutated'] = $true
    $row['spawned'] = $true
    $row['pid'] = [int]$process.Id
    return $row
}

function Invoke-TaskHelper([object]$Service, [object]$HelperDef, [string]$ProbeRoot, [string]$ShortcutFolder) {
    $serviceId = [string](Get-ObjectProperty $Service 'id')
    $taskName = [string](Get-ObjectProperty $HelperDef 'taskName')
    $facts = Get-ScheduledTaskFacts $taskName $ProbeRoot
    $shortcutContract = Get-ObjectProperty $HelperDef 'startupShortcut'
    $shortcutFacts = Get-StartupShortcutFacts $shortcutContract $ShortcutFolder
    $defects = @(Get-TaskContractDefects $HelperDef $facts)
    $defects += @(Get-ShortcutDefects $shortcutContract $shortcutFacts)
    $ok = ($defects.Count -eq 0)

    return [ordered]@{
        id = $serviceId
        name = [string](Get-ObjectProperty $Service 'name')
        kind = 'scheduled-task'
        action = if ($ok) { 'verify-hidden-task' } else { 'hold-task-contract' }
        ok = $ok
        mutated = $false
        spawned = $false
        reused = $false
        pid = 0
        taskName = $taskName
        task = $facts
        singleInstance = [bool](Get-ObjectProperty $HelperDef 'singleInstance')
        startupShortcut = $shortcutFacts
        defects = @($defects)
        windowless = $true
    }
}

function Assert-HelperConfig([object]$Config) {
    if ([string](Get-ObjectProperty $Config 'schema') -ne 'post-boot-startup-dropin/v1') {
        throw 'config-schema-must-be-post-boot-startup-dropin/v1'
    }
    $services = @(Get-ObjectArray (Get-ObjectProperty $Config 'services'))
    if ($services.Count -eq 0) { throw 'config-services-empty' }
    $seen = @{}
    foreach ($service in $services) {
        $serviceId = [string](Get-ObjectProperty $service 'id')
        if ([string]::IsNullOrWhiteSpace($serviceId)) { throw 'config-service-id-missing' }
        if ($seen.ContainsKey($serviceId)) { throw ('config-service-id-duplicate: ' + $serviceId) }
        $seen[$serviceId] = $true
        if ([string](Get-ObjectProperty $service 'tier') -ne 'tier4_on_task') {
            throw ('config-service-not-tier4: ' + $serviceId)
        }
        $conditions = Get-ObjectProperty $service 'conditions'
        if (-not [bool](Get-ObjectProperty $conditions 'windowless')) {
            throw ('config-service-windowless-required: ' + $serviceId)
        }
        $helperDef = Get-ObjectProperty $service 'helper'
        if ($null -eq $helperDef) { throw ('config-helper-missing: ' + $serviceId) }
        $kind = [string](Get-ObjectProperty $helperDef 'kind')
        if (-not [bool](Get-ObjectProperty $helperDef 'singleInstance')) {
            throw ('config-single-instance-required: ' + $serviceId)
        }
        if ($kind -eq 'pythonw-process') {
            if ([string]::IsNullOrWhiteSpace([string](Get-ObjectProperty $helperDef 'executable'))) {
                throw ('config-process-executable-missing: ' + $serviceId)
            }
            if ([string]::IsNullOrWhiteSpace([string](Get-ObjectProperty $helperDef 'script'))) {
                throw ('config-process-script-missing: ' + $serviceId)
            }
        } elseif ($kind -eq 'scheduled-task') {
            if ([string]::IsNullOrWhiteSpace([string](Get-ObjectProperty $helperDef 'taskName'))) {
                throw ('config-task-name-missing: ' + $serviceId)
            }
            if (-not [bool](Get-ObjectProperty $helperDef 'hidden')) {
                throw ('config-task-hidden-required: ' + $serviceId)
            }
            if ([string](Get-ObjectProperty $helperDef 'multipleInstancesPolicy') -ne 'IgnoreNew') {
                throw ('config-task-ignorenew-required: ' + $serviceId)
            }
        } else {
            throw ('config-helper-kind-unsupported: ' + $serviceId + ':' + $kind)
        }
    }
    return $services
}

try {
    if ([string]::IsNullOrWhiteSpace($ConfigPath)) {
        $candidates = @(
            (Join-Path $projectRoot 'configs\post-boot.d\desktop-helpers.json'),
            (Join-Path $projectRoot 'configs\startup.d\desktop-helpers.json'),
            (Join-Path $projectRoot 'data\agent-handoff\post-boot-20261127\staged_configs\startup.d\desktop-helpers.json')
        )
        $ConfigPath = $candidates[-1]
        foreach ($candidate in $candidates) {
            if (Test-Path -LiteralPath $candidate -PathType Leaf) {
                $ConfigPath = $candidate
                break
            }
        }
    } else {
        $ConfigPath = Resolve-ConfigPath $ConfigPath $projectRoot
    }
    if (-not (Test-Path -LiteralPath $ConfigPath -PathType Leaf)) {
        throw ('helper-config-missing: ' + $ConfigPath)
    }
    $config = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $services = @(Assert-HelperConfig $config)

    $requestedHelpers = @($Helper | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) })
    if ($requestedHelpers.Count -eq 0) {
        $selectedServices = @($services | Where-Object { [bool](Get-ObjectProperty $_ 'enabled') })
    } else {
        $selectedServices = @()
        foreach ($requested in $requestedHelpers) {
            $matched = @($services | Where-Object { [string](Get-ObjectProperty $_ 'id') -eq [string]$requested })
            if ($matched.Count -eq 0) { throw ('helper-selection-unknown: ' + [string]$requested) }
            $selectedServices += $matched[0]
        }
    }
    if ($selectedServices.Count -eq 0) { throw 'helper-selection-empty' }

    $rows = @()
    foreach ($service in $selectedServices) {
        $helperDef = Get-ObjectProperty $service 'helper'
        $kind = [string](Get-ObjectProperty $helperDef 'kind')
        if ($kind -eq 'pythonw-process') {
            $rows += Invoke-LockedProcessHelper $service $helperDef $mode $projectRoot $StartupFolder
        } elseif ($kind -eq 'scheduled-task') {
            $rows += Invoke-TaskHelper $service $helperDef $TaskXmlRoot $StartupFolder
        }
    }

    $invalidCount = @($rows | Where-Object { -not [bool]$_['ok'] }).Count
    $startedCount = @($rows | Where-Object { $_['action'] -eq 'started' }).Count
    $reusedCount = @($rows | Where-Object { $_['action'] -eq 'reused' }).Count
    $verifiedCount = @($rows | Where-Object { $_['action'] -eq 'verify-hidden-task' }).Count
    $mutatedCount = @($rows | Where-Object { [bool]$_['mutated'] }).Count

    if ($mode -eq 'DryRun') {
        $status = 'DRY_RUN'
        $exitCode = 0
    } elseif ($invalidCount -gt 0) {
        $status = 'HOLD'
        $exitCode = 2
    } elseif ($startedCount -gt 0) {
        $status = 'STARTED'
        $exitCode = 0
    } elseif ($reusedCount -gt 0) {
        $status = 'READY_REUSED'
        $exitCode = 0
    } else {
        $status = 'VERIFIED'
        $exitCode = 0
    }

    Write-HelpersOutput ([ordered]@{
        status = $status
        reasonCode = if ($status -eq 'READY_REUSED') { 'ALREADY_RUNNING' } else { '' }
        mode = $mode
        dryRun = ($mode -eq 'DryRun')
        headless = [bool]$Headless
        configPath = $ConfigPath
        selectedHelpers = @($selectedServices | ForEach-Object { [string](Get-ObjectProperty $_ 'id') })
        helpers = @($rows)
        helperCount = $rows.Count
        invalidCount = $invalidCount
        startedCount = $startedCount
        reusedCount = $reusedCount
        verifiedCount = $verifiedCount
        mutated = ($mutatedCount -gt 0)
        taskMutation = 'none'
        startupShortcutMutation = 'none'
        windowless = $true
    })
    exit $exitCode
} catch {
    Write-HelpersOutput ([ordered]@{
        status = 'ERROR'
        mode = $mode
        dryRun = ($mode -eq 'DryRun')
        error = $_.Exception.Message
        errorLine = $_.InvocationInfo.ScriptLineNumber
        mutated = $false
        windowless = $true
    })
    exit 1
}
