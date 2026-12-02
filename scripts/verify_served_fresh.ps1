<#
.SYNOPSIS
Checks local served display bytes and Java timestamp freshness without restarting or building.
.DESCRIPTION
Exit 0 = FRESH; exit 3 = STALE (including unavailable or unstable evidence).
Static proof is SHA-256 of source bytes versus HTTP 200 bytes. Java proof is
mtime-based: source <= class or executable jar <= JVM start. Runtime artifacts
come from the listening JVM. -CheckBuildInfo compares the loopback actuator
build ID with the local build metadata when both are available. A mismatch
is stale; unavailable build information is reported separately.
Backup/temp assets are excluded. Redirects, credentials and retries are disabled.
.EXAMPLE
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/verify_served_fresh.ps1
.EXAMPLE
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/verify_served_fresh.ps1 -JsonPath data/agent-handoff/fresh.json
#>
[CmdletBinding()]
param(
    [string]$ProjectRoot = '',
    [string]$BaseUrl = 'http://127.0.0.1:18180',
    [ValidateRange(1, 30)][int]$TimeoutSeconds = 5,
    [string]$JsonPath = '',
    [switch]$CheckBuildInfo
)

. (Join-Path $PSScriptRoot 'port_reload/PortWait.ps1')

# Hash bytes rather than decoded text so binary assets, BOMs and line endings count.
function Get-FreshHash {
    param([byte[]]$Bytes)
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash($Bytes))).Replace('-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
}

# Refuse reparse traversal and fail closed on unreadable evidence trees.
function Get-FreshFiles {
    param([string]$Directory)
    if ((Get-Item -LiteralPath $Directory -ErrorAction Stop).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'reparse-root' }
    foreach ($item in Get-ChildItem -LiteralPath $Directory -Force -ErrorAction Stop) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'reparse-entry' }
        if ($item.PSIsContainer) { Get-FreshFiles $item.FullName } else { $item }
    }
}

# Detect concurrent edits/additions/deletions during a sampling interval.
function Get-FreshStamp {
    param([object[]]$Files)
    $lines = @($Files | Sort-Object FullName | ForEach-Object { '{0}|{1}|{2}' -f $_.FullName, $_.LastWriteTimeUtc.Ticks, $_.Length })
    return Get-FreshHash ([Text.Encoding]::UTF8.GetBytes(($lines -join "`n")))
}

function Get-FreshWorkingDirectory {
    param([int]$ProcessId)
    try {
        $observed = & python -B -c 'import base64, psutil, sys; print(base64.b64encode(psutil.Process(int(sys.argv[1])).cwd().encode()).decode())' $ProcessId 2>$null
        if ($LASTEXITCODE -eq 0 -and $observed) {
            return [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($observed))
        }
    } catch {}
    throw 'runtime-working-directory-unavailable'
}

