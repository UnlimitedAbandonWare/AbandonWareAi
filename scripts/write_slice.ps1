$script = @"
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class ConNear3 {
  [DllImport("kernel32.dll", SetLastError=true)] public static extern bool AttachConsole(int dwProcessId);
  [DllImport("kernel32.dll", SetLastError=true)] public static extern bool FreeConsole();
  [DllImport("kernel32.dll", SetLastError=true)] public static extern IntPtr GetStdHandle(int nStdHandle);
  [DllImport("kernel32.dll", SetLastError=true)] public static extern bool GetConsoleScreenBufferInfo(IntPtr h, out CONSOLE_SCREEN_BUFFER_INFO i);
  [DllImport("kernel32.dll", SetLastError=true, CharSet=CharSet.Unicode)] public static extern bool ReadConsoleOutputCharacter(IntPtr h, char[] lp, int n, COORD c, out int read);
  public const int STD_OUTPUT_HANDLE = -11;
  [StructLayout(LayoutKind.Sequential)] public struct COORD { public short X; public short Y; }
  [StructLayout(LayoutKind.Sequential)] public struct SMALL_RECT { public short Left,Top,Right,Bottom; }
  [StructLayout(LayoutKind.Sequential)] public struct CONSOLE_SCREEN_BUFFER_INFO {
    public COORD dwSize; public COORD dwCursorPosition; public short wAttributes; public SMALL_RECT srWindow; public COORD dwMaximumWindowSize;
  }
}
"@
function Get-Slice([int]`$ProcId) {
  [void][ConNear3]::FreeConsole()
  if (-not [ConNear3]::AttachConsole(`$ProcId)) { return "attach_fail `$([Runtime.InteropServices.Marshal]::GetLastWin32Error())" }
  try {
    `$h = [ConNear3]::GetStdHandle([ConNear3]::STD_OUTPUT_HANDLE)
    `$info = New-Object ConNear3+CONSOLE_SCREEN_BUFFER_INFO
    if (-not [ConNear3]::GetConsoleScreenBufferInfo(`$h, [ref]`$info)) { return "info_fail" }
    `$w = [int]`$info.dwSize.X
    `$cy = [int]`$info.dwCursorPosition.Y
    `$start = [Math]::Max(0, `$cy - 20)
    `$end = `$cy + 2
    `$res = @()
    for (`$y=`$start; `$y -le `$end; `$y++) {
      `$buf = New-Object char[] `$w
      `$read = 0
      `$coord = New-Object ConNear3+COORD
      `$coord.X = 0; `$coord.Y = [int16]`$y
      [void][ConNear3]::ReadConsoleOutputCharacter(`$h, `$buf, `$w, `$coord, [ref]`$read)
      `$line = (-join `$buf).TrimEnd()
      if (`$line) { `$res += "`$y | `$line" }
    }
    return `$res -join "`n"
  } finally { [void][ConNear3]::FreeConsole() }
}

foreach (`$p in @(44992, 14836, 27796, 13148, 35192)) {
  Write-Host "=== PID `$p ===" -ForegroundColor Cyan
  Write-Host (Get-Slice `$p)
}
"@
Set-Content -Path "C:\AbandonWare\demo-1\demo-1\src\scripts\read_pids_console.ps1" -Value $script -Encoding UTF8
