# -*- coding: utf-8 -*-
"""Run the five error-case tests against one (or all) proc-toolkit implementations."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from schema import collected_classes, validate_result

CASES = ("crash", "zombie", "timeout", "permission", "schema")
TOOLS = ("portscan", "proctree", "textparse", "errnorm")
HERE = Path(__file__).resolve().parent
SRC = HERE.parent.parent  # .../src  when placed at src/proc-toolkit/_shared
if HERE.parent.name == "proc-toolkit":
    TOOLKIT = HERE.parent
else:
    TOOLKIT = HERE.parent
IMPL_TIMEOUT_MS = 800
TSV_HEADER = "pid\tppid\tname\tport\tuid\tstatus\tleftover"
HARNESS_WAIT_S = 3.0


def _load_fixture(case: str) -> dict:
    path = HERE / "fixtures" / f"{case}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _run_impl(tool: str, impl: str, case: str, fixture_path: Path, out_dir: Path) -> dict:
    run_py = TOOLKIT / tool / impl / "run.py"
    out_dir.mkdir(parents=True, exist_ok=True)
    result_path = out_dir / "result.json"
    if result_path.exists():
        result_path.unlink()
    rec = {
        "tool": tool,
        "impl": impl,
        "case": case,
        "passed": False,
        "exit_code": None,
        "elapsed_ms": 0,
        "peak_mb": 0.0,
        "stdout": "",
        "stderr": "",
        "reason": "",
        "result": None,
        "schema_errors": [],
    }
    if not run_py.is_file():
        rec["reason"] = f"missing {run_py.relative_to(TOOLKIT.parent)}"
        return rec

    cmd = [
        sys.executable, "-B", str(run_py),
        "--case", case,
        "--fixture", str(fixture_path),
        "--out", str(out_dir),
        "--timeout-ms", str(IMPL_TIMEOUT_MS),
    ]
    try:
        import subprocess
        try:
            import psutil  # already installed on the demo-1 PC
        except Exception:
            psutil = None  # type: ignore

        t0 = time.perf_counter()
        proc = subprocess.Popen(
            cmd,
            cwd=str(TOOLKIT.parent),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        peak = 0
        psu = None
        if psutil is not None:
            try:
                psu = psutil.Process(proc.pid)
            except Exception:
                psu = None
        deadline = t0 + HARNESS_WAIT_S
        while True:
            rc = proc.poll()
            if psu is not None:
                try:
                    rss = psu.memory_info().rss
                    if rss > peak:
                        peak = rss
                    for ch in psu.children(recursive=True):
                        try:
                            rss = ch.memory_info().rss
                            if rss > peak:
                                peak = rss
                        except Exception:
                            pass
                except Exception:
                    pass
            if rc is not None:
                break
            if time.perf_counter() > deadline:
                proc.kill()
                try:
                    proc.wait(timeout=1)
                except Exception:
                    pass
                rec["reason"] = f"harness killed after {HARNESS_WAIT_S}s (impl hung)"
                rec["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
                rec["peak_mb"] = round(peak / (1024 * 1024), 3)
                rec["exit_code"] = proc.returncode
                return rec
            time.sleep(0.03)
        stdout, stderr = proc.communicate(timeout=1)
        rec["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
        rec["peak_mb"] = round(peak / (1024 * 1024), 3)
        rec["exit_code"] = proc.returncode
        rec["stdout"] = (stdout or "")[-2000:]
        rec["stderr"] = (stderr or "")[-2000:]
    except Exception as exc:
        rec["reason"] = f"harness spawn error: {type(exc).__name__}: {exc}"
        return rec

    if not result_path.is_file():
        rec["reason"] = "no result.json written"
        return rec
    try:
        doc = json.loads(result_path.read_text(encoding="utf-8"))
    except Exception as exc:
        rec["reason"] = f"result.json not valid JSON: {exc}"
        return rec
    rec["result"] = doc
    schema_errs = validate_result(doc)
    rec["schema_errors"] = schema_errs
    if schema_errs:
        rec["reason"] = "schema: " + "; ".join(schema_errs[:4])
        return rec
    rec["passed"], rec["reason"] = evaluate(tool, case, _load_fixture(case), doc)
    if rec["passed"] and tool == "textparse":
        tsv = out_dir / "snapshot.tsv"
        if not tsv.is_file():
            rec["passed"], rec["reason"] = False, "textparse: snapshot.tsv missing"
        else:
            first = tsv.read_text(encoding="utf-8-sig", errors="replace").splitlines()[:1]
            if not first or first[0].strip() != TSV_HEADER:
                rec["passed"], rec["reason"] = False, "textparse: snapshot.tsv header mismatch"
    return rec


def _findings(doc: dict) -> list:
    raw = doc.get("findings") or []
    return raw if isinstance(raw, list) else []


def evaluate(tool: str, case: str, fixture: dict, doc: dict) -> tuple[bool, str]:
    expected = fixture.get("expected") or {}
    classes = collected_classes(doc)
    missing = [c for c in expected.get("must_error_classes") or [] if c not in classes]
    if missing:
        return False, f"missing error_class {missing} (got {sorted(classes)})"

    findings = _findings(doc)
    leftover_pids = set(expected.get("leftover_pids") or [])
    cycle_pids = set(expected.get("cycle_pids") or [])

    if case == "zombie" and leftover_pids and tool == "portscan":
        flagged = set()
        for item in findings:
            if not isinstance(item, dict):
                continue
            if item.get("leftover") in (True, 1, "1", "true", "yes"):
                try:
                    flagged.add(int(item.get("pid")))
                except Exception:
                    pass
        if not leftover_pids.issubset(flagged):
            # accept if errors mention the leftover pid
            mentioned = _mentioned_pids(doc)
            if not leftover_pids.issubset(flagged | mentioned):
                return False, f"leftover pids not flagged: {sorted(leftover_pids - flagged)}"

    if case == "zombie" and cycle_pids and tool == "proctree":
        cyc = set()
        residuals_ok = False
        for item in findings:
            if not isinstance(item, dict):
                continue
            try:
                pid = int(item.get("pid"))
            except Exception:
                continue
            if item.get("in_cycle") in (True, 1, "1", "true", "yes"):
                cyc.add(pid)
            try:
                if int(item.get("residual_count") or 0) >= 1 and str(item.get("name")) == "dead-holder.exe":
                    residuals_ok = True
            except Exception:
                pass
            if pid in leftover_pids:
                residuals_ok = True
        if not cycle_pids.issubset(cyc):
            return False, f"cycle pids not marked in_cycle: {sorted(cycle_pids - cyc)}"
        if leftover_pids and not residuals_ok and leftover_pids.isdisjoint(_mentioned_pids(doc)):
            return False, "orphan leftover not reflected in residual_count/findings/errors"

    if case == "zombie" and leftover_pids and tool == "textparse":
        mentioned = _mentioned_pids(doc)
        leftover_rows = False
        for item in findings:
            if not isinstance(item, dict):
                continue
            try:
                pid = int(item.get("pid"))
            except Exception:
                continue
            if pid in leftover_pids and item.get("leftover") in (True, 1, "1", "true", "yes"):
                leftover_rows = True
        # snapshot.tsv is checked by caller via out dir; findings/errors are enough here
        if not leftover_rows and not leftover_pids.issubset(mentioned):
            return False, "textparse did not mark leftover pid 9999 in findings or errors"

    return True, "ok"


def _mentioned_pids(doc: dict) -> set[int]:
    out: set[int] = set()
    blob = [doc]
    blob.extend(doc.get("errors") or [])
    blob.extend(doc.get("findings") or [])
    for item in blob:
        if not isinstance(item, dict):
            continue
        for key in ("pid", "port"):
            try:
                if item.get(key) is not None and key == "pid":
                    out.add(int(item.get(key)))
            except Exception:
                pass
        msg = item.get("message")
        if isinstance(msg, str) and "9999" in msg:
            out.add(9999)
    return out


def run_one(tool: str, impl: str) -> dict:
    impl_dir = TOOLKIT / tool / impl
    impl_dir.mkdir(parents=True, exist_ok=True)
    cases = []
    passed = 0
    for case in CASES:
        fixture_path = HERE / "fixtures" / f"{case}.json"
        out_dir = impl_dir / "out" / case
        rec = _run_impl(tool, impl, case, fixture_path, out_dir)
        if rec["passed"]:
            passed += 1
        cases.append(rec)
    summary = {
        "tool": tool,
        "impl": impl,
        "passed": passed,
        "total": len(CASES),
        "elapsed_ms": sum(c.get("elapsed_ms") or 0 for c in cases),
        "peak_mb": max((c.get("peak_mb") or 0) for c in cases) if cases else 0,
        "cases": cases,
    }
    out_path = impl_dir / "HARNESS.json"
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--tool", choices=TOOLS)
    p.add_argument("--impl", help="impl-1 .. impl-5")
    p.add_argument("--all", action="store_true")
    args = p.parse_args(argv)
    targets = []
    if args.all:
        for tool in TOOLS:
            for n in range(1, 6):
                targets.append((tool, f"impl-{n}"))
    else:
        if not args.tool or not args.impl:
            print("usage: harness.py --tool <tool> --impl impl-N   OR  --all", file=sys.stderr)
            return 2
        targets.append((args.tool, args.impl))
    summaries = [run_one(tool, impl) for tool, impl in targets]
    print(json.dumps(summaries if len(summaries) > 1 else summaries[0], ensure_ascii=False, indent=2))
    # exit 0 even on RED so Devin can read JSON; Acceptance is passed==total
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
