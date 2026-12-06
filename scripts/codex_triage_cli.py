#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""codex_triage_cli.py — one bounded CLI for repo triage.

Unifies four existing guard tools behind a single entry point so agents avoid
PowerShell/cp949 parse errors, interactive `pause` hangs and unbounded stdout:

  search  bounded ripgrep search            -> codex_safe_search.py
  slice   numbered line slice of a repo file -> codex_safe_search.py
  sieve   run a command, keep error lines    -> vibe_test_sieve.py
  ports   process/port inspection            -> agent_proc_inspect.py
  bat     non-interactive .bat runner        -> dot_bat_run.py
  spring  plan, inspect and diagnose a Spring development cycle

Usage:
  python -B scripts/codex_triage_cli.py [--max-lines N] <command> [args...]
    search --pattern <re> [--path DIR] [--max-lines N] [--json]
    slice  --file <repo-rel> [--start N] [--end M] [--max-bytes B]
    sieve  [--dry-run] [--max-lines N] [--timeout S] -- <command...>
    ports  [who-owns P|ports|tree|doctor|loops|deadpid] [--max-lines N]
    bat    <alias|file.bat> [args] [--dry-run] [--json] [--timeout S]
    spring <plan|freshness|port-owner|diagnose|cycle-dry-run> [args...]

search/slice/sieve args pass through to their delegate unchanged (per-delegate
--max-lines/--json keep working). For ports/bat the triage layer consumes
--max-lines (stdout cap, default 200) and --outer-timeout (watchdog seconds,
default 120/900); every other token is forwarded verbatim, including --dry-run
and --timeout which belong to dot_bat_run.

Exit codes pass through the delegated tool (0 ok / zero-match, 2 usage or
blocked path, 124 timeout, 3 rg missing, child exit otherwise). Stdlib only,
UTF-8 stdio safe (errors=replace).
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import posixpath
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
DEFAULT_MAX_LINES = 200
HARD_MAX_LINES = 2000
TRUNC_MARK = "# TRUNCATED"
PROC_ACTIONS = ("who-owns", "ports", "tree", "doctor", "loops", "deadpid")
PORTS_GUARD_S = 120.0
BAT_GUARD_S = 900.0
SPRING_PORT = 25000
SPRING_STATIC_EXTS = frozenset({
    ".js", ".css", ".html", ".htm", ".svg", ".png", ".jpg", ".jpeg", ".webp",
    ".woff", ".woff2", ".map",
})
SPRING_IGNORED_DIRS = frozenset({"build", ".git", "var", "out", "node_modules", ".gradle", "project-cache"})
SPRING_VERDICTS = frozenset({
    "FRESH", "STALE_JAR", "STALE_CLASSES", "NO_JAR", "NO_CLASSES", "STALE_JVM",
    "STALE_BUILD_ID", "NO_ARTIFACT", "JVM_DOWN", "INDETERMINATE",
})


def _clamp_lines(value, default=DEFAULT_MAX_LINES):
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(1, min(n, HARD_MAX_LINES))


def _print_bounded(text, max_lines):
    """Print at most max_lines lines; return True when truncated."""
    if not text:
        return False
    lines = text.splitlines()
    shown = lines[:max_lines]
    sys.stdout.write("\n".join(shown) + "\n")
    if len(lines) > max_lines:
        print("%s reason=triage-max-lines kept=%d total=%d"
              % (TRUNC_MARK, max_lines, len(lines)))
        return True
    return False


def _run_inprocess(func, argv, cap):
    """Call delegate main(argv) capturing stdout; replay bounded."""
    buf = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(buf):
        try:
            code = func(list(argv))
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 2
    _print_bounded(buf.getvalue(), cap)
    return int(code or 0)


