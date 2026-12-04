#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('recover', 'start', 'status', 'start-missing', 'resume', 'autostart', 'help')]
    [string]$Action = 'recover',
    [switch]$DryRun,
    [switch]$Apply,
    [switch]$AuditAll,
    [switch]$IncludeRuleBreaker,
    [switch]$Json,
    [switch]$Headless
)

# Only these health checks have an approved launcher in this controller.
# The watchdog owns HTTP/auth holds and retry backoff for its services.
$envCtlWatchdogTargets = [ordered]@{
    'spring-main' = 'rag-backend-18180'
    'ollama-embed-11435' = 'ollama-embed-11435'
    'oauth-keepalive' = 'chatgpt-oauth-keepalive'
    'spring-dev' = 'spring-dev'
}
$envCtlToolsRoot = 'C:\Users\nninn\grokbot-tools'

function Invoke-EnvChild([string]$File, [string[]]$Arguments, [switch]$ReadOnlySweep) {
    $path = if ([IO.Path]::IsPathRooted($File)) { $File } else { Join-Path $PSScriptRoot $File }
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw 'child-script-missing' }
    $previousEncoding = [Console]::OutputEncoding
    $previousPythonEncoding = $env:PYTHONIOENCODING
    try {
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        $env:PYTHONIOENCODING = 'utf-8'
        # Capture child stderr separately from stdout records in Windows PowerShell 5.1.
        $ErrorActionPreference = 'Continue'
        $global:LASTEXITCODE = 1
        if ($File.EndsWith('.py', [StringComparison]::OrdinalIgnoreCase)) {
            $python = if ($env:LOCALAPPDATA) {
                Join-Path $env:LOCALAPPDATA 'hermes\hermes-agent\venv\Scripts\python.exe'
            }
            if (-not $python -or -not (Test-Path -LiteralPath $python -PathType Leaf)) {
                $python = (Get-Command python -CommandType Application -ErrorAction Stop).Source
            }
            $output = @(& $python -B $path @Arguments 2>&1)
        } else {
            $shell = Join-Path $PSHOME 'powershell.exe'
            $options = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden')
            if ($ReadOnlySweep) {
                # The sweep still writes traces and last-sweep.json under -DryRun.
                # Its filesystem cmdlets honor WhatIfPreference in the child scope.
                $quotedPath = "'" + $path.Replace("'", "''") + "'"
                $command = '$WhatIfPreference = $true; & ' + $quotedPath + ' ' + ($Arguments -join ' ') + '; exit $LASTEXITCODE'
                $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
                $output = @(& $shell @options -EncodedCommand $encoded 2>&1)
            } else {
                $output = @(& $shell @options -File $path @Arguments 2>&1)
            }
        }
        [pscustomobject]@{ ExitCode = $global:LASTEXITCODE; Lines = @($output | Where-Object { $_ -is [string] }) }
    } finally {
        [Console]::OutputEncoding = $previousEncoding
        $env:PYTHONIOENCODING = $previousPythonEncoding
    }
}

function Invoke-EnvStep($Report, [string]$Name, [string]$File, [string[]]$Arguments, [string]$Format = 'none', [switch]$ReadOnlySweep) {
    $step = [pscustomobject]@{ name = $Name; status = 'FAILED'; exitCode = $null; detail = $null }
    $Report.steps.Add($step)
    try {
        $child = Invoke-EnvChild $File $Arguments -ReadOnlySweep:$ReadOnlySweep
        $step.exitCode = $child.ExitCode
        $body = switch ($Format) {
            'json' { ($child.Lines -join "`n") | ConvertFrom-Json -ErrorAction Stop }
            'compact' { $child.Lines }
            'sweep' {
                foreach ($line in $child.Lines) {
                    if ($line -match '^SWEEP_RESULT: ([A-Z_]+)$') { $Matches[1] }
                }
            }
        }
        if ($Format -ne 'none' -and -not $body) {
            $step.detail = 'child-output-missing'
        } elseif ($child.ExitCode -eq 0) {
            $step.status = 'OK'
        } else {
            $step.detail = 'child-exit-nonzero'
        }
        [pscustomobject]@{ Step = $step; Body = $body }
    } catch {
        $step.detail = 'child-invocation-or-output-error'
        [pscustomobject]@{ Step = $step; Body = $null }
    }
}

