#Requires -Version 5.1
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:TestRoot = Split-Path -Parent $PSScriptRoot
$script:InstallerPath = Join-Path $script:TestRoot 'scripts\install_post_boot_task.ps1'
$script:CutoverPath = Join-Path $script:TestRoot 'scripts\post_boot_task_cutover.ps1'
$script:PassCount = 0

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

function Invoke-JsonFileScript([string]$ScriptPath, [array]$ScriptArgs) {
    $powerShellExe = Join-Path $PSHome 'powershell.exe'
    $invokeArgs = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $ScriptPath) + $ScriptArgs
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
        scheduledTasks = @()
        startupShortcuts = @()
        protectedStartupShortcuts = @('OpenAI Codex.lnk', 'StickyNotes.lnk')
        neverTouch = @('Caddy', 'OpenAI Codex.lnk', 'StickyNotes.lnk')
    }
    [IO.File]::WriteAllText($Path, ($config | ConvertTo-Json -Depth 8), [System.Text.UTF8Encoding]::new($false))
}

try {
    Assert-TestTrue (Test-ParseOk $script:InstallerPath) 'installer PowerShell parser accepts script'
    Assert-TestTrue (Test-ParseOk $script:CutoverPath) 'cutover PowerShell parser accepts script'

    $installerText = [IO.File]::ReadAllText($script:InstallerPath)
    $cutoverText = [IO.File]::ReadAllText($script:CutoverPath)
    foreach ($needle in @('[switch]$AuditAll', '[switch]$Rollback', 'PT15S', 'PT30S', 'missing-executionpolicy-bypass', 'empty-working-directory', 'overlapping-boot-logon-triggers-0x800710E0-risk', 'duplicate-oauth-keepalive', 'antigravity-task-registration-refused')) {
        Assert-TestTrue ($installerText.Contains($needle)) "installer static contract contains $needle"
    }
    Assert-TestTrue ($cutoverText.Contains('[switch]$AuditAll')) 'cutover exposes AuditAll integration'
    Assert-TestTrue ($cutoverText.Contains('install_post_boot_task.ps1')) 'cutover delegates scheduler audit to installer owner'

    $probeTaskName = 'PostBootInstallerTest-DryRun-' + [string]$PID
    $dry = Invoke-JsonFileScript $script:InstallerPath @('-DryRun', '-TaskName', $probeTaskName)
    Assert-JsonStatus $dry 'DRY_RUN' 'installer normal dry-run'
    Assert-TestTrue ([string]$dry.payload.trigger.delay -eq 'PT15S') 'AWX-PostBootRecovery dry-run logon delay is PT15S'
    Assert-TestTrue ([string]$dry.payload.settings.multipleInstances -eq 'IgnoreNew') 'dry-run MultipleInstances is IgnoreNew'
    Assert-TestTrue ([bool]$dry.payload.settings.startWhenAvailable) 'dry-run StartWhenAvailable is true'
    Assert-TestTrue ([bool]$dry.payload.settings.allowStartIfOnBatteries) 'dry-run allows start on batteries'
    Assert-TestTrue ([bool]$dry.payload.settings.dontStopIfGoingOnBatteries) 'dry-run does not stop on batteries'
    $liveProbe = Get-ScheduledTask -TaskPath '\' -TaskName $probeTaskName -ErrorAction SilentlyContinue
    Assert-TestTrue ($null -eq $liveProbe) 'dry-run did not register the probe task'

    $tempRoot = Join-Path $env:TEMP ('postboot-installer-test-' + [guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($tempRoot)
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
    Save-MockStore $mockPath $store
    $mockHashBeforeAudit = (Get-FileHash -LiteralPath $mockPath -Algorithm SHA256).Hash

    $audit = Invoke-JsonFileScript $script:InstallerPath @('-AuditAll', '-DryRun', '-MockSchedulerPath', $mockPath)
    Assert-JsonStatus $audit 'AUDIT_DRY_RUN' 'AuditAll dry-run'
    Assert-TestTrue ([bool]$audit.payload.readOnly) 'AuditAll dry-run marks itself read-only'
    Assert-TestTrue (-not [bool]$audit.payload.mutated) 'AuditAll dry-run is non-mutating'
    Assert-DefectPresent $audit.payload 'DevinDispatchWatch' 'missing-logon-trigger'
    Assert-DefectPresent $audit.payload 'DevinSubTick' 'missing-logon-trigger'
    Assert-DefectPresent $audit.payload 'GrokTelegramBridge-Recovery' 'missing-executionpolicy-bypass'
    Assert-DefectPresent $audit.payload 'GrokBot-RationaleHourly' 'empty-working-directory'
    Assert-DefectPresent $audit.payload 'GrokBot-RationaleHub' 'overlapping-logon-time-triggers-0x800710E0-risk'
    Assert-DefectPresent $audit.payload 'MemHub' 'overlapping-boot-logon-triggers-0x800710E0-risk'
    Assert-DefectPresent $audit.payload 'MemHubWaveRunner' 'overlapping-boot-logon-triggers-0x800710E0-risk'
    Assert-DefectPresent $audit.payload 'AWX_ChatGPT_OAuth_Keepalive' 'duplicate-oauth-keepalive'
    Assert-TestTrue ((Get-FileHash -LiteralPath $mockPath -Algorithm SHA256).Hash -eq $mockHashBeforeAudit) 'AuditAll dry-run leaves mock scheduler bytes unchanged'

    $apply = Invoke-JsonFileScript $script:InstallerPath @('-AuditAll', '-Apply', '-MockSchedulerPath', $mockPath, '-BackupRoot', $backupRoot)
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
    $cutoverDry = Invoke-JsonFileScript $script:CutoverPath @('-DryRun', '-AuditAll', '-ConfigPath', $cutoverConfig, '-StartupFolder', $startupFolder, '-StateRoot', $cutoverState, '-SchedulerMockPath', $mockPath)
    Assert-JsonStatus $cutoverDry 'DRY_RUN' 'cutover AuditAll dry-run'
    Assert-TestTrue ([string]$cutoverDry.payload.schedulerAudit.status -eq 'AUDIT_DRY_RUN') 'cutover embeds installer AuditAll dry-run evidence'
    Assert-TestTrue (-not (Test-Path -LiteralPath $cutoverState)) 'cutover AuditAll dry-run does not create state'

    $rollback = Invoke-JsonFileScript $script:InstallerPath @('-Rollback', '-MockSchedulerPath', $mockPath, '-ManifestPath', [string]$apply.payload.manifestPath)
    Assert-JsonStatus $rollback 'ROLLBACK_OK' 'AuditAll mock rollback'
    $telegramAfterRollback = Get-MockTaskXml $mockPath 'GrokTelegramBridge-Recovery'
    $hourlyAfterRollback = Get-MockTaskXml $mockPath 'GrokBot-RationaleHourly'
    $memhubAfterRollback = Get-MockTaskXml $mockPath 'MemHub'
    $legacyAfterRollback = Get-MockTaskXml $mockPath 'AWX_ChatGPT_OAuth_Keepalive'
    Assert-TestTrue (-not $telegramAfterRollback.Contains('-ExecutionPolicy Bypass')) 'rollback restores missing-bypass preimage'
    Assert-TestTrue (-not $hourlyAfterRollback.Contains('<WorkingDirectory>')) 'rollback restores empty-working-directory preimage'
    Assert-TestTrue ($memhubAfterRollback.Contains('<BootTrigger')) 'rollback restores overlap preimage'
    Assert-TestTrue (-not $legacyAfterRollback.Contains('<Enabled>false</Enabled>')) 'rollback restores legacy OAuth enabled preimage'

    Write-Output ("TEST_POST_BOOT_TASK_INSTALLER_PASS checks=" + $script:PassCount)
    exit 0
} catch {
    Write-Output ("TEST_POST_BOOT_TASK_INSTALLER_FAIL " + $_.Exception.Message)
    exit 1
}
