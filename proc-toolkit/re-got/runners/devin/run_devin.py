"""Stateless, stdlib-only Devin runner; result exit codes follow CONTRACT.md."""

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import runpy
import subprocess
import sys
import time
from pathlib import Path


HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parents[3]
SHARED_PREHOOK = HERE.parent / "prehook" / "prehook.py"
HOST_TOOLS = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "grokbot-tools"
DEVIN_SUB = HOST_TOOLS / "devin-sub" / "devin_sub.py"
DISPATCH_RUNS_DIR = HOST_TOOLS / "devin-dispatch" / "runs"
MODEL = "swe-2-1-max"
FREE_MODELS = (MODEL, "swe-2-max", "swe-2-flash-max")
RUN_ID = re.compile(r"brief-[a-f0-9]{24}")
PERMISSION = re.compile(
    rb"(?im)^\s*(?:error:\s*)?(?:(?:HTTP|status)\s+(?:401|403|429)\b|"
    rb"(?:access denied|permission denied|unauthorized|forbidden)\b)"
)
NO_REPLAY = {"auth_no_retry", "rate_limit_no_replay", "paid_ultrafast_blocked", "sub_disabled_or_recursion"}
WAIT_STATES = {"PENDING", "DISPATCHING", "RUNNING"}


class PrehookError(ValueError):
    pass


def checked_input(path):
    path = Path(path).resolve()
    if any(part.lower().startswith(".env") or part.lower() in {".secrets", "auth.json"} for part in path.parts):
        raise PermissionError("protected input")
    return path


def relative_path(value, base):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("path must be a nonempty string")
    path = Path(value)
    return (base / path).resolve() if not path.is_absolute() else path.resolve()


def positive_int(value):
    return type(value) is int and value > 0


def validate(spec, base):
    if not isinstance(spec, dict):
        raise ValueError("spec must be an object")
    if not isinstance(spec.get("id"), str) or not spec["id"].strip():
        raise ValueError("missing id")
    if spec.get("runner") != "devin":
        raise ValueError("runner must be devin")
    if not positive_int(spec.get("timeout_s")) or not positive_int(spec.get("cap", 20)):
        raise ValueError("timeout_s and cap must be positive integers")
    if type(spec.get("dry_run")) is not bool:
        raise ValueError("dry_run must be boolean")
    if ("brief" in spec) == ("brief_path" in spec):
        raise ValueError("provide exactly one brief source")
    workdir = checked_input(relative_path(spec.get("workdir"), base))
    if not workdir.is_dir():
        raise ValueError("workdir must exist")
    if "brief" in spec:
        if not isinstance(spec["brief"], str):
            raise ValueError("brief must be text")
        return workdir, spec["brief"], None
    source = checked_input(relative_path(spec["brief_path"], base))
    return workdir, source.read_text(encoding="utf-8-sig"), source


def apply_prehook(source, destination):
    """Execute the contracted prehook CLI in-process, including on dry runs."""
    prehook = SHARED_PREHOOK if SHARED_PREHOOK.is_file() else HERE / "prehook_fallback.py"
    previous_argv = sys.argv
    try:
        destination.write_text("", encoding="utf-8")
        sys.argv = [str(prehook), "--in", str(source), "--out", str(destination), "--runner", "devin"]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                runpy.run_path(str(prehook), run_name="__main__")
            except SystemExit as exc:
                if exc.code not in (None, 0):
                    raise PrehookError("prehook rejected input") from None
        text = destination.read_text(encoding="utf-8-sig")
        if not text.startswith("## re-got prehook") or "[AWX][api-spend]" not in text:
            raise PrehookError("prehook did not supply required guards")
    except Exception:
        raise PrehookError("prehook unavailable or invalid") from None
    finally:
        sys.argv = previous_argv


def count_devin_roots():
    """Count only devin.exe command lines with --prompt-file; fail closed."""
    if os.name != "nt":
        raise PermissionError("Win32 process inventory unavailable")
    query = (
        "$ErrorActionPreference='Stop'; $n=0; "
        "foreach ($p in @(Get-CimInstance Win32_Process -Filter \"Name = 'devin.exe'\" -ErrorAction Stop)) { "
        "if (-not $p.CommandLine) { throw 'unreadable-commandline' }; "
        "if ($p.CommandLine -match '--prompt-file') { $n++ } }; [Console]::Out.Write($n)"
    )
    try:
        child = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", query],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output, _ = child.communicate(timeout=5)
        if child.returncode != 0 or not re.fullmatch(rb"\s*\d+\s*", output):
            raise PermissionError("process inventory unavailable")
        return int(output)
    except (OSError, subprocess.SubprocessError):
        # communicate(timeout=...) leaves the inventory process alone.
        raise PermissionError("process inventory unavailable") from None


def build_command(brief, model):
    return [sys.executable, "-B", str(DEVIN_SUB), "submit-brief", str(brief), "--mode", "smart", "--model", model]


