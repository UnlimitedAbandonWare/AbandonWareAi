import time

# We'll test writing directly to console input via AttachConsole + WriteConsoleInput
test_cs = """
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

public class WinConInput {
    [DllImport("kernel32.dll", SetLastError=true)] public static extern bool AttachConsole(int dwProcessId);
    [DllImport("kernel32.dll", SetLastError=true)] public static extern bool FreeConsole();
    [DllImport("kernel32.dll", SetLastError=true)] public static extern IntPtr GetStdHandle(int nStdHandle);
    [DllImport("kernel32.dll", SetLastError=true)] public static extern bool WriteConsoleInput(IntPtr hConsoleInput, INPUT_RECORD[] lpBuffer, int nLength, out int lpNumberOfEventsWritten);

    public const int STD_INPUT_HANDLE = -10;

    [StructLayout(LayoutKind.Explicit)]
    public struct INPUT_RECORD {
        [FieldOffset(0)] public short EventType;
        [FieldOffset(4)] public KEY_EVENT_RECORD KeyEvent;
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

    public static bool SendKey(int pid, char c, short vk) {
        [void]FreeConsole();
        if (!AttachConsole(pid)) return false;
        try {
            IntPtr hIn = GetStdHandle(STD_INPUT_HANDLE);
            if (hIn == IntPtr.Zero || hIn == new IntPtr(-1)) return false;

            INPUT_RECORD[] recs = new INPUT_RECORD[2];
            // KeyDown
            recs[0].EventType = 1; // KEY_EVENT
            recs[0].KeyEvent.bKeyDown = true;
            recs[0].KeyEvent.wRepeatCount = 1;
            recs[0].KeyEvent.wVirtualKeyCode = vk;
            recs[0].KeyEvent.UnicodeChar = c;

            // KeyUp
            recs[1].EventType = 1; // KEY_EVENT
            recs[1].KeyEvent.bKeyDown = false;
            recs[1].KeyEvent.wRepeatCount = 1;
            recs[1].KeyEvent.wVirtualKeyCode = vk;
            recs[1].KeyEvent.UnicodeChar = c;

            int written = 0;
            return WriteConsoleInput(hIn, recs, 2, out written);
        } finally {
            [void]FreeConsole();
        }
    }
}
"@

function Send-ConsoleString([int]$pid, [string]$str) {
    foreach ($ch in $str.ToCharArray()) {
        $vk = [short]0
        if ($ch -eq [char]13) { $vk = 0x0D }
        elseif ($ch -eq '3') { $vk = 0x33 }
        elseif ($ch -eq '1') { $vk = 0x31 }
        $ok = [WinConInput]::SendKey($pid, $ch, $vk)
        Write-Host "Sent '$ch' to $pid : $ok"
    }
}

foreach ($target in @(44992, 14836, 13148)) {
    Write-Host "Unblocking PID $target..."
    Send-ConsoleString $target ("3" + [char]13)
}
"""

with open(r"C:\AbandonWare\demo-1\demo-1\src\scripts\test_unblock_console.ps1", "w", encoding="utf-8") as f:
    f.write(test_cs)

print("Wrote test_unblock_console.ps1")
