param(
    [Parameter(Mandatory=$true)][ValidateSet("staged", "post-edit")][string]$Mode,
    [string[]]$Files,
    [string]$ReportDirectory
)
# Explicit entry point only. Installing a Git hook is a separate operation.
$runner = Join-Path $PSScriptRoot 'run.py'
$arguments = @('-X','utf8','-B',$runner,'--compact','--enforce')
if ($Mode -eq 'post-edit') {
    if (-not $Files -or ($Files | Where-Object { $_ -match '^-' })) {
        Write-Warning 'Rulecheck NOT_RUN: explicit relative paths required.'
        exit 2
    }
    $arguments += @('--files') + $Files
} else {
    $arguments += '--staged'
}
if ($ReportDirectory) {
    $arguments += @('--json',(Join-Path $ReportDirectory 'rulecheck.json'),
                    '--md',(Join-Path $ReportDirectory 'rulecheck.md'))
}
try {
    & python @arguments
    $rc = $LASTEXITCODE
} catch {
    $rc = 2
}
if ($rc -eq 1) { exit 1 }
if ($rc -ne 0) {
    Write-Warning "Rulecheck NOT_RUN: inspection error ($rc)."
    if ($Mode -eq 'post-edit') { exit 2 }
}
exit 0
