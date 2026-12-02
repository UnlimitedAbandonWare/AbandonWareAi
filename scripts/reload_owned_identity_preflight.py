"""reload_owned_identity_preflight.py -- owned-service identity gate for the
dev-reload/watch stop path.

Context: start_rag_stack.ps1 calls Get-StopWatchTargets -RequireEvidence
BEFORE stopping the old server. Under a limited token every
powershell.exe row whose Win32_Process.CommandLine is unreadable
(elevated/foreign/other-session) currently throws
'no-gpu-watchers-unproven' - a global block on processes that were never
ours to prove.

This gate consumes ALREADY-EXPORTED rows (it never runs WMI itself and
never retries a denied inspection) and classifies each row by identity
evidence:

  OWNED_WATCHER      - positive owned identity: live watch.state.json pid
                       + creation match, or elevated snapshot watcher row
  FOREIGN_DISJOINT   - blind row PROVEN disjoint: cannot be the armed
                       singleton (state absent/log-stopped, predates the
                       last arm, or not-powershell)
  UNPROVEN_OVERLAP   - blind row where overlap cannot be excluded
                       (unknown service, PID reuse, wrong-path watcher
                       command, foreign active test, ambiguous ownership)
                       -> HOLD, fail-closed exactly like today
  FOREIGN / OWNED    - readable command line classified directly

Gate verdicts: ADMIT (no UNPROVEN_OVERLAP remains - caller may proceed
to stop proven OWNED_WATCHERs) / HOLD (>=1 unproven row - do NOT
proceed; the row's pid and reason are reported, never killed).

Singleton disjointness basis: dev_reload_watch.ps1 arms under
Global\AWX-DevReload-{RAG,MetaDisplay} mutexes and writes
var/dev-reload/watch.state.json {pid} at arm time; a blind row that
predates the last arm cannot be the (self-registered) live watcher,
and a dead recorded pid means no registered watcher is running.

Exit: 0 ADMIT / 3 HOLD / 2 input error / 1 internal error.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "awx.reload-owned-identity-preflight.v1"
WATCH_SCRIPT = "dev_reload_watch.ps1"
PS_NAMES = {"powershell.exe", "pwsh.exe"}
STALE_ARM_SEC = 5.0            # blind row newer than dead state's last
                               # write by this much could be a fresh,
                               # not-yet-registered watcher -> HOLD


def _epoch(value):
    """ISO-8601 (incl. WMI /OADate-style fallbacks) -> epoch seconds."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    m = re.match(r"^/Date\((\d+)\)/$", text)          # WMI JSON style
    if m:
        return float(m.group(1)) / 1000.0
    text = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def same_instant(a, b, tolerance=0.0):
    """Exact-instant match (mirrors Test-AwxSameCreationDate) with an
    optional tolerance for fixtures that quantize WMI ticks."""
    ea, eb = _epoch(a), _epoch(b)
    if ea is None or eb is None:
        return False
    return abs(ea - eb) <= tolerance


def normalize_root(root):
    return str(root).strip().rstrip("\\/").replace("/", "\\").lower() + "\\"


def _norm_cmd(cmd):
    return str(cmd or "").replace("/", "\\")


def is_powershell(name):
    return str(name or "").lower() in PS_NAMES


