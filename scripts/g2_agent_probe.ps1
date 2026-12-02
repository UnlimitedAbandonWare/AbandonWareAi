#requires -Version 5.1
<#
.SYNOPSIS
    Even Realities G2 agent endpoint probe -- exactly ONE non-stream chat.completion POST.

.DESCRIPTION
    Reads URL + TOKEN from a local credential file, sends a single G2-shaped
    non-streaming chat.completion POST (Authorization: Bearer <token>,
    messages=[{role:user, content:"한 문장으로 자기소개해줘"}], stream=false),
    then writes exactly ONE single-line JSON object to stdout. Nothing else is
    emitted to the success stream, so callers can pipe the output straight to
    ConvertFrom-Json.

    All socket stages are bounded: connect + response headers are limited by
    TimeoutSec (HttpWebRequest.Timeout) and body write/read stalls by the same
    budget (HttpWebRequest.ReadWriteTimeout); Expect100Continue is disabled.
    Transport failures, timeouts and non-JSON bodies all end in the same JSON
    shape with result=ERROR and the mapped exit code.

    Never prints the token itself -- only a fingerprint (first 4 chars +
    length). No retry: 401/403/429 are reported once and the script stops.

    Credential file format (tolerant parser, '#' lines are comments):
        URL=https://abandonwareai.kro.kr/api/chat/sync
        TOKEN=awxe_...
    or two bare non-empty lines: first = URL, second = token.

    Output schema (one JSON line):
      result        OK | ERROR
      detail        error description when result=ERROR, else null
      target        probed URL
      tokenFingerprint  first4+len of the token (never the token)
      http          HTTP status code or null on transport failure
      object        response `object` field or null
      model         response `model` field or null
      answerLen     length of choices[0].message.content or 0
      answerHead60  first 60 chars of the answer or null
      stopClass     AUTH_REJECTED | FORBIDDEN | RATE_LIMITED | null
      timeoutSec    configured per-stage socket budget
      exitCode      process exit code (mirrors the real exit)

.NOTES
    Exit codes:
      0  POST answered (HTTP 200 and non-empty choices[0].message.content)
      2  usage / credential-file error
      4  transport error / socket timeout (no HTTP response)
      5  HTTP non-200 (non-auth class) or empty/unparsable answer
      6  401 / 403 / 429 -- auth or rate-limit, no retry
    Server contract: EvenAgentChatContract allows only model|messages|stream
    request fields; final message must be role=user; stream must be absent
    or false.
#>
[CmdletBinding()]
param(
    [string]$CredentialFile = 'C:\Users\nninn\G2_AGENT_CREDENTIAL_LOCAL.txt',
    [int]$TimeoutSec = 30
)
$ErrorActionPreference = 'Stop'
$ProgressPreference    = 'SilentlyContinue'

$probe = [ordered]@{
    result           = 'ERROR'
    detail           = $null
    target           = $null
    tokenFingerprint = $null
    http             = $null
    object           = $null
    model            = $null
    answerLen        = 0
    answerHead60     = $null
    stopClass        = $null
    timeoutSec       = $TimeoutSec
    exitCode         = 2
}

# Any uncaught terminating error still ends in the same single-line JSON shape.
trap {
    Write-ProbeFail ("unexpected error: " + $_.Exception.Message) 4
}

function Write-ProbeResult([int]$Code) {
    $probe.exitCode = $Code
    Write-Output ($probe | ConvertTo-Json -Compress)
    exit $Code
}

function Write-ProbeFail([string]$Message, [int]$Code) {
    $probe.detail = $Message
    Write-ProbeResult $Code
}

if ($TimeoutSec -lt 1) { Write-ProbeFail "TimeoutSec must be >= 1: $TimeoutSec" 2 }
if ([string]::IsNullOrWhiteSpace($CredentialFile) -or
    -not (Test-Path -LiteralPath $CredentialFile)) {
    Write-ProbeFail "credential file not found: $CredentialFile" 2
}

$url = $null
$token = $null
$bareLines = New-Object System.Collections.Generic.List[string]
$credLines = @()
try { $credLines = [System.IO.File]::ReadAllLines($CredentialFile) }
catch { Write-ProbeFail ("credential file unreadable: " + $_.Exception.Message) 2 }
foreach ($rawLine in $credLines) {
    $line = $rawLine.Trim()
    if ($line.Length -eq 0 -or $line.StartsWith('#')) { continue }
    $m = [regex]::Match($line, '^([A-Za-z_][A-Za-z0-9_]*)=(.*)$')
    if ($m.Success) {
        $value = $m.Groups[2].Value.Trim().Trim('"').Trim("'")
        switch ($m.Groups[1].Value.ToUpperInvariant()) {
            { $_ -in 'URL','ENDPOINT','ENDPOINT_URL','AGENT_URL','BASE_URL' } { $url = $value }
            { $_ -in 'TOKEN','AGENT_TOKEN','BEARER','BEARER_TOKEN','AWXE_TOKEN' } { $token = $value }
        }
    } else {
        $bareLines.Add($line)
    }
}
if (-not $url -and $bareLines.Count -ge 1) { $url = $bareLines[0] }
if (-not $token -and $bareLines.Count -ge 2) { $token = $bareLines[1] }
if ([string]::IsNullOrWhiteSpace($url))   { Write-ProbeFail 'credential file has no URL' 2 }
if ([string]::IsNullOrWhiteSpace($token)) { Write-ProbeFail 'credential file has no TOKEN' 2 }

