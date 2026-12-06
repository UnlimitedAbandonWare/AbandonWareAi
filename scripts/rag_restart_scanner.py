#!/usr/bin/env python3
"""Inspect restart readiness for the local RAG runtime without modifying it."""
from __future__ import annotations

import argparse
import errno
import hashlib
import http.client
import importlib
import json
import os
import re
import socket
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import central_exec_coordinator as coord

try:
    import psutil
except ImportError:
    psutil = None

SCHEMA = "awx.rag_restart_scan.v1"
ROOT = Path(__file__).resolve().parent.parent
PORTS = {"main": 18180, "dev": 18190}
TIMEOUT = 1.25
IMPACT_DIRS = ("main/java", "main/resources", "gradle", "run/g2-runtime", "configs")
IMPACT_FILES = {
    "start-rag.bat", "close-rag.bat", "forcerestart-rag.bat", "gradlew", "gradlew.bat",
    "scripts/start_rag_stack.ps1", "scripts/stop_rag_stack.ps1",
    "scripts/post_boot_recover.py", "scripts/git_ship.py", "data/train_rag.jsonl",
}
NON_IMPACT_DIRS = ("docs", "scripts", "data/agent-handoff")
ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def read_json(path, default=None):
    try:
        try:
            raw = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            raw = path.read_text(encoding="utf-8-sig", errors="replace")
        return json.loads(raw)
    except (OSError, ValueError):
        return default


def mapping(value):
    return value if isinstance(value, dict) else {}


def rows(value):
    if isinstance(value, dict):
        value = list(value.values())
    return [mapping(row) for row in value] if isinstance(value, (list, tuple)) else []


def positive_int(value):
    try:
        number = int(value)
        return number if number > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def clean_id(value):
    return value if isinstance(value, str) and ID_PATTERN.fullmatch(value) else None


def under(path, folder):
    return path == folder or path.startswith(folder + "/")


def path_name(repo, value):
    text = str(value or "").replace("\\", "/").strip()
    if os.path.isabs(text):
        try:
            text = Path(text).relative_to(repo).as_posix()
        except ValueError:
            return "<unknown>"
    try:
        coord.canon(text)
        return text.removeprefix("./")
    except coord.CoordError:
        return "<unknown>"


def optional_hooks(name, *functions):
    path = ROOT / "scripts" / (name + ".py")
    if not path.is_file():
        return (None,) * len(functions)
    # Importing optional dependencies under a caller with bytecode enabled
    # could create cache files. The CLI runs with -B; other callers can reuse
    # an already loaded helper or get the same conservative built-in checks.
    try:
        module = importlib.import_module(name) if sys.dont_write_bytecode else sys.modules.get(name)
        return tuple(getattr(module, function, None) for function in functions)
    except (OSError, ImportError, SyntaxError, AttributeError, ValueError):
        return (None,) * len(functions)


def blocks_path(path, active_build):
    path = path.lower()
    if under(path, "src/test/java"):
        return active_build
    if path in IMPACT_FILES or path.startswith(("build.gradle", "settings.gradle")):
        return True
    if any(under(path, folder) for folder in IMPACT_DIRS):
        return True
    return not (path.endswith(".md") or path in {"uaw.txt", "abandon_x.txt"}
                or any(under(path, folder) for folder in NON_IMPACT_DIRS))


def path_impact(paths, active_build, classifier):
    if not paths or any(blocks_path(path, active_build) for path in paths):
        return True
    classify, detail = classifier
    helpers = [path for path in paths if under(path.lower(), "scripts") and not path.lower().endswith(".md")]
    try:
        if classify and helpers:
            result = mapping(classify(helpers))
            return result.get("blocksRestart") is True or bool(result.get("serverAffectingPaths"))
        if detail:
            return any(row.get("blocking") is True and row.get("reason") != "unknown-fail-closed"
                       for row in (mapping(detail(path)) for path in helpers))
    except (TypeError, ValueError, OSError):
        return False
    return False


