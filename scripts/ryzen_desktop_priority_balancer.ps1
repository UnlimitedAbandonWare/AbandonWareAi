#requires -Version 5.1
<#
.SYNOPSIS
  Ryzen 9 3900X desktop priority balancer: keeps interactive UI responsive by
  raising foreground app priority and demoting background agent/batch workers.

.DESCRIPTION
  The demo-1 fleet spawns dozens of Normal-priority python/node/devin/gradle
  workers that compete with the Codex Desktop / Antigravity / IDE main UI
  threads and starve input + scroll handling on the 24-logical-processor
  Ryzen 3900X. This script walks the process table and:

    * raises UI foreground processes to AboveNormal (only when currently
      Normal - Idle helpers and anything already elevated are left alone)
    * lowers background batch/compile/agent processes to BelowNormal (only
      when currently Normal or AboveNormal)
    * optionally catches Gradle JVM workers (java.exe whose command line is a
      Gradle daemon/wrapper/worker) - plain java servers are never touched
    * optionally pins background processes to a ProcessorAffinity mask

  Safety guards:
    * RealTime and High are never assigned; the parameters cannot express them.
    * Processes already at Idle are never touched in either direction.
    * Access-denied / exited-mid-pass processes are logged and skipped.
    * -ReportOnly prints the full plan with zero mutations.
    * Changes are per-process scheduling state only: fully reversible by
      restarting the process or re-running with different parameters.

.PARAMETER UiProcessNames
  Image names (with or without .exe, exact match) treated as interactive UI.
  Default: codex, codex-code-mode-host, Antigravity, Code, Windsurf.

.PARAMETER BackgroundProcessNames
  Image names treated as background workers. Default: python, pythonw, node,
  gradle, devin.

.PARAMETER IncludeGradleJava
  Also demote java.exe processes whose command line marks them as Gradle
  daemon/wrapper/worker JVMs. Default $true; a java.exe that is not a Gradle
  worker (e.g. the 18180 RAG server) is never matched.

.PARAMETER UiPriority / BackgroundPriority
  Target classes. UiPriority is restricted to BelowNormal/Normal/AboveNormal;
  BackgroundPriority to Idle/BelowNormal/Normal. RealTime/High cannot be set.

.PARAMETER BackgroundAffinityMask
  Optional CPU affinity mask applied to background processes that get demoted
  (bit i = logical processor i). 0 (default) leaves affinity untouched.

.PARAMETER ExcludePid
  PIDs that must never be modified.

.PARAMETER ReportOnly
  Show the plan and current classes; change nothing.

.PARAMETER Watch / IntervalSeconds / MaxPasses
  Watch mode re-runs a pass every IntervalSeconds so newly spawned workers are
  demoted too. MaxPasses 0 = loop until Ctrl+C.

.PARAMETER PassThru
  Emit the per-process decision objects to the pipeline.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\ryzen_desktop_priority_balancer.ps1 -ReportOnly
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\ryzen_desktop_priority_balancer.ps1
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\ryzen_desktop_priority_balancer.ps1 -Watch -IntervalSeconds 60
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string[]]$UiProcessNames = @('codex', 'codex-code-mode-host', 'Antigravity', 'Code', 'Windsurf'),
    [string[]]$BackgroundProcessNames = @('python', 'pythonw', 'node', 'gradle', 'devin'),
    [bool]$IncludeGradleJava = $true,
    [ValidateSet('BelowNormal', 'Normal', 'AboveNormal')]
    [System.Diagnostics.ProcessPriorityClass]$UiPriority = 'AboveNormal',
    [ValidateSet('Idle', 'BelowNormal', 'Normal')]
    [System.Diagnostics.ProcessPriorityClass]$BackgroundPriority = 'BelowNormal',
    [long]$BackgroundAffinityMask = 0,
    [int[]]$ExcludePid = @(),
    [switch]$ReportOnly,
    [switch]$Watch,
    [int]$IntervalSeconds = 30,
    [int]$MaxPasses = 0,
    [switch]$PassThru
)

$ErrorActionPreference = 'Stop'
$GradleCmdPattern = 'GradleDaemon|GradleWrapperMain|GradleWorkerMain|org\.gradle'

function Get-ProcClass {
    param([System.Diagnostics.Process]$P)
    try { return $P.PriorityClass } catch { return $null }
}

