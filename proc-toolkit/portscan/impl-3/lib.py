# -*- coding: utf-8 -*-
"""portscan impl-3 핵심: fixture/live 스냅샷을 받아 포트-프로세스 조인 결과를 만든다.

전략: live 모드에서는 PowerShell 한 번으로 Get-NetTCPConnection + Win32_Process 를
JSON 으로 받아 파이썬 쪽에서 한 번에 조인한다. fixture 모드는 같은 조인 로직을
파일 데이터에 적용한다. hang_ms > timeout_ms 이면 실제로 기다리지 않고 timeout 을 낸다.
"""
from __future__ import annotations

import json
import subprocess
import time

TOOL = "portscan"
IMPL = "impl-3"

_MAX_SORT = 1 << 30


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _e(cls: str, msg: str, pid=None, port=None, uid=None) -> dict:
    return {"error_class": cls, "message": msg, "pid": pid, "port": port, "uid": uid}


def _proc_index(data: dict):
    """processes/orphans -> (live, dead, errs). 잘못된 레코드는 schema/crash 로 분류."""
    live: dict[int, dict] = {}
    dead: dict[int, dict] = {}
    errs: list[dict] = []
    for i, rec in enumerate(data.get("processes") or []):
        if not isinstance(rec, dict):
            errs.append(_e("schema", f"processes[{i}] not an object: {type(rec).__name__}"))
            continue
        pid = rec.get("pid")
        if pid is None:
            errs.append(_e("crash", f"processes[{i}] pid is null; naive pid index would raise",
                           uid=rec.get("uid")))
            continue
        if not _is_int(pid):
            errs.append(_e("schema", f"processes[{i}].pid not an int: {pid!r}", uid=rec.get("uid")))
            continue
        name = rec.get("name")
        if name is not None and not isinstance(name, str):
            errs.append(_e("schema", f"processes[{i}].name not a string: {name!r}", pid=pid))
        (live if rec.get("alive", True) else dead)[pid] = rec
    for rec in data.get("orphans") or []:
        if isinstance(rec, dict) and _is_int(rec.get("pid")):
            dead[rec["pid"]] = rec  # orphan = 죽은 소유자, live 로 올리지 않는다
    return live, dead, errs


def _scan_conns(data: dict, live, dead, live_known: bool):
    """connections -> findings((local_port,pid) 정렬) + 에러 목록."""
    findings: list[dict] = []
    errs: list[dict] = []
    for i, rec in enumerate(data.get("connections") or []):
        if not isinstance(rec, dict):
            errs.append(_e("schema", f"connections[{i}] not an object"))
            continue
        pid, lp = rec.get("pid"), rec.get("local_port")
        bad = False
        for key, val in (("local_port", lp), ("remote_port", rec.get("remote_port")), ("pid", pid)):
            if val is not None and not _is_int(val):
                errs.append(_e("schema", f"connections[{i}].{key} not an int: {val!r}",
                               port=lp if _is_int(lp) else None))
                bad = True
        if bad:
            continue  # 깨진 행에서 가짜 정상행을 만들지 않는다
        if pid is None:
            errs.append(_e("crash", f"connections[{i}] pid is null; cannot join owner", port=lp))
        holder = (live or {}).get(pid) or dead.get(pid) or {}
        leftover = bool(live_known and (pid is None or pid not in (live or {})))
        if pid is not None and leftover:
            uid = holder.get("uid")
            errs.append(_e("zombie", f"port {lp} bound by dead/orphan pid {pid}", pid, lp, uid))
        findings.append({
            "proto": rec.get("proto"), "local_addr": rec.get("local_addr"), "local_port": lp,
            "remote_addr": rec.get("remote_addr"), "remote_port": rec.get("remote_port"),
            "state": rec.get("state"), "pid": pid,
            "process_name": holder.get("name"), "uid": holder.get("uid"),
            "leftover": leftover,
        })
    findings.sort(key=lambda f: (f["local_port"] if _is_int(f["local_port"]) else _MAX_SORT,
                                 f["pid"] if _is_int(f["pid"]) else _MAX_SORT))
    return findings, errs


def _perm_errors(data: dict) -> list[dict]:
    return [_e("permission", f"access denied opening pid {p} (WinError 5)", pid=p)
            for p in (data.get("access_denied_pids") or []) if _is_int(p)]


