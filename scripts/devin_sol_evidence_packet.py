#!/usr/bin/env python
"""Build a compact (<3KB) verified handoff packet from a Devin run dir.

Reads result.json/result.md from a devin-sub or dispatch run directory and
emits <run>.packet.json + <run>.packet.md containing: changedFiles with
sha256 and line-bounded excerpts, command exit receipts, and anchor
verification so Sol-1/Sol-2 can skip redundant file reads and rg checks.

Usage:
  python -B scripts/devin_sol_evidence_packet.py --run-dir <dir> [--out <dir>]
      [--repo-root <root>] [--cap 3072] [--excerpt-radius 2]
Stdlib only; UTF-8 safe under python -B on cp949 consoles.
"""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

try:
    import devin_atif_telemetry as atif
except ImportError:
    atif = None

PACKET_VERSION = "awx.sol-packet.v1"
DEFAULT_CAP = 3072
MAX_LINE = 120
MAX_SUMMARY = 240
MAX_RECEIPTS = 8
MAX_LINE_DIGITS = 12
ATIF_EXPORT_MAX_BYTES = 8 * 1024 * 1024

SECRET_RE = re.compile(
    r"""(?:
        \b(?:api[_-]?key|secret|passwd|password|token|access[_-]?token|refresh[_-]?token)
        ["']?[ \t]*[:=][ \t]*(?:"(?:\\.|[^"\\\r\n])*"?|'(?:\\.|[^'\\\r\n])*'?|[^\s"']+)
        |\b(?:bearer|basic)[ \t]+[A-Za-z0-9._~+/\-=]+
        |\b(?:sk-|rt_|gh[pousr]_|github_pat_|glpat-|xox[baprs]-)[A-Za-z0-9_-]+
        |\b(?-i:AIza[0-9A-Za-z_-]{20,}|AKIA[0-9A-Z]{16}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})
        |-----BEGIN [A-Z ]*PRIVATE KEY[^\r\n]*(?:[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----)?
    )""",
    re.I | re.X,
)
SECRET_LINE_RE = re.compile(
    r"api[_-]?key|secret|passwd|password|-----BEGIN [A-Z ]*PRIVATE KEY",
    re.I,
)
LINE_REF_RE = re.compile(r"(?P<path>[\w.\-/\\]+\.\w{1,8}):(?P<line>[\d\u00b2\u00b3\u00b9]+)")
EXIT_RE = re.compile(r"(?:->\s*)?exit(?:\s+code)?\s+(-?\d+)", re.I)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_lines(path):
    return Path(path).read_text(encoding="utf-8", errors="replace").splitlines()


def safe_text(text, maxlen=None):
    return SECRET_RE.sub("[REDACTED]", str(text))[:maxlen]


def safe_line(text, maxlen=MAX_LINE):
    if SECRET_LINE_RE.search(text) or SECRET_RE.search(text):
        return "[redacted-line]"
    text = text.replace("\t", "    ").rstrip()
    return text if len(text) <= maxlen else text[: maxlen - 1] + "~"


def load_result(run_dir):
    rj = Path(run_dir) / "result.json"
    if not rj.is_file():
        return None
    try:
        return json.loads(rj.read_text(encoding="utf-8", errors="replace"))
    except (ValueError, OSError):
        return None


def resolve_file(name, repo_root, run_dir):
    p = Path(name)
    if p.is_file():
        return p
    for base in (Path(repo_root), Path(run_dir)):
        cand = base / name
        if cand.is_file():
            return cand
    return None


def rel_name(path, repo_root):
    try:
        return str(Path(path).resolve().relative_to(Path(repo_root).resolve())).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def find_anchor_line(lines, anchor_text, declared_line):
    if declared_line and 1 <= declared_line <= len(lines):
        if not anchor_text or anchor_text in lines[declared_line - 1]:
            return declared_line
    if anchor_text:
        for i, line in enumerate(lines, 1):
            if anchor_text in line:
                return i
    return None


def evidence_line_raw(result, fname):
    name = fname.replace("\\", "/").split("/")[-1].lower()
    for ev in result.get("evidence") or []:
        if not isinstance(ev, str):
            continue
        for m in LINE_REF_RE.finditer(ev):
            if m.group("path").replace("\\", "/").lower().endswith(name):
                return m.group("line")
    return None


def evidence_line_ref(result, fname):
    return _parse_positive_line_no(evidence_line_raw(result, fname))


def make_excerpt(lines, center, radius):
    start = max(1, center - radius)
    end = min(len(lines), center + radius)
    return {
        "start": start,
        "end": end,
        "lines": [
            {"n": n, "t": safe_line(lines[n - 1])} for n in range(start, end + 1)
        ],
    }