function Invoke-BalancePass {
    param([int]$PassNo)

    $uiSet = @{}; foreach ($n in $UiProcessNames)         { $uiSet[($n -replace '\.exe$', '').ToLowerInvariant()] = $true }
    $bgSet = @{}; foreach ($n in $BackgroundProcessNames) { $bgSet[($n -replace '\.exe$', '').ToLowerInvariant()] = $true }
    $excl  = @{}; foreach ($e in $ExcludePid)             { $excl[[int]$e] = $true }

    $savedWhatIf = $WhatIfPreference
    $WhatIfPreference = $false
    try {
        $procs = @(Get-Process -ErrorAction Stop)
        $gradlePids = @{}
        if ($IncludeGradleJava) {
            Get-CimInstance Win32_Process -Filter "Name='java.exe'" -ErrorAction SilentlyContinue |
                Where-Object { $_.CommandLine -match $GradleCmdPattern } |
                ForEach-Object { $gradlePids[[int]$_.ProcessId] = $true }
        }
    } catch {
        Write-Error "process scan failed: $($_.Exception.Message)"
        return ,@()
    } finally {
        $WhatIfPreference = $savedWhatIf
    }

    $decisions = New-Object System.Collections.ArrayList
    foreach ($p in $procs) {
        $name = ([string]$p.ProcessName).ToLowerInvariant()
        $procId = [int]$p.Id
        $role = $null
        if ($uiSet.ContainsKey($name)) { $role = 'UI' }
        elseif ($bgSet.ContainsKey($name) -or $gradlePids.ContainsKey($procId)) { $role = 'BG' }
        if (-not $role) { continue }

        $before = Get-ProcClass -P $p
        $beforeStr = if ($null -eq $before) { 'unreadable' } else { [string]$before }
        $target = if ($role -eq 'UI') { $UiPriority } else { $BackgroundPriority }
        $action = 'SKIP'; $reason = ''

        if ($excl.ContainsKey($procId)) {
            $reason = 'excluded-pid'
        } elseif ($null -eq $before) {
            $reason = 'priority-unreadable'
        } elseif ($role -eq 'UI') {
            if ($before -eq 'Normal') { $action = 'SET'; $reason = "ui-normal->$target" }
            elseif ($before -eq $target) { $reason = 'already-target' }
            else { $reason = "ui-left-at-$beforeStr" }
        } else {
            if ($before -eq 'Normal' -or $before -eq 'AboveNormal') { $action = 'SET'; $reason = "bg-$beforeStr->$target" }
            elseif ($before -eq $target) { $reason = 'already-target' }
            else { $reason = "bg-left-at-$beforeStr" }
        }

        $result = 'planned'
        if ($action -eq 'SET' -and -not $ReportOnly) {
            $targetDesc = "$name#$procId $beforeStr->$target"
            if ($PSCmdlet.ShouldProcess($targetDesc, 'Set PriorityClass')) {
                try {
                    $p.PriorityClass = $target
                    if ($role -eq 'BG' -and $BackgroundAffinityMask -gt 0) {
                        $p.ProcessorAffinity = [IntPtr]$BackgroundAffinityMask
                    }
                    $result = 'applied'
                } catch {
                    $result = "failed:$($_.Exception.Message)"
                }
            } else {
                $result = 'whatif'
            }
        } elseif ($action -eq 'SKIP') {
            $result = '-'
        }

        [void]$decisions.Add([pscustomobject]@{
            Pass   = $PassNo
            Role   = $role
            Name   = $name
            PID    = $procId
            Before = $beforeStr
            Target = if ($action -eq 'SET') { [string]$target } else { '-' }
            Action = $action
            Result = $result
            Reason = $reason
        })
    }
    return ,$decisions
}

# --- run ----------------------------------------------------------------------
$passNo = 0; $allDecisions = New-Object System.Collections.ArrayList
do {
    $passNo++
    $d = Invoke-BalancePass -PassNo $passNo
    foreach ($x in $d) { [void]$allDecisions.Add($x) }

    $set    = @($d | Where-Object Action -eq 'SET')
    $applied = @($set | Where-Object Result -eq 'applied')
    $failed  = @($set | Where-Object { $_.Result -like 'failed:*' })
    $uiN = @($set | Where-Object Role -eq 'UI').Count
    $bgN = @($set | Where-Object Role -eq 'BG').Count

    $d | Sort-Object Action, Role, Name, PID |
        Format-Table Role, Name, PID, Before, Target, Action, Result, Reason -AutoSize |
        Out-String -Width 200 | Write-Output

    $mode = if ($ReportOnly) { 'REPORT' } elseif ($WhatIfPreference) { 'WHATIF' } else { 'EXEC' }
    "SUMMARY pass=$passNo mode=$mode matched=$($d.Count) planned=$($set.Count) ui=$uiN bg=$bgN applied=$($applied.Count) failed=$($failed.Count)"
    foreach ($f in $failed) { Write-Output ("  FAIL {0}#{1}: {2}" -f $f.Name, $f.PID, $f.Result) }

    if (-not $Watch) { break }
    if ($MaxPasses -gt 0 -and $passNo -ge $MaxPasses) { break }
    Start-Sleep -Seconds $IntervalSeconds
} while ($true)

if ($PassThru) { $allDecisions }
exit 0
