#Requires -Version 5.1
<#
.SYNOPSIS
Runs `chatgpt_oauth_flow.py refresh` inside a one-shot LIMITED scheduled task.

Elevated launchers spawn the refresh python with an elevated token, so the
staged temp file is owned by BUILTIN\Administrators while the credentials file
is owned by the normal user; chatgpt_oauth_flow.py then fails closed at the
storage-protection compare. This helper creates a schtasks /SC ONCE task as
the current user with /RL LIMITED (no /RP: interactive logon token, nothing
stored), runs it, polls /Query for the numeric Last Result column, deletes the
task, and exits with the refresh's exit code. Refresh stdout/stderr go to
var\chatgpt-oauth-refresh-limited.log (masked token output only).
#>
param(
    [string]$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path,
    [int]$TimeoutSeconds = 60,
    [string]$RunAsUser = '',
    [string]$TaskName = '',
    [string]$SchtasksExe = 'schtasks.exe',
    [string]$LogPath = '',
    [string]$VerdictPath = '',
    [switch]$PlanOnly
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$rootAbs = (Resolve-Path -LiteralPath $Root).Path
if (-not $RunAsUser) {
    $RunAsUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
}
if (-not $TaskName) {
    $TaskName = 'awx-oauth-refresh-' + [guid]::NewGuid().ToString('N').Substring(0, 10)
}
if ($TimeoutSeconds -gt 60) { $TimeoutSeconds = 60 }
if ($TimeoutSeconds -lt 1) { $TimeoutSeconds = 1 }
$varDir = Join-Path $rootAbs 'var'
if (-not $LogPath) { $LogPath = Join-Path $varDir 'chatgpt-oauth-refresh-limited.log' }
if (-not $VerdictPath) { $VerdictPath = Join-Path $varDir 'chatgpt-oauth-refresh-limited.verdict.json' }
$cmdPath = Join-Path $varDir 'awx-oauth-refresh-limited-task.cmd'
$cmdBody = "@echo off`r`ncd /d `"$rootAbs`"`r`n" +
    "python -B scripts\chatgpt_oauth_flow.py --root . refresh >> `"$LogPath`" 2>&1`r`n" +
    "exit /b %ERRORLEVEL%`r`n"
$startAt = (Get-Date).AddMinutes(2).ToString('HH:mm')

$createArgs = @('/Create', '/TN', $TaskName, '/TR', "`"$cmdPath`"",
                '/SC', 'ONCE', '/ST', $startAt, '/RL', 'LIMITED',
                '/RU', $RunAsUser, '/F')
$runArgs = @('/Run', '/TN', $TaskName)
$queryArgs = @('/Query', '/TN', $TaskName, '/V', '/FO', 'CSV', '/NH')
$deleteArgs = @('/Delete', '/TN', $TaskName, '/F')

if ($PlanOnly) {
    Write-Output ("taskCmd: " + ($cmdBody -replace "`r`n", ' | '))
    Write-Output ("schtasks " + ($createArgs -join ' '))
    Write-Output ("schtasks " + ($runArgs -join ' '))
    Write-Output ("schtasks " + ($queryArgs -join ' ') +
                  "  # poll <= ${TimeoutSeconds}s until Last Result is terminal")
    Write-Output ("schtasks " + ($deleteArgs -join ' '))
    exit 0
}

# PlanOnly must leave both absent directories and existing task files intact.
New-Item -ItemType Directory -Force -Path $varDir | Out-Null
[IO.File]::WriteAllText($cmdPath, $cmdBody, (New-Object Text.UTF8Encoding($false)))

# A bare task Last Result of 0 is not proof the refresh succeeded: the
# verdict comes from the log delta appended during THIS run (the refresh
# prints "refresh OK" only on success). Failure/suspected invalid_grant must
# never exit 0 (awx-keepalive 2026-11-06..09 silent-green incident).
$script:LogBaseLen = 0
function Get-LogDelta {
    if (-not (Test-Path -LiteralPath $LogPath)) { return '' }
    $len = (Get-Item -LiteralPath $LogPath).Length
    if ($len -eq 0 -or $len -eq $script:LogBaseLen) { return '' }
    if ($len -lt $script:LogBaseLen) { $script:LogBaseLen = 0 }
    $fs = [IO.File]::Open($LogPath, 'Open', 'Read', 'ReadWrite')
    try {
        $fs.Seek($script:LogBaseLen, 'Begin') | Out-Null
        $buf = New-Object byte[] ($len - $script:LogBaseLen)
        $read = $fs.Read($buf, 0, $buf.Length)
        return [Text.Encoding]::UTF8.GetString($buf, 0, $read)
    } finally { $fs.Dispose() }
}
function Exit-WithVerdict {
    param([string]$Verdict, [string]$ReasonCode, $TaskResult,
          [bool]$Verified, [int]$Code, [string]$Why = '')
    if ($Why) { [Console]::Error.WriteLine($Why) }
    Write-Output ("verdict={0} reasonCode={1} taskResult={2} refreshVerified={3}" -f
                  $Verdict, $ReasonCode, $TaskResult, [int]$Verified)
    $doc = [ordered]@{
        schemaVersion = 'awx.chatgpt-oauth-refresh-verdict.v1'
        verdict = $Verdict; reasonCode = $ReasonCode; taskResult = $TaskResult
        refreshVerified = $Verified; exitCode = $Code
        at = (Get-Date).ToUniversalTime().ToString('o') }
    try { [IO.File]::WriteAllText($VerdictPath, ($doc | ConvertTo-Json -Compress),
                                  (New-Object Text.UTF8Encoding($false))) } catch { }
    exit $Code
}
$failCode = { param($r) if ($r -ne 0) { $r } else { 3 } }

& $SchtasksExe @createArgs | Out-Null
if ($LASTEXITCODE -ne 0) { Exit-WithVerdict 'REFRESH_FAILED' 'schtasks_failed' -1 $false 5 "schtasks /Create failed exit=$LASTEXITCODE" }
try {
    try { if (Test-Path -LiteralPath $LogPath) { $script:LogBaseLen = (Get-Item -LiteralPath $LogPath).Length } } catch { $script:LogBaseLen = 0 }
    & $SchtasksExe @runArgs | Out-Null
    if ($LASTEXITCODE -ne 0) { Exit-WithVerdict 'REFRESH_FAILED' 'schtasks_failed' -1 $false 5 "schtasks /Run failed exit=$LASTEXITCODE" }
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $result = $null
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 1
        $out = & $SchtasksExe @queryArgs 2>$null
        if ($LASTEXITCODE -ne 0) { continue }
        $line = ($out | Select-Object -First 1) -as [string]
        if (-not $line) { continue }
        $cols = ($line.Trim() -replace '^"|"$', '') -split '","'
        if ($cols.Count -lt 7) { continue }
        $last = 0
        if (-not [int]::TryParse($cols[6], [ref]$last)) { continue }
        # 267009 = still running, 267011 = has not run yet; keep polling.
        if ($last -eq 267009 -or $last -eq 267011) { continue }
        $result = $last
        break
    }
    $delta = Get-LogDelta
    if ($null -eq $result) {
        Exit-WithVerdict 'REFRESH_FAILED' 'task_timeout' -1 $false 6 "task $TaskName did not finish within ${TimeoutSeconds}s"
    }
    if ($result -eq 0 -and $delta -match 'refresh OK') {
        Exit-WithVerdict 'OK' 'none' $result $true 0
    }
    foreach ($rc in @('invalid_grant', 'invalid_client', 'unauthorized', 'forbidden')) {
        if ($delta -match [regex]::Escape($rc)) {
            Exit-WithVerdict 'AUTH_REQUIRED' $rc $result $false (& $failCode $result)
        }
    }
    if ($delta -match 'no refresh_token|re-run ''login''|ERROR exit=2') {
        Exit-WithVerdict 'AUTH_REQUIRED' 'credential_missing' $result $false (& $failCode $result)
    }
    foreach ($rc in @('rate_limited', 'storage_blocked', 'refresh_busy', 'provider_error')) {
        if ($delta -match [regex]::Escape($rc)) {
            Exit-WithVerdict 'REFRESH_FAILED' $rc $result $false (& $failCode $result)
        }
    }
    if ($result -eq 0) { Exit-WithVerdict 'REFRESH_FAILED' 'unverified_success' $result $false 3 }
    Exit-WithVerdict 'REFRESH_FAILED' ("task_exit_" + $result) $result $false $result
} finally {
    & $SchtasksExe @deleteArgs 2>$null | Out-Null
}
