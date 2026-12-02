# Session-local env for Codex focused Gradle (MAX-PUSH ended 2026-10-11 —
# default mode is economy; docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md).
# Dot-source it: . .\scripts\max_push_kit_env.ps1 [-Mode economy|maxpush]
# Mode default: $env:DEMO1_PUSH_MODE when set, else 'economy'. maxpush turns
# on only via -Mode maxpush or DEMO1_PUSH_MODE=maxpush.
# Does not start or restart Spring. Does not change the live Start-RAG host id
# desktop-meta-display. That launcher sets its own build host id.
param([switch]$PrintOnly, [ValidateSet('economy', 'maxpush')][string]$Mode)
$ErrorActionPreference = 'Stop'
$resolved = $Mode
if (-not $resolved) { $resolved = $env:DEMO1_PUSH_MODE }
if ($resolved -notin @('economy', 'maxpush')) { $resolved = 'economy' }
$Mode = $resolved
$root = Split-Path -Parent $PSScriptRoot
$kitFile = Join-Path $root 'agent-prompts\clean-max-push-20260928\CURRENT_KIT.md'
$kit = 'A'
if (Test-Path -LiteralPath $kitFile) {
    $match = Select-String -LiteralPath $kitFile -Pattern '^kit:\s*([A-E])\s*$' | Select-Object -First 1
    if ($match) { $kit = $match.Matches[0].Groups[1].Value }
}
$hostId = 'codex-' + $Mode
if (-not $PrintOnly) {
    $env:AWX_SPLIT_BUILD_OUTPUTS = '1'
    $env:AWX_BUILD_HOST_ID = $hostId
    $env:AWX_AGENT_SPEND_GUARD = '1'
    $env:DEMO1_PUSH_MODE = $Mode
}
Write-Output "[CLEAN-RAIL] kit=$kit mode=$Mode ready"
if ($Mode -eq 'maxpush') {
    Write-Output 'focused only; Stuff4=role-map; no admin-Browser Done; no full suite'
} else {
    Write-Output 'economy: map-first reads, focused tests only — docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md'
}
Write-Output 'R2/R3 preserve; no commit/push'
Write-Output "AWX_SPLIT_BUILD_OUTPUTS=1 AWX_BUILD_HOST_ID=$hostId AWX_AGENT_SPEND_GUARD=1 DEMO1_PUSH_MODE=$Mode"
