"""agy cli-*.log startup-error counters (awx.agy-log-health.v1).

Scans one Antigravity CLI log (default: newest cli-*.log >5KB under
%USERPROFILE%\\.gemini\\antigravity-cli\\log) and emits a JSON report of the
recurring failure signatures plus a one-line KST summary.

--transcripts mode (awx.agy-transcript-health.v1) scans the top N recent
~/.gemini/antigravity/brain/*/.system_generated/logs/transcript.jsonl files
and emits aggregate-only health: tool-call histogram, truncated_fields
counts, repeated read_file path hotspots, and redacted error labels. No raw
prose, args, thinking, or content is emitted.

Usage:
    python -B scripts\\agy_log_health.py [LOG] [--log PATH] [--out PATH] [--quiet]
    python -B scripts\\agy_log_health.py --transcripts [--brain-dir DIR]
        [--max-transcripts N] [--max-lines N] [--out PATH] [--quiet]
"""
import argparse
import datetime
import json
import os
import re
import sys

KST = datetime.timezone(datetime.timedelta(hours=9))
MIN_BYTES = 5120
MAX_NAMES = 100
MAX_NAME_LEN = 200
TRANSCRIPT_SCHEMA = "awx.agy-transcript-health.v1"
DEFAULT_BRAIN_DIR = os.path.join(os.path.expanduser("~"), ".gemini",
                                 "antigravity", "brain")
DEFAULT_MAX_TRANSCRIPTS = 20
MAX_TRANSCRIPT_LINES = 20000
MAX_TRANSCRIPT_META = 50
MAX_HOTSPOTS = 25
MAX_ERROR_LABELS = 25
MAX_PATH_LEN = 200
READ_TOOL_NAMES = {"read_file", "read"}
PATH_ARG_KEYS = ("Path", "path", "file_path", "filePath", "filename",
                 "target_file", "targetFile")
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

COUNTERS = {
    "rule_trigger_invalid": re.compile(r"Invalid rule trigger"),
    "git_watcher_fail": re.compile(r"Unable to start git event watcher"),
    "not_logged_in": re.compile(r"not logged into Antigravity", re.IGNORECASE),
    "geminidir_relative": re.compile(r'Failed to resolve GeminiDir "+\.gemini"+'),
    "hook_fail": re.compile(r"pre-invocation hook|PreInvocation.{0,200}fail", re.IGNORECASE),
}
SKILL_RE = re.compile(r"Failed to parse skill file (.+?SKILL\.md)[:\s]")
TRUNC_RE = re.compile(
    r"Rule file .*? truncated by (\d+) bytes \(original (\d+) bytes, limit (\d+) bytes\)")
HOOK_NAME_RE = re.compile(r'hook "?([A-Za-z0-9_.-]+)"?')


def kst_now():
    return datetime.datetime.now(datetime.timezone.utc).astimezone(KST).strftime("%Y-%m-%d %H:%M:%S KST")


def redact(line):
    line = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "<email>", line)
    line = re.sub(r"(?i)(api[-_]?key|token|secret|password|authorization|bearer)([ ]*[=:][ ]*)\S+",
                  r"\1\2<x>", line)
    line = re.sub(r"(ya29\.|sk-[A-Za-z0-9]|AIza|ghp_|xox[baprs]-)[A-Za-z0-9_.-]+", "<x>", line)
    line = re.sub(r"[A-Za-z0-9_-]{44,}", "<x>", line)
    return line


def newest_log(logdir, min_bytes=MIN_BYTES):
    best = None
    try:
        names = os.listdir(logdir)
    except OSError:
        return None
    for name in names:
        if not (name.startswith("cli-") and name.endswith(".log")):
            continue
        fp = os.path.join(logdir, name)
        try:
            st = os.stat(fp)
        except OSError:
            continue
        if st.st_size < min_bytes:
            continue
        key = (st.st_mtime, name)
        if best is None or key > best[0]:
            best = (key, fp)
    return best[1] if best else None


