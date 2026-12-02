<#
.SYNOPSIS
    OpenAI Codex Desktop App Startup Registration Helper for Windows
.DESCRIPTION
    Ensures OpenAI Codex (OpenAI.Codex_2p2nqsd0c76g0!App) is registered to launch
    automatically on Windows user logon / boot via the Startup folder.
#>
[CmdletBinding()]
param(
    [ValidateSet('Install', 'Check', 'Remove', 'Launch')]
    [string]$Action = 'Install'
)

$ErrorActionPreference = 'Stop'

$AppId = 'OpenAI.Codex_2p2nqsd0c76g0!App'
$StartupDir = [Environment]::GetFolderPath('Startup')
$CmdPath = Join-Path $StartupDir 'AWX-OpenAICodex.cmd'
$LnkPath = Join-Path $StartupDir 'OpenAI Codex.lnk'

function Test-CodexInstalled {
    $apps = Get-StartApps | Where-Object { $_.AppID -eq $AppId }
    return ($apps -ne $null)
}

function Install-CodexStartup {
    Write-Host "[CODEX-AUTOSTART] Checking OpenAI Codex package installation..."
    $installed = Test-CodexInstalled
    if (-not $installed) {
        Write-Warning "[CODEX-AUTOSTART] Target AppId '$AppId' not found in Get-StartApps. Proceeding with registration anyway."
    } else {
        Write-Host "[CODEX-AUTOSTART] Confirmed Codex package is installed: $AppId" -ForegroundColor Green
    }

    # 1. Create AWX-OpenAICodex.cmd launcher
    $cmdContent = @"
@echo off
REM OpenAI Codex Desktop auto-launch on startup
start "" "explorer.exe" shell:AppsFolder\$AppId
"@
    [System.IO.File]::WriteAllText($CmdPath, $cmdContent, [System.Text.Encoding]::ASCII)
    Write-Host "[CODEX-AUTOSTART] Created launcher: $CmdPath" -ForegroundColor Green

    # 2. Create OpenAI Codex.lnk shortcut using WScript.Shell
    try {
        $wsh = New-Object -ComObject WScript.Shell
        $shortcut = $wsh.CreateShortcut($LnkPath)
        $shortcut.TargetPath = "explorer.exe"
        $shortcut.Arguments = "shell:AppsFolder\$AppId"
        $shortcut.Description = "OpenAI Codex Desktop Autostart"
        $shortcut.WindowStyle = 1
        $shortcut.Save()
        [System.Runtime.InteropServices.Marshal]::ReleaseComObject($wsh) | Out-Null
        Write-Host "[CODEX-AUTOSTART] Created shortcut: $LnkPath" -ForegroundColor Green
    } catch {
        Write-Warning "[CODEX-AUTOSTART] Failed to create .lnk shortcut: $_"
    }

    Check-CodexStartup
}

function Check-CodexStartup {
    Write-Host "[CODEX-AUTOSTART] Status verification:"
    $cmdExists = Test-Path -LiteralPath $CmdPath
    $lnkExists = Test-Path -LiteralPath $LnkPath
    Write-Host "  - Launcher ($CmdPath): $(if ($cmdExists) { 'PRESENT' } else { 'ABSENT' })"
    Write-Host "  - Shortcut ($LnkPath): $(if ($lnkExists) { 'PRESENT' } else { 'ABSENT' })"

    if ($cmdExists -or $lnkExists) {
        Write-Host "[CODEX-AUTOSTART] SUCCESS: Codex autostart is active." -ForegroundColor Green
        return $true
    } else {
        Write-Host "[CODEX-AUTOSTART] WARNING: Codex autostart files not found." -ForegroundColor Red
        return $false
    }
}

function Remove-CodexStartup {
    if (Test-Path -LiteralPath $CmdPath) {
        Remove-Item -LiteralPath $CmdPath -Force
        Write-Host "[CODEX-AUTOSTART] Removed: $CmdPath"
    }
    if (Test-Path -LiteralPath $LnkPath) {
        Remove-Item -LiteralPath $LnkPath -Force
        Write-Host "[CODEX-AUTOSTART] Removed: $LnkPath"
    }
    Check-CodexStartup
}

function Launch-Codex {
    Write-Host "[CODEX-AUTOSTART] Launching OpenAI Codex app..."
    Start-Process "explorer.exe" "shell:AppsFolder\$AppId"
}

switch ($Action) {
    'Install' { Install-CodexStartup }
    'Check'   { Check-CodexStartup }
    'Remove'  { Remove-CodexStartup }
    'Launch'  { Launch-Codex }
}
