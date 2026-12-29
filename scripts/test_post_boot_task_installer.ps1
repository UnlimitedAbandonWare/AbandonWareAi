#Requires -Version 5.1
[CmdletBinding()]
param([string]$MockInvocation = '')

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:TestRoot = Split-Path -Parent $PSScriptRoot
$script:InstallerPath = Join-Path $script:TestRoot 'scripts\install_post_boot_task.ps1'
$script:CutoverPath = Join-Path $script:TestRoot 'scripts\post_boot_task_cutover.ps1'
$script:PassCount = 0

if ($MockInvocation) {
    # Run the real script in a child with scheduler commands shadowed before module autoload.
    $invocation = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($MockInvocation)) | ConvertFrom-Json
    $env:LOCALAPPDATA = $invocation.localAppData
    $env:AWX_POST_BOOT_PYTHONW = ''
    $global:PostBootTestTasks = @{}
    $global:PostBootTestAllowRegistration = $invocation.allowRegistration
    function Get-ScheduledTask {
        [CmdletBinding()]
        param($TaskPath, $TaskName)
        if ($global:PostBootTestTasks.ContainsKey($TaskName)) { return $global:PostBootTestTasks[$TaskName] }
        if ($TaskName -in @('AWX_ChatGPT_OAuth_Keepalive', 'awx-oauth-refresh-aef5b5fde3', 'TriadAutoResume', 'TwinOllama-11435-3060')) {
            $errorId = 'HRESULT 0x80041003'
            if ($TaskName -eq 'TwinOllama-11435-3060') { $errorId = 'HRESULT 0x800702E4' }
            Write-Error -Message 'Synthetic scheduler restriction' -ErrorId $errorId -Category PermissionDenied
            return
        }
        Write-Error -Message 'Synthetic missing task' -ErrorId 'CmdletizationQuery_NotFound_TaskName' -Category ObjectNotFound
    }
    function New-ScheduledTaskAction {
        param($Execute, $Argument, $WorkingDirectory)
        [pscustomobject]@{ Execute = $Execute; Arguments = $Argument; WorkingDirectory = $WorkingDirectory }
    }
    function New-ScheduledTaskTrigger {
        param([switch]$AtLogOn, $User, [switch]$Once, $At, [TimeSpan]$RepetitionInterval)
        $class = if ($AtLogOn) { 'MSFT_TaskLogonTrigger' } else { 'MSFT_TaskTimeTrigger' }
        [pscustomobject]@{
            CimClass = [pscustomobject]@{ CimClassName = $class }
            UserId = $User
            Delay = ''
            Enabled = $true
            Repetition = [pscustomobject]@{ Interval = [Xml.XmlConvert]::ToString($RepetitionInterval) }
        }
    }
    function New-ScheduledTaskSettingsSet {
        param([switch]$Hidden, [switch]$AllowStartIfOnBatteries, [switch]$DontStopIfGoingOnBatteries,
              $MultipleInstances, [switch]$StartWhenAvailable, $ExecutionTimeLimit)
        [pscustomobject]@{
            Hidden = [bool]$Hidden
            DisallowStartIfOnBatteries = -not $AllowStartIfOnBatteries
            StopIfGoingOnBatteries = -not $DontStopIfGoingOnBatteries
            MultipleInstances = $MultipleInstances
            StartWhenAvailable = [bool]$StartWhenAvailable
            Enabled = $true
        }
    }
    function New-ScheduledTaskPrincipal {
        param($UserId, $LogonType, $RunLevel)
        [pscustomobject]@{ UserId = $UserId; RunLevel = $RunLevel }
    }
    function Register-ScheduledTask {
        param($TaskName, $Action, $Trigger, $Settings, $Principal, $Description, [switch]$Force)
        if (-not $global:PostBootTestAllowRegistration -or $TaskName -notin @('AWX-PostBootRecovery', 'AWX-RuleBreakerEnsure')) {
            throw "unexpected-mock-registration: $TaskName"
        }
        $global:PostBootTestTasks[$TaskName] = [pscustomobject]@{
            Actions = @($Action); Triggers = @($Trigger); Settings = $Settings; Principal = $Principal; State = 'Ready'
        }
    }
    function Get-ScheduledTaskInfo { throw 'unexpected-task-info' }
    function Export-ScheduledTask { throw 'unexpected-task-export' }
    function Disable-ScheduledTask { throw 'unexpected-task-disable' }
    function Enable-ScheduledTask { throw 'unexpected-task-enable' }
    function Set-ScheduledTask { throw 'unexpected-task-update' }
    function Start-ScheduledTask { throw 'unexpected-task-start' }
    function Unregister-ScheduledTask { throw 'unexpected-task-removal' }
    $arguments = @{}
    foreach ($property in $invocation.arguments.PSObject.Properties) {
        $arguments[$property.Name] = $property.Value
    }
    & $invocation.path @arguments
    exit $LASTEXITCODE
}

function Assert-TestTrue([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw "ASSERT-FAILED: $Message" }
    $script:PassCount += 1
    Write-Output "PASS $Message"
}

function Test-ParseOk([string]$Path) {
    $tokens = $null
    $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($Path, [ref]$tokens, [ref]$errors)
    return ($errors.Count -eq 0)
}