def git_paths(repo):
    """Porcelain -z avoids quoted filenames and distinguishes rename sources."""
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "status",
             "--porcelain=v1", "-z", "--untracked-files=all"],
            cwd=repo, capture_output=True, encoding="utf-8", errors="replace",
            timeout=5, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    fields = iter(proc.stdout.split("\0"))
    paths = []
    for entry in fields:
        if len(entry) >= 4:
            paths.append(entry[3:])
            if "R" in entry[:2] or "C" in entry[:2]:
                paths.append(next(fields, ""))
    return paths


def resolved_path_text(value, base=None):
    text = str(value or "").strip().strip('"')
    if not text:
        return None
    try:
        path = Path(text)
        if not path.is_absolute():
            if base is None:
                return None
            path = Path(base) / path
        return str(path.resolve()).lower().replace("\\", "/")
    except (OSError, RuntimeError, TypeError, ValueError):
        return None


def process_probe(pid, record, repo, target, port):
    alive = pid_alive(pid)
    result = {"pidAlive": alive, "cmdLineMatched": None}
    if alive is not True or psutil is None:
        return result
    try:
        proc = psutil.Process(pid)
        if proc.name().lower() not in {"java", "java.exe", "javaw.exe"}:
            return {**result, "cmdLineMatched": False}
        raw_args = proc.cmdline()
        args = [arg.lower().replace("\\", "/") for arg in raw_args]
        argfile = resolved_path_text(record.get("argfile"), repo)
        try:
            cwd = proc.cwd()
        except (OSError, psutil.Error):
            cwd = None
        managed = False
        if argfile:
            for index, arg in enumerate(args):
                token = str(raw_args[index]).strip().strip('"')
                if not arg.startswith("@") or not token.startswith("@"):
                    continue
                legacy = (arg == "@" + argfile
                          or argfile.endswith("/" + arg[1:]))
                resolved = resolved_path_text(token[1:], cwd)
                if legacy or (resolved and resolved == argfile):
                    managed = True
                    break
        root = repo.as_posix().lower()
        direct = ("com.example.lms.lmsapplication" in args
                  and any(root in arg for arg in args)
                  and (f"--server.port={port}" in args or f"--awx.runtime.role={target}" in args))
        return {**result, "cmdLineMatched": bool(managed or direct)}
    except (OSError, psutil.Error):
        return result


def pid_alive(pid):
    return {"alive": True, "exited": False}.get(coord.pid_state(pid)[0])


def pid_identity(pid):
    """Return ('alive'|'exited'|'unknown', start_ticks, created_utc) without killing or modifying state."""
    state, ticks = coord.pid_state(pid)
    created_utc = None
    if state == "alive" and ticks:
        try:
            created_utc = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=int(ticks) // 10)
        except (OverflowError, TypeError, ValueError):
            created_utc = None
    elif state == "alive" and psutil is not None:
        try:
            created_utc = datetime.fromtimestamp(psutil.Process(int(pid)).create_time(), tz=timezone.utc)
        except (OSError, psutil.Error, ValueError, TypeError):
            created_utc = None
    return {"state": state, "ticks": ticks, "createdUtc": created_utc}


def port_probe(port):
    if psutil is not None:
        try:
            listeners = {row.pid for row in psutil.net_connections(kind="tcp")
                         if row.status == psutil.CONN_LISTEN and row.laddr.port == port}
            if listeners:
                return {"portBound": True, "listenerPids": sorted(pid for pid in listeners if pid)}
        except (OSError, psutil.Error):
            pass
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=TIMEOUT):
            return {"portBound": True}
    except OSError:
        return {"portBound": False}


def http_probe(port):
    if not 1 <= port <= 65535:
        return None
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=TIMEOUT)
    try:
        conn.request("GET", "/actuator/health")
        return conn.getresponse().status
    except (OSError, http.client.HTTPException):
        return None
    finally:
        conn.close()


def release_id(record):
    release = record.get("release")
    return (clean_id(record.get("release_id") or record.get("releaseId") or record.get("id"))
            or (clean_id(Path(release).name) if isinstance(release, str) else None))


