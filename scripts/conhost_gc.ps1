#requires -Version 5.1
<#
.SYNOPSIS
  Orphan console host (conhost.exe) garbage collector for Windows agent fleets.

.DESCRIPTION
  Agent runs spawn one conhost.exe per console subprocess. When a parent dies
  abnormally or a pipe handle stays open, conhost.exe outlives its owner and
  each zombie holds thousands of handles (this fleet peaked at 311+ conhosts /
  ~330k handles). This script scans conhost.exe (and optionally cmd.exe),
  selects only processes whose recorded parent is gone or whose PID was reused,
  applies safety guards, and force-kills the rest.

  Safety guards - a candidate is NEVER killed when any guard matches:
    * parent process exists and started at/before the candidate (normal console)
    * candidate PID is in the ancestor chain of this script's own powershell
    * candidate PID is listed in -ExcludePid
    * recorded parent PID is now held by a running process named in
      -ProtectedParentNames (conservative PID-reuse guard)
    * candidate still has living child processes
    * candidate is younger than -MinAgeSeconds

.PARAMETER TargetNames
  Image names to scan. Default: conhost.exe only.

.PARAMETER IncludeCmd
  Adds cmd.exe to the scan set (orphan shells left by dead agent runs).

.PARAMETER MinAgeSeconds
  Skip candidates younger than this many seconds. Default 0 (kill on sight;
  orphan detection is deterministic so no race window exists).

.PARAMETER ExcludePid
  Extra PIDs that must never be killed.

.PARAMETER ProtectedParentNames
  If a dead parent's PID was reused by a running process with one of these
  names, the candidate is kept (covers CreationDate edge cases).

.PARAMETER PassThru
  Also emit the per-candidate decision objects to the pipeline.

.PARAMETER Json
  Emit only a machine-readable JSON summary on stdout
  (scanned/planned/killed/handlesReclaimed/failed/kept) instead of the
  human table. Per-candidate FAIL lines are folded into the failures array.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\conhost_gc.ps1 -WhatIf
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\conhost_gc.ps1
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\conhost_gc.ps1 -IncludeCmd -MinAgeSeconds 300
#>
# NOTE: ConfirmImpact stays at default 'Medium' - 'High' forces an interactive
# confirmation prompt that throws NullReferenceException in headless sessions.
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string[]]$TargetNames = @('conhost.exe'),
    [switch]$IncludeCmd,
    [int]$MinAgeSeconds = 0,
    [int[]]$ExcludePid = @(),
    [string[]]$ProtectedParentNames = @(
        'explorer.exe', 'WindowsTerminal.exe', 'wt.exe', 'OpenConsole.exe',
        'devenv.exe', 'Code.exe', 'powershell_ise.exe',
        'ConEmu.exe', 'ConEmu64.exe', 'alacritty.exe', 'wezterm-gui.exe',
        'mintty.exe', 'Tabby.exe', 'WindowsSandboxRemoteSession.exe'
    ),
    [switch]$PassThru,
    [switch]$Json
)

$ErrorActionPreference = 'Stop'

if ($IncludeCmd -and ($TargetNames -notcontains 'cmd.exe')) { $TargetNames += 'cmd.exe' }
$targets   = @{}; foreach ($n in $TargetNames)          { $targets[$n.ToLowerInvariant()]   = $true }
$protected = @{}; foreach ($n in $ProtectedParentNames) { $protected[$n.ToLowerInvariant()] = $true }
$excluded  = @{}; foreach ($e in $ExcludePid)           { $excluded[[int]$e]                = $true }

# --- single snapshot of the process table -----------------------------------
# (suppress -WhatIf leaking into CIM helper cmdlets during the read-only scan)
$savedWhatIf = $WhatIfPreference
$WhatIfPreference = $false
try {
    $all = @(Get-CimInstance Win32_Process -ErrorAction Stop)
} catch {
    Write-Error "process scan failed: $($_.Exception.Message)"
    exit 2
}
$WhatIfPreference = $savedWhatIf
$byId = @{}; $children = @{}
foreach ($p in $all) {
    $ppid = [int]$p.ParentProcessId
    $byId[[int]$p.ProcessId] = $p
    if (-not $children.ContainsKey($ppid)) { $children[$ppid] = New-Object System.Collections.ArrayList }
    [void]$children[$ppid].Add($p)
}

