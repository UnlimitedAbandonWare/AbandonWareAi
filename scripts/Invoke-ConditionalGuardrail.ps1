#requires -Version 5.1
<#
.SYNOPSIS
  PowerShell 5.1 UTF-8 bridge for scripts/conditional_change_guardrail.py.
.NOTES
  Uses process-scope UTF-8 stdio without modifying machine ExecutionPolicy.
#>
[CmdletBinding()]
param(
    [string]$Prompt = "",
    [string]$BriefPath = "",
    [string[]]$TargetPaths = @(),
    [ValidateSet("agy", "codex", "cli")]
    [string]$Client = "cli",
    [switch]$Benchmark,
    [switch]$AdvisoryHook,
    [switch]$Json
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$scriptPath = Join-Path $PSScriptRoot "conditional_change_guardrail.py"
$prevOutEnc = [Console]::OutputEncoding
$prevInEnc = [Console]::InputEncoding
try {
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [Console]::OutputEncoding = $utf8NoBom
    [Console]::InputEncoding = $utf8NoBom
    $env:PYTHONUTF8 = "1"
    $env:PYTHONIOENCODING = "utf-8"

    if ($Benchmark) {
        $argsList = @("-B", $scriptPath, "benchmark", "--root", $root)
        if ($Json) { $argsList += "--json" }
        & python @argsList
        exit $LASTEXITCODE
    }

    $argsList = @("-B", $scriptPath, "evaluate", "--root", $root, "--client", $Client)
    if ($BriefPath) {
        $argsList += @("--brief", $BriefPath)
    } else {
        $argsList += @("--prompt", $Prompt)
    }
    foreach ($tp in $TargetPaths) {
        if ($tp) { $argsList += @("--target", $tp) }
    }
    if ($AdvisoryHook) { $argsList += "--advisory" }
    if ($Json) { $argsList += "--json" }

    & python @argsList
    exit $LASTEXITCODE
} finally {
    [Console]::OutputEncoding = $prevOutEnc
    [Console]::InputEncoding = $prevInEnc
}
