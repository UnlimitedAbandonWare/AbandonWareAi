# Pre/PostToolUse wrapper for scripts/agent_work_guard.py.
# Stdin: hook event JSON. Exit 2 = block, 0 = allow, 1 = fail-open.
# SSOT: scripts/agent_work_guard.py (hook wrapper only).
[CmdletBinding()]
param([switch]$Grok, [switch]$PreTool)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$OutputEncoding = [Text.UTF8Encoding]::new($false)
try {
    [Console]::InputEncoding = $OutputEncoding
    [Console]::OutputEncoding = $OutputEncoding
} catch { }
. (Join-Path $PSScriptRoot 'common_powershell_guard.ps1')
$script:workGuardQuiet = ($env:AWX_WORK_GUARD_QUIET -eq '1')
$script:workGuardDirReady = $false
$root = ''
$p = $null
$processStarted = $false
$scopedPre = $Grok -and $PreTool -and ($env:AWX_GROK_SCOPED_EXEC -eq '1')
function Write-WorkGuardTrace([string]$Root, [string]$Phase, $ExitCode, $ElapsedMs) {
    if ($script:workGuardQuiet) { return }
    try {
        $dir = Join-Path $Root 'var\agent-work-guard'
        if (-not $script:workGuardDirReady) {
            if (-not (Test-Path -LiteralPath $dir)) {
                New-Item -ItemType Directory -Path $dir -Force | Out-Null
            }
            $script:workGuardDirReady = $true
        }
        $line = '{"at":"' + ([DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')) + '","phase":"' + $Phase + '","wrapper":"ps1"'
        if ($null -ne $ExitCode) { $line += ',"exit":' + $ExitCode }
        if ($null -ne $ElapsedMs) { $line += ',"elapsedMs":' + $ElapsedMs }
        $line += '}'
        Add-Content -LiteralPath (Join-Path $dir 'hook-trace.jsonl') -Value $line -Encoding utf8
    } catch { }
}
function Read-WorkGuardInput([int]$Limit) {
    # Hook JSON is UTF-8. Console.In can inherit a different Windows code page.
    $reader = [IO.StreamReader]::new([Console]::OpenStandardInput(), [Text.UTF8Encoding]::new($false))
    $buffer = New-Object char[] 4096
    $text = [Text.StringBuilder]::new()
    while ($text.Length -le $Limit) {
        $remaining = [Math]::Min($buffer.Length, $Limit + 1 - $text.Length)
        $count = $reader.Read($buffer, 0, $remaining)
        if ($count -eq 0) { return $text.ToString() }
        [void]$text.Append($buffer, 0, $count)
    }
    return $null
}

try {
    $root = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot)).TrimEnd('\', '/')
    if (-not $Grok -and -not [string]::IsNullOrWhiteSpace($env:DEVIN_PROJECT_DIR) -and (Test-Path -LiteralPath $env:DEVIN_PROJECT_DIR)) {
        $root = [IO.Path]::GetFullPath($env:DEVIN_PROJECT_DIR).TrimEnd('\', '/')
    }
    $started = [Diagnostics.Stopwatch]::StartNew()
    $py = Join-Path $root 'scripts\agent_work_guard.py'
    if (-not (Test-Path -LiteralPath $py -PathType Leaf)) { if ($scopedPre) { exit 2 }; exit 0 }
    Write-WorkGuardTrace $root 'enter' $null $null
    $stdin = Read-WorkGuardInput 1MB
    if ($null -eq $stdin) {
        [Console]::Error.Write('work-guard: hook-input-oversize')
        Write-WorkGuardTrace $root 'oversize' 0 $started.ElapsedMilliseconds
        if ($scopedPre) { exit 2 }
        exit 0
    }
    $pinfo = [Diagnostics.ProcessStartInfo]::new()
    $pinfo.FileName = 'python'
    $pinfo.Arguments = ConvertTo-NativeArgumentText @('-B', $py, 'hook', '--root', $root)
    $pinfo.UseShellExecute = $false
    $pinfo.RedirectStandardInput = $true
    $pinfo.RedirectStandardOutput = $true
    $pinfo.RedirectStandardError = $true
    $pinfo.StandardOutputEncoding = $OutputEncoding
    $pinfo.StandardErrorEncoding = $OutputEncoding
    $pinfo.EnvironmentVariables['PYTHONUTF8'] = '1'
    $pinfo.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    if ($Grok) { $pinfo.EnvironmentVariables['AWX_WORK_GUARD_HOST'] = 'grok' }
    if ($scopedPre) { $pinfo.EnvironmentVariables['AWX_WORK_GUARD_STRICT'] = '1' }
    $pinfo.CreateNoWindow = $true
    $p = [Diagnostics.Process]::new()
    $p.StartInfo = $pinfo
    $processStarted = $p.Start()
    $budget = [Diagnostics.Stopwatch]::StartNew()
    $outTask = $p.StandardOutput.ReadToEndAsync()
    $errTask = $p.StandardError.ReadToEndAsync()
    $utf8Input = [Text.Encoding]::UTF8.GetBytes($stdin)
    $writeTask = $p.StandardInput.BaseStream.WriteAsync($utf8Input, 0, $utf8Input.Length)
    try {
        $completed = $writeTask.Wait(12000)
    } catch {
        # The child may emit a decision and close its input before consuming it.
        if ($_.Exception.GetBaseException() -isnot [IO.IOException]) { throw }
        $completed = $true
    }
    if ($completed) {
        try { $p.StandardInput.Close() }
        catch { if ($_.Exception.GetBaseException() -isnot [IO.IOException]) { throw } }
        $completed = $p.WaitForExit([Math]::Max(0, 12000 - [int]$budget.ElapsedMilliseconds))
    }
    if ($completed) {
        $drains = [Threading.Tasks.Task[]]@($outTask, $errTask)
        $completed = [Threading.Tasks.Task]::WaitAll($drains, [Math]::Max(0, 12000 - [int]$budget.ElapsedMilliseconds))
    }
    if (-not $completed) {
        [Console]::Error.Write("work-guard-timeout: python hook exceeded 12000ms")
        Write-WorkGuardTrace $root 'timeout' 1 $started.ElapsedMilliseconds
        if ($scopedPre) { exit 2 }
        exit 1
    }
    $out = $outTask.GetAwaiter().GetResult()
    $err = $errTask.GetAwaiter().GetResult()
    $exitCode = $p.ExitCode
    if ($err) { [Console]::Error.Write($err) }
    if ($out) { [Console]::Out.Write($out) }
    Write-WorkGuardTrace $root 'exit' $exitCode $started.ElapsedMilliseconds
    exit $exitCode
} catch {
    [Console]::Error.Write("work-guard-error: $($_.Exception.GetType().Name)")
    if ($root) { Write-WorkGuardTrace $root 'exit' 1 $null }
    if ($scopedPre) { exit 2 }
    exit 1
} finally {
    if ($p) {
        if ($processStarted -and -not $p.HasExited) {
            try { $p.Kill(); [void]$p.WaitForExit(1000) } catch { }
        }
        $p.Dispose()
    }
}
