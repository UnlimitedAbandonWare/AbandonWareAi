<#
.SYNOPSIS
Installs an automatic-HTTPS Caddy site outside the Git worktree and manages opt-in-only Caddy HTTPS.

.DESCRIPTION
The default mode is install. A plain install writes an automatic-HTTPS Caddyfile
(ACME issuance, admin off, reverse proxy to the backend) plus install-state.json
and restricts Windows ACLs to the current user and SYSTEM. Installation never
starts Caddy. The legacy manual path keeps working behind -ManualCert: it validates
the exact ZeroSSL bundle entries, certificate domain and lifetime,
certificate/private-key pairing through Caddy, writes fullchain.pem/private.key,
and generates the auto_https off + tls pem Caddyfile.

HTTPS start requires either -EnableHttps or process environment variable
AWX_OPTIONAL_HTTPS_ENABLED=true. In automatic-HTTPS installs Caddy handles the
HTTP->HTTPS redirect itself; in manual installs the generated Caddyfile contains
no HTTP site or redirect and sets auto_https off, so existing HTTP remains the
default.

.EXAMPLE
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\domain_optional_https.ps1

.EXAMPLE
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\domain_optional_https.ps1 -ManualCert -BundlePath C:\path\certificate.zip

.EXAMPLE
$env:AWX_OPTIONAL_HTTPS_ENABLED = "true"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\domain_optional_https.ps1 -Mode start

.EXAMPLE
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\domain_optional_https.ps1 -Mode start -EnableHttps

