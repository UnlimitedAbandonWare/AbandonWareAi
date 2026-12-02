#requires -Version 5.1
# auto_approve_devin_prompts.ps1 -- one-shot helper that approves pending
# Devin prompt windows for the given PIDs.
# W18: -Quiet/-Headless suppress console output (file log still written),
# every auto-approval is traced as JSONL, and a visible alert window pops
# ONLY on unhandled failure (AWX_SUPPRESS_UI_ALERTS=1 or -SuppressAlerts
# mutes it). Normal approvals never raise an alert.
# NOTE: keep comments ASCII-only -- ps1 files without BOM are read as ANSI by
# Windows PowerShell 5.1; multibyte comments can swallow the next code line.
param(
    [int[]]$Pids = @(44992, 14836, 13148),
    [switch]$Quiet,
    [switch]$Headless,
    [switch]$SuppressAlerts,
    [string]$LogDir = ''
)

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class WinInputHelper {
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("kernel32.dll")] public static extern IntPtr GetConsoleWindow();
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
    public const uint WM_KEYDOWN = 0x0100;
    public const uint WM_KEYUP = 0x0101;
    public const uint WM_CHAR = 0x0102;
    public const int VK_3 = 0x33;
    public const int VK_RETURN = 0x0D;
}
"@

$QuietMode = [bool]($Quiet -or $Headless)

if (-not $LogDir) {
    $LogDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'data\agent-handoff\auto-approvals'
}
$logDir = $LogDir
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
$logFile = Join-Path $logDir "auto_approve_devin_prompts.log"
$traceFile = Join-Path $logDir "auto_approve_devin_prompts_trace.jsonl"

function Write-PromptLog([string]$msg) {
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $line = "[$ts] $msg"
    if (-not $QuietMode) { Write-Host $line }
    Add-Content -Path $logFile -Value $line -Encoding UTF8
}

function Write-PromptTrace($Record) {
    # One JSONL row per event; never raises, never prints.
    try {
        $row = [ordered]@{ ts = (Get-Date).ToUniversalTime().ToString('o') }
        foreach ($k in $Record.Keys) { $row[$k] = $Record[$k] }
        Add-Content -LiteralPath $traceFile -Value ($row | ConvertTo-Json -Compress) -Encoding UTF8
    } catch { }
}

$script:lastAlertAt = [datetime]::MinValue
function Send-PromptFailureAlert([string]$Reason) {
    # Alert window ONLY on unhandled failure; throttled to one per 120s and
    # fully muted by -SuppressAlerts or AWX_SUPPRESS_UI_ALERTS=1.
    if ($SuppressAlerts -or ($env:AWX_SUPPRESS_UI_ALERTS -eq '1')) { return }
    if (((Get-Date) - $script:lastAlertAt).TotalSeconds -lt 120) { return }
    $script:lastAlertAt = Get-Date
    try {
        $env:AWX_APPROVE_ALERT_BODY = [string]$Reason
        $alertCmd = '-NoProfile -WindowStyle Hidden -Command "Add-Type -AssemblyName PresentationFramework; [void][System.Windows.MessageBox]::Show($env:AWX_APPROVE_ALERT_BODY,''AWX prompt auto-approve failure'',''OK'',''Error'')"'
        Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') `
            -ArgumentList $alertCmd -WindowStyle Hidden -ErrorAction Stop | Out-Null
    } catch { } finally { Remove-Item Env:AWX_APPROVE_ALERT_BODY -ErrorAction SilentlyContinue }
}

$w = New-Object -ComObject WScript.Shell

function Approve-DevinWindow([int]$procId) {
    $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if (-not $p) { return [pscustomobject]@{ ok = $true; skipped = $true; detail = "PID $procId not found" } }

    $activated = $false
    try { $activated = [bool]$w.AppActivate($procId) } catch { $activated = $false }
    if ($activated) {
        Start-Sleep -Milliseconds 200
        try {
            $w.SendKeys("3")
            Start-Sleep -Milliseconds 100
            $w.SendKeys("{ENTER}")
            Start-Sleep -Milliseconds 200
            return [pscustomobject]@{ ok = $true; detail = "Sent '3'+ENTER to PID $procId (AppActivate success)" }
        } catch {
            return [pscustomobject]@{ ok = $false; detail = "SendKeys failed for PID ${procId}: $($_.Exception.Message)" }
        }
    } else {
        # Fallback to PostMessage on MainWindowHandle (no focus steal)
        $h = $p.MainWindowHandle
        if ($h -ne [IntPtr]::Zero) {
            try {
                [WinInputHelper]::PostMessage($h, [WinInputHelper]::WM_CHAR, [IntPtr][WinInputHelper]::VK_3, [IntPtr]0)
                [WinInputHelper]::PostMessage($h, [WinInputHelper]::WM_CHAR, [IntPtr][WinInputHelper]::VK_RETURN, [IntPtr]0)
                return [pscustomobject]@{ ok = $true; detail = "PostMessage '3'+ENTER to MainWindowHandle $h for PID $procId" }
            } catch {
                return [pscustomobject]@{ ok = $false; detail = "PostMessage failed for PID ${procId}: $($_.Exception.Message)" }
            }
        }
        return [pscustomobject]@{ ok = $false; detail = "Failed to activate PID $procId" }
    }
}

Write-PromptLog "auto_approve_devin_prompts started (Pids: $($Pids -join ','), Quiet: $QuietMode)"
Write-PromptTrace ([ordered]@{
    event = 'run.start'; pids = @($Pids); quiet = $QuietMode
})

foreach ($id in @($Pids)) {
    try {
        $res = Approve-DevinWindow $id
        Write-PromptLog "PID $id : $($res.detail)"
        Write-PromptTrace ([ordered]@{
            event = 'auto-approval'; pid = $id; ok = $res.ok
            skipped = [bool]$res.skipped; detail = [string]$res.detail
        })
        if (-not $res.ok) {
            Send-PromptFailureAlert "auto_approve_devin_prompts: $($res.detail)"
        }
    } catch {
        $err = "PID $id unhandled failure: $($_.Exception.Message)"
        Write-PromptLog "ERROR: $err"
        Write-PromptTrace ([ordered]@{
            event = 'unhandled-error'; pid = $id; ok = $false; error = $err
        })
        Send-PromptFailureAlert "auto_approve_devin_prompts: $err"
    }
}

Write-PromptTrace ([ordered]@{ event = 'run.finish' })
