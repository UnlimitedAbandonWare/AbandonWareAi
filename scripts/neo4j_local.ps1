param(
    [ValidateSet('install','init','start','stop','status','env','seed','evidence')][string]$Action = 'status',
    [string]$InstallRoot = 'C:\AbandonWare\neo4j',
    [string]$Version = '5.26.32',
    [ValidateRange(1,200)][int]$DocumentCount = 200,
    [string]$DocumentManifest,
    [switch]$Synthetic,
    [string]$BaseUri='http://127.0.0.1:18180',
    [switch]$GenerateCredential,
    [Security.SecureString]$AdminToken
)
$ErrorActionPreference = 'Stop'

function Get-Neo4jHome([string]$Base, [string]$Release) {
    if ($Release -notmatch '^5\.26\.[0-9]+$') { throw 'neo4j-version-invalid' }
    $resolved = [IO.Path]::GetFullPath($Base)
    if ($resolved -match '["&|<>%^!;`]' -or $resolved -match "'") { throw 'neo4j-path-invalid' }
    $item = $resolved
    while ($item) {
        if (Test-Path -LiteralPath $item) {
            if ((Get-Item -LiteralPath $item -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'neo4j-reparse-path' }
        }
        $item = Split-Path -Parent $item
    }
    return Join-Path $resolved ('neo4j-community-' + $Release)
}

function Set-Neo4jLoopbackConfig([string]$Text) {
    $settings = [ordered]@{
        'server.default_listen_address'='127.0.0.1'; 'server.default_advertised_address'='127.0.0.1'
        'server.bolt.enabled'='true'; 'server.bolt.listen_address'='127.0.0.1:7687'
        'server.bolt.advertised_address'='127.0.0.1:7687'
        'server.http.enabled'='true'; 'server.http.listen_address'='127.0.0.1:7474'
        'server.http.advertised_address'='127.0.0.1:7474'; 'server.https.enabled'='false'
        'server.memory.heap.initial_size'='1g'; 'server.memory.heap.max_size'='2g'
        'server.memory.pagecache.size'='1g'
    }
    foreach ($key in $settings.Keys) {
        $Text = [regex]::Replace($Text, '(?m)^\s*' + [regex]::Escape($key) + '\s*=.*\r?\n?', '')
    }
    $lines = @($settings.Keys | ForEach-Object { $_ + '=' + $settings[$_] })
    return $Text.TrimEnd() + "`r`n" + ($lines -join "`r`n") + "`r`n"
}

function Get-Neo4jSeedDocument([int]$Index) {
    if ($Index -lt 1 -or $Index -gt 200) { throw 'seed-index-invalid' }
    # Public synthetic text only; entity names reuse the existing extractor/knowledge base.
    return @{ sessionId=('neo4j-local-seed-{0:000}' -f $Index); domain='GENERAL'; dryRun=$false
        text=('Neo4j local graph sample {0:000}. OpenAI uses GPT. Microsoft uses Azure. Google uses Gemini. GraphRAG uses Neo4j. Spring uses Java.' -f $Index) }
}

function Get-Neo4jSeedBaseUri([string]$Value) {
    $uri=$null
    if (-not [Uri]::TryCreate($Value,[UriKind]::Absolute,[ref]$uri) -or $uri.Scheme -ne 'http' -or
        $uri.Host -ne '127.0.0.1' -or $uri.UserInfo -or $uri.Query -or $uri.Fragment -or $uri.AbsolutePath -ne '/') { throw 'graph-seed-loopback-required' }
    return $uri.GetLeftPart([UriPartial]::Authority)
}

function Get-Neo4jSeedNewProviderFailure($Before, $After) {
    foreach ($incident in $After.incidents) {
        $status=[int]$incident.httpStatus
        if ($status -lt 400) { continue }
        $old=@($Before.incidents | Where-Object { $_.provider -eq $incident.provider -and $_.model -eq $incident.model -and $_.httpStatus -eq $status })
        $oldCount=0
        foreach ($row in $old) { $oldCount += [int]([pscustomobject]$row).count }
        if ([int]([pscustomobject]$incident).count -gt $oldCount) { return $status }
    }
    return 0
}

function Resolve-Neo4jSeedInput([string]$Manifest, [bool]$UseSynthetic, [int]$Count) {
    if ($UseSynthetic -and $Manifest) { throw 'graph-seed-input-conflict' }
    if ($UseSynthetic) { return }
    if (-not $Manifest) { throw 'graph-seed-real-file-manifest-required' }
    $inventory=Get-Content -LiteralPath $Manifest -Raw | ConvertFrom-Json
    if (@($inventory.documents).Count -ne $Count) { throw 'graph-seed-document-count-mismatch' }
    if ($inventory.sourceRoot -notmatch '^[A-Za-z]:[\\/]') { throw 'graph-seed-source-root-invalid' }
    $root=[IO.Path]::GetFullPath($inventory.sourceRoot).TrimEnd('\','/')+'\'
    $seen=@{}
    $validated=@()
    foreach ($item in $inventory.documents) {
        if ($item.path -notmatch '^[A-Za-z]:[\\/]') { throw 'graph-seed-document-path-invalid' }
        $path=[IO.Path]::GetFullPath($item.path)
        if (-not $path.StartsWith($root,[StringComparison]::OrdinalIgnoreCase)) { throw 'graph-seed-document-outside-root' }
        if ($path -match '(?i)(^|[\\/])(\.secrets|\.env[^\\/]*)([\\/]|$)') { throw 'graph-seed-document-type-refused' }
        $extension=[IO.Path]::GetExtension($path).ToLowerInvariant()
        $types=@{'.txt'='text/plain';'.md'='text/markdown';'.pdf'='application/pdf';'.docx'='application/vnd.openxmlformats-officedocument.wordprocessingml.document'}
        if (-not $types.ContainsKey($extension)) { throw 'graph-seed-document-type-refused' }
        $ancestor=$path
        while ($ancestor) {
            if (Test-Path -LiteralPath $ancestor) {
                if ((Get-Item -LiteralPath $ancestor -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'graph-seed-reparse-path' }
            }
            $ancestor=Split-Path -Parent $ancestor
        }
        $file=Get-Item -LiteralPath $path
        if ($file.PSIsContainer -or $file.Length -lt 1 -or $file.Length -gt 8MB) { throw 'graph-seed-document-size-refused' }
        if ($item.sha256 -notmatch '^[0-9a-fA-F]{64}$' -or (Get-FileHash -LiteralPath $path).Hash -ne $item.sha256) { throw 'graph-seed-document-hash-mismatch' }
        $hash=$item.sha256.ToLowerInvariant()
        if ($seen.ContainsKey($hash)) { throw 'graph-seed-duplicate-document' }
        $seen[$hash]=$true
        $validated += [pscustomobject]@{path=$path;sha256=$hash;length=$file.Length;mimeType=$types[$extension];extension=$extension}
    }
    return $validated
}

function Get-Neo4jSeedFileBytes($Document) {
    $bytes=[IO.File]::ReadAllBytes($Document.path)
    if ($bytes.Length -ne $Document.length -or $bytes.Length -gt 8MB) { throw 'graph-seed-document-hash-mismatch' }
    $hasher=[Security.Cryptography.SHA256]::Create()
    try { $hash=[BitConverter]::ToString($hasher.ComputeHash($bytes)).Replace('-','').ToLowerInvariant() }
    finally { $hasher.Dispose() }
    if ($hash -ne $Document.sha256) { throw 'graph-seed-document-hash-mismatch' }
    return ,$bytes
}

function New-Neo4jSeedFileForm($Document) {
    $bytes=Get-Neo4jSeedFileBytes $Document
    Add-Type -AssemblyName System.Net.Http
    $form=New-Object Net.Http.MultipartFormDataContent
    try {
        $part=New-Object Net.Http.ByteArrayContent -ArgumentList (,$bytes)
        $part.Headers.ContentType=New-Object Net.Http.Headers.MediaTypeHeaderValue($Document.mimeType)
        # Do not send local paths or sensitive original filenames.
        $form.Add($part,'file',('source'+$Document.extension))
        $form.Add((New-Object Net.Http.StringContent('neo4j-local-file-'+$Document.sha256.Substring(0,12))),'sessionId')
        $form.Add((New-Object Net.Http.StringContent('GENERAL')),'domain')
        $form.Add((New-Object Net.Http.StringContent('false')),'dryRun')
        return ,$form
    } catch { $form.Dispose(); throw }
}

function Set-Neo4jSeedCsrfHeader($Client, $Cookies, [string]$Endpoint) {
    $Endpoint=Get-Neo4jSeedBaseUri $Endpoint
    $csrfEntry=$Cookies.GetCookies([Uri]($Endpoint+'/'))['XSRF-TOKEN']
    if (-not $csrfEntry -or -not $csrfEntry.Value) { throw 'graph-seed-csrf-required' }
    $value=[Uri]::UnescapeDataString($csrfEntry.Value)
    if ($value -match '[\r\n]' -or -not $value) { throw 'graph-seed-csrf-required' }
    [void]$Client.DefaultRequestHeaders.Remove('X-XSRF-TOKEN')
    if (-not $Client.DefaultRequestHeaders.TryAddWithoutValidation('X-XSRF-TOKEN',$value)) { throw 'graph-seed-csrf-required' }
}

function New-Neo4jSeedClient([string]$Endpoint, $Headers) {
    $Endpoint=Get-Neo4jSeedBaseUri $Endpoint
    Add-Type -AssemblyName System.Net.Http
    $handler=New-Object Net.Http.HttpClientHandler
    $handler.AllowAutoRedirect=$false
    $handler.UseProxy=$false
    $handler.CookieContainer=New-Object Net.CookieContainer
    $client=New-Object Net.Http.HttpClient -ArgumentList $handler
    $response=$null
    try {
        $client.Timeout=[TimeSpan]::FromSeconds(90)
        foreach ($key in $Headers.Keys) { [void]$client.DefaultRequestHeaders.TryAddWithoutValidation($key,$Headers[$key]) }
        # Existing view materializes the deferred Spring CSRF cookie. Never persist it.
        $response=$client.GetAsync($Endpoint+'/chat-ui').GetAwaiter().GetResult()
        if ([int]$response.StatusCode -in @(401,403)) { throw 'graph-seed-auth-required' }
        if ([int]$response.StatusCode -eq 429) { throw 'graph-seed-rate-limited' }
        if (-not $response.IsSuccessStatusCode) { throw 'graph-seed-http-failed' }
        Set-Neo4jSeedCsrfHeader $client $handler.CookieContainer $Endpoint
        return [pscustomobject]@{client=$client;cookies=$handler.CookieContainer;endpoint=$Endpoint}
    } catch { $client.Dispose(); throw }
    finally { if ($response) { $response.Dispose() } }
}

function Invoke-Neo4jSeedPost($Session, $Content, [string]$Path) {
    if ($Path -notin @('/api/admin/graph/learn-file','/api/admin/graph/learn-text')) { throw 'graph-seed-route-invalid' }
    $response=$null
    try {
        Set-Neo4jSeedCsrfHeader $Session.client $Session.cookies $Session.endpoint
        $response=$Session.client.PostAsync(($Session.endpoint+$Path),$Content).GetAwaiter().GetResult()
        if ([int]$response.StatusCode -in @(401,403)) { throw 'graph-seed-auth-required' }
        if ([int]$response.StatusCode -eq 429) { throw 'graph-seed-rate-limited' }
        if (-not $response.IsSuccessStatusCode) { throw 'graph-seed-http-failed' }
        return ($response.Content.ReadAsStringAsync().GetAwaiter().GetResult() | ConvertFrom-Json)
    } finally {
        if ($response) { $response.Dispose() }
    }
}

function Add-Neo4jProfile([string]$Profiles) {
    $items=@($Profiles -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if ($items -notcontains 'neo4j-local') { $items += 'neo4j-local' }
    return $items -join ','
}

function Test-Neo4jPendingInit($State, [string]$CredentialFile) {
    return $State -and $State.phase -eq 'credential_prepared' -and
        $State.credentialFileHash -eq (Get-FileHash -LiteralPath $CredentialFile -Algorithm SHA256).Hash
}

function Get-Neo4jVerifiedArchive([string]$Archive, [string]$Download, [string]$Expected) {
    if (-not (Test-Path -LiteralPath $Archive)) {
        $partial=$Archive+'.partial-'+[guid]::NewGuid().ToString('N')
        try {
            Invoke-WebRequest -UseBasicParsing -Uri $Download -OutFile $partial
            if ((Get-FileHash -LiteralPath $partial -Algorithm SHA256).Hash -ne $Expected) { throw 'neo4j-checksum-mismatch' }
            Move-Item -LiteralPath $partial -Destination $Archive
        } finally {
            $parent=[IO.Path]::GetFullPath((Split-Path -Parent $Archive)).TrimEnd('\')+'\'
            if (-not [IO.Path]::GetFullPath($partial).StartsWith($parent,[StringComparison]::OrdinalIgnoreCase)) { throw 'neo4j-partial-path-invalid' }
            if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial }
        }
    }
    if ((Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash -ne $Expected) { throw 'neo4j-checksum-mismatch' }
    return $Archive
}

function Get-Neo4jListeners {
    return @(Get-NetTCPConnection -State Listen -LocalPort 7687,7474 -ErrorAction SilentlyContinue)
}

function Test-Neo4jListenerSet($Ports,[int]$OwnerId) {
    return $Ports.Count -eq 2 -and @($Ports | Where-Object {
        $_.LocalAddress -ne '127.0.0.1' -or $_.OwningProcess -ne $OwnerId
    }).Count -eq 0 -and @($Ports | Select-Object -ExpandProperty LocalPort -Unique).Count -eq 2
}

function Test-Neo4jSeedReport($Report) {
    return -not $Report.dryRun -and $Report.neo4jWriteCount -ge 1 -and
        $Report.neo4jWriteCount -ge $Report.chunkCount -and $Report.relationCount -ge 1 -and
        $Report.manifest.neo4jStatus -eq 'written' -and
        $Report.status -in @('indexed','partial_indexed') -and
        $Report.disabledReason -in @('', 'vector_disabled', 'vector_not_queued')
}

function Test-Neo4jSeedEvidence($Report, [string[]]$AcceptedHashes, [int]$RequiredCount) {
    $matched=@($Report.graphDb.candidates | Where-Object { $_.sessionHash -and $_.sessionHash -in $AcceptedHashes } |
        ForEach-Object { $_.sessionHash } | Select-Object -Unique)
    return $Report.graphDb.returnedCount -ge $RequiredCount -and $matched.Count -ge $RequiredCount
}

function Get-Neo4jSeedReadSummary($Report, [string[]]$AcceptedHashes, [int]$RequiredCount) {
    $sessions=@($Report.graphDb.candidates | Where-Object { $_.sessionHash } |
        ForEach-Object { $_.sessionHash } | Select-Object -Unique)
    $matched=@($sessions | Where-Object { $_ -in $AcceptedHashes })
    return [ordered]@{event='seed_read_evidence';verificationScope='bounded_window';callCountScope='read_evidence_operation';
        returnedCount=[int]$Report.graphDb.returnedCount;distinctSessionCount=$sessions.Count;
        currentBatchDistinctMatches=$matched.Count;requiredDistinctMatches=$RequiredCount;
        readGatePassed=[bool](Test-Neo4jSeedEvidence $Report $AcceptedHashes $RequiredCount);
        ingestionPosts=0;generationPosts=0}
}

function Get-Neo4jSeedSessionHashes($Documents) {
    $hasher=[Security.Cryptography.SHA256]::Create()
    try {
        foreach ($document in $Documents) {
            if ($document.sha256 -notmatch '^[0-9a-fA-F]{64}$') { throw 'graph-seed-document-hash-mismatch' }
            # Match New-Neo4jSeedFileForm and LearnReport.sessionHash(); no raw IDs leave the process.
            $id='neo4j-local-file-'+$document.sha256.ToLowerInvariant().Substring(0,12)
            [BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($id))).Replace('-','').ToLowerInvariant().Substring(0,12)
        }
    } finally { $hasher.Dispose() }
}

function Get-Neo4jSeedReadEvidence([string]$Endpoint, $Headers, [string[]]$AcceptedHashes,
        [int]$RequiredCount, [scriptblock]$Fetcher = { param($Uri,$Headers) Invoke-RestMethod -Uri $Uri -Headers $Headers -TimeoutSec 10 }) {
    $base=Get-Neo4jSeedBaseUri $Endpoint
    $evidence=& $Fetcher ($base+'/api/admin/graph/learn-evidence?domain=GENERAL&limit=50') $Headers
    return Get-Neo4jSeedReadSummary $evidence $AcceptedHashes $RequiredCount
}

function Get-Neo4jOwnedProcess([string]$Neo4jPath, $State) {
    if (-not $State) { return $null }
    $process = Get-CimInstance Win32_Process -Filter ('ProcessId=' + [int]$State.pid) -ErrorAction SilentlyContinue
    if (-not $process) { return $null }
    if (-not $process.CommandLine.Contains($Neo4jPath) -or $process.CommandLine -notmatch 'CommunityEntryPoint' -or
        $process.CreationDate.ToUniversalTime().Ticks -ne ([DateTime]$State.startedAtUtc).ToUniversalTime().Ticks) { throw 'neo4j-owner-mismatch' }
    return $process
}

function Start-Neo4jOwned([string]$Neo4jPath) {
    $statePath = Join-Path $Neo4jPath 'local-runtime.json'
    if (Test-Path -LiteralPath $statePath) {
        $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
        if (Get-Neo4jOwnedProcess $Neo4jPath $state) {
            if (-not (Test-Neo4jListenerSet (Get-Neo4jListeners) $state.pid)) { throw 'neo4j-owned-process-not-ready' }
            return
        }
    }
    if ((Get-Neo4jListeners).Count -gt 0) { throw 'neo4j-port-owned-elsewhere' }
    $batch = Join-Path $Neo4jPath 'bin\neo4j.bat'
    $args = '/d /s /c ""' + $batch + '" console"'
    $launcher = Start-Process -FilePath $env:ComSpec -ArgumentList $args -WorkingDirectory $Neo4jPath -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $Neo4jPath 'logs\local-console.out.log') -RedirectStandardError (Join-Path $Neo4jPath 'logs\local-console.err.log')
    $deadline = (Get-Date).AddSeconds(90)
    do {
        $candidate = @(Get-CimInstance Win32_Process -Filter "Name='java.exe'" | Where-Object {
            $_.CommandLine -and $_.CommandLine.Contains($Neo4jPath) -and $_.CommandLine -match 'CommunityEntryPoint'
        })
        if ($candidate.Count -eq 1) {
            $state = @{pid=$candidate[0].ProcessId;startedAtUtc=$candidate[0].CreationDate.ToUniversalTime().ToString('o');launcherPid=$launcher.Id}
            $state | ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding UTF8
            $ports = Get-Neo4jListeners
            if (@($ports | Where-Object { $_.LocalAddress -ne '127.0.0.1' -or $_.OwningProcess -ne $state.pid }).Count) {
                throw 'neo4j-listener-owner-invalid'
            }
            if (Test-Neo4jListenerSet $ports $state.pid) { return }
        }
        if ($launcher.HasExited) { throw 'neo4j-console-exited' }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    throw 'neo4j-start-timeout'
}

function Stop-Neo4jOwned([string]$Neo4jPath) {
    $statePath = Join-Path $Neo4jPath 'local-runtime.json'
    if (-not (Test-Path -LiteralPath $statePath)) {
        if ((Get-Neo4jListeners).Count) { throw 'neo4j-owner-evidence-needed' }
        return
    }
    $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
    $owned = Get-Neo4jOwnedProcess $Neo4jPath $state
    if ($owned) {
        # Neo4j's Windows console mode supports Ctrl+C; deliver it in a separate
        # helper attached only to the already-verified owned console, then wait.
        $stopScript = @'
Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public class Neo4jConsoleSignal {
 [DllImport("kernel32.dll")] public static extern bool FreeConsole();
 [DllImport("kernel32.dll")] public static extern bool AttachConsole(uint id);
 [DllImport("kernel32.dll")] public static extern bool SetConsoleCtrlHandler(IntPtr handler,bool add);
 [DllImport("kernel32.dll")] public static extern bool GenerateConsoleCtrlEvent(uint type,uint group);
}'
[void][Neo4jConsoleSignal]::FreeConsole()
if (-not [Neo4jConsoleSignal]::AttachConsole(OWNED_PID)) { exit 2 }
[void][Neo4jConsoleSignal]::SetConsoleCtrlHandler([IntPtr]::Zero,$true)
if (-not [Neo4jConsoleSignal]::GenerateConsoleCtrlEvent(0,0)) { exit 3 }
Start-Sleep -Milliseconds 500
[void][Neo4jConsoleSignal]::FreeConsole()
'@
        $stopScript=$stopScript.Replace('OWNED_PID',[string]$owned.ProcessId)
        $encoded=[Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($stopScript))
        $signal=Start-Process -FilePath 'powershell.exe' -ArgumentList ('-NoProfile -EncodedCommand '+$encoded) -WindowStyle Hidden -PassThru
        if (-not $signal.WaitForExit(10000) -or $signal.ExitCode -ne 0) { throw 'neo4j-graceful-stop-signal-failed' }
        $deadline=(Get-Date).AddSeconds(30)
        while ((Get-Date) -lt $deadline -and (Get-Neo4jOwnedProcess $Neo4jPath $state)) { Start-Sleep -Milliseconds 250 }
        if (Get-Neo4jOwnedProcess $Neo4jPath $state) { throw 'neo4j-graceful-stop-timeout' }
        if (@(Get-Neo4jListeners | Where-Object { $_.OwningProcess -eq $state.pid }).Count) { throw 'neo4j-stop-ports-not-closed' }
    }
    Remove-Item -LiteralPath $statePath
}

function Invoke-Neo4jShell([string]$Neo4jPath,[PSCredential]$Credential,[string]$InputText) {
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $env:ComSpec
    $batch = Join-Path $Neo4jPath 'bin\cypher-shell.bat'
    $mode = '--non-interactive --format plain'
    $info.Arguments = '/d /s /c ""' + $batch + '" -a bolt://127.0.0.1:7687 --history in-memory ' + $mode + '"'
    $info.UseShellExecute=$false; $info.CreateNoWindow=$true
    $info.RedirectStandardInput=$true; $info.RedirectStandardOutput=$true; $info.RedirectStandardError=$true
    $info.EnvironmentVariables['NEO4J_USERNAME']=$Credential.UserName
    $info.EnvironmentVariables['NEO4J_PASSWORD']=$Credential.GetNetworkCredential().Password
    $process = New-Object Diagnostics.Process
    $process.StartInfo=$info
    try {
        [void]$process.Start()
        $stdout=$process.StandardOutput.ReadToEndAsync(); $stderr=$process.StandardError.ReadToEndAsync()
        $process.StandardInput.Write($InputText); $process.StandardInput.Close()
        if (-not $process.WaitForExit(30000)) { $process.Kill(); throw 'neo4j-shell-timeout' }
        $output=$stdout.Result; $discard=$stderr.Result
        if ($process.ExitCode -ne 0) {
            $diagnostic=$output+"`n"+$discard
            $diagnostic=$diagnostic.Replace($Credential.GetNetworkCredential().Password,'[REDACTED]')
            foreach ($line in ($InputText -split '\r?\n')) {
                if ($line.Length -ge 8) { $diagnostic=$diagnostic.Replace($line,'[REDACTED]') }
            }
            # Local CLI diagnostic, with every supplied secret removed first.
            Write-Output ('neo4jShellDiagnostic='+$diagnostic.Trim())
            throw 'neo4j-shell-failed'
        }
        return $output
    } finally { $process.Dispose(); $info.EnvironmentVariables.Remove('NEO4J_PASSWORD') }
}

function Initialize-Neo4jCredential([string]$Neo4jPath,[PSCredential]$Credential) {
    # The vendor Windows password prompt requires a terminal. Use its bundled
    # public Java driver API for one parameterized system command instead.
    $source = @'
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.util.Map;
import org.neo4j.driver.AuthTokens;
import org.neo4j.driver.GraphDatabase;
import org.neo4j.driver.SessionConfig;
class LocalPasswordBootstrap {
  public static void main(String[] args) {
    try {
      var nextValue = new BufferedReader(new InputStreamReader(System.in)).readLine();
      if (nextValue == null || nextValue.length() < 32) throw new IllegalArgumentException();
      try (var driver = GraphDatabase.driver("bolt://127.0.0.1:7687", AuthTokens.basic("neo4j", "neo4j"));
           var session = driver.session(SessionConfig.forDatabase("system"))) {
        session.run("ALTER CURRENT USER SET PASSWORD FROM $old TO $next",
                    Map.of("old", "neo4j", "next", nextValue)).consume();
      }
      System.out.println("credential_initialized=true");
    } catch (Exception failure) {
      System.err.println("credential_init_error=" + failure.getClass().getSimpleName());
      System.exit(1);
    }
  }
}
'@
    $sourcePath=Join-Path $Neo4jPath 'LocalPasswordBootstrap.java'
    [IO.File]::WriteAllText($sourcePath,$source,(New-Object Text.UTF8Encoding($false)))
    $info=New-Object Diagnostics.ProcessStartInfo
    $info.FileName=(Get-Command java.exe).Source
    $info.Arguments='-cp "'+(Join-Path $Neo4jPath 'lib\*')+'" "'+$sourcePath+'"'
    $info.UseShellExecute=$false; $info.CreateNoWindow=$true
    $info.RedirectStandardInput=$true; $info.RedirectStandardOutput=$true; $info.RedirectStandardError=$true
    $process=New-Object Diagnostics.Process; $process.StartInfo=$info
    try {
        [void]$process.Start()
        $stdout=$process.StandardOutput.ReadToEndAsync(); $stderr=$process.StandardError.ReadToEndAsync()
        $process.StandardInput.WriteLine($Credential.GetNetworkCredential().Password); $process.StandardInput.Close()
        if (-not $process.WaitForExit(30000)) { $process.Kill(); throw 'neo4j-credential-init-timeout' }
        $discard=$stdout.Result+$stderr.Result
        if ($process.ExitCode -ne 0) { throw 'neo4j-credential-init-failed' }
    } finally { $process.Dispose(); Remove-Item -LiteralPath $sourcePath }
}

if ($MyInvocation.InvocationName -eq '.') { return }
$homePath = Get-Neo4jHome $InstallRoot $Version
$credentialPath = Join-Path $homePath 'local-credential.xml'
$initStatePath = Join-Path $homePath 'local-init.json'
$receiptPath = Join-Path $homePath 'local-install.json'
try {
    if ($Action -eq 'install') {
        if (Test-Path -LiteralPath $homePath) {
            if (-not (Test-Path -LiteralPath $receiptPath)) { throw 'neo4j-existing-install-unowned' }
            Write-Output 'neo4j-install-present'; return
        }
        # Java emits its successful version report on stderr in Windows PowerShell 5.1.
        $priorPreference = $ErrorActionPreference
        try { $ErrorActionPreference='Continue'; $javaText = (& java -version 2>&1 | Out-String) }
        finally { $ErrorActionPreference=$priorPreference }
        if ($javaText -notmatch 'version "(17|21)\.') { throw 'neo4j-java-incompatible' }
        New-Item -ItemType Directory -Path $InstallRoot -Force | Out-Null
        $archiveName = 'neo4j-community-' + $Version + '-windows.zip'
        $download = 'https://dist.neo4j.org/' + $archiveName
        $expected = ((Invoke-WebRequest -UseBasicParsing ($download + '.sha256')).Content.Trim() -split '\s+')[0].ToLowerInvariant()
        if ($expected -notmatch '^[0-9a-f]{64}$') { throw 'neo4j-checksum-invalid' }
        $archive = Join-Path $InstallRoot $archiveName
        [void](Get-Neo4jVerifiedArchive $archive $download $expected)
        $actual = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actual -ne $expected) { throw 'neo4j-checksum-mismatch' }
        $staging=Join-Path $InstallRoot ('extract-'+[guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $staging | Out-Null
        try {
            Expand-Archive -LiteralPath $archive -DestinationPath $staging
            $stagedHome=Join-Path $staging ('neo4j-community-'+$Version)
            foreach ($required in @('bin\neo4j.bat','bin\cypher-shell.bat','conf\neo4j.conf')) {
                if (-not (Test-Path -LiteralPath (Join-Path $stagedHome $required))) { throw 'neo4j-archive-layout-invalid' }
            }
            $confPath=Join-Path $stagedHome 'conf\neo4j.conf'
            [IO.File]::WriteAllText($confPath,(Set-Neo4jLoopbackConfig (Get-Content -LiteralPath $confPath -Raw)),(New-Object Text.UTF8Encoding($false)))
            @{version=$Version;sha256=$actual;checksumVerified=$true;downloadUrl=$download;checkedAtUtc=(Get-Date).ToUniversalTime().ToString('o')} |
                ConvertTo-Json | Set-Content -LiteralPath (Join-Path $stagedHome 'local-install.json') -Encoding UTF8
            # Both paths are validated children; final home is never overwritten.
            if (Test-Path -LiteralPath $homePath) { throw 'neo4j-install-created-elsewhere' }
            Move-Item -LiteralPath $stagedHome -Destination $homePath
        } finally {
            $safeStaging=[IO.Path]::GetFullPath($staging)
            $basePrefix=[IO.Path]::GetFullPath($InstallRoot).TrimEnd('\')+'\'
            if (-not $safeStaging.StartsWith($basePrefix,[StringComparison]::OrdinalIgnoreCase)) { throw 'neo4j-staging-path-invalid' }
            Remove-Item -LiteralPath $safeStaging -Recurse -Force
        }
        Write-Output 'neo4j-installed checksumVerified=true loopbackOnly=true'; return
    }
    if ($Action -eq 'status' -and -not (Test-Path -LiteralPath $receiptPath)) {
        @{state='not_installed';version=$Version;checksumVerified=$false} | ConvertTo-Json -Compress; return
    }
    if (-not (Test-Path -LiteralPath $receiptPath)) { throw 'neo4j-install-receipt-required' }
    switch ($Action) {
        'init' {
            if (Test-Path -LiteralPath $credentialPath) {
                $credential=Import-Clixml -LiteralPath $credentialPath
            } else {
                if (-not $GenerateCredential) { throw 'neo4j-credential-approval-required' }
                $bytes = New-Object byte[] 32
                $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
                try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
                $secure = ConvertTo-SecureString ([Convert]::ToBase64String($bytes)) -AsPlainText -Force
                $credential = New-Object PSCredential('neo4j',$secure)
                # Encrypt before rotation so an interrupted response cannot lose the new credential.
                $credential | Export-Clixml -LiteralPath $credentialPath
                @{phase='credential_prepared';credentialFileHash=(Get-FileHash -LiteralPath $credentialPath).Hash} |
                    ConvertTo-Json | Set-Content -LiteralPath $initStatePath -Encoding UTF8
            }
            try {
                Start-Neo4jOwned $homePath
                $verified=$false
                try { [void](Invoke-Neo4jShell $homePath $credential "RETURN 1;`n"); $verified=$true } catch {
                    $pending=if (Test-Path -LiteralPath $initStatePath) { Get-Content -LiteralPath $initStatePath -Raw | ConvertFrom-Json } else { $null }
                    if (-not (Test-Neo4jPendingInit $pending $credentialPath)) { throw 'neo4j-initialization-evidence-required' }
                    # Persist before the default-to-prepared transition: never retry it blindly.
                    $pending.phase='change_attempted'
                    $pending | ConvertTo-Json | Set-Content -LiteralPath $initStatePath -Encoding UTF8
                    Initialize-Neo4jCredential $homePath $credential
                }
                [void](Invoke-Neo4jShell $homePath $credential "RETURN 1;`n")
                @{phase='verified';credentialFileHash=(Get-FileHash -LiteralPath $credentialPath).Hash} |
                    ConvertTo-Json | Set-Content -LiteralPath $initStatePath -Encoding UTF8
                Write-Output ('neo4j-initialized credentialStorage=Windows-DPAPI alreadyVerified='+$verified.ToString().ToLowerInvariant())
            } catch { Stop-Neo4jOwned $homePath; throw }
        }
        'start' {
            if (-not (Test-Path -LiteralPath $credentialPath)) { throw 'neo4j-initialization-required' }
            try { Start-Neo4jOwned $homePath } catch { Stop-Neo4jOwned $homePath; throw }
            Write-Output 'neo4j-started loopbackOnly=true'
        }
        'stop' { Stop-Neo4jOwned $homePath; Write-Output 'neo4j-stopped' }
        'env' {
            $credential = Import-Clixml -LiteralPath $credentialPath
            $env:NEO4J_URI='bolt://127.0.0.1:7687'; $env:NEO4J_USER=$credential.UserName
            $env:NEO4J_PASSWORD=$credential.GetNetworkCredential().Password
            $env:RETRIEVAL_KG_NEO4J_ENABLED='true'
            # Existing profile list is retained. Caller runs the normal launcher in this process.
            $profiles = if ($env:SPRING_PROFILES_ACTIVE) { $env:SPRING_PROFILES_ACTIVE } else { 'local,meta-display' }
            $env:SPRING_PROFILES_ACTIVE=Add-Neo4jProfile $profiles
            # The normal MetaDisplay launcher overrides active profiles via CLI.
            # Boot 3.3 include still adds this opt-in profile to that active list.
            $env:SPRING_PROFILES_INCLUDE=Add-Neo4jProfile $env:SPRING_PROFILES_INCLUDE
            Write-Output 'neo4j-env-loaded scope=process credentialPrinted=false'
        }
        'status' {
            $receipt = Get-Content -LiteralPath $receiptPath -Raw | ConvertFrom-Json
            $ports = Get-Neo4jListeners
            $stateFile=Join-Path $homePath 'local-runtime.json'
            $state=if (Test-Path -LiteralPath $stateFile) { Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json } else { $null }
            $owned=Get-Neo4jOwnedProcess $homePath $state
            $ownedReady=$owned -and (Test-Neo4jListenerSet $ports $state.pid)
            $result = @{state= $(if ($ownedReady) {'owned_listening'} elseif ($ports.Count) {'foreign_or_unready_listener'} else {'stopped'}); version=$receipt.version
                checksumVerified=$receipt.checksumVerified; initialized=(Test-Path -LiteralPath $credentialPath)
                listeners=@($ports | Select-Object LocalAddress,LocalPort); graphCounts='not_observed'}
            if ($ownedReady -and $result.initialized) {
                $credential = Import-Clixml -LiteralPath $credentialPath
                $result.graphCounts = (Invoke-Neo4jShell $homePath $credential "MATCH (n) RETURN count(n) AS nodes; MATCH ()-[r]->() RETURN count(r) AS relationships;`n").Trim()
            }
            $result | ConvertTo-Json -Depth 5 -Compress
        }
        'evidence' {
            # Recheck an existing real corpus without resubmitting uploads or extracting entities.
            if ($Synthetic) { throw 'graph-seed-real-file-manifest-required' }
            $documents=@(Resolve-Neo4jSeedInput $DocumentManifest $false $DocumentCount)
            $headers=@{}
            if ($AdminToken) { $headers['X-Admin-Token']=(New-Object PSCredential('admin',$AdminToken)).GetNetworkCredential().Password }
            $hashes=@(Get-Neo4jSeedSessionHashes $documents)
            $read=Get-Neo4jSeedReadEvidence $BaseUri $headers $hashes ([Math]::Min($DocumentCount,10))
            $read | ConvertTo-Json -Compress
            if (-not $read.readGatePassed) { throw 'graph-seed-read-evidence-unrelated' }
        }
        'seed' {
            # Existing application route owns all graph writes; no direct-Cypher alternative.
            $documents=@(Resolve-Neo4jSeedInput $DocumentManifest $Synthetic.IsPresent $DocumentCount)
            $base=Get-Neo4jSeedBaseUri $BaseUri
            $headers=@{}
            if ($AdminToken) { $headers['X-Admin-Token']=(New-Object PSCredential('admin',$AdminToken)).GetNetworkCredential().Password }
            $ready=Invoke-RestMethod ($base+'/api/admin/graph/learn-status') -Headers $headers -TimeoutSec 10
            if (-not $ready.enabled -or -not $ready.manifest.neo4jBackendEnabled -or $ready.manifest.vectorEnabled) { throw 'graph-seed-readiness-required' }
            $failures=Invoke-RestMethod ($base+'/api/diagnostics/debug/api-failures') -Headers $headers -TimeoutSec 10
            $watch=[Diagnostics.Stopwatch]::StartNew(); $written=0; $acceptedHashes=@(); $chunks=0; $relations=0
            $session=New-Neo4jSeedClient $base $headers
            try {
            for ($i=1; $i -le $DocumentCount; $i++) {
                $content=$null
                try {
                if ($Synthetic) {
                    $json=Get-Neo4jSeedDocument $i | ConvertTo-Json -Compress
                    $content=New-Object Net.Http.StringContent($json,[Text.Encoding]::UTF8,'application/json')
                    $response=Invoke-Neo4jSeedPost $session $content '/api/admin/graph/learn-text'
                } else {
                    $content=New-Neo4jSeedFileForm $documents[$i-1]
                    $response=Invoke-Neo4jSeedPost $session $content '/api/admin/graph/learn-file'
                }
                } finally { if ($content) { $content.Dispose() } }
                $currentFailures=Invoke-RestMethod ($base+'/api/diagnostics/debug/api-failures') -Headers $headers -TimeoutSec 10
                $providerStatus=Get-Neo4jSeedNewProviderFailure $failures $currentFailures
                if ($providerStatus -in @(401,403)) { throw 'graph-seed-provider-auth-failed' }
                if ($providerStatus -eq 429) { throw 'graph-seed-provider-rate-limited' }
                if ($providerStatus -ge 400) { throw 'graph-seed-provider-http-failed' }
                if (-not (Test-Neo4jSeedReport $response)) { throw 'graph-seed-write-not-observed' }
                if ($response.sessionHash -notmatch '^[0-9a-f]{12}$') { throw 'graph-seed-session-evidence-missing' }
                $acceptedHashes += $response.sessionHash
                $written++
                $chunks += [int]$response.chunkCount; $relations += [int]$response.relationCount
                @{event='seed_document_written';documents=$written;chunks=$chunks;relations=$relations;elapsedMs=$watch.ElapsedMilliseconds} | ConvertTo-Json -Compress
            }
            } finally { $session.client.Dispose() }
            # Real files can create multiple chunks; inspect the existing route's
            # bounded 50-candidate window to find ten distinct current files.
            $read=Get-Neo4jSeedReadEvidence $base $headers $acceptedHashes ([Math]::Min($DocumentCount,10))
            # Emit only counts before a failed gate; stored writes must not be confused with a missing sample.
            $read | ConvertTo-Json -Compress
            if (-not $read.readGatePassed) { throw 'graph-seed-read-evidence-unrelated' }
            @{documents=$written;chunks=$chunks;relations=$relations;inputKind=$(if ($Synthetic) {'synthetic_text'} else {'authorized_files'});preexistingVectorIndex='not_proven';elapsedMs=$watch.ElapsedMilliseconds;embeddingEnqueued=$false;retries=0;readEvidenceCount=$read.returnedCount;readEvidenceMatchesCurrentBatch=$true} | ConvertTo-Json -Compress
        }
    }
} catch {
    # Never propagate native output, request bodies, headers, or credential-bearing exception details.
    $reason=$_.Exception.Message
    if ($Action -eq 'seed' -and $_.Exception.Response -and [int]$_.Exception.Response.StatusCode -in @(401,403)) { $reason='graph-seed-auth-required' }
    if ($Action -eq 'seed' -and $_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 429) { $reason='graph-seed-rate-limited' }
    if ($reason -notmatch '^[a-z][a-z0-9-]+$') { $reason='neo4j-local-action-failed' }
    Write-Output ('errorType={0} scriptLine={1}' -f $_.Exception.GetType().Name,$_.InvocationInfo.ScriptLineNumber)
    Write-Error ('reasonCode=' + $reason) -ErrorAction Continue
    exit 1
}
