"""vibe_test_sieve.py — run one test/build command, keep stdout <= --max-lines.

Full child output (stdout+stderr merged) is archived to
var/vibe-runs/<ts>-<slug>.log as UTF-8; the console sees a one-line header,
the first compiler/assertion failure lines (numbered, log line refs), then a
short tail. The child exit code is preserved; timeout exits 124.

Error-line presets are auto-detected from the executable name or forced with
--preset: gradle (FAILURE:, > Task .. FAILED, error:, Exception), python
unittest/pytest (FAIL:, ERROR:, FAILED x, Traceback, *Error), node
(not ok N, AssertionError, FAIL x, *Error). generic = ordered union.

Usage:
    python -B scripts/vibe_test_sieve.py [--max-lines 40] [--timeout 180]
        [--preset auto|gradle|python|node|generic] [--quiet-pass]
        [--log-dir var/vibe-runs] [--slug NAME] -- <command...>
"""
import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        pass

TIMEOUT_EXIT = 124
SPAWN_EXIT = 2
MAX_LINE_WIDTH = 240
TAIL_LINES = 5

PRESETS = {
    "gradle": [
        ("failure", re.compile(r"FAILURE:")),
        ("task-failed", re.compile(r"^> Task .*\bFAILED\b")),
        ("what-went-wrong", re.compile(r"\* What went wrong:")),
        ("javac-error", re.compile(r"\berror:")),
        ("kotlin-error", re.compile(r"^e: ")),
        ("exception", re.compile(r"\b[\w.]*Exception\b")),
        ("error-class", re.compile(r"\b[\w.]*Error\b")),
        ("failed", re.compile(r"\bFAILED\b")),
    ],
    "python": [
        ("unittest-fail", re.compile(r"^(?:FAIL|ERROR): ")),
        ("py-error", re.compile(r"\berror:")),
        ("pytest-failed", re.compile(r"^FAILED \S")),
        ("pytest-e", re.compile(r"^E\s")),
        ("traceback", re.compile(r"Traceback \(most recent call last\)")),
        ("error-class", re.compile(r"\b[\w.]*Error\b")),
        ("exception", re.compile(r"\b[\w.]*Exception\b")),
        ("failed", re.compile(r"\bFAILED\b")),
    ],
    "node": [
        ("tap-not-ok", re.compile(r"^not ok \d+")),
        ("assertion", re.compile(r"AssertionError")),
        ("jest-fail", re.compile(r"^FAIL \S")),
        ("error-class", re.compile(r"\b[\w.]*Error\b")),
        ("throw", re.compile(r"^throw\b")),
        ("failed", re.compile(r"\bFAILED\b")),
    ],
}
PRESETS["generic"] = list({id(p): (n, p) for preset in PRESETS.values()
                           for n, p in preset}.values())


def detect_preset(argv):
    name = Path(argv[0]).name.lower()
    stem = name.split(".")[0]
    if "gradle" in name:
        return "gradle"
    if stem.startswith(("python", "pytest")) or stem == "py":
        return "python"
    if stem in ("node", "npm", "npx", "jest", "mocha", "vitest", "deno", "bun"):
        return "node"
    return "generic"


def match_lines(lines, preset):
    patterns = PRESETS[preset]
    matched = []
    for i, line in enumerate(lines):
        if any(p.search(line) for _, p in patterns):
            matched.append(i)
    return matched


def slugify(argv):
    clean = _redact_argv(argv)
    raw = Path(clean[0]).name + "-" + "-".join(a for a in clean[1:3])
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-.") or "run"
    return slug[:48]


def clip(line):
    line = line.rstrip("\r\n")
    if len(line) > MAX_LINE_WIDTH:
        line = line[:MAX_LINE_WIDTH - 3] + "..."
    return line


def tail_block(lines, n):
    start = len(lines) - n
    block = ["  --- last %d/%d ---" % (n, len(lines))]
    block += ["  %5d  %s" % (start + k + 1, clip(lines[start + k]))
              for k in range(n)]
    return block


def summarize(lines, matched, header, max_lines, quiet_pass, passed):
    out = [header]
    budget = max(0, max_lines - 1)
    if passed:
        if quiet_pass or not lines or budget < 2:
            return out
        n = min(TAIL_LINES, budget - 1, len(lines))
        return (out + tail_block(lines, n))[:max_lines]
    tail_reserve = (min(TAIL_LINES, len(lines)) + 1) if lines else 0
    # Guarantee detected error lines win slots before reserving tail lines.
    min_err = 1 if (matched and budget >= 1) else 0
    slots = max(min_err, budget - tail_reserve)
    if matched and budget >= 2 and len(matched) > slots:
        slots = max(1, slots - 1)
    body = ["  %5d  %s" % (i + 1, clip(lines[i])) for i in matched[:slots]]
    if len(matched) > slots and len(body) < budget:
        body.append("  ... (+%d more matched lines, see log)"
                    % (len(matched) - slots))
    out += body[:budget]
    tail_n = min(TAIL_LINES, len(lines), max_lines - len(out) - 1)
    if tail_n > 0:
        out += tail_block(lines, tail_n)
    return out[:max_lines]