.EXAMPLE
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\domain_optional_https.ps1 -Mode stop
#>
[CmdletBinding()]
param(
    [ValidateSet("install", "validate", "start", "stop", "status", "recovery")]
    [string]$Mode = "install",
    [string]$BundlePath = "",
    [string]$BackupPemDirectory = "",
    [string]$Domain = "abandonwareai.kro.kr",
    [string]$RuntimeRoot = "",
    [string]$CaddyPath = "",
    [string]$BackendAddress = "127.0.0.1:18180",
    [string]$AcmeEmail = "nninni69@gmail.com",
    [ValidateRange(1, 65535)]
    [int]$HttpsPort = 443,
    [switch]$EnableHttps,
    [switch]$ReplaceExisting,
    [switch]$ManualCert,
    [switch]$CheckCertificate,
    [switch]$RecordTlsObservation
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$script:operationStage = "initialization"

function Write-OptionalHttpsResult {
    param([string]$Text)
    Write-Host "[AWX][optional-https] $Text"
}

function Throw-KnownFailure {
    param([string]$Reason)
    throw [InvalidOperationException]::new($Reason)
}

function Test-PathInsideRoot {
    param(
        [string]$Candidate,
        [string]$Root
    )

    $candidateFull = [System.IO.Path]::GetFullPath($Candidate).TrimEnd('\')
    $rootFull = [System.IO.Path]::GetFullPath($Root).TrimEnd('\')
    return $candidateFull.Equals($rootFull, [StringComparison]::OrdinalIgnoreCase) -or
        $candidateFull.StartsWith($rootFull + '\', [StringComparison]::OrdinalIgnoreCase)
}

function Assert-Domain {
    param([string]$Value)

    if ([string]::IsNullOrWhiteSpace($Value) -or
        $Value.Length -gt 253 -or
        $Value -notmatch '^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$') {
        Throw-KnownFailure "invalid_domain"
    }
}

function Assert-BackendAddress {
    param([string]$Value)

    if ($Value -notmatch '^(?:127\.0\.0\.1|localhost|\[::1\]):(?:[1-9][0-9]{0,4})$') {
        Throw-KnownFailure "backend_must_be_loopback_host_port"
    }
    $portText = $Value.Substring($Value.LastIndexOf(':') + 1)
    $port = 0
    if (-not [int]::TryParse($portText, [ref]$port) -or $port -gt 65535) {
        Throw-KnownFailure "invalid_backend_port"
    }
}

function Assert-AcmeEmail {
    param([string]$Value)

    if ([string]::IsNullOrWhiteSpace($Value) -or $Value -match '[\s"]') {
        Throw-KnownFailure "invalid_acme_email"
    }
}

function Resolve-OperatorPaths {
    $projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
    $resolvedRuntimeRoot = $RuntimeRoot
    if ([string]::IsNullOrWhiteSpace($resolvedRuntimeRoot)) {
        $localAppData = [Environment]::GetFolderPath([Environment+SpecialFolder]::LocalApplicationData)
        if ([string]::IsNullOrWhiteSpace($localAppData)) {
            $localAppData = [Environment]::GetEnvironmentVariable("LOCALAPPDATA")
        }
        if ([string]::IsNullOrWhiteSpace($localAppData)) {
            Throw-KnownFailure "local_app_data_missing"
        }
        $resolvedRuntimeRoot = Join-Path $localAppData "AbandonWareAI\optional-https"
    }
    $resolvedRuntimeRoot = [System.IO.Path]::GetFullPath($resolvedRuntimeRoot)
    if (Test-PathInsideRoot -Candidate $resolvedRuntimeRoot -Root $projectRoot) {
        Throw-KnownFailure "runtime_root_inside_worktree"
    }

    $resolvedCaddyPath = $CaddyPath
    if ([string]::IsNullOrWhiteSpace($resolvedCaddyPath)) {
        $resolvedCaddyPath = Join-Path $projectRoot "var\codex-tools\caddy\caddy.exe"
    }
    $resolvedCaddyPath = [System.IO.Path]::GetFullPath($resolvedCaddyPath)

    $installDirectory = Join-Path $resolvedRuntimeRoot $Domain
    return [ordered]@{
        projectRoot = $projectRoot
        runtimeRoot = $resolvedRuntimeRoot
        installDirectory = $installDirectory
        fullChainPath = Join-Path $installDirectory "fullchain.pem"
        privateKeyPath = Join-Path $installDirectory "private.key"
        configPath = Join-Path $installDirectory "Caddyfile"
        statePath = Join-Path $installDirectory "install-state.json"
        pidPath = Join-Path $installDirectory "caddy.pid"
        logDirectory = Join-Path $installDirectory "logs"
        caddyPath = $resolvedCaddyPath
    }
}

function Invoke-IcaclsQuiet {
    param([string[]]$Arguments)

    $null = & icacls.exe @Arguments 2>&1
    if ($LASTEXITCODE -ne 0) {
        Throw-KnownFailure "acl_restriction_failed"
    }
}

function Set-RestrictedDirectory {
    param([string]$Path)

    if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
        New-Item -ItemType Directory -Path $Path -Force | Out-Null
    }
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    Invoke-IcaclsQuiet -Arguments @(
        $Path,
        "/inheritance:r",
        "/grant:r",
        "*${sid}:(OI)(CI)F",
        "*S-1-5-18:(OI)(CI)F"
    )
}

function Set-RestrictedFile {
    param([string]$Path)

    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    Invoke-IcaclsQuiet -Arguments @(
        $Path,
        "/inheritance:r",
        "/grant:r",
        "*${sid}:F",
        "*S-1-5-18:F"
    )
}

function Get-PemCertificateBytes {
    param([string]$PemText)

    $match = [regex]::Match(
        $PemText,
        '-----BEGIN CERTIFICATE-----\s*(?<body>[A-Za-z0-9+/=\r\n]+?)\s*-----END CERTIFICATE-----',
        [Text.RegularExpressions.RegexOptions]::Singleline
    )
    if (-not $match.Success) {
        Throw-KnownFailure "certificate_pem_missing"
    }
    try {
        $base64 = [regex]::Replace($match.Groups['body'].Value, '\s', '')
        $bytes = [Convert]::FromBase64String($base64)
        return ,$bytes
    } catch {
        Throw-KnownFailure "certificate_pem_invalid"
    }
}

function Assert-CaBundle {
    param([string]$PemText)

    $matches = [regex]::Matches(
        $PemText,
        '-----BEGIN CERTIFICATE-----\s*(?<body>[A-Za-z0-9+/=\r\n]+?)\s*-----END CERTIFICATE-----',
        [Text.RegularExpressions.RegexOptions]::Singleline
    )
    if ($matches.Count -lt 1) {
        Throw-KnownFailure "ca_bundle_certificate_missing"
    }
    foreach ($match in $matches) {
        $certificate = $null
        try {
            $base64 = [regex]::Replace($match.Groups['body'].Value, '\s', '')
            $bytes = [Convert]::FromBase64String($base64)
            $certificate = [Security.Cryptography.X509Certificates.X509Certificate2]::new($bytes)
        } catch {
            Throw-KnownFailure "ca_bundle_certificate_invalid"
        } finally {
            if ($null -ne $certificate) {
                $certificate.Dispose()
            }
        }
    }
}

function Read-ZipEntryText {
    param($Entry)

    if ($Entry.Length -le 0 -or $Entry.Length -gt 1048576) {
        Throw-KnownFailure "bundle_entry_size_invalid"
    }
    $stream = $Entry.Open()
    try {
        $reader = [System.IO.StreamReader]::new(
            $stream,
            [System.Text.UTF8Encoding]::new($false, $true),
            $true,
            4096,
            $true
        )
        try {
            $text = $reader.ReadToEnd()
            if ($text.IndexOf([char]0) -ge 0) {
                Throw-KnownFailure "bundle_entry_contains_nul"
            }
            return $text
        } finally {
            $reader.Dispose()
        }
    } finally {
        $stream.Dispose()
    }
}

function Read-CertificateBundle {
    param([string]$Path)

    if (-not [string]::IsNullOrWhiteSpace($BackupPemDirectory)) {
        if (-not [string]::IsNullOrWhiteSpace($Path)) { Throw-KnownFailure "manual_certificate_source_ambiguous" }
        $chainPath = Join-Path $BackupPemDirectory 'fullchain.pem'
        $keyPath = Join-Path $BackupPemDirectory 'private.key'
        if (-not (Test-Path -LiteralPath $chainPath -PathType Leaf) -or
            -not (Test-Path -LiteralPath $keyPath -PathType Leaf)) { Throw-KnownFailure "backup_pem_incomplete" }
        $chain = Get-Content -Raw -LiteralPath $chainPath
        $certificates = [regex]::Matches($chain, '-----BEGIN CERTIFICATE-----[\s\S]+?-----END CERTIFICATE-----')
        if ($certificates.Count -lt 2) { Throw-KnownFailure "ca_bundle_certificate_missing" }
        return @{
            'certificate.crt' = $certificates[0].Value
            'ca_bundle.crt' = (@($certificates | Select-Object -Skip 1 | ForEach-Object { $_.Value }) -join "`n")
            'private.key' = (Get-Content -Raw -LiteralPath $keyPath)
        }
    }
    if ([string]::IsNullOrWhiteSpace($Path) -or -not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        Throw-KnownFailure "bundle_missing"
    }
    $resolvedBundle = (Resolve-Path -LiteralPath $Path).Path
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [System.IO.Compression.ZipFile]::OpenRead($resolvedBundle)
    try {
        $expectedNames = @("certificate.crt", "ca_bundle.crt", "private.key")
        $actualEntries = @($archive.Entries | Where-Object { -not [string]::IsNullOrWhiteSpace($_.Name) })
        if ($actualEntries.Count -ne $expectedNames.Count) {
            Throw-KnownFailure "unexpected_bundle_entries"
        }
        foreach ($entry in $actualEntries) {
            if ($entry.FullName.Contains('/') -or $entry.FullName.Contains('\') -or
                $expectedNames -cnotcontains $entry.FullName) {
                Throw-KnownFailure "unexpected_bundle_entries"
            }
        }

        $values = @{}
        foreach ($name in $expectedNames) {
            $entry = @($actualEntries | Where-Object { $_.FullName -ceq $name })
            if ($entry.Count -ne 1) {
                Throw-KnownFailure "unexpected_bundle_entries"
            }
            $values[$name] = Read-ZipEntryText -Entry $entry[0]
        }
        return $values
    } finally {
        $archive.Dispose()
    }
}

function Assert-LeafCertificate {
    param(
        [string]$CertificatePem,
        [string]$ExpectedDomain
    )

    $certificate = [Security.Cryptography.X509Certificates.X509Certificate2]::new(
        (Get-PemCertificateBytes -PemText $CertificatePem)
    )
    try {
        $dnsName = $certificate.GetNameInfo(
            [Security.Cryptography.X509Certificates.X509NameType]::DnsName,
            $false
        )
        if (-not $dnsName.Equals($ExpectedDomain, [StringComparison]::OrdinalIgnoreCase)) {
            Throw-KnownFailure "certificate_domain_mismatch"
        }
        $now = [DateTime]::UtcNow
        if ($certificate.NotBefore.ToUniversalTime() -gt $now.AddMinutes(5)) {
            Throw-KnownFailure "certificate_not_yet_valid"
        }
        if ($certificate.NotAfter.ToUniversalTime() -le $now) {
            Throw-KnownFailure "certificate_expired"
        }
        return [ordered]@{
            thumbprint = $certificate.Thumbprint
            subject = $certificate.Subject
            issuer = $certificate.Issuer
            validFromUtc = $certificate.NotBefore.ToUniversalTime().ToString("o")
            validToUtc = $certificate.NotAfter.ToUniversalTime().ToString("o")
        }
    } finally {
        $certificate.Dispose()
    }
}

function Assert-PrivateKeyPem {
    param([string]$PemText)

    if ($PemText -notmatch '-----BEGIN (?:RSA |EC )?PRIVATE KEY-----' -or
        $PemText -notmatch '-----END (?:RSA |EC )?PRIVATE KEY-----') {
        Throw-KnownFailure "private_key_pem_invalid"
    }
}

function Convert-ToCaddyPath {
    param([string]$Path)

    $full = [System.IO.Path]::GetFullPath($Path)
    if ($full.Contains('"')) {
        Throw-KnownFailure "caddy_path_contains_quote"
    }
    return $full.Replace('\', '/')
}

function New-CaddyConfigText {
    param(
        [string]$FullChainPath,
        [string]$PrivateKeyPath
    )

    $certToken = Convert-ToCaddyPath -Path $FullChainPath
    $keyToken = Convert-ToCaddyPath -Path $PrivateKeyPath
    return @"
{
    auto_https off
    admin off
    persist_config off
}

https://${Domain}:${HttpsPort} {
    tls "$certToken" "$keyToken"
    reverse_proxy $BackendAddress
}
"@
}

function New-CaddyAutoConfigText {
    param(
        [string]$Domain,
        [int]$HttpsPort,
        [string]$BackendAddress,
        [string]$AcmeEmail
    )

    $siteAddress = $Domain
    if ($HttpsPort -ne 443) {
        $siteAddress = "https://${Domain}:${HttpsPort}"
    }
    return @"
{
    email $AcmeEmail
    admin off
    persist_config off
}

$siteAddress {
    reverse_proxy $BackendAddress
}
"@
}

function Get-InstalledHttpsMode {
    param($Paths)

    try {
        if (-not (Test-Path -LiteralPath $Paths.statePath -PathType Leaf)) {
            return "manual"
        }
        $state = Get-Content -Raw -LiteralPath $Paths.statePath | ConvertFrom-Json
        if ($null -ne $state -and $null -ne $state.PSObject.Properties["automaticHttps"] -and
            $state.automaticHttps -eq $true) {
            return "auto"
        }
    } catch {
    }
    return "manual"
}

function Get-RequiredInstallFiles {
    param($Paths)

    $files = @($Paths.configPath, $Paths.statePath)
    if ((Get-InstalledHttpsMode -Paths $Paths) -eq "manual") {
        $files = @($Paths.fullChainPath, $Paths.privateKeyPath) + $files
    }
    return $files
}

function Invoke-CaddyValidation {
    param(
        [string]$Executable,
        [string]$ConfigPath
    )

    if (-not (Test-Path -LiteralPath $Executable -PathType Leaf)) {
        Throw-KnownFailure "caddy_executable_missing"
    }
    $validationRoot = Split-Path -Parent ([System.IO.Path]::GetFullPath($ConfigPath))
    $validationId = [Guid]::NewGuid().ToString("N")
    $stdoutPath = Join-Path $validationRoot (".caddy-validate-$validationId.out")
    $stderrPath = Join-Path $validationRoot (".caddy-validate-$validationId.err")
    $quotedConfig = '"' + $ConfigPath.Replace('"', '\"') + '"'
    try {
        $process = Start-Process `
            -FilePath $Executable `
            -ArgumentList @("validate", "--config", $quotedConfig, "--adapter", "caddyfile") `
            -WorkingDirectory $validationRoot `
            -WindowStyle Hidden `
            -RedirectStandardOutput $stdoutPath `
            -RedirectStandardError $stderrPath `
            -Wait `
            -PassThru
        if ($process.ExitCode -ne 0) {
            Throw-KnownFailure "caddy_validation_failed"
        }
    } finally {
        foreach ($validationLog in @($stdoutPath, $stderrPath)) {
            if ((Test-Path -LiteralPath $validationLog -PathType Leaf) -and
                (Test-PathInsideRoot -Candidate $validationLog -Root $validationRoot)) {
                Remove-Item -LiteralPath $validationLog -Force -ErrorAction SilentlyContinue
            }
        }
    }
}

function Test-HttpsOptIn {
    if ($EnableHttps) {
        return $true
    }
    $value = [Environment]::GetEnvironmentVariable("AWX_OPTIONAL_HTTPS_ENABLED")
    if ($null -eq $value) {
        return $false
    }
    return $value.Trim().ToLowerInvariant() -in @("true", "1", "yes", "y", "on")
}

function Get-ManagedCaddyProcess {
    param($Paths)

    if (-not (Test-Path -LiteralPath $Paths.pidPath -PathType Leaf)) {
        return $null
    }
    $pidText = (Get-Content -Raw -LiteralPath $Paths.pidPath).Trim()
    $managedPid = 0
    if (-not [int]::TryParse($pidText, [ref]$managedPid) -or $managedPid -le 0) {
        return $null
    }
    $process = Get-Process -Id $managedPid -ErrorAction SilentlyContinue
    if ($null -eq $process) {
        return $null
    }
    $details = Get-CimInstance Win32_Process -Filter "ProcessId=$managedPid" -ErrorAction SilentlyContinue
    if ($null -eq $details -or [string]::IsNullOrWhiteSpace($details.ExecutablePath) -or
        [string]::IsNullOrWhiteSpace($details.CommandLine)) {
        return $null
    }
    $expectedExecutable = [System.IO.Path]::GetFullPath($Paths.caddyPath)
    $actualExecutable = [System.IO.Path]::GetFullPath($details.ExecutablePath)
    if (-not $actualExecutable.Equals($expectedExecutable, [StringComparison]::OrdinalIgnoreCase) -or
        $details.CommandLine.IndexOf($Paths.configPath, [StringComparison]::OrdinalIgnoreCase) -lt 0) {
        return $null
    }
    return $process
}

function Get-PortListeners {
    return @(Get-NetTCPConnection -State Listen -LocalPort $HttpsPort -ErrorAction SilentlyContinue)
}

function Install-CertificateBundle {
    param($Paths)

    $script:operationStage = "bundle-read"
    $bundle = Read-CertificateBundle -Path $BundlePath
    $certificatePem = [string]$bundle["certificate.crt"]
    $caBundlePem = [string]$bundle["ca_bundle.crt"]
    $privateKeyPem = [string]$bundle["private.key"]
    $script:operationStage = "certificate-parse"
    $certificate = Assert-LeafCertificate -CertificatePem $certificatePem -ExpectedDomain $Domain
    Assert-CaBundle -PemText $caBundlePem
    Assert-PrivateKeyPem -PemText $privateKeyPem

    $script:operationStage = "acl-prepare"
    Set-RestrictedDirectory -Path $Paths.runtimeRoot
    Set-RestrictedDirectory -Path $Paths.installDirectory

    if ((Test-Path -LiteralPath $Paths.fullChainPath -PathType Leaf) -and -not $ReplaceExisting) {
        $existingCertificate = [Security.Cryptography.X509Certificates.X509Certificate2]::new(
            (Get-PemCertificateBytes -PemText (Get-Content -Raw -LiteralPath $Paths.fullChainPath))
        )
        try {
            if (-not $existingCertificate.Thumbprint.Equals($certificate.thumbprint, [StringComparison]::OrdinalIgnoreCase)) {
                Throw-KnownFailure "certificate_already_installed_use_replace"
            }
        } finally {
            $existingCertificate.Dispose()
        }
    }

    $suffix = [Guid]::NewGuid().ToString("N")
    $tempFullChain = Join-Path $Paths.installDirectory ("fullchain.$suffix.pem")
    $tempPrivateKey = Join-Path $Paths.installDirectory ("private.$suffix.key")
    $tempConfig = Join-Path $Paths.installDirectory ("Caddyfile.$suffix")
    $tempPaths = @($tempFullChain, $tempPrivateKey, $tempConfig)
    try {
        $script:operationStage = "staging-write"
        $utf8NoBom = [System.Text.UTF8Encoding]::new($false)
        $fullChainText = $certificatePem.Trim() + "`r`n" + $caBundlePem.Trim() + "`r`n"
        $privateKeyText = $privateKeyPem.Trim() + "`r`n"
        [System.IO.File]::WriteAllText($tempFullChain, $fullChainText, $utf8NoBom)
        [System.IO.File]::WriteAllText($tempPrivateKey, $privateKeyText, $utf8NoBom)
        [System.IO.File]::WriteAllText(
            $tempConfig,
            (New-CaddyConfigText -FullChainPath $tempFullChain -PrivateKeyPath $tempPrivateKey),
            $utf8NoBom
        )
        foreach ($tempPath in $tempPaths) {
            Set-RestrictedFile -Path $tempPath
        }

        $script:operationStage = "staging-validate"
        Invoke-CaddyValidation -Executable $Paths.caddyPath -ConfigPath $tempConfig

        $script:operationStage = "finalize-files"
        [System.IO.File]::Copy($tempFullChain, $Paths.fullChainPath, $true)
        [System.IO.File]::Copy($tempPrivateKey, $Paths.privateKeyPath, $true)
        [System.IO.File]::WriteAllText(
            $Paths.configPath,
            (New-CaddyConfigText -FullChainPath $Paths.fullChainPath -PrivateKeyPath $Paths.privateKeyPath),
            $utf8NoBom
        )
        foreach ($finalPath in @($Paths.fullChainPath, $Paths.privateKeyPath, $Paths.configPath)) {
            Set-RestrictedFile -Path $finalPath
        }

        $script:operationStage = "final-validate"
        Invoke-CaddyValidation -Executable $Paths.caddyPath -ConfigPath $Paths.configPath

        $script:operationStage = "state-write"
        $state = [ordered]@{
            schemaVersion = 1
            domain = $Domain
            installedAtUtc = [DateTime]::UtcNow.ToString("o")
            certificateThumbprint = $certificate.thumbprint
            certificateSubject = $certificate.subject
            certificateIssuer = $certificate.issuer
            validFromUtc = $certificate.validFromUtc
            validToUtc = $certificate.validToUtc
            httpsDefault = $false
            automaticHttps = $false
            redirect = $false
            httpsPort = $HttpsPort
            backendAddress = $BackendAddress
        }
        [System.IO.File]::WriteAllText(
            $Paths.statePath,
            ($state | ConvertTo-Json -Depth 4),
            $utf8NoBom
        )
        Set-RestrictedFile -Path $Paths.statePath

        $script:operationStage = "complete"
        Write-OptionalHttpsResult "installed=true domain=$Domain validToUtc=$($certificate.validToUtc) keyMatch=true caddyValidated=true httpsDefault=false enabled=false redirect=false automaticHttps=false"
    } finally {
        foreach ($tempPath in $tempPaths) {
            if ((Test-Path -LiteralPath $tempPath -PathType Leaf) -and
                (Test-PathInsideRoot -Candidate $tempPath -Root $Paths.installDirectory)) {
                Remove-Item -LiteralPath $tempPath -Force -ErrorAction SilentlyContinue
            }
        }
        $privateKeyPem = $null
        $privateKeyText = $null
    }
}

function Install-AutoHttps {
    param($Paths)

    $script:operationStage = "acl-prepare"
    Assert-AcmeEmail -Value $AcmeEmail
    Set-RestrictedDirectory -Path $Paths.runtimeRoot
    Set-RestrictedDirectory -Path $Paths.installDirectory

    $script:operationStage = "existing-check"
    if ((Test-Path -LiteralPath $Paths.configPath -PathType Leaf) -and
        (Get-InstalledHttpsMode -Paths $Paths) -ne "auto" -and -not $ReplaceExisting) {
        Throw-KnownFailure "config_already_installed_use_replace"
    }

    $suffix = [Guid]::NewGuid().ToString("N")
    $tempConfig = Join-Path $Paths.installDirectory ("Caddyfile.$suffix")
    try {
        $script:operationStage = "staging-write"
        $utf8NoBom = [System.Text.UTF8Encoding]::new($false)
        [System.IO.File]::WriteAllText(
            $tempConfig,
            (New-CaddyAutoConfigText -Domain $Domain -HttpsPort $HttpsPort -BackendAddress $BackendAddress -AcmeEmail $AcmeEmail),
            $utf8NoBom
        )
        Set-RestrictedFile -Path $tempConfig

        $script:operationStage = "staging-validate"
        Invoke-CaddyValidation -Executable $Paths.caddyPath -ConfigPath $tempConfig

        $script:operationStage = "finalize-files"
        [System.IO.File]::WriteAllText(
            $Paths.configPath,
            (New-CaddyAutoConfigText -Domain $Domain -HttpsPort $HttpsPort -BackendAddress $BackendAddress -AcmeEmail $AcmeEmail),
            $utf8NoBom
        )
        Set-RestrictedFile -Path $Paths.configPath

        $script:operationStage = "final-validate"
        Invoke-CaddyValidation -Executable $Paths.caddyPath -ConfigPath $Paths.configPath

        $script:operationStage = "state-write"
        $state = [ordered]@{
            schemaVersion = 1
            domain = $Domain
            installedAtUtc = [DateTime]::UtcNow.ToString("o")
            certificateThumbprint = $null
            certificateSubject = $null
            certificateIssuer = $null
            validFromUtc = $null
            validToUtc = $null
            httpsDefault = $true
            automaticHttps = $true
            redirect = $true
            httpsPort = $HttpsPort
            backendAddress = $BackendAddress
        }
        [System.IO.File]::WriteAllText(
            $Paths.statePath,
            ($state | ConvertTo-Json -Depth 4),
            $utf8NoBom
        )
        Set-RestrictedFile -Path $Paths.statePath

        $script:operationStage = "complete"
        Write-OptionalHttpsResult "installed=true domain=$Domain caddyValidated=true httpsDefault=true enabled=false redirect=true automaticHttps=true"
    } finally {
        if ((Test-Path -LiteralPath $tempConfig -PathType Leaf) -and
            (Test-PathInsideRoot -Candidate $tempConfig -Root $Paths.installDirectory)) {
            Remove-Item -LiteralPath $tempConfig -Force -ErrorAction SilentlyContinue
        }
    }
}

function Validate-InstalledConfiguration {
    param($Paths)

    foreach ($requiredPath in (Get-RequiredInstallFiles -Paths $Paths)) {
        if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
            Throw-KnownFailure "certificate_installation_incomplete"
        }
    }
    Invoke-CaddyValidation -Executable $Paths.caddyPath -ConfigPath $Paths.configPath
    $autoText = ((Get-InstalledHttpsMode -Paths $Paths) -eq "auto").ToString().ToLowerInvariant()
    Write-OptionalHttpsResult "installed=true validated=true httpsDefault=$autoText redirect=$autoText automaticHttps=$autoText enabled=false"
}

function Show-OptionalHttpsStatus {
    param($Paths)

    $script:operationStage = "status"
    $installed = $true
    foreach ($requiredPath in (Get-RequiredInstallFiles -Paths $Paths)) {
        if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
            $installed = $false
        }
    }
    $autoText = ((Get-InstalledHttpsMode -Paths $Paths) -eq "auto").ToString().ToLowerInvariant()
    $process = Get-ManagedCaddyProcess -Paths $Paths
    $listeners = @(Get-PortListeners)
    $listenerState = "free"
    $enabled = $false
    if ($null -ne $process -and @($listeners | Where-Object { $_.OwningProcess -eq $process.Id }).Count -gt 0) {
        $listenerState = "managed"
        $enabled = $true
    } elseif ($listeners.Count -gt 0) {
        $listenerState = "other"
    }
    $certificateText = 'issuer=unknown expiresAtUtc=unknown remainingDays=unknown lastRenewalObservedAtUtc=unknown certificateIssuedAtUtc=unknown tlsWatch=UNKNOWN reasonCode=TLS_NOT_SERVING'
    $watchExit = 3
    if ($enabled) {
        try {
            $watchScript = Join-Path $PSScriptRoot 'tls_cert_watch.py'
            $observationPath = Join-Path $Paths.projectRoot "data/tls-watch/${Domain}-${HttpsPort}.json"
            $watchMode = if ($autoText -eq 'true') { 'auto' } else { 'manual' }
            $watchArguments = @('-B', $watchScript, '--domain', $Domain, '--port', [string]$HttpsPort,
                '--connect-host', '127.0.0.1', '--mode', $watchMode, '--state-file', $observationPath, '--json', '--timeout', '4')
            if (-not $RecordTlsObservation) { $watchArguments += '--read-only' }
            # Bound the external TLS probe at 8s: an unbounded child can stall the
            # caller's 30s window even though every socket op is already bounded.
            $pythonExe = $null
            try { $pythonExe = (Get-Command python.exe -ErrorAction Stop).Source } catch { $pythonExe = 'python' }
            $watchArgText = (@($watchArguments) | ForEach-Object { '"' + ([string]$_).Replace('"', '\"') + '"' }) -join ' '
            $watchPsi = [Diagnostics.ProcessStartInfo]::new($pythonExe, $watchArgText)
            $watchPsi.UseShellExecute = $false
            $watchPsi.RedirectStandardOutput = $true
            $watchPsi.CreateNoWindow = $true
            $watchProc = [Diagnostics.Process]::Start($watchPsi)
            if ($watchProc.WaitForExit(8000)) {
                $watchOutput = @($watchProc.StandardOutput.ReadToEnd() -split "`r?`n" | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
                $watchExit = $watchProc.ExitCode
            } else {
                try { $watchProc.Kill() } catch { }
                $watchExit = 3
                $watchOutput = @()
            }
            $cert = if ($watchOutput.Count -gt 0) { ($watchOutput -join "`n") | ConvertFrom-Json } else { $null }
            if ($null -ne $cert -and $null -ne $cert.PSObject.Properties['issuer']) {
                $renewal = if ($cert.lastRenewalObservedAtUtc) { $cert.lastRenewalObservedAtUtc } else { 'unknown' }
                $certificateText = "issuer=`"$($cert.issuer)`" expiresAtUtc=$($cert.expiresAtUtc) remainingDays=$($cert.remainingDays) lastRenewalObservedAtUtc=$renewal certificateIssuedAtUtc=$($cert.validFromUtc) tlsWatch=$($cert.level) reasonCode=$($cert.reasonCode) renewalStatus=$($cert.renewalStatus)"
            } else { $certificateText = 'issuer=unknown expiresAtUtc=unknown remainingDays=unknown lastRenewalObservedAtUtc=unknown tlsWatch=UNKNOWN reasonCode=TLS_OBSERVATION_UNAVAILABLE' }
        } catch {
            $watchExit = 3
            $certificateText = 'issuer=unknown expiresAtUtc=unknown remainingDays=unknown lastRenewalObservedAtUtc=unknown tlsWatch=UNKNOWN reasonCode=TLS_OBSERVATION_UNAVAILABLE'
        }
    }
    Write-OptionalHttpsResult "installed=$($installed.ToString().ToLowerInvariant()) enabled=$($enabled.ToString().ToLowerInvariant()) listener=$listenerState port=$HttpsPort httpsDefault=$autoText redirect=$autoText automaticHttps=$autoText automaticRenewal=$autoText $certificateText"
    $configuredOptIn = Test-HttpsOptIn
    if ($null -eq [Environment]::GetEnvironmentVariable('AWX_OPTIONAL_HTTPS_ENABLED', 'Process')) {
        $userOptIn = [Environment]::GetEnvironmentVariable('AWX_OPTIONAL_HTTPS_ENABLED', 'User')
        if ($null -ne $userOptIn) { $configuredOptIn = $userOptIn.Trim().ToLowerInvariant() -in @('true','1','yes','y','on') }
    }
    if ($CheckCertificate -and $configuredOptIn -and $watchExit -ge 2) { exit $watchExit }
}

function Show-HttpsRecoveryPlan {
    param($Paths)
    # Inspection only. Never issues, edits config, reloads or restarts Caddy.
    $rateLimited = $false
    $fallbackSeen = $false
    if (Test-Path -LiteralPath $Paths.logDirectory -PathType Container) {
        foreach ($log in @(Get-ChildItem -LiteralPath $Paths.logDirectory -File -Filter '*.log')) {
            $tail = (Get-Content -LiteralPath $log.FullName -Tail 500) -join "`n"
            if ($tail -match '(?i)rateLimited|rate.limit|too many certificates') { $rateLimited = $true }
            if ($tail -match '(?i)zerossl') { $fallbackSeen = $true }
        }
    }
    $reason = if ($rateLimited) { 'ACME_RATE_LIMITED_CHECK_ZEROSSL' } else { 'ACME_LOG_REVIEW_REQUIRED' }
    Write-OptionalHttpsResult "recoveryStage=1 reasonCode=$reason logDirectory=`"$($Paths.logDirectory)`" action=inspect-local-acme-error-original"
    Write-OptionalHttpsResult "recoveryStage=2 reasonCode=ZEROSSL_FALLBACK_CHECK fallbackMentionObserved=$($fallbackSeen.ToString().ToLowerInvariant()) action=confirm-issuer-and-issuance-result-in-log noIssuance=true"
    Write-OptionalHttpsResult 'recoveryStage=3 reasonCode=MANUAL_BACKUP_TEMPORARY command=powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/domain_optional_https.ps1 -ManualCert -BackupPemDirectory <existing-backup-directory> -ReplaceExisting; install-only; controlled-restart-requires-separate-authority'
}

function Start-OptionalHttps {
    param($Paths)

    $script:operationStage = "start-opt-in"
    if (-not (Test-HttpsOptIn)) {
        Write-OptionalHttpsResult "started=false classification=explicit-opt-in-required env=AWX_OPTIONAL_HTTPS_ENABLED switch=EnableHttps httpsDefault=false redirect=false"
        exit 2
    }
    foreach ($requiredPath in (Get-RequiredInstallFiles -Paths $Paths)) {
        if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
            Throw-KnownFailure "certificate_installation_incomplete"
        }
    }
    Invoke-CaddyValidation -Executable $Paths.caddyPath -ConfigPath $Paths.configPath
    $autoText = ((Get-InstalledHttpsMode -Paths $Paths) -eq "auto").ToString().ToLowerInvariant()

    $existingProcess = Get-ManagedCaddyProcess -Paths $Paths
    if ($null -ne $existingProcess) {
        Write-OptionalHttpsResult "started=true reused=true pid=$($existingProcess.Id) port=$HttpsPort redirect=$autoText automaticHttps=$autoText"
        return
    }
    if (@(Get-PortListeners).Count -gt 0) {
        Throw-KnownFailure "https_port_conflict"
    }

    $quotedConfig = '"' + $Paths.configPath.Replace('"', '\"') + '"'
    Set-RestrictedDirectory -Path $Paths.logDirectory
    $process = Start-Process `
        -FilePath $Paths.caddyPath `
        -ArgumentList @("run", "--config", $quotedConfig, "--adapter", "caddyfile") `
        -WorkingDirectory $Paths.installDirectory `
        -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $Paths.logDirectory 'caddy.stdout.log') `
        -RedirectStandardError (Join-Path $Paths.logDirectory 'caddy.stderr.log') `
        -PassThru
    [System.IO.File]::WriteAllText($Paths.pidPath, [string]$process.Id, [System.Text.Encoding]::ASCII)
    Set-RestrictedFile -Path $Paths.pidPath

    $ready = $false
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        Start-Sleep -Milliseconds 250
        $process.Refresh()
        if ($process.HasExited) {
            break
        }
        if (@((Get-PortListeners) | Where-Object { $_.OwningProcess -eq $process.Id }).Count -gt 0) {
            $ready = $true
            break
        }
    }
    if (-not $ready) {
        if (-not $process.HasExited) {
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        }
        Throw-KnownFailure "caddy_start_failed"
    }
    Write-OptionalHttpsResult "started=true reused=false pid=$($process.Id) port=$HttpsPort redirect=$autoText automaticHttps=$autoText"
}

function Stop-OptionalHttps {
    param($Paths)

    $process = Get-ManagedCaddyProcess -Paths $Paths
    if ($null -eq $process) {
        if (Test-Path -LiteralPath $Paths.pidPath -PathType Leaf) {
            Remove-Item -LiteralPath $Paths.pidPath -Force -ErrorAction SilentlyContinue
        }
        Write-OptionalHttpsResult "stopped=true alreadyStopped=true port=$HttpsPort"
        return
    }
    Stop-Process -Id $process.Id -Force
    $process.WaitForExit(5000) | Out-Null
    if (Test-Path -LiteralPath $Paths.pidPath -PathType Leaf) {
        Remove-Item -LiteralPath $Paths.pidPath -Force -ErrorAction SilentlyContinue
    }
    Write-OptionalHttpsResult "stopped=true alreadyStopped=false pid=$($process.Id) port=$HttpsPort"
}

$knownReasons = @(
    "invalid_domain",
    "backend_must_be_loopback_host_port",
    "invalid_backend_port",
    "local_app_data_missing",
    "runtime_root_inside_worktree",
    "acl_restriction_failed",
    "certificate_pem_missing",
    "certificate_pem_invalid",
    "ca_bundle_certificate_missing",
    "ca_bundle_certificate_invalid",
    "bundle_entry_size_invalid",
    "bundle_entry_contains_nul",
    "bundle_missing",
    "unexpected_bundle_entries",
    "certificate_domain_mismatch",
    "certificate_not_yet_valid",
    "certificate_expired",
    "private_key_pem_invalid",
    "caddy_path_contains_quote",
    "caddy_executable_missing",
    "caddy_validation_failed",
    "certificate_already_installed_use_replace",
    "certificate_installation_incomplete",
    "config_already_installed_use_replace",
    "manual_cert_requires_bundle",
    "manual_certificate_source_ambiguous",
    "backup_pem_incomplete",
    "bundle_requires_manual_cert",
    "invalid_acme_email",
    "https_port_conflict",
    "caddy_start_failed"
)

try {
    Assert-Domain -Value $Domain
    Assert-BackendAddress -Value $BackendAddress
    $paths = Resolve-OperatorPaths

    switch ($Mode) {
        "install" {
            if ($ManualCert) {
                if ([string]::IsNullOrWhiteSpace($BundlePath) -and [string]::IsNullOrWhiteSpace($BackupPemDirectory)) {
                    Throw-KnownFailure "manual_cert_requires_bundle"
                }
                Install-CertificateBundle -Paths $paths
            } else {
                if (-not [string]::IsNullOrWhiteSpace($BundlePath) -or -not [string]::IsNullOrWhiteSpace($BackupPemDirectory)) {
                    Throw-KnownFailure "bundle_requires_manual_cert"
                }
                Install-AutoHttps -Paths $paths
            }
        }
        "validate" {
            Validate-InstalledConfiguration -Paths $paths
        }
        "start" {
            Start-OptionalHttps -Paths $paths
        }
        "stop" {
            Stop-OptionalHttps -Paths $paths
        }
        "status" {
            Show-OptionalHttpsStatus -Paths $paths
        }
        "recovery" {
            Show-HttpsRecoveryPlan -Paths $paths
        }
    }
    exit 0
} catch {
    $message = $_.Exception.Message
    $reason = if ($knownReasons -contains $message) { $message } else { $_.Exception.GetType().Name }
    $innerType = if ($null -ne $_.Exception.InnerException) { $_.Exception.InnerException.GetType().Name } else { "none" }
    $autoText = "false"
    try {
        if (Get-Variable -Name paths -ErrorAction SilentlyContinue) {
            if ($null -ne $paths) {
                $autoText = ((Get-InstalledHttpsMode -Paths $paths) -eq "auto").ToString().ToLowerInvariant()
            }
        }
    } catch {
    }
    Write-OptionalHttpsResult "success=false mode=$Mode stage=$script:operationStage classification=$reason innerType=$innerType httpsDefault=$autoText redirect=$autoText automaticHttps=$autoText"
    exit 1
}
