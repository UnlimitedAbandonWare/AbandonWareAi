# Thin PowerShell proxy for scripts/agent_scope_lease.py so PowerShell-native
# callers get the same work-scope coordinator without typing the interpreter.
# All semantics, state and exit codes live in the Python tool.
# SSOT: scripts/agent_scope_lease.py
[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Rest
)

$ErrorActionPreference = 'Stop'
$OutputEncoding = [Text.UTF8Encoding]::new($false)
try {
    [Console]::InputEncoding = $OutputEncoding
    [Console]::OutputEncoding = $OutputEncoding
} catch { }
$tool = Join-Path $PSScriptRoot 'agent_scope_lease.py'
if (-not (Test-Path -LiteralPath $tool -PathType Leaf)) {
    Write-Host "[agent-scope-lease][tool-missing] $tool"
    exit 6
}
$root = Split-Path -Parent $PSScriptRoot
$argv = @('-B', $tool, '--root', $root)
if ($null -ne $Rest) { $argv += $Rest }
$startInfo = [Diagnostics.ProcessStartInfo]::new()
$startInfo.FileName = @(Get-Command python.exe -CommandType Application)[0].Source
$startInfo.WorkingDirectory = $ExecutionContext.SessionState.Path.CurrentFileSystemLocation.Path
$startInfo.UseShellExecute = $false
$startInfo.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
# Apply Windows argv quoting before starting Python to preserve empty strings and quotes.
$startInfo.Arguments = ($argv | ForEach-Object {
    '"' + [regex]::Replace([regex]::Replace([string]$_, '(\\*)"', '$1$1\"'), '(\\+)$', '$1$1') + '"'
}) -join ' '
$proc = [Diagnostics.Process]::Start($startInfo)
try {
    $proc.WaitForExit()
    $exitCode = $proc.ExitCode
} finally {
    $proc.Dispose()
}
exit $exitCode
