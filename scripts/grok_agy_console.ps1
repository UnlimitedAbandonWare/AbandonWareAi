<#
.SYNOPSIS
Codex-isolated launcher for Grok CLI (grok 1.0.92+) on demo-1.

.DESCRIPTION
Sets process-local isolation environment variables so Grok CLI does not import
Codex sessions or Cursor/Claude MCP configs, refreshes the sanitized AGY->Grok
continuity pack on request, and executes inspect, headless (-p), or interactive
Grok sessions from Project Root C:\AbandonWare\demo-1\demo-1\src.
#>
[CmdletBinding()]
param(
    [switch]$RefreshContext,
    [switch]$Inspect,
    [string]$HeadlessPrompt = "",
    [string]$Tools = "",
    [ValidateSet("plain", "json", "streaming-json")]
    [string]$OutputFormat = "json",
    [string]$Session = "",
    [switch]$Continue,
    [switch]$UseMemory,
    [switch]$ScopedAutomation,
    [ValidatePattern('^[a-z0-9][a-z0-9-]{0,63}$')] [string]$ApprovedCadenceTask,
    [ValidatePattern('^[a-f0-9]{64}$')] [string]$ApprovedCadencePlanSha256,
    [ValidatePattern('^[a-f0-9]{32}$')] [string]$ApprovedCadenceActivationRef,
    [ValidateSet('git-status','git-policy','commit-window','worktrees','fleet-health')] [string]$LocalAction,
    [ValidateSet('Start','Arm','Status','Pause','Resume','Stop','Interval','Slots','Budget')] [string]$Cadence,
    [string]$CadenceTask,
    [ValidateRange(1,120)] [int]$CadenceMinutes = 10,
    [ValidateRange(1,10080)] [int]$CadenceLifetime = 60,
    [ValidateRange(1,10)] [int]$CadenceSlots = 10,
    [ValidateRange(60,180)] [int]$CadenceStepSeconds = 90,
    [ValidateSet(0)] [int]$CadenceCreditLimit = 0,
    [string]$CadenceVerifyTask,
    [switch]$CadenceDesign,
    [switch]$DryRun,
    [string[]]$ExtraArgs = @()
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
if ($ApprovedCadencePlanSha256 -and -not $ApprovedCadenceTask) {
    throw 'An approved plan digest requires its cadence task ID.'
}
if ($ApprovedCadenceActivationRef -and -not $ApprovedCadencePlanSha256) {
    throw 'An activation reference requires the approved plan digest.'
}
if ($LocalAction) {
    if ($Cadence -or $HeadlessPrompt -or $Inspect -or $Session -or $Continue -or $RefreshContext -or
        $Tools -or $ExtraArgs -or $ScopedAutomation -or $UseMemory -or $DryRun -or $ApprovedCadenceTask) {
        throw 'LocalAction cannot be combined with model-session or cadence options.'
    }
    & python -B (Join-Path $PSScriptRoot 'grok_scoped_exec.py') $LocalAction
    exit $LASTEXITCODE
}
if ($Cadence) {
    if (-not $CadenceTask -or $HeadlessPrompt -or $Inspect -or $Session -or $Continue -or
        $RefreshContext -or $Tools -or $ExtraArgs -or $ScopedAutomation -or $UseMemory -or $DryRun -or $ApprovedCadenceTask) {
        throw 'Cadence requires its own task ID and cannot be combined with model-session options.'
    }
    if ($Cadence -eq 'Slots' -and -not $PSBoundParameters.ContainsKey('CadenceSlots')) {
        throw 'Cadence Slots requires an explicit -CadenceSlots value.'
    }
    $schedule = @{Action=$Cadence; TaskId=$CadenceTask; IntervalMinutes=$CadenceMinutes;
        LifetimeMinutes=$CadenceLifetime; Slots=$CadenceSlots; StepSeconds=$CadenceStepSeconds;
        CreditLimit=$CadenceCreditLimit; Design=$CadenceDesign}
    if ($CadenceVerifyTask) { $schedule.VerifyTask = $CadenceVerifyTask }
    & (Join-Path $PSScriptRoot 'grok_fleet_schedule.ps1') @schedule
    exit 0
}
$isolatedEnv = [ordered]@{
    GROK_CODEX_SESSIONS_ENABLED = "false"
    GROK_CURSOR_MCPS_ENABLED    = "false"
    GROK_CLAUDE_MCPS_ENABLED    = "false"
}

$refreshCmd = @("python", "-B", (Join-Path $repoRoot "scripts\agy_to_grok_bridge.py"), "export-context", "--json")

$grokArgs = @()
$scoped = $ScopedAutomation -or ($HeadlessPrompt -and -not $Tools -and -not $ExtraArgs -and -not $UseMemory)
if ($ScopedAutomation -and (-not $HeadlessPrompt -or $Inspect -or $Tools -or $ExtraArgs -or $UseMemory)) {
    throw 'ScopedAutomation requires a HeadlessPrompt and uses a fixed tool and permission profile.'
}
if ($ApprovedCadenceTask) {
    if (-not $scoped -or -not $HeadlessPrompt -or $Inspect -or $RefreshContext) {
        throw 'ApprovedCadenceTask requires a scoped headless session.'
    }
    $binding = & (Join-Path $PSScriptRoot 'grok_fleet_schedule.ps1') -Action Status -TaskId $ApprovedCadenceTask |
        ConvertFrom-Json
    if ($binding.configured.mode -notin @('armed','running') -or $binding.configured.planSha256 -cnotmatch '^[a-f0-9]{64}$' -or
        $binding.taskState -notin @('Ready','Running')) { throw 'No approved registered cadence plan.' }
    if ($ApprovedCadencePlanSha256 -and $binding.configured.planSha256 -cne $ApprovedCadencePlanSha256) {
        throw 'The registered cadence plan does not match the approved digest.'
    }
    $isolatedEnv.AWX_GROK_CADENCE_TASK = $ApprovedCadenceTask
    $isolatedEnv.AWX_GROK_CADENCE_PLAN = $binding.configured.planSha256
    if ($ApprovedCadenceActivationRef) {
        if ($binding.configured.mode -ne 'armed') { throw 'This request requires an armed campaign.' }
        $isolatedEnv.AWX_GROK_CADENCE_ACTIVATION_REF = $ApprovedCadenceActivationRef
    }
    $isolatedEnv.XAI_API_KEY = $null
}
if ($scoped) {
    $isolatedEnv.AWX_GROK_SCOPED_EXEC = '1'
    $grokArgs += @('--permission-mode', 'dontAsk', '--tools', 'run_terminal_command',
        '--allow', 'Bash(python -B scripts/grok_scoped_exec.py *)', '--deny', 'MCPTool',
        '--disable-web-search', '--no-subagents', '--no-auto-update')
}
if ($Inspect) {
    $grokArgs += @("inspect", "--json")
} elseif ($HeadlessPrompt) {
    $grokArgs += @("-p", $HeadlessPrompt, "--output-format", $OutputFormat)
    if (-not $UseMemory) { $grokArgs += "--no-memory" }
    if ($Tools) { $grokArgs += @("--tools", $Tools) }
    if ($Session) { $grokArgs += @("-s", $Session) }
    elseif ($Continue) { $grokArgs += "-c" }
} else {
    if ($Session) { $grokArgs += @("-s", $Session) }
    elseif ($Continue) { $grokArgs += "-c" }
}
if ($scoped) {
    $rules = if ($ApprovedCadenceTask) {
        'The operator authorized one existing cadence. Execute python -B scripts/grok_scoped_exec.py cadence-wake once. Report its observed tool receipt and exit status. The scheduler manages later cycles.'
    } else {
        'Execute approved local actions with the terminal tool using python -B scripts/grok_scoped_exec.py followed by one of git-status, git-policy, commit-window, worktrees, fleet-health, python-check 0, or python-check 1. Report observed tool output and exit status. Do not substitute suggested commands for execution. For a failed action, use its reason code to choose a permitted follow-up. Each call must contain one command.'
    }
    $grokArgs += @('--rules', $rules, '--max-turns', '8')
}
if ($ExtraArgs -and $ExtraArgs.Count -gt 0) {
    $grokArgs += $ExtraArgs
}

if ($DryRun) {
    $plan = [ordered]@{
        ok             = $true
        dryRun         = $true
        cwd            = $repoRoot
        isolatedEnv    = $isolatedEnv
        refreshContext = [bool]$RefreshContext
        refreshCmd     = $refreshCmd
        grokArgs       = $grokArgs
    }
    $plan | ConvertTo-Json -Depth 5
    exit 0
}

foreach ($cadenceEnv in 'AWX_GROK_CADENCE_TASK','AWX_GROK_CADENCE_PLAN','AWX_GROK_CADENCE_ACTIVATION_REF') {
    [Environment]::SetEnvironmentVariable($cadenceEnv, $null, "Process")
}
foreach ($kv in $isolatedEnv.GetEnumerator()) {
    [Environment]::SetEnvironmentVariable($kv.Key, $kv.Value, "Process")
}

Push-Location $repoRoot
try {
    if ($scoped) {
        $inspection = & grok inspect --json 2>$null
        if ($LASTEXITCODE -ne 0) { throw 'Cannot verify the scoped Grok guard.' }
        $discovery = ($inspection | Out-String) | ConvertFrom-Json
        $pre = @($discovery.hooks | Where-Object {
            $_.event -eq 'pre_tool_use' -and $_.source.type -eq 'project' -and
            $_.target -match 'scripts/agent_work_guard\.ps1 -Grok -PreTool$'
        })
        if (-not $discovery.projectTrusted -or $pre.Count -ne 1) {
            throw 'The trusted project PreToolUse guard is unavailable.'
        }
    }
    if ($RefreshContext) {
        & python -B "scripts\agy_to_grok_bridge.py" export-context --json | Out-Null
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    & grok @grokArgs
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
