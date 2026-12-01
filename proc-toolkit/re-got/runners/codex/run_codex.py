"""Stateless, stdlib-only Codex runner implementing re-got CONTRACT.md."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Sequence

MODEL = "gpt-6.2-sol"
EFFORT = "ultra"
MARKER = "## re-got prehook"
END_MARKER = "## end re-got prehook"
LANE_ROOT = Path(__file__).resolve().parent
RE_GOT_ROOT = LANE_ROOT.parent.parent
PROJECT_ROOT = RE_GOT_ROOT.parent.parent
PREHOOK_PATH = RE_GOT_ROOT / "runners" / "prehook" / "prehook.py"
DISPATCH_PREAMBLE = (
    PROJECT_ROOT / "var/codex-opt-20261024/dispatch-preamble/PREAMBLE.txt"
)


class SpecError(ValueError):
    """A blocked specification; messages are public reason codes only."""


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise SpecError("invalid_cli_arguments")


def checked_path(value: str, base: Path) -> Path:
    path = Path(value)
    original = base / path if not path.is_absolute() else path
    resolved = original.resolve()
    for candidate in (original, resolved):
        if any(part.lower().startswith(".env") or part.lower() in {".secrets", "auth.json"}
               for part in candidate.parts):
            raise SpecError("sensitive_path_denied")
    return resolved


def fallback_prehook(brief: str, preamble_path: Path = DISPATCH_PREAMBLE) -> str:
    """Minimal contract copy, used only while the shared prehook is absent."""
    # A bare user-supplied marker must not bypass the forced preamble.
    while brief.startswith((MARKER + "\n", MARKER + "\r\n")):
        closing = re.search(r"(?m)^" + re.escape(END_MARKER) + r"(?:\r?\n|$)", brief)
        if closing is None:
            break
        brief = brief[closing.end():]
        if brief.startswith("\r\n"):
            brief = brief[2:]
        elif brief.startswith("\n"):
            brief = brief[1:]
    preamble = (
        f"{MARKER}\n"
        "Stateless: one call = one child. No chat or confirmation prompts.\n"
        "Never read .env/.env.shared/.secrets/auth.json or print secrets.\n"
        "Never kill, suspend, or re-prioritize processes.\n"
        "Write result.json/result.md; statuses: ok/fail/timeout/dry_run/cap_full/blocked.\n"
        "Exit codes: 0 ok/dry_run; 2 child failed/blocked/cap_full; 3 timeout; 1 internal.\n"
        "401/403/429 -> permission; never retry.\n"
        "[AWX][api-spend] Use Codex subscription/login; no paid API calls.\n"
        f"Codex model fixed: {MODEL}; effort fixed: {EFFORT}.\n"
    )
    if preamble_path.is_file():
        preamble += "\n" + preamble_path.read_text(encoding="utf-8-sig").rstrip() + "\n"
    return preamble + END_MARKER + "\n\n" + brief


def apply_prehook(brief_path: Path, final_path: Path,
                  prehook_path: Path = PREHOOK_PATH) -> None:
    if not prehook_path.is_file():
        final_path.write_text(
            fallback_prehook(brief_path.read_text(encoding="utf-8-sig")),
            encoding="utf-8",
        )
        return
    # Use the published CLI entry point through importlib, with no second child.
    name = "_re_got_codex_prehook"
    module_spec = importlib.util.spec_from_file_location(name, prehook_path)
    if module_spec is None or module_spec.loader is None:
        raise RuntimeError("prehook_unloadable")
    module = importlib.util.module_from_spec(module_spec)
    previous = sys.modules.get(name)
    sys.modules[name] = module
    try:
        module_spec.loader.exec_module(module)
        try:
            code = module.main([
                "--in", str(brief_path), "--out", str(final_path), "--runner", "codex",
            ])
        except SystemExit as exc:
            code = exc.code
        if code not in (None, 0) or not final_path.is_file():
            raise RuntimeError("prehook_failed")
        if MARKER not in final_path.read_text(encoding="utf-8-sig"):
            raise RuntimeError("prehook_marker_missing")
    finally:
        if previous is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = previous


def codex_prefix(override: str | None) -> list[str]:
    if override is not None:
        # A JSON argv prefix permits a real Python fake child, without a shell.
        prefix = json.loads(override) if override.lstrip().startswith("[") else [override]
        if not isinstance(prefix, list) or not prefix or any(
            not isinstance(part, str) or not part or "\x00" in part for part in prefix
        ):
            raise SpecError("invalid_codex_bin")
        return prefix
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise SpecError("codex_not_installed")
    binaries = [path for path in (Path(local_app_data) / "OpenAI/Codex/bin").glob(
        "*/codex.exe"
    ) if path.is_file()]
    if not binaries:
        raise SpecError("codex_not_installed")
    newest = max(binaries, key=lambda path: (path.stat().st_mtime_ns, str(path)))
    return [str(newest.resolve())]


def build_command(prefix: list[str], workdir: Path, last_message: Path) -> list[str]:
    return prefix + [
        "exec", "--json", "-o", str(last_message), "-m", MODEL,
        "-c", f'model_reasoning_effort="{EFFORT}"', "-C", str(workdir),
        "--ephemeral", "-",
    ]


def error_class(text: str) -> str:
    if re.search(r"\b(?:401|403|429)\b|access[ _-]*denied|permission[ _-]*denied|"
                 r"unauthori[sz]ed|forbidden|rate[ _-]*limit", text, re.I):
        return "permission"
    if re.search(r"timed?[ _-]*out|timeout", text, re.I):
        return "timeout"
    if re.search(r"\bschema\b|invalid json|json decode|jsondecode", text, re.I):
        return "schema"
    if re.search(r"\bzombie\b|\bdefunct\b", text, re.I):
        return "zombie"
    return "crash"


def classify_stderr(stream) -> tuple[bool, str]:
    """Scan a fixed snapshot with bounded memory, including chunk boundaries."""
    size = stream.seek(0, os.SEEK_END)
    stream.seek(0)
    remaining, tail, primary = size, "", "crash"
    rank = {"crash": 0, "zombie": 1, "schema": 2, "timeout": 3, "permission": 4}
    while remaining:
        chunk = stream.read(min(remaining, 65536))
        if not chunk:
            break
        remaining -= len(chunk)
        text = tail + chunk.decode("utf-8", errors="replace")
        klass = error_class(text)
        if rank[klass] > rank[primary]:
            primary = klass
        if primary == "permission":
            break
        tail = text[-128:]
    return size > 0, primary


def empty_result() -> dict:
    return {
        "id": "", "runner": "codex", "status": "fail", "exit_code": 1,
        "model": MODEL, "effort": EFFORT, "cmd": [], "elapsed_ms": 0,
        "error_class": None, "last_message_path": None,
    }


def validate_spec(spec: dict, base: Path) -> tuple[Path, str, int, bool]:
    if spec.get("model", MODEL) != MODEL:
        raise SpecError("model_must_be_gpt_6_1_sol")
    if spec.get("effort", EFFORT) != EFFORT:
        raise SpecError("effort_must_be_ultra")
    if spec.get("runner") != "codex":
        raise SpecError("runner_must_be_codex")
    if not isinstance(spec.get("id"), str) or not spec["id"].strip():
        raise SpecError("invalid_id")
    if not isinstance(spec.get("workdir"), str) or not spec["workdir"].strip():
        raise SpecError("invalid_workdir")
    workdir = checked_path(spec["workdir"], base)
    if not workdir.is_dir():
        raise SpecError("workdir_missing")
    timeout = spec.get("timeout_s")
    if type(timeout) is not int or timeout <= 0:
        raise SpecError("invalid_timeout_s")
    if type(spec.get("dry_run")) is not bool:
        raise SpecError("invalid_dry_run")
    if ("brief" in spec) == ("brief_path" in spec):
        raise SpecError("provide_brief_or_brief_path")
    if "brief" in spec:
        brief = spec["brief"]
    else:
        if not isinstance(spec["brief_path"], str) or not spec["brief_path"].strip():
            raise SpecError("invalid_brief_path")
        brief = checked_path(spec["brief_path"], base).read_text(encoding="utf-8-sig")
    if not isinstance(brief, str) or not brief.strip():
        raise SpecError("invalid_brief")
    return workdir, brief, timeout, spec["dry_run"]


def execute_child(cmd: list[str], workdir: Path, prompt_path: Path,
                  timeout_s: int, out_dir: Path) -> tuple[str, int, str | None]:
    # Files avoid pipe deadlocks and keep potentially private stderr out of logs.
    # A timeout must not kill/suspend/re-prioritize even our own child.
    with prompt_path.open("rb") as prompt, tempfile.TemporaryFile(dir=out_dir) as err:
        try:
            child = subprocess.Popen(
                cmd, cwd=workdir, stdin=prompt, stdout=subprocess.DEVNULL,
                stderr=err, shell=False,
            )
        except PermissionError:
            return "blocked", 2, "permission"
        except OSError:
            return "fail", 2, "crash"
        timed_out = False
        try:
            child_code = child.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            child_code = None
        has_diagnostic, klass = classify_stderr(err)
    if has_diagnostic and klass == "permission":
        return "blocked", 2, "permission"
    if timed_out or (child_code != 0 and klass == "timeout"):
        return "timeout", 3, "timeout"
    if child_code == 0:
        return "ok", 0, None
    return "fail", 2, klass


def write_result(result: dict, out_dir: Path, reason: str) -> None:
    (out_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    # Do not put briefs, raw diagnostics, or untrusted spec text in the report.
    lines = [
        "# Codex runner result", f"status: {result['status']}",
        f"exit_code: {result['exit_code']}", f"model: {MODEL}", f"effort: {EFFORT}",
        f"error_class: {result['error_class'] or 'none'}", f"reason: {reason}",
        f"elapsed_ms: {result['elapsed_ms']}", "retries: 0",
        "artifacts: result.json; command.json; brief.txt; final.txt; last_message.txt (if produced)",
        "timeout_policy: return without terminating the child",
    ]
    (out_dir / "result.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run(spec_file: Path, codex_bin: str | None = None) -> tuple[dict, str]:
    started = time.monotonic()
    result = empty_result()
    out_dir = None
    reason = "internal_error"
    try:
        spec_file = checked_path(str(spec_file), Path.cwd())
        spec = json.loads(spec_file.read_text(encoding="utf-8-sig"))
        if not isinstance(spec, dict):
            raise ValueError("spec_not_object")
        if isinstance(spec.get("id"), str):
            result["id"] = spec["id"]
        if not isinstance(spec.get("out_dir"), str) or not spec["out_dir"].strip():
            raise ValueError("invalid_out_dir")
        out_dir = checked_path(spec["out_dir"], spec_file.parent)
        out_dir.mkdir(parents=True, exist_ok=True)
        workdir, brief, timeout_s, dry_run = validate_spec(spec, spec_file.parent)
        brief_path, final_path = out_dir / "brief.txt", out_dir / "final.txt"
        last_message = out_dir / "last_message.txt"
        # Reused output directories must never publish a previous call's answer.
        if last_message.exists():
            last_message.unlink()
        brief_path.write_text(brief, encoding="utf-8")
        apply_prehook(brief_path, final_path)
        cmd = build_command(codex_prefix(codex_bin), workdir, last_message)
        result["cmd"] = cmd
        (out_dir / "command.json").write_text(
            json.dumps(cmd, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        if dry_run:
            result.update(status="dry_run", exit_code=0)
            reason = "dry_run_no_child"
        else:
            status, code, klass = execute_child(cmd, workdir, final_path, timeout_s, out_dir)
            result.update(status=status, exit_code=code, error_class=klass)
            reason = "child_" + status
            if last_message.is_file():
                result["last_message_path"] = str(last_message)
    except SpecError as exc:
        result.update(status="blocked", exit_code=2, error_class="schema")
        reason = str(exc)
    except (ValueError, UnicodeError):
        result.update(status="fail", exit_code=1, error_class="schema")
        reason = "invalid_spec_or_encoding"
    except PermissionError:
        result.update(status="blocked", exit_code=2, error_class="permission")
        reason = "file_permission_denied"
    except OSError:
        result.update(status="fail", exit_code=1, error_class="crash")
        reason = "file_unavailable"
    except Exception:
        result.update(status="fail", exit_code=1, error_class="crash")
        reason = "internal_or_prehook_error"
    result["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    if out_dir is not None:
        try:
            write_result(result, out_dir, reason)
        except OSError:
            result.update(status="fail", exit_code=1, error_class="crash")
            reason = "result_write_failed"
    return result, reason


def main(argv: Sequence[str] | None = None) -> int:
    parser = Parser(description=__doc__)
    parser.add_argument("spec_file", nargs="?", help="spec.json (or use --spec)")
    parser.add_argument("--spec", help="path to spec.json")
    parser.add_argument("--codex-bin", help="test hook: executable path or JSON argv prefix")
    try:
        args = parser.parse_args(argv)
        if bool(args.spec_file) == bool(args.spec):
            raise SpecError("provide_one_spec")
    except (SpecError, argparse.ArgumentError):
        result = empty_result()
        result["error_class"] = "schema"
        print(json.dumps(result))
        return 1
    result, _ = run(Path(args.spec or args.spec_file), args.codex_bin)
    print(json.dumps(result, ensure_ascii=True))
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
