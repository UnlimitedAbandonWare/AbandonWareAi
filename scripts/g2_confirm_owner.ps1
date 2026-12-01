[CmdletBinding()]
param([string]$PairingCode = '')
$ErrorActionPreference = 'Stop'
$script:Outcome = [ordered]@{ result = 'cancelled'; detail = $null; challengeId = $null; approved = $false }
# Any uncaught terminating error still ends in the same single-line JSON shape.
trap {
    $script:Outcome.result = 'error'
    $script:Outcome.detail = 'fatal'
    Write-Output ($script:Outcome | ConvertTo-Json -Compress)
    exit 1
}
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Security
Add-Type -AssemblyName System.Net.Http
[System.Windows.Forms.Application]::EnableVisualStyles()
$ServiceOrigin = [Uri]'https://abandonwareai.kro.kr'
$ApiBase = '/api/public/g2/owner-token'
$handler = [Net.Http.HttpClientHandler]::new()
$handler.AllowAutoRedirect = $false
$handler.UseCookies = $true
$handler.CookieContainer = [Net.CookieContainer]::new()
$client = [Net.Http.HttpClient]::new($handler)
$client.Timeout = [TimeSpan]::FromSeconds(10)
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

function Read-LimitedJson([Net.Http.HttpResponseMessage]$Response) {
    $contentType = $Response.Content.Headers.ContentType
    if ($null -eq $contentType -or $contentType.MediaType -ne 'application/json') { throw 'response-format' }
    if ($Response.Content.Headers.ContentLength -gt 16384) { throw 'response-size' }
    $openTask = $Response.Content.ReadAsStreamAsync()
    if ([Threading.Tasks.Task]::WaitAny([Threading.Tasks.Task[]]@($openTask), 10000) -lt 0) { throw 'response-timeout' }
    $stream = $openTask.GetAwaiter().GetResult()
    $buffer = New-Object byte[] 16385
    $used = 0
    $bodyClock = [Diagnostics.Stopwatch]::StartNew()
    try {
        while ($used -lt $buffer.Length) {
            $remainingMs = 10000 - [int][Math]::Min($bodyClock.ElapsedMilliseconds, 10000)
            if ($remainingMs -le 0) { throw 'response-timeout' }
            $read = $stream.ReadAsync($buffer, $used, $buffer.Length - $used)
            if ([Threading.Tasks.Task]::WaitAny([Threading.Tasks.Task[]]@($read), $remainingMs) -lt 0) { throw 'response-timeout' }
            $count = $read.GetAwaiter().GetResult()
            if ($count -le 0) { break }
            $used += $count
        }
        if ($used -gt 16384) { throw 'response-size' }
        return ([Text.Encoding]::UTF8.GetString($buffer,0,$used) | ConvertFrom-Json)
    } finally { [Array]::Clear($buffer,0,$buffer.Length); $stream.Dispose() }
}
function Invoke-OwnerRequest([string]$Method,[string]$Route,[string]$Body,[string]$CsrfHeader,[string]$CsrfValue) {
    $uri = [Uri]::new($ServiceOrigin, $ApiBase + $Route)
    if ($uri.Scheme -ne 'https' -or $uri.Authority -ne $ServiceOrigin.Authority -or $uri.UserInfo) { throw 'origin-mismatch' }
    $request = [Net.Http.HttpRequestMessage]::new([Net.Http.HttpMethod]::new($Method),$uri)
    $response = $null
    try {
        [void]$request.Headers.Accept.ParseAdd('application/json')
        if ($Method -eq 'POST') {
            if ($CsrfHeader -notin @('X-XSRF-TOKEN','X-CSRF-TOKEN') -or [string]::IsNullOrWhiteSpace($CsrfValue) -or $CsrfValue.Length -gt 1024 -or $CsrfValue.Contains("`r") -or $CsrfValue.Contains("`n")) { throw 'csrf-format' }
            $request.Headers.Add($CsrfHeader,$CsrfValue)
            $request.Content = [Net.Http.StringContent]::new($Body,[Text.Encoding]::UTF8,'application/json')
        }
        $sendTask = $client.SendAsync($request,[Net.Http.HttpCompletionOption]::ResponseHeadersRead)
        if ([Threading.Tasks.Task]::WaitAny([Threading.Tasks.Task[]]@($sendTask), 15000) -lt 0) {
            $client.CancelPendingRequests()
            throw 'request-timeout'
        }
        $response = $sendTask.GetAwaiter().GetResult()
        if ([int]$response.StatusCode -ne 200 -or $response.Headers.Location) { throw 'request-not-approved' }
        return Read-LimitedJson $response
    } finally {
        if ($null -ne $response) { $response.Dispose() }
        $request.Dispose()
    }
}
function Assert-Lookup([object]$Data,[string]$ExpectedCode) {
    if ($Data.schemaVersion -ne 'g2-owner-token/v1' -or $Data.serviceOrigin -ne $ServiceOrigin.AbsoluteUri.TrimEnd('/') -or $Data.endpointPath -ne '/api/chat/sync' -or $Data.scope -ne 'POST /api/chat/sync' -or [int]$Data.tokenTtlSeconds -lt 3600 -or [int]$Data.tokenTtlSeconds -gt 604800 -or ([int]$Data.tokenTtlSeconds % 3600) -ne 0 -or [int]$Data.requestsPerMinute -ne 10 -or $Data.pairingCode -ne $ExpectedCode) { throw 'contract-mismatch' }
    if ([string]$Data.challengeId -notmatch '^[A-Za-z0-9_-]{1,128}$') { throw 'challenge-format' }
    if ([string]$Data.ciphertextBase64 -notmatch '^[A-Za-z0-9+/]+={0,2}$' -or ([string]$Data.ciphertextBase64).Length -gt 8192) { throw 'ciphertext-format' }
    $now = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    if ([long]$Data.expiresAtEpochMs -le $now -or [long]$Data.expiresAtEpochMs -gt ($now + 300000)) { throw 'challenge-expired' }
    if ($Data.PSObject.Properties.Name -contains 'token' -or $Data.PSObject.Properties.Name -contains 'owner' -or $Data.PSObject.Properties.Name -contains 'binding') { throw 'unexpected-private-response' }
    if ($Data.csrf.headerName -notin @('X-XSRF-TOKEN','X-CSRF-TOKEN') -or [string]::IsNullOrWhiteSpace([string]$Data.csrf.value)) { throw 'csrf-unavailable' }
}
$form = [Windows.Forms.Form]::new()
$form.Text = 'G2 PC 계정 확인'
$form.ClientSize = [Drawing.Size]::new(570,255)
$form.StartPosition = 'CenterScreen'
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.MinimizeBox = $false
$info = [Windows.Forms.Label]::new()
$info.Location = [Drawing.Point]::new(16,15)
$info.Size = [Drawing.Size]::new(535,72)
$info.Text = "원래 G2 발급 페이지의 코드를 입력해 주세요.`r`n서비스 https://abandonwareai.kro.kr`r`n현재 Windows 계정의 보호 기능을 확인하며 ID나 비밀번호를 받지 않습니다."
$code = [Windows.Forms.TextBox]::new()
$code.Location = [Drawing.Point]::new(18,96)
$code.Size = [Drawing.Size]::new(330,30)
$code.CharacterCasing = 'Upper'
$code.MaxLength = 32
$code.Text = $PairingCode.Trim().ToUpperInvariant()
$button = [Windows.Forms.Button]::new()
$button.Location = [Drawing.Point]::new(365,93)
$button.Size = [Drawing.Size]::new(185,34)
$button.Text = '내용 확인 후 승인'
$status = [Windows.Forms.Label]::new()
$status.Location = [Drawing.Point]::new(18,145)
$status.Size = [Drawing.Size]::new(530,90)
$status.Text = '본인이 시작한 브라우저 요청만 승인해 주세요. 자동 승인은 하지 않습니다.'
$button.Add_Click({
    $plain = $null; $blob = $null; $proofBase64 = $null; $jsonBody = $null; $lookup = $null
    $button.Enabled = $false
    try {
        $publicCode = $code.Text.Trim().ToUpperInvariant()
        if ($publicCode -notmatch '^[A-Z0-9]{8,32}$') { $status.Text='브라우저에 표시된 코드를 정확히 입력해 주세요.'; $script:Outcome.result='error'; $script:Outcome.detail='code-format'; return }
        $lookup = Invoke-OwnerRequest 'GET' ('/challenges/by-code/' + $publicCode) $null $null $null
        Assert-Lookup $lookup $publicCode
        $script:Outcome.challengeId = [string]$lookup.challengeId
        $notice = "본인이 시작한 요청이 맞습니까?`r`n`r`n서비스 https://abandonwareai.kro.kr`r`n브라우저 코드 $publicCode`r`n범위 G2 채팅 주소 /api/chat/sync`r`n유효기간 $([int]([int]$lookup.tokenTtlSeconds / 3600))시간, 분당 10회`r`n새 발급 성공 후 이전 G2 전용 값은 무효화됩니다.`r`n`r`n확인하면 원래 브라우저에서 한 번 발급할 수 있습니다."
        $choice = [Windows.Forms.MessageBox]::Show($form,$notice,'G2 발급 요청 확인',[Windows.Forms.MessageBoxButtons]::YesNo,[Windows.Forms.MessageBoxIcon]::Question,[Windows.Forms.MessageBoxDefaultButton]::Button2)
        if ($choice -ne [Windows.Forms.DialogResult]::Yes) { $status.Text='승인하지 않았습니다. 새 발급은 진행되지 않았습니다.'; $script:Outcome.result='declined'; $script:Outcome.detail='user-declined'; return }
        # Explicit local confirmation above precedes account-scope decryption.
        $blob = [Convert]::FromBase64String([string]$lookup.ciphertextBase64)
        if ($blob.Length -lt 64 -or $blob.Length -gt 4096) { throw 'ciphertext-size' }
        $entropy = [Text.Encoding]::UTF8.GetBytes('AbandonWareAI/EvenG2OwnerProof/v1')
        $plain = [Security.Cryptography.ProtectedData]::Unprotect($blob,$entropy,[Security.Cryptography.DataProtectionScope]::CurrentUser)
        if ($plain.Length -ne 32) { throw 'proof-size' }
        $proofBase64 = [Convert]::ToBase64String($plain)
        $jsonBody = @{challengeId=[string]$lookup.challengeId;proofBase64=$proofBase64} | ConvertTo-Json -Compress
        $approved = Invoke-OwnerRequest 'POST' '/approvals' $jsonBody ([string]$lookup.csrf.headerName) ([string]$lookup.csrf.value)
        if ($approved.schemaVersion -ne 'g2-owner-token/v1' -or $approved.challengeId -ne $lookup.challengeId -or $approved.state -ne 'APPROVED' -or $approved.PSObject.Properties.Name -contains 'token') { throw 'approval-response' }
        $status.Text = 'PC 계정 확인을 마쳤습니다. 원래 브라우저로 돌아가 URL과 발급 결과를 확인해 주세요.'
        $script:Outcome.result='approved'; $script:Outcome.detail='ok'; $script:Outcome.approved=$true
    } catch {
        # Do not print response bodies, OS exceptions, cookies, proofs or ciphertext.
        $status.Text = '확인을 완료하지 못했습니다. 코드의 만료 여부와 서버 상태를 확인해 주세요. 승인하지 못한 요청으로 기존 발급 값은 바뀌지 않습니다.'
        $known = @('response-format','response-size','response-timeout','origin-mismatch','csrf-format','request-not-approved','request-timeout','request-unreachable','contract-mismatch','challenge-format','ciphertext-format','challenge-expired','unexpected-private-response','csrf-unavailable','ciphertext-size','proof-size','approval-response')
        $reason = [string]$_.Exception.Message
        $inner = $_.Exception
        while ($null -ne $inner.InnerException) { $inner = $inner.InnerException }
        if ($inner -is [OperationCanceledException]) { $reason = 'request-timeout' }
        elseif ($inner -is [Net.Http.HttpRequestException]) { $reason = 'request-unreachable' }
        if ($known -notcontains $reason) { $reason = 'error' }
        $script:Outcome.result='error'; $script:Outcome.detail=$reason
    } finally {
        if ($null -ne $plain) { [Array]::Clear($plain,0,$plain.Length) }
        if ($null -ne $blob) { [Array]::Clear($blob,0,$blob.Length) }
        $plain=$null; $blob=$null; $proofBase64=$null; $jsonBody=$null; $lookup=$null
        $button.Enabled=$true
    }
})
$form.Controls.AddRange(@($info,$code,$button,$status))
try { [void]$form.ShowDialog() } catch { $script:Outcome.result='error'; $script:Outcome.detail='dialog-unavailable' } finally { $client.Dispose();$handler.Dispose();$form.Dispose() }
Write-Output ($script:Outcome | ConvertTo-Json -Compress)
if ($script:Outcome.result -eq 'approved') { exit 0 }
exit 1
