#!/usr/bin/env python3
"""runtime_launcher_classify — who owns the main chat port? (read-only).

Classifies the process listening on the main port (default 18180) so an agent
can tell the normal Start-RAG/gradlew runtime apart from a foreign in-flight
start BEFORE restarting. Read-only process/port inspection; never kills,
never restarts. stdlib only (process data via one powershell CIM query).

Verdicts / exit codes:
  MAIN_LAUNCHER    exit 0 — holder chain is gradlew/bootRun -> java (normal ops)
  NONE             exit 0 — nothing listens on the port
  SECOND_INSTANCE  exit 3 — holder is a --awx.runtime.role=verify lane
  FOREIGN_RESTART  exit 3 — a launcher/bootRun outside the holder chain is live
  UNKNOWN          exit 2 — port held but the chain matches no known pattern

Usage:
  python -B scripts/runtime_launcher_classify.py [--port 18180] [--json]
      [--recent-seconds 120] [--procs-json <snapshot.json>]

A normal launcher is NOT a restart conflict — do not HOLD on MAIN_LAUNCHER.
"""
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import urllib.parse  # noqa: F401  (kept for parity with sibling tools; no net use)
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SELF_MARK = "AWXLC-SELF"          # embedded in our own powershell cmdline -> excluded
_URL_USERINFO_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)([^/\s@\"']+)(@)")
_HEADER_FLAG_AUTH_RE = re.compile(
    r"(?i)((?:-H|--header)(?:=|\s+))([\"']?)"
    r"((?:authorization|proxy-authorization|x-api-key|cookie)\s*:\s*"
    r"(?:(?:bearer|basic|token|digest)\s+)?)([^\"'\r\n]+)(\2)"
)
_BARE_AUTH_SCHEME_RE = re.compile(
    r"(?i)(\b(?:authorization|proxy-authorization)\s*:\s*(?:bearer|basic|token|digest)\s+"
    r"|\bBearer\s+)(?:\"[^\"]*\"|'[^']*'|[^\s\"']+)"
)
_BARE_AUTH_HEADER_RE = re.compile(
    r"(?i)(\b(?:x-api-key|cookie)\s*:\s*)(?:\"[^\"]*\"|'[^']*'|[^\s\"']+)"
)
_CLI_SECRET_FLAG_RE = re.compile(
    r"(?i)(?<!\S)(--(?:token|access[-_]token|refresh[-_]token|id[-_]token|auth[-_]token|"
    r"api[-_]key|apikey|secret|client[-_]secret|app[-_]secret|password|passwd|passphrase|"
    r"credential|credentials|private[-_]key|bearer|oauth2[-_]bearer)|-[uU]|--user|--proxy-user)"
    r"(?P<sep>=|\s+)(?!--)(?:\"[^\"]*\"|'[^']*'|[^\s\"']+)"
)
_KV_SECRET_ASSIGN_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])"
    r"(?!(?:--|-D)?(?:public[-_]?key|token[-_](?:budget|limit|cap|count|max|min|path|file|dir|url|endpoint|type))\b)"
    r"((?:-D|--)?(?:[A-Za-z0-9_]+(?:[._-]))*"
    r"(?:password|passwd|passphrase|secret|credential|api[-_]?key|apikey|private[-_]?key|"
    r"client[-_]?secret|access[-_]?token|refresh[-_]?token|auth[-_]?token|id[-_]?token)[A-Za-z0-9_]*|"
    r"(?:-D|--)?token)"
    r"(\s*(?:=|:)\s*)(?:Bearer\s+)?(?:\"[^\"]*\"|'[^']*'|[^\s\"']+)"
)
_JVM_SECRET_PROP_RE = re.compile(
    r"(?i)(?<!\S)(-D(?!(?:public[-_]?key|token[-_](?:budget|limit|cap|count|max|min|path|file|dir|url|endpoint|type))\b)"
    r"(?:pass=|[A-Za-z0-9_.-]*(?:password|passwd|passphrase|secret|credential|apikey|api[-_]?key|private[-_]?key|"
    r"(?<=[._-])pass(?![A-Za-z])|(?<=db)pass|(?<=user)pass|(?<=auth)pass|(?<=keystore)pass|(?<=truststore)pass|(?<=key)pass)"
    r"[A-Za-z0-9_.-]*=))(?:\"[^\"]*\"|'[^']*'|[^\s\"']+)"
)
_RAW_TOKEN_SHAPE_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{16,}|AIza[0-9A-Za-z_-]{20,})\b"
)