function Invoke-JsonFileScript([string]$ScriptPath, [hashtable]$ScriptArgs, [bool]$AllowRegistration = $false) {
    $powerShellExe = Join-Path $PSHome 'powershell.exe'
    $request = @{
        path = $ScriptPath; arguments = $ScriptArgs; allowRegistration = $AllowRegistration; localAppData = $script:MockLocalAppData
    } | ConvertTo-Json -Compress
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($request))
    $invokeArgs = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $PSCommandPath, '-MockInvocation', $encoded)
    $raw = & $powerShellExe @invokeArgs 2>&1
    $exitCode = $LASTEXITCODE
    $lines = @($raw | ForEach-Object { [string]$_ })
    $jsonLines = @($lines | Where-Object { $_.TrimStart().StartsWith('{') })
    $payload = $null
    if ($jsonLines.Count -gt 0) {
        try { $payload = $jsonLines[-1] | ConvertFrom-Json -ErrorAction Stop } catch { $payload = $null }
    }
    return [pscustomobject]@{
        exitCode = $exitCode
        payload = $payload
        stdout = ($lines -join "`n")
    }
}

function Assert-JsonStatus([object]$Result, [string]$ExpectedStatus, [string]$Label) {
    if ($Result.exitCode -ne 0) { throw "ASSERT-FAILED: $Label exited $($Result.exitCode). $($Result.stdout)" }
    Assert-TestTrue ($Result.exitCode -eq 0) "$Label exit 0"
    Assert-TestTrue ($null -ne $Result.payload) "$Label emitted JSON"
    Assert-TestTrue ([string]$Result.payload.status -eq $ExpectedStatus) "$Label status $ExpectedStatus"
}

function ConvertTo-XmlEscaped([string]$Value) {
    return [System.Security.SecurityElement]::Escape($Value)
}

function New-MockTaskXml {
    param(
        [string]$Name,
        [string]$SettingsXml,
        [string]$TriggersXml,
        [string]$Command,
        [string]$Arguments,
        [string]$WorkingDirectory
    )

    $commandXml = ConvertTo-XmlEscaped $Command
    $argumentsXml = ''
    if (-not [string]::IsNullOrWhiteSpace($Arguments)) {
        $argumentsXml = '      <Arguments>{0}</Arguments>' -f (ConvertTo-XmlEscaped $Arguments)
    }
    $workingDirectoryXml = ''
    if (-not [string]::IsNullOrWhiteSpace($WorkingDirectory)) {
        $workingDirectoryXml = '      <WorkingDirectory>{0}</WorkingDirectory>' -f (ConvertTo-XmlEscaped $WorkingDirectory)
    }
    $lines = @(
        '<?xml version="1.0" encoding="UTF-16"?>',
        '<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">',
        '  <RegistrationInfo>',
        ('    <URI>\{0}</URI>' -f (ConvertTo-XmlEscaped $Name)),
        '  </RegistrationInfo>',
        '  <Principals>',
        '    <Principal id="Author">',
        '      <UserId>TEST\user</UserId>',
        '      <LogonType>InteractiveToken</LogonType>',
        '    </Principal>',
        '  </Principals>',
        '  <Settings>',
        $SettingsXml,
        '  </Settings>',
        '  <Triggers>',
        $TriggersXml,
        '  </Triggers>',
        '  <Actions Context="Author">',
        '    <Exec>',
        ('      <Command>{0}</Command>' -f $commandXml),
        $argumentsXml,
        $workingDirectoryXml,
        '    </Exec>',
        '  </Actions>',
        '</Task>'
    )
    return (($lines | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }) -join "`r`n") + "`r`n"
}

function Add-MockTask([object]$Store, [string]$Name, [string]$Xml, [bool]$Enabled = $true) {
    $Store.tasks[$Name] = [ordered]@{
        xml = $Xml
        state = $(if ($Enabled) { 'Ready' } else { 'Disabled' })
        enabled = $Enabled
    }
}

function Save-MockStore([string]$Path, [object]$Store) {
    $json = $Store | ConvertTo-Json -Depth 8
    [IO.File]::WriteAllText($Path, $json, [System.Text.UTF8Encoding]::new($false))
}

function Get-MockTaskXml([string]$Path, [string]$Name) {
    $store = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
    $property = $store.tasks.PSObject.Properties[$Name]
    if ($null -eq $property) { throw "mock-task-missing: $Name" }
    return [string]$property.Value.xml
}

function Get-XmlTagCount([string]$Xml, [string]$TagName) {
    return [regex]::Matches($Xml, '<' + $TagName + '(\s|>)').Count
}

function Assert-DefectPresent([object]$Payload, [string]$TaskName, [string]$Defect) {
    $row = @($Payload.tasks | Where-Object { $_.name -eq $TaskName })
    Assert-TestTrue ($row.Count -eq 1) "audit row present for $TaskName"
    Assert-TestTrue (@($row[0].defects) -contains $Defect) "audit detects $Defect on $TaskName"
}

function New-TestCutoverConfig([string]$Path) {
    $config = [ordered]@{
        schema = 'post-boot-legacy-task-cutover/v1'
        version = 'installer-test'
        projectRoot = $script:TestRoot
        healthPolicy = [ordered]@{ applyRequiresAllRequiredHealthy = $true; postApplyVerify = $true; rollbackHealthGate = 'report-only' }
        canonicalServices = @()
        scheduledTasks = @(
            foreach ($name in @('AWX_ChatGPT_OAuth_Keepalive', 'awx-oauth-refresh-aef5b5fde3', 'TriadAutoResume', 'TwinOllama-11435-3060', 'Missing-Legacy')) {
                @{ name = $name; action = 'disable'; condition = 'always'; reason = 'synthetic lookup' }
            }
        )
        startupShortcuts = @()
        protectedStartupShortcuts = @('OpenAI Codex.lnk', 'StickyNotes.lnk')
        neverTouch = @('Caddy', 'OpenAI Codex.lnk', 'StickyNotes.lnk')
    }
    [IO.File]::WriteAllText($Path, ($config | ConvertTo-Json -Depth 8), [System.Text.UTF8Encoding]::new($false))
}

