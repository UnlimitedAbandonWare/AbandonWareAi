#Requires -Version 5.1
# provider_health.ps1 -- presence + reachability probe for the chat fallback
# providers (openai -> gemini -> groq -> ollama_3090). Prints key PRESENCE only
# (never values), endpoint host, TCP/HTTPS reachability, and HTTP status class.
#
#   powershell -NoProfile -File scripts\provider_health.ps1
#   powershell -NoProfile -File scripts\provider_health.ps1 -Probe
#   powershell -NoProfile -File scripts\provider_health.ps1 -Probe -Json
#
# -Probe opens a plain TCP/TLS socket to the provider host (no auth header, no
# key on the wire beyond what TLS requires); httpStatus is the unauthenticated
# response class, so 401/404 still prove reachability.
param(
    [switch]$Probe,
    [switch]$Json,
    [int]$TimeoutSec = 8
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Continue'

$providers = @(
    @{ name = 'openai';      env = @('OPENAI_API_KEY');          host = 'api.openai.com';                    port = 443;  kind = 'cloud' },
    @{ name = 'gemini';      env = @('GEMINI_API_KEY');          host = 'generativelanguage.googleapis.com'; port = 443;  kind = 'cloud' },
    @{ name = 'groq';        env = @('GROQ_API_KEY');            host = 'api.groq.com';                      port = 443;  kind = 'cloud' },
    @{ name = 'chatgpt-oauth'; env = @();                        host = 'chatgpt.com';                       port = 443;  kind = 'oauth' },
    @{ name = 'ollama_3090'; env = @('LLM_API_KEY');             host = '127.0.0.1';                         port = 11435; kind = 'local' }
)

$root = Split-Path -Parent $PSScriptRoot
$dotenvKeys = @{}
foreach ($ef in @('.env.shared', '.env')) {
    $fp = Join-Path $root $ef
    if (Test-Path $fp -PathType Leaf) {
        foreach ($ln in Get-Content $fp -Encoding utf8 -ErrorAction SilentlyContinue) {
            if ($ln -match '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=') { $dotenvKeys[$Matches[1]] = $true }
        }
    }
}

$rows = foreach ($p in $providers) {
    $keyRows = foreach ($e in $p.env) {
        $inEnv = [bool][Environment]::GetEnvironmentVariable($e)
        $inFile = $dotenvKeys.ContainsKey($e)
        @{ env = $e; present = ($inEnv -or $inFile); source = $(if ($inEnv) { 'env' } elseif ($inFile) { 'dotenv' } else { 'none' }) }
    }
    $keyPresent = $true
    if ($p.env.Count -gt 0) { $keyPresent = (($keyRows | Where-Object { $_.present } | Measure-Object).Count -gt 0) }
    $row = [ordered]@{
        provider   = $p.name
        kind       = $p.kind
        keyPresent = $keyPresent
        keyEnv     = ($keyRows | ForEach-Object { "$($_.env):$($_.source)" }) -join ' '
        endpoint   = "$($p.host):$($p.port)"
        reachable  = $null
        httpStatus = $null
        errorClass = $null
        elapsedMs  = $null
    }
    if ($Probe) {
        $sw = [Diagnostics.Stopwatch]::StartNew()
        try {
            $tcp = New-Object System.Net.Sockets.TcpClient
            $iar = $tcp.BeginConnect($p.host, $p.port, $null, $null)
            $ok = $iar.AsyncWaitHandle.WaitOne($TimeoutSec * 1000)
            if ($ok -and $tcp.Connected) { $row.reachable = $true } else { $row.reachable = $false; $row.errorClass = 'tcp_timeout' }
            $tcp.Close()
        } catch {
            $row.reachable = $false
            $row.errorClass = $_.Exception.GetType().Name
        }
        $sw.Stop(); $row.elapsedMs = $sw.ElapsedMilliseconds
        if ($row.reachable -and $p.kind -ne 'local') {
            try {
                $r = Invoke-WebRequest -Uri "https://$($p.host)/" -Method Head -TimeoutSec $TimeoutSec -UseBasicParsing
                $row.httpStatus = [int]$r.StatusCode
            } catch {
                $resp = $_.Exception.Response
                if ($resp) { $row.httpStatus = [int]$resp.StatusCode } else { $row.errorClass = $_.Exception.GetType().Name }
            }
        } elseif ($row.reachable -and $p.name -eq 'ollama_3090') {
            try {
                $r = Invoke-WebRequest -Uri "http://$($p.host):$($p.port)/api/version" -TimeoutSec $TimeoutSec -UseBasicParsing
                $row.httpStatus = [int]$r.StatusCode
            } catch { $row.errorClass = $_.Exception.GetType().Name }
        }
    }
    [pscustomobject]$row
}

$overall = if (($rows | Where-Object { $_.kind -eq 'cloud' -and $_.keyPresent }).Count -gt 0) { 'DEGRADED_OK' } else { 'NO_CLOUD_KEYS' }
if ($Probe -and -not ($rows | Where-Object { $_.reachable -eq $true })) { $overall = 'ALL_UNREACHABLE' }

if ($Json) {
    @{ overall = $overall; providers = $rows } | ConvertTo-Json -Depth 4
} else {
    Write-Host "provider_health overall=$overall probe=$Probe"
    $rows | Format-Table provider, kind, keyPresent, endpoint, reachable, httpStatus, errorClass, elapsedMs -AutoSize
    Write-Host "note: keyPresent flags only - no values are read or printed."
}
exit 0
