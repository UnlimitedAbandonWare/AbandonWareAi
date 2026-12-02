# Add-only regression check: -OutputDir redirects goal-next-auto.latest.json /
# goal-next-auto.status.json / peer-evidence-bus.json away from canonical var\codex-smoke.
# WHY: stale mcp_toolbox evidence must be regenerable into a temp -OutputDir without
# rewriting canonical var\codex-smoke state (wave24 finding).
[CmdletBinding()]
param([string]$Root = '')

$ErrorActionPreference = 'Stop'
$fail = 0

if ([string]::IsNullOrWhiteSpace($Root)) {
    $Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
}
$scriptPath = Join-Path $Root 'scripts\goal_next_auto.ps1'
if (-not (Test-Path -LiteralPath $scriptPath -PathType Leaf)) {
    Write-Host "[FAIL] script missing: $scriptPath"
    exit 1
}

$tmpBase = Join-Path ([IO.Path]::GetTempPath()) ("awx-gna-outdir-test-" + [Guid]::NewGuid().ToString('n'))
$fakeRoot = Join-Path $tmpBase 'fakeroot'
$outDir = Join-Path $tmpBase 'out'
New-Item -ItemType Directory -Force -Path $fakeRoot | Out-Null

try {
    # Functional: -Status with explicit -OutputDir must write status json under -OutputDir only.
    & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath -Root $fakeRoot -Status -OutputDir $outDir | Out-Null
    # exit 2 (missing-latest evidence_needed) is the expected dry-run outcome on a temp root.
    $redirectedStatus = Join-Path $outDir 'goal-next-auto.status.json'
    $canonicalStatus = Join-Path $fakeRoot 'var\codex-smoke\goal-next-auto.status.json'
    if (Test-Path -LiteralPath $redirectedStatus -PathType Leaf) {
        Write-Host "[PASS] status json written under -OutputDir"
    } else {
        Write-Host "[FAIL] status json not written under -OutputDir: $redirectedStatus"
        $fail++
    }
    if (Test-Path -LiteralPath $canonicalStatus -PathType Leaf) {
        Write-Host "[FAIL] canonical var\codex-smoke status json touched despite -OutputDir"
        $fail++
    } else {
        Write-Host "[PASS] canonical var\codex-smoke untouched by -OutputDir run"
    }

    # wave25 residual isolation: a redirected -Status run must not even materialize the canonical dir.
    if (Test-Path -LiteralPath (Join-Path $fakeRoot 'var\codex-smoke')) {
        Write-Host "[FAIL] canonical var\codex-smoke dir materialized despite -OutputDir"
        $fail++
    } else {
        Write-Host "[PASS] canonical var\codex-smoke dir absent under -OutputDir"
    }

    # wave25 dynamic: a full gate run on an empty fakeroot lands goal-next-owned evidence
    # (breadcrumbs timeline + blocker-state) under -OutputDir only; children fail soft there.
    & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath -Root $fakeRoot -OutputDir $outDir | Out-Null
    foreach ($artifactName in @('goal-next-auto.breadcrumbs.jsonl', 'goal-next-auto.blocker-state.json')) {
        if (Test-Path -LiteralPath (Join-Path $outDir $artifactName) -PathType Leaf) {
            Write-Host "[PASS] $artifactName written under -OutputDir"
        } else {
            Write-Host "[FAIL] $artifactName not written under -OutputDir"
            $fail++
        }
        if (Test-Path -LiteralPath (Join-Path $fakeRoot "var\codex-smoke\$artifactName") -PathType Leaf) {
            Write-Host "[FAIL] canonical $artifactName touched despite -OutputDir"
            $fail++
        } else {
            Write-Host "[PASS] canonical $artifactName untouched"
        }
    }
    if (Test-Path -LiteralPath (Join-Path $fakeRoot 'var\codex-smoke')) {
        Write-Host "[FAIL] canonical var\codex-smoke dir materialized by full run despite -OutputDir"
        $fail++
    } else {
        Write-Host "[PASS] canonical var\codex-smoke absent after full run"
    }

    # Source-level guards: latest pointer + peer-evidence-bus writes must bind to goalEvidenceRoot,
    # and the evidence root must fall back to the canonical smoke root without -OutputDir.
    $src = [IO.File]::ReadAllText($scriptPath)
    foreach ($needle in @(
        "Join-Path `$goalEvidenceRoot 'goal-next-auto.latest.json'",
        "Join-Path `$goalEvidenceRoot 'peer-evidence-bus.json'",
        "Join-Path `$goalEvidenceRoot 'goal-next-auto.blocker-state.json'",
        "Join-Path `$goalEvidenceRoot 'goal-next-auto.breadcrumbs.jsonl'",
        "Join-Path `$goalEvidenceRoot 'awx-mcp-completion-audit-current.json'",
        "Join-Path `$goalEvidenceRoot 'web-probe-refresh.json'",
        'output_path = $webProbeRefreshPath',
        'if (-not $goalEvidenceExplicitOutputDir) { New-Item -ItemType Directory -Force -Path $defaultSmokeRoot | Out-Null }',
        'else { $defaultSmokeRoot }'
    )) {
        if ($src.Contains($needle)) {
            Write-Host "[PASS] source binds evidence path: $needle"
        } else {
            Write-Host "[FAIL] source missing binding: $needle"
            $fail++
        }
    }
} finally {
    Remove-Item -Recurse -Force -LiteralPath $tmpBase -ErrorAction SilentlyContinue
}

if ($fail -gt 0) { Write-Host "[RESULT] FAIL count=$fail"; exit 1 }
Write-Host "[RESULT] PASS"
exit 0