function Get-FreshRuntimePath {
    param([string]$Root, [string]$Path, [string]$Kind, [int]$ProcessId)
    if (-not [IO.Path]::IsPathRooted($Path)) {
        $Path = Join-Path (Get-FreshWorkingDirectory -ProcessId $ProcessId) $Path
    }
    if ($Path -notmatch '^[A-Za-z]:[/\\]' -or $Path.Substring(2).Contains(':')) { throw "invalid-runtime-$Kind" }
    $full = [IO.Path]::GetFullPath($Path).TrimEnd('\', '/')
    if (-not $full.StartsWith($Root + '\', [StringComparison]::OrdinalIgnoreCase)) { throw "foreign-runtime-$Kind" }
    $parents = [Collections.Generic.Stack[string]]::new()
    for ($cursor = $full; $cursor; $cursor = [IO.Path]::GetDirectoryName($cursor)) {
        $parents.Push($cursor)
    }
    foreach ($cursor in $parents) {
        # Win32 can silently normalize trailing dots and spaces in a path segment.
        if ([IO.Path]::GetFileName($cursor) -match '[. ]$') { throw "invalid-runtime-$Kind" }
        try { $item = Get-Item -LiteralPath $cursor -Force -ErrorAction Stop } catch { throw "missing-runtime-$Kind" }
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "reparse-runtime-$Kind" }
        if ($cursor -eq $full -and $item.PSIsContainer -ne ($Kind -eq 'classpath')) { throw "invalid-runtime-$Kind" }
    }
    return $full
}

function Get-FreshJavaArgFile {
    param([string]$Path, [DateTime]$Started)
    $file = Get-Item -LiteralPath $Path -ErrorAction Stop
    if ($file.LastWriteTimeUtc -gt $Started) { throw 'runtime-argfile-newer-than-jvm' }
    $content = [IO.File]::ReadAllBytes($Path)
    $source = [Text.Encoding]::UTF8.GetString($content).TrimStart([char]0xFEFF)
    $tokens = @(foreach ($match in [regex]::Matches($source, '#[^\r\n]*|(?:"(?:\\.|[^"\\])*"|''(?:\\.|[^''\\])*''|[^#\s"''])+')) {
        if ($match.Value.StartsWith('#')) { continue }
        [regex]::Replace($match.Value, '"(?:\\.|[^"\\])*"|''(?:\\.|[^''\\])*''', {
            param($quoted)
            [regex]::Replace($quoted.Value.Substring(1, $quoted.Length - 2), '\\(.)', '$1')
        })
    })
    return [pscustomobject]@{ tokens=$tokens; hash=(Get-FreshHash $content) }
}

function Split-FreshWindowsCommandLine {
    param([string]$Command)
    $quoted = $false
    $hasArgument = $false
    $argument = [Text.StringBuilder]::new()
    foreach ($part in [regex]::Matches($Command, '\\*"|[ \t]+|[^ \t"\\]+|\\+')) {
        $value = $part.Value
        if ($value.EndsWith('"')) {
            # Backslashes immediately before a quote escape each other in pairs.
            $slashCount = $value.Length - 1
            [void]$argument.Append([char]'\', [int][Math]::Floor($slashCount / 2))
            if ($slashCount % 2) { [void]$argument.Append('"') }
            else { $quoted = -not $quoted }
            $hasArgument = $true
        } elseif (-not $quoted -and ($value[0] -eq ' ' -or $value[0] -eq [char]9)) {
            if ($hasArgument) {
                $argument.ToString()
                [void]$argument.Clear()
                $hasArgument = $false
            }
        } else {
            [void]$argument.Append($value)
            $hasArgument = $true
        }
    }
    if ($quoted) { throw 'invalid-runtime-command-line' }
    if ($hasArgument) { $argument.ToString() }
}

function Get-FreshJavaLaunch {
    param([string]$Root, [string]$Command, [int]$ProcessId, [DateTime]$Started)
    $tokens = @(Split-FreshWindowsCommandLine $Command | Select-Object -Skip 1)
    $hashes = @()
    $fileTokensRemaining = 0
    $operand = ''
    $classPath = ''
    $jar = ''
    for ($i = 0; $i -lt $tokens.Count; $i++) {
        $token = $tokens[$i]
        if ($fileTokensRemaining -gt 0) {
            $fileTokensRemaining--
        } elseif ($token.StartsWith('@@')) {
            $token = $token.Substring(1)
        } elseif ($token.StartsWith('@') -and $token.Length -gt 1) {
            $file = Get-FreshRuntimePath $Root $token.Substring(1) 'argfile' $ProcessId
            $argFile = Get-FreshJavaArgFile $file $Started
            $prefix = @($tokens | Select-Object -First $i)
            $suffix = @($tokens | Select-Object -Skip ($i + 1))
            $tokens = $prefix + $argFile.tokens + $suffix
            $fileTokensRemaining = $argFile.tokens.Count
            $hashes += $argFile.hash
            $i--
            continue
        }

        if ($operand) {
            if ($operand -eq 'jar') {
                $jar = Get-FreshRuntimePath $Root $token 'jar' $ProcessId
                if ([IO.Path]::GetExtension($jar) -ine '.jar') { throw 'invalid-runtime-jar' }
                break
            }
            if ($operand -eq 'classpath') { $classPath = $token }
            $operand = ''
        } elseif ($token -ceq '-jar') {
            $operand = 'jar'
        } elseif ($token -cin @('-cp', '-classpath', '--class-path')) {
            $operand = 'classpath'
        } elseif ($token -cmatch '^(?:-cp|-classpath|--class-path)=(.+)$') {
            $classPath = $Matches[1]
        } elseif ($token -cin @('-p', '--module-path', '--upgrade-module-path', '--add-modules', '--limit-modules', '--add-exports', '--add-opens', '--add-reads', '--patch-module', '--enable-native-access')) {
            $operand = 'skip'
        } elseif ($token -cin @('-m', '--module', '--disable-@files') -or -not $token.StartsWith('-')) { break }
    }
    if ($jar) {
        $file = Get-Item -LiteralPath $jar -ErrorAction Stop
        return [pscustomobject]@{ classRoot=''; jarPath=$jar; stamp="$($file.Length)|$($file.LastWriteTimeUtc.Ticks)|$($hashes -join '|')" }
    }
    if ($operand -eq 'jar') { throw 'runtime-jar-unavailable' }
    if ($operand -or -not $classPath) { throw 'runtime-classpath-unavailable' }
    $roots = @($classPath.Split(';') | Where-Object { $_.TrimEnd('\', '/') -match '[/\\]classes[/\\]java[/\\]main$' } | ForEach-Object {
        Get-FreshRuntimePath $Root $_ 'classpath' $ProcessId
    } | Select-Object -Unique)
    if ($roots.Count -ne 1) { throw 'runtime-classpath-missing-or-ambiguous' }
    return [pscustomobject]@{ classRoot=$roots[0]; jarPath=''; stamp="$classPath|$($hashes -join '|')" }
}

# Bind process evidence to the local listening PID; never print its command line.
function Get-FreshRuntime {
    param([string]$Root, [int]$Port)
    $owners = @()
    try { $owners = @(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction Stop | Select-Object -ExpandProperty OwningProcess -Unique) } catch { }
    if ($owners.Count -eq 0) {
        $owners = @(& netstat.exe -ano -p tcp | ForEach-Object {
            if ($_ -match ('^\s*TCP\s+\S+:' + $Port + '\s+\S+\s+LISTENING\s+(\d+)\s*$')) { [int]$Matches[1] }
        } | Sort-Object -Unique)
    }
    if ($owners.Count -ne 1) { throw 'listener-missing-or-ambiguous' }
    $processId = [int]$owners[0]
    $process = Get-CimInstance Win32_Process -Filter ("ProcessId=$processId") -ErrorAction Stop
    if ($process.Name -notmatch '^javaw?\.exe$') { throw 'listener-not-jvm' }
    $started = (Get-Process -Id $processId -ErrorAction Stop).StartTime.ToUniversalTime()
    $launch = Get-FreshJavaLaunch $Root $process.CommandLine $processId $started
    $signature = Get-FreshHash ([Text.Encoding]::UTF8.GetBytes("$($launch.classRoot)|$($launch.jarPath)|$($launch.stamp)"))
    return [pscustomobject]@{ pid=$processId; startedUtc=$started; classRoot=$launch.classRoot; jarPath=$launch.jarPath; identity="$processId|$($started.Ticks)|$signature" }
}

# A single bounded unauthenticated GET, with cache bypass and no redirects/proxy.
function Invoke-FreshGet {
    param([string]$Url, [int]$Timeout)
    Add-Type -AssemblyName System.Net.Http
    $handler = [Net.Http.HttpClientHandler]::new()
    $handler.AllowAutoRedirect = $false
    $handler.UseProxy = $false
    $handler.UseCookies = $false
    $handler.UseDefaultCredentials = $false
    $client = [Net.Http.HttpClient]::new($handler)
    $client.Timeout = [TimeSpan]::FromSeconds($Timeout)
    try {
        $client.DefaultRequestHeaders.Add('Cache-Control', 'no-cache, no-store')
        $client.DefaultRequestHeaders.Add('Pragma', 'no-cache')
        $client.DefaultRequestHeaders.Add('Accept-Encoding', 'identity')
        $response = $client.GetAsync($Url).GetAwaiter().GetResult()
        try {
            return [pscustomobject]@{ status = [int]$response.StatusCode; bytes = $response.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult(); encoded = (@($response.Content.Headers.ContentEncoding).Count -gt 0) }
        } finally { $response.Dispose() }
    } finally { $client.Dispose(); $handler.Dispose() }
}

function Get-FreshJar {
    param([string]$Path)
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    return [IO.Compression.ZipFile]::OpenRead($Path)
}

function Read-FreshBuildId {
    param([string]$Text)
    if ($Text -cmatch '(?m)^\s*awx\.build\.id\s*[=:]\s*([^\r\n]+)') { return $Matches[1].Trim() }
    return ''
}

function Get-FreshExpectedBuildId {
    param([string]$Root, $Runtime)
    if ($Runtime.jarPath) {
        $archive = Get-FreshJar $Runtime.jarPath
        try {
            foreach ($name in @('BOOT-INF/classes/META-INF/build-info.properties', 'META-INF/build-info.properties',
                                'BOOT-INF/classes/git.properties', 'git.properties')) {
                $entry = $archive.GetEntry($name)
                if ($null -eq $entry) { continue }
                $reader = [IO.StreamReader]::new($entry.Open(), [Text.Encoding]::UTF8)
                try {
                    $buildId = Read-FreshBuildId $reader.ReadToEnd()
                    if ($buildId) { return $buildId }
                } finally { $reader.Dispose() }
            }
        } finally { $archive.Dispose() }
        return ''
    }
    $buildDir = [IO.Directory]::GetParent($Runtime.classRoot).Parent.Parent.FullName
    $path = Get-FreshRuntimePath $Root (Join-Path $buildDir 'generated/awx-buildinfo/git.properties') 'buildinfo'
    return Read-FreshBuildId ([IO.File]::ReadAllText($path))
}

function Test-FreshBuildInfo {
    param([string]$Root, $Runtime, [string]$Url, [int]$Timeout)
    $evidence = [pscustomobject]@{ok=$false; reason='build-id-unavailable'; requested=$false; httpStatus=$null}
    try {
        $expected = Get-FreshExpectedBuildId $Root $Runtime
        if (-not $expected -or $expected -eq 'unknown') { return $evidence }
        $evidence.requested = $true
        $response = Invoke-FreshGet ($Url + '/actuator/info') $Timeout
        $evidence.httpStatus = $response.status
        if ($response.status -ne 200 -or $response.encoded) {
            $evidence.reason = 'build-info-http-unavailable'
            return $evidence
        }
        $payload = [Text.Encoding]::UTF8.GetString($response.bytes) | ConvertFrom-Json -ErrorAction Stop
        $actual = Get-AwxActuatorBuildId -Info $payload
        if ($actual -and $actual -ne 'unknown') {
            $evidence.ok = $actual -ceq $expected
            $evidence.reason = if ($evidence.ok) { 'build-id-match' } else { 'build-id-mismatch' }
        }
    } catch { if ($evidence.requested) { $evidence.reason = 'build-info-unavailable' } }
    return $evidence
}

function Get-FreshJarClasses {
    param([string]$JarPath)
    $archive = Get-FreshJar $JarPath
    try {
        $entries = @(foreach ($entry in $archive.Entries) {
            if ($entry.FullName.EndsWith('.class', [StringComparison]::Ordinal)) { $entry.FullName }
        })
        $boot = $entries -clike 'BOOT-INF/classes/*'
        if ($boot) {
            $boot | ForEach-Object { $_.Substring('BOOT-INF/classes/'.Length) }
        } else {
            $entries | Where-Object { $_ -cnotlike 'META-INF/*' }
        }
    } finally { $archive.Dispose() }
}

# Compare every Java source with its emitted outer/available companion classes.
function Test-FreshJava {
    param([string]$Root, [object]$Runtime)
    $javaRoot = Join-Path $Root 'main/java'
    $sources = @(Get-FreshFiles $javaRoot | Where-Object Extension -eq '.java')
    if ($sources.Count -eq 0) { throw 'java-sources-empty' }
    $newestSource = $sources | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
    $result = [ordered]@{ sourceCount = $sources.Count; newestSource = $newestSource.FullName.Substring($Root.Length + 1); newestSourceUtc = $newestSource.LastWriteTimeUtc.ToString('o'); newestClassUtc = ''; jvmStartedUtc = ''; classRoot = ''; missingClassCount = 0; staleClassCount = 0; issues = @(); proof = 'MTIME_ONLY; preserved timestamps and deleted companion classes require build provenance'; fresh = $false }
    if ($null -eq $Runtime) { $result.issues += 'runtime-evidence-unavailable'; return [pscustomobject]$result }
    $result.jvmStartedUtc = $Runtime.startedUtc.ToString('o')
    $result.classRoot = $Runtime.classRoot
    $sourceStamp = Get-FreshStamp $sources
    $classIndex = @{}
    $companions = @{}
    if ($Runtime.jarPath) {
        $archiveFile = Get-Item -LiteralPath $Runtime.jarPath -ErrorAction Stop
        $newestClassUtc = $archiveFile.LastWriteTimeUtc
        $result.proof = 'MTIME_ONLY; packaged class presence and executable jar timestamp'
        foreach ($relative in @(Get-FreshJarClasses $Runtime.jarPath)) { $classIndex[$relative] = $newestClassUtc }
    } else {
        $classes = @(Get-FreshFiles $Runtime.classRoot | Where-Object Extension -eq '.class')
        $classStamp = Get-FreshStamp $classes
        $newestClassUtc = ($classes | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1).LastWriteTimeUtc
        foreach ($file in $classes) {
            $relative = $file.FullName.Substring($Runtime.classRoot.Length + 1).Replace('\', '/')
            $classIndex[$relative] = $file.LastWriteTimeUtc
        }
    }
    if ($classIndex.Count -eq 0) { throw 'runtime-classes-empty' }
    foreach ($relative in $classIndex.Keys) {
        $outer = ($relative -replace '\$.*\.class$', '.class')
        if (-not $companions.ContainsKey($outer)) { $companions[$outer] = @() }
        $companions[$outer] += $classIndex[$relative]
    }
    foreach ($source in $sources) {
        $text = [IO.File]::ReadAllText($source.FullName)
        $package = if ($text -match '(?m)^\s*package\s+([\w.]+)\s*;') { $Matches[1].Replace('.', '/') + '/' } else { '' }
        $relative = $package + $source.BaseName + '.class'
        if (-not $classIndex.ContainsKey($relative)) {
            $result.missingClassCount++
            if ($result.issues.Count -lt 20) { $result.issues += "missing-class:$relative" }
            continue
        }
        foreach ($classTime in $companions[$relative]) {
            if ($source.LastWriteTimeUtc -gt $classTime) {
                $result.staleClassCount++
                if ($result.issues.Count -lt 20) { $result.issues += "source-newer-than-class:$relative" }
            }
        }
    }
    $result.newestClassUtc = $newestClassUtc.ToString('o')
    if ($newestSource.LastWriteTimeUtc -gt $Runtime.startedUtc) { $result.issues += 'source-newer-than-jvm' }
    if ($newestClassUtc -gt $Runtime.startedUtc) { $result.issues += 'class-newer-than-jvm' }
    if ($sourceStamp -ne (Get-FreshStamp @(Get-FreshFiles $javaRoot | Where-Object Extension -eq '.java'))) { $result.issues += 'java-sources-changed-during-check' }
    if (-not $Runtime.jarPath -and $classStamp -ne (Get-FreshStamp @(Get-FreshFiles $Runtime.classRoot | Where-Object Extension -eq '.class'))) { $result.issues += 'java-classes-changed-during-check' }
    $result.fresh = ($result.issues.Count -eq 0 -and $result.missingClassCount -eq 0 -and $result.staleClassCount -eq 0)
    return [pscustomobject]$result
}

# Return structured evidence; adapters can be mocked by the offline self-test.
function Test-ServedFresh {
    param([string]$Root, [string]$Url, [int]$Timeout = 5, [switch]$CheckBuildInfo)
    $rootPath = [IO.Path]::GetFullPath($Root).TrimEnd('\', '/')
    $uri = [Uri]$Url
    if (-not $uri.IsAbsoluteUri -or $uri.Scheme -ne 'http' -or $uri.Host -notin @('127.0.0.1', 'localhost', '[::1]', '::1') -or $uri.UserInfo -or $uri.AbsolutePath -ne '/' -or $uri.Query -or $uri.Fragment) { throw 'local-http-origin-required' }
    $report = [ordered]@{ schema = 'awx.served-fresh.v1'; checkedUtc = [DateTime]::UtcNow.ToString('o'); projectRoot = $rootPath; baseUrl = $uri.GetLeftPart([UriPartial]::Authority); verdict = 'STALE'; exitCode = 3; runtime = $null; java = $null; buildInfo = $null; assets = @(); excludedBackupCount = 0; httpGetCount = 0; errors = @() }
    $runtime = $null
    try { $runtime = Get-FreshRuntime $rootPath $uri.Port; $report.runtime = $runtime } catch { $report.errors += 'runtime:' + $_.Exception.Message }
    try { $report.java = Test-FreshJava $rootPath $runtime } catch { $report.errors += 'java-evidence-unavailable' }
    $assetRoot = Join-Path $rootPath 'main/resources/static/assets/display'
    $stopped = $false
    try {
        $allAssets = @(Get-FreshFiles $assetRoot)
        $assets = @($allAssets | Where-Object { $_.Name -notmatch '(?i)(\.bak(?:[-.]|$)|\.tmp$|~$)' } | Sort-Object FullName)
        $report.excludedBackupCount = $allAssets.Count - $assets.Count
        if ($assets.Count -eq 0) { throw 'display-assets-empty' }
        $initialStamp = Get-FreshStamp $assets
        $nonce = [Guid]::NewGuid().ToString('N')
        foreach ($asset in $assets) {
            $relative = $asset.FullName.Substring($assetRoot.Length + 1).Replace('\', '/')
            $row = [ordered]@{ path = $relative; httpStatus = $null; sourceSha256 = ''; servedSha256 = ''; result = 'STALE'; reason = '' }
            $row.sourceSha256 = Get-FreshHash ([IO.File]::ReadAllBytes($asset.FullName))
            if ($stopped) { $row.reason = 'skipped-after-terminal-http-failure' }
            else {
                try {
                    $encoded = (($relative.Split('/') | ForEach-Object { [Uri]::EscapeDataString($_) }) -join '/')
                    $report.httpGetCount++
                    $response = Invoke-FreshGet ($report.baseUrl + '/assets/display/' + $encoded + '?_fresh=' + $nonce) $Timeout
                    $row.httpStatus = $response.status
                    if ($response.status -in @(401, 403, 429)) { $row.reason = 'terminal-http-status'; $stopped = $true }
                    elseif ($response.status -ne 200) { $row.reason = 'http-not-200' }
                    elseif ($response.encoded) { $row.reason = 'unexpected-content-encoding' }
                    else {
                        $row.servedSha256 = Get-FreshHash $response.bytes
                        if ($row.sourceSha256 -eq $row.servedSha256) { $row.result = 'FRESH'; $row.reason = 'sha256-match' }
                        else { $row.reason = 'sha256-mismatch' }
                    }
                } catch { $row.reason = 'http-transport-error'; $stopped = $true }
            }
            if ($row.sourceSha256 -ne (Get-FreshHash ([IO.File]::ReadAllBytes($asset.FullName)))) { $row.result = 'STALE'; $row.reason = 'source-changed-during-get' }
            $report.assets += [pscustomobject]$row
        }
        if ($initialStamp -ne (Get-FreshStamp @(Get-FreshFiles $assetRoot | Where-Object { $_.Name -notmatch '(?i)(\.bak(?:[-.]|$)|\.tmp$|~$)' }))) { $report.errors += 'display-assets-changed-during-check' }
    } catch { $report.errors += 'display-evidence-unavailable' }
    if ($CheckBuildInfo) {
        if ($runtime -and -not $stopped) {
            $report.buildInfo = Test-FreshBuildInfo $rootPath $runtime $report.baseUrl $Timeout
            if ($report.buildInfo.requested) { $report.httpGetCount++ }
            if ($report.buildInfo.reason -eq 'build-id-mismatch') { $report.errors += $report.buildInfo.reason }
        } else { $report.errors += 'build-info-not-checked' }
    }
    if ($null -ne $runtime) {
        try {
            if ((Get-FreshRuntime $rootPath $uri.Port).identity -ne $runtime.identity) { $report.errors += 'runtime-changed-during-check' }
        } catch { $report.errors += 'runtime-recheck-unavailable' }
    }
    if ($report.errors.Count -eq 0 -and $null -ne $report.java -and $report.java.fresh -and $report.assets.Count -gt 0 -and @($report.assets | Where-Object result -ne 'FRESH').Count -eq 0) { $report.verdict = 'FRESH'; $report.exitCode = 0 }
    return [pscustomobject]$report
}

# Dot-sourcing only defines functions, allowing plain offline tests without GETs.
if ($MyInvocation.InvocationName -ne '.') {
    $ErrorActionPreference = 'Stop'
    try {
        if (-not $ProjectRoot) { $ProjectRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path) }
        $result = Test-ServedFresh $ProjectRoot $BaseUrl $TimeoutSeconds -CheckBuildInfo:$CheckBuildInfo
        $result.assets | Select-Object path, httpStatus, @{n='sourceSha12';e={$_.sourceSha256.Substring(0, [Math]::Min(12, $_.sourceSha256.Length))}}, @{n='servedSha12';e={$_.servedSha256.Substring(0, [Math]::Min(12, $_.servedSha256.Length))}}, result, reason | Format-Table -AutoSize | Out-Host
        if ($result.java) {
            @(
                [pscustomobject]@{evidence='newest main/java source';utc=$result.java.newestSourceUtc},
                [pscustomobject]@{evidence='newest runtime class';utc=$result.java.newestClassUtc},
                [pscustomobject]@{evidence='listener JVM start';utc=$result.java.jvmStartedUtc}
            ) | Format-Table -AutoSize | Out-Host
            Write-Output ('Java sources={0}; missing classes={1}; stale classes={2}; fresh={3}' -f $result.java.sourceCount, $result.java.missingClassCount, $result.java.staleClassCount, $result.java.fresh)
            Write-Output ('Newest source: ' + $result.java.newestSource)
        }
        if ($result.buildInfo) { Write-Output ('Build info: ' + $result.buildInfo.reason) }
        if ($result.errors.Count) { Write-Output ('Evidence errors: ' + ($result.errors -join ', ')) }
        if ($result.java) { Write-Output ('Java issues: ' + ($result.java.issues -join ', ')); Write-Output $result.java.proof }
        if ($JsonPath) { [IO.File]::WriteAllText([IO.Path]::GetFullPath($JsonPath), ($result | ConvertTo-Json -Depth 10), [Text.UTF8Encoding]::new($false)) }
        Write-Output ('{0} (exit {1}); HTTP GETs={2}' -f $result.verdict, $result.exitCode, $result.httpGetCount)
        exit $result.exitCode
    } catch { Write-Output ('STALE (exit 3); evidence-unavailable: ' + $_.Exception.GetType().Name); exit 3 }
}
