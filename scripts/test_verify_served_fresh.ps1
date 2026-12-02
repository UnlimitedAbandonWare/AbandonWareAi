#requires -Version 5.1
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'verify_served_fresh.ps1')
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem

function Assert($Condition, [string]$Message) { if (-not $Condition) { throw $Message } }
function Test-Case([string]$Name, [scriptblock]$Body) {
    try { & $Body; $script:passed++; Write-Host "PASS $Name" }
    catch { $script:failed++; Write-Host "FAIL $Name :: $_" }
}
function Get-NetTCPConnection { param($State, $LocalPort, $ErrorAction) @{OwningProcess=31415} | ForEach-Object { [pscustomobject]$_ } }
function Get-CimInstance { param($ClassName, $Filter, $ErrorAction) [pscustomobject]@{Name='java.exe'; CommandLine=$script:javaCommand} }
function Get-Process { param($Id, $ErrorAction) [pscustomobject]@{StartTime=$script:jvmStart} }
function Get-FreshWorkingDirectory { param($ProcessId) $script:root }
function Invoke-FreshGet {
    param($Url, $Timeout)
    $uri = [uri]$Url
    Assert ($uri.Port -eq 25140) 'fixture must use the mock origin'
    $isInfo = $uri.AbsolutePath -eq '/actuator/info'
    $body = if ($isInfo) { $script:servedInfo } else { 'asset' }
    $status = if ($isInfo) { $script:servedInfoStatus } else { 200 }
    [pscustomobject]@{status=$status; bytes=[Text.Encoding]::UTF8.GetBytes($body); encoded=$false}
}
function Write-Fixture([string]$Path, [string]$Content) {
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($Path))
    [IO.File]::WriteAllText($Path, $Content)
}
function Assert-RuntimeRefuses([string]$Reason) {
    $failure = ''
    try { $null = Get-FreshRuntime $root 25140 } catch { $failure = $_.Exception.Message }
    Assert ($failure -eq $Reason) "expected $Reason, got '$failure'"
}