def jar_build_id(path):
    try:
        with ZipFile(path) as archive:
            name = "BOOT-INF/classes/git.properties"
            if archive.getinfo(name).file_size > 65536:
                return None
            properties = archive.read(name).decode("utf-8-sig", errors="replace")
            ids = re.findall(r"^awx\.build\.id=([A-Za-z0-9._-]{1,128})\s*$", properties, re.MULTILINE)
            return ids[0] if len(ids) == 1 else None
    except (OSError, ValueError, KeyError, BadZipFile, RuntimeError):
        return None


def server_process(repo, runtime, target, port, skip_http, probes):
    record = mapping(read_json(runtime / f"{target}.json"))
    configured = positive_int(record.get("port"))
    port = port or (configured if configured and configured <= 65535 else PORTS[target])
    pid = positive_int(record.get("pid"))
    release = release_id(record)
    release_dir = runtime / "releases" / release if release else None
    manifest = mapping(read_json(release_dir / "manifest.json")) if release_dir else {}
    build = clean_id(record.get("buildId") or record.get("build_id") or manifest.get("buildId"))
    if release_dir and not build:
        build = jar_build_id(release_dir / "app.jar")
    process = None
    if pid is not None:
        process = probes["process"](pid) if "process" in probes else process_probe(pid, record, repo, target, port)
    alive = process if isinstance(process, bool) else mapping(process).get("pidAlive")
    matched = mapping(process).get("cmdLineMatched")
    listener = None if skip_http else probes.get("port", port_probe)(port)
    bound = listener if isinstance(listener, bool) else mapping(listener).get("portBound")
    owners = mapping(listener).get("listenerPids") or [mapping(listener).get("pid")]
    health = None
    if not skip_http:
        health = probes["http"](port) if "http" in probes else http_probe(port + 1)
        if health is None and "http" not in probes:
            health = http_probe(port)
    status = mapping(health).get("httpStatus") if isinstance(health, dict) else health
    build = clean_id(mapping(health).get("buildId")) or build
    running = alive is True or bound is True
    observed_owners = {owner for owner in owners if positive_int(owner)}
    owner_matches = observed_owners == {pid} if pid and observed_owners else None
    service_observed = owner_matches if owner_matches is not None else bound is True and status == 200
    return {"running": running, "pid": pid, "pidAlive": alive, "port": port,
            "portBound": bound, "httpStatus": status, "releaseId": release, "buildId": build,
            "verifiedRagProcess": bool(alive and matched and service_observed), "cmdLineMatched": matched,
            "listenerOwnerMatched": owner_matches}


def mtime(path):
    try:
        return path.stat().st_mtime_ns if path.is_file() else None
    except OSError:
        return None


def scoped_source(repo, paths):
    digest = hashlib.sha256()
    newest = 0
    for path in sorted(paths):
        timestamp = None if path == "<unknown>" else mtime(repo / path)
        newest = max(newest, timestamp or 0)
        digest.update(f"{path}\0{timestamp}\n".encode("utf-8", errors="replace"))
    return digest.hexdigest(), newest


def build_and_source(repo, runtime, server, changed, builds, classify):
    paths = sorted({path_name(repo, path) for path in (changed or [])})
    affecting = [path for path in paths if path_impact([path], builds, classify)]
    ignored = sorted(set(paths) - set(affecting))
    fingerprint, newest_source = scoped_source(repo, affecting)
    release = server["releaseId"]
    running_jar = runtime / "releases" / release / "app.jar" if release else None
    running_mtime = (mtime(running_jar) or mtime(running_jar.with_name("manifest.json"))) if running_jar else None
    jars = [(mtime(path) or 0, path) for path in (repo / "build/libs").glob("*.jar")
            if not path.name.endswith(("-plain.jar", "-sources.jar", "-javadoc.jar"))]
    latest_mtime, latest_jar = max(jars, default=(0, None))
    latest_id = jar_build_id(latest_jar) if latest_jar else None
    artifact_newer = bool(running_mtime and latest_mtime > running_mtime)
    distinct_build = latest_id != server["buildId"] if latest_id and server["buildId"] else None
    stale = bool(server["running"] and running_mtime and (
        newest_source > running_mtime or (artifact_newer and distinct_build is not False)))
    return {"runningBuildId": server["buildId"], "runningReleaseId": release,
            "latestBuildId": latest_id, "changedFiles": paths, "serverAffectingChanges": affecting,
            "nonBlockingChanges": ignored, "sourceDirty": bool(paths) if changed is not None else None,
            "staleBuildDetected": stale, "latestArtifactNewer": artifact_newer,
            "sourceFingerprint": fingerprint if changed is not None else None,
            "sourceFingerprintBasis": "changed_path_mtime"}


