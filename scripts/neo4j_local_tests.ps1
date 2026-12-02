$ErrorActionPreference = 'Stop'
$helper = Join-Path $PSScriptRoot 'neo4j_local.ps1'
if (-not (Test-Path -LiteralPath $helper)) { throw 'RED: neo4j lifecycle helper missing' }
. $helper
$script:checks = 0
function Assert-Local($ok, $message) {
    if (-not $ok) { throw $message }
    $script:checks++
}
function Assert-Refused([scriptblock]$action, $reason) {
    try { & $action; throw 'expected refusal missing' }
    catch { Assert-Local ($_.Exception.Message -eq $reason) $reason }
}
$fixture = Join-Path ([IO.Path]::GetTempPath()) ('neo4j-contract-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $fixture | Out-Null
try {
    Assert-Local ((Get-Neo4jHome $fixture '5.26.32') -eq (Join-Path $fixture 'neo4j-community-5.26.32')) 'versioned home'
    Assert-Refused { Get-Neo4jHome $fixture '../escape' } 'neo4j-version-invalid'
    Assert-Refused { Get-Neo4jHome $fixture '2026.09.0' } 'neo4j-version-invalid'
    $conf = '# preserve vendor option' + "`nserver.default_listen_address=0.0.0.0`nserver.bolt.listen_address=:9999`n"
    $updated = Set-Neo4jLoopbackConfig $conf
    Assert-Local ($updated -match '(?m)^server.default_listen_address=127.0.0.1\r?$') 'loopback default'
    Assert-Local ($updated -match '(?m)^server.bolt.listen_address=127.0.0.1:7687\r?$') 'bolt loopback'
    Assert-Local ($updated -match '(?m)^server.http.listen_address=127.0.0.1:7474\r?$') 'http loopback'
    Assert-Local ($updated -match '(?m)^server.https.enabled=false\r?$') 'https disabled'
    Assert-Local ($updated -notmatch '0.0.0.0|9999') 'prior public bind removed'
    Assert-Local ($updated.Contains('# preserve vendor option')) 'vendor config preserved'
    Assert-Local ((Set-Neo4jLoopbackConfig $updated) -eq $updated) 'config idempotent'
    Assert-Local ((Get-Neo4jSeedDocument 1).sessionId -eq 'neo4j-local-seed-001') 'synthetic session namespace'
    Assert-Local ((Get-Neo4jSeedDocument 1).domain -eq 'GENERAL') 'retrieval domain'
    Assert-Local ((Get-Neo4jSeedDocument 1).dryRun -eq $false) 'real graph write requested'
    Assert-Refused { Get-Neo4jSeedDocument 201 } 'seed-index-invalid'
    Assert-Refused { Resolve-Neo4jSeedInput '' $false 1 } 'graph-seed-real-file-manifest-required'
    Assert-Local ((Get-Neo4jSeedBaseUri 'http://127.0.0.1:18190') -eq 'http://127.0.0.1:18190') 'isolated loopback port accepted'
    Assert-Refused { Get-Neo4jSeedBaseUri 'https://example.com' } 'graph-seed-loopback-required'
    Assert-Refused { Get-Neo4jSeedBaseUri 'http://127.0.0.1:18190/other' } 'graph-seed-loopback-required'
    Add-Type -AssemblyName System.Net.Http
    $csrfClient=New-Object Net.Http.HttpClient
    $csrfCookies=New-Object Net.CookieContainer
    try {
        Assert-Refused { Set-Neo4jSeedCsrfHeader $csrfClient $csrfCookies 'http://127.0.0.1:18190' } 'graph-seed-csrf-required'
        $csrfCookies.Add([Uri]'http://127.0.0.1:18190/',(New-Object Net.Cookie('XSRF-TOKEN','synthetic%2Dcsrf','/')))
        Set-Neo4jSeedCsrfHeader $csrfClient $csrfCookies 'http://127.0.0.1:18190'
        Assert-Local ((@($csrfClient.DefaultRequestHeaders.GetValues('X-XSRF-TOKEN')) -join '') -eq 'synthetic-csrf') 'cookie value decoded into existing CSRF header'
        $csrfCookies.Add([Uri]'http://127.0.0.1:18190/',(New-Object Net.Cookie('XSRF-TOKEN','synthetic-rotated','/')))
        Set-Neo4jSeedCsrfHeader $csrfClient $csrfCookies 'http://127.0.0.1:18190'
        Assert-Local ((@($csrfClient.DefaultRequestHeaders.GetValues('X-XSRF-TOKEN')) -join '') -eq 'synthetic-rotated') 'rotated CSRF replaces prior header'
        Assert-Local (-not $csrfClient.DefaultRequestHeaders.Contains('X-Admin-Token')) 'CSRF flow grants no administrator token'
    } finally { $csrfClient.Dispose() }
    $before=@{incidents=@(@{provider='openai';model='gpt-6-astra';httpStatus=429;count=1})}
    Assert-Local ((Get-Neo4jSeedNewProviderFailure $before $before) -eq 0) 'old failure not retried or counted new'
    $after=@{incidents=@(@{provider='openai';model='gpt-6-astra';httpStatus=429;count=2})}
    Assert-Local ((Get-Neo4jSeedNewProviderFailure $before $after) -eq 429) 'new extraction rate failure stops batch'
    Assert-Local ((Get-Neo4jSeedNewProviderFailure @{incidents=@()} @{incidents=@(@{provider='openai';model='gpt-6-astra';httpStatus=400;count=1})}) -eq 400) 'invalid API model request cannot hide behind dictionary fallback'
    Assert-Refused { Resolve-Neo4jSeedInput 'fixture.json' $true 1 } 'graph-seed-input-conflict'
    $document=Join-Path $fixture 'source.md'
    [IO.File]::WriteAllText($document,'Microsoft uses Azure. OpenAI uses GPT.')
    $manifest=Join-Path $fixture 'documents.json'
    $entry=@{path=$document;sha256=(Get-FileHash -LiteralPath $document).Hash}
    @{sourceRoot=$fixture;documents=@($entry)} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $manifest
    $files=@(Resolve-Neo4jSeedInput $manifest $false 1)
    Assert-Local ($files.Count -eq 1 -and $files[0].sha256 -eq $entry.sha256) 'real file/hash accepted'
    $multipart=New-Neo4jSeedFileForm $files[0]
    try {
        $wire=$multipart.ReadAsStringAsync().GetAwaiter().GetResult()
        Assert-Local ($wire.Contains('name=file') -and $wire.Contains('filename=source.md')) 'existing upload file contract'
        Assert-Local ($wire.Contains('Microsoft uses Azure.') -and $wire.Contains('neo4j-local-file-')) 'verified file bytes/session supplied'
        Assert-Local (-not $wire.Contains($fixture)) 'local path excluded from upload'
    } finally { $multipart.Dispose() }
    Assert-Refused { Resolve-Neo4jSeedInput $manifest $false 2 } 'graph-seed-document-count-mismatch'
    @{sourceRoot=$fixture;documents=@($entry,$entry)} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $manifest
    Assert-Refused { Resolve-Neo4jSeedInput $manifest $false 2 } 'graph-seed-duplicate-document'
    @{sourceRoot=$fixture;documents=@(@{path=$document;sha256=('0'*64)})} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $manifest
    Assert-Refused { Resolve-Neo4jSeedInput $manifest $false 1 } 'graph-seed-document-hash-mismatch'
    @{sourceRoot=(Join-Path $fixture 'elsewhere');documents=@($entry)} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $manifest
    Assert-Refused { Resolve-Neo4jSeedInput $manifest $false 1 } 'graph-seed-document-outside-root'
    @{sourceRoot=$fixture;documents=@($entry)} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $manifest
    $validated=@(Resolve-Neo4jSeedInput $manifest $false 1)
    [IO.File]::WriteAllText($document,'changed after inventory')
    Assert-Refused { Get-Neo4jSeedFileBytes $validated[0] } 'graph-seed-document-hash-mismatch'
    $ports=@([pscustomobject]@{LocalAddress='127.0.0.1';LocalPort=7474;OwningProcess=12},[pscustomobject]@{LocalAddress='127.0.0.1';LocalPort=7687;OwningProcess=12})
    Assert-Local (Test-Neo4jListenerSet $ports 12) 'owned listener pair'
    Assert-Local (-not (Test-Neo4jListenerSet $ports 13)) 'foreign pid refused'
    $ports[0].LocalAddress='0.0.0.0'
    Assert-Local (-not (Test-Neo4jListenerSet $ports 12)) 'public listener refused'
    $report=@{dryRun=$false;neo4jWriteCount=1;chunkCount=1;relationCount=1;status='indexed';disabledReason='';manifest=@{neo4jStatus='written'}}
    Assert-Local (Test-Neo4jSeedReport $report) 'graph write proven'
    $report.manifest.neo4jStatus='failed'
    Assert-Local (-not (Test-Neo4jSeedReport $report)) 'partial writer failure refused'
    $report.manifest.neo4jStatus='written'; $report.relationCount=0
    Assert-Local (-not (Test-Neo4jSeedReport $report)) 'relationless seed refused'
    $evidence=@{graphDb=@{returnedCount=1;candidates=@(@{sessionHash='unrelated'})}}
    Assert-Local (-not (Test-Neo4jSeedEvidence $evidence @('seed-current') 1)) 'old graph data cannot prove current seed read'
    $evidence.graphDb.candidates=@(@{sessionHash='seed-current'})
    Assert-Local (Test-Neo4jSeedEvidence $evidence @('seed-current') 1) 'current write hash read back'
    Assert-Local (-not (Test-Neo4jSeedEvidence $evidence @('seed-current','seed-other') 2)) 'bounded read count must be met'
    $evidence.graphDb.returnedCount=4
    $evidence.graphDb.candidates=@(@{sessionHash='seed-current';text='must-not-escape'},@{sessionHash='seed-current'},@{sessionHash='unrelated'},@{})
    $read=Get-Neo4jSeedReadSummary $evidence @('seed-current','seed-other') 2
    Assert-Local ($read.returnedCount -eq 4 -and $read.distinctSessionCount -eq 2) 'sample counts retain distinct sessions'
    Assert-Local ($read.currentBatchDistinctMatches -eq 1 -and $read.requiredDistinctMatches -eq 2) 'duplicate chunks do not prove distinct files'
    Assert-Local (-not $read.readGatePassed) 'diagnostics do not weaken failed read gate'
    Assert-Local ($read.callCountScope -eq 'read_evidence_operation') 'zero POST counters describe only read operation after uploads'
    Assert-Local (($read | ConvertTo-Json -Compress) -notmatch 'must-not-escape|seed-current|unrelated') 'read diagnostic omits snippets and identifiers'
    $emptyRead=Get-Neo4jSeedReadSummary @{graphDb=@{returnedCount=0;candidates=@()}} @('seed-current') 1
    Assert-Local ($emptyRead.currentBatchDistinctMatches -eq 0 -and -not $emptyRead.readGatePassed) 'empty evidence remains unverified'
    $matchedRead=Get-Neo4jSeedReadSummary $evidence @('seed-current') 1
    Assert-Local ($matchedRead.readGatePassed) 'matching read gate keeps existing success'
    $expectedSession='neo4j-local-file-'+('a'*12)
    $expectedHasher=[Security.Cryptography.SHA256]::Create()
    try { $expectedHash=[BitConverter]::ToString($expectedHasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($expectedSession))).Replace('-','').ToLowerInvariant().Substring(0,12) }
    finally { $expectedHasher.Dispose() }
    $sessionHashes=@(Get-Neo4jSeedSessionHashes @(@{sha256=('a'*64)}))
    Assert-Local ($sessionHashes.Count -eq 1 -and $sessionHashes[0] -eq $expectedHash) 'real-file read uses Java session SHA12 contract'
    Assert-Refused { Get-Neo4jSeedSessionHashes @(@{sha256='not-a-hash'}) } 'graph-seed-document-hash-mismatch'
    $evidenceProbe=Get-Neo4jSeedReadEvidence 'http://127.0.0.1:18190' @{} @('seed-current') 1 -Fetcher {
        param($Uri,$Headers)
        Assert-Local ($Uri -eq 'http://127.0.0.1:18190/api/admin/graph/learn-evidence?domain=GENERAL&limit=50') 'read-only probe uses existing evidence route'
        return @{graphDb=@{returnedCount=1;candidates=@(@{sessionHash='seed-current'})}}
    }
    Assert-Local ($evidenceProbe.readGatePassed -and $evidenceProbe.ingestionPosts -eq 0 -and $evidenceProbe.generationPosts -eq 0) 'read-only repeat never resubmits stored corpus'
    $f = New-Object PSCredential('neo4j',(ConvertTo-SecureString 'synthetic-test-only' -AsPlainText -Force))
    $f | Export-Clixml (Join-Path $fixture 'credential.xml')
    $loaded = Import-Clixml (Join-Path $fixture 'credential.xml')
    Assert-Local ($loaded.UserName -eq 'neo4j') 'DPAPI credential roundtrip'
    Assert-Local ((Get-Content (Join-Path $fixture 'credential.xml') -Raw) -notmatch 'synthetic-test-only') 'no plaintext credential'
    $pending=@{phase='credential_prepared';credentialFileHash=(Get-FileHash (Join-Path $fixture 'credential.xml')).Hash}
    Assert-Local (Test-Neo4jPendingInit $pending (Join-Path $fixture 'credential.xml')) 'interrupted init uses only prepared credential'
    $pending.phase='change_attempted'
    Assert-Local (-not (Test-Neo4jPendingInit $pending (Join-Path $fixture 'credential.xml'))) 'default init attempted at most once'
    $pending.phase='credential_prepared';$pending.credentialFileHash='unrelated'
    Assert-Local (-not (Test-Neo4jPendingInit $pending (Join-Path $fixture 'credential.xml'))) 'unrelated credential cannot authorize init'
    $profile = Get-Content (Join-Path $PSScriptRoot '../main/resources/application-neo4j-local.yml') -Raw
    Assert-Local ($profile.Contains('GRAPHDB_MANUAL_LEARNING_VECTOR_ENABLED:false')) 'manual vector lane opt-in'
    Assert-Local ($profile.Contains('RETRIEVAL_KG_NEO4J_ENABLED:true')) 'neo4j profile enabled'
    Assert-Local ($profile.Contains('NEO4J_PASSWORD:')) 'credential has no default'
    Assert-Local ($profile -match '(?ms)^spring:\s+neo4j:\s+uri:.*?authentication:\s+username:') 'Boot health driver configured alongside KG driver'
    Assert-Local ($profile -notmatch '(?m)^security:|proto-open|csrf') 'auth settings untouched'
    Assert-Local ((Add-Neo4jProfile 'common') -eq 'common,neo4j-local') 'launcher additional profile retained'
    Assert-Local ((Add-Neo4jProfile 'common,neo4j-local') -eq 'common,neo4j-local') 'additional profile idempotent'
    $archive=Join-Path $fixture 'test.zip'
    [IO.File]::WriteAllText($archive,'verified fixture')
    $expected=(Get-FileHash $archive -Algorithm SHA256).Hash.ToLowerInvariant()
    Assert-Local ((Get-Neo4jVerifiedArchive $archive 'https://dist.neo4j.org/synthetic.zip' $expected) -eq $archive) 'verified archive reused'
    Assert-Refused { Get-Neo4jVerifiedArchive $archive 'https://dist.neo4j.org/synthetic.zip' ('0'*64) } 'neo4j-checksum-mismatch'
    Remove-Item -LiteralPath $archive
    function Invoke-WebRequest { param([switch]$UseBasicParsing,$Uri,$OutFile);[IO.File]::WriteAllText($OutFile,'interrupted');throw 'synthetic-download-interrupted' }
    try {
        Assert-Refused { Get-Neo4jVerifiedArchive $archive 'https://dist.neo4j.org/synthetic.zip' $expected } 'synthetic-download-interrupted'
        Assert-Local (-not (Test-Path -LiteralPath $archive)) 'interrupted download not published'
        Assert-Local (@(Get-ChildItem -LiteralPath $fixture -Filter '*.partial-*').Count -eq 0) 'partial download removed'
    } finally { Remove-Item Function:Invoke-WebRequest }
    $errors = $null; $tokens = $null
    [void][Management.Automation.Language.Parser]::ParseFile($helper,[ref]$tokens,[ref]$errors)
    Assert-Local ($errors.Count -eq 0) 'PowerShell parser'
    Assert-Local ((Get-Content $helper -Raw) -notmatch '(?i)\$home\b') 'automatic HOME variable not overwritten'
} finally {
    $safe = [IO.Path]::GetFullPath($fixture)
    if (-not $safe.StartsWith([IO.Path]::GetFullPath([IO.Path]::GetTempPath()),[StringComparison]::OrdinalIgnoreCase)) { throw 'fixture-path-invalid' }
    Remove-Item -LiteralPath $safe -Recurse -Force
}
Write-Output ('PASS: {0} Neo4j lifecycle contract checks' -f $script:checks)
