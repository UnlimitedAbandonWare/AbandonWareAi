# Offline model-list fixture self-test. Model lookup belongs to the official CLI.
param(
    [switch]$Pick,
    [switch]$SelfTest,
    [switch]$FlashMaxEffort,
    [int]$TimeoutSeconds = 5
)

$ErrorActionPreference = 'Stop'

function Get-AgyUpdateState {
    # Built-in updater evidence -> OK | STALE | UNKNOWN (never throws).
    try {
        $base = Join-Path $env:USERPROFILE '.gemini\antigravity-cli'
        $statusFile = Join-Path $base 'updater\update_status.json'
        $checkFile = Join-Path $base 'last_check.timestamp'
        if (-not (Test-Path -LiteralPath $statusFile -PathType Leaf)) { return 'UNKNOWN' }
        if (-not (Test-Path -LiteralPath $checkFile -PathType Leaf)) { return 'UNKNOWN' }
        $age = (Get-Date) - (Get-Item -LiteralPath $checkFile).LastWriteTime
        if ($age.TotalHours -gt 24) { return 'STALE' }
        $j = Get-Content -LiteralPath $statusFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($j.success -eq $true) { return 'OK' }
        return 'STALE'
    } catch { return 'UNKNOWN' }
}

function ConvertFrom-ModelListText {
    param([string]$Text)
    $rows = @()
    if ([string]::IsNullOrWhiteSpace($Text)) { return ,$rows }
    foreach ($line in ($Text -split "`r?`n")) {
        if ($line -match '^(?<id>\S+)\t(?<label>.+?)\s*$') {
            $rows += @{ id = $Matches['id']; label = $Matches['label'].Trim() }
        }
    }
    return ,$rows
}

function ConvertTo-ModelInfo {
    param([string]$Id)
    # gemini-3.8-flash-high -> family=gemini tier=flash-high maj=3 min=8
    # ids without an M.m version (claude-sonnet-4-6, gpt-oss-120b-medium) -> $null
    if ($Id -match '^(?<family>[a-z][a-z0-9]*)-(?<maj>\d+)\.(?<min>\d+)-(?<tier>.+)$') {
        return @{ family = $Matches['family']; maj = [int]$Matches['maj']; min = [int]$Matches['min']; tier = $Matches['tier'] }
    }
    return $null
}

function Get-BestSameTier {
    param([array]$Rows, [hashtable]$Cur)
    $best = $null
    foreach ($r in $Rows) {
        $info = ConvertTo-ModelInfo -Id $r.id
        if ($null -eq $info) { continue }
        if ($info.family -ne $Cur.family -or $info.tier -ne $Cur.tier) { continue }
        $ver = ($info.maj * 1000) + $info.min
        if ($null -eq $best -or $ver -gt $best.ver) {
            $best = @{ id = $r.id; label = $r.label; ver = $ver }
        }
    }
    return $best
}

function Get-MaxEffortForTier {
    # Highest effort suffix present among same-tier rows (e.g. flash-*).
    # Rank: low < medium < high < xhigh < max. Unknown suffixes are ignored;
    # returns $null when the tier prefix is absent entirely.
    param([array]$Rows, [string]$TierPrefix)
    $rank = @{ low = 0; medium = 1; high = 2; xhigh = 3; max = 4 }
    $best = $null; $bestScore = -1
    foreach ($r in $Rows) {
        $info = ConvertTo-ModelInfo -Id $r.id
        if ($null -eq $info) { continue }
        if ($info.tier -notmatch '^(?<tp>[a-z]+)-(?<eff>[a-z]+)$') { continue }
        if ($Matches['tp'] -ne $TierPrefix) { continue }
        $eff = $Matches['eff']
        if (-not $rank.ContainsKey($eff)) { continue }
        if ($rank[$eff] -gt $bestScore) { $bestScore = $rank[$eff]; $best = $eff }
    }
    return $best
}

function Resolve-ModelStatus {
    param([array]$Rows, [string]$CurrentLabel)
    if (-not $Rows -or $Rows.Count -eq 0) {
        return @{ kind = 'CHECK_SKIPPED'; reason = 'model-list-empty' }
    }
    $curId = $null
    if ($CurrentLabel) {
        $hit = $Rows | Where-Object { $_.label -eq $CurrentLabel } | Select-Object -First 1
        if ($hit) { $curId = $hit.id }
    }
    if (-not $curId) {
        return @{ kind = 'CHECK_SKIPPED'; reason = 'current-model-unknown' }
    }
    $info = ConvertTo-ModelInfo -Id $curId
    if ($null -eq $info) {
        return @{ kind = 'CHECK_SKIPPED'; reason = "non-versioned-model $curId" }
    }
    $best = Get-BestSameTier -Rows $Rows -Cur $info
    if ($null -eq $best) {
        return @{ kind = 'CHECK_SKIPPED'; reason = 'no-same-tier-rows' }
    }
    $curVer = ($info.maj * 1000) + $info.min
    if ($best.ver -gt $curVer) {
        return @{ kind = 'NEWER_AVAILABLE'; id = $best.id; label = $best.label; currentLabel = $CurrentLabel }
    }
    return @{ kind = 'LATEST_OK'; id = $curId; label = $CurrentLabel }
}