$tempRoot = $null
try {
    Assert-TestTrue (Test-ParseOk $script:InstallerPath) 'installer PowerShell parser accepts script'
    Assert-TestTrue (Test-ParseOk $script:CutoverPath) 'cutover PowerShell parser accepts script'

    $installerText = [IO.File]::ReadAllText($script:InstallerPath)
    $identityAst = [Management.Automation.Language.Parser]::ParseInput($installerText, [ref]$null, [ref]$null)
    $identityDef = $identityAst.Find({ param($node)
        $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Test-PbtSameIdentity'
    }, $true)
    . ([scriptblock]::Create($identityDef.Extent.Text))
    $currentUser = [Security.Principal.WindowsIdentity]::GetCurrent()
    Assert-TestTrue (Test-PbtSameIdentity $currentUser.Name $currentUser.User.Value) 'equivalent account and SID reuse the current task'
    Assert-TestTrue (-not (Test-PbtSameIdentity $currentUser.Name 'S-1-0-0')) 'a different SID cannot reuse the task'
    Assert-TestTrue (-not (Test-PbtSameIdentity '' $currentUser.Name)) 'an unspecified account cannot reuse the task'
    $cutoverText = [IO.File]::ReadAllText($script:CutoverPath)
    foreach ($needle in @('[switch]$AuditAll', '[switch]$Rollback', 'PT15S', 'PT30S', 'missing-executionpolicy-bypass', 'empty-working-directory', 'overlapping-boot-logon-triggers-0x800710E0-risk', 'duplicate-oauth-keepalive', 'antigravity-task-registration-refused')) {
        Assert-TestTrue ($installerText.Contains($needle)) "installer static contract contains $needle"
    }
    Assert-TestTrue ($cutoverText.Contains('[switch]$AuditAll')) 'cutover exposes AuditAll integration'
    Assert-TestTrue ($cutoverText.Contains('install_post_boot_task.ps1')) 'cutover delegates scheduler audit to installer owner'

    $tempRoot = Join-Path $env:TEMP ('postboot-installer-test-' + [guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($tempRoot)
    $script:MockLocalAppData = Join-Path $tempRoot 'localappdata'
    $pythonw = Join-Path $script:MockLocalAppData 'hermes\hermes-agent\venv\Scripts\pythonw.exe'
    [void][IO.Directory]::CreateDirectory((Split-Path -Parent $pythonw))
    [IO.File]::WriteAllText($pythonw, 'synthetic path, never executed')
    $dry = Invoke-JsonFileScript $script:InstallerPath @{ IncludeRuleBreaker = $true; User = 'TEST\user' }
    Assert-JsonStatus $dry 'DRY_RUN' 'installer normal dry-run'
    Assert-TestTrue ([string]$dry.payload.trigger.delay -eq 'PT15S') 'AWX-PostBootRecovery dry-run logon delay is PT15S'
    Assert-TestTrue ([string]$dry.payload.settings.multipleInstances -eq 'IgnoreNew') 'dry-run MultipleInstances is IgnoreNew'
    Assert-TestTrue ([bool]$dry.payload.settings.startWhenAvailable) 'dry-run StartWhenAvailable is true'
    Assert-TestTrue ([bool]$dry.payload.settings.allowStartIfOnBatteries) 'dry-run allows start on batteries'
    Assert-TestTrue ([bool]$dry.payload.settings.dontStopIfGoingOnBatteries) 'dry-run does not stop on batteries'
    Assert-TestTrue (-not $dry.payload.mutated) 'default invocation is read-only'
    Assert-TestTrue ($dry.payload.action.execute -eq $pythonw) 'Hermes venv interpreter wins over PATH'
    Assert-TestTrue ($dry.payload.action.workingDirectory -eq $script:TestRoot) 'working directory is the project root'
    Assert-TestTrue ($dry.payload.action.arguments -eq ('-B "{0}" --watchdog-tick' -f $dry.payload.recoverScript)) 'default watchdog uses an absolute recovery script path'
    Assert-TestTrue ($dry.payload.triggers[1].repetition.interval -eq 'PT5M') 'default watchdog repeats every five minutes'
    Assert-TestTrue ($dry.payload.ruleBreakerEnsure.trigger.delay -eq 'PT25S') 'optional RuleBreaker plan uses PT25S'
    Assert-TestTrue ($dry.payload.ruleBreakerEnsure.action.arguments -like '*post_boot_rule_breaker.ps1" -Headless') 'optional RuleBreaker plan uses the headless launcher'
    Assert-TestTrue ($dry.payload.ruleBreakerCoverage -like '*configs/post-boot.d/rule-breaker.json*') 'installer documents unified RuleBreaker coverage'
    $optOut = Invoke-JsonFileScript $script:InstallerPath @{ IncludeWatchdog = $false; User = 'TEST\user' }
    Assert-JsonStatus $optOut 'DRY_RUN' 'watchdog opt-out'
    Assert-TestTrue ($optOut.payload.action.arguments -notlike '*--watchdog-tick*') 'explicit opt-out omits watchdog'

    $fixtureScripts = Join-Path $tempRoot 'scripts'
    [void][IO.Directory]::CreateDirectory($fixtureScripts)
    [IO.File]::WriteAllText((Join-Path $fixtureScripts 'post_boot_recover.py'), '# synthetic')
    [IO.File]::WriteAllText((Join-Path $fixtureScripts 'post_boot_rule_breaker.ps1'), '# synthetic')
    $registration = Invoke-JsonFileScript $script:InstallerPath @{ Apply = $true; IncludeRuleBreaker = $true; Root = $tempRoot; User = 'TEST\user' } $true
    Assert-JsonStatus $registration 'APPLY_OK' 'mocked recovery and RuleBreaker registration'
    Assert-TestTrue ($registration.payload.ruleBreakerEnsure.registered) 'RuleBreaker is registered and passes scheduler readback'
    $mockPath = Join-Path $tempRoot 'mock-scheduler.json'
    $backupRoot = Join-Path $tempRoot 'repair-backup'
    $goodSettings = @(
        '    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>',
        '    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>',
        '    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>',
        '    <StartWhenAvailable>true</StartWhenAvailable>'
    ) -join "`r`n"
    $badSettings = '    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>'
    $logonNoDelay = '    <LogonTrigger><UserId>TEST\user</UserId></LogonTrigger>'
    $time5 = '    <TimeTrigger><Repetition><Interval>PT5M</Interval></Repetition></TimeTrigger>'
    $time1h = '    <TimeTrigger><Repetition><Interval>PT1H</Interval></Repetition></TimeTrigger>'
    $boot = '    <BootTrigger />'
    $psExe = 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe'
    $root = $script:TestRoot

    $store = [ordered]@{ schema = 'mock-scheduler/v1'; tasks = [ordered]@{} }
    Add-MockTask $store 'AWX-PostBootRecovery' (New-MockTaskXml -Name 'AWX-PostBootRecovery' -SettingsXml $goodSettings -TriggersXml $logonNoDelay -Command 'C:\Python\pythonw.exe' -Arguments '-B "scripts/post_boot_recover.py"' -WorkingDirectory $root)
    Add-MockTask $store 'DevinDispatchWatch' (New-MockTaskXml -Name 'DevinDispatchWatch' -SettingsXml $badSettings -TriggersXml $time5 -Command $psExe -Arguments '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1" -Watch' -WorkingDirectory 'C:\Users\nninn\grokbot-tools\devin-dispatch')
    Add-MockTask $store 'DevinSubTick' (New-MockTaskXml -Name 'DevinSubTick' -SettingsXml $badSettings -TriggersXml $time5 -Command 'C:\Python\pythonw.exe' -Arguments '-B -c "import devin_sub as d; d.ticker_alive() or d.ensure_ticker()"' -WorkingDirectory 'C:\Users\nninn\grokbot-tools\devin-sub')
    Add-MockTask $store 'GrokTelegramBridge-Recovery' (New-MockTaskXml -Name 'GrokTelegramBridge-Recovery' -SettingsXml $goodSettings -TriggersXml $time5 -Command $psExe -Arguments '-NoProfile -NonInteractive -WindowStyle Hidden -File "C:\Users\nninn\grokbot-tools\grok-telegram\launch\Invoke-GrokTelegramRecovery.ps1" -Run' -WorkingDirectory 'C:\Users\nninn\grokbot-tools\grok-telegram')
    Add-MockTask $store 'GrokBot-RationaleHourly' (New-MockTaskXml -Name 'GrokBot-RationaleHourly' -SettingsXml $goodSettings -TriggersXml ($logonNoDelay + "`r`n" + $time1h) -Command $psExe -Arguments ('-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $root + '\scripts\rationale_hub\run_hourly.ps1"') -WorkingDirectory '')
    Add-MockTask $store 'GrokBot-RationaleHub' (New-MockTaskXml -Name 'GrokBot-RationaleHub' -SettingsXml $goodSettings -TriggersXml ($logonNoDelay + "`r`n" + $time5) -Command $psExe -Arguments ('-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $root + '\scripts\rationale_hub\run_hub.ps1"') -WorkingDirectory '')
    Add-MockTask $store 'MemHub' (New-MockTaskXml -Name 'MemHub' -SettingsXml $goodSettings -TriggersXml ($boot + "`r`n" + $logonNoDelay) -Command $psExe -Arguments '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "C:\Users\nninn\grokbot-tools\memhub\scripts\supervisor.ps1"' -WorkingDirectory 'C:\Users\nninn\grokbot-tools\memhub')
    Add-MockTask $store 'MemHubWaveRunner' (New-MockTaskXml -Name 'MemHubWaveRunner' -SettingsXml $goodSettings -TriggersXml ($boot + "`r`n" + $logonNoDelay) -Command $psExe -Arguments ('-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $root + '\var\memhub\scripts\wave-runner.ps1"') -WorkingDirectory ($root + '\var\memhub'))
    Add-MockTask $store 'AWX-OAuthKeepalive' (New-MockTaskXml -Name 'AWX-OAuthKeepalive' -SettingsXml $goodSettings -TriggersXml ($logonNoDelay + "`r`n" + ('    <TimeTrigger><Repetition><Interval>PT6H</Interval></Repetition></TimeTrigger>')) -Command 'powershell.exe' -Arguments ('-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $root + '\scripts\post_boot_oauth_keepalive.ps1" -Run') -WorkingDirectory $root)
    Add-MockTask $store 'AWX_ChatGPT_OAuth_Keepalive' (New-MockTaskXml -Name 'AWX_ChatGPT_OAuth_Keepalive' -SettingsXml '    <DisallowStartIfOnBatteries>true</DisallowStartIfOnBatteries>' -TriggersXml ('    <TimeTrigger><Repetition><Interval>PT6H</Interval></Repetition></TimeTrigger>') -Command ($root + '\oauth_keepalive.cmd') -Arguments '' -WorkingDirectory '')
    Add-MockTask $store 'Hermes_Gateway' (New-MockTaskXml -Name 'Hermes_Gateway' -SettingsXml $goodSettings -TriggersXml $logonNoDelay -Command 'C:\Python\pythonw.exe' -Arguments '' -WorkingDirectory '')
    Add-MockTask $store 'Demo1-ElevatedReload' (New-MockTaskXml -Name 'Demo1-ElevatedReload' -SettingsXml $goodSettings -TriggersXml '' -Command $psExe -Arguments '' -WorkingDirectory $root)
    foreach ($name in @('MemHub', 'MemHubWaveRunner', 'GrokBot-RationaleHub')) {
        $store.tasks[$name]['lastTaskResult'] = 2147946720L
        $store.tasks[$name]['state'] = 'Running'
    }
    $store.tasks['MemHubWaveRunner']['lastTaskResult'] = -2147020576
    $store.tasks['MemHubWaveRunner']['state'] = 'Ready'
    $store.tasks['GrokBot-RationaleHourly']['lastTaskResult'] = 1
    Save-MockStore $mockPath $store
    $mockHashBeforeAudit = (Get-FileHash -LiteralPath $mockPath -Algorithm SHA256).Hash

    $audit = Invoke-JsonFileScript $script:InstallerPath @{ AuditAll = $true; DryRun = $true; MockSchedulerPath = $mockPath }
    Assert-JsonStatus $audit 'AUDIT_DRY_RUN' 'AuditAll dry-run'
    Assert-TestTrue ([bool]$audit.payload.readOnly) 'AuditAll dry-run marks itself read-only'
    Assert-TestTrue (-not [bool]$audit.payload.mutated) 'AuditAll dry-run is non-mutating'
    Assert-DefectPresent $audit.payload 'DevinDispatchWatch' 'missing-logon-trigger'
    Assert-DefectPresent $audit.payload 'DevinSubTick' 'missing-logon-trigger'
    Assert-DefectPresent $audit.payload 'GrokTelegramBridge-Recovery' 'missing-executionpolicy-bypass'
    Assert-DefectPresent $audit.payload 'GrokBot-RationaleHourly' 'empty-working-directory'
    Assert-DefectPresent $audit.payload 'GrokBot-RationaleHub' 'empty-working-directory'
    Assert-DefectPresent $audit.payload 'Hermes_Gateway' 'empty-working-directory'
    Assert-DefectPresent $audit.payload 'AWX-PostBootRecovery' 'relative-action-path'
    Assert-DefectPresent $audit.payload 'AWX-PostBootRecovery' 'missing-watchdog'
    Assert-DefectPresent $audit.payload 'GrokBot-RationaleHub' 'overlapping-logon-time-triggers-0x800710E0-risk'
    Assert-DefectPresent $audit.payload 'MemHub' 'overlapping-boot-logon-triggers-0x800710E0-risk'
    Assert-DefectPresent $audit.payload 'MemHubWaveRunner' 'overlapping-boot-logon-triggers-0x800710E0-risk'
    Assert-DefectPresent $audit.payload 'AWX_ChatGPT_OAuth_Keepalive' 'duplicate-oauth-keepalive'
    $auditRows = @{}
    foreach ($row in $audit.payload.tasks) { $auditRows[$row.name] = $row }
    Assert-TestTrue ($auditRows['MemHub'].lastTaskResultClassification -eq 'benign_ignorenew_collision') 'running multi-trigger IgnoreNew collision is benign'
    Assert-TestTrue ($auditRows['GrokBot-RationaleHub'].lastTaskResultClassification -eq 'benign_ignorenew_collision') 'RationaleHub uses the same collision policy'
    Assert-TestTrue ($auditRows['MemHubWaveRunner'].lastTaskResultClassification -eq 'failure') 'signed collision result on a task that is not running remains a failure'
    Assert-TestTrue ($auditRows['GrokBot-RationaleHourly'].lastTaskResultClassification -eq 'failure') 'non-collision failure remains visible'
    Assert-TestTrue ($auditRows['Demo1-ElevatedReload'].triggerClassification -eq 'no_triggers') 'manual elevated reload has no automatic triggers'
    Assert-TestTrue (($auditRows['Demo1-ElevatedReload'].notices -join ' ') -like '*Manual/on-demand*') 'manual task classification explains on-demand use'
    Assert-TestTrue (($auditRows['GrokTelegramBridge-Recovery'].notices -join ' ') -like '*HOLD_FATAL*Do not auto-retry*') 'bridge audit reports the fatal hold policy'
    Assert-TestTrue ((Get-FileHash -LiteralPath $mockPath -Algorithm SHA256).Hash -eq $mockHashBeforeAudit) 'AuditAll dry-run leaves mock scheduler bytes unchanged'

    $apply = Invoke-JsonFileScript $script:InstallerPath @{ AuditAll = $true; Apply = $true; MockSchedulerPath = $mockPath; BackupRoot = $backupRoot }
    Assert-JsonStatus $apply 'APPLY_OK' 'AuditAll mock apply'
    Assert-TestTrue (Test-Path -LiteralPath $apply.payload.manifestPath -PathType Leaf) 'apply writes a repair manifest'
    Assert-TestTrue (Test-Path -LiteralPath $backupRoot -PathType Container) 'apply creates backup root before repair'
    $manifest = Get-Content -LiteralPath $apply.payload.manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    Assert-TestTrue ([string]$manifest.status -eq 'completed') 'repair manifest completes'
    Assert-TestTrue (@($manifest.tasks).Count -ge 8) 'repair manifest records per-task backups'

    $awxXml = Get-MockTaskXml $mockPath 'AWX-PostBootRecovery'
    $dispatchXml = Get-MockTaskXml $mockPath 'DevinDispatchWatch'
    $subXml = Get-MockTaskXml $mockPath 'DevinSubTick'
    $telegramXml = Get-MockTaskXml $mockPath 'GrokTelegramBridge-Recovery'
    $hourlyXml = Get-MockTaskXml $mockPath 'GrokBot-RationaleHourly'
    $rationaleXml = Get-MockTaskXml $mockPath 'GrokBot-RationaleHub'
    $memhubXml = Get-MockTaskXml $mockPath 'MemHub'
    $waveXml = Get-MockTaskXml $mockPath 'MemHubWaveRunner'
    $legacyXml = Get-MockTaskXml $mockPath 'AWX_ChatGPT_OAuth_Keepalive'

    Assert-TestTrue ($awxXml.Contains('<Delay>PT15S</Delay>')) 'apply writes PT15S AWX logon delay'
    Assert-TestTrue ($dispatchXml.Contains('<Delay>PT30S</Delay>')) 'apply writes PT30S DevinDispatchWatch logon delay'
    Assert-TestTrue ($subXml.Contains('<Delay>PT30S</Delay>')) 'apply writes PT30S DevinSubTick logon delay'
    Assert-TestTrue ((Get-XmlTagCount $dispatchXml 'LogonTrigger') -eq 1) 'DevinDispatchWatch has one logon trigger after apply'
    Assert-TestTrue ((Get-XmlTagCount $subXml 'LogonTrigger') -eq 1) 'DevinSubTick has one logon trigger after apply'
    Assert-TestTrue ($dispatchXml.Contains('<TimeTrigger>')) 'DevinDispatchWatch periodic time trigger is preserved'
    Assert-TestTrue ($subXml.Contains('<StartWhenAvailable>true</StartWhenAvailable>')) 'DevinSubTick StartWhenAvailable is repaired'
    Assert-TestTrue ($telegramXml.Contains('-ExecutionPolicy Bypass')) 'GrokTelegramBridge-Recovery gains process-scope ExecutionPolicy Bypass'
    Assert-TestTrue ($hourlyXml.Contains('<WorkingDirectory>' + $root + '</WorkingDirectory>')) 'GrokBot-RationaleHourly empty WorkingDirectory is repaired'
    Assert-TestTrue (-not $rationaleXml.Contains('<TimeTrigger>')) 'GrokBot-RationaleHub overlapping TimeTrigger is removed'
    Assert-TestTrue (-not $memhubXml.Contains('<BootTrigger')) 'MemHub overlapping BootTrigger is removed'
    Assert-TestTrue (-not $waveXml.Contains('<BootTrigger')) 'MemHubWaveRunner overlapping BootTrigger is removed'
    Assert-TestTrue ((Get-XmlTagCount $rationaleXml 'LogonTrigger') -eq 1) 'GrokBot-RationaleHub keeps exactly one logon trigger'
    Assert-TestTrue ($legacyXml.Contains('<Enabled>false</Enabled>')) 'duplicate legacy OAuth keepalive is disabled'

    $startupFolder = Join-Path $tempRoot 'startup'
    [void][IO.Directory]::CreateDirectory($startupFolder)
    $cutoverConfig = Join-Path $tempRoot 'cutover-config.json'
    New-TestCutoverConfig $cutoverConfig
    $cutoverState = Join-Path $tempRoot 'cutover-state'
    $cutoverDry = Invoke-JsonFileScript $script:CutoverPath @{
        AuditAll = $true; ConfigPath = $cutoverConfig; StartupFolder = $startupFolder; StateRoot = $cutoverState; SchedulerMockPath = $mockPath
    }
    Assert-JsonStatus $cutoverDry 'DRY_RUN' 'cutover AuditAll dry-run'
    Assert-TestTrue ([string]$cutoverDry.payload.schedulerAudit.status -eq 'AUDIT_DRY_RUN') 'cutover embeds installer AuditAll dry-run evidence'
    Assert-TestTrue (-not (Test-Path -LiteralPath $cutoverState)) 'cutover AuditAll dry-run does not create state'
    $cutoverTaskRows = @{}
    foreach ($row in $cutoverDry.payload.tasks) { $cutoverTaskRows[$row.name] = $row }
    foreach ($name in @('AWX_ChatGPT_OAuth_Keepalive', 'awx-oauth-refresh-aef5b5fde3', 'TriadAutoResume')) {
        Assert-TestTrue ($cutoverTaskRows[$name].plannedAction -eq 'access_denied') "cutover reports denied lookup for $name"
    }
    Assert-TestTrue ($cutoverTaskRows['TwinOllama-11435-3060'].plannedAction -eq 'elevation_required') 'cutover recognizes elevation-required HRESULT'
    Assert-TestTrue ($cutoverTaskRows['TwinOllama-11435-3060'].reason -like '*-Apply*') 'cutover gives an elevated apply path'
    Assert-TestTrue ($cutoverTaskRows['Missing-Legacy'].plannedAction -eq 'missing') 'cutover recognizes an explicit missing result'

    $cutoverApply = Invoke-JsonFileScript $script:CutoverPath @{
        Apply = $true; ConfigPath = $cutoverConfig; StartupFolder = $startupFolder; StateRoot = $cutoverState
    }
    Assert-JsonStatus $cutoverApply 'APPLY_OK' 'cutover mock apply'
    Assert-TestTrue ($cutoverApply.payload.taskCounts.skippedPermissionDenied -eq 4) 'apply counts denied tasks separately'
    Assert-TestTrue ($cutoverApply.payload.taskCounts.skippedMissing -eq 1) 'apply counts only the truly missing task'
    $cutoverManifest = Get-Content -LiteralPath $cutoverApply.payload.manifestPath -Raw | ConvertFrom-Json
    $elevationRow = $cutoverManifest.tasks | Where-Object { $_.name -eq 'TwinOllama-11435-3060' }
    Assert-TestTrue ($elevationRow.schedulerStatus -eq 'elevation_required') 'manifest preserves the permission classification for follow-up'
    $legacyConfig = Get-Content -LiteralPath (Join-Path $script:TestRoot 'configs\post_boot_legacy_tasks.json') -Raw | ConvertFrom-Json
    $ollamaLink = @($legacyConfig.startupShortcuts | Where-Object { $_.name -eq 'Ollama Unified E.lnk' -and $_.action -eq 'quarantine' })
    Assert-TestTrue ($ollamaLink.Count -eq 1) 'Ollama Unified E.lnk belongs to Startup quarantine exactly once'

    $rollback = Invoke-JsonFileScript $script:InstallerPath @{ Rollback = $true; MockSchedulerPath = $mockPath; ManifestPath = [string]$apply.payload.manifestPath }
    Assert-JsonStatus $rollback 'ROLLBACK_OK' 'AuditAll mock rollback'
    $telegramAfterRollback = Get-MockTaskXml $mockPath 'GrokTelegramBridge-Recovery'
    $hourlyAfterRollback = Get-MockTaskXml $mockPath 'GrokBot-RationaleHourly'
    $memhubAfterRollback = Get-MockTaskXml $mockPath 'MemHub'
    $legacyAfterRollback = Get-MockTaskXml $mockPath 'AWX_ChatGPT_OAuth_Keepalive'
    Assert-TestTrue (-not $telegramAfterRollback.Contains('-ExecutionPolicy Bypass')) 'rollback restores missing-bypass preimage'
    Assert-TestTrue (-not $hourlyAfterRollback.Contains('<WorkingDirectory>')) 'rollback restores empty-working-directory preimage'
    Assert-TestTrue ($memhubAfterRollback.Contains('<BootTrigger')) 'rollback restores overlap preimage'
    Assert-TestTrue (-not $legacyAfterRollback.Contains('<Enabled>false</Enabled>')) 'rollback restores legacy OAuth enabled preimage'

    $installerRaw = Get-Content -LiteralPath $script:InstallerPath -Raw -Encoding UTF8
    Assert-TestTrue ($installerRaw.Contains('skipped-permission-denied') -and $installerRaw.Contains('APPLY_PARTIAL')) 'installer handles per-task AccessDenied without aborting loop'

    $cutoverRollbackDir = Join-Path $tempRoot 'cutover-agy-rollback'
    $rbStartup = Join-Path $cutoverRollbackDir 'startup'
    $rbState = Join-Path $cutoverRollbackDir 'state'
    $rbBackup = Join-Path $rbState 'backup-manual'
    $rbTasksDir = Join-Path $rbBackup 'tasks'
    [void][IO.Directory]::CreateDirectory($rbStartup)
    [void][IO.Directory]::CreateDirectory($rbTasksDir)
    $rbConfig = Join-Path $cutoverRollbackDir 'cutover-config.json'
    New-TestCutoverConfig $rbConfig
    $dummyTaskXml = '<Task><Settings><Enabled>true</Enabled></Settings><Actions><Exec><Command>cmd.exe</Command></Exec></Actions></Task>'
    $agyXmlPath = Join-Path $rbTasksDir 'AgyAutoTriggerTick.xml'
    $twinXmlPath = Join-Path $rbTasksDir 'TwinOllama-11435-3060.xml'
    [IO.File]::WriteAllText($agyXmlPath, $dummyTaskXml, [Text.Encoding]::Unicode)
    [IO.File]::WriteAllText($twinXmlPath, $dummyTaskXml, [Text.Encoding]::Unicode)
    $agyXmlHash = (Get-FileHash -LiteralPath $agyXmlPath -Algorithm SHA256).Hash
    $twinXmlHash = (Get-FileHash -LiteralPath $twinXmlPath -Algorithm SHA256).Hash
    $rbManifestPath = Join-Path $rbBackup 'manifest.json'
    $rbManifest = [ordered]@{
        schema = 'post-boot-legacy-task-cutover-manifest/v1'
        status = 'completed'
        startupFolder = $rbStartup
        tasks = @(
            [ordered]@{ name = 'AgyAutoTriggerTick'; action = 'disabled'; wasEnabled = $true; xmlBackup = $agyXmlPath; xmlSha256 = $agyXmlHash },
            [ordered]@{ name = 'TwinOllama-11435-3060'; action = 'disabled'; wasEnabled = $true; xmlBackup = $twinXmlPath; xmlSha256 = $twinXmlHash }
        )
        shortcuts = @()
    }
    [IO.File]::WriteAllText($rbManifestPath, ($rbManifest | ConvertTo-Json -Depth 6), [Text.UTF8Encoding]::new($false))
    $harnessScript = Join-Path $cutoverRollbackDir 'run-rollback-mock.ps1'
    $harnessBody = @'
param([string]$CutoverPath, [string]$ConfigPath, [string]$StartupFolder, [string]$StateRoot, [string]$ManifestPath, [string]$LogPath)
$ErrorActionPreference = 'Stop'
$global:CutoverCalls = [ordered]@{ enabled = @(); registered = @(); disabled = @() }
$global:CutoverMockTasks = @{
    'AgyAutoTriggerTick' = [pscustomobject]@{ TaskName = 'AgyAutoTriggerTick'; Settings = [pscustomobject]@{ Enabled = $false } }
    'TwinOllama-11435-3060' = [pscustomobject]@{ TaskName = 'TwinOllama-11435-3060'; Settings = [pscustomobject]@{ Enabled = $false } }
}
function Get-ScheduledTask {
    param($TaskPath, $TaskName)
    if ($global:CutoverMockTasks.ContainsKey($TaskName)) { return $global:CutoverMockTasks[$TaskName] }
    Write-Error -Message 'missing' -ErrorId 'CmdletizationQuery_NotFound_TaskName' -Category ObjectNotFound
}
function Register-ScheduledTask { param($TaskPath, $TaskName, $Xml, [switch]$Force) $global:CutoverCalls.registered += $TaskName }
function Enable-ScheduledTask {
    param($TaskPath, $TaskName)
    $global:CutoverCalls.enabled += $TaskName
    if ($global:CutoverMockTasks.ContainsKey($TaskName)) { $global:CutoverMockTasks[$TaskName].Settings.Enabled = $true }
}
function Disable-ScheduledTask {
    param($TaskPath, $TaskName)
    $global:CutoverCalls.disabled += $TaskName
    if ($global:CutoverMockTasks.ContainsKey($TaskName)) { $global:CutoverMockTasks[$TaskName].Settings.Enabled = $false }
}
$out = & $CutoverPath -Rollback -ConfigPath $ConfigPath -StartupFolder $StartupFolder -StateRoot $StateRoot -ManifestPath $ManifestPath
$rc = $LASTEXITCODE
[IO.File]::WriteAllText($LogPath, (@{ rc = $rc; out = @($out); calls = $global:CutoverCalls } | ConvertTo-Json -Depth 6), [Text.UTF8Encoding]::new($false))
exit $rc
'@
    [IO.File]::WriteAllText($harnessScript, $harnessBody, [Text.UTF8Encoding]::new($false))
    $callLogPath = Join-Path $cutoverRollbackDir 'rollback-calls.json'
    $psExe = Join-Path $PSHOME 'powershell.exe'
    $rbRaw = & $psExe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $harnessScript -CutoverPath $script:CutoverPath -ConfigPath $rbConfig -StartupFolder $rbStartup -StateRoot $rbState -ManifestPath $rbManifestPath -LogPath $callLogPath 2>&1
    Assert-TestTrue ($LASTEXITCODE -eq 0) "cutover rollback with AgyAutoTriggerTick exits zero ($rbRaw)"
    $rbResult = Get-Content -LiteralPath $callLogPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $rbPayload = ($rbResult.out | Where-Object { ([string]$_).TrimStart().StartsWith('{') } | Select-Object -Last 1) | ConvertFrom-Json
    Assert-TestTrue ([string]$rbPayload.status -eq 'ROLLBACK_OK') 'cutover rollback returns ROLLBACK_OK when excluding AgyAutoTriggerTick'
    Assert-TestTrue (@($rbResult.calls.registered).Count -eq 0) 'cutover rollback registers zero missing tasks under mock'
    Assert-TestTrue ((@($rbResult.calls.enabled) -notcontains 'AgyAutoTriggerTick') -and (@($rbResult.calls.enabled) -contains 'TwinOllama-11435-3060')) 'cutover rollback never calls Enable-ScheduledTask for AgyAutoTriggerTick while still restoring eligible legacy tasks'
    $rbRows = @{}
    foreach ($row in $rbPayload.tasks) { $rbRows[$row.name] = $row }
    Assert-TestTrue ($rbRows['AgyAutoTriggerTick'].action -eq 'skipped-antigravity-account-protection') 'AgyAutoTriggerTick rollback row reports Antigravity account protection skip'
    Assert-TestTrue ($rbRows['TwinOllama-11435-3060'].action -eq 're-enabled') 'non-Antigravity legacy task still rolls back cleanly'

    Write-Output ("TEST_POST_BOOT_TASK_INSTALLER_PASS checks=" + $script:PassCount)
    exit 0
} catch {
    Write-Output ("TEST_POST_BOOT_TASK_INSTALLER_FAIL " + $_.Exception.Message)
    exit 1
} finally {
    if ($tempRoot -and (Test-Path -LiteralPath $tempRoot -PathType Container)) {
        $resolvedTemp = (Resolve-Path -LiteralPath $env:TEMP).ProviderPath.TrimEnd('\')
        $resolvedFixture = (Resolve-Path -LiteralPath $tempRoot).ProviderPath
        if ((Split-Path -Parent $resolvedFixture) -eq $resolvedTemp -and
            (Split-Path -Leaf $resolvedFixture) -match '^postboot-installer-test-[0-9a-f]{32}$') {
            Remove-Item -LiteralPath $resolvedFixture -Recurse -Force
        }
    }
}
