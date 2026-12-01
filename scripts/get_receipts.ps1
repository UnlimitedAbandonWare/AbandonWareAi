param()
$files = @(
    'docs/devin/DEVIN_SWE2_FLASH_UNLIMITED_MASTER_PLAYBOOK.md',
    'docs/devin/DEVIN_SWE2_MAX_FLASH_UNLIMITED_PIPELINE.md',
    'data/agent-handoff/devin-orchestrator/pipeline_arch_spec.json',
    'docs/devin/DEVIN_FRICTION_RECOVERY_GUIDE.md',
    'data/agent-handoff/devin-orchestrator/friction_recovery_ruleset.json',
    'docs/devin/DEVIN_40MIN_PERSISTENT_OBSERVABILITY.md',
    'data/agent-handoff/devin-orchestrator/40min_fleet_status_card.json',
    'docs/devin/FLASH_PREFILTER_SWE2_DEEPWORK_SPEC.md',
    'docs/devin/DEVIN_DISJOINT_CONCURRENCY_MANUAL.md',
    'data/agent-handoff/devin-orchestrator/disjoint_lease_registry.json',
    'docs/devin/CONTINUOUS_DOC_REFRESH_AUTOMATION.md'
)
$rows = foreach ($f in $files) {
    $full = Join-Path 'C:\AbandonWare\demo-1\demo-1\src' $f
    if (Test-Path $full) {
        $bytes = [System.IO.File]::ReadAllBytes($full)
        $sha = [System.Security.Cryptography.SHA256]::Create().ComputeHash($bytes)
        $hex = (-join ($sha | ForEach-Object { '{0:x2}' -f $_ })).Substring(0,12)
        [PSCustomObject]@{
            File = $f
            Bytes = $bytes.Length
            SHA12 = $hex
        }
    }
}
$rows | Format-Table -AutoSize