# --- ancestor chain of this script's powershell (self-protection) ------------
$ancestors = @{ [int]$PID = $true }
$walk = $byId[[int]$PID]
for ($i = 0; $i -lt 64 -and $walk; $i++) {
    $ppid = [int]$walk.ParentProcessId
    if ($ppid -le 0 -or $ancestors.ContainsKey($ppid)) { break }
    $ancestors[$ppid] = $true
    $walk = $byId[$ppid]
}

# --- classify every target process ------------------------------------------
$now = Get-Date
$decisions = New-Object System.Collections.ArrayList
foreach ($p in $all) {
    if (-not $targets.ContainsKey(([string]$p.Name).ToLowerInvariant())) { continue }
    $procId  = [int]$p.ProcessId
    $ppid    = [int]$p.ParentProcessId
    $action  = 'KILL'
    $reason  = ''
    $parent  = $byId[$ppid]

    if ($null -ne $parent) {
        if ($parent.CreationDate -le $p.CreationDate.AddSeconds(1)) {
            $action = 'KEEP'; $reason = "alive-parent:$($parent.Name)#$ppid"
        } elseif ($protected.ContainsKey(([string]$parent.Name).ToLowerInvariant())) {
            $action = 'KEEP'; $reason = "protected-parent-reuse:$($parent.Name)#$ppid"
        } else {
            $reason = "parent-pid-reused:$($parent.Name)#$ppid"
        }
    } else {
        $reason = 'parent-missing'
    }

    if ($action -eq 'KILL') {
        if ($ancestors.ContainsKey($procId)) {
            $action = 'KEEP'; $reason = 'self-ancestor'
        } elseif ($excluded.ContainsKey($procId)) {
            $action = 'KEEP'; $reason = 'excluded-pid'
        } elseif ($children.ContainsKey($procId) -and $children[$procId].Count -gt 0) {
            $action = 'KEEP'; $reason = 'has-live-children'
        } elseif ($MinAgeSeconds -gt 0 -and ($now - $p.CreationDate).TotalSeconds -lt $MinAgeSeconds) {
            $action = 'KEEP'; $reason = 'too-young'
        }
    }

    [void]$decisions.Add([pscustomobject]@{
        Name    = [string]$p.Name
        PID     = $procId
        PPID    = $ppid
        Handles = [int]$p.HandleCount
        Started = $p.CreationDate
        Action  = $action
        Reason  = $reason
    })
}

# --- act ---------------------------------------------------------------------
$planned = @($decisions | Where-Object Action -eq 'KILL')
$killed = 0; $handlesBack = 0; $failed = 0
foreach ($d in $planned) {
    $target = "{0}#{1} (ppid {2}, {3}, handles {4})" -f $d.Name, $d.PID, $d.PPID, $d.Reason, $d.Handles
    if ($PSCmdlet.ShouldProcess($target, 'Stop-Process -Force')) {
        try {
            Stop-Process -Id $d.PID -Force -ErrorAction Stop
            Start-Sleep -Milliseconds 200
            if (Get-Process -Id $d.PID -ErrorAction SilentlyContinue) {
                $failed++; $d.Reason += '|still-alive'
            } else {
                $killed++; $handlesBack += $d.Handles
            }
        } catch {
            $failed++; $d.Reason += "|kill-failed:$($_.Exception.Message)"
        }
    }
}

# --- report ------------------------------------------------------------------
$mode  = if ($WhatIfPreference) { 'WHATIF' } else { 'EXEC' }
$kept  = @($decisions | Where-Object Action -eq 'KEEP').Count
$fails = @($decisions | Where-Object { $_.Reason -match 'kill-failed|still-alive' })

if ($Json) {
    $summary = [ordered]@{
        mode              = $mode
        targets           = @($TargetNames)
        scanned           = $decisions.Count
        planned           = $planned.Count
        killed            = $killed
        handlesReclaimed  = $handlesBack
        failed            = $failed
        kept              = $kept
        failures          = @($fails | ForEach-Object { "{0}#{1}: {2}" -f $_.Name, $_.PID, $_.Reason })
    }
    $summary | ConvertTo-Json -Compress
} else {
    $decisions | Sort-Object Action, Name, PID |
        Format-Table Name, PID, PPID, Handles, Started, Action, Reason -AutoSize |
        Out-String -Width 200 | Write-Output

    "SUMMARY mode=$mode targets=$($TargetNames -join ',') scanned=$($decisions.Count) planned=$($planned.Count) killed=$killed handlesReclaimed=$handlesBack failed=$failed kept=$kept"
    foreach ($d in $fails) {
        Write-Output ("  FAIL {0}#{1}: {2}" -f $d.Name, $d.PID, $d.Reason)
    }
}
if ($PassThru) { $decisions }
exit 0
