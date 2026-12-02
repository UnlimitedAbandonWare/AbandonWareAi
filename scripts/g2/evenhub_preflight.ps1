<#
.SYNOPSIS
  Even Hub upload preflight (READ-ONLY). Prints PASS/FAIL/WARN/INFO table.

.DESCRIPTION
  Validates an Even Hub G2 plugin project against the documented pack/upload
  requirements before `evenhub pack` / `evenhub upload`. Never uploads, never
  logs in, never touches the network, never writes files.

  Sources:
    https://hub.evenrealities.com/docs/ship/packaging
    https://hub.evenrealities.com/docs/ship/app-submission
    https://hub.evenrealities.com/docs/cli/apps
    https://hub.evenrealities.com/docs/cli/builds
    https://hub.evenrealities.com/docs/reference/versioning

.PARAMETER AppDir
  Project directory holding app.json (default: candidate-artifacts\g2-app-261103g2h).

.PARAMETER Manifest
  Manifest file name relative to AppDir (default: app.json).

.PARAMETER BuildDir
  Built output folder name relative to AppDir (default: dist).

.PARAMETER ExpectSdkVer
  Optional SDK version you intend to pass to `evenhub pack --sdk-ver`.
  Preflight compares it against the installed SDK.

.EXIT CODES
  0 = no FAIL rows (WARN/INFO allowed)   1 = at least one FAIL
#>
[CmdletBinding()]
param(
  [string]$AppDir = 'candidate-artifacts\g2-app-261103g2h',
  [string]$Manifest = 'app.json',
  [string]$BuildDir = 'dist',
  [string]$ExpectSdkVer = ''
)

$ErrorActionPreference = 'Stop'
$rows = New-Object System.Collections.Generic.List[object]
function Add-Row([string]$Check, [string]$Result, [string]$Detail) {
  $rows.Add([pscustomobject]@{ Check = $Check; Result = $Result; Detail = $Detail })
}
function Fail([string]$Check, [string]$Detail) { Add-Row $Check 'FAIL' $Detail }
function Pass([string]$Check, [string]$Detail) { Add-Row $Check 'PASS' $Detail }
function Warn([string]$Check, [string]$Detail) { Add-Row $Check 'WARN' $Detail }
function Info([string]$Check, [string]$Detail) { Add-Row $Check 'INFO' $Detail }

$root = (Get-Location).Path
$appPath = Join-Path $root $AppDir
$manifestPath = Join-Path $appPath $Manifest
$buildPath = Join-Path $appPath $BuildDir
$failCount = 0

# ---- 1. manifest exists + parses ----
$app = $null
if (-not (Test-Path -LiteralPath $manifestPath)) {
  Fail 'app.json' "not found: $manifestPath"
} else {
  try {
    $app = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    Pass 'app.json' "parsed: $manifestPath"
  } catch {
    Fail 'app.json' "invalid JSON: $($_.Exception.Message)"
  }
}

