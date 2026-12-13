param(
    [Parameter(Mandatory=$true)][string]$Source,
    [Parameter(Mandatory=$true)][string]$Output,
    [Parameter(Mandatory=$true)][string]$GradleBat,
    [string]$Selectors,
    [string]$ClasspathInit,
    [string]$FixtureHashes,
    [switch]$PreflightOnly
)
$ErrorActionPreference = 'Stop'
if (-not $Selectors) { $Selectors = Join-Path $PSScriptRoot 'selectors-45.txt' }
if (-not $ClasspathInit) { $ClasspathInit = Join-Path $PSScriptRoot 'classpath.init.gradle' }
if (-not $FixtureHashes) { $FixtureHashes = Join-Path $PSScriptRoot 'test-fixtures.json' }
$src = (Resolve-Path -LiteralPath $Source).Path
$gradle = (Resolve-Path -LiteralPath $GradleBat).Path
$init = (Resolve-Path -LiteralPath $ClasspathInit).Path
$fixtures = Get-Content -LiteralPath $FixtureHashes -Raw | ConvertFrom-Json
foreach ($row in $fixtures.PSObject.Properties) {
    if ((Get-FileHash -LiteralPath (Join-Path $src $row.Name) -Algorithm SHA256).Hash.ToLowerInvariant() -ne $row.Value) {
        throw "fixture_hash_mismatch $($row.Name)"
    }
}
$names = @(Get-Content -LiteralPath $Selectors | Where-Object { $_ -ne '' })
if ($names.Count -ne 45 -or @($names | Sort-Object -Unique).Count -ne 45 -or
    @($names | Where-Object { $_ -notmatch '^[a-zA-Z0-9_.]+$' }).Count -ne 0) {
    throw 'requires_45_exact_suite_names'
}
$out = [System.IO.Path]::GetFullPath($Output)
if (Test-Path -LiteralPath $out) { throw 'output_already_exists' }
if ($PreflightOnly) {
    [ordered]@{status='ready';source=$src;selectorCount=$names.Count;fixtureCount=@($fixtures.PSObject.Properties).Count} | ConvertTo-Json -Compress
    exit 0
}
New-Item -ItemType Directory -Path $out | Out-Null
$build = Join-Path $out 'build'
$cache = Join-Path $out 'project-cache'
$log = Join-Path $out 'gradle.log'
$hostName = 'f-portable'
$argsList = @('--offline','--no-daemon','--no-build-cache','--console=plain','--max-workers=2',
    '--project-cache-dir',$cache,'--init-script',$init,'-Pawx.splitBuildOutputs=true',
    "-Pawx.buildHostId=$hostName","-Pawx.buildRootDir=$build",':test')
foreach ($name in $names) { $argsList += @('--tests',$name) }
$argsList += @(':astraEClasspath',':checkLangchain4jVersionPurity',':bootJar')
$env:GIT_OPTIONAL_LOCKS = '0'
$env:GIT_CEILING_DIRECTORIES = Split-Path -Parent $src
Push-Location -LiteralPath $src
try {
    $ErrorActionPreference = 'Continue'
    & $gradle @argsList *> $log
    $rc = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    Set-Content -LiteralPath (Join-Path $out 'gradle.exit') -Value $rc -Encoding ascii
    if ($rc -ne 0) { exit $rc }
    $tests = Join-Path $build "$hostName/root/test-results/test"
    $rows = @(Get-ChildItem -LiteralPath $tests -Filter 'TEST-*.xml' | ForEach-Object {
        $document = New-Object System.Xml.XmlDocument
        $document.Load($_.FullName)
        $document.testsuite
    })
    if ($rows.Count -ne 45 -or (Compare-Object ($names | Sort-Object) ($rows.name | Sort-Object))) { throw 'unexpected_junit_suite_names' }
    $counts = [ordered]@{}
    foreach ($field in @('tests','failures','errors','skipped')) {
        $counts[$field] = ($rows | ForEach-Object { [int]$_.$field } | Measure-Object -Sum).Sum
    }
    $counts | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $out 'counts.json') -Encoding ascii
    if ($counts.tests -ne 748 -or ($counts.failures + $counts.errors + $counts.skipped) -ne 0) { throw 'unexpected_junit_counts' }
    $counts | ConvertTo-Json -Compress
} finally {
    Pop-Location
}
