#requires -Version 5.1
<#
.SYNOPSIS
  Runtime Resource Guard — Pre-flight cleaner before server startup (Start-RAG.bat, agent_run.cmd).
.DESCRIPTION
  Safely detects and terminates orphan processes occupying ports 18180, 18190, or 8080
  so that Spring Boot or other servers can bind without "Address already in use" errors.
#>
[CmdletBinding()]
param(
    [switch]$Apply,
    [int[]]$TargetPorts = @(18180, 18190, 8080)
)

$ErrorActionPreference = 'Stop'
$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $ScriptRoot

Write-Host "=== Runtime Resource Guard (Pre-Flight Port & Process Sweep) ===" -ForegroundColor Cyan
Write-Host "Checking target ports: $($TargetPorts -join ', ')..."

foreach ($port in $TargetPorts) {
    try {
        $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
        if ($conns) {
            foreach ($c in $conns) {
                $pidToKill = $c.OwningProcess
                if ($pidToKill -gt 4) {
                    $proc = Get-Process -Id $pidToKill -ErrorAction SilentlyContinue
                    $procName = if ($proc) { $proc.ProcessName } else { "UNKNOWN_ORPHAN" }

                    # Skip whitelisted processes
                    if ($procName -match "^(Antigravity|devin|codex|ollama|Grok)") {
                        Write-Host "[PROTECTED] Port $port is held by protected process $procName (PID $pidToKill). Skipping." -ForegroundColor Yellow
                        continue
                    }

                    if ($Apply) {
                        Write-Host "[RELEASING] Terminating PID $pidToKill ($procName) holding port $port..." -ForegroundColor Green
                        Stop-Process -Id $pidToKill -Force -ErrorAction SilentlyContinue
                    } else {
                        Write-Host "[WOULD-RELEASE] Port $port is bound by PID $pidToKill ($procName). Use -Apply to terminate." -ForegroundColor Magenta
                    }
                }
            }
        } else {
            Write-Host "[CLEAR] Port $port is free." -ForegroundColor Gray
        }
    } catch {
        Write-Host "[WARN] Error probing port $port : $_" -ForegroundColor DarkGray
    }
}

# Run stale lease cleanup hook
$cleanerPy = Join-Path $ScriptRoot "stale_lease_lock_cleaner.py"
if (Test-Path $cleanerPy) {
    $modeFlag = if ($Apply) { "--apply" } else { "" }
    & python -B $cleanerPy $modeFlag
}
Write-Host "=== Runtime Resource Guard Completed ===" -ForegroundColor Cyan
