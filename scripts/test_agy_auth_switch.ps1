# Parse retired scripts before invoking them with fake values.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$reason = 'antigravity_external_execution_disabled'
foreach ($script in @('agy_auth_switch.ps1','agy_deep.ps1')) {
    $ps = Join-Path $PSScriptRoot $script
    $tokens = $null
    $errors = $null
    $ast = [Management.Automation.Language.Parser]::ParseFile($ps, [ref]$tokens, [ref]$errors)
    $names = @($ast.FindAll({ param($node) $node -is [Management.Automation.Language.CommandAst] }, $true) |
        ForEach-Object { $_.GetCommandName() })
    if ($errors.Count -or $names.Count -ne 1 -or $names[0] -ne 'Write-Output') {
        throw "Retired script contains executable commands: $script"
    }
    foreach ($action in @('status','list','save','use','login','forget')) {
        $result = & powershell -NoProfile -ExecutionPolicy Bypass -File $ps -Action $action -Name fixture
        if ($LASTEXITCODE -ne 3 -or [string]$result -notmatch $reason) { throw "Unexpected outcome: $action" }
    }
}
foreach ($script in @('Agy-Auth.bat','Start-Agy-CLI.bat','Start-Agy-CLI-Yolo.bat','Start-Agy-GrokBot.bat')) {
    $bat = Join-Path $root $script
    $lines = @(Get-Content -LiteralPath $bat | Where-Object { $_ -match '\S' })
    if ($lines.Count -ne 4 -or @($lines | Where-Object { $_ -notmatch '^(@echo off|echo [^&|<>]+|exit /b 3)$' }).Count) {
        throw "Retired batch script contains executable commands: $script"
    }
    foreach ($flag in @('-p','--print','--prompt','use')) {
        $result = & $bat $flag fixture
        if ($LASTEXITCODE -ne 3 -or ($result -join ' ') -notmatch $reason) { throw "Batch compatibility failed: $script" }
    }
}
Write-Output 'PASS retired PowerShell and BAT entry points'
