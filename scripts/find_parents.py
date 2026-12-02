import subprocess
import json

ps_code = """
@(44992, 14836, 13148, 27796, 35192) | ForEach-Object {
    $id = $_
    $p = Get-CimInstance Win32_Process -Filter "ProcessId = $id"
    $pp = if ($p) { Get-CimInstance Win32_Process -Filter "ProcessId = $($p.ParentProcessId)" } else { $null }
    [PSCustomObject]@{
        DevinPid = $id
        ParentPid = if ($p) { $p.ParentProcessId } else { 0 }
        ParentName = if ($pp) { $pp.Name } else { "" }
        ParentCmd = if ($pp) { $pp.CommandLine } else { "" }
    }
} | ConvertTo-Json
"""

res = subprocess.run(["powershell", "-NoProfile", "-Command", ps_code], capture_output=True, text=True)
print(res.stdout)
