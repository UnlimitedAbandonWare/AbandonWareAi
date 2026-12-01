#requires -Version 5.1
[CmdletBinding()]
param([switch]$ConfirmManualStart)

$ErrorActionPreference = 'Stop'

function Get-G2OwnerJavaOptions {
    param([AllowNull()][AllowEmptyString()][string]$Previous)
    # Inspect a private copy only; preserve the original prefix byte-for-byte as a string.
    # Reject existing, duplicate, quoted, spaced or otherwise ambiguous owner properties.
    $scan = [regex]::Replace([string]$Previous, '[\s''"\\]', '')
    if ($scan.IndexOf('awx.g2.pc-owner.enabled', [StringComparison]::OrdinalIgnoreCase) -ge 0) {
        throw 'owner-property-already-present'
    }
    $flag = '-Dawx.g2.pc-owner.enabled=true'
    if ([string]::IsNullOrEmpty($Previous)) { return $flag }
    return ($Previous + ' ' + $flag)
}

function Get-G2OwnerRunnerArguments {
    param([string]$RunnerPath)
    return @('-NoProfile', '-File', $RunnerPath, '-MetaDisplay', '-NoGpu', '-ForceRestart', '-Port', '18180', '-NoReapConflicts', '-TimeoutSeconds', '600')
}

function Confirm-G2OwnerManualStart {
    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
        throw 'native-windows-required'
    }
    $null = Import-Module (Join-Path $PSHOME 'Modules\Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1') -Force -ErrorAction Stop
    $null = Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
    $message = "Service: https://abandonwareai.kro.kr`r`n" +
        "This builds/restarts the development service on fixed port 18180.`r`n" +
        "G2 owner-token issuance will be enabled for this server.`r`n" +
        "The current Meta screen may be interrupted.`r`n" +
        'No token is issued by this launcher. Start now? Default: No.'
    $answer = [System.Windows.Forms.MessageBox]::Show(
        $message,
        'Manual G2 owner-token server start',
        [System.Windows.Forms.MessageBoxButtons]::YesNoCancel,
        [System.Windows.Forms.MessageBoxIcon]::Warning,
        [System.Windows.Forms.MessageBoxDefaultButton]::Button2)
    return ($answer -eq [System.Windows.Forms.DialogResult]::Yes)
}

function Get-G2OwnerProcessJavaOptions {
    return [Environment]::GetEnvironmentVariable('JAVA_TOOL_OPTIONS', 'Process')
}

function Set-G2OwnerProcessJavaOptions {
    param([AllowNull()][AllowEmptyString()][object]$Value)
    [Environment]::SetEnvironmentVariable('JAVA_TOOL_OPTIONS', $Value, 'Process')
}

function Invoke-G2OwnerNativeRunner {
    $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $runner = Join-Path $PSScriptRoot 'start_rag_stack.ps1'
    $arguments = @(Get-G2OwnerRunnerArguments -RunnerPath $runner)
    $previousAction = $ErrorActionPreference
    $previousNativeExit = $global:LASTEXITCODE
    try {
        # Windows PowerShell 5.1 can turn native stderr into error records.
        # Suppress all child streams, including Java's JAVA_TOOL_OPTIONS echo.
        $ErrorActionPreference = 'Continue'
        $global:LASTEXITCODE = $null
        & $shell @arguments *> $null
        if ($null -eq $global:LASTEXITCODE) { throw 'runner-exit-unavailable' }
        return [int]$global:LASTEXITCODE
    } finally {
        $global:LASTEXITCODE = $previousNativeExit
        $ErrorActionPreference = $previousAction
    }
}

function Invoke-G2OwnerHandoff {
    param([switch]$ConfirmManualStart)
    if (-not $ConfirmManualStart) {
        Write-Host '[FAIL] reason=manual-switch-required'
        return 2
    }
    try {
        if (-not (Confirm-G2OwnerManualStart)) {
            Write-Host '[FAIL] reason=manual-start-declined'
            return 2
        }
    } catch {
        Write-Host '[FAIL] reason=manual-confirmation-unavailable'
        return 2
    }
    try {
        $previous = Get-G2OwnerProcessJavaOptions
        $next = Get-G2OwnerJavaOptions -Previous $previous
        try {
            Set-G2OwnerProcessJavaOptions -Value $next
            [int]$runnerExit = Invoke-G2OwnerNativeRunner
        } finally {
            Set-G2OwnerProcessJavaOptions -Value $previous
        }
    } catch {
        Write-Host '[FAIL] reason=manual-start-failed'
        return 1
    }
    if ($runnerExit -ne 0) {
        Write-Host ('[FAIL] reason=runner-exit exit={0}' -f $runnerExit)
        return $runnerExit
    }
    Write-Host '[READY] runner-exit=0; public/status/token/device verification pending.'
    Write-Host 'https://abandonwareai.kro.kr/assets/g2-connect/index.html'
    return 0
}

exit (Invoke-G2OwnerHandoff -ConfirmManualStart:$ConfirmManualStart)
