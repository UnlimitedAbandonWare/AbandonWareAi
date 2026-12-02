#requires -Version 5.1
<#
.SYNOPSIS
  Grok Bot port kit - one-command migration to a new account / agy / other agent.
  Rule doc: docs/agents-rules/GROKBOT-PORT.md

.DESCRIPTION
  -Action verify : check the 4-part bundle (exists, opens, sha256 dup=0,
                   secret scan minus FAKE/self-ask allowlist) -> PASS/FAIL table
  -Action agy    : install bundle into agy (extract parts, copy 17 skills as
                   grokbot-*, drop always_on rule). -Undo reverses it.
  -Action import : memory_facts.md -> v2 layout (grokbot_port_v2.py convert)
                   -> grokbot_bot_import.py dry-run; -Apply backs up + --apply
  -Action all    : verify -> agy -> import(dry-run) + FIRST-RUN paste text
#>
[CmdletBinding()]
param(
    [ValidateSet('verify','agy','import','all')]
    [string]$Action = 'verify',
    [string]$Bundle,                                  # dir holding the 4 zips (default: Downloads)
    [string]$Date = '',                               # bundle date suffix, e.g. 20261011
    [string]$ExportDir = '',                          # default var\grokbot-export-<Date>
    [string]$AgySkillsRoot = '',                      # default ~\.gemini\antigravity\skills
    [string]$RuleSource = '',                         # always_on rule .md to install
    [switch]$Apply,                                   # import only: run --apply
    [switch]$Undo                                     # agy only: reverse install
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

if (-not $Bundle) { $Bundle = Join-Path $env:USERPROFILE 'Downloads' }
if ((Test-Path $Bundle) -and -not (Get-Item $Bundle).PSIsContainer) {
    $Bundle = Split-Path -Parent $Bundle
}
if (-not $Date) {
    $cand = Get-ChildItem $Bundle -Filter 'grokbot-migration-*.zip' -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($cand -and $cand.Name -match 'grokbot-migration-(\d{8})') { $Date = $Matches[1] }
    else { throw 'no grokbot-migration-*.zip found; pass -Date <yyyymmdd>' }
}
if (-not $ExportDir)  { $ExportDir  = "var\grokbot-export-$Date" }
if (-not $AgySkillsRoot) { $AgySkillsRoot = Join-Path $env:USERPROFILE '.gemini\antigravity\skills' }
$ruleDst = ".agents\rules\grokbot-migration-$Date.md"
$ts = Get-Date -Format 'yyyyMMdd-HHmmss'

function Get-PartZip([int]$i) {
    if ($i -eq 1) { return Join-Path $Bundle "grokbot-migration-$Date.zip" }
    return Join-Path $Bundle "grokbot-migration-$Date-part$i.zip"
}
function Backup-File([string]$p) {
    if (Test-Path $p) { $bak = "$p.bak-port-$ts"; Copy-Item $p $bak -Force; "backup $p -> $bak" }
}

function Invoke-Verify {
    $zips = @(1..4 | ForEach-Object { Get-PartZip $_ })
    $arglist = @('-B','scripts\grokbot_port_v2.py','verify') + @($zips | ForEach-Object { '--zip', $_ })
    $json = & python @arglist | ConvertFrom-Json
    $idx = 0
    foreach ($p in $json.parts) {
        $idx++
        $e = if ($p.entries) { "entries=$($p.entries)" } else { '-' }
        "{0,-10} {1,-42} {2} {3}" -f "part$idx", $p.zip, $p.status, $e
    }
    "sha256 cross-part duplicates : $($json.sha256CrossPartDuplicates)"
    "secret hits (blocking, real): $($json.realHits)"
    "secret hits (blocking, payload): $($json.payloadHits)"
    "secret hits (reference-only): $($json.referenceHits)"
    "secret hits (doc/expr)      : $($json.docHits)"
    "secret hits (allowlisted)   : $($json.allowlistedHits)"
    foreach ($h in $json.hits | Select-Object -First 10) {
        "  hit part$($h.part) $($h.file):$($h.line) [$($h.kind)/$($h.tier)]"
    }
    "VERDICT: $($json.verdict)"
    $script:VerifyOk = ($json.verdict -eq 'PASS')
}

function Invoke-Agy {
    $exp = $ExportDir; $sk = $AgySkillsRoot
    if ($Undo) {
        Remove-Item $exp -Recurse -Force -ErrorAction SilentlyContinue
        Get-ChildItem $sk -Directory -Filter 'grokbot-*' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
        if (Test-Path $ruleDst) { Backup-File $ruleDst; Remove-Item $ruleDst -Force }
        'UNDO ok'
        return
    }
    New-Item -ItemType Directory -Force $exp, $sk | Out-Null
    foreach ($i in 1..4) {
        $z = Get-PartZip $i
        if (Test-Path $z) { Expand-Archive $z "$exp\part$i" -Force; "part$i ok" }
        else { "part$i MISSING $z" }
    }
    $n = 0
    Get-ChildItem "$exp\part1\skills" -Directory -ErrorAction SilentlyContinue | ForEach-Object {
        $d = Join-Path $sk ("grokbot-" + $_.Name)
        Copy-Item $_.FullName $d -Recurse -Force
        $f = Join-Path $d 'SKILL.md'
        $t = [IO.File]::ReadAllText($f)
        $t = $t -replace '(?m)^name:\s*(\S+)', 'name: grokbot-$1'
        [IO.File]::WriteAllText($f, $t, (New-Object Text.UTF8Encoding $false))
        $n++
    }
    "skills=$n -> $sk"
    $srcRule = $RuleSource
    if (-not $srcRule) {
        foreach ($cand in @((Join-Path $env:USERPROFILE "grokbot-tools\agy_rule_$Date.md"), $ruleDst)) {
            if (Test-Path $cand) { $srcRule = $cand; break }
        }
    }
    if (-not $srcRule -or -not (Test-Path $srcRule)) { throw "agy rule source not found (tried grokbot-tools\agy_rule_$Date.md, $ruleDst); pass -RuleSource" }
    Copy-Item $srcRule $ruleDst -Force
    "rule -> $ruleDst ($((Get-Item $ruleDst).Length) B)"
}

function Invoke-Import {
    $exp = $ExportDir
    $facts = Join-Path $exp 'part1\memory_facts.md'
    $extra = Join-Path $exp 'part2\memory_log_extra.md'
    $v2 = Join-Path $exp 'v2-import'
    if (-not (Test-Path $facts)) { throw "memory_facts.md missing: $facts (run -Action agy first or fix -Bundle/-Date)" }
    foreach ($f in @('MEMORY_PROFILE.md','MEMORY_LOG.md','SHARED_USER_MEMORY.md')) {
        $p = Join-Path $v2 "memory\$f"; Backup-File $p
    }
    $convArgs = @('-B','scripts\grokbot_port_v2.py','convert','--facts',$facts,'--out',$v2)
    if (Test-Path $extra) { $convArgs += @('--extra-log', $extra) }
    $conv = & python @convArgs | ConvertFrom-Json
    "convert: sections=$($conv.profileSections -join ',') logDates=$($conv.logDates.Count)+extra$($conv.extraLogDates.Count)"
    $mode = if ($Apply) { '--apply' } else { '--dry-run' }
    if ($Apply) {
        foreach ($p in @('docs\GROKBOT_BOT_RULES.md','data\agent-handoff\grokbot\bot_episodes.jsonl','.agents\rules\grokbot-bot-memory.md')) {
            Backup-File $p
        }
    }
    & python -B scripts\grokbot_bot_import.py --src $v2 $mode
}

function Invoke-All {
    Invoke-Verify
    if (-not $script:VerifyOk) { 'WARN: verify not PASS; continuing (missing parts marked MISSING)' }
    Invoke-Agy
    Invoke-Import
    $fr = Join-Path $ExportDir 'part1\FIRST-RUN.md'
    if (Test-Path $fr) {
        ''
        '--- new-account step (manual, script cannot do it) ---'
        "FIRST-RUN: $fr"
        '--- paste this paragraph to the new bot ---'
        Get-Content $fr -Raw -Encoding UTF8
    }
}

switch ($Action) {
    'verify' { Invoke-Verify }
    'agy'    { Invoke-Agy }
    'import' { Invoke-Import }
    'all'    { Invoke-All }
}
