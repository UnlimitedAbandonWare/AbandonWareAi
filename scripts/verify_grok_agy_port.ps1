#Requires -Version 5.1
<#
.SYNOPSIS
  verify_grok_agy_port.ps1 - Windows PowerShell 5.1 verifier for the
  Grok CLI <- Antigravity port (w20).

.DESCRIPTION
  Steps:
    1. Run the E2E unittest harness:
       - default : python -B -m unittest scripts.test_grok_agy_port_e2e
       - strict  : python -B scripts/test_grok_agy_port_e2e.py --strict-complete
    2. Run `grok inspect --json` at the repo root and assert discovery:
       parse ok, grokVersion present, and the agy workflow hook + at least one
       agy agent and agy skill are visible to Grok CLI.
    3. (-Audit only) print the JSON audit report (deliverables + ~/.grok drift).

  -Quick           : steps 1+2 only (the CI gate).
  -StrictComplete  : post-integration mode - all 20 worker deliverables must
                     exist, validate and pass (plus ~/.grok install complete).
  -SkipWorkerTests : strict mode without re-running sibling unit tests.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts/verify_grok_agy_port.ps1 -Quick
#>
[CmdletBinding()]
param(
    [switch]$Quick,
    [switch]$StrictComplete,
    [switch]$SkipWorkerTests,
    [switch]$Audit,
    [int]$GrokTimeoutSec = 120
)

$ErrorActionPreference = 'Continue'
$script:Failures = 0

function Write-Step([string]$name, [bool]$ok, [string]$detail) {
    $tag = if ($ok) { 'PASS' } else { 'FAIL'; $script:Failures += 1 }
    Write-Host ("[VERIFY] {0} {1} - {2}" -f $tag, $name, $detail)
}

# --- locate repo root -------------------------------------------------------
$scriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$root = Split-Path -Parent $scriptDir
Set-Location -LiteralPath $root
Write-Host ("[VERIFY] repo root: {0}" -f $root)

# --- locate python ----------------------------------------------------------
$python = $null
foreach ($candidate in @('python.exe', 'python')) {
    $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
    if ($cmd) { $python = $cmd.Source; break }
}
if (-not $python) {
    Write-Step 'python' $false 'python not found on PATH'
    Write-Host '[VERIFY] RESULT: FAIL'
    exit 1
}
Write-Host ("[VERIFY] python: {0}" -f $python)

# --- step 1: unit tests -----------------------------------------------------
if ($StrictComplete) {
    $testArgs = @('-B', (Join-Path $scriptDir 'test_grok_agy_port_e2e.py'), '--strict-complete')
    if ($SkipWorkerTests) { $testArgs += '--no-worker-tests' }
    $testLabel = 'unittest(strict-complete)'
} else {
    $testArgs = @('-B', '-m', 'unittest', 'scripts.test_grok_agy_port_e2e')
    $testLabel = 'unittest(standalone)'
}
Write-Host ("[VERIFY] run: {0} {1}" -f $python, ($testArgs -join ' '))
$testOut = & $python @testArgs 2>&1 | Out-String
$testRc = $LASTEXITCODE
$tail = ($testOut -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -Last 3) -join ' | '
Write-Step $testLabel ($testRc -eq 0) ("exit={0} :: {1}" -f $testRc, $tail)
if ($testRc -ne 0 -and $testOut) { Write-Host $testOut }

# --- step 2: grok inspect --json --------------------------------------------
$grokExe = $null
$g = Get-Command 'grok' -ErrorAction SilentlyContinue
if ($g) { $grokExe = $g.Source }
elseif (Test-Path (Join-Path $env:USERPROFILE '.grok\bin\grok.exe')) {
    $grokExe = Join-Path $env:USERPROFILE '.grok\bin\grok.exe'
}
if (-not $grokExe) {
    Write-Step 'grok-inspect' $false 'grok executable not found'
} else {
    Write-Host ("[VERIFY] grok: {0}" -f $grokExe)
    $tmpOut = [System.IO.Path]::GetTempFileName()
    $tmpErr = [System.IO.Path]::GetTempFileName()
    $proc = $null
    try {
        $proc = Start-Process -FilePath $grokExe `
            -ArgumentList @('inspect', '--json') `
            -WorkingDirectory $root `
            -NoNewWindow `
            -RedirectStandardOutput $tmpOut `
            -RedirectStandardError $tmpErr `
            -PassThru
        if (-not $proc.WaitForExit($GrokTimeoutSec * 1000)) {
            try { $proc.Kill() } catch {}
            Write-Step 'grok-inspect' $false ("timeout > {0}s" -f $GrokTimeoutSec)
        } else {
            $jsonText = ([System.IO.File]::ReadAllText($tmpOut, [System.Text.UTF8Encoding]::new($false))).Trim()
            $data = $null
            try { $data = $jsonText | ConvertFrom-Json -ErrorAction Stop } catch {}
            if (-not $data -or -not $data.grokVersion) {
                Write-Step 'grok-inspect' $false 'output not JSON / missing grokVersion'
            } else {
                $hooks  = @($data.hooks   | Where-Object { $_.target -match 'grok_agy_hook' })
                $agents = @($data.agents  | Where-Object { $_.name -match '^agy-' })
                $skills = @($data.skills  | Where-Object { $_.name -match '^agy-' })
                $mcps   = @($data.mcpServers | Where-Object { -not $_.disabled } | ForEach-Object { $_.name })
                $warnings = @($data.configWarnings | Where-Object { $_ })
                $hasFleet = ('agy_fleet' -in $mcps) -and ('devin_sub' -in $mcps)
                $ok = ($hooks.Count -ge 1) -and ($agents.Count -ge 1) -and ($skills.Count -ge 1) -and $hasFleet -and ($warnings.Count -eq 0)
                Write-Step 'grok-inspect' $ok (
                    "version={0} trusted={1} agyHooks={2} agyAgents={3} agySkills={4} totalSkills={5} fleetMcps={6} warnings={7}" -f
                    $data.grokVersion, $data.projectTrusted, $hooks.Count, $agents.Count,
                    $skills.Count, @($data.skills).Count, $hasFleet, $warnings.Count)
            }
        }
    } finally {
        Remove-Item -LiteralPath $tmpOut, $tmpErr -Force -ErrorAction SilentlyContinue
    }
}

# --- step 3: optional audit JSON --------------------------------------------
if ($Audit -and -not $Quick) {
    Write-Host '[VERIFY] audit report:'
    & $python '-B' (Join-Path $scriptDir 'test_grok_agy_port_e2e.py') '--audit' 2>$null
}

if ($script:Failures -eq 0) {
    Write-Host '[VERIFY] RESULT: PASS'
    exit 0
}
Write-Host ("[VERIFY] RESULT: FAIL ({0} failing step(s))" -f $script:Failures)
exit 1
