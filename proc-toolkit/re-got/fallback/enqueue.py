"""Prepare bounded Devin fan-out briefs; this module never starts an agent."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[3]
MAX_CAP = 20
ERROR_CLASSES = {"crash", "zombie", "timeout", "permission", "schema"}
DEFAULT_QUEUE = PROJECT_ROOT / "data/agent-queue/devin.md"
DEFAULT_OUTBOX = Path(__file__).resolve().parent / "outbox"


class InvalidInput(ValueError):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's message can contain private argument values; do not echo it.
        raise InvalidInput("invalid_arguments")


def bounded_int(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("expected an integer") from None
    if not 1 <= number <= MAX_CAP:
        raise argparse.ArgumentTypeError("expected 1..20")
    return number


def parser():
    cli = Parser(description=__doc__)
    cli.add_argument("--verdict", required=True, type=Path)
    cli.add_argument("--graph", required=True, type=Path)
    cli.add_argument("--run", required=True)
    cli.add_argument("--fanout", type=bounded_int, default=1)
    cli.add_argument("--queue", type=Path, default=DEFAULT_QUEUE)
    cli.add_argument("--cap", type=bounded_int, default=MAX_CAP)
    cli.add_argument("--dry-run", action="store_true")
    cli.add_argument("--outbox", type=Path, default=DEFAULT_OUTBOX)
    cli.add_argument("--assume-no-slot", action="store_true")
    return cli


def checked_path(path):
    path = Path(path).absolute()
    for candidate in (path, path.resolve()):
        for part in candidate.parts:
            if any(not c.isprintable() for c in part):
                raise InvalidInput("invalid_path")
            lower = part.lower()
            if lower.startswith(".env") or lower in {".secrets", "auth.json"} or lower.endswith((".key", ".pem")):
                raise PermissionError("protected_path")
    return path


def load_object(path):
    path = checked_path(path)
    with path.open("r", encoding="utf-8-sig") as stream:
        text = stream.read(1024 * 1024 + 1)
    if len(text) > 1024 * 1024:
        raise InvalidInput("input_too_large")
    value = json.loads(text)
    if not isinstance(value, dict):
        raise InvalidInput("expected_object")
    return value


def safe_text(value, limit=1600):
    text = str(value)
    text = re.sub(r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----",
                  "[REDACTED]", text, flags=re.S)
    text = re.sub(r"(?i)\bBearer\s+[^\s,;]+", "Bearer [REDACTED]", text)
    text = re.sub(r"(?i)\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|owner[_-]?token|"
                  r"token|password|client[_-]?secret|secret|authorization|cookie)\b"
                  r"[\"']?\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)",
                  "[REDACTED]", text)
    text = re.sub(r"\b(?:sk-|ghp_|github_pat_)[A-Za-z0-9_-]{8,}", "[REDACTED]", text)
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())[:limit]


def count_live_devin_roots():
    """Return only a count; command lines are never returned or logged."""
    if os.name == "nt":
        script = (
            "$ErrorActionPreference='Stop';"
            "$all=@(Get-CimInstance Win32_Process -Filter \"Name = 'devin.exe'\");"
            "if (@($all | Where-Object {-not $_.CommandLine}).Count) {throw 'census_unavailable'};"
            "$ids=@($all | ForEach-Object {$_.ProcessId});"
            "$roots=@($all | Where-Object {"
            "$_.CommandLine -match '(?i)(?:^|\\s)--prompt-file(?:\\s|=)' -and "
            "$_.ParentProcessId -notin $ids});"
            "[Console]::Write($roots.Count)"
        )
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=8, check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if completed.returncode != 0:
            raise PermissionError("census_unavailable")
        count = completed.stdout.strip()
        if not count.isdecimal():
            raise OSError("invalid_census")
        return int(count)
    # Portable stdlib fallback; /proc readers do not signal or modify processes.
    proc = Path("/proc")
    if not proc.is_dir():
        raise OSError("census_unavailable")
    rows = []
    for entry in proc.iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            executable = (entry / "comm").read_text().strip().lower()
            if executable not in {"devin", "devin.exe"}:
                continue
            argv = (entry / "cmdline").read_bytes().split(b"\0")
            status = (entry / "status").read_text()
            parent = int(re.search(r"^PPid:\s*(\d+)", status, re.M).group(1))
            rows.append((int(entry.name), parent,
                         any(a == b"--prompt-file" or a.startswith(b"--prompt-file=") for a in argv)))
        except (FileNotFoundError, ProcessLookupError):
            continue  # Process ended during the read; no retry.
    pids = {pid for pid, _, _ in rows}
    return sum(1 for _, parent, has_prompt in rows if has_prompt and parent not in pids)


def collect_context(graph, verdict, graph_path):
    if verdict.get("verdict") not in ("PASS", "RETRY", "PROMOTE", "ABANDON"):
        raise InvalidInput("invalid_verdict")
    primary = verdict.get("primary_class")
    if primary is not None and (not isinstance(primary, str) or primary not in ERROR_CLASSES):
        raise InvalidInput("invalid_primary_class")
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        raise InvalidInput("invalid_nodes")
    suspects, seen, evidence = [], set(), []
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            raise InvalidInput("invalid_node")
        node_id = safe_text(node.get("id", f"node:{index}"))
        raw = node.get("suspects", [])
        if not isinstance(raw, list):
            raise InvalidInput("invalid_suspects")
        for suspect in raw:
            if not isinstance(suspect, dict):
                raise InvalidInput("invalid_suspect")
            row = {}
            for key in ("pid", "port"):
                value = suspect.get(key)
                if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
                    raise InvalidInput("invalid_suspect_number")
                row[key] = value
            row["name"] = safe_text(suspect["name"]) if suspect.get("name") is not None else None
            score = suspect.get("score", 0)
            if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 1:
                raise InvalidInput("invalid_score")
            row.update(score=score, reason=safe_text(suspect.get("reason", "")))
            identity = (row["pid"], row["port"], row["name"])
            if identity not in seen:
                suspects.append(row)
                seen.add(identity)
        node_evidence = node.get("evidence", [])
        if not isinstance(node_evidence, list):
            raise InvalidInput("invalid_evidence")
        if node.get("kind") == "probe":
            evidence.append(f"{node_id}: class={safe_text(node.get('error_class'))}; "
                            f"suspects={len(raw)}; pointer={safe_text(graph_path)}#/nodes/{index}")
        evidence.extend(safe_text(item) for item in node_evidence if isinstance(item, str))
    if not suspects:
        for node in nodes:
            if node.get("kind") == "suspect":
                suspect_id = safe_text(node.get("id", "unidentified"))
                score = node.get("score", 0)
                if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 1:
                    raise InvalidInput("invalid_score")
                if suspect_id not in seen:
                    suspects.append({"id": suspect_id, "score": score})
                    seen.add(suspect_id)
    pointers = ["proc-toolkit/re-got/_contract/CONTRACT.md", "proc-toolkit/scores/SCOREBOARD.md"]
    hits = graph.get("rag_hits", [])
    if not isinstance(hits, list):
        raise InvalidInput("invalid_rag_hits")
    for hit in hits:
        if isinstance(hit, dict) and isinstance(hit.get("path"), str):
            try:
                checked_path(hit["path"])
            except PermissionError:
                continue
            line = hit.get("line")
            pointers.append(safe_text(hit["path"]) + (f":{line}" if isinstance(line, int) and line > 0 else ""))
    return suspects, list(dict.fromkeys(evidence)), list(dict.fromkeys(pointers))


def render_brief(run_id, part, suspects, evidence, pointers, verdict, result_dir):
    goal = f"Analyze re-got run {run_id}, partition {part}; class={safe_text(verdict.get('primary_class'))}."
    return (
        f"# PASTE_DEVIN re-got {run_id} / {part}\n"
        "@skill devin-cli-headless-spec\n"
        "[ANTI-STOP] Finish this bounded analysis without questions; write result.json and exit.\n"
        "[AWX][api-spend] Subscription-only Devin swe-2-max; no paid API or live model calls.\n\n"
        f"## Goal\n{goal}\n\n"
        "## Scope and safety\nRead-only analysis of the supplied suspects and pointers. No source edits.\n"
        "Never read .env/.env.shared/.secrets/auth.json; never print credentials or raw private prompts.\n"
        "Never kill, suspend, re-prioritize, or restart processes. No pip install or Git writes.\n"
        "401/403/429/access denied: classify permission, do not retry.\n"
        "Write only result.json and result.md under the output directory below.\n\n"
        f"## Suspects\n{json.dumps(suspects, ensure_ascii=True, indent=2)}\n\n"
        "## Probe evidence\n" + "\n".join(f"- {item}" for item in evidence or ["No probe evidence supplied; report evidence_needed."]) + "\n\n"
        "## RAG pointers\n" + "\n".join(f"- {item}" for item in pointers) + "\n\n"
        "## Headless contract\nInput: the adjacent .spec.json (id, runner, brief_path, workdir, timeout_s, dry_run, out_dir, cap).\n"
        f"Output directory: {result_dir}\n"
        "Spec in -> result.json + exit; no interactive chat. Write result.md (<=30 lines).\n"
        "result.json keys: id, runner, status, exit_code, model, effort, cmd, elapsed_ms, error_class, last_message_path.\n"
        "runner=devin; model=swe-2-max; status=ok|fail|timeout|dry_run|cap_full|blocked.\n"
        "error_class=null|crash|zombie|timeout|permission|schema; cmd must contain no secrets.\n"
        "Exit: 0 ok/dry_run; 2 failed/blocked/cap_full; 3 timeout; 1 internal error.\n"
        "Never launch another agent. Honor dry_run and timeout_s from the spec; missing proof is NOT_RUN.\n\n"
        "## Acceptance\n- Account for every assigned suspect using supplied probe evidence and RAG pointers.\n"
        "- Return one falsifiable cause hypothesis and the smallest read-only verification action.\n"
        "- Write valid result.json and result.md, then exit with the documented code.\n"
        "- Record blockers as blocked/evidence_needed; never invent successful verification.\n"
        "verify: SOL 6.1 CLI\n"
    )


def lint_brief(text):
    """Contract checks used when the external brief_lint.py is unavailable."""
    required = ("[ANTI-STOP]", "@skill devin-cli-headless-spec", "[AWX][api-spend]",
                "## Goal", "## Suspects", "## Probe evidence", "## RAG pointers",
                "## Headless contract", "## Acceptance", "result.json", "exit",
                "verify: SOL 6.1 CLI", "401/403/429", "no paid API")
    return [f"missing:{marker}" for marker in required if marker not in text]


def reserve_pair(outbox, stem):
    """Exclusive creation prevents collisions without replacing another writer's file."""
    suffix = 1
    while True:
        name = stem if suffix == 1 else f"{stem}-{suffix}"
        brief = outbox / f"{name}.txt"
        spec = outbox / f"{name}.spec.json"
        try:
            with brief.open("x", encoding="utf-8"):
                pass
        except FileExistsError:
            suffix += 1
            continue
        try:
            with spec.open("x", encoding="utf-8"):
                pass
        except FileExistsError:
            brief.unlink()  # Only the empty file this call exclusively created.
            suffix += 1
            continue
        except BaseException:
            brief.unlink()
            raise
        return brief, spec