function Invoke-EnvHealth($Report, [string]$Name = 'health', [switch]$SummaryTable) {
    $arguments = @('--json')
    if ($SummaryTable) { $arguments += '--summary-table' }
    $result = Invoke-EnvStep $Report $Name 'post_boot_health.py' $arguments 'json'
    $body = $result.Body
    if ($result.Step.exitCode -notin @(0, 2) -or -not $body.services -or -not $body.summary -or $body.probeErrors) {
        return
    }
    $rows = @($body.services | Select-Object key, tier, status, classification)
    $checks = @($body.agentUsability.checks | Where-Object { $null -ne $_ } | Select-Object key, classification)
    $holds = @($rows | Where-Object { $_.classification -eq 'auth_or_rate_hold' -or $_.status -in @('HOLD_FATAL', 'auth_hold', 'HOLD_MANUAL_STOP') })
    $attention = @($body.services | Where-Object {
        $_.status -in @('foreign_port_conflict', 'timeout', 'listener_missing', 'process_missing', 'http_error', 'identity_unverified', 'probe_error') -or
        ($_.status -eq 'cold_start_pending' -and $_.required)
    })
    $checkFailures = @($checks | Where-Object { $_.classification -in @('failed', 'not_running') })
    $classification = $body.summary.overallClassification
    if ($attention.Count -or $checkFailures.Count) {
        $result.Step.status = 'DEGRADED'
    } elseif ($holds.Count -or $classification -eq 'auth_or_rate_hold') {
        $result.Step.status = 'HELD'
    } elseif ($result.Step.exitCode -eq 0) {
        $result.Step.status = 'OK'
    }
    $result.Step.detail = [pscustomobject]@{
        overallClassification = $classification
        hardIssues = @($attention | Select-Object -ExpandProperty key) + @($checkFailures | Select-Object -ExpandProperty key)
        holds = @($holds | Select-Object -ExpandProperty key) + @($checks | Where-Object classification -eq 'auth_or_rate_hold' | Select-Object -ExpandProperty key)
        services = $rows
        agentUsability = $checks
    }
    if ($result.Step.status -ne 'FAILED') { $body }
}

function Invoke-EnvSweep($Report, [bool]$Plan) {
    # Spring/Ollama use the guarded watchdog. Sweep only the dispatch watcher.
    $arguments = @('-Headless', '-Quiet', '-Only', 'DevinDispatchWatch')
    if ($Plan) { $arguments += '-DryRun' }
    $result = Invoke-EnvStep $Report 'service-sweep' 'check_and_autostart_services.ps1' $arguments 'sweep' -ReadOnlySweep:$Plan
    if ($result.Body) { $result.Step.detail = $result.Body }
}

function Invoke-EnvWatchdog($Report, [string[]]$Services, [bool]$Plan) {
    if (-not $Services) { return }
    $arguments = @('--watchdog-tick', '--compact', '--service', ($Services -join ','))
    $scratch = $null
    try {
        if ($Plan) {
            # The documented state-dir override keeps the watchdog lock and receipt off the live path.
            $scratch = Join-Path ([IO.Path]::GetTempPath()) ('awx-env-ctl-' + [guid]::NewGuid().ToString('N'))
            [void][IO.Directory]::CreateDirectory($scratch)
            $arguments += @('--dry-run', '--state-dir', $scratch)
        }
        $result = Invoke-EnvStep $Report 'watchdog' 'post_boot_recover.py' $arguments 'json'
        $rows = @(
            foreach ($name in $Services) {
                $row = $result.Body.services.$name
                if (-not $row) { $row = $result.Body.bridges.$name }
                if ($row) { [pscustomobject]@{ service = $name; status = $row.status; guardStatus = $row.guardStatus } }
            }
        )
        if ($result.Body) {
            if ($result.Step.exitCode -eq 3 -and [string]$result.Body.status -eq 'ALREADY_RUNNING') {
                $result.Step.status = 'ALREADY_RUNNING'
                $result.Step.detail = [pscustomobject]@{ status = 'ALREADY_RUNNING'; reason = [string]$result.Body.reason; services = $Services; outcomes = $rows }
                return
            }
            $result.Step.detail = [pscustomobject]@{ status = $result.Body.status; services = $Services; outcomes = $rows }
            if (@($rows | Where-Object guardStatus -eq 'HOLD_FATAL').Count -and $result.Step.exitCode -in @(0, 2) -and
                $rows.Count -eq $Services.Count -and -not @($rows | Where-Object {
                    $_.guardStatus -ne 'HOLD_FATAL' -and $_.status -notin @('ATTACHED', 'WOULD_RECOVER', 'RECOVERED')
                }).Count -and ($result.Body.stages | Where-Object name -eq 'locks_ports').status -ne 'PARTIAL') {
                $result.Step.status = 'HELD'
            }
        }
    } finally {
        if ($scratch) {
            [IO.File]::Delete((Join-Path $scratch 'latest.json'))
            [IO.File]::Delete((Join-Path $scratch 'recover.lock'))
            [IO.Directory]::Delete($scratch)
        }
    }
}

