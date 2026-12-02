<#
.SYNOPSIS
  G2 dev-mode registration guard (READ-ONLY).

  Verifies the one-time Even developer-account prerequisites that must pass
  before the Even Hub SDK can attach to real G2 glasses. Without them only
  the simulator renders. Maps every failure to a REG-n step in
  docs/kb/g2-devmode-registration-checklist-2026-11-03.md.

  NEVER reads or prints credential values. Only file existence, CLI exit
  codes, and the numeric `role` from `evenhub self-check --json` are used.

.PARAMETER DevPort
  Optional. When set (>0) also verifies the dev-server connect prerequisite:
  an enabled inbound firewall Allow rule covering this TCP port (REG-5).

.PARAMETER QrUrl
  Optional. When set, verifies the QR payload URL is non-loopback http(s)
  (REG-5). 127.0.0.1/localhost/::1 is unreachable from the phone.

.PARAMETER CliName
  Optional. CLI binary name/path override (default: evenhub, fallback: eh).

.PARAMETER Json
  Emit a machine-readable JSON summary line after the check lines.

.EXIT CODES
  0 = all required checks PASS (WARN allowed). >0 = count of failed checks.

.OUTPUT lines
  PASS|FAIL|WARN|SKIP <check-id> <name> :: <detail> [:: step REG-n]
#>
[CmdletBinding()]
param(
  [int]$DevPort = 0,
  [string]$QrUrl = '',
  [string]$CliName = '',
  [switch]$Json
)

$ErrorActionPreference = 'Continue'
$DocRef = 'docs/kb/g2-devmode-registration-checklist-2026-11-03.md'
$results = New-Object System.Collections.Generic.List[object]

function Add-Result([string]$Id, [string]$Name, [string]$Status, [string]$Detail, [string]$Step) {
  $line = "$Status $Id $Name :: $Detail"
  if ($Step) { $line += " :: step $Step ($DocRef)" }
  Write-Output $line
  $script:results.Add([pscustomobject]@{ id = $Id; name = $Name; status = $Status; detail = $Detail; step = $Step })
}

# --- G2-ENV-1: Node.js version floor (CLI needs 20.17+ / 22.13+ / 23.5+) ---
$nodeCmd = Get-Command node -ErrorAction SilentlyContinue
if (-not $nodeCmd) {
  Add-Result 'G2-ENV-1' 'node-runtime' 'FAIL' 'node not on PATH' 'REG-1'
} else {
  $vraw = (& node --version 2>$null)
  if ($vraw -match 'v?(\d+)\.(\d+)') {
    $major = [int]$Matches[1]; $minor = [int]$Matches[2]
    $okFloor = ($major -eq 20 -and $minor -ge 17) -or ($major -eq 22 -and $minor -ge 13) -or ($major -eq 23 -and $minor -ge 5) -or ($major -ge 24)
    if ($okFloor) { Add-Result 'G2-ENV-1' 'node-runtime' 'PASS' "node $($vraw.Trim())" '' }
    elseif ($major -eq 21) { Add-Result 'G2-ENV-1' 'node-runtime' 'WARN' "node $($vraw.Trim()) not in documented floors (20.17+/22.13+/23.5+)" '' }
    else { Add-Result 'G2-ENV-1' 'node-runtime' 'FAIL' "node $($vraw.Trim()) below floor (20.17+/22.13+/23.5+)" 'REG-1' }
  } else {
    Add-Result 'G2-ENV-1' 'node-runtime' 'WARN' "node present but version unparsed: $vraw" ''
  }
}

