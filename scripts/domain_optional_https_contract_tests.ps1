[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

$failures = New-Object System.Collections.Generic.List[string]
$script:assertionCount = 0
$shellPath = (Get-Process -Id $PID).Path

function Invoke-TestOperator {
    # Wait on the shell process, not an inherited native pipe held by Caddy.
    $captureId = [Guid]::NewGuid().ToString('N')
    $stdout = Join-Path $testRoot ($captureId + '.out')
    $stderr = Join-Path $testRoot ($captureId + '.err')
    $quotedArgs = @($args | ForEach-Object { '"' + ([string]$_).Replace('"','\"') + '"' })
    try {
        $operator = Start-Process -FilePath $shellPath -ArgumentList $quotedArgs -WindowStyle Hidden -PassThru -RedirectStandardOutput $stdout -RedirectStandardError $stderr
        # PS5.1 must retain the handle before exit to expose ExitCode reliably.
        $null = $operator.Handle
        if (-not $operator.WaitForExit(45000)) {
            Stop-Process -Id $operator.Id -Force
            throw 'test_operator_timeout'
        }
        $global:LASTEXITCODE = $operator.ExitCode
        if (Test-Path -LiteralPath $stdout) { Get-Content -LiteralPath $stdout }
        if (Test-Path -LiteralPath $stderr) { Get-Content -LiteralPath $stderr }
    } finally {
        foreach ($capture in @($stdout,$stderr)) { Remove-Item -LiteralPath $capture -Force -ErrorAction SilentlyContinue }
    }
}

function Assert-True {
    param(
        [string]$Name,
        [bool]$Condition,
        [string]$Detail = ""
    )

    $script:assertionCount++
    Write-Host "[optional-https-contract][CHECK] $Name pass=$Condition"
    if (-not $Condition) {
        $failures.Add("${Name}: ${Detail}") | Out-Null
    }
}

function New-TestBundle {
    param(
        [string]$Path,
        [string]$Domain,
        [switch]$IncludeUnexpectedEntry
    )

    $rsa = [System.Security.Cryptography.RSA]::Create(2048)
    $certificate = $null
    try {
        $request = [System.Security.Cryptography.X509Certificates.CertificateRequest]::new(
            "CN=$Domain",
            $rsa,
            [System.Security.Cryptography.HashAlgorithmName]::SHA256,
            [System.Security.Cryptography.RSASignaturePadding]::Pkcs1
        )
        $san = [System.Security.Cryptography.X509Certificates.SubjectAlternativeNameBuilder]::new()
        $san.AddDnsName($Domain)
        $request.CertificateExtensions.Add($san.Build())
        $request.CertificateExtensions.Add(
            [System.Security.Cryptography.X509Certificates.X509BasicConstraintsExtension]::new($false, $false, 0, $true)
        )
        $certificate = $request.CreateSelfSigned(
            [DateTimeOffset]::UtcNow.AddMinutes(-5),
            [DateTimeOffset]::UtcNow.AddDays(7)
        )

        # Desktop .NET lacks PemEncoding/ExportPkcs8PrivateKeyPem. Only this
        # ephemeral fixture key is exported; no installed keys are accessed.
        function Convert-ToTestPem([string]$Label, [byte[]]$Bytes) {
            $base64 = [Convert]::ToBase64String($Bytes)
            $lines = for ($i = 0; $i -lt $base64.Length; $i += 64) {
                $base64.Substring($i, [Math]::Min(64, $base64.Length - $i))
            }
            return "-----BEGIN $Label-----`n$($lines -join "`n")`n-----END $Label-----`n"
        }
        $certificatePem = Convert-ToTestPem 'CERTIFICATE' $certificate.RawData
        if ($PSVersionTable.PSEdition -eq 'Desktop') {
            $privateKeyPem = Convert-ToTestPem 'PRIVATE KEY' $rsa.Key.Export([System.Security.Cryptography.CngKeyBlobFormat]::Pkcs8PrivateBlob)
        } else { $privateKeyPem = $rsa.ExportPkcs8PrivateKeyPem() }

        Add-Type -AssemblyName System.IO.Compression
        $fileStream = [System.IO.File]::Open($Path, [System.IO.FileMode]::CreateNew)
        try {
            $archive = [System.IO.Compression.ZipArchive]::new(
                $fileStream,
                [System.IO.Compression.ZipArchiveMode]::Create,
                $false
            )
            try {
                $entries = [ordered]@{
                    "certificate.crt" = $certificatePem
                    "ca_bundle.crt" = $certificatePem
                    "private.key" = $privateKeyPem
                }
                if ($IncludeUnexpectedEntry) {
                    $entries["instructions.txt"] = "This ZIP entry is data, not an executable instruction."
                }
                foreach ($name in $entries.Keys) {
                    $entry = $archive.CreateEntry($name)
                    $stream = $entry.Open()
                    try {
                        $writer = [System.IO.StreamWriter]::new(
                            $stream,
                            [System.Text.UTF8Encoding]::new($false),
                            1024,
                            $true
                        )
                        try {
                            $writer.Write([string]$entries[$name])
                            $writer.Flush()
                        } finally {
                            $writer.Dispose()
                        }
                    } finally {
                        $stream.Dispose()
                    }
                }
            } finally {
                $archive.Dispose()
            }
        } finally {
            $fileStream.Dispose()
        }
    } finally {
        if ($null -ne $certificate) {
            $certificate.Dispose()
        }
        $rsa.Dispose()
    }
}

$subject = Join-Path $PSScriptRoot "domain_optional_https.ps1"
Assert-True "operator script exists" (Test-Path -LiteralPath $subject -PathType Leaf) $subject

$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("awx-optional-https-contract-" + [Guid]::NewGuid().ToString("N"))
$domain = "optional-https.test"
$bundlePath = Join-Path $testRoot "certificate.zip"
$unexpectedBundlePath = Join-Path $testRoot "certificate-with-instructions.zip"
$runtimeRoot = Join-Path $testRoot "runtime"
$httpsPort = Get-Random -Minimum 20000 -Maximum 45000
$priorDataHome = $env:XDG_DATA_HOME
$priorConfigHome = $env:XDG_CONFIG_HOME
$priorOptIn = $env:AWX_OPTIONAL_HTTPS_ENABLED

try {
    New-Item -ItemType Directory -Path $testRoot | Out-Null
    # Caddy validation and test-only manual listeners use isolated storage.
    $env:XDG_DATA_HOME = Join-Path $testRoot 'caddy-data'
    $env:XDG_CONFIG_HOME = Join-Path $testRoot 'caddy-config'
    $env:AWX_OPTIONAL_HTTPS_ENABLED = 'false'
    New-TestBundle -Path $bundlePath -Domain $domain
    New-TestBundle -Path $unexpectedBundlePath -Domain $domain -IncludeUnexpectedEntry

    if (Test-Path -LiteralPath $subject -PathType Leaf) {
        $insideWorktreeRoot = Join-Path $PSScriptRoot ("should-not-install-" + [Guid]::NewGuid().ToString("N"))
        $insideOutput = @(& Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
            -ManualCert `
            -BundlePath $bundlePath `
            -Domain $domain `
            -RuntimeRoot $insideWorktreeRoot `
            -HttpsPort $httpsPort 2>&1)
        $insideExit = $LASTEXITCODE
        $insideText = $insideOutput -join "`n"
        Assert-True "runtime path inside worktree is rejected" ($insideExit -eq 1) "exit=$insideExit output=$insideText"
        Assert-True "worktree rejection is classified" ($insideText.Contains('runtime_root_inside_worktree')) $insideText
        Assert-True "worktree rejection writes no runtime directory" (-not (Test-Path -LiteralPath $insideWorktreeRoot)) $insideWorktreeRoot

        $unexpectedRuntimeRoot = Join-Path $testRoot "unexpected-runtime"
        $unexpectedOutput = @(& Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
            -ManualCert `
            -BundlePath $unexpectedBundlePath `
            -Domain $domain `
            -RuntimeRoot $unexpectedRuntimeRoot `
            -HttpsPort $httpsPort 2>&1)
        $unexpectedExit = $LASTEXITCODE
        $unexpectedText = $unexpectedOutput -join "`n"
        Assert-True "unexpected ZIP instruction entry is rejected as data" ($unexpectedExit -eq 1) "exit=$unexpectedExit output=$unexpectedText"
        Assert-True "unexpected ZIP entry is classified" ($unexpectedText.Contains('unexpected_bundle_entries')) $unexpectedText
        Assert-True "unexpected ZIP entry writes no certificate" (
            -not (Test-Path -LiteralPath (Join-Path $unexpectedRuntimeRoot "$domain\private.key") -PathType Leaf)
        ) $unexpectedRuntimeRoot

        $beforeListener = Get-NetTCPConnection -State Listen -LocalPort $httpsPort -ErrorAction SilentlyContinue
        Assert-True "test HTTPS port starts free" ($null -eq $beforeListener) "port=$httpsPort"

        $installOutput = @(& Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
            -ManualCert `
            -BundlePath $bundlePath `
            -Domain $domain `
            -RuntimeRoot $runtimeRoot `
            -HttpsPort $httpsPort 2>&1)
        $installExit = $LASTEXITCODE
        $installText = $installOutput -join "`n"

        Assert-True "install mode succeeds" ($installExit -eq 0) "exit=$installExit output=$installText"
        Assert-True "install reports HTTPS disabled" ($installText.Contains('httpsDefault=false')) $installText
        Assert-True "install reports redirects disabled" ($installText.Contains('redirect=false')) $installText
        Assert-True "install output contains no PEM private key" (-not $installText.Contains('BEGIN PRIVATE KEY')) "private key leaked"

        $installDir = Join-Path $runtimeRoot $domain
        $configPath = Join-Path $installDir "Caddyfile"
        Assert-True "full chain is installed" (Test-Path -LiteralPath (Join-Path $installDir "fullchain.pem") -PathType Leaf) $installDir
        Assert-True "private key is installed" (Test-Path -LiteralPath (Join-Path $installDir "private.key") -PathType Leaf) $installDir
        Assert-True "Caddyfile is installed" (Test-Path -LiteralPath $configPath -PathType Leaf) $configPath

        if (Test-Path -LiteralPath $configPath -PathType Leaf) {
            $config = Get-Content -Raw -LiteralPath $configPath
            Assert-True "installed Caddyfile disables automatic HTTPS" ($config.Contains('auto_https off')) $config
            Assert-True "installed Caddyfile has no redirect" (-not [regex]::IsMatch($config, '(?m)^\s*redir\s')) $config
        Assert-True "installed Caddyfile has no HTTP listener" (-not $config.Contains('http://')) $config
            Assert-True "installed Caddyfile disables the admin endpoint" ($config.Contains('admin off')) $config
        }

        $autoRuntimeRoot = Join-Path $testRoot "runtime-auto"
        $autoInstallOutput = @(& Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
            -Domain $domain `
            -RuntimeRoot $autoRuntimeRoot `
            -HttpsPort $httpsPort 2>&1)
        $autoInstallExit = $LASTEXITCODE
        $autoInstallText = $autoInstallOutput -join "`n"
        Assert-True "auto install mode succeeds" ($autoInstallExit -eq 0) "exit=$autoInstallExit output=$autoInstallText"
        Assert-True "auto install reports automatic HTTPS" ($autoInstallText.Contains('automaticHttps=true')) $autoInstallText

        $autoInstallDir = Join-Path $autoRuntimeRoot $domain
        $autoConfigPath = Join-Path $autoInstallDir "Caddyfile"
        $autoStatePath = Join-Path $autoInstallDir "install-state.json"
        Assert-True "auto install writes Caddyfile" (Test-Path -LiteralPath $autoConfigPath -PathType Leaf) $autoInstallDir
        Assert-True "auto install writes state" (Test-Path -LiteralPath $autoStatePath -PathType Leaf) $autoInstallDir
        Assert-True "auto install writes no fullchain" (-not (Test-Path -LiteralPath (Join-Path $autoInstallDir "fullchain.pem") -PathType Leaf)) $autoInstallDir
        Assert-True "auto install writes no private key" (-not (Test-Path -LiteralPath (Join-Path $autoInstallDir "private.key") -PathType Leaf)) $autoInstallDir

        if (Test-Path -LiteralPath $autoConfigPath -PathType Leaf) {
            $autoConfig = Get-Content -Raw -LiteralPath $autoConfigPath
            Assert-True "auto Caddyfile sets ACME email" ($autoConfig.Contains('email ')) $autoConfig
            Assert-True "auto Caddyfile disables the admin endpoint" ($autoConfig.Contains('admin off')) $autoConfig
            Assert-True "auto Caddyfile disables config persistence" ($autoConfig.Contains('persist_config off')) $autoConfig
            Assert-True "auto Caddyfile proxies to the backend" ($autoConfig.Contains('reverse_proxy 127.0.0.1')) $autoConfig
            Assert-True "auto Caddyfile has no auto_https off" (-not $autoConfig.Contains('auto_https off')) $autoConfig
            Assert-True "auto Caddyfile has no tls pem line" (-not [regex]::IsMatch($autoConfig, '(?m)^\s*tls\s')) $autoConfig
            Assert-True "auto Caddyfile has no pem path" (-not $autoConfig.Contains('.pem')) $autoConfig
        }
        if (Test-Path -LiteralPath $autoStatePath -PathType Leaf) {
            $autoState = Get-Content -Raw -LiteralPath $autoStatePath | ConvertFrom-Json
            Assert-True "auto state marks automaticHttps" ($autoState.automaticHttps -eq $true) $autoStatePath
            Assert-True "auto state marks redirect" ($autoState.redirect -eq $true) $autoStatePath
        }

        $autoValidateOutput = @(& Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
            -Mode validate `
            -Domain $domain `
            -RuntimeRoot $autoRuntimeRoot `
            -HttpsPort $httpsPort 2>&1)
        $autoValidateExit = $LASTEXITCODE
        Assert-True "auto install validates" ($autoValidateExit -eq 0) "exit=$autoValidateExit output=$($autoValidateOutput -join "`n")"

        $autoStatusOutput = @(& Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
            -Mode status `
            -Domain $domain `
            -RuntimeRoot $autoRuntimeRoot `
            -HttpsPort $httpsPort 2>&1)
        $autoStatusExit = $LASTEXITCODE
        $autoStatusText = $autoStatusOutput -join "`n"
        Assert-True "auto status succeeds" ($autoStatusExit -eq 0) "exit=$autoStatusExit output=$autoStatusText"
        Assert-True "auto status reports installed" ($autoStatusText.Contains('installed=true')) $autoStatusText
        Assert-True "auto status reports automaticHttps" ($autoStatusText.Contains('automaticHttps=true')) $autoStatusText

        $bundleConflictOutput = @(& Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
            -BundlePath $bundlePath `
            -Domain $domain `
            -RuntimeRoot (Join-Path $testRoot "runtime-conflict") `
            -HttpsPort $httpsPort 2>&1)
        $bundleConflictExit = $LASTEXITCODE
        $bundleConflictText = $bundleConflictOutput -join "`n"
        Assert-True "bundle without -ManualCert is refused" ($bundleConflictExit -eq 1) "exit=$bundleConflictExit output=$bundleConflictText"
        Assert-True "bundle refusal is classified" ($bundleConflictText.Contains('bundle_requires_manual_cert')) $bundleConflictText

        $manualNoBundleOutput = @(& Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
            -ManualCert `
            -Domain $domain `
            -RuntimeRoot (Join-Path $testRoot "runtime-manual-nobundle") `
            -HttpsPort $httpsPort 2>&1)
        $manualNoBundleExit = $LASTEXITCODE
        $manualNoBundleText = $manualNoBundleOutput -join "`n"
        Assert-True "-ManualCert without bundle is refused" ($manualNoBundleExit -eq 1) "exit=$manualNoBundleExit output=$manualNoBundleText"
        Assert-True "manual-no-bundle refusal is classified" ($manualNoBundleText.Contains('manual_cert_requires_bundle')) $manualNoBundleText

        $autoPreimage = [IO.File]::ReadAllText($autoConfigPath)
        $reinstallOutput = @(& Invoke-TestOperator -NoProfile -ExecutionPolicy Bypass -File $subject -Domain $domain -RuntimeRoot $autoRuntimeRoot -HttpsPort $httpsPort 2>&1)
        Assert-True 'auto reinstallation succeeds' ($LASTEXITCODE -eq 0) ($reinstallOutput -join "`n")
        Assert-True 'auto reinstallation preserves exact config' ([IO.File]::ReadAllText($autoConfigPath) -ceq $autoPreimage)
        $manualPreimage = [IO.File]::ReadAllText($configPath)
        $refusalOutput = @(& Invoke-TestOperator -NoProfile -ExecutionPolicy Bypass -File $subject -Domain $domain -RuntimeRoot $runtimeRoot -HttpsPort $httpsPort 2>&1)
        Assert-True 'auto over manual requires replacement opt-in' ($LASTEXITCODE -eq 1 -and ($refusalOutput -join "`n").Contains('config_already_installed_use_replace'))
        Assert-True 'refused conversion preserves manual config' ([IO.File]::ReadAllText($configPath) -ceq $manualPreimage)
        $replacementOutput = @(& Invoke-TestOperator -NoProfile -ExecutionPolicy Bypass -File $subject -Domain $domain -RuntimeRoot $runtimeRoot -HttpsPort $httpsPort -ReplaceExisting 2>&1)
        Assert-True 'explicit manual-to-auto replacement succeeds' ($LASTEXITCODE -eq 0) ($replacementOutput -join "`n")
        Assert-True 'replacement writes automatic mode' (-not [IO.File]::ReadAllText($configPath).Contains('auto_https off'))
        # Restore only the isolated test install for manual start/stop contracts.
        $backupOutput = @(& Invoke-TestOperator -NoProfile -ExecutionPolicy Bypass -File $subject -ManualCert -BackupPemDirectory $installDir -RuntimeRoot $runtimeRoot -Domain $domain -HttpsPort $httpsPort -ReplaceExisting 2>&1)
        Assert-True 'manual backup PEM recovery succeeds' ($LASTEXITCODE -eq 0) ($backupOutput -join "`n")
        Assert-True 'manual recovery is opt-in-only' ([IO.File]::ReadAllText($configPath).Contains('auto_https off'))
        $recoveryBefore = (Get-FileHash -LiteralPath $configPath).Hash
        $recoveryOutput = @(& Invoke-TestOperator -NoProfile -ExecutionPolicy Bypass -File $subject -Mode recovery -RuntimeRoot $runtimeRoot -Domain $domain 2>&1)
        Assert-True 'recovery plan has three stages' (($recoveryOutput -join "`n").Contains('recoveryStage=3'))
        Assert-True 'recovery plan does not alter config' ((Get-FileHash -LiteralPath $configPath).Hash -eq $recoveryBefore)
        Assert-True 'auto status includes certificate fields even when unavailable' ($autoStatusText.Contains('issuer=unknown') -and $autoStatusText.Contains('remainingDays=unknown') -and $autoStatusText.Contains('automaticRenewal=true'))
        $autoNoOptIn = @(& Invoke-TestOperator -NoProfile -ExecutionPolicy Bypass -File $subject -Mode start -RuntimeRoot $autoRuntimeRoot -Domain $domain -HttpsPort $httpsPort 2>&1)
        Assert-True 'automatic mode still requires explicit start opt-in' ($LASTEXITCODE -eq 2)
        $disabledVerify = @(& Invoke-TestOperator -NoProfile -ExecutionPolicy Bypass -File $subject -Mode status -CheckCertificate -RuntimeRoot $autoRuntimeRoot -Domain $domain -HttpsPort $httpsPort 2>&1)
        Assert-True 'disabled HTTPS does not fail certificate verify' ($LASTEXITCODE -eq 0)
        try {
            $env:AWX_OPTIONAL_HTTPS_ENABLED = 'true'
            $missingVerify = @(& Invoke-TestOperator -NoProfile -ExecutionPolicy Bypass -File $subject -Mode status -CheckCertificate -RuntimeRoot $autoRuntimeRoot -Domain $domain -HttpsPort $httpsPort 2>&1)
            Assert-True 'enabled HTTPS with no certificate is unproven' ($LASTEXITCODE -eq 3)
        } finally { $env:AWX_OPTIONAL_HTTPS_ENABLED = 'false' }

        $windowsPowerShell = Get-Command powershell.exe -ErrorAction SilentlyContinue
        if ($null -ne $windowsPowerShell) {
            $ps51ValidateOutput = @(& $windowsPowerShell.Source `
                -NoProfile `
                -ExecutionPolicy Bypass `
                -File $subject `
                -Mode validate `
                -Domain $domain `
                -RuntimeRoot $runtimeRoot `
                -HttpsPort $httpsPort 2>&1)
            $ps51ValidateExit = $LASTEXITCODE
            Assert-True "Windows PowerShell 5.1 validates the installed Caddy config" (
                $ps51ValidateExit -eq 0
            ) "exit=$ps51ValidateExit output=$($ps51ValidateOutput -join "`n")"
        }

        $afterInstallListener = Get-NetTCPConnection -State Listen -LocalPort $httpsPort -ErrorAction SilentlyContinue
        Assert-True "install does not open HTTPS port" ($null -eq $afterInstallListener) "port=$httpsPort"

        $statusOutput = @(& Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
            -Mode status `
            -Domain $domain `
            -RuntimeRoot $runtimeRoot `
            -HttpsPort $httpsPort 2>&1)
        $statusExit = $LASTEXITCODE
        $statusText = $statusOutput -join "`n"
        Assert-True "status succeeds with no HTTPS listener" ($statusExit -eq 0) "exit=$statusExit output=$statusText"
        Assert-True "status reports HTTPS disabled" ($statusText.Contains('enabled=false')) $statusText
        Assert-True "status reports free HTTPS port" ($statusText.Contains('listener=free')) $statusText

        $startOutput = @(& Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
            -Mode start `
            -Domain $domain `
            -RuntimeRoot $runtimeRoot `
            -HttpsPort $httpsPort 2>&1)
        $startExit = $LASTEXITCODE
        $startText = $startOutput -join "`n"
        Assert-True "start without opt-in is refused" ($startExit -eq 2) "exit=$startExit output=$startText"
        Assert-True "start refusal names explicit opt-in" ($startText.Contains('explicit-opt-in-required')) $startText

        $afterStartListener = Get-NetTCPConnection -State Listen -LocalPort $httpsPort -ErrorAction SilentlyContinue
        Assert-True "refused start does not open HTTPS port" ($null -eq $afterStartListener) "port=$httpsPort"

        $enabledStartOutput = @(& Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
            -Mode start `
            -Domain $domain `
            -RuntimeRoot $runtimeRoot `
            -HttpsPort $httpsPort `
            -EnableHttps 2>&1)
        $enabledStartExit = $LASTEXITCODE
        $enabledStartText = $enabledStartOutput -join "`n"
        Assert-True "explicit opt-in starts HTTPS" ($enabledStartExit -eq 0) "exit=$enabledStartExit output=$enabledStartText"

        $enabledStatusOutput = @(& Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
            -Mode status `
            -Domain $domain `
            -RuntimeRoot $runtimeRoot `
            -HttpsPort $httpsPort 2>&1)
        $enabledStatusExit = $LASTEXITCODE
        $enabledStatusText = $enabledStatusOutput -join "`n"
        Assert-True "enabled status succeeds" ($enabledStatusExit -eq 0) "exit=$enabledStatusExit output=$enabledStatusText"
        Assert-True "enabled status reports managed listener" (
            $enabledStatusText.Contains('enabled=true') -and $enabledStatusText.Contains('listener=managed')
        ) $enabledStatusText

        $stopOutput = @(& Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
            -Mode stop `
            -Domain $domain `
            -RuntimeRoot $runtimeRoot `
            -HttpsPort $httpsPort 2>&1)
        $stopExit = $LASTEXITCODE
        $stopText = $stopOutput -join "`n"
        Assert-True "managed HTTPS stops cleanly" ($stopExit -eq 0) "exit=$stopExit output=$stopText"
        Start-Sleep -Milliseconds 300
        $afterStopListener = Get-NetTCPConnection -State Listen -LocalPort $httpsPort -ErrorAction SilentlyContinue
        Assert-True "stopped HTTPS releases its port" ($null -eq $afterStopListener) "port=$httpsPort"

        $previousOptIn = [Environment]::GetEnvironmentVariable("AWX_OPTIONAL_HTTPS_ENABLED", "Process")
        try {
            $env:AWX_OPTIONAL_HTTPS_ENABLED = "true"
            $environmentStartOutput = @(& Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
                -Mode start `
                -Domain $domain `
                -RuntimeRoot $runtimeRoot `
                -HttpsPort $httpsPort 2>&1)
            $environmentStartExit = $LASTEXITCODE
            $environmentStartText = $environmentStartOutput -join "`n"
            Assert-True "environment opt-in starts HTTPS" ($environmentStartExit -eq 0) "exit=$environmentStartExit output=$environmentStartText"

            $environmentStopOutput = @(& Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
                -Mode stop `
                -Domain $domain `
                -RuntimeRoot $runtimeRoot `
                -HttpsPort $httpsPort 2>&1)
            $environmentStopExit = $LASTEXITCODE
            Assert-True "environment-started HTTPS stops cleanly" ($environmentStopExit -eq 0) ($environmentStopOutput -join "`n")
        } finally {
            [Environment]::SetEnvironmentVariable("AWX_OPTIONAL_HTTPS_ENABLED", $previousOptIn, "Process")
        }
        Start-Sleep -Milliseconds 300
        $afterEnvironmentStop = Get-NetTCPConnection -State Listen -LocalPort $httpsPort -ErrorAction SilentlyContinue
        Assert-True "environment-started HTTPS releases its port" ($null -eq $afterEnvironmentStop) "port=$httpsPort"
    }
} finally {
    if ((Test-Path -LiteralPath $subject -PathType Leaf) -and (Test-Path -LiteralPath $runtimeRoot -PathType Container)) {
        $null = & Invoke-TestOperator -ExecutionPolicy Bypass -NoProfile -File $subject `
            -Mode stop `
            -Domain $domain `
            -RuntimeRoot $runtimeRoot `
            -HttpsPort $httpsPort 2>&1
    }
    $resolvedTemp = [System.IO.Path]::GetFullPath($testRoot)
    $env:XDG_DATA_HOME = $priorDataHome
    $env:XDG_CONFIG_HOME = $priorConfigHome
    $env:AWX_OPTIONAL_HTTPS_ENABLED = $priorOptIn
    $expectedParent = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath()).TrimEnd('\') + '\'
    if ($resolvedTemp.StartsWith($expectedParent, [StringComparison]::OrdinalIgnoreCase) -and
        (Split-Path -Leaf $resolvedTemp).StartsWith('awx-optional-https-contract-', [StringComparison]::Ordinal)) {
        Remove-Item -LiteralPath $resolvedTemp -Recurse -Force -ErrorAction SilentlyContinue
    }
}

if ($failures.Count -gt 0) {
    foreach ($failure in $failures) {
        Write-Host "[optional-https-contract][FAIL] $failure"
    }
    Write-Host "[optional-https-contract][SUMMARY] assertions=$script:assertionCount failed=$($failures.Count)"
    exit 1
}

Write-Host "[optional-https-contract][SUMMARY] assertions=$script:assertionCount failed=0 shell=$($PSVersionTable.PSVersion)"
exit 0