if ($null -ne $app) {
  # ---- 2. required fields ----
  # package_id: reverse-domain, >=2 segments, each segment ^[a-z][a-z0-9]*$, no hyphens/underscores
  if ([string]::IsNullOrWhiteSpace($app.package_id)) {
    Fail 'package_id' 'missing'
  } elseif ($app.package_id -notmatch '^[a-z][a-z0-9]*(\.[a-z][a-z0-9]*)+$') {
    Fail 'package_id' "'$($app.package_id)' not reverse-domain lowercase (no hyphens/underscores/uppercase, >=2 segments, each starts with a letter)"
  } else {
    Pass 'package_id' $app.package_id
  }

  if ($app.edition -ne '202601') { Fail 'edition' "expected '202601', got '$($app.edition)'" } else { Pass 'edition' '202601' }

  if ([string]::IsNullOrWhiteSpace($app.name)) {
    Fail 'name' 'missing'
  } else {
    if ($app.name.Length -gt 20) { Fail 'name' "'$($app.name)' is $($app.name.Length) chars (>20)" }
    elseif ($app.name -imatch 'even') { Fail 'name' "'$($app.name)' contains 'even' — auto-rejected as first-party impersonation" }
    else { Pass 'name' "'$($app.name)' ($($app.name.Length) chars)" }
  }

  if ([string]::IsNullOrWhiteSpace($app.version)) {
    Fail 'version' 'missing'
  } elseif ($app.version -notmatch '^\d+\.\d+\.\d+$') {
    Fail 'version' "'$($app.version)' not three-part semver x.y.z (no v-prefix, no pre-release suffix)"
  } else {
    Pass 'version' $app.version
  }

  if ([string]::IsNullOrWhiteSpace($app.min_sdk_version)) {
    Fail 'min_sdk_version' 'missing — required (e.g. "0.0.14"); reviewers check it'
  } elseif ($app.min_sdk_version -notmatch '^\d+\.\d+\.\d+$') {
    Fail 'min_sdk_version' "'$($app.min_sdk_version)' not x.y.z"
  } else {
    Pass 'min_sdk_version' $app.min_sdk_version
  }

  # min_app_version optional (CLI derives it); note only
  if ($null -ne $app.min_app_version) {
    if ($app.min_app_version -notmatch '^\d+\.\d+\.\d+$') {
      Fail 'min_app_version' "'$($app.min_app_version)' not x.y.z"
    } else {
      Info 'min_app_version' "$($app.min_app_version) — CLI stamps higher of this vs SDK floor; declare only to pin stricter"
    }
  } else {
    Info 'min_app_version' 'absent — CLI derives it at pack time (0.1.14+)'
  }

  if ([string]::IsNullOrWhiteSpace($app.entrypoint)) {
    Fail 'entrypoint' 'missing'
  } else {
    $entryFile = Join-Path $buildPath $app.entrypoint
    if (-not (Test-Path -LiteralPath $entryFile)) {
      Fail 'entrypoint' "Entrypoint file not found: $BuildDir/$($app.entrypoint)"
    } else {
      Pass 'entrypoint' "$BuildDir/$($app.entrypoint) exists"
    }
  }

  # ---- 3. permissions shape + whitelist ----
  $allowedPerms = @('network', 'location', 'g2-microphone', 'phone-microphone', 'album', 'camera')
  if ($null -eq $app.permissions) {
    Fail 'permissions' 'missing — required (may be empty array [])'
  } elseif ($app.permissions -isnot [System.Array]) {
    Fail 'permissions' 'must be an array of objects {name,desc[,whitelist]}, not a key-value map'
  } else {
    $permOk = $true
    foreach ($p in $app.permissions) {
      if ($p -isnot [pscustomobject] -or [string]::IsNullOrWhiteSpace($p.name)) {
        Fail 'permissions' "entry is not an object with 'name': $($p | ConvertTo-Json -Compress -Depth 3)"; $permOk = $false; continue
      }
      if ($allowedPerms -notcontains $p.name) {
        Fail "perm:$($p.name)" "unknown permission name (allowed: $($allowedPerms -join ', '))"; $permOk = $false
      }
      if ([string]::IsNullOrWhiteSpace($p.desc) -or $p.desc.Length -lt 1 -or $p.desc.Length -gt 300) {
        Fail "perm:$($p.name)" 'desc required, 1-300 chars'; $permOk = $false
      }
      if ($p.name -eq 'network') {
        if ($null -eq $p.whitelist) {
          Warn 'perm:network' 'whitelist absent — defaults to [] (no hosts allowed)'
        } else {
          foreach ($u in @($p.whitelist)) {
            if ($u -notmatch '^https?://') { Warn 'perm:network' "whitelist entry not http(s) URL: $u" }
            if ($u -match '127\.0\.0\.1|localhost') { Info 'perm:network' "localhost whitelist entry kept for dev: $u (reviewers expect prod hosts)" }
          }
        }
      }
    }
    if ($permOk) { Pass 'permissions' "array of $($app.permissions.Count) object(s) valid" }
  }

  # ---- 4. supported_languages ----
  $allowedLangs = @('en', 'de', 'fr', 'es', 'it', 'zh', 'ja', 'ko')
  if ($null -eq $app.supported_languages -or $app.supported_languages.Count -eq 0) {
    Fail 'supported_languages' 'missing or empty'
  } else {
    $bad = @($app.supported_languages | Where-Object { $allowedLangs -notcontains $_ })
    if ($bad.Count -gt 0) { Fail 'supported_languages' "invalid codes: $($bad -join ', ') (allowed: $($allowedLangs -join ', '))" }
    else { Pass 'supported_languages' ($app.supported_languages -join ', ') }
  }

  # ---- 5. permission usage heuristic (reviewer flags unused permissions) ----
  $srcRoots = @((Join-Path $appPath 'src'), $buildPath) | Where-Object { Test-Path -LiteralPath $_ }
  $code = ''
  foreach ($r in $srcRoots) {
    $code += (Get-ChildItem -LiteralPath $r -Recurse -Include *.js,*.ts,*.html -File -ErrorAction SilentlyContinue |
              Get-Content -Raw -ErrorAction SilentlyContinue) -join "`n"
  }
  if ($code.Length -gt 0) {
    $usageMap = [ordered]@{
      'location'         = 'getAppLocation|startAppLocationUpdates'
      'album'            = 'pickImageFromAlbum'
      'camera'           = 'captureImageFromCamera'
      'g2-microphone'    = 'audioControl\([^)]*Glasses|AudioInputSource\.Glasses'
      'phone-microphone' = 'audioControl\([^)]*Phone|AudioInputSource\.Phone'
      'network'          = 'fetch\(|XMLHttpRequest|WebSocket|EventSource'
    }
    $declared = @($app.permissions | ForEach-Object { $_.name })
    foreach ($k in $usageMap.Keys) {
      $used = $code -match $usageMap[$k]
      $decl = $declared -contains $k
      if ($decl -and -not $used) { Warn 'perm-usage' "declared '$k' but no matching SDK call found in src/dist — reviewers flag unused permissions" }
      if ($used -and -not $decl) { Fail 'perm-usage' "code calls $k API but '$k' not declared in permissions" }
    }
    if ($code -match 'shutDownPageContainer\s*\(\s*0\s*\)') {
      Fail 'exit-mode' 'shutDownPageContainer(0) found — root page must use (1) system dialog; (0) auto-rejected'
    }
    if ($code -match 'shutDownPageContainer\s*\(\s*1\s*\)') {
      Pass 'exit-mode' 'shutDownPageContainer(1) present in code'
    }
  } else {
    Info 'perm-usage' 'no src/dist code scanned — usage check skipped'
  }
}