$uri = $null
if (-not [System.Uri]::TryCreate($url, [System.UriKind]::Absolute, [ref]$uri) -or
    ($uri.Scheme -ne 'https' -and $uri.Scheme -ne 'http')) {
    Write-ProbeFail "credential URL is not an absolute http(s) URL: $url" 2
}

$probe.target           = $url
$probe.tokenFingerprint = $token.Substring(0, [Math]::Min(4, $token.Length)) + ' len=' + $token.Length

[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$payload = @{
    messages = @(
        @{ role = 'user'; content = '한 문장으로 자기소개해줘' }
    )
    stream   = $false
}
$bodyBytes = [System.Text.Encoding]::UTF8.GetBytes(($payload | ConvertTo-Json -Depth 5 -Compress))

$statusCode = $null
$rawBody    = $null
$webResp    = $null
$request    = $null
try { $request = [Net.HttpWebRequest]::Create($uri) }
catch { Write-ProbeFail ("request init failed: " + $_.Exception.Message) 4 }
$request.Method            = 'POST'
$request.ContentType       = 'application/json; charset=utf-8'
$request.Accept            = 'application/json'
$request.AllowAutoRedirect = $false
$request.KeepAlive         = $false
$request.Timeout           = $TimeoutSec * 1000
$request.ReadWriteTimeout  = $TimeoutSec * 1000
$request.UserAgent         = 'g2-agent-probe/2'
try { $request.ServicePoint.Expect100Continue = $false } catch { }
$request.Headers.Add('Authorization', 'Bearer ' + $token)
$request.ContentLength = $bodyBytes.Length
try {
    $reqStream = $request.GetRequestStream()
    try { $reqStream.Write($bodyBytes, 0, $bodyBytes.Length) } finally { $reqStream.Dispose() }
    $webResp = $request.GetResponse()
    $statusCode = [int]$webResp.StatusCode
    $reader = New-Object System.IO.StreamReader($webResp.GetResponseStream(), [System.Text.Encoding]::UTF8)
    try { $rawBody = $reader.ReadToEnd() } finally { $reader.Close() }
} catch {
    try { $request.Abort() } catch { }
    $ex = $_.Exception
    $weStatus = $null
    while ($ex -ne $null) {
        if ($ex -is [System.Net.WebException]) {
            if ($webResp -eq $null -and $ex.Response -ne $null) { $webResp = $ex.Response }
            if (-not $weStatus) { $weStatus = $ex.Status.ToString() }
        }
        $ex = $ex.InnerException
    }
    if ($webResp -ne $null) {
        $statusCode = [int]$webResp.StatusCode
        try {
            $reader = New-Object System.IO.StreamReader($webResp.GetResponseStream(), [System.Text.Encoding]::UTF8)
            try { $rawBody = $reader.ReadToEnd() } finally { $reader.Close() }
        } catch { $rawBody = $null }
    } else {
        $stage = if ($weStatus) { $weStatus } else { 'unknown' }
        Write-ProbeFail ("transport error (no HTTP response): " + $stage + ': ' + $_.Exception.Message) 4
    }
} finally {
    if ($webResp -ne $null) { $webResp.Dispose() }
}

$stopClass = $null
switch ($statusCode) {
    401 { $stopClass = 'AUTH_REJECTED' }
    403 { $stopClass = 'FORBIDDEN' }
    429 { $stopClass = 'RATE_LIMITED' }
}

$obj        = $null
$model      = $null
$answer     = $null
$answerLen  = 0
$answerHead = $null
if ($rawBody) {
    try {
        $parsed = $rawBody | ConvertFrom-Json
        $obj    = $parsed.object
        $model  = $parsed.model
        if ($parsed.choices -and $parsed.choices.Count -gt 0 -and $parsed.choices[0].message) {
            $answer = [string]$parsed.choices[0].message.content
        }
    } catch { }
}
if ($answer) {
    $answerLen  = $answer.Length
    $answerHead = if ($answerLen -gt 60) { $answer.Substring(0, 60) } else { $answer }
}

$probe.http         = $statusCode
$probe.object       = $obj
$probe.model        = $model
$probe.answerLen    = $answerLen
$probe.answerHead60 = $answerHead
$probe.stopClass    = $stopClass

if ($statusCode -eq 200 -and $answerLen -gt 0) {
    $probe.result = 'OK'
    Write-ProbeResult 0
}
$probe.detail = $(if ($stopClass) { "$stopClass (no retry)" } elseif ($statusCode -ne 200) { "HTTP $statusCode" } else { 'empty or unparsable answer' })
if ($stopClass) { Write-ProbeResult 6 }
Write-ProbeResult 5