$script:passed = 0
$script:failed = 0
$script:servedInfoStatus = 200
$tempParent = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\', '/')
$temp = Join-Path $tempParent ('served-fresh-' + [Guid]::NewGuid().ToString('N'))
$script:root = Join-Path $temp 'repo with spaces'
$classRoot = Join-Path $root 'build/classes/java/main'
$javaSource = Join-Path $root 'main/java/demo/Sample.java'
$jar = Join-Path $root 'build/libs/demo app.jar'
$argFile = Join-Path $root 'run/launch args.txt'
$jvmStart = (Get-Date).AddMinutes(1)
$origin = 'http://127.0.0.1:25140'
try {
    Write-Fixture $javaSource 'package demo; class Sample {}'
    Write-Fixture (Join-Path $classRoot 'demo/Sample.class') 'class fixture'
    Write-Fixture (Join-Path $root 'main/resources/static/assets/display/test.js') 'asset'
    Write-Fixture (Join-Path $root 'build/generated/awx-buildinfo/git.properties') 'awx.build.id=classes-build'
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($jar))
    $zip = [IO.Compression.ZipFile]::Open($jar, [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($pair in @(@('BOOT-INF/classes/demo/Sample.class','class'), @('BOOT-INF/classes/git.properties','awx.build.id=jar-build'))) {
            $writer = [IO.StreamWriter]::new($zip.CreateEntry($pair[0]).Open())
            try { $writer.Write($pair[1]) } finally { $writer.Dispose() }
        }
    } finally { $zip.Dispose() }
    Write-Fixture $argFile "# launcher args`r`n-cp`r`n`"build/classes/java/main`"`r`ndemo.Main`r`n"
    $cpCommand = 'java.exe -cp "' + $classRoot + ';C:\external\dependency.jar" demo.Main'
    $jarCommand = 'java.exe -jar "' + $jar + '"'

    Test-Case 'absolute classes directory uses the listening JVM classpath' {
        $script:javaCommand = $cpCommand
        $r = Get-FreshRuntime $root 25140
        Assert ($r.classRoot -eq [IO.Path]::GetFullPath($classRoot)) 'wrong class root'
    }
    Test-Case 'escaped quotes keep JVM properties separate from launch options' {
        $script:javaCommand = $cpCommand.Insert(9, '"-Dprobe=value \" -jar ignored" ')
        $r = Get-FreshRuntime $root 25140
        Assert ($r.classRoot -eq $classRoot -and -not $r.jarPath) 'quoted property was parsed as a launch option'
    }
    Test-Case 'boot jar resolves and supplies Java freshness evidence' {
        $script:javaCommand = $jarCommand
        $r = Get-FreshRuntime $root 25140
        Assert ($r.jarPath -eq [IO.Path]::GetFullPath($jar)) 'wrong jar path'
        Assert ((Test-FreshJava $root $r).fresh) 'jar classes not accepted'
        [IO.File]::SetLastWriteTimeUtc($jar, $jvmStart.ToUniversalTime().AddMinutes(1))
        try { Assert (-not (Test-FreshJava $root $r).fresh) 'jar replaced after JVM start accepted' }
        finally { [IO.File]::SetLastWriteTimeUtc($jar, [DateTime]::UtcNow) }
    }
    Test-Case 'relative quoted argfile and classpath use the JVM working directory' {
        $script:javaCommand = 'java.exe @"run/launch args.txt"'
        $r = Get-FreshRuntime $root 25140
        Assert ($r.classRoot -eq [IO.Path]::GetFullPath($classRoot)) 'classpath in argfile not resolved'
        $originalIdentity = $r.identity
        Write-Fixture $argFile "-jar`r`n`"build/libs/demo app.jar`"`r`n"
        $r = Get-FreshRuntime $root 25140
        Assert ($r.jarPath -eq [IO.Path]::GetFullPath($jar) -and $r.identity -ne $originalIdentity) 'jar in changed argfile not resolved'
    }
    Test-Case 'launcher operands can be supplied by top-level argfiles' {
        Write-Fixture $argFile '"build/classes/java/main"'
        $script:javaCommand = 'java.exe -cp @"run/launch args.txt" demo.Main'
        Assert ((Get-FreshRuntime $root 25140).classRoot -eq $classRoot) 'classpath operand from argfile not resolved'
        Write-Fixture $argFile '"build/libs/demo app.jar"'
        $script:javaCommand = 'java.exe -jar @"run/launch args.txt"'
        Assert ((Get-FreshRuntime $root 25140).jarPath -eq $jar) 'jar operand from argfile not resolved'
    }
    Test-Case 'application arguments and nested argfile references are not opened' {
        $script:javaCommand = $cpCommand + ' @"missing application.args"'
        Assert ((Get-FreshRuntime $root 25140).classRoot -eq $classRoot) 'application argument was expanded'
        Write-Fixture $argFile '@"missing nested.args"'
        $script:javaCommand = 'java.exe @"run/launch args.txt"'
        Assert-RuntimeRefuses 'runtime-classpath-unavailable'
    }
    Test-Case 'argfiles newer than the listening JVM are refused' {
        [IO.File]::SetLastWriteTimeUtc($argFile, $jvmStart.ToUniversalTime().AddMinutes(1))
        try { Assert-RuntimeRefuses 'runtime-argfile-newer-than-jvm' }
        finally { [IO.File]::SetLastWriteTimeUtc($argFile, [DateTime]::UtcNow) }
    }
    Test-Case 'foreign classpath, jar and argfile are refused' {
        $foreign = Join-Path $temp 'repo with spaces-other'
        $script:javaCommand = 'java.exe -cp "' + (Join-Path $foreign 'build/classes/java/main') + '" demo.Main'
        Assert-RuntimeRefuses 'foreign-runtime-classpath'
        $script:javaCommand = 'java.exe -jar "' + (Join-Path $foreign 'bad.jar') + '"'
        Assert-RuntimeRefuses 'foreign-runtime-jar'
        $script:javaCommand = 'java.exe @"' + (Join-Path $foreign 'bad.args') + '"'
        Assert-RuntimeRefuses 'foreign-runtime-argfile'
        $script:javaCommand = 'java.exe -jar @"' + (Join-Path $foreign 'bad.args') + '"'
        Assert-RuntimeRefuses 'foreign-runtime-argfile'
        Write-Fixture $argFile ('"' + (Join-Path $foreign 'bad.jar').Replace('\', '/') + '"')
        $script:javaCommand = 'java.exe -jar @"run/launch args.txt"'
        Assert-RuntimeRefuses 'foreign-runtime-jar'
    }
    Test-Case 'junction on runtime artifact path is refused' {
        $link = Join-Path $root 'linked-build'
        try {
            $null = New-Item -ItemType Junction -Path $link -Target (Join-Path $root 'build')
            $script:javaCommand = 'java.exe -jar "' + (Join-Path $link 'libs/demo app.jar') + '"'
            Assert-RuntimeRefuses 'reparse-runtime-jar'
            $script:javaCommand = 'java.exe @"linked-build/launch.args"'
            Assert-RuntimeRefuses 'reparse-runtime-argfile'
        } finally { if (Test-Path -LiteralPath $link) { [IO.Directory]::Delete($link) } }
    }
    Test-Case 'build ID matches generated properties and the AWX contributor payload' {
        $script:javaCommand = $cpCommand
        $script:servedInfo = '{"awx":{"buildId":"classes-build"}}'
        $r = Test-ServedFresh $root $origin -CheckBuildInfo
        Assert ($r.verdict -eq 'FRESH' -and $r.buildInfo.ok -and $r.httpGetCount -eq 2) 'matching build id did not pass'
    }
    Test-Case 'jar metadata wins over generated classes metadata' {
        $script:javaCommand = $jarCommand
        $script:servedInfo = '{"awx":{"build":{"id":"jar-build"}}}'
        $r = Test-ServedFresh $root $origin -CheckBuildInfo
        Assert ($r.verdict -eq 'FRESH' -and $r.buildInfo.ok) 'did not match packaged build id'
    }
    Test-Case 'mismatch is stale and opt-out does not request build info' {
        $script:javaCommand = $cpCommand
        $script:servedInfo = '{"awx.build.id":"other-build"}'
        $r = Test-ServedFresh $root $origin -CheckBuildInfo
        Assert ($r.exitCode -eq 3 -and $r.buildInfo.reason -eq 'build-id-mismatch') 'mismatch not rejected'
        $r = Test-ServedFresh $root $origin
        Assert ($r.verdict -eq 'FRESH' -and $r.httpGetCount -eq 1) 'opt-out performed an info GET or blocked'
    }
    Test-Case 'unavailable actuator info leaves independent freshness evidence intact' {
        $script:javaCommand = $cpCommand
        $script:servedInfo = '{}'
        $r = Test-ServedFresh $root $origin -CheckBuildInfo
        Assert ($r.verdict -eq 'FRESH' -and -not $r.buildInfo.ok -and $r.buildInfo.reason -eq 'build-id-unavailable' -and $r.httpGetCount -eq 2) 'missing build id was treated as a mismatch'
        $script:servedInfoStatus = 404
        try {
            $r = Test-ServedFresh $root $origin -CheckBuildInfo
            Assert ($r.verdict -eq 'FRESH' -and $r.buildInfo.reason -eq 'build-info-http-unavailable' -and $r.buildInfo.httpStatus -eq 404 -and $r.httpGetCount -eq 2) 'optional endpoint unavailable evidence was lost'
        } finally { $script:servedInfoStatus = 200 }
    }
    Test-Case 'missing local build ID skips the optional GET' {
        $script:javaCommand = $cpCommand
        $buildInfo = Join-Path $root 'build/generated/awx-buildinfo/git.properties'
        Write-Fixture $buildInfo 'awx.build.id=unknown'
        $r = Test-ServedFresh $root $origin -CheckBuildInfo
        Assert ($r.verdict -eq 'FRESH' -and $r.buildInfo.reason -eq 'build-id-unavailable' -and -not $r.buildInfo.requested -and $r.httpGetCount -eq 1) 'missing local ID unexpectedly requested actuator info'
    }
} finally {
    if ([IO.Directory]::Exists($temp) -and [IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($temp)) -eq $tempParent) {
        [IO.Directory]::Delete($temp, $true)
    }
}
Write-Host "RESULT pass=$script:passed fail=$script:failed"
if ($script:failed -gt 0 -or $script:passed -ne 14) { exit 1 }
exit 0
