#Requires -Version 5.1
<#
.SYNOPSIS
Fast ChatGPT OAuth auth check for demo-1 (seconds, zero/minimal network, zero retry).

Reads .secrets\chatgpt_oauth_credentials.json metadata only (expires_at,
refresh_token presence, direct scope - never token values). Exit codes:
  0  access token fresh (or just refreshed) -> verdict=OK
  2  credentials missing/unreadable or no refresh_token -> verdict=AUTH_REQUIRED
  3  refresh due (no -WithRefresh) or refresh failed -> verdict=REFRESH_DUE /
     AUTH_REQUIRED / REFRESH_FAILED
-WithRefresh allows exactly one refresh attempt through
scripts\chatgpt_oauth_refresh_limited.ps1 (/RL LIMITED task, correct IL).
On AUTH_REQUIRED/REFRESH_FAILED it prints the manual re-login guidance and
appends one chan.py ASK line (no secret values, -NoAsk to suppress).
#>
param(
    [string]$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path,
    [int]$RefreshBufferSeconds = 300,
    [switch]$WithRefresh,
    [int]$RefreshTimeoutSeconds = 60,
    [switch]$NoAsk,
    [string]$ChanPy = 'C:\Users\nninn\grokbot-tools\channel\chan.py',
    [string]$PythonExe = 'python',
    [string]$VerdictPath = ''
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$rootAbs = (Resolve-Path -LiteralPath $Root).Path
$credPath = Join-Path $rootAbs '.secrets\chatgpt_oauth_credentials.json'
$helper = Join-Path $PSScriptRoot 'chatgpt_oauth_refresh_limited.ps1'
if (-not $VerdictPath) { $VerdictPath = Join-Path $rootAbs 'var\chatgpt-oauth-auth-check.verdict.json' }
$loginCmd = 'python -B scripts\chatgpt_oauth_flow.py --root . login'

function Send-Ask { param([string]$Verdict, [string]$ReasonCode)
    if ($NoAsk -or -not (Test-Path -LiteralPath $ChanPy)) { return }
    $item = "chatgpt-oauth auth_check verdict=$Verdict reasonCode=$ReasonCode - manual login: $loginCmd"
    try { & $PythonExe -B $ChanPy append --from awx-auth-check --to grok --kind ASK --item $item | Out-Null } catch { }
}
function Exit-Check { param([string]$Verdict, [string]$ReasonCode, [int]$Code,
                            [int]$RemainingSec = -1, [bool]$Ask = $false)
    Write-Output ("verdict={0} reasonCode={1} remainingSec={2}" -f $Verdict, $ReasonCode, $RemainingSec)
    if ($Code -ne 0) { Write-Output ("guidance: manual login: {0}" -f $loginCmd) }
    $doc = [ordered]@{
        schemaVersion = 'awx.chatgpt-oauth-auth-check.v1'
        verdict = $Verdict; reasonCode = $ReasonCode; remainingSec = $RemainingSec
        credentialPath = '.secrets/chatgpt_oauth_credentials.json'; exitCode = $Code
        at = (Get-Date).ToUniversalTime().ToString('o') }
    try { [IO.File]::WriteAllText($VerdictPath, ($doc | ConvertTo-Json -Compress),
                                  (New-Object Text.UTF8Encoding($false))) } catch { }
    if ($Ask) { Send-Ask $Verdict $ReasonCode }
    exit $Code
}

if (-not (Test-Path -LiteralPath $credPath -PathType Leaf)) {
    Exit-Check 'AUTH_REQUIRED' 'credential_missing' 2 -1 $true
}
$doc = $null
try { $doc = Get-Content -LiteralPath $credPath -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop }
catch { Exit-Check 'AUTH_REQUIRED' 'credential_unreadable' 2 -1 $true }

$hasRefresh = [bool]($doc.refresh_token)
$expiresAt = 0.0
try { $expiresAt = [double]$doc.expires_at } catch { $expiresAt = 0.0 }
if (-not $hasRefresh) { Exit-Check 'AUTH_REQUIRED' 'credential_missing' 2 -1 $true }
$remaining = [int]($expiresAt - (Get-Date).ToUniversalTime().Subtract([datetime]'1970-01-01').TotalSeconds)
if ($remaining -gt $RefreshBufferSeconds) { Exit-Check 'OK' 'none' 0 $remaining $false }

if (-not $WithRefresh) {
    Exit-Check 'REFRESH_DUE' 'access_refresh_due' 3 $remaining $false
}

# One refresh attempt through the /RL LIMITED helper; no retry on 401/403/429.
$helperVerdict = Join-Path $rootAbs 'var\chatgpt-oauth-refresh-limited.verdict.json'
& powershell -NoProfile -ExecutionPolicy Bypass -File $helper -Root $rootAbs `
    -TimeoutSeconds ([Math]::Min(60, [Math]::Max(1, $RefreshTimeoutSeconds))) `
    -LogPath (Join-Path $rootAbs 'var\chatgpt-oauth-refresh-limited.log') `
    -VerdictPath $helperVerdict | Out-Null
$rc = $LASTEXITCODE
$reason = 'unknown'; $verdict = 'REFRESH_FAILED'
try {
    $hv = Get-Content -LiteralPath $helperVerdict -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
    if ($hv.reasonCode) { $reason = [string]$hv.reasonCode }
    if ($hv.verdict -in @('OK', 'AUTH_REQUIRED', 'REFRESH_FAILED')) { $verdict = [string]$hv.verdict }
} catch { }
if ($rc -eq 0) {
    try { $doc = Get-Content -LiteralPath $credPath -Raw | ConvertFrom-Json } catch { $doc = $null }
    $remaining2 = -1
    if ($doc -ne $null) { try { $remaining2 = [int]([double]$doc.expires_at - (Get-Date).ToUniversalTime().Subtract([datetime]'1970-01-01').TotalSeconds) } catch { $remaining2 = -1 } }
    if ($remaining2 -gt $RefreshBufferSeconds) { Exit-Check 'OK' 'none' 0 $remaining2 $false }
    Exit-Check 'REFRESH_FAILED' 'unverified_refresh' 3 $remaining2 $true
}
if ($verdict -ne 'AUTH_REQUIRED') { $verdict = 'REFRESH_FAILED' }
Exit-Check $verdict $reason 3 $remaining $true
