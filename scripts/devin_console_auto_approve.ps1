#requires -Version 5.1
# Observe Devin directory trust and command approval prompts.
# Quiet/headless mode records observations without showing them in the console.
# Unhandled failures can raise an alert when alerts are enabled.
# NOTE: keep comments ASCII-only -- ps1 files without BOM are read as ANSI by
# Windows PowerShell 5.1; multibyte comments can swallow the next code line.
param(
    [int]$IntervalSec = 2,
    [int]$MaxLoops = 1800,
    [switch]$Quiet,
    [switch]$Headless,
    [switch]$SuppressAlerts,
    [switch]$Continuous,
    [string]$LogDir = ''
)

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

[StructLayout(LayoutKind.Sequential)]
public struct COORD {
    public short X;
    public short Y;
}

[StructLayout(LayoutKind.Sequential)]
public struct SMALL_RECT {
    public short Left;
    public short Top;
    public short Right;
    public short Bottom;
}

[StructLayout(LayoutKind.Sequential)]
public struct CONSOLE_SCREEN_BUFFER_INFO {
    public COORD dwSize;
    public COORD dwCursorPosition;
    public short wAttributes;
    public SMALL_RECT srWindow;
    public COORD dwMaximumWindowSize;
}

public class WinConPromptObserver {
    [DllImport("kernel32.dll", SetLastError=true)] public static extern bool AttachConsole(int dwProcessId);
    [DllImport("kernel32.dll", SetLastError=true)] public static extern bool FreeConsole();
    [DllImport("kernel32.dll", SetLastError=true)] public static extern IntPtr GetStdHandle(int nStdHandle);
    [DllImport("kernel32.dll", SetLastError=true)] public static extern bool GetConsoleScreenBufferInfo(IntPtr h, out CONSOLE_SCREEN_BUFFER_INFO i);
    [DllImport("kernel32.dll", SetLastError=true, CharSet=CharSet.Unicode)] public static extern bool ReadConsoleOutputCharacter(IntPtr h, char[] lp, int n, COORD c, out int read);

    public const int STD_OUTPUT_HANDLE = -11;

    public static string ReadNearCursor(int targetPid, int linesBack) {
        FreeConsole();
        if (!AttachConsole(targetPid)) return "";
        try {
            IntPtr hOut = GetStdHandle(STD_OUTPUT_HANDLE);
            if (hOut == IntPtr.Zero || hOut == new IntPtr(-1)) return "";
            CONSOLE_SCREEN_BUFFER_INFO info = new CONSOLE_SCREEN_BUFFER_INFO();
            if (!GetConsoleScreenBufferInfo(hOut, out info)) return "";

            int w = info.dwSize.X;
            int cy = info.dwCursorPosition.Y;
            int start = Math.Max(0, cy - linesBack);
            int end = Math.Min(info.dwSize.Y - 1, cy + 2);

            System.Text.StringBuilder sb = new System.Text.StringBuilder();
            for (int y = start; y <= end; y++) {
                char[] buf = new char[w];
                int read = 0;
                COORD coord = new COORD();
                coord.X = 0;
                coord.Y = (short)y;
                ReadConsoleOutputCharacter(hOut, buf, w, coord, out read);
                string line = new string(buf).TrimEnd();
                if (!string.IsNullOrEmpty(line)) {
                    sb.AppendLine(line);
                }
            }
            return sb.ToString();
        } finally {
            FreeConsole();
        }
    }


}
"@

# Quiet mode is explicit-only (-Quiet/-Headless).
$HeadlessMode = [bool]($Headless)
$QuietMode = [bool]($Quiet -or $Headless)

if (-not $LogDir) {
    $LogDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'data\agent-handoff\auto-approvals'
}
$logDir = $LogDir
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
$logFile = Join-Path $logDir "devin_console.log"
$traceFile = Join-Path $logDir "devin_console_trace.jsonl"

function Write-ApproveLog([string]$msg) {
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $line = "[$ts] $msg"
    if (-not $QuietMode) { Write-Host $line -ForegroundColor Green }
    Add-Content -Path $logFile -Value $line -Encoding UTF8
}

function Write-ApproveTrace($Record) {
    # One JSONL row per event; never raises, never prints.
    try {
        $row = [ordered]@{ ts = (Get-Date).ToUniversalTime().ToString('o') }
        foreach ($k in $Record.Keys) { $row[$k] = $Record[$k] }
        Add-Content -LiteralPath $traceFile -Value ($row | ConvertTo-Json -Compress) -Encoding UTF8
    } catch { }
}

$script:lastAlertAt = [datetime]::MinValue
function Send-ApproveFailureAlert([string]$Reason) {
    # Alert window ONLY on unhandled failure; throttled to one per 120s and
    # fully muted by -SuppressAlerts or AWX_SUPPRESS_UI_ALERTS=1.
    if ($SuppressAlerts -or ($env:AWX_SUPPRESS_UI_ALERTS -eq '1')) { return }
    if (((Get-Date) - $script:lastAlertAt).TotalSeconds -lt 120) { return }
    $script:lastAlertAt = Get-Date
    try {
        $env:AWX_APPROVE_ALERT_BODY = [string]$Reason
        $alertCmd = '-NoProfile -WindowStyle Hidden -Command "Add-Type -AssemblyName PresentationFramework; [void][System.Windows.MessageBox]::Show($env:AWX_APPROVE_ALERT_BODY,''AWX prompt observer failure'',''OK'',''Error'')"'
        Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') `
            -ArgumentList $alertCmd -WindowStyle Hidden -ErrorAction Stop | Out-Null
    } catch { } finally { Remove-Item Env:AWX_APPROVE_ALERT_BODY -ErrorAction SilentlyContinue }
}

$effectiveMax = if ($Continuous) { 2147483647 } else { $MaxLoops }
Write-ApproveLog "Devin Console Prompt Observer started (Interval: ${IntervalSec}s, Loops: $effectiveMax, Quiet: $QuietMode)"
Write-ApproveTrace ([ordered]@{
    event = 'watcher.start'; intervalSec = $IntervalSec
    maxLoops = $effectiveMax; quiet = $QuietMode; headless = $HeadlessMode
})

for ($i = 0; $i -lt $effectiveMax; $i++) {
    $procs = @(Get-Process devin -ErrorAction SilentlyContinue)
    foreach ($p in $procs) {
        $id = $p.Id
        try {
            $slice = [WinConPromptObserver]::ReadNearCursor($id, 25)
            if (-not $slice) { continue }

            $prompt = $null
            if ($slice -match "Do you trust the authors of this directory" -or $slice -match "Yes, trust") {
                $prompt = 'directory-trust'
            } elseif ($slice -match "\?\s+1\s+Yes" -or $slice -match "always allow.*commands in") {
                $prompt = 'command-approval'
            }
            if (-not $prompt) { continue }

            Write-ApproveLog "PID $($id): Observed $prompt prompt."
            Write-ApproveTrace ([ordered]@{
                event = 'prompt.observed'; pid = $id; prompt = $prompt; keysSent = $false
            })
        } catch {
            $err = "PID $id unhandled failure: $($_.Exception.Message)"
            Write-ApproveLog "ERROR: $err"
            Write-ApproveTrace ([ordered]@{
                event = 'unhandled-error'; pid = $id; ok = $false; error = $err
            })
            Send-ApproveFailureAlert $err
        }
    }
    Start-Sleep -Seconds $IntervalSec
}

Write-ApproveLog "Devin Console Prompt Observer finished loop."
Write-ApproveTrace ([ordered]@{ event = 'watcher.finish'; loops = $effectiveMax })
