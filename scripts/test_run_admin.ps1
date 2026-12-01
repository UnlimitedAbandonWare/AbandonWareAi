#requires -Version 5.1
# test_run_admin.ps1 - RED/GREEN proof for run_admin.ps1 + Run-Admin.ps1 (2026-11-10)
# RED  : admin probe run directly in this (non-elevated) session -> False / denied
# GREEN: same probe via run_admin.ps1 -> GrokBotAdminRelay (Highest) -> True + exit 0
param(
    [string]$OutDir = 'data\agent-handoff\devin-grokbot-powershell-admin-auto-elevation-20261110'
)
$ErrorActionPreference = 'Continue'
$root     = 'C:\AbandonWare\demo-1\demo-1\src'
$runAdmin = Join-Path $root 'scripts\run_admin.ps1'
$toolsAdm = 'C:\Users\nninn\grokbot-tools\Run-Admin.ps1'
New-Item -ItemType Directory -Force -Path (Join-Path $root $OutDir) | Out-Null
$redLog   = Join-Path $root "$OutDir\red.log"
$greenLog = Join-Path $root "$OutDir\green.log"
$probe = '[Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)'

# RED baseline
"RED baseline (direct call in non-elevated session): $probe" | Set-Content $redLog -Encoding UTF8
$redOut  = powershell -NoProfile -ExecutionPolicy Bypass -Command $probe 2>&1 | Out-String
$redExit = $LASTEXITCODE
"exit=$redExit`n$redOut" | Add-Content $redLog -Encoding UTF8

# GREEN via scripts\run_admin.ps1 relay
"GREEN via scripts\run_admin.ps1 -> GrokBotAdminRelay(Highest): $probe" | Set-Content $greenLog -Encoding UTF8
$gOut  = powershell -NoProfile -ExecutionPolicy Bypass -File $runAdmin -Command $probe -TimeoutSec 90 2>&1 | Out-String
$gExit = $LASTEXITCODE
"exit=$gExit`n$gOut" | Add-Content $greenLog -Encoding UTF8

# GREEN2: real admin-only command through relay (net session needs elevation)
"`nGREEN2 via relay: net session" | Add-Content $greenLog -Encoding UTF8
$g2Out  = powershell -NoProfile -ExecutionPolicy Bypass -File $runAdmin -Command 'net session' -TimeoutSec 90 2>&1 | Out-String
$g2Exit = $LASTEXITCODE
"exit=$g2Exit`n$g2Out" | Add-Content $greenLog -Encoding UTF8

# GREEN3: deployed copy C:\Users\nninn\grokbot-tools\Run-Admin.ps1
"`nGREEN3 via tools copy Run-Admin.ps1: echo DEPLOY_OK" | Add-Content $greenLog -Encoding UTF8
$g3Out  = powershell -NoProfile -ExecutionPolicy Bypass -File $toolsAdm -Command 'echo DEPLOY_OK' -TimeoutSec 90 2>&1 | Out-String
$g3Exit = $LASTEXITCODE
"exit=$g3Exit`n$g3Out" | Add-Content $greenLog -Encoding UTF8

$isRed   = ($redOut -match 'False')
$isGreen = ($gOut -match 'True' -and $gExit -eq 0 -and $g3Exit -eq 0 -and $g3Out -match 'DEPLOY_OK')
if ($isRed -and $isGreen) { Write-Output 'RESULT: RED->GREEN PASS'; exit 0 }
Write-Output "RESULT: FAIL redFalse=$isRed greenTrue=$($gOut -match 'True') gExit=$gExit g2Exit=$g2Exit g3Exit=$g3Exit"
exit 1
