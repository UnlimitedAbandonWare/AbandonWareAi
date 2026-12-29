#requires -Version 5.1

[CmdletBinding()]
param(
    [ValidateSet('ValidateOnly', 'Start')]
    [string]$Mode = 'ValidateOnly',

    [string]$FastModelsPath,
    [string]$MainModelsPath = 'E:\models',

    [switch]$AcknowledgeColdRebootGate
)

$ErrorActionPreference = 'Stop'
$modulePath = Join-Path $PSScriptRoot 'modules\DesktopDualOllamaGpuSetup.psm1'
Import-Module $modulePath -Force -ErrorAction Stop

if ($Mode -eq 'Start' -and -not $AcknowledgeColdRebootGate) {
    [pscustomobject]@{
        schemaVersion = 1
        mode = $Mode
        verdict = 'HOLD'
        reasonCodes = @('cold_reboot_gate_not_acknowledged')
        gpuLanes = @()
        ports = @()
        stores = @()
        models = @()
        startedCount = 0
        startedLanes = @()
    } | ConvertTo-Json -Depth 10
    exit 2
}

# Use the module default unless an explicit store was supplied.
$storeArgs = @{}
if ($PSBoundParameters.ContainsKey('FastModelsPath')) { $storeArgs.FastModelsPath = $FastModelsPath }
$result = Invoke-DesktopDualOllamaSetup `
    -Mode $Mode `
    @storeArgs `
    -MainModelsPath $MainModelsPath

$result | ConvertTo-Json -Depth 10
if ($result.verdict -ne 'PASS') {
    exit 2
}