GRADLE_CHAIN = re.compile(
    r"gradlew|GradleWrapperMain|GradleMain|GradleDaemon|gradle\.bat|\bbootRun\b", re.IGNORECASE)
VERIFY_MARK = re.compile(r"--awx\.runtime\.role=verify|run-id=second-", re.IGNORECASE)
MAIN_RUNTIME_MARK = re.compile(
    r"--awx\.runtime\.role=dev|run-id=awx-chat-runtime-|spring\.profiles\.active=\S*meta-display",
    re.IGNORECASE)
# a live process that means "someone is starting a runtime right now";
# gradlew test/other tasks are excluded — only bootRun or launcher scripts count
FOREIGN_LAUNCHER = re.compile(
    r"start_rag_stack|Start-RAG\.(bat|ps1)|\bbootRun\b",
    re.IGNORECASE)
NOT_A_START = re.compile(r"-CheckOnly|dev_reload_watch|debug_rag_stack|runtime_launcher_classify",
                         re.IGNORECASE)
ARGFILE_TOKEN_RE = re.compile(r'@(?:"([^"]+)"|(\S+))')
ARG_PORT_RE = re.compile(r"--server\.port=(\d+)")
ARG_ROLE_RE = re.compile(r"--awx\.runtime\.role=([A-Za-z0-9_-]+)", re.IGNORECASE)
MAX_ARGFILE_BYTES = 512 * 1024
MAX_RECEIPT_BYTES = 64 * 1024
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def _parse_iso_ms(text):
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except ValueError:
        return None


