<#
.SYNOPSIS
Sends consecutive Even-compatible sync requests; DryRun never sends a request.
.DESCRIPTION
Requires a valid -Token or G2_OWNER_TOKEN for live requests; missing token exits 2 (NO_TOKEN).
Token values are never printed or persisted. Korean questions are encoded as UTF-8 JSON bytes.
Exit 0 means all requested responses passed; exit 1 means a request or response failed.
#>
[CmdletBinding()]
param(
    [string]$BaseUrl = 'http://127.0.0.1:18180',
    [ValidateRange(1, 100)][int]$Count = 3,
    [string]$Token = $env:G2_OWNER_TOKEN,
    [ValidateNotNullOrEmpty()][string]$Question = 'What is the capital of South Korea?',
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$baseUri = $null
if (-not [Uri]::TryCreate($BaseUrl, [UriKind]::Absolute, [ref]$baseUri) -or
    $baseUri.Scheme -notin @('http', 'https') -or $baseUri.UserInfo -or $baseUri.Query -or $baseUri.Fragment) {
    Write-Output 'INVALID_BASE_URL'
    exit 1
}
$endpoint = $BaseUrl.TrimEnd('/') + '/api/chat/sync'
if ($DryRun) {
    Write-Output ('DRY_RUN method=POST endpoint={0} count={1} model=abandonware-ai messages=1 role=user stream=false encoding=UTF-8 budgetHeader=absent token=not_displayed' -f $endpoint, $Count)
    exit 0
}
if ([string]::IsNullOrWhiteSpace($Token)) {
    Write-Output 'NO_TOKEN'
    exit 2
}

function Format-SafeField([string]$Value, [int]$Limit) {
    # Redact an echoed credential before truncating; collapse controls into a single printable line.
    $safe = $Value.Replace($Token, '[REDACTED]') -replace '\bawxe_[A-Za-z0-9_-]+', '[REDACTED]'
    $safe = $safe -replace '[\p{C}\s]+', ' '
    return $safe.Substring(0, [Math]::Min($Limit, $safe.Length))
}

$json = @{
    model = 'abandonware-ai'
    messages = @(@{role = 'user'; content = $Question})
    stream = $false
} | ConvertTo-Json -Depth 5 -Compress
$body = [Text.Encoding]::UTF8.GetBytes($json)
$headers = @{Authorization = 'Bearer ' + $Token; Accept = 'application/json'}
$hasFailure = $false
for ($i = 1; $i -le $Count; $i++) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $status = 0
    $reason = 'REQUEST_ERROR'
    $preview = ''
    $model = ''
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Method Post -Uri $endpoint -Headers $headers `
            -ContentType 'application/json; charset=utf-8' -Body $body -TimeoutSec 35 -MaximumRedirection 0
        $status = [int]$response.StatusCode
        if ($status -ne 200) { throw 'UNEXPECTED_STATUS' }
        $reason = 'INVALID_JSON'
        $reader = [IO.StreamReader]::new($response.RawContentStream, [Text.Encoding]::UTF8, $true)
        try { $payload = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
        $reason = 'EMPTY_CONTENT'
        $content = $payload.choices[0].message.content
        if ($content -isnot [string] -or [string]::IsNullOrWhiteSpace($content)) { throw 'EMPTY_CONTENT' }
        $preview = Format-SafeField $content 40
        $model = Format-SafeField ([string]$payload.model) 80
        $reason = 'PASS'
    } catch {
        # Exception text and response bodies may contain secrets; emit only status and a fixed reason.
        if ($null -ne $_.Exception.Response) {
            $status = [int]$_.Exception.Response.StatusCode
            $reason = 'HTTP_ERROR'
        }
        $hasFailure = $true
    } finally {
        $timer.Stop()
    }
    Write-Output ('request={0} status={1} ms={2} first40="{3}" model="{4}" result={5}' -f `
        $i, $status, $timer.ElapsedMilliseconds, $preview, $model, $reason)
    # Authentication and rate-limit rejections must not trigger another outbound attempt.
    if ($status -in @(401, 403, 429)) { break }
}
if ($hasFailure) { exit 1 }
exit 0