def start_child(command, workdir):
    return subprocess.Popen(
        command, cwd=str(workdir), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def read_receipt(command, workdir, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(command, 0)
    child = start_child(command, workdir)
    # communicate's timeout leaves the managed request running.
    stdout, stderr = child.communicate(timeout=max(0, deadline - time.monotonic()))
    try:
        receipt = json.loads(stdout)
    except (ValueError, TypeError):
        receipt = None
    return receipt if isinstance(receipt, dict) else {}, child.returncode, bool(PERMISSION.search(stderr or b""))


def no_replay(receipt, code=0, denied=False):
    reason = str(receipt.get("reason") or "").partition(":")[0].strip()
    return (denied or code in (401, 403, 429)
            or reason in NO_REPLAY
            or receipt.get("verdict") in ("RATE_LIMITED", "AUTH_BLOCKED", "AUTH_FAILED", "AUTH_DENIED")
            or str(receipt.get("exitCode")) in ("401", "403", "429"))


def native_dir(run_dir):
    if not isinstance(run_dir, str) or not run_dir:
        return None
    try:
        root = DISPATCH_RUNS_DIR.resolve()
        run = checked_input(run_dir)
        parts = run.relative_to(root).parts
        if len(parts) == 1 or (len(parts) == 3 and parts[0] == "_archive"):
            return run
    except (OSError, ValueError):
        pass
    return None


def native_export(run):
    if run is not None:
        export = run / "conversation.export"
        if export == export.resolve() and export.is_file():
            return str(export)
    return None


def native_json(run, name):
    path = run / name
    if path.resolve() != path:
        return {}
    try:
        with path.open("rb") as stream:
            data = json.loads(stream.read(512 * 1024))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def native_outcome(row, run):
    """Read the dispatcher's exact terminal receipt, without changing Sub acceptance."""
    if run is None or row.get("started") is not True or row.get("fallbackProvider"):
        return ""
    stop = native_json(run, "dispatch-stop.json")
    native = native_json(run, "runner-output/run.json")
    if (native.get("scope") != "devin-dispatch" or not native.get("runId")
            or stop.get("runId") != native["runId"]):
        return ""
    if stop.get("providerFailure") in ("auth", "rate_limit") or native.get("exitCode") in (401, 403, 429):
        return "permission"
    start, end = native.get("launchObservation"), native.get("processExit")
    if (isinstance(start, dict) and start.get("confirmed") is True and start.get("state") == "started"
            and isinstance(end, dict) and end.get("confirmed") is True
            and stop.get("processExitConfirmed") is True and stop.get("commandSucceeded") is True
            and type(native.get("exitCode")) is int and native["exitCode"] == 0
            and not stop.get("providerFailure") and row.get("verdict") in ("DONE", "CHANNEL_DONE")):
        return "ok"
    return ""


def finish_observation(row, result):
    run = native_dir(row.get("devin_run_dir"))
    outcome = native_outcome(row, run)
    if outcome == "permission":
        result.update(status="fail", exit_code=2, error_class="permission")
    elif outcome == "ok" or (row.get("state") == "DONE" and row.get("started") is True
                            and row.get("returned") is True and not row.get("fallbackProvider")):
        result.update(status="ok", exit_code=0, last_message_path=native_export(run))
        effort = row.get("reasoningEffort")
        if effort in ("max", "high", "medium", "low"):
            result["effort"] = effort
    elif row.get("state") == "BLOCKED":
        result.update(status="blocked", exit_code=2, error_class="crash")
    else:
        result.update(status="fail", exit_code=2, error_class="crash")


def observe_result(run_id, digest, workdir, deadline, result):
    status_cmd = [sys.executable, "-B", str(DEVIN_SUB), "status", "--run-id", run_id]
    while True:
        receipt, code, denied = read_receipt(status_cmd, workdir, deadline)
        rows = receipt.get("runs")
        row = rows[0] if isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict) else {}
        if no_replay(receipt, code, denied):
            result.update(status="fail", exit_code=2, error_class="permission")
        elif code or receipt.get("ok") is not True or row.get("run_id") != run_id or row.get("sourceBriefSha256") != digest:
            result.update(status="fail", exit_code=2, error_class="schema")
        elif no_replay(row):
            result.update(status="fail", exit_code=2, error_class="permission")
        elif row.get("state") in WAIT_STATES or row.get("awaitingLatePublication") is True:
            time.sleep(max(0, min(2, deadline - time.monotonic())))
            continue
        else:
            finish_observation(row, result)
        return


def execute(spec, workdir, result, count_override, digest):
    if not spec["dry_run"] and workdir != PROJECT_ROOT:
        raise PermissionError("managed Devin workspace mismatch")
    count = count_override
    if count is None and not spec["dry_run"]:
        count = count_devin_roots()
    if count is not None and count >= spec.get("cap", 20):
        result.update(status="cap_full", exit_code=2)
        return
    if spec["dry_run"]:
        result.update(status="dry_run", exit_code=0)
        return

    run_id = None
    deadline = time.monotonic() + spec["timeout_s"]
    try:
        receipt, code, denied = read_receipt(result["cmd"], workdir, deadline)
        candidate = receipt.get("subRunId")
        if isinstance(candidate, str) and RUN_ID.fullmatch(candidate) and receipt.get("sourceBriefSha256") == digest:
            run_id = candidate
        if no_replay(receipt, code, denied):
            failed = receipt.get("state") in ("FAILED", "NEEDS_CONFIRM") or receipt.get("started") is True
            result.update(status="fail" if failed else "blocked", exit_code=2, error_class="permission")
        elif code or receipt.get("ok") is not True:
            result.update(status="blocked", exit_code=2, error_class="crash")
        elif run_id is None:
            result.update(status="fail", exit_code=2, error_class="schema")
        else:
            observe_result(run_id, digest, workdir, deadline, result)
    except subprocess.TimeoutExpired:
        result.update(status="timeout", exit_code=3, error_class="timeout")
    return run_id


def write_results(out_dir, result, protected_inputs, run_id=None):
    targets = [out_dir / "result.json", out_dir / "result.md"]
    if any(path.resolve() in protected_inputs for path in targets):
        raise ValueError("result path aliases an input")
    out_dir.mkdir(parents=True, exist_ok=True)
    targets[0].write_text(json.dumps(result, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    lines = ["# Devin runner result"]
    lines.extend(f"- {key}: {json.dumps(value, ensure_ascii=True)}" for key, value in result.items())
    if run_id:
        lines.append(f"- Managed receipt: {run_id} (passive status with --run-id)")
    if result["status"] == "timeout":
        lines.append("- The observation deadline elapsed. Inspect the existing managed request before taking further action.")
    targets[1].write_text("\n".join(lines) + "\n", encoding="utf-8")


def nonnegative_int(text):
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be nonnegative")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--devin-bin", default="devin.exe", help=argparse.SUPPRESS)
    parser.add_argument("--count-override", type=nonnegative_int)
    args = parser.parse_args(argv)
    started = time.monotonic()
    spec_path = args.spec.resolve()
    out_dir = spec_path.parent / "out"
    protected_inputs = {spec_path}
    run_id = None
    result = {
        "id": "", "runner": "devin", "status": "blocked", "exit_code": 2,
        "model": MODEL, "effort": "", "cmd": [], "elapsed_ms": 0,
        "error_class": None, "last_message_path": None,
    }
    try:
        spec = json.loads(checked_input(spec_path).read_text(encoding="utf-8-sig"))
        if isinstance(spec, dict):
            if isinstance(spec.get("id"), str):
                result["id"] = spec["id"]
            out_dir = checked_input(relative_path(spec.get("out_dir"), spec_path.parent))
        workdir, brief, brief_path = validate(spec, spec_path.parent)
        model = spec.get("model", MODEL)
        if args.devin_bin != "devin.exe":
            raise PermissionError("direct executable override is unavailable under managed Devin")
        if model not in FREE_MODELS:
            raise PermissionError("managed runner requires a supported free model")
        result["model"] = model
        if brief_path is not None:
            protected_inputs.add(brief_path)
        artifacts = [out_dir / name for name in ("brief.txt", "final.txt", "last_message.json", "result.json", "result.md")]
        if any(path.resolve() in protected_inputs for path in artifacts):
            raise ValueError("artifact path aliases an input")
        out_dir.mkdir(parents=True, exist_ok=True)
        source, final = artifacts[:2]
        source.write_text(brief, encoding="utf-8")
        apply_prehook(source, final)
        guarded = final.read_bytes()
        digest = hashlib.sha256(guarded).hexdigest()
        intake = out_dir / f"PASTE_DEVIN_regot_{digest[:24]}.txt"
        if intake.resolve() != intake or intake in protected_inputs:
            raise ValueError("managed brief path aliases an input")
        if not spec["dry_run"]:
            try:
                with intake.open("xb") as stream:
                    stream.write(guarded)
            except FileExistsError:
                if intake.read_bytes() != guarded:
                    raise ValueError("managed brief already has different content") from None
        result["cmd"] = build_command(intake, model)
        run_id = execute(spec, workdir, result, args.count_override, digest)
    except PermissionError:
        result.update(status="blocked", exit_code=2, error_class="permission")
    except (ValueError, TypeError, UnicodeError, FileNotFoundError) as exc:
        result.update(status="blocked", exit_code=2, error_class="crash" if isinstance(exc, FileNotFoundError) and result["cmd"] else "schema")
    except OSError:
        result.update(status="blocked", exit_code=2, error_class="crash")
    except Exception:
        result.update(status="fail", exit_code=1, error_class="crash")
    result["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    try:
        write_results(out_dir, result, protected_inputs, run_id)
    except Exception:
        result.update(status="fail", exit_code=1, error_class="crash")
    print(json.dumps(result, ensure_ascii=True))
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
