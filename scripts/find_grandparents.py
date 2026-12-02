import subprocess
import json

ps_code = """
@(35112, 12984, 43784, 29428, 37864) | ForEach-Object {
    $id = $_
    $p = Get-CimInstance Win32_Process -Filter "ProcessId = $id"
    $pp = if ($p) { Get-CimInstance Win32_Process -Filter "ProcessId = $($p.ParentProcessId)" } else { $null }
    [PSCustomObject]@{
        PsPid = $id
        ParentPid = if ($p) { $p.ParentProcessId } else { 0 }
        ParentName = if ($pp) { $pp.Name } else { "" }
        ParentCmd = if ($pp) { $pp.CommandLine } else { "" }
    }
} | ConvertTo-Json
"""

res = subprocess.run(["powershell", "-NoProfile", "-Command", ps_code], capture_output=True, text=True)
print(res.stdout)
