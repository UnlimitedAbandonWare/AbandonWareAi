#!/usr/bin/env python3
"""Selective port ownership inspector and read-only vs authorized server restart guard."""
from __future__ import annotations

import json
from pathlib import Path
import socket
import urllib.error
import urllib.request
from typing import Any

try:
    import psutil
except Exception:
    psutil = None

from scripts.orch.eye.schema import SERVER_GUARD_SCHEMA, redact_text, utc_now_iso
from scripts.orch.eye.win32_identity import make_instance_uid, probe_win32_pid, verify_process_identity

MANAGED_SERVICE_PORTS: frozenset[int] = frozenset({
    443, 11434, 11435, 18180, 18181, 18182, 18190, 18191, 18192, 19950,
})
MANAGED_SPRING_PORTS: frozenset[int] = frozenset({
    18180, 18181, 18182, 18190, 18191, 18192, 19950,
})
DYNAMIC_LEASE_PORT_RANGE: tuple[int, int] = (25000, 25999)
NEVER_RESTART_EXES: frozenset[str] = frozenset({"caddy", "caddy.exe"})


def _doc_matches_live_pid(doc: dict[str, Any] | None, pid: int, start_ticks: int | None) -> bool:
    """Verify manifest/lease ownership against BOTH exact live PID AND FILETIME startTicks."""
    if not isinstance(doc, dict) or pid <= 0:
        return False
    try:
        doc_pid = int(doc.get("pid") or doc.get("ownerPid") or 0)
    except (TypeError, ValueError):
        return False
    if doc_pid != pid:
        return False
    doc_ticks = doc.get("pidStart") or doc.get("startTicks") or doc.get("ownerStartTicks")
    if doc_ticks is None or start_ticks is None:
        return False
    try:
        return int(doc_ticks) == int(start_ticks)
    except (TypeError, ValueError):
        return False


def _is_monitored_port(port: int) -> bool:
    return port in MANAGED_SERVICE_PORTS or (DYNAMIC_LEASE_PORT_RANGE[0] <= port <= DYNAMIC_LEASE_PORT_RANGE[1])


def _read_port_leases(repo_root: Path) -> dict[int, dict[str, Any]]:
    lease_dir = repo_root / "var" / "agent-port-lease" / "leases"
    leases: dict[int, dict[str, Any]] = {}
    if not lease_dir.is_dir():
        return leases
    for fp in sorted(lease_dir.glob("*.json")):
        try:
            doc = json.loads(fp.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict):
            continue
        state = str(doc.get("state") or "").lower()
        port = int(doc.get("port") or 0)
        if port > 0 and state in {"reserved", "starting", "running", "unhealthy"}:
            leases[port] = {
                "leaseId": doc.get("leaseId") or fp.stem,
                "owner": doc.get("owner") or "",
                "session": doc.get("session") or "",
                "service": doc.get("service") or "",
                "state": state,
                "pid": int(doc.get("pid") or 0),
                "pidStart": doc.get("pidStart") or doc.get("startTicks"),
            }
    return leases


def _read_rag_launcher_manifests(repo_root: Path) -> dict[int, dict[str, Any]]:
    rag_dir = repo_root / "var" / "rag-launcher"
    manifests: dict[int, dict[str, Any]] = {}
    if not rag_dir.is_dir():
        return manifests
    for fp in sorted(rag_dir.glob("*.json")):
        try:
            doc = json.loads(fp.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict):
            continue
        port = int(doc.get("port") or (doc.get("listener") or {}).get("port") or 0)
        if port > 0:
            manifests[port] = {
                "manifestFile": fp.name,
                "runId": doc.get("runId") or "",
                "jarSha256": doc.get("jarSha256") or doc.get("artifactSha256") or "",
                "pid": int(doc.get("pid") or (doc.get("listener") or {}).get("pid") or 0),
                "pidStart": doc.get("pidStart") or doc.get("startTicks") or (doc.get("listener") or {}).get("pidStart"),
                "updatedAt": doc.get("updatedAt") or doc.get("startedAt") or "",
            }
    return manifests


