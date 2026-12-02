# run_all_tests.ps1 - prl-10 lane (PORT-AWARE-RELOAD-CONTRACT D10)
# Sequential runner for scripts\port_reload\tests\*_tests.ps1.
# - Runs every existing lane test file (mock/temp-port only; zero live-server contact).
# - Lane test files expected by contract section 2 but not yet present are listed
#   as SKIP_MISSING and are NOT counted as failures.
# - Last line prints TOTAL pass/fail/skip; exit 0 when fail==0 else exit 1.
# - -SelfTest verifies the aggregation itself against fake *_tests.ps1 files in a
#   temp folder (PASS+FAIL+SKIP counting, missing-lane tolerance, runner-file
#   exclusion). SelfTest never touches the real tests dir.
# PowerShell 5.1.
[CmdletBinding()]
param(
    [switch]$SelfTest,
    [string]$TestsDir = ''
)

$ErrorActionPreference = 'Stop'

# Lane test files per contract section 2 (D01-D09). Missing => SKIP_MISSING.
$script:ExpectedLaneTests = @(
    'port_registry_tests.ps1',       # D01
    'port_wait_tests.ps1',           # D02
    'change_classifier_tests.ps1',   # D03
    'orchestrator_tests.ps1',        # D04
    'reload_lock_tests.ps1',         # D05
    'meta_display_lane_tests.ps1',   # D06
    'g2_lane_tests.ps1',             # D07
    'llm_rag_lane_tests.ps1',        # D08
    'post_reload_verify_tests.ps1'   # D09
)

function Invoke-PrlTestDir {
    param(
        [Parameter(Mandatory=$true)][string]$Dir,
        [string[]]$Expected = @()
    )
    $rows = @()
    $existing = @()
    if (Test-Path -LiteralPath $Dir) {
        # Exclude this runner itself: 'run_all_tests.ps1' also matches *_tests.ps1.
        $existing = @(Get-ChildItem -LiteralPath $Dir -File -Filter '*_tests.ps1' |
            Where-Object { $_.Name -ne 'run_all_tests.ps1' } | Sort-Object Name)
    }
    foreach ($f in $existing) {
        $sw = [Diagnostics.Stopwatch]::StartNew()
        $out = @(& powershell -NoProfile -ExecutionPolicy Bypass -File $f.FullName 2>&1)
        $code = $LASTEXITCODE
        $sw.Stop()
        $rows += [pscustomobject]@{
            file   = $f.Name
            status = $(if ($code -eq 0) { 'PASS' } else { 'FAIL' })
            exit   = $code
            ms     = $sw.ElapsedMilliseconds
            output = $out
        }
    }
    $names = @($existing | ForEach-Object { $_.Name })
    foreach ($e in ($Expected | Sort-Object)) {
        if ($names -notcontains $e) {
            $rows += [pscustomobject]@{ file=$e; status='SKIP_MISSING'; exit=$null; ms=0; output=@() }
        }
    }
    return $rows
}

function Get-PrlSummary($rows) {
    $pass = @($rows | Where-Object { $_.status -eq 'PASS' }).Count
    $fail = @($rows | Where-Object { $_.status -eq 'FAIL' }).Count
    $skip = @($rows | Where-Object { $_.status -eq 'SKIP_MISSING' }).Count
    return [pscustomobject]@{ pass=$pass; fail=$fail; skip=$skip; ok=($fail -eq 0) }
}

function Write-PrlRows($rows) {
    foreach ($r in ($rows | Sort-Object file)) {
        if ($r.status -eq 'FAIL') {
            Write-Host ("{0} : FAIL (exit {1})" -f $r.file, $r.exit)
            foreach ($line in @($r.output | Select-Object -Last 15)) { Write-Host ("    | {0}" -f $line) }
        } elseif ($r.status -eq 'SKIP_MISSING') {
            Write-Host ("{0} : SKIP_MISSING" -f $r.file)
        } else {
            Write-Host ("{0} : PASS (exit 0, {1}ms)" -f $r.file, $r.ms)
        }
    }
}