def byte_lock_held(path):
    """Probe the existing byte/flock while holding only a read-only handle."""
    try:
        with path.open("rb") as handle:
            if os.name == "nt":
                import msvcrt
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBRLCK, 1)
                except OSError as exc:
                    if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                        return True
                    raise
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
                fcntl.flock(handle, fcntl.LOCK_UN)
        return False
    except FileNotFoundError:
        return False
    except OSError as exc:
        if getattr(exc, "winerror", None) in {32, 33} or exc.errno in {errno.EAGAIN, errno.EDEADLK}:
            return True
        return None


def _entry_latest_timestamp(entry):
    stamps = []
    for key in ("heartbeatAtUtc", "lastSourceChangeAtUtc", "begunAtUtc",
                "updatedAtUtc", "acquiredAtUtc", "createdAtUtc"):
        parsed = coord.parse_iso(entry.get(key))
        if parsed is not None and parsed.tzinfo is not None:
            stamps.append(parsed)
    return max(stamps) if stamps else None


def lock_row(kind, path, entry, now, pid_probe, run_lookup=None, pid_identity_probe=None):
    pid = entry.get("pid", entry.get("ownerPid", entry.get("launcherPid", entry.get("ownerProcessId"))))
    disposition, reason = coord.inspect_claim_liveness(
        {**entry, "pid": pid}, now=now, pid_alive_fn=pid_probe, run_lookup=run_lookup)
    pid_num = positive_int(pid)
    host = str(entry.get("hostHash") or entry.get("ownerHostHash") or "").lower()
    if (disposition == "live" and pid_num is not None and pid_identity_probe is not None
            and (not host or host == coord.machine_host_hash())):
        ident = pid_identity_probe(pid_num) or {}
        state = ident.get("state")
        if state == "exited":
            disposition, reason = "reclaimable", "dead_pid"
        elif state == "alive":
            expected_ticks = None
            for key in ("pidStart", "ownerPidStart", "startTicks"):
                if entry.get(key) is not None:
                    try:
                        expected_ticks = int(entry[key])
                    except (TypeError, ValueError):
                        expected_ticks = None
                    break
            live_ticks = ident.get("ticks")
            live_created = ident.get("createdUtc")
            recorded_ts = _entry_latest_timestamp(entry)
            if expected_ticks is not None and live_ticks is not None and int(live_ticks) != expected_ticks:
                disposition, reason = "reclaimable", "owner_pid_reused"
            elif live_created is not None and recorded_ts is not None and live_created > recorded_ts:
                disposition, reason = "reclaimable", "owner_pid_reused"
    return {"kind": kind, "path": str(path), "id": entry.get("id") or entry.get("editBatchId"),
            "pid": pid_num, "classification": disposition, "reason": reason}


