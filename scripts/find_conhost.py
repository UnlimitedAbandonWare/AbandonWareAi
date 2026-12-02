import json
import os
import subprocess
import sys

# CREATE_NO_WINDOW keeps the powershell probe from flashing a console window;
# 0 on non-Windows where the flag does not exist.
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0

PS_CODE = r"""
$ErrorActionPreference = 'SilentlyContinue'
$rows = New-Object System.Collections.ArrayList
@(35112, 12984, 43784, 29428, 37864) | ForEach-Object {
    $id = $_
    $p = Get-Process -Id $id -ErrorAction SilentlyContinue
    if ($p) {
        [void]$rows.Add([pscustomobject]@{
            kind = 'probe'; pid = $id; ppid = $null
            handle = [int64]$p.MainWindowHandle; title = [string]$p.MainWindowTitle })
    }
}
Get-Process conhost -ErrorAction SilentlyContinue | ForEach-Object {
    $id = $_.Id
    $w = Get-CimInstance Win32_Process -Filter "ProcessId = $id"
    [void]$rows.Add([pscustomobject]@{
        kind = 'conhost'; pid = $id; ppid = $w.ParentProcessId
        handle = [int64]$_.MainWindowHandle; title = [string]$_.MainWindowTitle })
}
if ($rows.Count -gt 0) { $rows | ConvertTo-Json -Compress }
"""


def _format_row(row):
    kind = row.get("kind")
    pid = row.get("pid")
    handle = row.get("handle")
    title = row.get("title") or ""
    ppid = row.get("ppid")
    ppid_txt = "" if ppid is None else str(ppid)
    if kind == "probe":
        return "PS PID {0} : Handle={1} Title='{2}'".format(pid, handle, title)
    return "ConHost {0} (Parent={1}) : Handle={2} Title='{3}'".format(
        pid, ppid_txt, handle, title)


def _parse_rows(out):
    try:
        data = json.loads(out) if out else []
    except json.JSONDecodeError:
        return None
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return None
    return [r for r in data if isinstance(r, dict)]


def main() -> int:
    want_json = any(a.lower() in ("--json", "-json") for a in sys.argv[1:])
    res = subprocess.run(
        ["powershell", "-NoProfile", "-Command", PS_CODE],
        capture_output=True,
        text=True,
        creationflags=_CREATE_NO_WINDOW,
    )
    out = (res.stdout or "").strip()
    rows = _parse_rows(out)
    if want_json:
        items = rows if rows is not None else []
        summary = {
            "scanned": len(items),
            "conhosts": sum(1 for r in items if r.get("kind") == "conhost"),
            "items": items,
        }
        print(json.dumps(summary, ensure_ascii=False))
        return 0
    if rows is not None:
        for row in rows:
            print(_format_row(row))
    else:
        # Fallback: raw passthrough if the probe emitted unexpected output.
        print(res.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