# ---- 6. build output exists ----
if (-not (Test-Path -LiteralPath $buildPath)) {
  Fail 'build output' "$BuildDir not found under $AppDir — run npm run build first"
} else {
  $n = @(Get-ChildItem -LiteralPath $buildPath -Recurse -File -ErrorAction SilentlyContinue).Count
  if ($n -eq 0) { Fail 'build output' "$BuildDir exists but is empty" }
  else { Pass 'build output' "$BuildDir present ($n files)" }
}

# ---- 7. installed SDK version vs manifest + --sdk-ver intent ----
$sdkPkg = Join-Path $appPath 'node_modules\@evenrealities\even_hub_sdk\package.json'
$installedSdk = $null
if (Test-Path -LiteralPath $sdkPkg) {
  try { $installedSdk = ((Get-Content -LiteralPath $sdkPkg -Raw | ConvertFrom-Json).version) } catch {}
  if ($installedSdk) {
    $hasFloor = ((Get-Content -LiteralPath $sdkPkg -Raw | ConvertFrom-Json).PSObject.Properties.Name -contains 'minAppVersion')
    if ($hasFloor) { Pass 'sdk install' "installed even_hub_sdk $installedSdk (publishes minAppVersion floor)" }
    else { Warn 'sdk install' "installed even_hub_sdk $installedSdk has no minAppVersion field (<0.0.13) — pack falls back to CLI bundled map; verify stamped floor online" }
    if ($app -and $app.min_sdk_version) {
      $iv = [version]$installedSdk; $mv = [version]$app.min_sdk_version
      if ($mv -gt $iv) { Fail 'sdk match' "min_sdk_version $mv exceeds installed SDK $iv — cannot have used newer API" }
      elseif ($mv -lt $iv) { Warn 'sdk match' "min_sdk_version $mv below installed SDK $iv — docs recommend matching installed unless pinning older API set" }
      else { Pass 'sdk match' "min_sdk_version $mv == installed SDK $iv" }
    }
    if ($ExpectSdkVer -ne '') {
      if ($ExpectSdkVer -ne $installedSdk) {
        Warn 'sdk-ver flag' "--sdk-ver $ExpectSdkVer differs from installed $installedSdk — docs: pass the release your project uses"
      } else {
        Pass 'sdk-ver flag' "--sdk-ver $ExpectSdkVer matches installed SDK"
      }
    }
    if ([version]$installedSdk -lt [version]'0.0.16') {
      Info 'sdk latest' "installed $installedSdk < npm latest 0.0.16 (2026-11-04) — consider bump + re-vendor before submit"
    }
  }
} else {
  Warn 'sdk install' "no vendored SDK at $sdkPkg — cannot verify SDK version match"
}

# ---- 8. quick secret-pattern sniff in build output (never bundle keys) ----
if (Test-Path -LiteralPath $buildPath) {
  $hits = Select-String -Path (Join-Path $buildPath '*') -Pattern 'sk-[A-Za-z0-9]{16,}|api[_-]?key["'']?\s*[:=]\s*["''][A-Za-z0-9_-]{20,}|Bearer\s+[A-Za-z0-9._-]{20,}' -List -ErrorAction SilentlyContinue
  if ($hits) { Warn 'secrets' "possible key material in $BuildDir ($(@($hits).Count) file(s)) — published .ehpk contents are extractable by anyone" }
  else { Pass 'secrets' 'no obvious key patterns in build output' }
}

# ---- report ----
$failCount = @($rows | Where-Object Result -eq 'FAIL').Count
$warnCount = @($rows | Where-Object Result -eq 'WARN').Count
$passCount = @($rows | Where-Object Result -eq 'PASS').Count
$infoCount = @($rows | Where-Object Result -eq 'INFO').Count

Write-Host ''
Write-Host "evenhub_preflight — $AppDir (READ-ONLY, no upload/login/network)"
Write-Host ('-' * 78)
$rows | Format-Table -AutoSize @{l='Result';e={$_.Result}}, @{l='Check';e={$_.Check}}, @{l='Detail';e={$_.Detail}} | Out-String -Width 140 | Write-Host
Write-Host "PASS $passCount  WARN $warnCount  FAIL $failCount  INFO $infoCount"
if ($failCount -gt 0) { Write-Host 'VERDICT: FAIL — fix FAIL rows before evenhub pack/upload'; exit 1 }
Write-Host 'VERDICT: PASS — safe to pack (WARN/INFO are advisories)'
exit 0
