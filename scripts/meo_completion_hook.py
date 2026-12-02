#!/usr/bin/env python3
"""MEO completion hook - automatic post-completion verification for Codex/Devin.

Called at the end of ``scripts/agent_session_digest.ps1`` (which both
dispatchers invoke as ``digesthook-20261018``): for every freshly written
digest the completion event is normalised, passed to
``meo_orchestrator.py decide`` and, only when the deterministic gate says
VERIFY, to ``meo_orchestrator.py verify`` (focused tests + real-parser AST +
conditional SOL judge).  The orchestrator is always invoked as a subprocess;
this file never edits it and never calls the judge itself.

Enablement: ON by default; set ``MEO_COMPLETION_HOOK=0`` to disable.
Recursion is blocked two ways: the ``MEO_HOOK_DEPTH`` env var (exported to
children) and refusing any input that lives under ``var/meo-orchestrator``
(the hook's own state/results) or a payload already stamped
``awx.meo-completion-hook.v1``.

Inputs (at least one of): ``--run-dir`` (dispatch run dir or handoff dir),
``--report`` (JSON report or a digest .md), ``--diff``, ``--spec``,
``--event-file`` (JSON naming any of the above plus inline fields).
No usable input -> NOT_RUN; event without changed files/diff/spec ->
INSUFFICIENT; fabricated requirements are never invented to reach PASS.

Cancel/status reuse ``meo_orchestrator.py cancel|status --job <id>``; the
job id is printed in this hook's JSON output.  Results dedupe by input hash
under ``--state-dir`` (default ``var/meo-orchestrator/hook/<event_id>``).

Exit codes: 0 ok (SKIP/PASS/DISABLED/NOT_RUN/INSUFFICIENT/blocked),
1 verify FAIL or unexpected hook error, 2 usage error, 3 locked.

Usage:
  python -B scripts/meo_completion_hook.py --report digest.md --run-dir <dir> --agent devin
  python -B scripts/meo_completion_hook.py --event-file event.json --mode live --effort high
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

HOOK_SCHEMA = "awx.meo-completion-hook.v1"
EVENT_SCHEMA = "awx.meo-completion-event.v1"
KST = timezone(timedelta(hours=9), "KST")
ROOT = Path(__file__).resolve().parent.parent
MEO = ROOT / "scripts" / "meo_orchestrator.py"
DEFAULT_CONFIG = ROOT / "configs" / "meo-orchestrator.yaml"
STATE_REL = Path("var") / "meo-orchestrator" / "hook"
MEO_STATE_MARKER = ("var/meo-orchestrator", "var\\meo-orchestrator")
RUN_DIFF_CANDIDATES = ("diff.patch", "PROPOSED.patch", "STAGED.patch", "change.diff")
PATHLIKE = re.compile(r"^[\w.\-~/\\]+[\\/][\w.\-~/\\]+$|^[\w.\-]+\.(py|ps1|java|js|ts|cjs|mjs|json|ya?ml|md|txt|gradle|kts|cs|kt|html|css|xml|properties|diff|patch)$", re.I)


def now_kst() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _norm(p: str) -> str:
    return p.replace("\\", "/")


def _is_meo_state_path(raw: str | None) -> bool:
    if not raw:
        return False
    low = raw.lower().replace("\\", "/")
    return "var/meo-orchestrator" in low


def _pid_alive(pid: int) -> bool:
    try:
        if pid <= 0:
            return False
        if os.name == "nt":
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
            if h:
                ctypes.windll.kernel32.CloseHandle(h)
                return True
            return False
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class HookLock:
    """Tiny exclusive lock so two digests cannot run the hook concurrently."""

    def __init__(self, path: Path):
        self.path = path

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                meta = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                meta = {}
            pid = meta.get("pid")
            started = meta.get("started_epoch") or 0
            if pid and _pid_alive(int(pid)) and (time.time() - float(started)) < 600:
                return False
        self.path.write_text(
            json.dumps({"pid": os.getpid(), "started_epoch": time.time(), "at": now_kst()}),
            encoding="utf-8",
        )
        return True

    def release(self) -> None:
        try:
            if self.path.exists():
                self.path.unlink()
        except OSError:
            pass


def load_json_file(path: Path) -> Any:
    text = path.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"_raw": text, "_path": str(path)}


def parse_files_touched(text: str) -> list[str]:
    out: list[str] = []
    for m in re.finditer(r"(?im)^\s*\*{0,2}files[_ ]touched\*{0,2}\s*:\s*(.+)$", text):
        for tok in m.group(1).split(","):
            tok = tok.strip().strip("*`").strip()
            if tok and tok not in out:
                out.append(tok)
    return out


def parse_digest_md(text: str, root: Path) -> dict[str, Any]:
    """Extract agent/verdict/changed files/source from an agent_session_digest .md."""
    info: dict[str, Any] = {"changed_files": [], "source": None, "summary": "", "claimed_verdict": None}
    lines = text.splitlines()
    if lines:
        info["summary"] = lines[0].lstrip("# ").strip()
    in_list = False
    for ln in lines:
        low = ln.lower()
        if re.match(r"^- (files changed|targets)\s*\(", low) or low.startswith("- files touched"):
            in_list = True
        elif re.match(r"^- \w", ln) and not ln.startswith("  "):
            in_list = False
        m = re.match(r"^\s{2,}- (.+)$", ln)
        if in_list and m:
            cand = m.group(1).strip().strip("`")
            if cand and not cand.lower().startswith("none") and (PATHLIKE.match(cand) or (root / cand).exists()):
                if cand not in info["changed_files"]:
                    info["changed_files"].append(_norm(cand))
            continue
        mv = re.match(r"^- verdict:\s*\*\*([^*]+)\*\*", ln, re.I)
        if mv:
            info["claimed_verdict"] = mv.group(1).strip()
        ms = re.match(r"^- source:\s*(.+)$", ln, re.I)
        if ms:
            info["source"] = ms.group(1).strip()
        info["changed_files"] += [p for p in parse_files_touched(ln) if p not in info["changed_files"]]
    return info


def scan_run_dir(run_dir: Path, root: Path) -> dict[str, Any]:
    """Read completion evidence out of a dispatch run dir or a handoff dir."""
    info: dict[str, Any] = {"changed_files": [], "summary": "", "claimed_verdict": None, "diff": None}
    vt = run_dir / "verdict.txt"
    if vt.is_file():
        info["claimed_verdict"] = vt.read_text(encoding="utf-8-sig", errors="replace").strip()
    meta = run_dir / "meta.json"
    if meta.is_file():
        try:
            m = json.loads(meta.read_text(encoding="utf-8-sig"))
            brief = m.get("brief") or ""
            info["summary"] = f"run {run_dir.name} brief={Path(str(brief)).name} mode={m.get('mode')}"
        except json.JSONDecodeError:
            pass
    tj = run_dir / "targets.json"
    if tj.is_file():
        try:
            t = json.loads(tj.read_text(encoding="utf-8-sig"))
            for it in t.get("targets") or []:
                p = it.get("path") if isinstance(it, dict) else str(it)
                if p and _norm(str(p)) not in info["changed_files"]:
                    info["changed_files"].append(_norm(str(p)))
        except (json.JSONDecodeError, AttributeError):
            pass
    so = run_dir / "stdout.txt"
    if so.is_file() and so.stat().st_size <= 4 * 1024 * 1024:
        txt = so.read_text(encoding="utf-8", errors="replace")
        for p in parse_files_touched(txt):
            if p not in info["changed_files"]:
                info["changed_files"].append(_norm(p))
        sm = re.findall(r"(?im)^\s*\*{0,2}STATUS\*{0,2}\s*:\s*(DONE|PARTIAL|FAIL(?:ED)?|BLOCKED)\b", txt)
        if sm and not info["claimed_verdict"]:
            info["claimed_verdict"] = sm[-1].upper()
    for name in RUN_DIFF_CANDIDATES:
        cand = run_dir / name
        if cand.is_file():
            info["diff"] = str(cand)
            break
    if not info["summary"]:
        info["summary"] = f"run-dir {run_dir.name} verdict={info['claimed_verdict'] or 'unknown'}"
    return info


def run_meo(argv: list[str], timeout: int, env_extra: dict[str, str] | None = None) -> dict[str, Any]:
    env = dict(os.environ)
    env["MEO_HOOK_DEPTH"] = "1"
    if env_extra:
        env.update(env_extra)
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(MEO)] + argv,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, cwd=str(ROOT), env=env,
        )
    except subprocess.TimeoutExpired:
        return {"_hook_error": "meo_timeout", "timeout": timeout}
    except OSError as exc:
        return {"_hook_error": f"meo_spawn:{type(exc).__name__}"}
    out = {"_exit": proc.returncode}
    try:
        out.update(json.loads(proc.stdout))
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", proc.stdout, re.S)
        if m:
            try:
                out.update(json.loads(m.group(0)))
            except json.JSONDecodeError:
                pass
        else:
            out["_hook_error"] = "meo_no_json"
            out["_stdout_tail"] = proc.stdout[-400:]
            out["_stderr_tail"] = proc.stderr[-400:]
    return out


def build_event(args: argparse.Namespace, root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Normalise all inputs into one completion event + an audit of what fed it."""
    event: dict[str, Any] = {
        "schema": EVENT_SCHEMA,
        "agent": args.agent or "unknown",
        "summary": "",
        "changed_files": [],
        "claimed_verdict": None,
    }
    audit: dict[str, Any] = {"inputs": {}, "run_dir": None, "diff": args.diff, "spec": args.spec}

    ef = getattr(args, "event_file", None)
    if ef:
        data = load_json_file(Path(ef))
        if isinstance(data, dict):
            audit["inputs"]["event_file"] = str(ef)
            if data.get("schema") == HOOK_SCHEMA or data.get("hook") == "meo-completion-hook":
                event["_reinput"] = True
            for k in ("summary", "agent", "claimed_verdict", "uncertainty",
                      "models_disagree", "conflicting_opinions", "low_risk_sample_pct"):
                if data.get(k) is not None:
                    event[k] = data[k]
            for k in ("changed_files", "files", "paths"):
                if isinstance(data.get(k), list):
                    event["changed_files"] += [_norm(str(x)) for x in data[k] if x]
            for k in ("report", "diff", "spec", "run_dir"):
                if data.get(k) and not getattr(args, k.replace("run_dir", "run_dir"), None):
                    setattr(args, k, data[k])
                    audit["inputs"][f"event_{k}"] = str(data[k])

    rep_path = getattr(args, "report", None)
    if rep_path:
        rp = Path(rep_path)
        audit["inputs"]["report"] = str(rp)
        if rp.is_file():
            data = load_json_file(rp)
            if isinstance(data, dict) and (data.get("schema") == HOOK_SCHEMA or data.get("hook") == "meo-completion-hook"):
                event["_reinput"] = True
            elif isinstance(data, dict) and "_raw" not in data:
                for k, v in data.items():
                    if k not in ("changed_files", "files", "paths"):
                        event.setdefault(k, v)
                for k in ("changed_files", "files", "paths"):
                    if isinstance(data.get(k), list):
                        event["changed_files"] += [_norm(str(x)) for x in data[k] if x]
                if data.get("summary"):
                    event["summary"] = event["summary"] or str(data["summary"])
            else:
                info = parse_digest_md(data.get("_raw", "") if isinstance(data, dict) else rp.read_text(encoding="utf-8-sig"), root)
                for p in info["changed_files"]:
                    if p not in event["changed_files"]:
                        event["changed_files"].append(p)
                event["summary"] = event["summary"] or info["summary"]
                event["claimed_verdict"] = event["claimed_verdict"] or info["claimed_verdict"]
                if info["source"] and not getattr(args, "run_dir", None):
                    args.run_dir = info["source"]

    rd = getattr(args, "run_dir", None)
    if rd:
        rp = Path(rd)
        audit["run_dir"] = str(rp)
        if rp.is_dir():
            info = scan_run_dir(rp, root)
            for p in info["changed_files"]:
                if p not in event["changed_files"]:
                    event["changed_files"].append(p)
            event["summary"] = event["summary"] or info["summary"]
            event["claimed_verdict"] = event["claimed_verdict"] or info["claimed_verdict"]
            if info["diff"] and not args.diff:
                args.diff = info["diff"]
                audit["diff"] = info["diff"]
        elif rp.is_file():
            audit["run_dir_file_only"] = str(rp)  # e.g. codex rollout jsonl: source ref only

    # de-dup, keep order
    seen: set[str] = set()
    event["changed_files"] = [p for p in event["changed_files"] if not (p in seen or seen.add(p))]
    if not event["summary"]:
        event["summary"] = f"completion event agent={event['agent']}"
    return event, audit