_SECRET_FLAGS = {
    "--api-key", "--apikey", "--token", "--secret",
    "--password", "--auth-token", "--bearer",
}
_SECRET_KEY_RE = re.compile(
    r"^(?:api[-_]?key|apikey|token|secret|password|auth[-_]?token|bearer|"
    r".*_(?:key|token|secret|password))$",
    re.I,
)
_INLINE_SECRET_RE = re.compile(
    r"(Bearer\s+)\S+|(Authorization:\s+(?:Basic|Token|Bearer)\s+)\S+|"
    r"(https?://[^/\s:@]+:)[^@\s/]+(@)|"
    r"\b(?:sk|xai)-[A-Za-z0-9_-]{8,}|\bgh[posu]_[A-Za-z0-9]{8,}|"
    r"\bgithub_pat_[A-Za-z0-9_]{8,}|\bAIza[A-Za-z0-9_-]{8,}",
    re.I,
)


def _mask_inline(value):
    def _sub(match):
        if match.group(1):
            return match.group(1) + "[REDACTED]"
        if match.group(2):
            return match.group(2) + "[REDACTED]"
        if match.group(3):
            return match.group(3) + "[REDACTED]" + match.group(4)
        return "[REDACTED]"
    return _INLINE_SECRET_RE.sub(_sub, value)


def _redact_argv(argv):
    redacted, mask_next = [], False
    for raw in argv:
        arg = str(raw)
        if mask_next:
            redacted.append("[REDACTED]")
            mask_next = False
            continue
        if arg.lower() in _SECRET_FLAGS:
            redacted.append(arg)
            mask_next = True
            continue
        if "=" in arg:
            k, _v = arg.split("=", 1)
            if _SECRET_KEY_RE.match(k.lstrip("-")):
                redacted.append(k + "=[REDACTED]")
                continue
        redacted.append(_mask_inline(arg))
    return redacted


def write_log(log_dir, slug, argv, cwd, started, elapsed, exit_code,
              timed_out, preset, output):
    log_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    meta = ["# vibe_test_sieve log",
            "# cmd: " + json.dumps(_redact_argv(argv), ensure_ascii=False),
            "# cwd: " + cwd,
            "# started: " + started,
            "# exit: %d%s" % (exit_code,
                              " (timeout)" if timed_out else ""),
            "# elapsed: %.2fs" % elapsed,
            "# preset: " + preset,
            "--- output ---"]
    text = "\n".join(meta) + "\n" + output
    if output and not output.endswith("\n"):
        text += "\n"
    n = 1
    while True:
        suffix = "" if n == 1 else f"-{n}"
        path = log_dir / f"{ts}-{slug}{suffix}.log"
        try:
            with open(path, "x", encoding="utf-8", errors="replace") as fh:
                fh.write(text)
            return path
        except FileExistsError:
            n += 1


def parse_args(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--max-lines", type=int, default=40)
    ap.add_argument("--timeout", type=float, default=180)
    ap.add_argument("--preset", default="auto",
                    choices=("auto", "gradle", "python", "node", "generic"))
    ap.add_argument("--quiet-pass", action="store_true")
    ap.add_argument("--log-dir", default="var/vibe-runs")
    ap.add_argument("--slug", default=None)
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    args = ap.parse_args(argv)
    cmd = args.cmd[1:] if args.cmd[:1] == ["--"] else args.cmd
    if not cmd:
        ap.error("no command after --")
    return args, cmd


def main(argv=None):
    args, cmd = parse_args(argv)
    preset = detect_preset(cmd) if args.preset == "auto" else args.preset
    slug = args.slug or slugify(cmd)
    started = datetime.now().isoformat(timespec="seconds")
    t0 = time.monotonic()
    timed_out = False
    output = ""
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True,
                              encoding="utf-8", errors="replace",
                              timeout=args.timeout)
        exit_code = proc.returncode
        output = proc.stdout or ""
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = TIMEOUT_EXIT
        output = exc.output or exc.stdout or ""
        if isinstance(output, bytes):
            output = output.decode("utf-8", "replace")
    except OSError as exc:
        print("SIEVE exit=%d spawn-failed: %s" % (SPAWN_EXIT, exc))
        return SPAWN_EXIT
    elapsed = time.monotonic() - t0

    output = _mask_inline(output)
    log_path = write_log(Path(args.log_dir), slug, cmd, str(Path.cwd()),
                         started, elapsed, exit_code, timed_out, preset,
                         output)
    lines = output.splitlines()
    matched = match_lines(lines, preset)
    header = ("SIEVE exit=%d lines=%d matched=%d preset=%s elapsed=%.1fs "
              "log=%s%s" % (exit_code, len(lines), len(matched), preset,
                            elapsed, log_path,
                            " TIMEOUT" if timed_out else ""))
    for line in summarize(lines, matched, header, max(1, args.max_lines),
                          args.quiet_pass, exit_code == 0):
        print(line)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