def _is_reparse_or_symlink(st_result) -> bool:
    return bool(
        stat.S_ISLNK(st_result.st_mode)
        or (getattr(st_result, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)
    )


def _norm_parts(path: Path) -> tuple[str, ...]:
    return tuple(os.path.normcase(p) for p in path.parts)


def _has_unsafe_path_syntax(raw_text: str) -> bool:
    s = str(raw_text or "").strip()
    if not s or "\x00" in s:
        return True
    if s.startswith(("\\\\", "//")):
        return True
    # Reject drive-relative paths like 'C:foo' and NTFS alternate data streams 'file.txt:stream'
    if len(s) >= 2 and s[1] == ":" and (len(s) == 2 or s[2] not in ("\\", "/")):
        return True
    tail = s[2:] if (len(s) >= 2 and s[1] == ":") else s
    if ":" in tail:
        return True
    norm_slashes = s.replace("/", "\\")
    if any(seg == ".." for seg in norm_slashes.split("\\") if seg):
        return True
    return False


def _resolve_non_reparse_under_root(root_resolved: Path, candidate_raw, *, expect_dir: bool = False):
    """Verify candidate lies strictly inside root_resolved with zero symlink/junction/reparse segments."""
    raw_str = str(candidate_raw or "").strip()
    if _has_unsafe_path_syntax(raw_str):
        return None
    cand = Path(raw_str)
    unres = cand if cand.is_absolute() else (root_resolved / cand)
    abs_unres = Path(os.path.abspath(str(unres)))
    root_np = _norm_parts(root_resolved)
    cand_np = _norm_parts(abs_unres)
    if len(cand_np) <= len(root_np) or cand_np[: len(root_np)] != root_np:
        return None
    cur = root_resolved
    for seg in abs_unres.parts[len(root_resolved.parts) :]:
        cur = cur / seg
        try:
            st = os.lstat(cur)
        except OSError:
            return None
        if _is_reparse_or_symlink(st):
            return None
    try:
        final = cur.resolve(strict=True)
        st_final = os.lstat(final)
    except OSError:
        return None
    if _is_reparse_or_symlink(st_final):
        return None
    final_np = _norm_parts(final)
    if len(final_np) <= len(root_np) or final_np[: len(root_np)] != root_np:
        return None
    if expect_dir and not stat.S_ISDIR(st_final.st_mode):
        return None
    if not expect_dir and not stat.S_ISREG(st_final.st_mode):
        return None
    return final


def _read_bounded_stable_bytes(verified_path: Path, max_bytes: int):
    """Read regular file bytes while verifying pre/post lstat stability against mid-read swaps."""
    try:
        st1 = os.lstat(verified_path)
        if _is_reparse_or_symlink(st1) or not stat.S_ISREG(st1.st_mode) or st1.st_size > max_bytes:
            return None
        data = verified_path.read_bytes()
        st2 = os.lstat(verified_path)
    except OSError:
        return None
    if (
        _is_reparse_or_symlink(st2)
        or not stat.S_ISREG(st2.st_mode)
        or st1.st_size != st2.st_size
        or st1.st_mtime_ns != st2.st_mtime_ns
        or len(data) > max_bytes
    ):
        return None
    return data


def _is_within(path: Path, parent: Path) -> bool:
    try:
        p_np = _norm_parts(path.resolve(strict=True))
        par_np = _norm_parts(parent.resolve(strict=True))
        return len(p_np) > len(par_np) and p_np[: len(par_np)] == par_np
    except (OSError, ValueError):
        return False


def _verify_g2_argfile_receipt(port, holder_pid, holder_proc, holder_cmd, runtime_root):
    """Verify @java.args under run/g2-runtime/runs against <role>.json receipt + SHA-256."""
    tokens = [m.group(1) or m.group(2) for m in ARGFILE_TOKEN_RE.finditer(holder_cmd or "")]
    if not tokens:
        return None
    try:
        root = Path(runtime_root).resolve(strict=True)
        root_st = os.lstat(root)
        if _is_reparse_or_symlink(root_st) or not stat.S_ISDIR(root_st.st_mode):
            return None
    except OSError:
        return None
    g2_dir = _resolve_non_reparse_under_root(root, Path("run") / "g2-runtime", expect_dir=True)
    runs_dir = _resolve_non_reparse_under_root(root, Path("run") / "g2-runtime" / "runs", expect_dir=True)
    if g2_dir is None or runs_dir is None or not _is_within(runs_dir, g2_dir):
        return None
    holder_ms = (holder_proc or {}).get("ms")
    for role in ("main", "dev", "candidate"):
        receipt_path = _resolve_non_reparse_under_root(
            root, Path("run") / "g2-runtime" / f"{role}.json", expect_dir=False
        )
        if receipt_path is None:
            continue
        rec_bytes = _read_bounded_stable_bytes(receipt_path, MAX_RECEIPT_BYTES)
        if rec_bytes is None:
            continue
        try:
            rec = json.loads(rec_bytes.decode("utf-8-sig"))
        except (UnicodeError, ValueError):
            continue
        if not isinstance(rec, dict):
            continue
        try:
            if int(rec.get("port") or -1) != int(port) or int(rec.get("pid") or -1) != int(holder_pid):
                continue
        except (TypeError, ValueError):
            continue
        rec_arg_raw = rec.get("argfile")
        if not rec_arg_raw:
            continue
        rec_arg = _resolve_non_reparse_under_root(root, rec_arg_raw, expect_dir=False)
        if rec_arg is None or not _is_within(rec_arg, runs_dir):
            continue
        raw_bytes = _read_bounded_stable_bytes(rec_arg, MAX_ARGFILE_BYTES)
        if raw_bytes is None:
            continue
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if not rec.get("argHash") or rec.get("argHash") != actual_sha:
            continue
        matched_token = False
        rec_cwd_raw = rec.get("cwd")
        rec_cwd = (
            _resolve_non_reparse_under_root(root, rec_cwd_raw, expect_dir=True)
            if rec_cwd_raw and str(rec_cwd_raw).strip() != str(root)
            else root
        )
        bases = [root] + ([rec_cwd] if rec_cwd is not None and rec_cwd != root else [])
        for tok in tokens:
            norm_tok = str(tok or "").strip().replace("\\", "/")
            if (
                norm_tok == "../java.args"
                and rec_cwd is not None
                and _is_within(rec_cwd, runs_dir)
                and rec_cwd.name.lower() == "work"
                and _norm_parts(rec_cwd.parent / "java.args") == _norm_parts(rec_arg)
            ):
                matched_token = True
                break
            if _has_unsafe_path_syntax(tok):
                continue
            cand = Path(tok)
            for base in bases:
                probe_raw = cand if cand.is_absolute() else (base / cand)
                probe = _resolve_non_reparse_under_root(root, probe_raw, expect_dir=False)
                if probe is not None and _norm_parts(probe) == _norm_parts(rec_arg):
                    matched_token = True
                    break
            if matched_token:
                break
        if not matched_token:
            continue
        rec_ms = _parse_iso_ms(rec.get("created"))
        if rec_ms is None or holder_ms is None or int(holder_ms) <= 0:
            continue
        if abs(int(holder_ms) - int(rec_ms)) > 3000:
            continue
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        pm = ARG_PORT_RE.search(text)
        rm = ARG_ROLE_RE.search(text)
        if not pm or int(pm.group(1)) != int(port):
            continue
        if not rm or rm.group(1).lower() != role:
            continue
        return {"role": role, "argHashPrefix": actual_sha[:12]}
    return None


def mask(cmd):
    text = str(cmd or "")
    text = _URL_USERINFO_RE.sub(r"\1***\3", text)
    text = _HEADER_FLAG_AUTH_RE.sub(r"\1\2\3***\5", text)
    text = _BARE_AUTH_SCHEME_RE.sub(r"\1***", text)
    text = _BARE_AUTH_HEADER_RE.sub(r"\1***", text)
    text = _CLI_SECRET_FLAG_RE.sub(lambda m: m.group(1) + m.group("sep") + "***", text)
    text = _JVM_SECRET_PROP_RE.sub(r"\1***", text)
    text = _KV_SECRET_ASSIGN_RE.sub(lambda m: m.group(1) + m.group(2) + "***", text)
    text = _RAW_TOKEN_SHAPE_RE.sub("***", text)
    return text


def collect(port):
    """One powershell call: listening owners + full process table, epoch ms."""
    ps = (
        "$__p=%d; # %s\n"
        "$__o=@(Get-NetTCPConnection -LocalPort $__p -State Listen "
        "-ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique)\n"
        "$__t=[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()\n"
        "$__r=Get-CimInstance Win32_Process | ForEach-Object { "
        "[pscustomobject]@{pid=[int]$_.ProcessId;ppid=[int]$_.ParentProcessId;"
        "name=$_.Name;cmd=$_.CommandLine;"
        "ms=[int64]([DateTimeOffset]$_.CreationDate.ToUniversalTime()).ToUnixTimeMilliseconds()} }\n"
        "@{owners=$__o;nowMs=$__t;procs=$__r} | ConvertTo-Json -Compress -Depth 3"
    ) % (port, SELF_MARK)
    out = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
        capture_output=True, timeout=60)
    text = out.stdout.decode("ascii", "replace")  # ConvertTo-Json escapes non-ASCII
    return json.loads(text)


