"""Stateless, stdlib-only Devin runner; result exit codes follow CONTRACT.md."""

import argparse
import contextlib
import io
import json
import os
import re
import runpy
import subprocess
import sys
import threading
import time
from pathlib import Path


HERE = Path(__file__).resolve().parent
SHARED_PREHOOK = HERE.parent / "prehook" / "prehook.py"
MODEL = "swe-2-max"
PERMISSION = re.compile(rb"\b(?:401|403|429)\b|access denied|permission denied|unauthorized|forbidden", re.I)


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


def build_command(binary, final, export):
    return [
        binary, "--permission-mode", "accept-edits", "--respect-workspace-trust", "true",
        "--model", MODEL, "--prompt-file", str(final), "--export", str(export),
    ]


def start_child(command, workdir):
    return subprocess.Popen(
        command, cwd=str(workdir), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def drain_output(stream, flags):
    """Retain reason flags only, never child text, in files or console output."""
    tail = b""
    try:
        read = getattr(stream, "read1", stream.read)
        while True:
            chunk = read(4096)
            if not chunk:
                break
            window = tail + chunk
            if PERMISSION.search(window):
                flags["permission"] = True
            tail = window[-64:]
    except (OSError, ValueError):
        pass
    finally:
        stream.close()


def fingerprint(path):
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size, stat.st_ino
    except FileNotFoundError:
        return None


def execute(spec, workdir, out_dir, result, count_override):
    count = count_override
    if count is None and not spec["dry_run"]:
        count = count_devin_roots()
    if count is not None and count >= spec.get("cap", 20):
        result.update(status="cap_full", exit_code=2)
        return
    if spec["dry_run"]:
        result.update(status="dry_run", exit_code=0)
        return

    export = out_dir / "last_message.json"
    before_export = fingerprint(export)
    child = start_child(result["cmd"], workdir)
    flags = {"permission": False}
    reader = None
    if child.stdout is not None:
        reader = threading.Thread(target=drain_output, args=(child.stdout, flags), daemon=True)
        reader.start()
    try:
        child_code = child.wait(timeout=spec["timeout_s"])
    except subprocess.TimeoutExpired:
        # Do not use subprocess.run(timeout=...) or a Popen context manager:
        # the former stops the child; the latter waits past the deadline.
        result.update(status="timeout", exit_code=3, error_class="timeout")
        return
    if reader is not None:
        reader.join(timeout=0.2)
    if child_code == 0:
        result.update(status="ok", exit_code=0)
    else:
        result.update(
            status="fail", exit_code=2,
            error_class="permission" if flags["permission"] or child_code in (401, 403, 429) else "crash",
        )
    if export.is_file() and fingerprint(export) != before_export:
        result["last_message_path"] = str(export)


def write_results(out_dir, result, protected_inputs):
    targets = [out_dir / "result.json", out_dir / "result.md"]
    if any(path.resolve() in protected_inputs for path in targets):
        raise ValueError("result path aliases an input")
    out_dir.mkdir(parents=True, exist_ok=True)
    targets[0].write_text(json.dumps(result, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    lines = ["# Devin runner result"]
    lines.extend(f"- {key}: {json.dumps(value, ensure_ascii=True)}" for key, value in result.items())
    if result["status"] == "timeout":
        lines.append("- The deadline elapsed; the child was left running. Inspect it before resubmitting.")
    targets[1].write_text("\n".join(lines) + "\n", encoding="utf-8")


def nonnegative_int(text):
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be nonnegative")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--devin-bin", default="devin.exe")
    parser.add_argument("--count-override", type=nonnegative_int)
    args = parser.parse_args(argv)
    started = time.monotonic()
    spec_path = args.spec.resolve()
    out_dir = spec_path.parent / "out"
    protected_inputs = {spec_path}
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
        if brief_path is not None:
            protected_inputs.add(brief_path)
        artifacts = [out_dir / name for name in ("brief.txt", "final.txt", "last_message.json", "result.json", "result.md")]
        if any(path.resolve() in protected_inputs for path in artifacts):
            raise ValueError("artifact path aliases an input")
        out_dir.mkdir(parents=True, exist_ok=True)
        source, final, export = artifacts[:3]
        source.write_text(brief, encoding="utf-8")
        apply_prehook(source, final)
        result["cmd"] = build_command(args.devin_bin, final, export)
        execute(spec, workdir, out_dir, result, args.count_override)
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
        write_results(out_dir, result, protected_inputs)
    except Exception:
        result.update(status="fail", exit_code=1, error_class="crash")
    print(json.dumps(result, ensure_ascii=True))
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