def _result(case: str, findings, errs, elapsed_ms: int, strategy: str) -> dict:
    primary = errs[0]["error_class"] if errs else None
    return {
        "tool": TOOL, "impl": IMPL, "case": case,
        "ok": True,
        "error_class": primary,
        "message": f"{len(findings)} findings, {len(errs)} errors",
        "pid": None, "port": None, "uid": None,
        "findings": findings,
        "errors": errs,
        "meta": {"elapsed_ms": elapsed_ms, "strategy": strategy},
    }


def scan_fixture(case: str, data: dict, timeout_ms: int) -> dict:
    t0 = time.perf_counter()
    errs: list[dict] = []
    if not isinstance(data, dict):
        errs.append(_e("schema", "fixture root is not an object"))
        return _result(case, [], errs, _ms(t0), "fixture-join")
    hang = data.get("hang_ms")
    if _is_int(hang) and hang > timeout_ms:
        # hang_ms 만큼 실제로 기다리지 않고 즉시 timeout 처리한다
        errs.append(_e("timeout", f"hang_ms {hang} > --timeout-ms {timeout_ms}; wait skipped"))
    live, dead, perrs = _proc_index(data)
    findings, cerrs = _scan_conns(data, live, dead, live_known=True)
    errs.extend(perrs)
    errs.extend(cerrs)
    errs.extend(_perm_errors(data))
    return _result(case, findings, errs, _ms(t0), "fixture-join")


# live 스냅샷: 파워셸 한 번에 두 표를 JSON 으로 받아 파이썬에서 조인한다
_LIVE_PS = r"""
$ErrorActionPreference='SilentlyContinue'
$conns = @()
Get-NetTCPConnection | ForEach-Object {
  $conns += [pscustomobject]@{proto='tcp';local_addr=$_.LocalAddress;local_port=$_.LocalPort;remote_addr=$_.RemoteAddress;remote_port=$_.RemotePort;state=[string]$_.State;pid=$_.OwningProcess}
}
Get-NetUDPEndpoint | ForEach-Object {
  $conns += [pscustomobject]@{proto='udp';local_addr=$_.LocalAddress;local_port=$_.LocalPort;remote_addr=$null;remote_port=$null;state='Listen';pid=$_.OwningProcess}
}
$procs = @()
Get-CimInstance Win32_Process | ForEach-Object {
  $sid = $null
  try { $sid = (Invoke-CimMethod -InputObject $_ -MethodName GetOwnerSid).Sid } catch {}
  $procs += [pscustomobject]@{pid=$_.ProcessId;name=$_.Name;uid=$sid;alive=$true}
}
@{processes=$procs;connections=$conns} | ConvertTo-Json -Depth 3 -Compress
"""


def scan_live(timeout_ms: int) -> dict:
    t0 = time.perf_counter()
    wait_s = max(timeout_ms, 30000) / 1000.0  # live 조회는 OS 왕복이 필요해 최소 30s 허용
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _LIVE_PS],
            capture_output=True, text=True, timeout=wait_s,
        )
    except subprocess.TimeoutExpired:
        errs = [_e("timeout", f"powershell live query exceeded {wait_s}s")]
        return _result("schema", [], errs, _ms(t0), "ps-json-join")
    except Exception as exc:
        return _result("schema", [], [_e("crash", f"powershell spawn failed: {type(exc).__name__}")],
                       _ms(t0), "ps-json-join")
    try:
        data = json.loads(proc.stdout or "{}")
    except Exception as exc:
        return _result("schema", [], [_e("schema", f"powershell JSON parse failed: {exc}")],
                       _ms(t0), "ps-json-join")
    live, dead, perrs = _proc_index(data)
    live_known = bool(live)
    findings, cerrs = _scan_conns(data, live, dead, live_known=live_known)
    errs = perrs + cerrs
    if not live_known and (data.get("connections") or []):
        errs.append(_e("permission", "process table unavailable; leftover not evaluated"))
    return _result("schema", findings, errs, _ms(t0), "ps-json-join")


def fallback_result(case: str, exc: Exception) -> dict:
    """impl 자체가 죽기 직전에도 result.json 형태를 유지한다."""
    valid = ("crash", "zombie", "timeout", "permission", "schema")
    return {
        "tool": TOOL, "impl": IMPL,
        "case": case if case in valid else "schema",
        "ok": False,
        "error_class": "crash",
        "message": f"impl failure: {type(exc).__name__}",
        "pid": None, "port": None, "uid": None,
        "findings": [], "errors": [_e("crash", f"{type(exc).__name__}: {exc}")],
        "meta": {"elapsed_ms": 0, "strategy": "fallback"},
    }


def _ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)