function Invoke-SelfTest {
    $pass = 0; $fail = 0
    $sampleText = @"
gemini-3.8-flash-high`tGemini 3.8 Flash (High)
gemini-3.9-flash-high`tGemini 3.9 Flash (High)
gemini-3.10-flash-high`tGemini 3.10 Flash (High)
gemini-3.9-flash-low`tGemini 3.9 Flash (Low)
gemini-3.1-pro-high`tGemini 3.1 Pro (High)
claude-sonnet-4-6`tClaude Sonnet 4.6 (Thinking)
gpt-oss-120b-medium`tGPT-OSS 120B (Medium)
"@
    $rows = ConvertFrom-ModelListText -Text $sampleText

    $t = 'parse-7-rows'
    if ($rows.Count -eq 7) { $pass++ } else { $fail++; Write-Output "[agy-model][selftest] FAIL $t got=$($rows.Count)" }

    $t = 'numeric-compare-3.10>3.9>3.8'
    $info = ConvertTo-ModelInfo -Id 'gemini-3.10-flash-high'
    if ($info -and $info.maj -eq 3 -and $info.min -eq 10 -and $info.tier -eq 'flash-high') { $pass++ } else { $fail++; Write-Output "[agy-model][selftest] FAIL $t" }

    $t = 'pick-newest-same-tier'
    $r = Resolve-ModelStatus -Rows $rows -CurrentLabel 'Gemini 3.8 Flash (High)'
    if ($r.kind -eq 'NEWER_AVAILABLE' -and $r.id -eq 'gemini-3.10-flash-high') { $pass++ } else { $fail++; Write-Output "[agy-model][selftest] FAIL $t kind=$($r.kind) id=$($r.id)" }

    $t = 'tier-filter-flash-low-excluded'
    $cur = ConvertTo-ModelInfo -Id 'gemini-3.8-flash-high'
    $best = Get-BestSameTier -Rows $rows -Cur $cur
    if ($best -and $best.id -eq 'gemini-3.10-flash-high') { $pass++ } else { $fail++; Write-Output "[agy-model][selftest] FAIL $t id=$($best.id)" }

    $t = 'latest-ok-when-current-is-top'
    $r = Resolve-ModelStatus -Rows $rows -CurrentLabel 'Gemini 3.10 Flash (High)'
    if ($r.kind -eq 'LATEST_OK' -and $r.id -eq 'gemini-3.10-flash-high') { $pass++ } else { $fail++; Write-Output "[agy-model][selftest] FAIL $t kind=$($r.kind)" }

    $t = 'empty-list-check-skipped'
    $r = Resolve-ModelStatus -Rows @() -CurrentLabel 'Gemini 3.8 Flash (High)'
    if ($r.kind -eq 'CHECK_SKIPPED') { $pass++ } else { $fail++; Write-Output "[agy-model][selftest] FAIL $t" }

    $t = 'non-versioned-current-skipped'
    $r = Resolve-ModelStatus -Rows $rows -CurrentLabel 'Claude Sonnet 4.6 (Thinking)'
    if ($r.kind -eq 'CHECK_SKIPPED' -and $r.reason -match 'non-versioned') { $pass++ } else { $fail++; Write-Output "[agy-model][selftest] FAIL $t kind=$($r.kind)" }

    $t = 'unknown-label-skipped'
    $r = Resolve-ModelStatus -Rows $rows -CurrentLabel 'No Such Model'
    if ($r.kind -eq 'CHECK_SKIPPED' -and $r.reason -eq 'current-model-unknown') { $pass++ } else { $fail++; Write-Output "[agy-model][selftest] FAIL $t" }

    $t = 'update-state-shape'
    $u = Get-AgyUpdateState
    if ($u -in @('OK', 'STALE', 'UNKNOWN')) { $pass++ } else { $fail++; Write-Output "[agy-model][selftest] FAIL $t" }

    $t = 'pick-3.9-when-no-3.10'
    $rows39 = $rows | Where-Object { $_.id -ne 'gemini-3.10-flash-high' }
    $r = Resolve-ModelStatus -Rows $rows39 -CurrentLabel 'Gemini 3.8 Flash (High)'
    if ($r.kind -eq 'NEWER_AVAILABLE' -and $r.id -eq 'gemini-3.9-flash-high') { $pass++ } else { $fail++; Write-Output "[agy-model][selftest] FAIL $t kind=$($r.kind) id=$($r.id)" }

    $t = 'flash-max-effort-is-high'
    $mx = Get-MaxEffortForTier -Rows $rows -TierPrefix 'flash'
    if ($mx -eq 'high') { $pass++ } else { $fail++; Write-Output "[agy-model][selftest] FAIL $t got=$mx" }

    $t = 'flash-max-effort-xhigh-detected'
    $rowsX = $rows + @{ id = 'gemini-3.9-flash-xhigh'; label = 'Gemini 3.9 Flash (XHigh)' }
    $mx = Get-MaxEffortForTier -Rows $rowsX -TierPrefix 'flash'
    if ($mx -eq 'xhigh') { $pass++ } else { $fail++; Write-Output "[agy-model][selftest] FAIL $t got=$mx" }

    $t = 'flash-max-effort-ignores-pro-max'
    $rowsP = $rows + @{ id = 'gemini-3.1-pro-max'; label = 'Gemini 3.1 Pro (Max)' }
    $mx = Get-MaxEffortForTier -Rows $rowsP -TierPrefix 'flash'
    if ($mx -eq 'high') { $pass++ } else { $fail++; Write-Output "[agy-model][selftest] FAIL $t got=$mx" }

    Write-Output "[agy-model][selftest] pass=$pass fail=$fail"
    if ($fail -eq 0) { exit 0 } else { exit 1 }
}

if ($SelfTest) { Invoke-SelfTest }

Write-Output '[agy-model] CHECK_SKIPPED antigravity_external_execution_disabled'
exit 3
