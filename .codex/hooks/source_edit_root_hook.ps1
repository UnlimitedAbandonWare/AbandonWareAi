#requires -Version 5.1
<#
.SYNOPSIS
  UserPromptSubmit hook entry (Windows): resolve the project root from this
  file's own location (root/.codex/hooks/), verify the root markers, then run
  source_edit_triage.py directly. Replaces the former inline -Command payload
  whose $variables were interpolated away by the host's outer command layer.

  2026-11-26 w12: python fast-path — the classifier is spawned once via a
  CreateNoWindow ProcessStartInfo instead of routing through
  source_edit_triage.ps1, so no extra PowerShell layer or console window is
  created. Equivalent output contract: the .py emits the same
  hookSpecificOutput JSON with the same <=1024-byte cap.

.NOTES
  Contract: stdout may carry one hookSpecificOutput JSON object; diagnostics go
  to stderr; this gate is advisory, so every path exits 0.
#>
[CmdletBinding()]
param()
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
try {
    $root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).ProviderPath
    $markers = @('.git', 'AGENTS.md', 'settings.gradle.kts', 'build.gradle.kts')
    $missing = @($markers | Where-Object { -not (Test-Path -LiteralPath (Join-Path $root $_)) })
    $triage = Join-Path $root '.codex\hooks\source_edit_triage.py'
    if ($missing.Count -ne 0 -or -not (Test-Path -LiteralPath $triage -PathType Leaf)) {
        [Console]::Error.Write("source-edit-preflight-root-unresolved missing=$($missing -join ',')")
        exit 0
    }
    $pinfo = [Diagnostics.ProcessStartInfo]::new()
    $pinfo.FileName = (Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    $pinfo.Arguments = '-B "' + $triage + '"'
    $pinfo.UseShellExecute = $false
    $pinfo.RedirectStandardInput = $true
    $pinfo.RedirectStandardOutput = $true
    $pinfo.RedirectStandardError = $true
    $pinfo.StandardOutputEncoding = [Text.Encoding]::UTF8
    $pinfo.StandardErrorEncoding = [Text.Encoding]::UTF8
    $pinfo.CreateNoWindow = $true
    $p = [Diagnostics.Process]::new()
    $p.StartInfo = $pinfo
    $started = $p.Start()
    try {
        if (-not $started) { exit 0 }
        $outTask = $p.StandardOutput.ReadToEndAsync()
        $errTask = $p.StandardError.ReadToEndAsync()
        $budget = [Diagnostics.Stopwatch]::StartNew()
        $completed = $true
        if ([Console]::IsInputRedirected) {
            try {
                $copy = [Console]::OpenStandardInput().CopyToAsync($p.StandardInput.BaseStream)
                $completed = $copy.Wait(8000)
            } catch {
                if ($_.Exception.GetBaseException() -isnot [IO.IOException]) { throw }
            }
        }
        try { $p.StandardInput.Close() }
        catch { if ($_.Exception.GetBaseException() -isnot [IO.IOException]) { throw } }
        if ($completed) {
            $completed = $p.WaitForExit([Math]::Max(1, 8000 - [int]$budget.ElapsedMilliseconds))
        }
        if (-not $completed) {
            [Console]::Error.Write('source-edit-preflight-timeout')
        } else {
            [void][Threading.Tasks.Task]::WaitAll([Threading.Tasks.Task[]]@($outTask, $errTask), 2000)
            $out = if ($outTask.IsCompleted) { $outTask.GetAwaiter().GetResult() } else { '' }
            $err = if ($errTask.IsCompleted) { $errTask.GetAwaiter().GetResult() } else { '' }
            if ($err) { [Console]::Error.Write($err) }
            if ($out) { [Console]::Out.Write($out) }
            if ($p.ExitCode -ne 0) { [Console]::Error.Write("source-edit-preflight-exit:$($p.ExitCode)") }
        }
    } finally {
        if ($started -and -not $p.HasExited) { try { $p.Kill() } catch { } }
        $p.Dispose()
    }
} catch {
    [Console]::Error.Write("source-edit-preflight-error: $($_.Exception.Message)")
}
exit 0