# --- G2-CLI-2: evenhub CLI present + version ---
$cli = $null
if ($CliName) { $cli = Get-Command $CliName -ErrorAction SilentlyContinue }
if (-not $cli) { $cli = Get-Command evenhub -ErrorAction SilentlyContinue }
if (-not $cli) { $cli = Get-Command eh -ErrorAction SilentlyContinue }
$cliExe = $null
if ($cli) { $cliExe = $cli.Source }
if (-not $cliExe) {
  Add-Result 'G2-CLI-2' 'evenhub-cli' 'FAIL' 'evenhub/eh not on PATH (npm i -g @evenrealities/evenhub-cli)' 'REG-2'
} else {
  $ver = (& $cliExe --version 2>$null | Select-Object -First 1)
  if ($LASTEXITCODE -eq 0 -and $ver) {
    Add-Result 'G2-CLI-2' 'evenhub-cli' 'PASS' "cli=$cliExe version=$($ver.Trim())" ''
  } else {
    Add-Result 'G2-CLI-2' 'evenhub-cli' 'WARN' "cli=$cliExe but --version failed/unparsed" ''
  }
}

# --- G2-CRED-3: credentials.yaml exists (existence only, never read) ---
if ($env:XDG_CONFIG_HOME) { $cfgDir = Join-Path $env:XDG_CONFIG_HOME 'evenhub' }
elseif ($env:APPDATA)   { $cfgDir = Join-Path $env:APPDATA 'evenhub' }
else                    { $cfgDir = Join-Path $HOME '.config\evenhub' }
$credPath = Join-Path $cfgDir 'credentials.yaml'
$credExists = Test-Path -LiteralPath $credPath
if ($credExists) {
  Add-Result 'G2-CRED-3' 'credentials-file' 'PASS' "present: $credPath (existence only; contents never read)" ''
} else {
  Add-Result 'G2-CRED-3' 'credentials-file' 'FAIL' "missing: $credPath -> run 'evenhub login' once (interactive)" 'REG-3'
}

# --- G2-AUTH-4: developer role via self-check (no secrets printed) ---
if (-not $cliExe) {
  Add-Result 'G2-AUTH-4' 'developer-role' 'SKIP' 'no CLI to run self-check' ''
} elseif (-not $credExists) {
  Add-Result 'G2-AUTH-4' 'developer-role' 'SKIP' 'no local credentials; self-check would exit 2' ''
} else {
  $raw = (& $cliExe self-check --json 2>$null | Out-String)
  $ec = $LASTEXITCODE
  if ($ec -ne 0) {
    Add-Result 'G2-AUTH-4' 'developer-role' 'FAIL' "self-check exit $ec (missing/rejected/expired credentials) -> 'evenhub login'" 'REG-3'
  } else {
    $j = $null
    try { $j = $raw | ConvertFrom-Json -ErrorAction Stop } catch {}
    if (-not $j) {
      Add-Result 'G2-AUTH-4' 'developer-role' 'FAIL' 'self-check output unparseable' 'REG-3'
    } elseif ($j.PSObject.Properties['ok'] -and -not $j.ok) {
      Add-Result 'G2-AUTH-4' 'developer-role' 'FAIL' 'self-check ok=false (re-login required)' 'REG-3'
    } else {
      $role = -1
      if ($j.PSObject.Properties['role']) { $role = [int]$j.role }
      if ($role -ge 1) {
        Add-Result 'G2-AUTH-4' 'developer-role' 'PASS' "role=$role (1=developer,42=admin; account+email never printed)" ''
      } else {
        Add-Result 'G2-AUTH-4' 'developer-role' 'FAIL' "role=$role (0=normal user) -> sign in hub.evenrealities.com/login with the phone-app account, force-quit app" 'REG-4'
      }
    }
  }
}