function Invoke-EnvRuleBreaker($Report, [bool]$Plan) {
    $arguments = @('-Headless', '-Json')
    if ($Plan) { $arguments += '-DryRun' }
    $result = Invoke-EnvStep $Report 'rule-breaker' 'post_boot_rule_breaker.ps1' $arguments 'json'
    if ($result.Body) {
        $result.Step.detail = $result.Body.status
        if ($result.Body.status -eq 'HEALTH_HTTP_BLOCKED' -or
            $result.Body.ollama.positive.state -eq 'http_blocked' -or
            $result.Body.ollama.neutral.state -eq 'http_blocked') {
            $result.Step.status = 'HELD'
        }
    }
}

function Invoke-EnvSessionStatus($Report) {
    $result = Invoke-EnvStep $Report 'env-session' 'env_session_ensure.py' @('--json') 'json'
    if ($result.Body) {
        $result.Step.detail = $result.Body | Select-Object status, healthy, down
    }
}

function Invoke-EnvRecover($Report, [bool]$Plan) {
    $mode = if ($Plan) { '--dry-run' } else { '--apply' }
    $result = Invoke-EnvStep $Report 'runtime-state' 'post_boot_runtime_state.py' @($mode, '--json') 'json'
    if ($result.Body) {
        $result.Step.detail = $result.Body | Select-Object mode, summary
        if (-not $result.Body.summary -or $result.Body.summary.errors) { $result.Step.status = 'FAILED' }
    }
    Invoke-EnvSweep $Report $Plan
    Invoke-EnvWatchdog $Report (@($envCtlWatchdogTargets.Values) + 'devin-sub-ticker') $Plan
    Invoke-EnvRuleBreaker $Report $Plan
    if ($Plan) {
        $Report.steps.Add([pscustomobject]@{ name = 'live-state'; status = 'PLANNED'; exitCode = $null; detail = 'refresh skipped in dry run' })
        $result = Invoke-EnvStep $Report 'memsync' 'memsync.py' @('status') 'json'
        if ($result.Body) {
            $result.Step.detail = $result.Body | Select-Object age_sec, flag
            if ($result.Step.exitCode -eq 3) { $result.Step.status = 'DEGRADED' }
        }
    } else {
        $null = Invoke-EnvStep $Report 'live-state' (Join-Path $envCtlToolsRoot 'live-state\Get-LiveState.ps1') @()
        $null = Invoke-EnvStep $Report 'memsync' 'memsync.py' @('tick', '--quiet')
    }
    Invoke-EnvSessionStatus $Report
    $null = Invoke-EnvHealth $Report
}

function Invoke-EnvStartMissing($Report, [bool]$Plan) {
    $health = Invoke-EnvHealth $Report 'health-before'
    if (-not $health) { return }
    $missing = @($health.services | Where-Object {
        $_.tier -in @(1, 2) -and $_.status -in @('listener_missing', 'process_missing') -and
        $_.classification -ne 'auth_or_rate_hold'
    } | Select-Object -ExpandProperty key)
    $targets = @($envCtlWatchdogTargets.Keys | Where-Object { $_ -in $missing } | ForEach-Object { $envCtlWatchdogTargets[$_] })
    if ('devin-dispatch-watch' -in $missing) { Invoke-EnvSweep $Report $Plan }
    Invoke-EnvWatchdog $Report $targets $Plan
    if ('rule-breaker' -in $missing) { Invoke-EnvRuleBreaker $Report $Plan }
    if ($targets.Count -or 'devin-dispatch-watch' -in $missing -or 'rule-breaker' -in $missing) {
        $null = Invoke-EnvHealth $Report
    } elseif ($Report.steps[0].status -eq 'DEGRADED') {
        # The initial observation is also the final snapshot when no owner can act.
        $Report.steps[0].name = 'health'
    }
}