def _run_child(cmd, cap, timeout_s):
    """Run a delegate script; merge stderr into stdout, bound lines."""
    try:
        proc = subprocess.run(
            cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", timeout=timeout_s,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        _print_bounded(out, cap)
        print("%s reason=outer-timeout after %.0fs" % (TRUNC_MARK, timeout_s))
        return 124
    except OSError as exc:
        print("ERROR spawn-failed: %s" % exc, file=sys.stderr)
        return 2
    _print_bounded(proc.stdout or "", cap)
    return proc.returncode if proc.returncode is not None else 1


def _take_opt(argv, names, default=None):
    """Strip ``--name VALUE``/``--name=VALUE``; return (rest, value)."""
    rest, value, i = [], default, 0
    while i < len(argv):
        a = argv[i]
        hit = next((n for n in names
                    if a == n or a.startswith(n + "=")), None)
        if hit is None:
            rest.append(a)
            i += 1
            continue
        if "=" in a:
            value = a.split("=", 1)[1]
            i += 1
        elif i + 1 < len(argv):
            value = argv[i + 1]
            i += 2
        else:
            i += 1
    return rest, value


def _head_opts(argv):
    """Parse triage options that precede the subcommand token."""
    opts = {"help": False, "max_lines": None, "outer_timeout": None}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-h", "--help"):
            opts["help"] = True
            i += 1
        elif a == "--max-lines" and i + 1 < len(argv):
            opts["max_lines"] = _clamp_lines(argv[i + 1])
            i += 2
        elif a.startswith("--max-lines="):
            opts["max_lines"] = _clamp_lines(a.split("=", 1)[1])
            i += 1
        elif a == "--outer-timeout" and i + 1 < len(argv):
            opts["outer_timeout"] = float(argv[i + 1])
            i += 2
        elif a.startswith("--outer-timeout="):
            opts["outer_timeout"] = float(a.split("=", 1)[1])
            i += 1
        else:
            break
    return opts, argv[i:]


def _child_opts(argv, opts, default_cap, default_guard):
    """Split triage-owned flags out of ports/bat args."""
    rest, cap = _take_opt(argv, ("--max-lines",))
    rest, guard = _take_opt(rest, ("--outer-timeout",))
    cap_src = cap if cap is not None else opts["max_lines"]
    cap = _clamp_lines(cap_src, default_cap)
    if guard is not None:
        timeout_s = float(guard)
    else:
        timeout_s = opts["outer_timeout"] or default_guard
    return rest, cap, timeout_s


def cmd_search_slice(command, rest, opts):
    import codex_safe_search as css
    cap = opts["max_lines"] or HARD_MAX_LINES
    return _run_inprocess(css.main, [command] + rest, cap)


def cmd_sieve(rest, opts):
    import vibe_test_sieve as vts
    argv = list(rest)
    dry = "--dry-run" in argv
    while "--dry-run" in argv:
        argv.remove("--dry-run")
    if not dry:
        cap = opts["max_lines"] or HARD_MAX_LINES
        return _run_inprocess(vts.main, argv, cap)
    try:
        args, cmd = vts.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        print("[DRY_RUN] sieve plan INVALID (argparse exit %s)" % code)
        return code or 2
    preset = args.preset if args.preset != "auto" else vts.detect_preset(cmd)
    print("[DRY_RUN] sieve plan (not executed):")
    print("  preset=%s timeout=%ss max-lines=%s quiet-pass=%s"
          % (preset, args.timeout, args.max_lines, args.quiet_pass))
    print("  log-dir=%s" % args.log_dir)
    print("  cmd=%s" % " ".join(cmd))
    return 0


def cmd_ports(rest, opts):
    argv, cap, timeout_s = _child_opts(rest, opts,
                                     DEFAULT_MAX_LINES, PORTS_GUARD_S)
    if argv and argv[0] in PROC_ACTIONS:
        delegate = argv
    elif argv and not argv[0].startswith("-"):
        print("ERROR: unknown ports action: %s" % argv[0], file=sys.stderr)
        return 2
    else:
        delegate = ["ports"] + argv
    cmd = [sys.executable, "-B",
           str(SCRIPTS_DIR / "agent_proc_inspect.py")] + delegate
    return _run_child(cmd, cap, timeout_s)


def cmd_bat(rest, opts):
    argv, cap, timeout_s = _child_opts(rest, opts,
                                     DEFAULT_MAX_LINES, BAT_GUARD_S)
    cmd = [sys.executable, "-B",
           str(SCRIPTS_DIR / "dot_bat_run.py")] + argv
    return _run_child(cmd, cap, timeout_s)


def _spring_path_kind(raw):
    """ChangeClassifier.ps1 precedence, with explicit Gradle and JAR inputs."""
    path = raw.strip().replace("\\", "/").lower()
    path = re.sub(r"(?:\.[0-9a-f]{6,64})?\.apply$", "", path)
    path = posixpath.normpath(path).removeprefix(ROOT.as_posix().lower() + "/")
    parsed = PurePosixPath(path)
    directories, ext = set(parsed.parts[:-1]), parsed.suffix
    if directories & {"docs", "test", "tests"} or ext in {".md", ".txt"} or path.startswith("frontend/"):
        return "NONE"
    if ("scripts" in directories and ext == ".ps1") or (
        path.startswith("scripts/") and ext in {".py", ".js", ".cjs", ".mjs"}
    ):
        return "NONE"
    if ".bak-" in path:
        return "NONE"
    if ext == ".jar" and not directories & (SPRING_IGNORED_DIRS - {"build"}):
        return "JAR"
    if directories & SPRING_IGNORED_DIRS or ext in {".bak", ".tmp", ".swp", ".class", ".jar"}:
        return "NONE"
    if parsed.name.startswith(("build.gradle", "settings.gradle", "gradle")) or "gradle" in directories:
        return "JAR"
    if "static" in directories and ext in SPRING_STATIC_EXTS:
        return "STATIC"
    return "SPRING" if ext else "NONE"


def _spring_plan(port, kinds, freshness):
    plan = {"port": port, "buildNeeded": False, "recommendedCommand": None}
    if not kinds & {"JAR", "SPRING"}:
        if "STATIC" in kinds:
            return dict(plan, tier="STATIC", action="static_verify_only", recommendedScope="static_assets")
        return dict(plan, tier="NONE", action="skip_build", recommendedScope="none")

    jar = "JAR" in kinds
    reuse = freshness.get("artifactReuse", {}).get("reuseAllowed") is True
    action = "bootjar_and_isolated_verify" if jar else "compile_and_isolated_verify"
    command = r".\gradlew.bat bootJar" if jar else r".\gradlew.bat compileJava"
    if reuse:
        action = "reuse_verified_artifact"
        command = "python -B scripts/codex_triage_cli.py spring port-owner --port %d --json" % port
    return dict(plan, tier="SPRING", action=action, buildNeeded=not reuse,
                recommendedCommand=command, recommendedScope="isolated", reuseAllowed=reuse,
                jarVerdict=freshness.get("jarVerdict"), classesVerdict=freshness.get("classesVerdict"))


def _spring_child(argv, timeout):
    try:
        return subprocess.run([sys.executable, "-B", *argv], cwd=ROOT, capture_output=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess([], 124, '{"error":"delegate_timeout"}', "")
    except OSError:
        return subprocess.CompletedProcess([], 2, '{"error":"delegate_unavailable"}', "")


def _spring_child_json(child):
    try:
        report = json.loads(child.stdout)
        if isinstance(report, dict):
            return child.returncode, report
    except (ValueError, RecursionError):
        pass
    return child.returncode or 2, {"error": "delegate_report_unavailable"}


def _spring_freshness(argv, timeout, *, artifact_kind=None, cache=None):
    prefix = [str(SCRIPTS_DIR / "build_freshness_probe.py"), *argv, "--json"]
    options = ["--artifact-kind", artifact_kind] if artifact_kind else []
    if cache is not None:
        options.extend(["--fingerprint-cache", str(cache)])
    child = _spring_child(prefix + options, timeout)
    legacy_fallback = False
    if options and child.returncode == 2:
        unsupported = child.stderr.partition("unrecognized arguments:")[2]
        if "--artifact-kind" in unsupported or "--fingerprint-cache" in unsupported:
            # The legacy probe exited during argument parsing, before probing.
            legacy_fallback = True
            child = _spring_child(prefix, timeout)
    code, raw = _spring_child_json(child)
    verdicts = ("verdict", "artifactVerdict", "jarVerdict", "classesVerdict")
    report = {key: value for key in verdicts if isinstance(value := raw.get(key), str)
              and value in SPRING_VERDICTS}
    report["freshnessPassed"] = raw.get("freshnessPassed", report.get("verdict") == "FRESH") is True
    report["exitCode"] = raw["exitCode"] if type(raw.get("exitCode")) is int else code
    if type(raw.get("warnOnly")) is bool:
        report["warnOnly"] = raw["warnOnly"]
    if isinstance(raw.get("artifactReuse"), dict):
        report["artifactReuse"] = {
            "reuseAllowed": False if legacy_fallback else (raw["artifactReuse"].get("reuseAllowed") is True)
        }
    if legacy_fallback:
        report["legacyFallback"] = True
    if "error" in raw and not report.get("verdict"):
        report["error"] = ("delegate_timeout" if code == 124 else "freshness_report_unavailable")
    return code, report


def _spring_port_snapshot(port, owner, lease_dir):
    from agent_port_lease import ID_RE, PROTECTED_PORTS, lookup_port_owner, redact
    from safe_service_port_ctl import inspect_port

    protected = port in PROTECTED_PORTS
    lease = lookup_port_owner(port, store_dir=lease_dir)
    lease_owner = lease.get("owner") if lease is not None else None
    foreign = lease is not None and (not owner or lease_owner != owner)
    report = inspect_port(port)
    verdict = report.get("verdict")
    pids = [pid for pid in report.get("listeners", []) if type(pid) is int and pid > 0]
    public_owner = redact(lease_owner) if isinstance(lease_owner, str) and ID_RE.fullmatch(lease_owner) else None
    snapshot = {
        "port": port, "leased": lease is not None,
        "leaseOwner": public_owner,
        "foreignLease": foreign, "inspectVerdict": verdict if verdict in ("free", "owned", "foreign") else "unknown",
        "owned": report.get("owned") is True, "pids": pids,
        "safeToUse": not protected and not foreign and verdict == "free" and not pids,
    }
    if protected:
        snapshot["protectedPort"] = True
    return snapshot


def _spring_port_owner(port, owner, lease_dir, timeout):
    # The existing Windows listener inspection can block. Keep both read-only
    # calls under one watchdog and project the report before serializing it.
    code = (
        "import json, sys; sys.path.insert(0, sys.argv[1]); "
        "from codex_triage_cli import _spring_port_snapshot; "
        "print(json.dumps(_spring_port_snapshot(int(sys.argv[2]), sys.argv[3] or None, sys.argv[4] or None)))"
    )
    store = str(lease_dir.absolute()) if lease_dir is not None else ""
    child = _spring_child(["-c", code, str(SCRIPTS_DIR), str(port), owner or "", store], timeout)
    return _spring_child_json(child)


def _spring_port_number(value):
    try:
        port = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("port must be an integer") from None
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return port


def _spring_parser():
    parser = argparse.ArgumentParser(prog="codex_triage_cli.py spring", allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("freshness", help="forward arguments to the build freshness probe")
    for name in ("plan", "port-owner", "diagnose", "cycle-dry-run"):
        action = actions.add_parser(name, allow_abbrev=False)
        action.add_argument("--json", action="store_true")
        if name != "diagnose":
            action.add_argument("--port", type=_spring_port_number, default=SPRING_PORT,
                                required=name == "port-owner")
        if name in ("plan", "cycle-dry-run"):
            action.add_argument("--paths", action="append", required=True)
            action.add_argument("--fingerprint-cache", type=Path)
        if name in ("port-owner", "cycle-dry-run"):
            action.add_argument("--owner")
        if name == "port-owner":
            action.add_argument("--lease-dir", type=Path)
        if name == "diagnose":
            action.add_argument("--log-file", type=Path)
            action.add_argument("--exit-code", type=int)
    return parser


def _spring_cycle(args, timeout):
    kinds = {_spring_path_kind(path) for group in args.paths for path in group.split(",")}
    dry_run = args.action == "cycle-dry-run"
    code, freshness = 0, {}
    if dry_run or kinds & {"JAR", "SPRING"}:
        artifact_kind = "jar" if "JAR" in kinds else ("classes" if "SPRING" in kinds else None)
        code, freshness = _spring_freshness(["--port", str(args.port), "--warn-only"], timeout,
                                            artifact_kind=artifact_kind, cache=args.fingerprint_cache)
    plan = _spring_plan(args.port, kinds, freshness)
    if not dry_run:
        return 0, plan
    port_code, port_owner = _spring_port_owner(args.port, args.owner, None, timeout)
    role = "dev" if int(args.port) == 18190 else ("candidate" if int(args.port) == 19950 else None)
    browser_cmd = (
        "python -B run/g2-runtime/manage.py verify-browser --role %s" % role
        if role
        else "node scripts/chat_public_browser_verify.mjs --url http://127.0.0.1:%d/chat --out var/chat-browser-verify/manual/%d.json" % (int(args.port), int(args.port))
    )
    return code or port_code, {
        "dryRun": True, "plan": plan, "freshness": freshness, "portOwner": port_owner,
        "browser": {"status": "NOT_RUN", "recommendedCommand": browser_cmd},
    }


def _spring_action(args, timeout):
    from agent_port_lease import PROTECTED_PORTS

    if args.action != "port-owner" and getattr(args, "port", None) in PROTECTED_PORTS:
        result = {"error": "protected_port", "port": args.port}
        if args.action == "freshness":
            result["freshnessPassed"] = False
        return 2, result
    if args.action == "port-owner":
        return _spring_port_owner(args.port, args.owner, args.lease_dir, timeout)
    if args.action == "diagnose":
        from build_error_mitigator import classify_spring_cycle_failure

        log = args.log_file.read_text(encoding="utf-8", errors="replace") if args.log_file else sys.stdin.read()
        return 0, classify_spring_cycle_failure(log, args.exit_code)
    if args.action == "freshness":
        return _spring_freshness([*args.forwarded, "--port", str(args.port)], timeout)
    return _spring_cycle(args, timeout)


def cmd_spring(rest, opts):
    timeout = opts["outer_timeout"] or PORTS_GUARD_S
    parser = _spring_parser()
    try:
        if rest[:1] == ["freshness"]:
            port_parser = argparse.ArgumentParser(prog="codex_triage_cli.py spring freshness", add_help=False)
            port_parser.add_argument("--port", type=_spring_port_number, default=SPRING_PORT)
            args, forwarded = port_parser.parse_known_args(rest[1:])
            if any(arg in ("-h", "--help") for arg in forwarded):
                child = _spring_child([str(SCRIPTS_DIR / "build_freshness_probe.py"), "--help"], timeout)
                _print_bounded(child.stdout, opts["max_lines"] or DEFAULT_MAX_LINES)
                return child.returncode
            args.action, args.forwarded, args.json = "freshness", forwarded, "--json" in forwarded
        else:
            args = parser.parse_args(rest)
    except SystemExit as exc:
        return int(exc.code or 0)
    try:
        code, report = _spring_action(args, timeout)
    except OSError:
        code, report = 2, {"error": "input_or_delegate_unavailable"}
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        _print_bounded("\n".join(f"{key}: {value}" for key, value in report.items()),
                       opts["max_lines"] or DEFAULT_MAX_LINES)
    return code


def _usage():
    print(__doc__.strip())


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    opts, rest = _head_opts(argv)
    if opts["help"]:
        _usage()
        return 0
    if not rest:
        _usage()
        return 2
    command, args = rest[0], rest[1:]
    if command in ("search", "slice"):
        return cmd_search_slice(command, args, opts)
    if command == "sieve":
        return cmd_sieve(args, opts)
    if command == "ports":
        return cmd_ports(args, opts)
    if command == "bat":
        return cmd_bat(args, opts)
    if command == "spring":
        return cmd_spring(args, opts)
    print("ERROR: unknown command: %s" % command, file=sys.stderr)
    _usage()
    return 2


if __name__ == "__main__":
    sys.exit(main())
