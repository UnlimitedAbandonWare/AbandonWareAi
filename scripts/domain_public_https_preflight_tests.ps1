$ErrorActionPreference = "Stop"

$failures = New-Object System.Collections.Generic.List[string]
$scriptPath = Join-Path $PSScriptRoot "domain_public_https_preflight.ps1"

function Assert-True {
    param(
        [string]$Name,
        [bool]$Condition,
        [string]$Detail = ""
    )
    if (-not $Condition) {
        $suffix = if ([string]::IsNullOrWhiteSpace($Detail)) { "" } else { " :: $Detail" }
        $script:failures.Add("$Name$suffix") | Out-Null
    }
}

$scriptSource = Get-Content -Raw -LiteralPath $scriptPath
Assert-True "preflight certificate name check reads SAN extension" `
    ($scriptSource.Contains('"2.5.29.17"')) `
    "subjectAltName OID missing"
Assert-True "preflight certificate name check accepts DNS SAN values" `
    ($scriptSource -match "DNS Name\\s\*=") `
    "DNS SAN parsing missing"

$ErrorActionPreference = 'Stop'
$parseErrors = $null
$tokens = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($scriptPath, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count -ne 0) { throw 'preflight-parse-error' }
$helpers = @($ast.FindAll({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Env-Value' }, $true))
if ($helpers.Count -ne 1) { throw 'expected-one-env-value-helper' }
. ([scriptblock]::Create($helpers[0].Extent.Text))
$names = @('keyStorePassword', 'keyPassword', 'keyStore', 'distinctKeyPassword')
$assignments = @{}
foreach ($name in $names) {
    $found = @($ast.FindAll({ param($node) $node -is [Management.Automation.Language.AssignmentStatementAst] -and $node.Left.Extent.Text -ceq ('$' + $name) }, $true))
    if ($found.Count -ne 1) { throw "expected-one-assignment-$name" }
    $assignments[$name] = $found[0]
}
$syntheticNames = @{}
$readStatements = @()
$expectedNames = @{ keyStorePassword = 'SERVER_SSL_KEY_STORE_PASSWORD'; keyPassword = 'SERVER_SSL_KEY_PASSWORD'; keyStore = 'SERVER_SSL_KEY_STORE' }
foreach ($name in @('keyStorePassword', 'keyPassword', 'keyStore')) {
    $assignment = $assignments[$name]
    $commands = @($assignment.Right.FindAll({ param($node) $node -is [Management.Automation.Language.CommandAst] }, $true))
    if ($commands.Count -ne 1 -or $commands[0].GetCommandName() -cne 'Env-Value') { throw "unexpected-read-command-$name" }
    $literals = @($commands[0].CommandElements | Where-Object { $_ -is [Management.Automation.Language.StringConstantExpressionAst] -and $_.Value -ceq $expectedNames[$name] })
    if ($literals.Count -ne 1) { throw "unexpected-read-name-$name" }
    $syntheticNames[$name] = 'AWX_SYNTHETIC_' + [Guid]::NewGuid().ToString('N')
    $literal = $literals[0]
    $offset = $literal.Extent.StartOffset - $assignment.Extent.StartOffset
    $readStatements += $assignment.Extent.Text.Remove($offset, $literal.Extent.Text.Length).Insert($offset, "'" + $syntheticNames[$name] + "'")
}
$caseBody = [scriptblock]::Create(($readStatements + $assignments['distinctKeyPassword'].Extent.Text) -join "`n")
$cases = @(
    @{ name = 'trim-only-difference'; store = 'fixture # = test'; key = ' fixture # = test '; distinct = $true },
    @{ name = 'identical-padded'; store = ' fixture # = test '; key = ' fixture # = test '; distinct = $false },
    @{ name = 'case-only-difference'; store = 'Fixture'; key = 'fixture'; distinct = $true },
    @{ name = 'absent-key'; store = 'ordinary'; key = $null; distinct = $false },
    @{ name = 'whitespace-only-key'; store = 'ordinary'; key = '   '; distinct = $false }
)
try {
    foreach ($case in $cases) {
        [Environment]::SetEnvironmentVariable($syntheticNames['keyStorePassword'], $case.store, 'Process')
        [Environment]::SetEnvironmentVariable($syntheticNames['keyPassword'], $case.key, 'Process')
        [Environment]::SetEnvironmentVariable($syntheticNames['keyStore'], '  synthetic-path  ', 'Process')
        . $caseBody
        $ok = [string]::Equals($keyStorePassword, $case.store, [StringComparison]::Ordinal) -and
              [string]::Equals($keyPassword, [string]$case.key, [StringComparison]::Ordinal) -and
              $distinctKeyPassword -eq $case.distinct -and $keyStore -ceq 'synthetic-path'
        if (-not $ok) { $failures.Add($case.name) | Out-Null }
    }
} finally {
    foreach ($name in $syntheticNames.Values) { [Environment]::SetEnvironmentVariable($name, $null, 'Process') }
}
foreach ($failure in $failures) { Write-Host "[password-contract][FAIL] $failure" }
Write-Host "[password-contract][SUMMARY] passed=$($cases.Count - $failures.Count) total=$($cases.Count)"

$output = & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath `
    -TlsMode offload `
    -Domain localhost `
    -ConnectHost 127.0.0.1 `
    -HttpPort 0 `
    -HttpsPort 65534 `
    -RequireTrustedCertificate `
    -Json 2>&1 | ForEach-Object { $_.ToString() }

$text = ($output -join "`n")
$trimmed = $text.TrimStart()
Assert-True "preflight -Json starts with JSON object" `
    ($trimmed.StartsWith("{")) `
    "firstLine=$(@($output) | Select-Object -First 1)"
Assert-True "preflight -Json does not emit warning prefix" `
    (-not ($text -match "(?m)^WARNING:")) `
    "output=$text"

try {
    $json = $trimmed | ConvertFrom-Json
    Assert-True "preflight closed 443 classifies public listener" `
        ([string]$json.failureClassification -eq "public-listener-unreachable") `
        "json=$($json | ConvertTo-Json -Compress)"
    $tcp443 = @($json.checks) | Where-Object { $_.name -eq "tcp.65534" } | Select-Object -First 1
    Assert-True "preflight closed 443 marks TCP required for TLS proof" `
        ($null -ne $tcp443 -and [bool]$tcp443.detail.required -eq $true -and [bool]$tcp443.ok -eq $false) `
        "json=$($json | ConvertTo-Json -Compress)"
} catch {
    $failures.Add("preflight -Json parses as JSON :: $($_.Exception.Message)") | Out-Null
}

if ($failures.Count -gt 0) {
    foreach ($failure in $failures) {
        Write-Host "[domain-preflight-test][FAIL] $failure"
    }
    Write-Host "[domain-preflight-test][SUMMARY] failed=$($failures.Count)"
    exit 1
}

Write-Host "[domain-preflight-test][SUMMARY] failed=0"