function Invoke-EnvCheckpoint($Report, [switch]$PlanResume) {
    $arguments = @('--compact')
    if ($PlanResume) { $arguments += '--plan-resume' }
    $result = Invoke-EnvStep $Report 'checkpoint' 'post_boot_checkpoint_resume.py' $arguments 'compact'
    if ($result.Step.status -eq 'OK') { $result.Step.detail = @($result.Body) }
}

function Invoke-EnvInstall($Report, [string]$Name, [string[]]$Arguments) {
    $result = Invoke-EnvStep $Report $Name 'install_post_boot_task.ps1' $Arguments 'json'
    if ($result.Body) {
        $result.Step.detail = $result.Body | Select-Object mode, taskName, status, summary
    }
    $result.Step.status -eq 'OK'
}

function Invoke-EnvCutover($Report, [string]$Mode) {
    $root = Split-Path -Parent $PSScriptRoot
    $configPath = Join-Path $root 'configs\post_boot_legacy_tasks.json'
    if (-not (Test-Path -LiteralPath $configPath -PathType Leaf)) {
        $configPath = Join-Path $root 'data\agent-handoff\post-boot-20261127\staged_configs\post_boot_legacy_tasks.json'
    }
    # The canonical cutover list includes AgyAutoTriggerTick. Keep protected
    # entries out of both the preview and the applied cutover.
    $config = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($property in @('scheduledTasks', 'startupShortcuts')) {
        $config.$property = @($config.$property | Where-Object { $_.name -notmatch 'caddy|antigravity|^AgyAutoTriggerTick$' })
    }
    $configFile = Join-Path ([IO.Path]::GetTempPath()) ('awx-env-cutover-' + [guid]::NewGuid().ToString('N') + '.json')
    try {
        [IO.File]::WriteAllText($configFile, ($config | ConvertTo-Json -Depth 20), [Text.UTF8Encoding]::new($false))
        $result = Invoke-EnvStep $Report 'task-cutover' 'post_boot_task_cutover.ps1' @($Mode, '-ConfigPath', $configFile) 'json'
        if ($result.Body) { $result.Step.detail = $result.Body | Select-Object mode, status, summary }
    } finally {
        [IO.File]::Delete($configFile)
    }
}

function Invoke-EnvAction($Report, [bool]$Audit, [bool]$RuleBreaker) {
    switch ($Report.action) {
        'recover' { Invoke-EnvRecover $Report $Report.dryRun }
        'status' {
            $null = Invoke-EnvHealth $Report -SummaryTable
            Invoke-EnvSessionStatus $Report
            $null = Invoke-EnvInstall $Report 'task-audit' @('-DryRun', '-AuditAll')
            Invoke-EnvCheckpoint $Report
        }
        'start-missing' { Invoke-EnvStartMissing $Report $Report.dryRun }
        'resume' { Invoke-EnvCheckpoint $Report -PlanResume }
        'autostart' {
            $mode = if ($Report.dryRun) { '-DryRun' } else { '-Apply' }
            $arguments = @($mode)
            if ($Audit) { $arguments += '-AuditAll' }
            if ($RuleBreaker -and -not $Audit) { $arguments += '-IncludeRuleBreaker' }
            $installed = Invoke-EnvInstall $Report 'task-install' $arguments
            if ($RuleBreaker -and $Audit -and ($installed -or $Report.dryRun)) {
                $installed = (Invoke-EnvInstall $Report 'task-rule-breaker' @($mode, '-IncludeRuleBreaker')) -and $installed
            }
            if ($installed -or $Report.dryRun) { Invoke-EnvCutover $Report $mode }
        }
    }
}