def file_lock(path, kind, now, pid_probe, classify_launcher=None, *, byte_lock=False):
    if not path.exists():
        return None
    entry = mapping(read_json(path))
    if byte_lock:
        held = byte_lock_held(path)
        if held is False and not entry:
            return None
        if held is True:
            return {"kind": kind, "path": str(path), "pid": None,
                    "classification": "live", "reason": "byte_lock_held"}
    result = lock_row(kind, path, entry, now, pid_probe)
    if classify_launcher and kind == "lifecycle" and result["pid"] is None:
        def probe(pid):
            return {"state": {True: "alive", False: "exited"}.get(pid_probe(pid), "unknown")}

        host = entry.get("hostHash") or entry.get("ownerHostHash")
        if host and str(host).lower() != coord.machine_host_hash():
            return result
        try:
            state, _, pid, observed = classify_launcher(entry, probe)
        except (OSError, ValueError, TypeError):
            return result
        if state == "stale" and observed == "exited":
            result.update(pid=pid, classification="reclaimable", reason="dead_pid")
        elif state == "live" or observed == "alive":
            result.update(pid=pid, classification="live", reason="live_pid")
    return result


def build_processes(repo):
    if psutil is None:
        return None
    builds = []
    root = repo.as_posix().lower()
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            name = (proc.info["name"] or "").lower()
            if name.removesuffix(".exe") not in {"java", "javaw", "javac", "gradle", "gradlew", "cmd", "python", "python3"}:
                continue
            args = [arg.lower().replace("\\", "/") for arg in proc.cmdline()]
            if any(arg.rsplit("/", 1)[-1] == "chat_patch_verify_cycle.py" for arg in args):
                kind = "verification_cycle"
            elif any(marker in arg for arg in args for marker in ("gradlewrappermain", "gradleworkermain")) or any(
                    arg.rsplit("/", 1)[-1] in {"gradlew", "gradlew.bat", "gradle", "javac", "javac.exe"} for arg in args):
                kind = "build_process"
            else:
                continue
            if any(root + "/" in arg or arg == root for arg in args) or under(proc.cwd().replace("\\", "/").lower(), root):
                builds.append({"pid": proc.pid, "kind": kind})
        except (OSError, psutil.Error):
            continue
    return builds


def agent_and_lock_state(repo, state, now, pid_probe, classifier, classify_launcher, active_build, central, operation,
                         pid_identity_probe=None):
    central_path = state / "central-coord/state.json"
    lookup = coord.fleet_run_lookup(repo / "data/agent-handoff/devin-fleet")
    sources = [(central_path, entry, "edit_claim") for entry in rows(central.get("claims"))]
    locks = []
    for coop in (state / "coop-verify", repo / "data/agent-handoff/coop-verify"):
        coop_path = coop / "state.json"
        coop_state = mapping(read_json(coop_path))
        sources.extend((coop_path, entry, "coop_writer") for entry in rows(coop_state.get("writers"))
                       if str(entry.get("state", "")).upper() != "RELEASED")
        for path in sorted(coop.glob("*.lock")):
            locks.append(file_lock(path, "coop_lock", now, pid_probe))
    agents = {"blockingAgents": [], "nonBlockingAgents": [], "ambiguousAgents": []}
    for path, entry, kind in sources:
        lock = lock_row(kind, path, entry, now, pid_probe, lookup if kind == "edit_claim" else None,
                        pid_identity_probe=pid_identity_probe)
        locks.append(lock)
        if lock["classification"] == "reclaimable":
            continue
        scopes = entry.get("paths", entry.get("changedPaths"))
        paths = [path_name(repo, item) for item in scopes] if isinstance(scopes, list) else []
        blocking = path_impact(paths, active_build, classifier)
        row = {"id": lock["id"], "worker": entry.get("worker") or entry.get("agent"),
               "paths": paths, "blocksRestart": blocking, "classification": lock["classification"]}
        agents["blockingAgents" if blocking else "nonBlockingAgents"].append(row)
        if lock["classification"] == "HOLD_AMBIGUOUS":
            agents["ambiguousAgents"].append(row)
    if mapping(central.get("portAuth")):
        locks.append(lock_row("port_auth", central_path, central["portAuth"], now, pid_probe))
    locks.extend((operation,
        file_lock(state / "rag-launcher/lifecycle.lock", "lifecycle", now, pid_probe, classify_launcher, byte_lock=True),
        file_lock(state / "central-coord/port-authority.lock", "port_authority", now, pid_probe, byte_lock=True)))
    buckets = {"reclaimableLocks": [], "liveLocks": [], "ambiguousLocks": []}
    names = {"reclaimable": "reclaimableLocks", "live": "liveLocks", "HOLD_AMBIGUOUS": "ambiguousLocks"}
    for lock in filter(None, locks):
        buckets[names[lock["classification"]]].append(lock)
    return agents, buckets