# --- G2-NET-5: dev-port inbound allow rule (only when -DevPort given) ---
# Test hook: AWX_G2CHECK_FW_SPECS = comma list of LocalPort specs treated as
# enabled inbound Allow TCP rules, replacing live firewall enumeration.
function Test-PortSpecMatch([string]$Spec, [int]$Port) {
  foreach ($tok in ($Spec -split ',')) {
    $t = $tok.Trim()
    if ($t -eq 'Any' -or $t -eq "$Port") { return $true }
    if ($t -match '^\d+-\d+$') { $a,$b = $t -split '-'; if ($Port -ge [int]$a -and $Port -le [int]$b) { return $true } }
  }
  return $false
}
if ($DevPort -gt 0) {
  $listeners = @(Get-NetTCPConnection -State Listen -LocalPort $DevPort -ErrorAction SilentlyContinue)
  $openBind = @($listeners | Where-Object { $_.LocalAddress -in '0.0.0.0','::' })
  if ($listeners.Count -eq 0) {
    Add-Result 'G2-NET-5' 'devport-listener' 'WARN' "nothing listening on :$DevPort yet (start dev server before QR scan)" ''
  } elseif ($openBind.Count -eq 0) {
    Add-Result 'G2-NET-5' 'devport-listener' 'WARN' ":$DevPort listens on loopback only -> phone unreachable; bind 0.0.0.0 or LAN IP" ''
  }
  $allowFound = $false; $enumOk = $true
  if ($env:AWX_G2CHECK_FW_SPECS) {
    foreach ($s in ($env:AWX_G2CHECK_FW_SPECS -split ';')) { if (Test-PortSpecMatch $s $DevPort) { $allowFound = $true; break } }
  } else {
    try {
      $filters = Get-NetFirewallPortFilter -ErrorAction Stop | Where-Object { $_.Protocol -in 'TCP','Any' }
      foreach ($f in $filters) {
        $spec = $f.LocalPort
        if (-not $spec) { continue }
        if (-not (Test-PortSpecMatch $spec $DevPort)) { continue }
        $rule = $f | Get-NetFirewallRule -ErrorAction SilentlyContinue
        if ($rule -and $rule.Enabled -eq 'True' -and $rule.Direction -eq 'Inbound' -and $rule.Action -eq 'Allow') { $allowFound = $true; break }
      }
    } catch { $enumOk = $false }
  }
  if (-not $enumOk) {
    Add-Result 'G2-NET-5' 'firewall-inbound' 'WARN' "firewall enum failed; cannot prove inbound allow for :$DevPort" ''
  } elseif ($allowFound) {
    Add-Result 'G2-NET-5' 'firewall-inbound' 'PASS' "enabled inbound Allow rule covers TCP :$DevPort" ''
  } else {
    Add-Result 'G2-NET-5' 'firewall-inbound' 'FAIL' "no enabled inbound Allow rule for TCP :$DevPort -> USER_STEP New-NetFirewallRule (see checklist REG-5)" 'REG-5'
  }
}

# --- G2-NET-6: QR URL non-loopback (only when -QrUrl given) ---
if ($QrUrl) {
  $u = $null
  try { $u = [Uri]$QrUrl } catch {}
  if (-not $u -or $u.Scheme -notin 'http','https') {
    Add-Result 'G2-NET-6' 'qr-url' 'FAIL' "unparseable/non-http(s) URL: $QrUrl" 'REG-5'
  } elseif ($u.Host -in '127.0.0.1','localhost','::1' -or $u.Host -like '127.*') {
    Add-Result 'G2-NET-6' 'qr-url' 'FAIL' "loopback host $($u.Host) is unreachable from the phone -> use LAN/tailnet/public URL" 'REG-5'
  } else {
    Add-Result 'G2-NET-6' 'qr-url' 'PASS' "non-loopback host $($u.Host)" ''
  }
}

$fails = @($results | Where-Object { $_.Status -eq 'FAIL' })
if ($Json) {
  $summary = [pscustomobject]@{
    ok = ($fails.Count -eq 0)
    failCount = $fails.Count
    failSteps = @($fails | ForEach-Object { $_.step } | Where-Object { $_ })
    checks = $results
  }
  Write-Output ($summary | ConvertTo-Json -Depth 4 -Compress)
}
Write-Output "RESULT: $($fails.Count) FAIL / $($results.Count) checks (doc: $DocRef)"
exit $fails.Count