def append_queue(queue, paths):
    queue.parent.mkdir(parents=True, exist_ok=True)
    with queue.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        separator = b""
        if stream.tell():
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b"\n":
                separator = b"\n"
        lines = "".join(f"- 상태: QUEUED #50 | brief: {path} | verify: SOL 6.1 CLI\n" for path in paths)
        stream.write(separator + lines.encode("utf-8"))
        stream.flush()


def main(argv=None):
    result = {"run_id": None, "status": "blocked", "briefs": [], "specs": [],
              "queued": 0, "live": None, "cap": MAX_CAP, "available": None,
              "error_class": None, "reason": ""}
    code = 2
    try:
        args = parser().parse_args(argv)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", args.run):
            raise InvalidInput("invalid_run_id")
        result.update(run_id=args.run, cap=args.cap)
        verdict, graph = load_object(args.verdict), load_object(args.graph)
        suspects, evidence, pointers = collect_context(graph, verdict, args.graph)
        outbox, queue = checked_path(args.outbox), checked_path(args.queue)
        # Even --assume-no-slot must respect the current live-agent ceiling.
        live = count_live_devin_roots()
        if not isinstance(live, int) or isinstance(live, bool) or live < 0:
            raise OSError("invalid_census")
        available = max(0, args.cap - live)
        result.update(live=live, available=available)
        if not available:
            result.update(status="cap_full", reason="no_capacity")
        elif not args.assume_no_slot:
            result.update(status="slot_available", reason="fallback_not_needed")
            code = 0
        else:
            count = min(args.fanout, available, max(1, len(suspects)))
            partitions = [suspects[index::count] for index in range(count)]
            outbox.mkdir(parents=True, exist_ok=True)
            for index, assigned in enumerate(partitions, 1):
                stem = f"PASTE_DEVIN_re-got-{args.run}-{index}_{datetime.now():%Y%m%d}"
                brief, spec_path = reserve_pair(outbox, stem)
                # Keep created paths visible if a later write/queue operation fails.
                result["briefs"].append(str(brief))
                result["specs"].append(str(spec_path))
                result_dir = outbox / "results" / brief.stem
                text = render_brief(args.run, index, assigned, evidence, pointers, verdict, result_dir)
                if lint_brief(text):
                    raise RuntimeError("generated_brief_invalid")
                spec = {"id": brief.stem, "runner": "devin", "brief_path": str(brief),
                        "workdir": str(PROJECT_ROOT), "timeout_s": 300,
                        "dry_run": args.dry_run, "out_dir": str(result_dir), "cap": args.cap}
                brief.write_text(text, encoding="utf-8")
                spec_path.write_text(json.dumps(spec, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
            if not args.dry_run:
                append_queue(queue, result["briefs"])
                result["queued"] = count
            result.update(status="dry_run" if args.dry_run else "queued", reason="fallback_prepared")
            code = 0
    except (InvalidInput, json.JSONDecodeError, UnicodeError):
        result.update(error_class="schema", reason="invalid_input")
    except PermissionError:
        result.update(error_class="permission", reason="access_denied")
    except subprocess.TimeoutExpired:
        result.update(error_class="timeout", reason="census_timeout")
    except OSError:
        result.update(error_class="crash", reason="io_unavailable")
    except Exception:
        result.update(error_class="crash", reason="internal_error")
        code = 1
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
