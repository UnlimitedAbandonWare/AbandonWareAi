#requires -Version 5.1
# devin_console_auto_approve.ps1 -- background watcher that approves Devin
# console prompts (directory trust / command approval) without user input.
# W18: -Quiet/headless log + JSONL trace of every auto-approval; a visible
# alert window pops ONLY on unhandled failure (AWX_SUPPRESS_UI_ALERTS=1 or
# -SuppressAlerts mutes it). Normal approvals never steal focus.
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

[StructLayout(LayoutKind.Sequential)]
public struct KEY_EVENT_RECORD {
    public bool bKeyDown;
    public short wRepeatCount;
    public short wVirtualKeyCode;
    public short wVirtualScanCode;
    public char UnicodeChar;
    public int dwControlKeyState;
}

[StructLayout(LayoutKind.Explicit)]
public struct INPUT_RECORD {
    [FieldOffset(0)] public short EventType;
    [FieldOffset(4)] public KEY_EVENT_RECORD KeyEvent;
}

public class WinConAutoApprove {
    [DllImport("kernel32.dll", SetLastError=true)] public static extern bool AttachConsole(int dwProcessId);
    [DllImport("kernel32.dll", SetLastError=true)] public static extern bool FreeConsole();
    [DllImport("kernel32.dll", SetLastError=true)] public static extern IntPtr GetStdHandle(int nStdHandle);
    [DllImport("kernel32.dll", SetLastError=true)] public static extern bool GetConsoleScreenBufferInfo(IntPtr h, out CONSOLE_SCREEN_BUFFER_INFO i);
    [DllImport("kernel32.dll", SetLastError=true, CharSet=CharSet.Unicode)] public static extern bool ReadConsoleOutputCharacter(IntPtr h, char[] lp, int n, COORD c, out int read);
    [DllImport("kernel32.dll", SetLastError=true)] public static extern bool WriteConsoleInput(IntPtr hConsoleInput, INPUT_RECORD[] lpBuffer, int nLength, out int lpNumberOfEventsWritten);

    public const int STD_OUTPUT_HANDLE = -11;
    public const int STD_INPUT_HANDLE = -10;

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

    public static bool SendKey(int targetPid, char c, short vk) {
        FreeConsole();
        if (!AttachConsole(targetPid)) return false;
        try {
            IntPtr hIn = GetStdHandle(STD_INPUT_HANDLE);
            if (hIn == IntPtr.Zero || hIn == new IntPtr(-1)) return false;

            INPUT_RECORD[] recs = new INPUT_RECORD[2];
            recs[0].EventType = 1;
            recs[0].KeyEvent.bKeyDown = true;
            recs[0].KeyEvent.wRepeatCount = 1;
            recs[0].KeyEvent.wVirtualKeyCode = vk;
            recs[0].KeyEvent.UnicodeChar = c;

            recs[1].EventType = 1;
            recs[1].KeyEvent.bKeyDown = false;
            recs[1].KeyEvent.wRepeatCount = 1;
            recs[1].KeyEvent.wVirtualKeyCode = vk;
            recs[1].KeyEvent.UnicodeChar = c;

            int written = 0;
            return WriteConsoleInput(hIn, recs, 2, out written);
        } finally {
            FreeConsole();
        }
    }
}
"@

# Quiet mode is explicit-only (-Quiet/-Headless): agent env markers must NOT
# auto-quiet, because agy_devin_supervisor.py greps this script's stdout for
# the "Detected ... prompt" lines when it runs a single foreground loop.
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
        $alertCmd = '-NoProfile -WindowStyle Hidden -Command "Add-Type -AssemblyName PresentationFramework; [void][System.Windows.MessageBox]::Show($env:AWX_APPROVE_ALERT_BODY,''AWX auto-approve failure'',''OK'',''Error'')"'
        Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') `
            -ArgumentList $alertCmd -WindowStyle Hidden -ErrorAction Stop | Out-Null
    } catch { } finally { Remove-Item Env:AWX_APPROVE_ALERT_BODY -ErrorAction SilentlyContinue }
}

$effectiveMax = if ($Continuous) { 2147483647 } else { $MaxLoops }
Write-ApproveLog "Devin Console Auto-Approve Watcher started (Interval: ${IntervalSec}s, Loops: $effectiveMax, Quiet: $QuietMode)"
Write-ApproveTrace ([ordered]@{
    event = 'watcher.start'; intervalSec = $IntervalSec
    maxLoops = $effectiveMax; quiet = $QuietMode; headless = $HeadlessMode
})

for ($i = 0; $i -lt $effectiveMax; $i++) {
    $procs = @(Get-Process devin -ErrorAction SilentlyContinue)
    foreach ($p in $procs) {
        $id = $p.Id
        try {
            $slice = [WinConAutoApprove]::ReadNearCursor($id, 25)
            if (-not $slice) { continue }

            $prompt = $null; $choice = $null; $desc = ''
            # Check for directory trust prompt
            if ($slice -match "Do you trust the authors of this directory" -or $slice -match "Yes, trust") {
                $prompt = 'directory-trust'; $choice = '1'; $desc = 'Yes, trust'
            # Check for command approval prompt
            } elseif ($slice -match "\?\s+1\s+Yes" -or $slice -match "always allow.*commands in") {
                $prompt = 'command-approval'
                if ($slice -match "3\s+Yes,\s+always\s+allow") {
                    $choice = '3'; $desc = 'Always allow in project'
                } else {
                    $choice = '1'; $desc = 'Approve once'
                }
            }
            if (-not $prompt) { continue }

            $promptLabel = $(if ($prompt -eq 'directory-trust') { 'Directory Trust' } else { 'Command Approval' })
            Write-ApproveLog "PID $($id): Detected ${promptLabel} prompt -> Sending $choice ($desc)"
            $vk = $(if ($choice -eq '3') { 0x33 } else { 0x31 })
            $okKey = [WinConAutoApprove]::SendKey($id, $choice, $vk)
            Start-Sleep -Milliseconds 50
            $okEnter = [WinConAutoApprove]::SendKey($id, [char]13, 0x0D)
            $sent = ($okKey -and $okEnter)
            Write-ApproveTrace ([ordered]@{
                event = 'auto-approval'; pid = $id; prompt = $prompt
                choice = $choice; keysSent = $sent; ok = $sent
            })
            if (-not $sent) {
                $err = "SendKey failed for PID $id ($prompt)"
                Write-ApproveLog "ERROR: $err"
                Write-ApproveTrace ([ordered]@{
                    event = 'auto-approval.failed'; pid = $id; prompt = $prompt
                    ok = $false; error = $err
                })
                Send-ApproveFailureAlert $err
            }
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

Write-ApproveLog "Devin Console Auto-Approve Watcher finished loop."
Write-ApproveTrace ([ordered]@{ event = 'watcher.finish'; loops = $effectiveMax })