def collect_port_table(
    raw_processes: dict[int, dict[str, Any]],
    repo_root: Path,
    coord_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Map monitored listening and active TCP connections to verified process instances and leases."""
    leases = _read_port_leases(repo_root)
    manifests = _read_rag_launcher_manifests(repo_root)
    port_auth = (coord_status or {}).get("portAuth") if isinstance(coord_status, dict) else None
    by_port: dict[int, dict[str, Any]] = {}
    errors: list[str] = []

    raw_conns: list[dict[str, Any]] = []
    if psutil is not None:
        try:
            for c in psutil.net_connections(kind="tcp"):
                if c.laddr:
                    raw_conns.append({"port": int(c.laddr.port), "pid": int(c.pid or 0), "status": str(c.status or "").upper()})
        except (psutil.AccessDenied, OSError) as exc:
            errors.append(f"net_connections:{type(exc).__name__}")
    else:
        try:
            from scripts.orch.eye.win32_native_collect import list_win32_tcp_connections
            raw_conns = list_win32_tcp_connections()
        except Exception as exc:
            errors.append(f"win32_tcp:{type(exc).__name__}")

    for c in raw_conns:
        port = int(c["port"])
        if not _is_monitored_port(port):
            continue
        status = str(c["status"]).upper()
        pid = int(c["pid"] or 0)
        entry = by_port.setdefault(port, {
            "port": port,
            "listening": False,
            "ownerPid": 0,
            "ownerUid": "",
            "ownerName": "",
            "ownerStartTicks": None,
            "ownerAccessDenied": False,
            "repoOwned": False,
            "protectedNeverRestart": False,
            "establishedCount": 0,
            "lease": leases.get(port),
            "runtimeManifest": manifests.get(port),
            "portAuthorityHolder": (port_auth or {}).get("worker") if isinstance(port_auth, dict) else None,
        })
        if status in ("ESTABLISHED", "CLOSE_WAIT", "SYN_RECV"):
            entry["establishedCount"] += 1
        if status == "LISTEN":
            entry["listening"] = True
            entry["ownerPid"] = pid
            p_row = raw_processes.get(pid)
            if p_row is None and pid > 0:
                w = probe_win32_pid(pid)
                entry["ownerStartTicks"] = w.get("startTicks")
                entry["ownerUid"] = make_instance_uid(pid, w.get("startTicks"))
                entry["ownerAccessDenied"] = bool(w.get("accessDenied"))
                entry["ownerName"] = "PROTECTED_PID" if w.get("accessDenied") else ("DEAD_PID" if w.get("alive") is False else "UNKNOWN")
            elif p_row is not None:
                entry["ownerStartTicks"] = p_row.get("startTicks")
                entry["ownerUid"] = p_row.get("uid") or ""
                entry["ownerName"] = p_row.get("name") or ""
                entry["ownerAccessDenied"] = bool(p_row.get("accessDenied"))
                cmd_low = str(p_row.get("cmdline") or "").lower()
                root_low = str(repo_root.resolve()).lower()
                entry["repoOwned"] = bool(
                    p_row.get("demo1Owned")
                    or root_low in cmd_low
                    or "lmsapplication" in cmd_low
                    or "g2-runtime" in cmd_low
                    or _doc_matches_live_pid(manifests.get(port), pid, entry["ownerStartTicks"])
                    or _doc_matches_live_pid(leases.get(port), pid, entry["ownerStartTicks"])
                )
                if str(p_row.get("name") or "").strip().lower() in NEVER_RESTART_EXES:
                    entry["protectedNeverRestart"] = True

    for port, lease in leases.items():
        if port not in by_port:
            by_port[port] = {
                "port": port,
                "listening": False,
                "ownerPid": lease.get("pid") or 0,
                "ownerUid": "",
                "ownerName": "",
                "ownerStartTicks": None,
                "ownerAccessDenied": False,
                "repoOwned": True,
                "protectedNeverRestart": False,
                "establishedCount": 0,
                "lease": lease,
                "runtimeManifest": manifests.get(port),
                "portAuthorityHolder": (port_auth or {}).get("worker") if isinstance(port_auth, dict) else None,
            }
    return {"ports": [by_port[k] for k in sorted(by_port)], "errors": errors}


def precheck_server_restart(
    port: int,
    *,
    requester: str,
    role: str = "worker",
    repo_root: Path,
    port_table: list[dict[str, Any]] | None = None,
    coord_status: dict[str, Any] | None = None,
    raw_processes: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Read-only pre-restart safety evaluation (never mutates locks or kills processes)."""
    p_num = int(port)
    if str(role or "").strip().lower() != "coordinator":
        return {
            "schema": SERVER_GUARD_SCHEMA,
            "ok": False,
            "decision": "REFUSE_ROLE_UNAUTHORIZED",
            "port": p_num,
            "requester": requester,
            "reason": "worker_cannot_restart_shared_server_use_enqueue_verify",
            "checkedAtUtc": utc_now_iso(),
        }

    if port_table is None:
        raw = raw_processes or {}
        port_table = collect_port_table(raw, repo_root, coord_status=coord_status)["ports"]
    row = next((r for r in port_table if int(r.get("port") or 0) == p_num), None)

    if p_num == 443 or (row and row.get("protectedNeverRestart")):
        return {
            "schema": SERVER_GUARD_SCHEMA,
            "ok": False,
            "decision": "REFUSE_PROTECTED_PROCESS",
            "port": p_num,
            "requester": requester,
            "reason": "caddy_and_protected_tls_surfaces_must_never_restart",
            "target": row,
            "checkedAtUtc": utc_now_iso(),
        }

    if row and row.get("listening") and (row.get("ownerAccessDenied") or not row.get("repoOwned")):
        return {
            "schema": SERVER_GUARD_SCHEMA,
            "ok": False,
            "decision": "REFUSE_FOREIGN_OR_UNPROVEN_OWNER",
            "port": p_num,
            "requester": requester,
            "reason": "listener_not_proven_owned_by_demo1_workspace",
            "target": row,
            "checkedAtUtc": utc_now_iso(),
        }

    port_auth = (coord_status or {}).get("portAuth") if isinstance(coord_status, dict) else None
    if isinstance(port_auth, dict) and port_auth.get("worker") and port_auth.get("worker") != requester:
        return {
            "schema": SERVER_GUARD_SCHEMA,
            "ok": False,
            "decision": "DEFER_PORT_AUTH_HELD_BY_PEER",
            "port": p_num,
            "requester": requester,
            "holder": port_auth.get("worker"),
            "reason": "another_coordinator_holds_port_restart_authority",
            "target": row,
            "checkedAtUtc": utc_now_iso(),
        }

    lease = (row or {}).get("lease") if isinstance(row, dict) else None
    if isinstance(lease, dict) and lease.get("owner") and lease.get("owner") != requester:
        return {
            "schema": SERVER_GUARD_SCHEMA,
            "ok": False,
            "decision": "DEFER_LEASED_BY_OTHER_SESSION",
            "port": p_num,
            "requester": requester,
            "holder": lease.get("owner"),
            "reason": "dynamic_port_lease_owned_by_peer_session",
            "target": row,
            "checkedAtUtc": utc_now_iso(),
        }

    claims = (coord_status or {}).get("claims") or [] if isinstance(coord_status, dict) else []
    peer_claims = [c.get("worker") for c in claims if isinstance(c, dict) and c.get("worker") != requester]
    est_conns = int((row or {}).get("establishedCount") or 0)
    if p_num in MANAGED_SPRING_PORTS and (peer_claims or est_conns > 0):
        return {
            "schema": SERVER_GUARD_SCHEMA,
            "ok": False,
            "decision": "DEFER_ACTIVE_PEER_WORKLOAD",
            "port": p_num,
            "requester": requester,
            "peerClaimWorkers": peer_claims[:8],
            "establishedConnections": est_conns,
            "reason": "peer_session_claims_or_active_connections_in_flight",
            "target": row,
            "checkedAtUtc": utc_now_iso(),
        }

    return {
        "schema": SERVER_GUARD_SCHEMA,
        "ok": True,
        "decision": "ALLOW_RESTART",
        "port": p_num,
        "requester": requester,
        "priorIdentity": {
            "pid": (row or {}).get("ownerPid") or 0,
            "startTicks": (row or {}).get("ownerStartTicks"),
            "uid": (row or {}).get("ownerUid") or "",
        },
        "reason": "verified_owned_or_free_and_no_peer_contention",
        "checkedAtUtc": utc_now_iso(),
    }


def _http_health_probe(url: str, timeout_sec: float = 2.0) -> dict[str, Any]:
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            code = int(getattr(resp, "status", 200))
            body = redact_text(resp.read(512).decode("utf-8", errors="replace"), max_len=160)
            return {"ok": 200 <= code < 400, "httpStatus": code, "excerpt": body}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "httpStatus": int(exc.code), "excerpt": f"HTTPError:{exc.code}"}
    except Exception as exc:
        return {"ok": False, "httpStatus": None, "excerpt": type(exc).__name__}


