#!/usr/bin/env python3
"""Inspect local TCP listeners, active sockets, and recorded Agent Eye authority."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Callable, Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.agent_eye.win32_proc import probe_process
from scripts.agent_port_lease import AgentPortLease
from scripts.central_exec_coordinator import machine_host_hash

try:
    import psutil
except ImportError:
    psutil = None

FIXED_PORTS = frozenset({443, 11434, 11435, 19950})
SOCKET_STATES = frozenset({"LISTEN", "ESTABLISHED", "SYN_RECV", "CLOSE_WAIT"})
MANIFEST_SCHEMA = "awx.chat_ui_owned_runtime.v1"
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
MILLISECOND = timedelta(milliseconds=1)
Row = dict[str, Any]
Probe = Callable[[int], Row]
SocketOwners = dict[int, dict[int, Counter[str]]]


def is_managed_port(port: int) -> bool:
    return port in FIXED_PORTS or 18180 <= port <= 18192 or 25000 <= port <= 25999


def _number(value: Any) -> int:
    if type(value) is int:
        return value if value > 0 else 0
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 20:
        return int(value)
    return 0


def _read_json(path: Path, errors: list[str]) -> Row:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(value, dict):
            return value
        errors.append(f"{path.name}:invalid_object")
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        errors.append(f"{path.name}:{type(exc).__name__}")
    return {}


def _tcp_connections() -> tuple[list[Row], str, list[str]]:
    errors = []
    if psutil is not None:
        try:
            rows = psutil.net_connections(kind="tcp")
            return [{"port": row.laddr.port, "pid": row.pid, "status": row.status}
                    for row in rows if row.laddr], "psutil", errors
        except (OSError, psutil.Error, NotImplementedError) as exc:
            errors.append(f"psutil:{type(exc).__name__}")
    if os.name == "nt":
        from scripts.orch.eye.win32_native_collect import list_win32_tcp_connections

        try:
            return list_win32_tcp_connections(), "win32", errors
        except (OSError, ValueError) as exc:
            errors.append(f"win32:{type(exc).__name__}")
    return [], "unavailable", errors or ["tcp_backend_unavailable"]


def _live_start_ms(probe: Row, sample_ms: int) -> int | None:
    start_ms = _number(probe.get("create_time_ms"))
    # A PID created after enumeration began may belong to a replacement process.
    return start_ms if probe.get("alive") is True and 0 < start_ms <= sample_ms else None


def _record_matches_ticks(recorded: Any, probe: Row) -> bool | None:
    expected = _number(recorded)
    observed = _number(probe.get("start_ticks"))
    if not expected or not observed or probe.get("alive") is not True:
        return None
    return expected == observed


def _port_auth(record: Any, probe: Probe) -> Row | None:
    if not isinstance(record, dict) or not record:
        return None
    pid = _number(record.get("pid"))
    host = record.get("hostHash") or record.get("ownerHostHash")
    result = {key: record.get(key) for key in ("worker", "role", "expiresAt")}
    result.update(pid=pid or None, create_time_ms=None, identityStatus="unverified")
    if not host or not pid:
        return result
    if host != machine_host_hash():
        result["identityStatus"] = "foreign_host"
        return result
    observed = probe(pid)
    match = _record_matches_ticks(record.get("pidStart"), observed)
    if match is True:
        result.update(create_time_ms=observed.get("create_time_ms"), identityStatus="matched")
    elif match is False:
        result["identityStatus"] = "pid_reused"
    elif observed.get("alive") is False:
        result["identityStatus"] = "exited"
    return result


def _socket_owners(connections: Iterable[Row]) -> SocketOwners:
    ports: SocketOwners = {}
    for row in connections:
        port = _number(row.get("port"))
        state = row.get("status")
        if is_managed_port(port) and state in SOCKET_STATES:
            pid = _number(row.get("pid"))
            ports.setdefault(port, {}).setdefault(pid, Counter())[state] += 1
    return ports


def _port_leases(root: Path, sockets: SocketOwners, live: dict[int, Row], now: datetime) -> dict[int, list[Row]]:
    tool = AgentPortLease(root)
    result: dict[int, list[Row]] = {}
    for record in tool.list_leases():
        if not isinstance(record, dict):
            continue
        port = _number(record.get("port"))
        if not is_managed_port(port) or not tool.holds_port(record, now):
            continue
        pid = _number(record.get("pid"))
        row = {key: record.get(key) for key in ("leaseId", "owner", "session", "service", "state", "expiresAt")}
        row.update(pid=pid or None, listenerMatch=None)
        if sockets.get(port, {}).get(pid, {}).get("LISTEN"):
            row["listenerMatch"] = _record_matches_ticks(record.get("processCreateTime"), live.get(pid, {}))
        result.setdefault(port, []).append(row)
    return result


def _root_hash(root: Path) -> str:
    canonical = str(root).strip().rstrip("\\/").lower()
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _iso_epoch_ms(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (date - EPOCH) // MILLISECOND if date.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _runtime_manifests(
    root: Path, sockets: SocketOwners, live: dict[int, Row], errors: list[str],
) -> dict[int, list[Row]]:
    launch_dir = root / "var" / "rag-launcher"
    root_hash = _root_hash(root)
    result: dict[int, list[Row]] = {}
    for path in sorted(launch_dir.glob("*/spring-owned.json")):
        record = _read_json(path, errors)
        if record.get("schemaVersion") != MANIFEST_SCHEMA or record.get("rootHash") != root_hash:
            continue
        listener = record.get("listener")
        ports = record.get("ports")
        if not isinstance(listener, dict) or not isinstance(ports, dict):
            continue
        pid = _number(listener.get("processId"))
        start_ms = _iso_epoch_ms(listener.get("creationDate"))
        if start_ms is None or start_ms != live.get(pid, {}).get("create_time_ms"):
            continue
        for port in sorted({_number(ports.get(key)) for key in ("server", "management", "netty")}):
            if pid in sockets.get(port, {}):
                result.setdefault(port, []).append({"manifest": path.relative_to(launch_dir).as_posix(),
                                                    "runtimeRole": record.get("runtimeRole"),
                                                    "pid": pid, "create_time_ms": start_ms})
    return result


def _build_port_table(root: Path, connections: Iterable[Row], sample_ms: int, probe: Probe, errors: list[str]) -> Row:
    sockets = _socket_owners(connections)
    pids = {pid for owners in sockets.values() for pid in owners if pid}
    observed = {pid: probe(pid) for pid in sorted(pids)}
    live = {pid: row for pid, row in observed.items() if _live_start_ms(row, sample_ms) is not None}
    now = EPOCH + sample_ms * MILLISECOND
    leases = _port_leases(root, sockets, live, now)
    manifests = _runtime_manifests(root, sockets, live, errors) if live else {}
    coord = _read_json(root / "var" / "central-coord" / "state.json", errors)
    auth = _port_auth(coord.get("portAuth"), lambda pid: observed[pid] if pid in observed else probe(pid))
    return {
        "ports": [
            {"port": port, "owners": [
                {"pid": pid or None, "create_time_ms": live.get(pid, {}).get("create_time_ms"),
                 "states": dict(sorted(states.items()))}
                for pid, states in sorted(sockets.get(port, {}).items())
            ], "leases": leases.get(port, []), "runtimeManifests": manifests.get(port, [])}
            for port in sorted(sockets.keys() | leases.keys())
        ],
        "portAuth": auth,
        "errors": sorted(set(errors)),
    }


def collect_port_table(repo_root: Path = REPO_ROOT) -> Row:
    """Group sockets by local service port and PID, with counts per TCP state.

    A missing creation time leaves an observed socket unattributed. Leases are
    reservations with an optional listener identity match. Port authority is
    global, and launcher manifests are included only when the process matches.
    """
    sample_ms = time.time_ns() // 1_000_000
    connections, source, errors = _tcp_connections()
    table = _build_port_table(Path(repo_root).resolve(), connections, sample_ms, probe_process, errors)
    return {"tcpSource": source, **table}


def _self_test_table() -> Row:
    from unittest.mock import patch

    root = REPO_ROOT
    now = 1_700_000_001_000
    start = 1_700_000_000_123
    ticks = 133_444_736_001_234_560
    probes = {
        50: {"alive": True, "create_time_ms": start, "start_ticks": ticks},
        51: {"alive": True, "create_time_ms": now + 1},
        52: {"alive": True, "create_time_ms": start, "start_ticks": ticks},
    }
    tcp = [
        {"port": 18183, "pid": 50, "status": "LISTEN"},
        {"port": 18183, "pid": 50, "status": "ESTABLISHED"},
        {"port": 18183, "pid": 52, "status": "LISTEN"},
        {"port": 18184, "pid": 50, "status": "CLOSE_WAIT"},
        {"port": 18192, "pid": 51, "status": "LISTEN"},
        {"port": 443, "pid": 0, "status": "ESTABLISHED"},
        {"port": 18193, "pid": 50, "status": "LISTEN"},
        {"port": 11434, "pid": 50, "status": "TIME_WAIT"},
    ]
    base = {"port": 18183, "pid": 50, "state": "running", "processCreateTime": ticks}
    leases = [
        {**base, "leaseId": "apl-current"},
        {**base, "leaseId": "apl-reused", "processCreateTime": ticks - 1},
        {**base, "leaseId": "apl-expired", "expiresAt": "2000-01-01T00:00:00Z"},
        {"leaseId": "apl-reserved", "port": 25999, "state": "reserved"},
        {"leaseId": "apl-cleanup", "port": 25000, "state": "cleanup_pending",
         "expiresAt": "2000-01-01T00:00:00Z"},
    ]
    manifest = {
        "schemaVersion": "awx.chat_ui_owned_runtime.v1",
        "rootHash": _root_hash(root),
        "ports": {"server": 18183, "management": 18184},
        "listener": {"processId": 50, "creationDate": "2023-11-14T22:13:20.1234560Z"},
    }
    launch_dir = root / "var" / "rag-launcher"
    short_manifest = "fixture/spring-owned.json"
    auth = {"worker": "fixture-coordinator", "pid": 52, "pidStart": ticks,
            "hostHash": machine_host_hash()}
    docs = {
        launch_dir / short_manifest: manifest,
        launch_dir / "stale/spring-owned.json": {
            **manifest, "listener": {"processId": 50, "creationDate": "2020-01-01T00:00:00Z"},
        },
        root / "var" / "central-coord" / "state.json": {"portAuth": auth},
    }
    manifest_paths = sorted(path for path in docs if path.name == "spring-owned.json")
    with patch.object(Path, "glob", return_value=iter(manifest_paths)), patch.object(
        AgentPortLease, "list_leases", return_value=leases,
    ), patch(
        f"{__name__}._read_json", side_effect=lambda path, _errors: docs.get(path, {}),
    ):
        return _build_port_table(root, tcp, now, lambda pid: probes.get(pid, {}), [])


def _self_test() -> None:
    table = _self_test_table()
    ports = {row["port"]: row for row in table["ports"]}
    _check(is_managed_port(18180) and is_managed_port(25000), "range starts")
    _check(all(is_managed_port(port) for port in (11434, 11435, 19950, 443)), "fixed ports")
    _check(not any(map(is_managed_port, (18179, 18193, 24999, 26000))), "outside ranges")
    _check(set(ports) == {443, 18183, 18184, 18192, 25000, 25999}, "managed observations")
    first, second = ports[18183]["owners"]
    _check(first == {"pid": 50, "create_time_ms": 1_700_000_000_123,
                     "states": {"ESTABLISHED": 1, "LISTEN": 1}}, "owner and socket counts")
    _check(second["pid"] == 52 and second["states"] == {"LISTEN": 1}, "second listener")
    _check(ports[18192]["owners"][0]["create_time_ms"] is None, "post-snapshot process")
    _check(ports[443]["owners"][0]["pid"] is None, "unattributed socket")
    lease_matches = {row["leaseId"]: row["listenerMatch"] for row in ports[18183]["leases"]}
    _check(lease_matches == {"apl-current": True, "apl-reused": False}, "exact lease identity")
    _check(not ports[25999]["owners"] and len(ports[25999]["leases"]) == 1, "reserved port")
    _check(ports[25000]["leases"][0]["state"] == "cleanup_pending", "cleanup reservation held")
    for port in (18183, 18184):
        _check([row["manifest"] for row in ports[port]["runtimeManifests"]] == ["fixture/spring-owned.json"],
               "current launcher manifest on declared ports")
    _check(table["portAuth"]["identityStatus"] == "matched", "coordinator process identity")
    _check(_port_auth({"pid": 52, "hostHash": "foreign"}, lambda _: {})["identityStatus"]
           == "foreign_host", "remote authority must not match a local PID")


def _check(condition: bool, label: str) -> None:
    if not condition:
        raise AssertionError(label)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        _self_test()
        print("port_inspector self-test PASS")
        return 0
    table = collect_port_table()
    print(json.dumps(table, indent=2))
    return int(table["tcpSource"] == "unavailable")


if __name__ == "__main__":
    raise SystemExit(main())
