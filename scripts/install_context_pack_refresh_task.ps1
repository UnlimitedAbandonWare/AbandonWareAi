#Requires -Version 5.1
<#
.SYNOPSIS
  Install / uninstall / preview the Demo1-ContextPack-Refresh scheduled task.

.DESCRIPTION
  Defines a Task Scheduler entry that runs scripts\context_pack_refresh.ps1
  every <IntervalMinutes> minutes (default 10) so CONTEXT_PACK.md is rebuilt
  as soon as its sources (AGENTS.md, routing table, PROJECT_STATUS head,
  skill frontmatter) go stale.

  -WhatIf prints the exact schtasks definition without registering anything.
  -Install registers the task (schtasks /Create ... /F) and verifies via /Query.
  -Uninstall removes it (schtasks /Delete ... /F).
#>
[CmdletBinding()]
param(
    [switch]$Install,
    [switch]$Uninstall,
    [switch]$WhatIf,
    [string]$TaskName = 'Demo1-ContextPack-Refresh',
    [int]$IntervalMinutes = 10,
    [string]$Root = ''
)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

if (-not $Root) {
    $scriptDir = $PSScriptRoot
    if (-not $scriptDir) { $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
    $Root = Split-Path -Parent $scriptDir
}

if (-not ($Install -or $Uninstall -or $WhatIf)) {
    Write-Output 'usage: install_context_pack_refresh_task.ps1 -Install | -Uninstall | -WhatIf'
    exit 2
}
if ($IntervalMinutes -lt 1 -or $IntervalMinutes -gt 1439) {
    Write-Output "IntervalMinutes out of range: $IntervalMinutes"
    exit 2
}

$refresh = Join-Path $Root 'scripts\context_pack_refresh.ps1'
$trPath  = if ($refresh -match '\s') { '"' + $refresh + '"' } else { $refresh }
$trCmd   = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File $trPath"
$createLine = 'schtasks /Create /TN "{0}" /TR "{1}" /SC MINUTE /MO {2} /F' -f $TaskName, $trCmd, $IntervalMinutes
$deleteLine = 'schtasks /Delete /TN "{0}" /F' -f $TaskName

function Invoke-Schtasks([string]$line) {
    # PS5.1 mangles embedded quotes in native args; cmd /c keeps the composed line intact.
    $out = & cmd.exe /c $line 2>&1
    return @{ Exit = $LASTEXITCODE; Output = ($out | Out-String).Trim() }
}

if ($WhatIf) {
    Write-Output 'WHATIF: no changes made'
    Write-Output "TaskName : $TaskName"
    Write-Output "Action   : $trCmd"
    Write-Output "Trigger  : every $IntervalMinutes minute(s) (MINUTE /MO $IntervalMinutes)"
    Write-Output "Install  : $createLine"
    Write-Output "Uninstall: $deleteLine"
    exit 0
}

if ($Uninstall) {
    $r = Invoke-Schtasks $deleteLine
    Write-Output $r.Output
    exit $r.Exit
}

$found = Invoke-Schtasks ('schtasks /Query /TN "{0}"' -f $TaskName)
if ($found.Exit -eq 0) { Write-Output "task exists; recreating with /F: $TaskName" }
$r = Invoke-Schtasks $createLine
Write-Output $r.Output
if ($r.Exit -ne 0) { exit $r.Exit }
$q = Invoke-Schtasks ('schtasks /Query /TN "{0}" /FO LIST' -f $TaskName)
if ($q.Exit -eq 0) { Write-Output 'VERIFY: task registered'; Write-Output $q.Output; exit 0 }
Write-Output 'VERIFY: /Query failed after create'
exit 1
