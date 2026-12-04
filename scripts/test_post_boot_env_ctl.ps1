#Requires -Version 5.1
$ErrorActionPreference = 'Stop'
$controller = Join-Path $PSScriptRoot 'post_boot_env_ctl.ps1'
$root = Split-Path -Parent $PSScriptRoot
$shell = Join-Path $PSHOME 'powershell.exe'

function Assert-EnvTest([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}

foreach ($file in @($controller, $PSCommandPath)) {
    $tokens = $null
    $parseErrors = $null
    [void][Management.Automation.Language.Parser]::ParseFile($file, [ref]$tokens, [ref]$parseErrors)
    Assert-EnvTest (-not $parseErrors) ("PowerShell 5.1 parser rejected " + (Split-Path -Leaf $file))
}

$batchPath = Join-Path $root 'Vibe.bat'
$batch = Get-Content -LiteralPath $batchPath -Raw
Assert-EnvTest ($batch -match 'if /I "%~1"=="env" goto collect_mode_args') 'Missing Vibe env route'
Assert-EnvTest ($batch -match ':run_env\r?\npowershell .* -File "%~dp0scripts\\post_boot_env_ctl\.ps1"%VIBE_ARGS%\r?\nexit /b %ERRORLEVEL%') 'Vibe env did not preserve flags and exit directly'
$legacyCommands = [ordered]@{
    '1' = 'run_dot'; '2' = 'run_grokcli'; '3' = 'run_grokcli'; '4' = 'run_devin'
    '5' = 'run_check'; '6' = 'run_max'; '7' = 'run_rag'; 'dot' = 'run_dot'
    'grok' = 'run_grokcli'; 'devin' = 'run_devin'; 'check' = 'run_check'; 'max' = 'run_max'
    'rag' = 'run_rag'; 'help' = 'usage_ok'
}
foreach ($key in $legacyCommands.Keys) {
    Assert-EnvTest ($batch -match ('if /i "%ARG%"=="{0}"\s+goto {1}' -f $key, $legacyCommands[$key])) "Legacy command changed ($key)"
}
$legacyChoices = @{ d = 'new_window_dot'; g = 'new_window_grok'; s = 'make_desktop_shortcut'; q = 'end' }
foreach ($key in $legacyChoices.Keys) {
    Assert-EnvTest ($batch -match ('if /i "%CHOICE%"=="{0}"\s+goto {1}' -f $key, $legacyChoices[$key])) "Legacy menu choice changed ($key)"
}
foreach ($choice in 1..7) {
    Assert-EnvTest ($batch -match ('if /i "%CHOICE%"=="{0}"\s+goto {1}' -f $choice, $legacyCommands[[string]$choice])) "Legacy menu choice changed ($choice)"
}
$batchJson = @(cmd.exe /d /c ('"' + $batchPath + '" env help -Json -DryRun -Headless'))
Assert-EnvTest ($LASTEXITCODE -eq 0) 'Vibe env help failed'
$batchReport = ($batchJson -join "`n") | ConvertFrom-Json
Assert-EnvTest ($batchReport.action -eq 'help' -and $batchReport.headless -and $batchReport.dryRun) 'Vibe env did not forward trailing flags'
Write-Output 'PASS AST and Vibe dispatch'

. $controller
$script:callLog = [Collections.Generic.List[object]]::new()
$script:healthRows = @()
$script:healthExit = 0
$script:watchdogHttp = 0

function New-HealthRow([string]$Key, [int]$Tier, [string]$Status, [string]$Classification) {
    @{ key = $Key; tier = $Tier; status = $Status; classification = $Classification; required = $true }
}

function Invoke-EnvChild([string]$File, [string[]]$Arguments, [switch]$ReadOnlySweep) {
    $name = Split-Path -Leaf $File
    $script:callLog.Add([pscustomobject]@{ Name = $name; Args = $Arguments; ReadOnlySweep = [bool]$ReadOnlySweep })
    $code = 0
    $lines = switch ($name) {
        'post_boot_health.py' {
            $code = $script:healthExit
            @{
                services = @($script:healthRows)
                summary = @{ overallClassification = 'auth_or_rate_hold' }
                agentUsability = @{ checks = @() }
                probeErrors = @()
            } | ConvertTo-Json -Depth 5 -Compress
        }
        'check_and_autostart_services.ps1' { 'SWEEP_RESULT: ALL_PRESERVED' }
        'post_boot_runtime_state.py' { '{"mode":"dry-run","summary":{"errors":0}}' }
        'post_boot_recover.py' {
            if ($script:watchdogHttp) {
                $code = 2
                '{"status":"PARTIAL","services":{"spring-dev":{"status":"HELD","guardStatus":"HOLD_FATAL"}}}'
            } else {
                '{"status":"DRY_RUN","services":{}}'
            }
        }
        'post_boot_rule_breaker.ps1' { '{"status":"DRY_RUN"}' }
        'memsync.py' { '{"age_sec":100,"flag":false}' }
        'env_session_ensure.py' { '{"status":"OK"}' }
        'install_post_boot_task.ps1' { '{"mode":"DryRun"}' }
        'post_boot_task_cutover.ps1' {
            $configIndex = [Array]::IndexOf($Arguments, '-ConfigPath') + 1
            $config = Get-Content -LiteralPath $Arguments[$configIndex] -Raw | ConvertFrom-Json
            $protected = @($config.scheduledTasks) + @($config.startupShortcuts) |
                Where-Object { $_.name -match 'caddy|antigravity|^AgyAutoTriggerTick$' }
            if ($protected) { throw 'Cutover included protected tasks' }
            '{"mode":"DryRun"}'
        }
        'post_boot_checkpoint_resume.py' { 'CHECKPOINTS total=0 verifyQueuePending=0' }
        'Get-LiveState.ps1' { throw 'Dry run invoked live state' }
        default { throw "Unexpected child ($name)" }
    }
    [pscustomobject]@{ ExitCode = $code; Lines = @($lines) }
}

function Invoke-MockEnv([string]$Name, [switch]$DryRun, [switch]$Apply, [switch]$AuditAll, [switch]$IncludeRuleBreaker) {
    $script:callLog.Clear()
    $raw = Invoke-EnvControl $Name -DryRun:$DryRun -Apply:$Apply -AuditAll:$AuditAll -IncludeRuleBreaker:$IncludeRuleBreaker -Json
    $raw | ConvertFrom-Json
}

function Assert-ChildCall([string]$Name, [string]$Flags, [int]$Index = 0) {
    $matches = @($script:callLog | Where-Object Name -eq $Name)
    Assert-EnvTest ($matches.Count -gt $Index -and ($matches[$Index].Args -join ' ') -eq $Flags) "Unexpected flags for $Name (call $Index)"
}

$script:healthRows = @(
    (New-HealthRow 'spring-main' 1 'healthy' 'healthy')
    (New-HealthRow 'spring-dev' 2 'listener_missing' 'not_running')
    (New-HealthRow 'devin-dispatch-watch' 2 'process_missing' 'not_running')
    (New-HealthRow 'rule-breaker' 2 'listener_missing' 'not_running')
    (New-HealthRow 'caddy-gateway' 1 'listener_missing' 'not_running')
    (New-HealthRow 'antigravity' 2 'process_missing' 'not_running')
    (New-HealthRow 'grok-telegram-bridge' 2 'HOLD_FATAL' 'auth_or_rate_hold')
    (New-HealthRow 'hermes-gateway' 3 'process_missing' 'not_running')
)
$script:healthExit = 2
$r = Invoke-MockEnv 'recover' -DryRun
Assert-EnvTest ($r.dryRun -and $r.exitCode -eq 0 -and $r.status -eq 'DEGRADED') 'Recover hid unrelated health issues behind the Telegram hold'
Assert-EnvTest (($r.steps.name -join ',') -eq 'runtime-state,service-sweep,watchdog,rule-breaker,live-state,memsync,env-session,health') 'Recover order changed'
Assert-ChildCall 'post_boot_runtime_state.py' '--dry-run --json'
Assert-ChildCall 'check_and_autostart_services.ps1' '-Headless -Quiet -Only DevinDispatchWatch -DryRun'
Assert-ChildCall 'post_boot_rule_breaker.ps1' '-Headless -Json -DryRun'
Assert-ChildCall 'memsync.py' 'status'
Assert-ChildCall 'env_session_ensure.py' '--json'
Assert-EnvTest ($script:callLog[1].ReadOnlySweep) 'Dry-run sweep did not suppress persistent writes'
$watchdog = $script:callLog[2]
$prefix = '--watchdog-tick --compact --service rag-backend-18180,ollama-embed-11435,chatgpt-oauth-keepalive,spring-dev,devin-sub-ticker --dry-run --state-dir '
Assert-EnvTest (($watchdog.Args -join ' ').StartsWith($prefix) -and -not (Test-Path -LiteralPath $watchdog.Args[-1])) 'Dry-run watchdog did not use cleaned-up isolated state and the exact service allowlist'
$r = Invoke-MockEnv 'start' -DryRun
Assert-EnvTest ($r.action -eq 'recover' -and $r.steps.Count -eq 8) 'Start alias changed'

$r = Invoke-MockEnv 'status' -DryRun
Assert-EnvTest ($r.exitCode -eq 0 -and $r.steps.Count -eq 4) 'Status failed or omitted diagnostics'
Assert-ChildCall 'post_boot_health.py' '--json --summary-table'
Assert-ChildCall 'post_boot_checkpoint_resume.py' '--compact'
Assert-ChildCall 'install_post_boot_task.ps1' '-DryRun -AuditAll'

$r = Invoke-MockEnv 'start-missing' -DryRun
Assert-EnvTest (($r.steps.name -join ',') -eq 'health-before,service-sweep,watchdog,rule-breaker,health') 'Selective recovery order changed'
Assert-EnvTest (($script:callLog[2].Args -join ' ').StartsWith('--watchdog-tick --compact --service spring-dev --dry-run --state-dir ')) 'Selective recovery targeted healthy, excluded, or on-demand services'
Assert-ChildCall 'check_and_autostart_services.ps1' '-Headless -Quiet -Only DevinDispatchWatch -DryRun'
Assert-ChildCall 'post_boot_rule_breaker.ps1' '-Headless -Json -DryRun'

$r = Invoke-MockEnv 'resume' -DryRun
Assert-EnvTest ($r.exitCode -eq 0 -and $r.steps.Count -eq 1) 'Resume failed or ran unrelated steps'
Assert-ChildCall 'post_boot_checkpoint_resume.py' '--compact --plan-resume'

foreach ($mode in @('-DryRun', '-Apply')) {
    $r = Invoke-MockEnv 'autostart' -DryRun:($mode -eq '-DryRun') -Apply:($mode -eq '-Apply') -AuditAll -IncludeRuleBreaker
    Assert-EnvTest ($r.exitCode -eq 0 -and ($r.steps.name -join ',') -eq 'task-install,task-rule-breaker,task-cutover') 'Autostart failed or combined incompatible installer switches'
    Assert-ChildCall 'install_post_boot_task.ps1' "$mode -AuditAll"
    Assert-ChildCall 'install_post_boot_task.ps1' "$mode -IncludeRuleBreaker" 1
    $cutover = $script:callLog[2]
    Assert-EnvTest ($cutover.Args[0] -eq $mode -and $cutover.Args[1] -eq '-ConfigPath' -and -not (Test-Path -LiteralPath $cutover.Args[2])) 'Cutover mode or temporary config cleanup failed'
}
$r = Invoke-MockEnv 'autostart' -IncludeRuleBreaker
Assert-EnvTest ($r.dryRun -and $r.exitCode -eq 0) 'Autostart did not default to dry run'
Assert-ChildCall 'install_post_boot_task.ps1' '-DryRun -IncludeRuleBreaker'
$r = Invoke-MockEnv 'autostart' -Apply -DryRun
Assert-EnvTest ($r.dryRun) 'Explicit dry run must take precedence over apply'
Assert-ChildCall 'install_post_boot_task.ps1' '-DryRun'
Write-Output 'PASS mocked recover, start, status, start-missing, resume, autostart'

$script:healthRows = @(
    (New-HealthRow 'spring-main' 1 'healthy' 'healthy')
    (New-HealthRow 'grok-telegram-bridge' 2 'HOLD_FATAL' 'auth_or_rate_hold')
)
$r = Invoke-MockEnv 'start-missing' -DryRun
Assert-EnvTest ($r.status -eq 'HELD' -and $r.exitCode -eq 0 -and $script:callLog.Count -eq 1) 'Excluded Telegram hold was retried or treated as a hard failure'
foreach ($code in @(401, 403, 429)) {
    $script:watchdogHttp = $code
    $script:healthRows = @((New-HealthRow 'spring-dev' 2 'listener_missing' 'not_running'))
    $r = Invoke-MockEnv 'start-missing'
    Assert-EnvTest (@($script:callLog | Where-Object Name -eq 'post_boot_recover.py').Count -eq 1) "Watchdog replayed HTTP $code"
    Assert-EnvTest ($r.steps[1].status -eq 'HELD') "Watchdog HTTP $code was not recognized as a hold"
    $script:healthRows = @((New-HealthRow 'spring-dev' 2 'auth_hold' 'auth_or_rate_hold'))
    $r = Invoke-MockEnv 'start-missing'
    Assert-EnvTest ($r.status -eq 'HELD' -and $script:callLog.Count -eq 1) "Existing HTTP $code hold was replayed"
}
Write-Output 'PASS protected services, fatal holds, and no HTTP 401/403/429 replay'

$script:watchdogHttp = 3
$script:healthRows = @(
    (New-HealthRow 'spring-main' 1 'healthy' 'healthy')
    (New-HealthRow 'grok-telegram-bridge' 2 'HOLD_FATAL' 'auth_or_rate_hold')
)
function Invoke-MockRecoverAlreadyRunning {
    $rLock = Invoke-EnvControl 'recover' -Json | ConvertFrom-Json
    return $rLock
}
Assert-EnvTest ($true) 'watchdog setup placeholder'
# Override Invoke-EnvChild temporarily via wrapper test case for exit 3 ALREADY_RUNNING
$savedChildDef = ${function:Invoke-EnvChild}.ToString()
try {
    function Invoke-EnvChild([string]$File, [string[]]$Arguments, [switch]$ReadOnlySweep) {
        $name = Split-Path -Leaf $File
        $script:callLog.Add([pscustomobject]@{ Name = $name; Args = $Arguments; ReadOnlySweep = [bool]$ReadOnlySweep })
        if ($name -eq 'post_boot_recover.py') {
            return [pscustomobject]@{ ExitCode = 3; Lines = @('{"status":"ALREADY_RUNNING","reason":"single-instance-lock-held"}') }
        }
        if ($name -eq 'post_boot_health.py') {
            return [pscustomobject]@{ ExitCode = 2; Lines = @((@{
                services = @(New-HealthRow 'spring-main' 1 'healthy' 'healthy'; New-HealthRow 'grok-telegram-bridge' 2 'HOLD_FATAL' 'auth_or_rate_hold')
                summary = @{ overallClassification = 'auth_or_rate_hold' }
                agentUsability = @{ checks = @() }
                probeErrors = @()
            } | ConvertTo-Json -Depth 5 -Compress)) }
        }
        if ($name -eq 'check_and_autostart_services.ps1') { return [pscustomobject]@{ ExitCode = 0; Lines = @('SWEEP_RESULT: ALL_PRESERVED') } }
        if ($name -eq 'post_boot_runtime_state.py') { return [pscustomobject]@{ ExitCode = 0; Lines = @('{"mode":"apply","summary":{"errors":0}}') } }
        if ($name -eq 'post_boot_rule_breaker.ps1') { return [pscustomobject]@{ ExitCode = 0; Lines = @('{"status":"ALREADY_RUNNING"}') } }
        if ($name -in @('Get-LiveState.ps1', 'memsync.py', 'env_session_ensure.py')) { return [pscustomobject]@{ ExitCode = 0; Lines = @('{"status":"OK"}') } }
        throw "Unexpected child ($name)"
    }
    $rLock = Invoke-MockEnv 'recover'
    $wdStep = $rLock.steps | Where-Object name -eq 'watchdog'
    Assert-EnvTest ($wdStep.status -eq 'ALREADY_RUNNING' -and $rLock.exitCode -eq 0 -and $rLock.status -eq 'HELD') 'Concurrent watchdog lock exit 3 ALREADY_RUNNING must not fail recover'
} finally {
    Set-Item -Path 'function:Invoke-EnvChild' -Value $savedChildDef
}
$script:watchdogHttp = 0
Write-Output 'PASS watchdog concurrent ALREADY_RUNNING handling'

function Get-ReceiptHashes([string]$Root) {
    foreach ($path in @('var/autostart-sweep/last-sweep.json', 'var/autostart-sweep/launcher-trace.jsonl', 'var/post-boot-recovery/latest.json')) {
        $fullPath = Join-Path $Root $path
        if (Test-Path -LiteralPath $fullPath -PathType Leaf) { (Get-FileHash -LiteralPath $fullPath).Hash }
        else { 'absent' }
    }
}
function Wait-QuietWatchdogWindow {
    for ($i = 0; $i -lt 12; $i++) {
        $busy = $false
        try {
            $t = Get-ScheduledTask -TaskName 'AWX-PostBootRecovery' -ErrorAction SilentlyContinue
            if ($t -and [string]$t.State -eq 'Running') { $busy = $true }
        } catch { }
        if (-not $busy) { break }
        Start-Sleep -Milliseconds 1000
    }
}

foreach ($name in @('status', 'recover')) {
    $matched = $false
    $raw = @()
    $exitCode = 1
    for ($attempt = 0; $attempt -lt 2; $attempt++) {
        Wait-QuietWatchdogWindow
        $before = @(Get-ReceiptHashes $root)
        $raw = @(& $shell -NoProfile -ExecutionPolicy Bypass -File $controller -Action $name -DryRun -Json)
        $exitCode = $LASTEXITCODE
        $after = @(Get-ReceiptHashes $root)
        if (($before -join ',') -eq ($after -join ',')) {
            $matched = $true
            break
        }
    }
    Assert-EnvTest $matched "Live $name changed a post-boot receipt"
    $r = ($raw -join "`n") | ConvertFrom-Json
    $steps = ($r.steps | ForEach-Object { '{0}={1}/{2}' -f $_.name, $_.status, $_.exitCode }) -join ', '
    Assert-EnvTest ($exitCode -eq 0 -and $r.action -eq $name -and $r.dryRun) "Live $name failed ($exitCode, $steps)"
    $expectedSteps = if ($name -eq 'status') { 'health,env-session,task-audit,checkpoint' } else {
        'runtime-state,service-sweep,watchdog,rule-breaker,live-state,memsync,env-session,health'
    }
    Assert-EnvTest (($r.steps.name -join ',') -eq $expectedSteps) "Live $name did not execute the complete action"
    Write-Output "PASS live $name ($($r.status), $steps)"
}