def verify_post_restart(
    port: int,
    *,
    prior_pid: int = 0,
    prior_start_ticks: int | None = None,
    repo_root: Path,
    expected_jar_sha256: str = "",
    health_url: str = "",
    raw_processes: dict[int, dict[str, Any]] | None = None,
    probe_fn: Any = None,
    http_probe_fn: Any = None,
) -> dict[str, Any]:
    """Verify old PID exited, new PID bound port, HTTP health passes, and build artifact matches."""
    p_num = int(port)
    old_exited = True
    if int(prior_pid or 0) > 0:
        ident = verify_process_identity(
            int(prior_pid),
            expected_start_ticks=prior_start_ticks,
            probe_fn=probe_fn,
        )
        old_exited = ident["status"] in ("exited", "pid_reused")

    table = collect_port_table(raw_processes or {}, repo_root)["ports"]
    row = next((r for r in table if int(r.get("port") or 0) == p_num), None)
    new_bound = bool(
        row
        and row.get("listening")
        and int(row.get("ownerPid") or 0) > 0
        and row.get("repoOwned")
        and not row.get("protectedNeverRestart")
    )
    if new_bound and int(prior_pid or 0) > 0 and int(row["ownerPid"]) == int(prior_pid):
        if prior_start_ticks is None or row.get("ownerStartTicks") == prior_start_ticks:
            new_bound = False

    target_url = health_url or (f"http://127.0.0.1:{p_num}/actuator/health" if p_num in (18180, 18190) else "")
    if target_url:
        health = (http_probe_fn or _http_health_probe)(target_url)
    else:
        try:
            with socket.create_connection(("127.0.0.1", p_num), timeout=0.5):
                health = {"ok": True, "httpStatus": None, "excerpt": "tcp_connect_ok"}
        except OSError as exc:
            health = {"ok": False, "httpStatus": None, "excerpt": type(exc).__name__}

    manifest_sha = str(((row or {}).get("runtimeManifest") or {}).get("jarSha256") or "")
    build_fresh = True
    if expected_jar_sha256:
        build_fresh = bool(manifest_sha and manifest_sha.lower() == expected_jar_sha256.strip().lower())

    ok = bool(old_exited and new_bound and health.get("ok") and build_fresh)
    return {
        "schema": SERVER_GUARD_SCHEMA,
        "ok": ok,
        "decision": "POST_RESTART_VERIFIED" if ok else "POST_RESTART_INCOMPLETE",
        "port": p_num,
        "oldProcessExited": old_exited,
        "newProcessBound": new_bound,
        "newOwnerPid": (row or {}).get("ownerPid") or 0,
        "newOwnerUid": (row or {}).get("ownerUid") or "",
        "serviceResponsive": bool(health.get("ok")),
        "healthProbe": health,
        "buildFreshnessVerified": build_fresh,
        "observedJarSha256": manifest_sha,
        "checkedAtUtc": utc_now_iso(),
    }