def classify_row(row, ctx):
    """-> (class, reason, details dict)."""
    pid = row.get("processId", row.get("pid"))
    name = row.get("processName") or row.get("name") or ""
    cmd = _norm_cmd(row.get("commandLine"))
    out = {"pid": pid, "name": name}

    # ---- readable command line ----
    if cmd.strip():
        if WATCH_SCRIPT in cmd.lower():
            if ctx["rootPrefix"] and normalize_root(ctx["rootPrefix"])[:-1].lower() \
                    in cmd.lower():
                return "OWNED_WATCHER", "cmd-watcher-this-root", out
            # watcher script invoked without this root's prefix - wrong
            # path / foreign-root watcher shares the Global mutex name.
            return "UNPROVEN_OVERLAP", "cmd-watcher-wrong-or-unrooted", out
        return "FOREIGN", "cmd-non-watcher", out

    # ---- blind row: positive owned identity first ----
    if not is_powershell(name):
        return "FOREIGN_DISJOINT", "not-powershell", out

    snap = ctx["snapshots"].get(pid)
    if snap is not None:
        out["snapshot"] = snap.get("verdict")
        if not same_instant(row.get("creationDate"), snap.get("creationDate")):
            return "UNPROVEN_OVERLAP", "snapshot-creation-unproven", out
        if snap.get("verdict") == "watcher":
            return "OWNED_WATCHER", "snapshot-elevated-watcher", out
        if snap.get("verdict") == "foreign":
            return "FOREIGN_DISJOINT", "snapshot-elevated-foreign", out
        return "UNPROVEN_OVERLAP", "snapshot-ownership-ambiguous", out

    state = ctx["watchState"]
    if state and state.get("pidLive") and same_instant(
            row.get("creationDate"), state.get("armCreation")) \
            and int(pid or -1) == int(state.get("pid")):
        return "OWNED_WATCHER", "state-pid-live-match", out

    if state and int(pid or -1) == int(state.get("pid", -2)) \
            and not same_instant(row.get("creationDate"),
                                 state.get("armCreation")):
        # same pid, wrong creation -> PID reuse OR stale state: ambiguous.
        return "UNPROVEN_OVERLAP", "pid-reuse-ambiguous", out

    # ---- disjointness proofs (fail-closed when absent) ----
    created = _epoch(row.get("creationDate"))
    if ctx["devReloadEvidenceAbsent"]:
        # No var/dev-reload state or log at all: no watcher was ever
        # armed from this root (arm always writes state).
        return "FOREIGN_DISJOINT", "no-watcher-evidence", out
    if state is None and ctx["logStopped"]:
        return "FOREIGN_DISJOINT", "log-watcher-stopped", out
    if state and not state.get("pidLive") and created is not None \
            and state.get("updatedAt") is not None \
            and created < state["updatedAt"] - STALE_ARM_SEC:
        # predates the dead watcher's last arm -> cannot be a fresh
        # unrecorded watcher started after it.
        return "FOREIGN_DISJOINT", "predates-dead-watcher-arm", out
    return "UNPROVEN_OVERLAP", "blind-row-unresolved", out


def _valid_snapshot_row(row, snap_meta):
    """Snapshot usable only from an elevated writer (medium-IL writers are
    blind to the same rows - a guess is not evidence)."""
    if not snap_meta.get("writerElevated"):
        return None
    if row.get("commandLen", 0) <= 0 or not row.get("commandHash"):
        return None
    if row.get("isDevWatch"):
        return "watcher" if row.get("rootHit") else "ambiguous"
    return "foreign"


def _index_snapshots(snapshot):
    out = {}
    if not isinstance(snapshot, dict):
        return out
    meta = {"writerElevated": bool(snapshot.get("writerElevated"))}
    for row in snapshot.get("rows") or []:
        v = _valid_snapshot_row(row or {}, meta)
        if v is not None:
            out[int(row.get("processId") or -1)] = {
                "verdict": v, "creationDate": row.get("creationDate")}
    return out


def load_watch_state(root):
    base = Path(root) / "var" / "dev-reload"
    state_path = base / "watch.state.json"
    log_path = base / "dev-reload.log"
    evidence_absent = not base.is_dir()
    state = None
    if state_path.is_file():
        try:
            raw = json.loads(state_path.read_text(encoding="utf-8-sig"))
            state = {"pid": raw.get("pid"),
                     "status": raw.get("status"),
                     "metaDisplay": raw.get("metaDisplay"),
                     "updatedAt": _epoch(raw.get("updatedAt")),
                     "armCreation": None, "pidLive": None}
        except (OSError, ValueError):
            state = None
    log_stopped = False
    if state is None and log_path.is_file():
        try:
            tail = log_path.read_text(encoding="utf-8",
                                      errors="replace").splitlines()[-50:]
            for line in reversed(tail):
                if "watcher stopped" in line:
                    log_stopped = True
                    break
                if "armed" in line:
                    break
        except OSError:
            pass
    return state, evidence_absent, log_stopped