function Invoke-EnvControl([string]$RequestedAction, [switch]$DryRun, [switch]$Apply,
    [switch]$AuditAll, [switch]$IncludeRuleBreaker, [switch]$Json, [switch]$Headless) {
    $canonical = if ($RequestedAction -eq 'start') { 'recover' } else { $RequestedAction.ToLowerInvariant() }
    $plan = [bool]($DryRun -or ($canonical -eq 'autostart' -and -not $Apply))
    $headlessMode = $Headless -or $env:AWX_RAG_NO_PAUSE -or $env:CI -or $env:CODEX -or
        $env:CODEX_THREAD_ID -or $env:ANTIGRAVITY -or $env:DEVIN
    $report = [ordered]@{
        schemaVersion = 'awx.post-boot-env-ctl.v1'
        action = $canonical
        dryRun = $plan
        headless = [bool]$headlessMode
        status = 'OK'
        exitCode = 0
        steps = [Collections.Generic.List[object]]::new()
    }
    $mutex = $null
    $owned = $false
    $oldAlerts = $env:AWX_SUPPRESS_UI_ALERTS
    $oldHttps = $env:AWX_OPTIONAL_HTTPS_ENABLED
    try {
        if ($canonical -eq 'help') {
            $report['usage'] = 'Vibe.bat env [recover|start|status|start-missing|resume|autostart|help] [-DryRun] [-Apply] [-AuditAll] [-IncludeRuleBreaker] [-Json] [-Headless]'
        } else {
            $mutex = [Threading.Mutex]::new($false, 'Global\AWX-PostBootEnvCtl')
            try { $owned = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $owned = $true }
            if ($owned) {
                if ($headlessMode) { $env:AWX_SUPPRESS_UI_ALERTS = '1' }
                $env:AWX_OPTIONAL_HTTPS_ENABLED = '0'
                Invoke-EnvAction $report ([bool]$AuditAll) ([bool]$IncludeRuleBreaker)
            } else {
                $report.status = 'BUSY'
                $report.exitCode = 3
            }
        }
    } catch {
        $report.steps.Add([pscustomobject]@{ name = 'controller'; status = 'FAILED'; exitCode = $null; detail = $_.Exception.GetType().Name })
    } finally {
        $env:AWX_SUPPRESS_UI_ALERTS = $oldAlerts
        $env:AWX_OPTIONAL_HTTPS_ENABLED = $oldHttps
        if ($owned) { $mutex.ReleaseMutex() }
        if ($mutex) { $mutex.Dispose() }
    }
    if (@($report.steps | Where-Object status -eq 'FAILED').Count) {
        $report.status = 'FAILED'
        $report.exitCode = 2
    } elseif (@($report.steps | Where-Object { $_.status -eq 'DEGRADED' -and $_.name -ne 'health-before' }).Count) {
        $report.status = 'DEGRADED'
        if (-not $plan -and $canonical -in @('recover', 'start-missing')) { $report.exitCode = 2 }
    } elseif (@($report.steps | Where-Object status -eq 'HELD').Count) {
        $report.status = 'HELD'
    }
    if ($Json) {
        $report | ConvertTo-Json -Depth 12
    } else {
        Write-Output ("Post-boot {0} [{1}] dry-run={2}" -f $report.action, $report.status, $report.dryRun)
        if ($report.usage) { Write-Output $report.usage }
        if ($report.steps.Count) {
            $report.steps | Format-Table name, status, exitCode, @{Label = 'Detail'; Expression = {
                if ($_.detail.services -and $_.detail.overallClassification) { $_.detail.overallClassification }
                elseif ($_.detail -is [string]) { $_.detail }
                else { $_.detail.status }
            }} -AutoSize | Out-String | Write-Output
            foreach ($step in $report.steps) {
                if ($step.detail.overallClassification) {
                    $step.detail.services | Format-Table key, tier, status, classification -AutoSize | Out-String | Write-Output
                    $step.detail.agentUsability | Format-Table key, classification -AutoSize | Out-String | Write-Output
                } elseif ($step.name -eq 'checkpoint' -and $step.status -eq 'OK') {
                    Write-Output $step.detail
                }
            }
        }
    }
    $global:LASTEXITCODE = $report.exitCode
}

if ($MyInvocation.InvocationName -ne '.') {
    Invoke-EnvControl $Action -DryRun:$DryRun -Apply:$Apply -AuditAll:$AuditAll -IncludeRuleBreaker:$IncludeRuleBreaker -Json:$Json -Headless:$Headless
    exit $LASTEXITCODE
}
