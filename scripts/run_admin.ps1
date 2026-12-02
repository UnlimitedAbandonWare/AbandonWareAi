#requires -Version 5.1
# run_admin.ps1 - NO-USER-POWERSHELL admin command wrapper (2026-11-10)
# One-line call for Grok Bot / local agents when admin PowerShell is needed
# (service control, port cleanup, system changes) - never ask the user to run it.
#   -Command "<cmd>" | -Script <path\to\x.ps1> [-TimeoutSec 30] [-Direct]
# Default (non-admin session): enqueue JSON job -> GrokBotAdminRelay (RunLevel
# Highest, cmd-drop\inbox) -> wait for cmd-drop\outbox\<id>.json -> emit
# stdout/stderr and exit with the job's exitCode.
# -Direct: Start-Process powershell.exe -Verb RunAs (interactive UAC).
# Already-elevated session: runs inline.
param(
    [Parameter(Mandatory=$true, ParameterSetName='cmd')]
    [string]$Command,
    [Parameter(Mandatory=$true, ParameterSetName='script')]
    [string]$Script,
    [int]$TimeoutSec = 30,
    [switch]$Direct
)
$ErrorActionPreference = 'Continue'
$toolsDir = 'C:\Users\nninn\grokbot-tools'
$inbox    = Join-Path $toolsDir 'cmd-drop\inbox'
$outbox   = Join-Path $toolsDir 'cmd-drop\outbox'

$isAdmin = [Security.Principal.WindowsPrincipal]::new(
    [Security.Principal.WindowsIdentity]::GetCurrent()
).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if ($Script) {
    if (-not (Test-Path $Script)) { Write-Error "not found: $Script"; exit 3 }
    $Script = (Resolve-Path $Script).Path
}

if ($isAdmin -and -not $Direct) {
    if ($Command) { $o = Invoke-Expression $Command 2>&1 | Out-String }
    else          { $o = & $Script 2>&1 | Out-String }
    if ($o) { Write-Output $o.TrimEnd() }
    $c = $LASTEXITCODE; if ($null -eq $c) { $c = 0 }
    exit $c
}

if ($Direct) {
    $uid     = [guid]::NewGuid().ToString('N').Substring(0,8)
    $tmpWrap = Join-Path $env:TEMP "runadm-$uid.ps1"
    $tmpOut  = Join-Path $env:TEMP "runadm-$uid.out"
    $body = if ($Command) { $Command } else { '& ' + "'" + ($Script -replace "'", "''") + "'" }
    $wrap = "`$ErrorActionPreference='Continue'`ntry { $body } catch { `$_ | Out-String }`n`$c=`$LASTEXITCODE; if (`$null -eq `$c) { `$c = 0 }`nexit `$c"
    [IO.File]::WriteAllText($tmpWrap, $wrap, [Text.UTF8Encoding]::new($false))
    $enc = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes("& '$tmpWrap' *> '$tmpOut'"))
    $p = Start-Process powershell.exe -Verb RunAs -Wait -PassThru `
         -ArgumentList "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -EncodedCommand $enc"
    if (Test-Path $tmpOut) {
        $txt = [IO.File]::ReadAllText($tmpOut)
        if ($txt) { Write-Output $txt.TrimEnd() }
    }
    Remove-Item $tmpWrap, $tmpOut -Force -ErrorAction SilentlyContinue
    exit $p.ExitCode
}

# relay path (non-admin): enqueue -> trigger -> poll outbox
New-Item -ItemType Directory -Force -Path $inbox, $outbox | Out-Null
$id   = 'runadm-{0:yyyyMMdd-HHmmss}-{1}' -f (Get-Date), ([guid]::NewGuid().ToString('N').Substring(0,8))
$task = if ($Command) { 'run-admin-cmd' } else { 'run-admin-script' }
$arg  = if ($Command) { $Command } else { $Script }
$job  = [ordered]@{
    id         = $id
    task       = $task
    arg        = $arg
    enqueuedAt = (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz')
    enqueuedBy = 'run_admin.ps1'
}
[IO.File]::WriteAllText((Join-Path $inbox "$id.json"), ($job | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
try { Start-ScheduledTask -TaskName 'GrokBotAdminRelay' -ErrorAction Stop }
catch { Write-Error "cannot start GrokBotAdminRelay: $($_.Exception.Message)"; exit 4 }

$outFile  = Join-Path $outbox "$id.json"
$deadline = (Get-Date).AddSeconds($TimeoutSec)
while ((Get-Date) -lt $deadline) {
    if (Test-Path $outFile) {
        try {
            $res = Get-Content $outFile -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($res.stdout) { Write-Output ([string]$res.stdout).TrimEnd() }
            exit [int]$res.exitCode
        } catch { Start-Sleep -Milliseconds 500 }
    }
    Start-Sleep -Milliseconds 700
}
$left = Test-Path (Join-Path $inbox "$id.json")
Write-Error "timeout ${TimeoutSec}s waiting for GrokBotAdminRelay (job $id, still-in-inbox=$left)"
exit 124