def scan_log(path):
    counts = {key: 0 for key in COUNTERS}
    samples = {}
    hook_names = set()
    skill_lines = 0
    skill_seen = set()
    trunc_lines = 0
    trunc_bytes = trunc_orig = trunc_limit = 0
    nlines = 0
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            nlines += 1
            for key, rx in COUNTERS.items():
                if rx.search(line):
                    counts[key] += 1
                    samples.setdefault(key, redact(line.strip())[:400])
                    if key == "hook_fail":
                        m = HOOK_NAME_RE.search(line)
                        if m:
                            hook_names.add(m.group(1)[:MAX_NAME_LEN])
            m = SKILL_RE.search(line)
            if m:
                skill_lines += 1
                samples.setdefault("skill_parse_fail", redact(line.strip())[:400])
                name = os.path.basename(os.path.dirname(m.group(1).replace("/", os.sep)))
                skill_seen.add(name[:MAX_NAME_LEN])
            m = TRUNC_RE.search(line)
            if m:
                trunc_lines += 1
                trunc_bytes = max(trunc_bytes, int(m.group(1)))
                trunc_orig = int(m.group(2))
                trunc_limit = int(m.group(3))
                samples.setdefault("agents_md_truncated", redact(line.strip())[:400])
    return {
        "schemaVersion": "awx.agy-log-health.v1",
        "log": os.path.basename(path),
        "logPath": os.path.abspath(path),
        "logBytes": os.path.getsize(path),
        "lines": nlines,
        "scannedAtKst": kst_now(),
        "rule_trigger_invalid": counts["rule_trigger_invalid"],
        "agents_md_truncated_bytes": trunc_bytes,
        "agents_md_truncated_lines": trunc_lines,
        "agents_md_original_bytes": trunc_orig,
        "agents_md_limit_bytes": trunc_limit,
        "skill_parse_fail": {"count": skill_lines,
                             "files": sorted(skill_seen)[:MAX_NAMES],
                             "fileCount": len(skill_seen)},
        "git_watcher_fail": counts["git_watcher_fail"],
        "not_logged_in": counts["not_logged_in"],
        "geminidir_relative": counts["geminidir_relative"],
        "hook_fail": counts["hook_fail"],
        "hook_fail_names": sorted(hook_names)[:MAX_NAMES],
        "hook_fail_name_count": len(hook_names),
        "samples": samples,
    }


def kst_ts(ts):
    return datetime.datetime.fromtimestamp(ts, KST).strftime("%Y-%m-%d %H:%M:%S")


def list_transcripts(brain_dir):
    """All transcript.jsonl paths under brain/*/.system_generated/logs,
    newest first by mtime."""
    found = []
    try:
        sessions = os.listdir(brain_dir)
    except OSError:
        return []
    for sess in sessions:
        fp = os.path.join(brain_dir, sess, ".system_generated", "logs",
                          "transcript.jsonl")
        try:
            st = os.stat(fp)
        except OSError:
            continue
        found.append((st.st_mtime, fp))
    found.sort(key=lambda kv: (kv[0], kv[1]), reverse=True)
    return [fp for _, fp in found]


def _norm_hotspot(path):
    """Stable bounded hotspot key: repo/home-relative when possible."""
    p = str(path).strip().strip("\"'").replace("\\", "/")
    p = re.sub(r"/{2,}", "/", p)
    for base, tag in ((REPO_ROOT.replace("\\", "/"), "<repo>"),
                      (os.path.expanduser("~").replace("\\", "/"), "~")):
        b = base.rstrip("/")
        if p.lower().startswith(b.lower() + "/"):
            return tag + "/" + p[len(b) + 1:]
    return redact(p)[:MAX_PATH_LEN]


def _read_path(args):
    if not isinstance(args, dict):
        return None
    for key in PATH_ARG_KEYS:
        v = args.get(key)
        if isinstance(v, str) and v.strip():
            return v
    return None