def _parse_positive_line_no(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if 1 <= value <= 10**MAX_LINE_DIGITS else None
    if isinstance(value, str):
        s = value.strip()
        if 1 <= len(s) <= MAX_LINE_DIGITS and s.isascii() and s.isdigit():
            n = int(s)
            return n if n >= 1 else None
    return None


def file_entry(fname, repo_root, run_dir, result, radius):
    entry = {"path": safe_text(fname.replace("\\", "/"))}
    p = resolve_file(fname, repo_root, run_dir)
    if p is None:
        entry["missing"] = True
        return entry
    entry["sha256"] = sha256_file(p)
    entry["bytes"] = p.stat().st_size
    try:
        lines = read_lines(p)
    except OSError:
        entry["missing"] = True
        return entry
    entry["lineCount"] = len(lines)
    anchor_text = result.get("anchor") or ""
    raw_declared = result.get("line") if result.get("line") is not None else evidence_line_raw(result, fname)
    declared_int = _parse_positive_line_no(raw_declared)
    raw_declared_invalid = (raw_declared is not None and raw_declared != "" and declared_int is None)
    found_center = (
        None
        if raw_declared_invalid
        else find_anchor_line(lines, anchor_text, declared_int)
    )
    center = min(len(lines), declared_int or 1) if found_center is None else found_center
    entry["excerpt"] = make_excerpt(lines, center, radius)
    entry["anchorVerified"] = bool(
        anchor_text and declared_int is not None and found_center is not None and found_center == declared_int
    )
    return entry


def extract_receipts(result):
    receipts = []
    for i, acc in enumerate(result.get("acceptance") or []):
        if not isinstance(acc, dict):
            continue
        receipts.append(
            {
                "kind": "acceptance",
                "i": i,
                "check": safe_text(acc.get("check", ""), 160),
                "result": safe_text(acc.get("result", "UNKNOWN")),
                "evidence": safe_text(acc.get("evidence", ""), 160),
            }
        )
    for ev in result.get("evidence") or []:
        if isinstance(ev, str) and EXIT_RE.search(ev):
            receipts.append({"kind": "cmd", "text": safe_text(ev, 160)})
    return receipts[:MAX_RECEIPTS]


def verify_packet(packet, result):
    files = packet["changedFiles"]
    missing = [f["path"] for f in files if f.get("missing")]
    declared_sha = (result.get("sha256") or "").lower()
    postimages = result.get("postimages") if isinstance(result.get("postimages"), dict) else (
        result.get("fileSha256") if isinstance(result.get("fileSha256"), dict) else None
    )
    sha_match = None
    if postimages:
        norm_post = {str(k).replace("\\", "/").strip("/"): str(v or "").lower() for k, v in postimages.items()}
        if files and all(f["path"] in norm_post for f in files) and len(norm_post) == len(files):
            sha_match = all(not f.get("missing") and f.get("sha256") == norm_post[f["path"]] for f in files)
        else:
            sha_match = False
    elif declared_sha and files:
        # Require ALL changed files to match declared_sha (prevents 1-of-2 partial hash match returning True)
        sha_match = all(not f.get("missing") and f.get("sha256") == declared_sha for f in files)
    if result.get("declaredSha256Match") is False:
        sha_match = False
    anchors = [f for f in files if "anchorVerified" in f]
    anchors_ok = all(f["anchorVerified"] for f in anchors) if anchors else None
    anchor_claim_present = bool(
        result.get("anchor")
        or result.get("line") is not None
        or "anchor" in result
        or "line" in result
        or any(evidence_line_raw(result, f["path"]) is not None for f in files if not f.get("missing"))
    )
    explicit_anchor_failed = bool(anchor_claim_present and anchors_ok is False)
    blocked = result.get("accepted") is False or sha_match is False
    verification_status = "blocked" if blocked else "unverified"
    if not blocked and result.get("accepted") is True and sha_match is True and not missing and not explicit_anchor_failed:
        verification_status = "verified"
    return {
        "filesOk": not missing,
        "missingFiles": missing,
        "declaredSha256Match": sha_match,
        "acceptanceBlocked": blocked,
        "verificationStatus": verification_status,
        "anchorsChecked": len(anchors),
        "anchorsOk": anchors_ok,
    }


def _num(value):
    if isinstance(value, bool):
        return None
    return value if isinstance(value, (int, float)) else None


def atif_summary(run_dir):
    """Compact count-only ATIF summary for a run's conversation.export.

    Returns a small fixed dict of explicit numeric metrics and status flags,
    or None when the export is missing, empty, oversized, or malformed.
    Session ids, paths, tool names/args, and message/reasoning text are never
    copied into the packet.
    """
    if atif is None:
        return None
    exp = Path(run_dir) / "conversation.export"
    if not exp.is_file():
        return None
    try:
        size = exp.stat().st_size
    except OSError:
        return None
    if size <= 0 or size > ATIF_EXPORT_MAX_BYTES:
        return None
    try:
        parsed = atif.parse_atif_file(exp)
    except Exception:
        return None
    if not isinstance(parsed, dict) or not parsed.get("ok"):
        return None
    metrics = parsed.get("metrics")
    metrics = metrics if isinstance(metrics, dict) else {}
    dist = parsed.get("tool_distribution")
    dist = dist if isinstance(dist, dict) else {}
    tool_calls = sum(
        v for v in dist.values() if isinstance(v, int) and not isinstance(v, bool)
    )
    summary = {
        "steps": _num(parsed.get("total_steps")) or 0,
        "agentSteps": _num(parsed.get("agent_steps_count")) or 0,
        "toolCalls": tool_calls,
        "promptTokens": _num(metrics.get("prompt_tokens")) or 0,
        "completionTokens": _num(metrics.get("completion_tokens")) or 0,
        "cachedTokens": _num(metrics.get("cached_tokens")) or 0,
        "cacheHitPct": _num(metrics.get("cache_hit_pct")) or 0,
        "idleSec": _num(parsed.get("idle_seconds")) or 0,
        "toolRepeatStreak": _num(parsed.get("max_tool_repeat_streak")) or 0,
        "errorStreak": _num(parsed.get("identical_error_streak")) or 0,
        "scopeDrift": _num(parsed.get("scope_drift_count")) or 0,
        "unreadTokenBurn": _num(parsed.get("unread_token_burn")) or 0,
        "dupReads": _num(parsed.get("duplicate_reads")) or 0,
        "hotLoop": bool(parsed.get("hot_loop_detected")),
        "stalled": bool(parsed.get("live_stalled")),
        "terminal": bool(parsed.get("terminal")),
    }
    schema = parsed.get("schema_version")
    if isinstance(schema, str) and re.fullmatch(r"ATIF-v[0-9]{1,3}\.[0-9]{1,3}(?:\.[0-9]{1,3})?", schema):
        summary["schema"] = schema
    return summary


def changed_file_names(result):
    names = []
    for f in result.get("changedFiles") or []:
        if isinstance(f, str):
            names.append(f)
        elif isinstance(f, dict) and f.get("path"):
            names.append(str(f["path"]))
    if not names and result.get("source"):
        names.append(str(result["source"]))
    return names


def build_packet(run_dir, repo_root, radius=2, cap=DEFAULT_CAP, *, telemetry_dir=None, run_id=None,
                 include_atif=True):
    run_dir = Path(run_dir)
    result = load_result(run_dir)
    run_id = safe_text(run_id or run_dir.name)
    packet = {
        "packetVersion": PACKET_VERSION,
        "runId": run_id,
        "status": "UNKNOWN",
        "summary": "",
        "changedFiles": [],
        "receipts": [],
        "verification": {
            "filesOk": False, "note": "result.json missing or invalid",
            "verificationStatus": "unverified", "acceptanceBlocked": False,
        },
    }
    if result is not None:
        packet["status"] = safe_text(result.get("status", "UNKNOWN"))
        packet["summary"] = safe_text(result.get("summary", ""), MAX_SUMMARY)
        names = changed_file_names(result)
        packet["changedFiles"] = [
            file_entry(n, repo_root, run_dir, result, radius) for n in names[:12]
        ]
        packet["receipts"] = extract_receipts(result)
        if include_atif:
            tel = atif_summary(telemetry_dir or run_dir)
            if tel:
                packet["atif"] = tel
        packet["verification"] = verify_packet(packet, result)
    fingerprint_inputs = {"packet": packet, "result": result, "radius": radius, "cap": cap}
    packet["fingerprintSha256"] = hashlib.sha256(_packet_json(fingerprint_inputs)).hexdigest()
    shrink_to_cap(packet, cap)
    return packet


def _packet_json(packet):
    return json.dumps(packet, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def packet_bytes(packet):
    return len(_packet_json(packet))


def shrink_to_cap(packet, cap):
    if packet_bytes(packet) <= cap:
        return
    for f in packet["changedFiles"]:
        ex = f.get("excerpt")
        if ex and len(ex["lines"]) > 1:
            ex["lines"] = ex["lines"][:1]
            ex["end"] = ex["start"]
    if packet_bytes(packet) <= cap:
        return
    packet["changedFiles"] = [
        {k: v for k, v in f.items() if k != "excerpt"} for f in packet["changedFiles"]
    ]
    for r in packet["receipts"]:
        if r.get("evidence"):
            r["evidence"] = r["evidence"][:80]
        if r.get("text"):
            r["text"] = r["text"][:80]
    if packet_bytes(packet) <= cap:
        return
    packet.pop("atif", None)
    packet["receipts"] = packet["receipts"][:3]
    packet["summary"] = packet["summary"][:120]
    if packet_bytes(packet) <= cap:
        return
    packet["truncated"] = True
    packet["summary"] = ""
    packet["receipts"] = []
    if packet_bytes(packet) > cap:
        verification = packet["verification"]
        packet["verification"] = {
            "filesOk": False, "note": "evidence omitted by byte cap",
            "verificationStatus": "blocked" if verification["acceptanceBlocked"] else "unverified",
            "acceptanceBlocked": verification["acceptanceBlocked"],
        }
        while packet["changedFiles"] and packet_bytes(packet) > cap:
            packet["changedFiles"].pop()
    if packet_bytes(packet) > cap:
        raise ValueError("cap too small for the packet envelope")


def render_md(packet):
    out = [
        "# sol-packet {}".format(packet["runId"]),
        "- status: {}".format(packet["status"]),
        "- summary: {}".format(packet["summary"][:160]),
    ]
    v = packet.get("verification") or {}
    out.append(
        "- verify: filesOk={} anchorsOk={} shaMatch={} verificationStatus={} acceptanceBlocked={}".format(
            v.get("filesOk"), v.get("anchorsOk"), v.get("declaredSha256Match"),
            v.get("verificationStatus"), v.get("acceptanceBlocked"),
        )
    )
    tel = packet.get("atif")
    if tel:
        out.append(
            "- atif: steps={} agentSteps={} tools={} cache={}% hotLoop={} "
            "stalled={} terminal={} burn={}".format(
                tel.get("steps"), tel.get("agentSteps"), tel.get("toolCalls"),
                tel.get("cacheHitPct"), tel.get("hotLoop"), tel.get("stalled"),
                tel.get("terminal"), tel.get("unreadTokenBurn"),
            )
        )
    for f in packet["changedFiles"]:
        line = "- file: {}".format(f["path"])
        if f.get("missing"):
            line += " MISSING"
        else:
            line += " sha256={}.. L{}".format(f["sha256"][:12], f.get("lineCount"))
            ex = f.get("excerpt")
            if ex:
                out.append(line)
                for ln in ex["lines"]:
                    out.append("    {}| {}".format(ln["n"], ln["t"]))
                continue
        out.append(line)
    for r in packet["receipts"][:4]:
        if r["kind"] == "acceptance":
            out.append("- receipt[{}]: {} -> {}".format(r["i"], r["result"], r["check"][:100]))
        else:
            out.append("- cmd: {}".format(r["text"][:110]))
    return "\n".join(out) + "\n"


def emit(packet, out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    base = out_dir / "{}.packet".format(packet["runId"])
    for path, data in ((base.with_suffix(".packet.json"), _packet_json(packet)),
                       (base.with_suffix(".packet.md"), render_md(packet).encode("utf-8"))):
        if not path.is_file() or path.read_bytes() != data:
            path.write_bytes(data)
    return base


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build compact Sol evidence packet.")
    ap.add_argument("--run-dir", action="append", required=True)
    ap.add_argument("--out", default=None, help="output dir (default: run dir)")
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--cap", type=int, default=DEFAULT_CAP)
    ap.add_argument("--excerpt-radius", type=int, default=2)
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    rc = 0
    for rd in args.run_dir:
        try:
            packet = build_packet(rd, args.repo_root, args.excerpt_radius, args.cap)
        except ValueError as exc:
            ap.error(str(exc))
        out_dir = args.out or rd
        emit(packet, out_dir)
        v = packet.get("verification") or {}
        print(
            "packet {} {}B files={} filesOk={} anchorsOk={} verificationStatus={} acceptanceBlocked={} overCap={}".format(
                packet["runId"],
                packet_bytes(packet),
                len(packet["changedFiles"]),
                v.get("filesOk"),
                v.get("anchorsOk"),
                v.get("verificationStatus"),
                v.get("acceptanceBlocked"),
                packet.get("overCap", False),
            )
        )
    return rc


if __name__ == "__main__":
    sys.exit(main())