def in_flight_requests(central, locks, port, probe, pid_probe=None):
    pending = 0
    ignored_dead = 0
    for row in rows(central.get("verifyQueue")):
        if str(row.get("state", "")).lower() != "pending":
            continue
        pid = positive_int(row.get("pid"))
        if pid is not None and pid_probe is not None and pid_probe(pid) is False:
            ignored_dead += 1
            continue
        pending += 1
    held = any(lock["kind"] in {"port_auth", "port_authority"} for lock in
               locks["liveLocks"] + locks["ambiguousLocks"])
    # An established TCP connection alone cannot distinguish keepalive from chat streaming.
    observed = probe(port) if probe else None
    count = positive_int(mapping(observed).get("activeCount") if isinstance(observed, dict) else observed)
    return {"activeCount": count or 0, "activeCountObserved": observed is not None,
            "portAuthHeld": held, "verifyPending": pending, "verifyPendingIgnoredDeadPid": ignored_dead,
            "blocking": bool(count or pending or held)}


def target_marker(row, target, port):
    return (row.get("target", row.get("role", "main")) == target
            and positive_int(row.get("port", port)) == port)


def restart_reservations(state, target, port, now, pid_probe, locks):
    launch = state / "rag-launcher"
    manual_path = launch / "manual-stop.json"
    marker = mapping(read_json(manual_path))
    guard = mapping(read_json(state / "post-boot-restart-guard/state.json"))
    service = f"rag-backend-{port}"
    guard_row = mapping(mapping(guard.get("services")).get(service))
    held = guard_row.get("status") == "HOLD_MANUAL_STOP" or bool(guard_row.get("manualStop"))
    stopped = manual_path.is_file() and marker.get("active", True) is not False and target_marker(marker, target, port)
    manual = bool(stopped or held)
    detail = {"launcherMarker": stopped, "guardStatus": "HOLD_MANUAL_STOP" if held else None,
              "service": service} if manual else None
    restart_path = launch / "active-restart.json"
    restart = mapping(read_json(restart_path))
    disposition = lock_row("active_restart", restart_path, restart, now, pid_probe)["classification"]
    active = (restart_path.is_file() and target_marker(restart, target, port)
              and restart.get("active", True) is not False and disposition != "reclaimable"
              and str(restart.get("state") or restart.get("status") or "").upper()
              not in coord.TERMINAL_RUN_STATES | {"COMPLETE", "COMPLETED", "RELEASED"})
    owner = mapping(read_json(launch / "mutex-owner.json"))
    live_owner = target == "main" and positive_int(owner.get("launcherPid")) and pid_probe(owner["launcherPid"]) is True
    lifecycle = target == "main" and any(lock["kind"] == "lifecycle" for lock in locks["liveLocks"])
    queued = read_json(launch / "reflection-queue.json", [])
    if isinstance(queued, dict):
        queued = queued.get("queue", queued.get("items", queued.get("reflections", [])))
    waiting = sum(target_marker(row, target, port) and str(row.get("state", "PENDING")).upper()
                  not in coord.TERMINAL_RUN_STATES | {"COMPLETE", "COMPLETED"} for row in rows(queued))
    in_progress = bool(active or live_owner or lifecycle)
    return {"manualStopActive": manual, "manualStopDetail": detail, "restartInProgress": in_progress,
            "queuedReflections": waiting, "duplicateDetected": in_progress and waiting > 0 or waiting > 1}