def _error_label(err):
    """Short redacted error label (<=80 chars); never raw prose/secrets."""
    if isinstance(err, dict):
        err = err.get("message") or err.get("label") or ""
    s = redact(" ".join(str(err).split()))
    return s[:80] if s else "(unlabeled)"


def _bump(counter, key, n=1):
    counter[key] = counter.get(key, 0) + n


def scan_transcripts(brain_dir, *, max_transcripts=DEFAULT_MAX_TRANSCRIPTS,
                     max_lines=MAX_TRANSCRIPT_LINES):
    """Aggregate awx.agy-transcript-health.v1 over the newest transcripts.

    Emits only counts/histograms: tool names, truncated_fields names, read
    path hotspots (normalized), error labels, status/type names. Line content,
    args prose, thinking, and secrets are never emitted."""
    all_paths = list_transcripts(brain_dir)
    paths = all_paths[:max(0, int(max_transcripts))]
    tools, trunc_fields, hotspots, hotspot_sessions = {}, {}, {}, {}
    errors, status_counts, type_counts = {}, {}, {}
    scanned, lines, bad, capped_files = [], 0, 0, 0
    for idx, fp in enumerate(paths):
        n = capped = 0
        try:
            st = os.stat(fp)
            size, mtime = st.st_size, st.st_mtime
        except OSError:
            continue
        with open(fp, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if n >= max_lines:
                    capped = 1
                    break
                n += 1
                lines += 1
                try:
                    obj = json.loads(line)
                except ValueError:
                    bad += 1
                    continue
                if not isinstance(obj, dict):
                    bad += 1
                    continue
                for key, table in (("type", type_counts), ("status", status_counts)):
                    v = obj.get(key)
                    if isinstance(v, str) and v:
                        _bump(table, v[:MAX_NAME_LEN])
                tf = obj.get("truncated_fields")
                if tf:
                    for f in (tf if isinstance(tf, list) else [tf]):
                        _bump(trunc_fields, str(f)[:MAX_NAME_LEN])
                if obj.get("error"):
                    _bump(errors, _error_label(obj.get("error")))
                for call in obj.get("tool_calls") or []:
                    if not isinstance(call, dict):
                        continue
                    name = str(call.get("name") or "")[:MAX_NAME_LEN]
                    if not name:
                        continue
                    _bump(tools, name)
                    if name.lower() in READ_TOOL_NAMES:
                        rp = _read_path(call.get("args"))
                        if rp:
                            hp = _norm_hotspot(rp)
                            _bump(hotspots, hp)
                            hotspot_sessions.setdefault(hp, set()).add(idx)
        capped_files += capped
        scanned.append({"session": os.path.basename(
                            os.path.dirname(os.path.dirname(
                                os.path.dirname(fp)))),
                        "lines": n, "bytes": size,
                        "mtimeKst": kst_ts(mtime),
                        "lineCapped": bool(capped)})
    hot = sorted(hotspots.items(), key=lambda kv: (-kv[1], kv[0]))
    err_sorted = sorted(errors.items(), key=lambda kv: (-kv[1], kv[0]))
    return {
        "schemaVersion": TRANSCRIPT_SCHEMA,
        "scannedAtKst": kst_now(),
        "brainDir": os.path.abspath(brain_dir),
        "maxTranscripts": int(max_transcripts),
        "transcriptsFound": len(all_paths),
        "transcriptCount": len(scanned),
        "transcripts": scanned[:MAX_TRANSCRIPT_META],
        "transcriptsOmitted": max(0, len(scanned) - MAX_TRANSCRIPT_META),
        "lines": lines,
        "badLines": bad,
        "lineCap": int(max_lines),
        "filesLineCapped": capped_files,
        "toolCalls": dict(sorted(tools.items(),
                                 key=lambda kv: (-kv[1], kv[0]))),
        "toolCallCount": sum(tools.values()),
        "truncatedFields": dict(sorted(trunc_fields.items(),
                                       key=lambda kv: (-kv[1], kv[0]))),
        "readHotspots": [{"path": p, "reads": c,
                          "sessions": len(hotspot_sessions.get(p, ())),
                          }
                         for p, c in hot[:MAX_HOTSPOTS]],
        "readHotspotCount": len(hotspots),
        "errors": dict(err_sorted[:MAX_ERROR_LABELS]),
        "errorLabelCount": len(errors),
        "errorLines": sum(errors.values()),
        "statusCounts": dict(sorted(status_counts.items())),
        "lineTypes": dict(sorted(type_counts.items())),
    }


def summary_line(report):
    sp = report["skill_parse_fail"]
    return ("[agy-health] {kst} log={log} rule_trigger_invalid={rti} "
            "agents_md_truncated_bytes={tb} skill_parse_fail={sc}(files={sf}) "
            "git_watcher_fail={gw} not_logged_in={nl} geminidir_relative={gd} "
            "hook_fail={hf}").format(
                kst=report["scannedAtKst"], log=report["log"],
                rti=report["rule_trigger_invalid"], tb=report["agents_md_truncated_bytes"],
                sc=sp["count"], sf=sp["fileCount"], gw=report["git_watcher_fail"],
                nl=report["not_logged_in"], gd=report["geminidir_relative"],
                hf=report["hook_fail"])


def transcript_summary_line(report):
    return ("[agy-transcript-health] {kst} files={f}/{found} lines={l} "
            "toolCalls={tc} readHotspots={rh} errors={e} "
            "truncatedFieldLines={tf}").format(
                kst=report["scannedAtKst"], f=report["transcriptCount"],
                found=report["transcriptsFound"], l=report["lines"],
                tc=report["toolCallCount"], rh=report["readHotspotCount"],
                e=report["errorLines"],
                tf=sum(report["truncatedFields"].values()))


def write_report(out, report):
    if not out:
        return
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log", nargs="?", default=None, help="cli-*.log path")
    parser.add_argument("--log", dest="log_opt", default=None)
    parser.add_argument("--logdir", default=os.path.join(
        os.path.expanduser("~"), ".gemini", "antigravity-cli", "log"))
    parser.add_argument("--transcripts", action="store_true",
                        help="scan brain transcript.jsonl files "
                             "(awx.agy-transcript-health.v1)")
    parser.add_argument("--brain-dir", default=DEFAULT_BRAIN_DIR,
                        help="antigravity brain dir for --transcripts")
    parser.add_argument("--max-transcripts", type=int,
                        default=DEFAULT_MAX_TRANSCRIPTS)
    parser.add_argument("--max-lines", type=int,
                        default=MAX_TRANSCRIPT_LINES,
                        help="per-transcript line cap for --transcripts")
    parser.add_argument("--out", default=None)
    parser.add_argument("--min-bytes", type=int, default=MIN_BYTES)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    if args.transcripts:
        report = scan_transcripts(args.brain_dir,
                                  max_transcripts=args.max_transcripts,
                                  max_lines=args.max_lines)
        if not report["transcripts"]:
            print("[agy-transcript-health] no transcript.jsonl under "
                  + args.brain_dir, file=sys.stderr)
            return 2
        out = args.out or os.path.join("var", "agy-health",
                                       "transcripts-latest.json")
        write_report(out, report)
        if not args.quiet:
            print(transcript_summary_line(report) + " out=" + out)
        return 0

    path = args.log or args.log_opt
    if not path:
        path = newest_log(args.logdir, args.min_bytes)
    if not path or not os.path.isfile(path):
        print("[agy-health] no cli-*.log found", file=sys.stderr)
        return 2

    report = scan_log(path)
    out = args.out or os.path.join("var", "agy-health", "latest.json")
    write_report(out, report)
    if not args.quiet:
        print(summary_line(report) + " out=" + out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