def sufficient(event: dict[str, Any], args: argparse.Namespace) -> str | None:
    if not (getattr(args, "report", None) or getattr(args, "diff", None)
            or getattr(args, "spec", None) or getattr(args, "run_dir", None)
            or getattr(args, "event_file", None)):
        return "NOT_RUN"
    if event["changed_files"] or getattr(args, "diff", None) or getattr(args, "spec", None):
        return None
    return "INSUFFICIENT"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="meo_completion_hook")
    ap.add_argument("--report")
    ap.add_argument("--diff")
    ap.add_argument("--spec")
    ap.add_argument("--run-dir")
    ap.add_argument("--event-file")
    ap.add_argument("--agent", default="unknown")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--mode", choices=["mock", "live"], default="mock")
    ap.add_argument("--effort", default="default")
    ap.add_argument("--timeout-sec", type=int, default=180)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    ap.add_argument("--state-dir", default="")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()

    base: dict[str, Any] = {
        "schema": HOOK_SCHEMA,
        "hook": "meo-completion-hook",
        "enabled": True,
        "recursion_blocked": False,
        "agent": args.agent,
        "mode": args.mode,
        "checked_at": now_kst(),
    }

    if os.environ.get("MEO_COMPLETION_HOOK") == "0":
        base.update({"enabled": False, "action": "DISABLED", "overall": "DISABLED"})
        print(json.dumps(base, ensure_ascii=False))
        return 0
    if os.environ.get("MEO_HOOK_DEPTH"):
        base.update({"recursion_blocked": True, "action": "BLOCKED",
                     "reason": "meo_hook_depth_env", "overall": "BLOCKED"})
        print(json.dumps(base, ensure_ascii=False))
        return 0
    for raw in (args.report, args.diff, args.spec, args.run_dir, args.event_file):
        if _is_meo_state_path(raw):
            base.update({"recursion_blocked": True, "action": "BLOCKED",
                         "reason": f"input_under_var_meo:{raw}", "overall": "BLOCKED"})
            print(json.dumps(base, ensure_ascii=False))
            return 0

    event, audit = build_event(args, root)
    if event.pop("_reinput", False) or str(event.get("schema")) == HOOK_SCHEMA or event.get("hook") == "meo-completion-hook":
        base.update({"recursion_blocked": True, "action": "BLOCKED",
                     "reason": "hook_result_reinput", "overall": "BLOCKED"})
        print(json.dumps(base, ensure_ascii=False))
        return 0
    src = audit.get("run_dir") or ""
    if _is_meo_state_path(src):
        base.update({"recursion_blocked": True, "action": "BLOCKED",
                     "reason": "source_under_var_meo", "overall": "BLOCKED"})
        print(json.dumps(base, ensure_ascii=False))
        return 0

    why = sufficient(event, args)
    state_root = Path(args.state_dir) if args.state_dir else (root / STATE_REL)
    if why == "NOT_RUN":
        base.update({"action": "NOT_RUN", "reason": "no_input", "overall": "NOT_RUN"})
        print(json.dumps(base, ensure_ascii=False))
        return 0
    if why == "INSUFFICIENT":
        base.update({"action": "INSUFFICIENT", "reason": "no_changed_files_diff_or_spec",
                     "overall": "INSUFFICIENT", "event": event, "audit": audit})
        print(json.dumps(base, ensure_ascii=False))
        return 0

    digest_src = json.dumps(event, sort_keys=True, ensure_ascii=False, default=str) + \
        str(sha256_file(Path(args.diff)) if args.diff else "") + \
        str(sha256_file(Path(args.spec)) if args.spec else "")
    event_id = sha256_text(digest_src)[:16]
    out_dir = state_root / event_id
    receipt = out_dir / "result.json"
    if receipt.is_file() and not args.force:
        try:
            cached = json.loads(receipt.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            cached = None
        if isinstance(cached, dict):
            cached["dedupe_replay"] = True
            print(json.dumps(cached, ensure_ascii=False))
            return 0 if cached.get("overall") not in {"FAIL", "ERROR"} else 1

    lock = HookLock(state_root / "hook.lock")
    if not lock.acquire():
        base.update({"action": "BLOCKED", "error": "locked", "overall": "LOCKED"})
        print(json.dumps(base, ensure_ascii=False))
        return 3
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        event_path = out_dir / "event.json"
        event_path.write_text(json.dumps(event, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        common = ["--root", str(root), "--config", args.config]
        io_args = ["--report", str(event_path)]
        if args.diff:
            io_args += ["--diff", str(Path(args.diff))]
        if args.spec:
            io_args += ["--spec", str(Path(args.spec))]

        decide_argv = common + ["decide"] + io_args + ["--no-jev"]
        if args.seed is not None:
            decide_argv += ["--seed", str(args.seed)]
        decide = run_meo(decide_argv, timeout=min(args.timeout_sec, 120))
        base["decide"] = {k: decide.get(k) for k in ("action", "required", "skip_allowed", "reasons") if k in decide}
        if decide.get("_hook_error"):
            base.update({"action": "ERROR", "overall": "ERROR", "error": decide})
        elif decide.get("action") == "VERIFY":
            verify_out = out_dir / "verify.json"
            verify_argv = common + ["verify"] + io_args + [
                "--mode", args.mode, "--effort", args.effort,
                "--timeout-sec", str(args.timeout_sec), "--out", str(verify_out), "--no-jev",
            ]
            if args.seed is not None:
                verify_argv += ["--seed", str(args.seed)]
            verify = run_meo(verify_argv, timeout=args.timeout_sec + 60)
            base["verify"] = {
                "overall": verify.get("overall"), "job": verify.get("job"),
                "exit": verify.get("_exit"),
                "tests": (verify.get("tests") or {}).get("status"),
                "ast": (verify.get("ast") or {}).get("status"),
                "judge": (verify.get("judge") or {}).get("status"),
                "blockers": verify.get("blockers"),
            }
            if verify.get("_hook_error"):
                base["verify"]["error"] = verify["_hook_error"]
            base["overall"] = verify.get("overall") or "ERROR"
            base["action"] = "VERIFY"
        else:
            base["verify"] = None
            base["action"] = "SKIP"
            base["overall"] = "SKIP"

        base["event"] = {"id": event_id, "path": str(event_path),
                         "changed_files": event["changed_files"],
                         "claimed_verdict": event.get("claimed_verdict"),
                         "summary": event["summary"][:200]}
        base["audit"] = audit
        base["dedupe_replay"] = False
        receipt.write_text(json.dumps(base, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(base, ensure_ascii=False))
        return 0 if base.get("overall") not in {"FAIL", "ERROR"} else 1
    finally:
        lock.release()


if __name__ == "__main__":
    sys.exit(main())