def release_available(runtime, name):
    if not name:
        return False
    release = runtime / "releases" / name
    info = mapping(read_json(release / "manifest.json"))
    payload = (release / "app.jar").is_file() or ((release / "cp000").is_dir() and bool(info.get("files")))
    return info.get("id") == name and payload


def recovery_readiness(repo, state, runtime, target, server, probes):
    selection = mapping(read_json(runtime / "current.json")) if target == "main" else {}
    last_good = mapping(read_json(state / "rag-launcher/last-good-build.json")) if target == "main" else {}
    previous = release_id({"release": selection.get("previousRelease")}) or release_id(last_good)
    recorded = clean_id(last_good.get("buildId") or last_good.get("build_id"))
    verified = release_available(runtime, previous)
    if not verified and not previous:
        for manifest in sorted((runtime / "releases").glob("*/manifest.json"),
                               key=lambda path: mtime(path) or 0, reverse=True):
            candidate = clean_id(manifest.parent.name)
            if candidate != server["releaseId"] and release_available(runtime, candidate):
                previous = candidate
                break
    db_path = Path(probes.get("db_path", state / "meta-display-db/lmsdb.mv.db"))
    db_hygiene = db_path.is_file() and not db_path.is_symlink() and db_path.name.endswith(".mv.db")
    free = probes["free_ram"]() if "free_ram" in probes else (psutil.virtual_memory().available if psutil else None)
    start, stop = (repo / "Start-RAG.bat").is_file(), (repo / "Close-RAG.bat").is_file()
    return {"previousGoodReleaseId": previous if verified else None,
            "previousReleaseAvailable": verified, "candidateReleaseId": previous if not verified else None,
            "lastGoodBuildId": recorded, "startScriptExists": start, "stopScriptExists": stop,
            "h2DbExists": db_path.is_file(), "h2DbPathHygiene": db_hygiene,
            "freeRamBytes": free, "ready": bool((verified or recorded) and start and stop and db_hygiene and free)}


def decision(server, builds, agents, requests, reservations, locks, coordinator_unreadable):
    reasons = []
    if reservations["manualStopActive"]:
        reasons.append(("MANUAL_STOP_ACTIVE", "manual_stop"))
    if reservations["restartInProgress"] or reservations["duplicateDetected"]:
        reasons.append(("RESTART_IN_PROGRESS", "restart_reservation"))
    if agents["blockingAgents"]:
        reasons.append(("RELATED_WORK_IN_PROGRESS", "server_affecting_agent_claim"))
    if builds["blocking"]:
        reasons.append(("RELATED_WORK_IN_PROGRESS", "active_build_or_deploy"))
    if requests["blocking"]:
        reasons.append(("TRANSIENT_CONFLICT", "in_flight_requests_or_port_authority"))
    if coordinator_unreadable:
        reasons.append(("TRANSIENT_CONFLICT", "coordinator_state_unreadable"))
    if any(lock["kind"] in {"lifecycle", "runtime_operation", "coop_lock"} for lock in locks["ambiguousLocks"]):
        reasons.append(("TRANSIENT_CONFLICT", "lock_ownership_unproven"))
    if server["portBound"] and (server["pidAlive"] is False or server["cmdLineMatched"] is False
                                or server["listenerOwnerMatched"] is False):
        reasons.append(("TRANSIENT_CONFLICT", "listener_identity_mismatch"))
    if locks["reclaimableLocks"]:
        reasons.append(("EXPIRED_LOCK_RECLAIMABLE", "stale_lock_observed"))
    return (reasons[0][0] if reasons else "RESTART_READY"), [reason for _, reason in reasons]


