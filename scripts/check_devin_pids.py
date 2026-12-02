import subprocess
import json

ps_code = """
Get-Process devin -ErrorAction SilentlyContinue | ForEach-Object {
    $id = $_.Id
    $p = Get-CimInstance Win32_Process -Filter "ProcessId = $id"
    [PSCustomObject]@{
        Id = $id
        CommandLine = $p.CommandLine
    }
} | ConvertTo-Json
"""

res = subprocess.run(["powershell", "-NoProfile", "-Command", ps_code], capture_output=True, text=True)
try:
    data = json.loads(res.stdout)
    if isinstance(data, dict):
        data = [data]
    for item in data:
        print(f"PID: {item.get('Id')} => {item.get('CommandLine')}")
except Exception as e:
    print("Err:", e, res.stdout, res.stderr)