def gate(rows, ctx):
    classified = []
    unproven = []
    watchers = []
    for row in rows or []:
        cls, reason, det = classify_row(row, ctx)
        det["class"] = cls
        det["reason"] = reason
        classified.append(det)
        if cls == "UNPROVEN_OVERLAP":
            unproven.append(det)
        elif cls == "OWNED_WATCHER":
            watchers.append(det)
    verdict = "HOLD" if unproven else "ADMIT"
    return {"schemaVersion": SCHEMA, "verdict": verdict,
            "counts": {
                "total": len(classified),
                "ownedWatcher": len(watchers),
                "foreignReadable": sum(1 for c in classified
                                       if c["class"] == "FOREIGN"),
                "foreignDisjoint": sum(1 for c in classified
                                       if c["class"] == "FOREIGN_DISJOINT"),
                "unprovenOverlap": len(unproven)},
            "watchers": watchers,
            "hold": unproven,
            "rows": classified}


def build_ctx(root, rows=None, snapshot=None, arm_creation=None):
    """Bind independent creation evidence, never the row being classified.

    A matching PID proves liveness only. The state writer stores updatedAt,
    not process creation; callers without independent evidence must HOLD.
    """
    state, evidence_absent, log_stopped = load_watch_state(root)
    if state is not None:
        spid = state.get("pid")
        match = next((r for r in rows or []
                      if int(r.get("processId", r.get("pid", -1)) or -1)
                      == int(spid or -2)), None)
        state["pidLive"] = match is not None
        state["armCreation"] = arm_creation
    return {"rootPrefix": normalize_root(root),
            "watchState": state,
            "snapshots": _index_snapshots(snapshot or {}),
            "devReloadEvidenceAbsent": evidence_absent,
            "logStopped": log_stopped}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", required=True,
                    help="repo root the watcher would be bound to")
    ap.add_argument("--rows", required=True,
                    help="JSON file: exported process rows "
                         "[{processId,name|processName,creationDate,"
                         "commandLine|null}] - export, never re-probe")
    ap.add_argument("--snapshot", default=None,
                    help="awx.watch_snapshot.v1 JSON (elevated writer)")
    args = ap.parse_args(argv)
    try:
        root = Path(args.root)
        rows = json.loads(Path(args.rows).read_text(
            encoding="utf-8-sig")).get("rows")
        if rows is None:
            rows = json.loads(Path(args.rows).read_text(
                encoding="utf-8-sig"))
        snap = None
        if args.snapshot:
            snap = json.loads(Path(args.snapshot).read_text(
                encoding="utf-8-sig"))
        ctx = build_ctx(root, rows, snap)
        out = gate(rows, ctx)
        out["input"] = {"root": str(root), "rowCount": len(rows or []),
                        "watchState": ctx["watchState"],
                        "evidenceAbsent": ctx["devReloadEvidenceAbsent"],
                        "logStopped": ctx["logStopped"],
                        "snapshotRows": len(ctx["snapshots"])}
        print(json.dumps(out, ensure_ascii=False, indent=2, sort_keys=True))
        return 0 if out["verdict"] == "ADMIT" else 3
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps({"schemaVersion": SCHEMA, "verdict": "INPUT_ERROR",
                          "error": str(exc)[:300]}, sort_keys=True))
        return 2
    except Exception as exc:  # gate must never crash a caller
        print(json.dumps({"schemaVersion": SCHEMA, "verdict": "INTERNAL_ERROR",
                          "error": str(exc)[:300]}, sort_keys=True))
        return 1


if __name__ == "__main__":
    sys.exit(main())