def chain_of(holder_pid, procs_by_pid, max_depth=12):
    chain, cur = [], holder_pid
    for _ in range(max_depth):
        p = procs_by_pid.get(cur)
        if p is None:
            break
        chain.append(p)
        cur = p.get("ppid") or 0
        if not cur or cur == p.get("pid"):
            break
    return chain


def is_foreign_launcher(proc, chain_pids, self_pids):
    if proc.get("pid") in chain_pids or proc.get("pid") in self_pids:
        return False
    cmd = proc.get("cmd") or ""
    if SELF_MARK in cmd or NOT_A_START.search(cmd):
        return False
    return bool(FOREIGN_LAUNCHER.search(cmd))


def classify(port, owners, procs, now_ms, recent_seconds=120, self_pids=None, runtime_root=None):
    """Pure verdict over a collected snapshot. owners=[pid,...], procs=[{pid,ppid,name,cmd,ms}]."""
    by_pid = {int(p["pid"]): p for p in procs}
    owners = [int(o) for o in (owners or []) if o]
    self_pids = set(self_pids or ())
    root = Path(runtime_root) if runtime_root else ROOT
    result = {"port": port, "verdict": None, "exitCode": None, "reason": "",
              "holderPid": None, "chain": [], "foreignLaunchers": []}

    if not owners:
        result.update(verdict="NONE", exitCode=0, reason="nothing listens on port %d" % port)
        return result

    if len(owners) > 1:
        result["holderPid"] = owners[0]
        result.update(verdict="UNKNOWN", exitCode=2,
                      reason="port %d has %d listening pids %s; ambiguous ownership" % (port, len(owners), owners))
        return result

    holder = owners[0]
    result["holderPid"] = holder
    chain = chain_of(holder, by_pid)
    chain_pids = {p["pid"] for p in chain}
    result["chain"] = [
        {"pid": p["pid"], "name": p.get("name"), "ageSeconds": max(0, (now_ms - (p.get("ms") or 0)) // 1000),
         "cmd": mask(p.get("cmd"))[:400]}
        for p in chain]

    holder_cmd = (by_pid.get(holder) or {}).get("cmd") or ""
    holder_name = ((by_pid.get(holder) or {}).get("name") or "").lower()

    if VERIFY_MARK.search(holder_cmd):
        result.update(verdict="SECOND_INSTANCE", exitCode=3,
                      reason="holder is a verify second-instance lane; do not restart it")
        return result

    cutoff = now_ms - recent_seconds * 1000
    foreign = []
    for p in procs:
        if is_foreign_launcher(p, chain_pids, self_pids):
            foreign.append({"pid": p["pid"], "name": p.get("name"),
                            "ageSeconds": max(0, (now_ms - (p.get("ms") or 0)) // 1000),
                            "recent": (p.get("ms") or 0) >= cutoff,
                            "cmd": mask(p.get("cmd"))[:300]})
    result["foreignLaunchers"] = foreign
    if foreign:
        result.update(verdict="FOREIGN_RESTART", exitCode=3,
                      reason="%d launcher/bootRun process(es) outside the holder chain are live "
                             "(recent<=%ds: %s); wait, do not restart"
                             % (len(foreign), recent_seconds,
                                any(f["recent"] for f in foreign)))
        return result

    gradle_hit = any(GRADLE_CHAIN.search(p.get("cmd") or "") for p in chain)
    has_argfile = bool(ARGFILE_TOKEN_RE.search(holder_cmd))
    if holder_name.startswith("java") and has_argfile:
        verified = _verify_g2_argfile_receipt(port, holder, by_pid.get(holder), holder_cmd, root)
        if verified is not None:
            role = verified["role"]
            if role in ("candidate", "verify"):
                result.update(verdict="SECOND_INSTANCE", exitCode=3,
                              verifiedReceipt=verified,
                              reason="holder is a receipt-verified %s runtime on port %d; do not restart" % (role, port))
                return result
            result.update(verdict="MAIN_LAUNCHER", exitCode=0,
                          verifiedReceipt=verified,
                          reason="receipt-verified %s runtime (@argfile sha12=%s); NOT a conflict" % (role, verified["argHashPrefix"]))
            return result
        result.update(verdict="UNKNOWN", exitCode=2,
                      reason="port %d held by pid %d (%s) with unverified or forged @argfile" % (port, holder, holder_name or "?"))
        return result

    main_mark = bool(MAIN_RUNTIME_MARK.search(holder_cmd))
    if holder_name.startswith("java") and (gradle_hit or main_mark):
        result.update(verdict="MAIN_LAUNCHER", exitCode=0,
                      reason="normal launcher runtime (gradlew/bootRun chain%s); "
                             "NOT a conflict — a restart here is safe to proceed"
                             % (" + runtime markers" if main_mark else ""))
        return result

    result.update(verdict="UNKNOWN", exitCode=2,
                  reason="port %d held by pid %d (%s) but its chain matches no known pattern"
                         % (port, holder, holder_name or "?"))
    return result


def self_chain_pids(procs):
    """Pids of this python process + ancestors (they must never count as foreign)."""
    by_pid = {int(p["pid"]): p for p in procs}
    return {p["pid"] for p in chain_of(os.getpid(), by_pid)}


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=18180)
    ap.add_argument("--recent-seconds", type=int, default=120)
    ap.add_argument("--procs-json", help="replay a collected snapshot file instead of live query")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.procs_json:
        snap = json.loads(Path(args.procs_json).read_text(encoding="utf-8-sig"))
        owners, procs, now_ms = snap.get("owners") or [], snap.get("procs") or [], snap.get("nowMs") or 0
    else:
        snap = collect(args.port)
        owners, procs, now_ms = snap.get("owners") or [], snap.get("procs") or [], snap.get("nowMs") or 0
    if isinstance(owners, int):
        owners = [owners]

    result = classify(args.port, owners, procs, now_ms,
                      recent_seconds=args.recent_seconds,
                      self_pids=self_chain_pids(procs))
    result["schemaVersion"] = "awx.runtime-launcher-classify.v1"
    result["recentSeconds"] = args.recent_seconds

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("verdict=%s exit=%d port=%d" % (result["verdict"], result["exitCode"], result["port"]))
        print("reason: %s" % result["reason"])
        if result["holderPid"]:
            print("holder pid=%d chain:" % result["holderPid"])
            for i, c in enumerate(result["chain"]):
                print("  %d pid=%d %s age=%ds cmd=%s" % (i, c["pid"], c["name"], c["ageSeconds"], c["cmd"][:160]))
        for f in result["foreignLaunchers"]:
            print("  foreign pid=%d %s age=%ds recent=%s cmd=%s"
                  % (f["pid"], f["name"], f["ageSeconds"], f["recent"], f["cmd"][:140]))
    return result["exitCode"]


if __name__ == "__main__":
    sys.exit(main())