function Invoke-PrlSelfTest {
    $tmpRoot = Join-Path $env:TEMP ('prl10-selftest-' + [guid]::NewGuid().ToString('N'))
    function ST([string]$name, [bool]$cond, [string]$detail) {
        if ($cond) { $script:stPass++; Write-Host "SELFTEST PASS $name" }
        else { $script:stFail++; Write-Host "SELFTEST FAIL $name :: $detail" }
    }
    $script:stPass = 0; $script:stFail = 0
    try {
        $d1 = Join-Path $tmpRoot 'case1'
        $d2 = Join-Path $tmpRoot 'case2'
        New-Item -ItemType Directory -Force -Path $d1, $d2 | Out-Null

        [IO.File]::WriteAllText((Join-Path $d1 'a_pass_tests.ps1'), "Write-Output 'fake ok'; exit 0`n")
        [IO.File]::WriteAllText((Join-Path $d1 'b_fail_tests.ps1'), "Write-Output 'fake bad'; exit 3`n")
        # Case2: pass + an extra file that must be ignored by the *_tests.ps1 glob
        # exclusion (a copy of the runner name) + one expected-missing lane.
        [IO.File]::WriteAllText((Join-Path $d2 'a_pass_tests.ps1'), "Write-Output 'fake ok'; exit 0`n")
        [IO.File]::WriteAllText((Join-Path $d2 'run_all_tests.ps1'), "exit 9`n")

        $r1 = Invoke-PrlTestDir -Dir $d1 -Expected @('a_pass_tests.ps1','b_fail_tests.ps1','c_missing_tests.ps1')
        $s1 = Get-PrlSummary $r1
        ST 'case1-totals' ($s1.pass -eq 1 -and $s1.fail -eq 1 -and $s1.skip -eq 1) ("pass={0} fail={1} skip={2}" -f $s1.pass,$s1.fail,$s1.skip)
        ST 'case1-not-ok' (-not $s1.ok) 'fail count must make the run not-ok'
        $bRow = @($r1 | Where-Object { $_.file -eq 'b_fail_tests.ps1' })[0]
        ST 'case1-fail-exit-code' ($bRow.exit -eq 3) ("exit={0}" -f $bRow.exit)

        $r2 = Invoke-PrlTestDir -Dir $d2 -Expected @('a_pass_tests.ps1','z_missing_tests.ps1')
        $s2 = Get-PrlSummary $r2
        ST 'case2-missing-not-fail' ($s2.pass -eq 1 -and $s2.fail -eq 0 -and $s2.skip -eq 1 -and $s2.ok) ("pass={0} fail={1} skip={2} ok={3}" -f $s2.pass,$s2.fail,$s2.skip,$s2.ok)
        ST 'case2-runner-excluded' (@($r2 | Where-Object { $_.file -eq 'run_all_tests.ps1' }).Count -eq 0) 'runner file must be excluded from *_tests.ps1 glob'
        $nonexist = Join-Path $tmpRoot 'no-such-dir'
        $r3 = Invoke-PrlTestDir -Dir $nonexist -Expected @('a_pass_tests.ps1')
        $s3 = Get-PrlSummary $r3
        ST 'case3-missing-dir-all-skip' ($s3.skip -eq 1 -and $s3.ok) ("skip={0} ok={1}" -f $s3.skip,$s3.ok)
    } finally {
        if (Test-Path -LiteralPath $tmpRoot) { Remove-Item -LiteralPath $tmpRoot -Recurse -Force -ErrorAction SilentlyContinue }
    }
    Write-Host ("SELFTEST TOTAL pass={0} fail={1}" -f $script:stPass, $script:stFail)
    if ($script:stFail -gt 0) { exit 1 } else { exit 0 }
}

if ($SelfTest) { Invoke-PrlSelfTest }

if ([string]::IsNullOrWhiteSpace($TestsDir)) { $TestsDir = $PSScriptRoot }
Write-Host "=== port-aware-reload lane tests ($TestsDir) ==="
$rows = Invoke-PrlTestDir -Dir $TestsDir -Expected $script:ExpectedLaneTests
Write-PrlRows $rows
$sum = Get-PrlSummary $rows
Write-Host ("TOTAL pass={0} fail={1} skip={2}" -f $sum.pass, $sum.fail, $sum.skip)
Write-Host ("RESULT: {0}" -f $(if ($sum.ok) { 'OK' } else { 'FAIL' }))
if ($sum.ok) { exit 0 } else { exit 1 }