def scan_restartability(repo_root=ROOT, state_root=None, target="main", changed_paths=None,
                        port=None, skip_http=False, probes=None) -> dict:
    """Scan a snapshot. Inject process(pid), port/http/in_flight(port), git(repo),
    build(repo, runtime), or pid_alive(pid) to substitute host observations.
    """
    if target not in PORTS or (port is not None and not 1 <= port <= 65535):
        raise ValueError("invalid target or port")
    repo = Path(repo_root).resolve()
    state = Path(state_root).resolve() if state_root is not None else repo / "var"
    runtime = repo / "run/g2-runtime"
    probes = probes or {}
    now = coord.utc_now()
    pid_probe = probes.get("pid_alive", pid_alive)
    pid_identity_probe = probes.get("pid_identity", None if "pid_alive" in probes else pid_identity)
    classifier = optional_hooks("rag_edit_impact_classifier", "classify_paths", "classify_path_detail")
    classify_launcher, = optional_hooks("rag_stale_lock_reclaimer", "classify_launcher_data")
    server = server_process(repo, runtime, target, port, skip_http, probes)
    build_rows = probes["build"](repo, runtime) if "build" in probes else build_processes(repo)
    operation = file_lock(runtime / "operation.lock", "runtime_operation", now, pid_probe, byte_lock=True)
    operation_active = bool(operation and operation["classification"] == "live")
    builds = {"processes": build_rows or [], "processesObserved": build_rows is not None,
              "operationLockHeld": operation_active, "blocking": bool(build_rows or operation_active)}
    changed = changed_paths if changed_paths is not None else probes.get("git", git_paths)(repo)
    source = build_and_source(repo, runtime, server, changed, builds["blocking"], classifier)
    central_path = state / "central-coord/state.json"
    central_doc = read_json(central_path)
    central = mapping(central_doc)
    coordinator_unreadable = central_path.exists() and (not isinstance(central_doc, dict)
                                                       or not isinstance(central.get("claims", []), list))
    agents, locks = agent_and_lock_state(repo, state, now, pid_probe, classifier, classify_launcher,
                                        builds["blocking"], central, operation,
                                        pid_identity_probe=pid_identity_probe)
    requests = in_flight_requests(central, locks, server["port"], probes.get("in_flight"), pid_probe=pid_probe)
    reservations = restart_reservations(state, target, server["port"], now, pid_probe, locks)
    recovery = recovery_readiness(repo, state, runtime, target, server, probes)
    recommendation, reasons = decision(server, builds, agents, requests, reservations, locks, coordinator_unreadable)
    return {"schema": SCHEMA, "scannedAtUtc": now.isoformat(), "target": target,
            "canRestartNow": not reasons, "recommendedState": recommendation,
            "manualStopActive": reservations["manualStopActive"],
            "restartInProgress": reservations["restartInProgress"], "blockingReasons": reasons,
            "nonBlockingIgnored": source["nonBlockingChanges"] + agents["nonBlockingAgents"],
            "reclaimableLocks": locks["reclaimableLocks"], "serverProcess": server,
            "buildAndSource": source, "otherAgents": agents, "activeBuilds": builds,
            "inFlightRequests": requests, "restartReservations": reservations,
            "expiredLocks": locks, "recoveryReadiness": recovery}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    scan = parser.add_subparsers(dest="command", required=True).add_parser("scan")
    scan.add_argument("--target", choices=PORTS, default="main")
    scan.add_argument("--changed-path", action="append")
    scan.add_argument("--json", action="store_true")
    scan.add_argument("--repo-root", type=Path, default=ROOT)
    scan.add_argument("--state-root", type=Path)
    scan.add_argument("--port", type=int)
    scan.add_argument("--skip-http", action="store_true")
    scan.add_argument("--git-status-json", type=Path)
    args = parser.parse_args(argv)
    if args.port is not None and not 1 <= args.port <= 65535:
        scan.error("--port must be in 1..65535")
    changed = args.changed_path
    probes = {}
    if args.git_status_json is not None:
        fixture = read_json(args.git_status_json)
        if isinstance(fixture, dict):
            fixture = fixture.get("changedFiles", fixture.get("changedPaths", fixture.get("paths")))
        probes["git"] = lambda repo: fixture if isinstance(fixture, list) else None
    result = scan_restartability(args.repo_root, args.state_root, args.target, changed,
                                 args.port, args.skip_http, probes)
    print(json.dumps(result, ensure_ascii=True, indent=2 if args.json else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
