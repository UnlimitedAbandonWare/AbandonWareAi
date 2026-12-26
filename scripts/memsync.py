#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""memsync - Grok, Devin, and Codex shared progress (stdlib only).

SSOT  : data/agent-handoff/shared-memory/journal.jsonl  (append-only, 1 entry per line)
View  : data/agent-handoff/SHARED_MEMORY.md            (regenerated: summary + recent journal)
Digest: MEMORY_FOR_GROK.md / MEMORY_FOR_DOT.md / MEMORY_FOR_DEVIN.md (<=150 lines)

Commands
  tick   [--agent AGENT|auto] [--session TAG] [--print]   merge sources and record read receipts
  note   --agent AGENT --kind KIND --text "..." [--session TAG]
  ack    --agent AGENT --id ID[,ID] [--session TAG] --verdict agree|disagree|question
  print  --agent AGENT [--session TAG] [--task TAG | --receipt ID]   read current progress
  print  --agent codex --task TAG --current-only        local JSON, exactly one checkpoint
  progress --agent AGENT --session TAG --task TAG (--event TAG | --checkpoint) --if-version N --text "..."
  status                           heartbeat + journal validation (json)
  repair-journal                   back up and repair a provably invalid tail or stamp
  tick/status --auto-repair-corrupt attempt the same repair before retrying
AGENT is grok, devin, dot, or codex (an alias for dot).
Sources merged each tick (byte-offset tail, dedupe by hash):
  DOT_OUTBOX.md (dot), GROK_INBOX_FOR_DOT.md (grok), FOR_GROK.md (devin/ops),
  ~/Downloads/GROK_DOT_CHANNEL.md (only grok/dot/codex lines, devin noise skipped)
Grok session change: --session TAG change | 'sess=TAG' in a GrokBot channel line |
  Grok Bot desktop restart (~/.grokbot/local-exec-daemon.json pid/startedAt, no secrets) |
  Grok local-exec activity resume after idle gap (%TEMP%/ps-script-*.ps1 mtime, weak).
Env overrides: MEMSYNC_REPO, MEMSYNC_CHANNEL, MEMSYNC_HOME, MEMSYNC_TEMP, MEMSYNC_NO_CHANNEL=1
"""
import argparse, datetime as dt, errno, glob, hashlib, json, os, random, re, subprocess, sys, tempfile, time
import io
import uuid
import zipfile

for _s in (sys.stdin, sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        pass

VERSION = "1.1.1"
KST = dt.timezone(dt.timedelta(hours=9))
HERE = os.path.dirname(os.path.abspath(__file__))
PRODUCTION_REPO = r"C:\AbandonWare\demo-1\demo-1\src"
AGENTS = ("grok", "dot", "devin")
PROGRESS_AGENTS = (*AGENTS, "junie")


def _default_repo():
    env = os.environ.get("MEMSYNC_REPO")
    if env:
        return env
    # scripts/memsync.py inside repo -> repo root
    cand = os.path.dirname(HERE)
    if os.path.isdir(os.path.join(cand, "data", "agent-handoff")):
        return cand
    return PRODUCTION_REPO


class P:
    def __init__(self):
        self.repo = _default_repo()
        self.home = os.environ.get("MEMSYNC_HOME") or os.path.expanduser("~")
        self.h = os.path.join(self.repo, "data", "agent-handoff")
        self.dir = os.path.join(self.h, "shared-memory")
        self.journal = os.path.join(self.dir, "journal.jsonl")
        self.promotions = os.path.join(self.dir, "promotions.json")
        self.state = os.path.join(self.dir, "state.json")
        self.heartbeat = os.path.join(self.dir, "heartbeat.json")
        self.log = os.path.join(self.dir, "memsync.log")
        self.lock = os.path.join(self.dir, "memsync.lock")
        self.shared = os.path.join(self.h, "SHARED_MEMORY.md")
        self.dig = {"grok": os.path.join(self.h, "MEMORY_FOR_GROK.md"),
                    "dot": os.path.join(self.h, "MEMORY_FOR_DOT.md"),
                    "devin": os.path.join(self.h, "MEMORY_FOR_DEVIN.md")}
        self.flag = os.path.join(self.h, "GROK_SESSION_CHANGED.flag")
        self.outbox = os.path.join(self.h, "DOT_OUTBOX.md")
        self.inbox = os.path.join(self.h, "GROK_INBOX_FOR_DOT.md")
        self.for_grok = os.path.join(self.h, "FOR_GROK.md")
        self.pack = os.path.join(self.h, "DOT_MEMORY_PACK.md")
        self.api_fail_feed = os.path.join(self.h, "API_FAIL_FOR_DOT.jsonl")
        self.channel = os.environ.get("MEMSYNC_CHANNEL") or os.path.join(self.home, "Downloads", "GROK_DOT_CHANNEL.md")
        self.chan_py = os.path.join(self.home, "grokbot-tools", "channel", "chan.py")
        self.daemon = os.path.join(self.home, ".grokbot", "local-exec-daemon.json")
        self.temp = os.environ.get("MEMSYNC_TEMP") or os.environ.get("TEMP") or "/tmp"


def now():
    return dt.datetime.now(KST)


def ts(d=None):
    return (d or now()).strftime("%Y-%m-%d %H:%M KST")


def rd(path):
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def _fsync_dir(d):
    if os.name == "nt":
        return
    try:
        fd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _stale_tmp_sweep(d, basename, older=None):
    """Drop '<basename>.*.tmp' orphans left by crashed writers. Age-gated so a live
    writer's fresh tmp is never touched; entirely best-effort."""
    older = float(older if older is not None else os.environ.get("MEMSYNC_TMP_AGE", "600"))
    cutoff = time.time() - older
    try:
        for f in glob.glob(os.path.join(d, basename + ".*.tmp")):
            try:
                if os.path.getmtime(f) < cutoff:
                    os.unlink(f)
            except OSError:
                pass
    except OSError:
        pass


def wr_atomic(path, text):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    _stale_tmp_sweep(d, os.path.basename(path))
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        try:
            f = os.fdopen(fd, "wb")
        except Exception:
            os.close(fd)  # fdopen failed -> fd still ours; do not leak it
            raise
        with f:
            f.write(text.encode("utf-8") if isinstance(text, str) else text)
            f.flush()
            os.fsync(f.fileno())
        # Windows sharing violations (editor/AV/indexer) are transient; bounded retry with jitter
        deadline = time.monotonic() + float(os.environ.get("MEMSYNC_WR_WAIT", "10"))
        delay = 0.05
        while True:
            try:
                os.replace(tmp, path)
                _fsync_dir(d)
                return
            except OSError as ex:
                remaining = deadline - time.monotonic()
                if not _contended(ex) or remaining <= 0:
                    raise
                time.sleep(min(remaining, delay + random.uniform(0, delay)))
                delay = min(delay * 1.6, 0.5)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def jload(path, default):
    try:
        with open(path, "rb") as f:
            return json.loads(f.read().decode("utf-8"))
    except Exception:
        return default


def log(p, msg):
    try:
        os.makedirs(p.dir, exist_ok=True)
        try:
            if os.path.exists(p.log) and os.path.getsize(p.log) > 512 * 1024:
                os.replace(p.log, p.log + ".1")
        except OSError:
            pass  # rotation lost a race; still append below rather than drop the line
        line = ("[%s] %s\n" % (ts(), msg)).encode("utf-8")
        for i in range(6):  # transient share-violation retry so a contended line is not dropped
            try:
                with open(p.log, "ab") as f:
                    f.write(line)
                return
            except OSError:
                if i == 5:
                    raise
                time.sleep(0.05 * (i + 1) + random.uniform(0, 0.05))
    except OSError:
        pass


def _pid_alive(pid):
    """Best-effort holder liveness for diagnostics only; None when undecidable."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    if os.name == "nt":
        try:
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if h:
                ctypes.windll.kernel32.CloseHandle(h)
                return True
            return ctypes.GetLastError() == 5  # ERROR_ACCESS_DENIED: alive but protected
        except Exception:
            return None
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _lock_meta(path):
    """Holder metadata at bytes 1..N of the lock file (byte 0 is the locked region)."""
    try:
        with open(path, "rb") as f:
            f.seek(1)
            return json.loads(f.read(4096).decode("utf-8", "replace"))
    except Exception:
        return None


def _contended(ex: OSError, locking: bool = False) -> bool:
    """Retry sharing failures. Windows byte-lock acquisition can report bare EACCES."""
    winerror = getattr(ex, "winerror", None)
    if winerror is not None:
        return winerror in (32, 33, 170)
    return ex.errno in (errno.EAGAIN, errno.EBUSY, errno.EDEADLK) or (
        locking and os.name == "nt" and ex.errno == errno.EACCES
    )


class LockBusy(SystemExit):
    """The OS lock is still contended after its bounded wait."""


class Lock:
    """OS-held lock (msvcrt on Windows, flock elsewhere): released when the handle/process dies.
    Byte 0 is the locked region; bytes 1+ carry JSON holder metadata so a timed-out
    waiter can report which pid/command held the lock and whether it still lives."""

    def __init__(self, path, wait=None, *, read_only=False):
        self.path = path
        self.read_only = read_only
        self.wait = float(wait if wait is not None else os.environ.get("MEMSYNC_LOCK_WAIT", "30"))
        self.f = None
        self.waited = 0.0

    def _close(self):
        try:
            if self.f is not None:
                self.f.close()
        except Exception:
            pass
        self.f = None

    def __enter__(self):
        if not self.read_only:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
        t0 = time.monotonic()
        end = t0 + self.wait
        delay = 0.05
        err = None
        while True:
            locking = False
            try:
                if self.f is None:
                    self.f = open(self.path, "rb" if self.read_only else "a+b")
                locking = True
                if os.name == "nt":
                    import msvcrt
                    self.f.seek(0)
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.waited = time.monotonic() - t0
                if not self.read_only:
                    self._write_meta()
                return self
            except OSError as ex:
                err = ex
                if not _contended(ex, locking):
                    self._close()
                    raise
                remaining = end - time.monotonic()
                if remaining <= 0:
                    self._close()
                    raise LockBusy("memsync: lock busy %s (waited %.0fs, pid %d; holder %s; last %r)" % (
                        self.path, self.wait, os.getpid(), self._holder_desc(), err))
                time.sleep(min(remaining, delay + random.uniform(0, delay)))
                delay = min(delay * 1.6, 0.5)

    def _write_meta(self):
        try:
            command = sys.argv[1] if len(sys.argv) > 1 else None
            meta = {"pid": os.getpid(), "ts": ts(), "cmd": command if command in {
                "tick", "note", "ack", "print", "progress", "status", "promote", "supersede", "promotions"
            } else "-"}
            with open(self.path, "r+b") as mf:
                mf.seek(1)
                mf.write(json.dumps(meta, ensure_ascii=False).encode("utf-8"))
                mf.truncate()
                mf.flush()
                os.fsync(mf.fileno())
        except OSError:
            pass  # metadata is diagnostic-only; never block the lock on it

    def _holder_desc(self):
        m = _lock_meta(self.path)
        if not m:
            return "unknown (no readable meta)"
        st = {True: "alive", False: "dead/stale", None: "?"}[_pid_alive(m.get("pid"))]
        return "meta pid=%s %s since %s cmd=%s" % (m.get("pid"), st, m.get("ts"), m.get("cmd") or "-")

    def __exit__(self, *a):
        if self.f is not None:
            try:
                if not self.read_only:
                    with open(self.path, "r+b") as mf:  # drop holder meta while still owning byte 0
                        mf.truncate(1)
            except OSError:
                pass
            try:
                if os.name == "nt":
                    import msvcrt
                    self.f.seek(0)
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.f.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
        self._close()


def out(text):
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def norm(s):
    return re.sub(r"\s+", " ", s or "").strip()


def eid(agent, kind, text, session=None, *, experience=None):
    fields = (agent, kind.upper(), norm(text))
    if experience:
        tags = {key: sorted(value.casefold() for value in values)
                for key, values in experience.items()}
        payload = json.dumps((session, *fields, tags), sort_keys=True)
    else:
        payload = json.dumps((session, *fields)) if session else "|".join(fields)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16 if session else 8]


SECRET_RE = re.compile(r"(?i)(authorization\s*[:=]\s*\S+(?:\s+\S+)?|bearer\s+[A-Za-z0-9._\-]{8,}|\b(?:sk|pk|rk|xai|ghp|gho|github_pat|AKIA)[-_][A-Za-z0-9_\-]{12,}|\b[\w\-]*(?:api[_-]?key|secret|token|password|passwd)\b\s*[:=]\s*\S+|-----BEGIN [A-Z ]*PRIVATE KEY-----)")
JSON_KEY = re.compile(r'("(?:[^"\\]|\\.)*")\s*:\s*')
SECRET_KEY = re.compile(r"(?:apikeys?|secrets?|tokens?|passwords?|passwds?|authorizations?|cookies?|privatekeys?|credentials?)$")
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
COMMIT_SHA = re.compile(r"[0-9a-fA-F]{7,64}")
EXPERIENCE_SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|\b(?:set-cookie|cookie)[ \t]*[:=][^\r\n]*"
    r"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    re.IGNORECASE,
)
QUOTED_SECRET_ASSIGNMENT = re.compile(
    r"\b[\w-]*(?:api[_-]?key|secret|token|password|passwd|credential|private[_-]?key|authorization)s?"
    r"""\b[ \t]*[:=][ \t]*(?:"(?:\\[\s\S]|[^"\\])*(?:"|\Z)|'(?:\\[\s\S]|[^'\\])*(?:'|\Z))""",
    re.IGNORECASE,
)
EXPERIENCE_TEXT_LIMIT = 200
EXPERIENCE_DUPLICATION_LINE = re.compile(
    r"(?im)(?:^\s*|(?:Pattern|Pitfall|Failed-Approach|Follow-Up)\s*:\s*|(?<=[\s(\[{\"'`,;]))"
    r"(?:diff --git |@@ |--- [ab]/|\+\+\+ [ab]/|index [0-9a-f]{7,}\.\."
    r"|(?:Changed-Files|Files|Modified-Files)\s*:)"
)


def redact(s: str) -> str:
    """Remove credential assignments and entire sensitive JSON values at any depth."""
    s = s or ""
    parts, end = [], 0
    decoder = json.JSONDecoder()
    for match in JSON_KEY.finditer(s):
        if match.start() < end:
            continue
        try:
            key = json.loads(match[1])
        except ValueError:
            continue
        if not SECRET_KEY.search(re.sub(r"[\s_.-]+", "", key).casefold()):
            continue
        try:
            _, value_end = decoder.raw_decode(s, match.end())
        except (ValueError, RecursionError):
            # A sensitive key with a malformed value has no safe closing boundary.
            value_end = len(s)
        parts.extend((s[end:match.end()], '"[REDACTED]"'))
        end = value_end
    parts.append(s[end:])
    return SECRET_RE.sub("[REDACTED]", "".join(parts))


def _safe_tag(value: str) -> str:
    if not TAG.fullmatch(value) or redact(value) != value:
        raise argparse.ArgumentTypeError("use a non-secret label of 1–64 letters, digits, dots, dashes or underscores")
    return value


def clip(s, n=300):
    s = norm(s)
    return s if len(s) <= n else s[: n - 1] + "…"


def _safe_commit(value: str) -> str:
    if not COMMIT_SHA.fullmatch(value):
        raise argparse.ArgumentTypeError("use a commit SHA of 7–64 hex digits")
    return value.lower()


def _experience_text(value: str) -> str:
    value = "\n".join(value.splitlines())
    block = EXPERIENCE_DUPLICATION_LINE.search(value)
    if block:
        value = value[:block.start()]
    value = EXPERIENCE_SECRET.sub("[REDACTED]", value)
    return redact(QUOTED_SECRET_ASSIGNMENT.sub("[REDACTED]", value))


def _experience_fields(commits=None, patterns=None, pitfalls=None):
    experience = {}
    for field, values in (("commits", commits), ("patterns", patterns), ("pitfalls", pitfalls)):
        if not isinstance(values, list):
            continue
        unique = {}
        for value in values:
            if not isinstance(value, str):
                continue
            if field == "commits":
                if not COMMIT_SHA.fullmatch(value):
                    continue
                clean = value.lower()
            else:
                clean = clip(_experience_text(value), EXPERIENCE_TEXT_LIMIT)
            if clean:
                unique.setdefault(clean.casefold(), clean)
        if unique:
            experience[field] = list(unique.values())
    return experience


ANY_TS = re.compile(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?\s*(Z|[+-]\d{2}:?\d{2}|KST)?")


def parse_ts(s):
    """First timestamp in s -> 'YYYY-MM-DD HH:MM KST' (Z/+00:00 converted), else None."""
    m = ANY_TS.search(s or "")
    if not m:
        return None
    try:
        d = dt.datetime.strptime(m.group(1) + " " + m.group(2), "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    z = m.group(3)
    if z and z != "KST":
        if z == "Z":
            off = dt.timedelta(0)
        else:
            z = z.replace(":", "")
            off = dt.timedelta(hours=int(z[1:3]), minutes=int(z[3:5])) * (1 if z[0] == "+" else -1)
        try:
            d = d.replace(tzinfo=dt.timezone(off)).astimezone(KST)
        except (ValueError, OverflowError):
            return None
    return d.strftime("%Y-%m-%d %H:%M KST")


# ---------------------------------------------------------------- journal
class JournalCorrupt(Exception):
    """A redacted diagnostic. Journal line indexes are one-based."""

    def __init__(self, reason, index=None, key=None, *, duplicate_revision=False):
        super().__init__(reason)
        self.diagnostic = {"reason": reason, "index": index, "key": key}
        self.duplicate_revision = duplicate_revision


def _read_optional_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


class Journal:
    def __init__(self, p, raw=None):
        self.p = p
        self.raw = _read_optional_bytes(p.journal) if raw is None else raw
        self.entries = []
        self.line_numbers = []
        self.errors = []
        self.ids = set()
        self.session_ids = set()
        last_parsed = 0
        for index, line in enumerate((self.raw or b"").split(b"\n"), 1):
            if not line.strip():
                continue
            try:
                e = json.loads(line)
            except (json.JSONDecodeError, UnicodeDecodeError):
                self.errors.append(JournalCorrupt("malformed_json", index, "journal"))
                continue
            except (ValueError, RecursionError):
                self.errors.append(JournalCorrupt("invalid_entry", index, "journal"))
                continue
            last_parsed = index
            if not isinstance(e, dict) or not all(isinstance(e.get(k), str)
                    for k in ("id", "agent", "kind", "ts", "text")):
                self.errors.append(JournalCorrupt("invalid_entry", index, "journal"))
                continue
            self.entries.append(e)
            self.line_numbers.append(index)
            self.ids.add(e["id"])
            if isinstance(e.get("session"), str):
                self.session_ids.add((e["session"], e["id"]))
        self.errors = [
            JournalCorrupt("malformed_json_tail", error.diagnostic["index"], "journal")
            if error.diagnostic["reason"] == "malformed_json"
            and error.diagnostic["index"] > last_parsed else error
            for error in self.errors
        ]
        self.new = []

    @property
    def corrupt(self):
        return bool(self.errors)

    def add(self, agent, kind, text, src, ref=None, session=None, force_id=None, at=None, *, experience=None):
        text = norm(_experience_text(text) if (experience is not None or src == "note") else redact(text))
        if not text:
            return None
        session = clip(redact(session), 64) if session else None
        i = force_id or eid(agent, kind, text, session, experience=experience)
        if session and not force_id and not experience and (session, eid(agent, kind, text)) in self.session_ids:
            return None  # A pre-upgrade record already represents this session's retry.
        if i in self.ids:
            return None
        e = {"id": i, "ts": at or ts(), "agent": agent, "kind": kind.upper(), "text": clip(text), "src": src}
        if experience:
            e.update(experience)
        if ref:
            e["ref"] = ref
        if session:
            e["session"] = session
            self.session_ids.add((session, i))
        self.entries.append(e)
        self.ids.add(i)
        self.new.append(e)
        return e

    def flush(self):
        if not self.new:
            return
        os.makedirs(self.p.dir, exist_ok=True)
        with open(self.p.journal, "a+b", buffering=0) as f:
            f.seek(0, os.SEEK_END)
            buf = b""
            start = f.tell()
            if start:
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    buf += b"\n"  # isolate a torn final record
            for e in self.new:
                buf += (json.dumps(e, ensure_ascii=False) + "\n").encode("utf-8")
            try:
                if f.write(buf) != len(buf):
                    raise OSError(errno.EIO, "short journal append")
                os.fsync(f.fileno())
            except OSError:
                try:
                    os.ftruncate(f.fileno(), start)
                    os.fsync(f.fileno())
                except OSError as rollback:
                    raise CommitUncertain from rollback
                raise
        self.new = []

    def confirm_durable(self) -> None:
        """Re-establish durability for a visible record left by an uncertain append."""
        try:
            with open(self.p.journal, "r+b") as f:
                os.fsync(f.fileno())
        except OSError as ex:
            raise CommitUncertain from ex


class CommitUncertain(Exception):
    """An append failed and the original journal length could not be made durable."""


# ---------------------------------------------------------------- sources
BACKFILL = 48 * 1024


def tail_new(path, st, key):
    """Return new complete text since last offset; first run backfills last BACKFILL bytes.
    A source smaller than its stored offset was truncated/rotated: re-baseline at byte 0
    and reread it whole (entry-hash dedupe makes already-journaled lines harmless), so no
    line is skipped. A UTF-8 BOM at byte 0 is stripped from the decoded text."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return ""
    off = st["offsets"].get(key)
    first_partial = False
    if off is None:
        off = max(0, size - BACKFILL)
        first_partial = off > 0
    elif off > size:
        off = 0  # truncated/rotated: persist baseline 0 even if currently empty
        st["offsets"][key] = 0
    if off == size:
        return ""
    with open(path, "rb") as f:
        if os.fstat(f.fileno()).st_size < off:
            st["offsets"][key] = 0
            return ""  # file shrank/rotated between stat and open; stored offset re-baselines next call
        f.seek(off)
        data = f.read()
    cut = data.rfind(b"\n")
    if cut < 0:
        return ""  # wait for a complete line
    data = data[: cut + 1]
    st["offsets"][key] = off + len(data)
    text = data.decode("utf-8", "replace")
    if off == 0 and text.startswith("\ufeff"):
        text = text[1:]
    if first_partial:
        text = text.split("\n", 1)[1] if "\n" in text else ""
    return text


R9 = re.compile(r"^\s*(?:\[[^\]]*\]\s*)?(?:\S+\s+)?([A-Za-z][\w\-\.]*)\s*->\s*([\w\-\.]+)\s*\|\s*([A-Z][A-Z_\-]*)\s*\|\s*(.*)$")
CHAN_TS = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}) KST\]")
GROK_NAMES = {"grok", "grokbot", "newbot", "abara", "grok-external", "grok-local"}
DOT_NAMES = {"dot", "codex", "codex-dot"}
SESS_RE = re.compile(r"\bsess(?:ion)?[=:]\s*([A-Za-z0-9_\-\.]{2,64})")


def who(name):
    n = (name or "").lower()
    if n in DOT_NAMES or n.startswith("dot"):
        return "dot"
    if n in GROK_NAMES or n.startswith("grok"):
        return "grok"
    return None


# 'ts | agent | KIND | item | files | evidence' — the documented outbox/inbox line
PIPE_LINE = re.compile(r"^\s*\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*(?:Z|KST|[+-]\d{2}:?\d{2})?\s*\|\s*([\w\-\.]+)\s*\|\s*([A-Z][A-Z_\-]*)\s*\|\s*(.*)$")
# '- 2026-11-13T02:10Z KIND item' bullet variant seen in DOT_OUTBOX.md
ISO_LINE = re.compile(r"^\s*\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?Z?\s+([A-Z][A-Z_\-]*)\s+(.*)$")


def merge_outbox(p, st, j):
    n = 0
    for line in tail_new(p.outbox, st, "outbox").splitlines():
        s = line.strip().lstrip("\ufeff")
        if not s or s.startswith("#") or s.startswith("```"):
            continue
        m = R9.match(s)
        if m:
            kind, body = m.group(3), m.group(4)
        else:
            t = s.lstrip("-* \t")
            m2 = PIPE_LINE.match(t)
            if m2:
                kind, body = m2.group(2), m2.group(3)
            else:
                m2 = ISO_LINE.match(t)
                kind, body = (m2.group(1), m2.group(2)) if m2 else ("NOTE", s)
        if j.add("dot", kind, body, "DOT_OUTBOX.md", at=parse_ts(s[:40])):
            n += 1
    return n


INBOX_HDR = re.compile(r"^##\s*\[([^\]]*)\]\s*(?:(\S+(?:\s+\S+?)*)\s*->\s*(\S+)\s*[:|]?\s*)?(.*)$")
INBOX_KIND = re.compile(r"^([A-Z][A-Z_\-]{1,19})(?:\s*\|\s*|\s+|$)(.*)$")


def _session_tag(tag):
    """First non-timestamp token of an inbox '[...]' tag, else None (a date is not a session)."""
    for t in ANY_TS.sub(" ", tag or "").split():
        if t[0].isalpha() and t.upper() not in ("KST", "Z"):
            return t
    return None


def merge_inbox(p, st, j):
    n, cur = 0, None
    blocks = []
    for line in tail_new(p.inbox, st, "inbox").splitlines():
        s = line.strip().lstrip("\ufeff")
        m = INBOX_HDR.match(s)
        if m:
            rest = (m.group(4) or "").strip()
            km = INBOX_KIND.match(rest)
            cur = {"tag": m.group(1), "from": m.group(2) or "grok",
                   "kind": km.group(1) if km else "INFO",
                   "title": (km.group(2).strip() if km and km.group(2).strip() else rest) or "-",
                   "body": []}
            blocks.append(cur)
            continue
        m2 = PIPE_LINE.match(s)
        if m2:
            if j.add(who(m2.group(1)) or "grok", m2.group(2), m2.group(3),
                     "GROK_INBOX_FOR_DOT.md", at=parse_ts(s[:40])):
                n += 1
        elif cur is not None and s.startswith("-") and len(cur["body"]) < 3:
            cur["body"].append(s.lstrip("- ").strip())
    for b in blocks:
        agent = who(b["from"]) or "grok"
        txt = b["title"] + (" — " + " / ".join(b["body"]) if b["body"] else "")
        if j.add(agent, b["kind"], txt, "GROK_INBOX_FOR_DOT.md", session=_session_tag(b["tag"]), at=parse_ts(b["tag"])):
            n += 1
    return n


def merge_channel(p, st, j, sessions):
    n = 0
    for line in tail_new(p.channel, st, "channel").splitlines():
        s = line.strip()
        m = R9.match(s)
        if not m:
            continue
        frm, to, kind, rest = m.group(1), m.group(2), m.group(3), m.group(4)
        if frm.lower() == "memsync":
            continue
        agent = who(frm)
        if agent is None:
            continue  # devin-dispatch / CrossCheck / keepalive noise
        tm = CHAN_TS.match(s)
        at = (tm.group(1) + " KST") if tm else None
        entry = j.add(agent, kind, "%s -> %s | %s" % (frm, to, rest), "GROK_DOT_CHANNEL.md", at=at)
        if entry:
            n += 1
        if agent == "grok":
            sm = SESS_RE.search(rest)
            if sm:
                sessions.append((sm.group(1), at, bool(entry)))
    return n


def merge_api_fail(p, st, j):
    """API_FAIL feed (dot_api_fail_reporter.py / Java appendApiFailDotFeed) -> journal
    entries agent='api' kind='API_FAIL' so dot sees every provider failure at tick."""
    n = 0
    for line in tail_new(p.api_fail_feed, st, "api_fail").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            e = json.loads(s)
            text = "⚠️ API 호출 실패: [%s/%s] %s (status: %s)" % (
                e.get("provider") or "unknown", e.get("name") or "unnamed",
                e.get("reason") or "unknown_error", e.get("status") or "unknown_status")
            ms = e.get("tsEpochMillis")
            at = (dt.datetime.fromtimestamp(int(ms) / 1000, KST).strftime("%Y-%m-%d %H:%M KST")
                  if isinstance(ms, (int, float)) else None)
        except ValueError:
            text, at = "⚠️ API 호출 실패: " + s, None
        if j.add("api", "API_FAIL", text, "API_FAIL_FOR_DOT.jsonl", at=at):
            n += 1
    return n


def merge_for_grok(p, st, j):
    t = rd(p.for_grok).strip()
    if not t:
        return 0
    h = hashlib.sha1(t.encode("utf-8")).hexdigest()[:12]
    if st.get("for_grok_hash") == h:
        return 0
    st["for_grok_hash"] = h
    lines = [l.strip() for l in t.splitlines() if l.strip()][:3]
    return 1 if j.add("ops", "INFO", "FOR_GROK.md: " + " / ".join(lines), "FOR_GROK.md") else 0


# ---------------------------------------------------------------- grok session detection
def detect_grok(p, st, j, sessions, explicit=None, deferred=None):
    g = st.setdefault("grok", {})
    signals = []
    src = "explicit" if explicit else "channel"
    if explicit:
        sessions = [(explicit, ts(), True)]
    for tag, at, journaled in sessions:
        observed_at = g.get("session_observed_at") or g.get("session_at") or ""
        if src == "channel":
            # Backfill can present historical rows that have never been journaled.
            if at:
                if at < observed_at or (at == observed_at and not journaled):
                    continue
            elif observed_at or not journaled:
                continue
        if at:
            g["session_observed_at"] = at
        if tag and tag != g.get("session"):
            signals.append((src, g.get("session"), tag, True))
            g["session"], g["session_at"], g["session_src"] = tag, ts(), src
    # Grok Bot desktop app restart (pid/startedAt only; no secret fields read)
    d = jload(p.daemon, None)
    if isinstance(d, dict) and d.get("pid"):
        mark = "%s@%s" % (d.get("pid"), d.get("startedAt"))
        if g.get("app_mark") and g["app_mark"] != mark:
            signals.append(("app-restart", g["app_mark"], mark, True))
        g["app_mark"] = mark
    # local-exec activity resume after idle gap (weak heuristic)
    newest = 0.0
    for f in glob.glob(os.path.join(p.temp, "ps-script-*.ps1")):
        try:
            newest = max(newest, os.path.getmtime(f))
        except OSError:
            pass
    if newest and os.environ.get("MEMSYNC_ACTIVITY_SIGNAL") == "1":
        prev = g.get("activity_mtime", 0.0)
        gap = int(os.environ.get("MEMSYNC_IDLE_GAP_MIN", "30")) * 60
        if prev and newest > prev and newest - prev > gap:
            signals.append(("activity-resume", dt.datetime.fromtimestamp(prev, KST).strftime("%H:%M"),
                            dt.datetime.fromtimestamp(newest, KST).strftime("%H:%M"), False))
        g["activity_mtime"] = newest
    fired = []
    last = st.get("last_signal_epoch", 0)
    for src, old, new, strong in signals:
        if not strong and time.time() - last < 600:
            continue
        tag = "DEMO1-SIGNAL-GROK-SESSION-" + now().strftime("%Y%m%d-%H%M")
        txt = "[%s] grok session change (%s): %s -> %s" % (tag, src, old or "-", new)
        e = j.add("system", "SIGNAL", txt, "memsync", force_id=hashlib.sha1(("%d|%s" % (len(j.entries), txt)).encode()).hexdigest()[:8])
        if e:
            fired.append(e)
            last = time.time()
            wr_atomic(p.flag, json.dumps({"tag": tag, "source": src, "old": old, "new": new, "at": ts(),
                                          "read": "MEMORY_FOR_GROK.md"}, ensure_ascii=False, indent=1) + "\n")
            c = ("dot", "INFO", txt, "data/agent-handoff/MEMORY_FOR_GROK.md,SHARED_MEMORY.md", "memsync tick")
            deferred.append(c) if deferred is not None else chan(p, *c)
    st["last_signal_epoch"] = last
    return fired


def refresh_live_state(p):
    if os.path.normcase(os.path.realpath(p.repo)) != os.path.normcase(os.path.realpath(PRODUCTION_REPO)):
        return  # A fixture can contain its own copy of memsync.py.
    switch_ps1 = os.path.join(p.home, "grokbot-tools", "live-state", "Invoke-SessionSwitch.ps1")
    if not os.path.isfile(switch_ps1):
        return
    try:
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", switch_ps1, "-Owner", "grokbot"],
            capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as ex:
        log(p, "Invoke-SessionSwitch auto-trigger error: %s" % type(ex).__name__)


def chan(p, to, kind, item, files, evidence):
    if os.environ.get("MEMSYNC_NO_CHANNEL") == "1" or not os.path.exists(p.chan_py):
        return False
    try:
        r = subprocess.run([sys.executable.replace("pythonw.exe", "python.exe"), "-B", p.chan_py, "append",
                            "--from", "memsync", "--to", to, "--kind", kind, "--item", item[:180],
                            "--files", files, "--evidence", evidence, "--channel", p.channel],
                           capture_output=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0
    except Exception as ex:  # never fail a tick on channel I/O
        log(p, "chan append failed: %r" % ex)
        return False


# ---------------------------------------------------------------- ACK (맞장구)
def other(agent):
    return "dot" if agent == "grok" else "grok"


def _reader(agent, session):
    return f"{agent}:{session}" if session else agent


def unacked(st, j, agent, session=None):
    """Find peer entries using the reader's journal receipts and legacy cursor."""
    seen = set(st.get("acked", {}).get(_reader(agent, session), []))
    for e in j.entries:
        # The untagged digest keeps the historical agent-wide view.
        if (e["agent"] == agent and (not session or e.get("session") == session)
                and e["kind"] in ("ACK", "AGREE", "DISAGREE", "QUESTION")):
            seen.update(e.get("ref") or [])
    peers = set(AGENTS) - {agent}
    peers.update({"grok": ("ops",), "dot": ("api",)}.get(agent, ()))
    pend = [e for e in j.entries if e["kind"] != "ACK" and e["id"] not in seen and (
        e["agent"] in peers or (session and e["agent"] == agent and e.get("session")
                                and e["session"] != session)
    )]
    # Sort chronologically (Timsort preserves insertion order on equal timestamps)
    # so historical channel backfills never starve current entries.
    pend.sort(key=lambda e: (e.get("ts") or "")[:16])
    return pend


def do_ack_seen(p, st, j, agent, session, requested_agent=None):
    pend = unacked(st, j, agent, session)[-25:]  # same batch the digest shows
    if not pend:
        return None
    ids = [e["id"] for e in pend]
    head = " ".join("#" + i for i in ids[:12]) + (" +%d" % (len(ids) - 12) if len(ids) > 12 else "")
    e = j.add(agent, "ACK", f"Local journal ACK for {len(ids)} peer entries: {head}",
              "memsync", ref=ids, session=session,
              force_id=eid(agent, "ACK", ",".join(ids), session))
    if e:
        e.update(receiptScope="local-journal", requestedAgent=requested_agent or agent)
    _save_receipts(st, agent, session, ids)
    return e


def _save_receipts(st, agent, session, ids):
    cursor = _reader(agent, session)
    prior = st["acked"].get(cursor, [])
    st["acked"][cursor] = list(dict.fromkeys(prior + ids))[-6000:]


# ---------------------------------------------------------------- rendering
OPEN = {"ASK", "HOLD", "BLOCKED", "WAITING"}
DECIDE = {"DECISION", "STEER", "AGREE", "DISAGREE", "DEFAULT_APPLIED"}
GOAL = {"GOAL", "PLAN"}


def recall_entries(p: P, query: str, limit: int = 5) -> list[dict]:
    """Return matching decision and experience entries in newest append order."""
    terms = norm(query).casefold().split()
    if not terms or limit <= 0:
        return []
    matches = []
    for entry in reversed(Journal(p).entries):
        experience = _experience_fields(entry.get("commits"), entry.get("patterns"), entry.get("pitfalls"))
        if entry["kind"] not in DECIDE and not experience:
            continue
        text = clip(_experience_text(entry["text"]))
        searchable = " ".join([text, *(value for values in experience.values() for value in values)]).casefold()
        if not all(term in searchable for term in terms):
            continue
        record = {key: clip(_experience_text(entry[key]), 64)
                  for key in ("id", "ts", "agent", "kind", "src", "session")
                  if isinstance(entry.get(key), str)}
        matches.append({**record, "text": text, **experience})
        if len(matches) == limit:
            break
    return matches


def _print_recall(entries, as_json):
    if as_json:
        out(json.dumps(entries, ensure_ascii=False))
        return
    lines = []
    for entry in entries:
        lines.append(fmt(entry, width=300))
        for key in ("commits", "patterns", "pitfalls"):
            lines.extend(f"  {key}: {value}" for value in entry.get(key, []))
    out("\n".join(lines) if lines else "No matching experience.")


def fmt(e, width=240):
    ref = (" ->#" + ",#".join(e["ref"][:3])) if e.get("ref") and e["kind"] in ("AGREE", "DISAGREE", "QUESTION") else ""
    producer = e["agent"]
    if e.get("session"):
        producer += "/" + clip(redact(e["session"]), 64)
    if e.get("src") == "progress":
        producer += " task=%s rev=%s" % (e.get("task", "?"), e.get("revision", "?"))
    return "- [%s] #%s %s | %s%s | %s" % (e["ts"][5:16], e["id"], producer, e["kind"], ref, clip(redact(e["text"]), width))


def summary_lines(st, j):
    E = j.entries
    out = []
    g, d = st.get("grok", {}), st.get("agents", {})
    out.append("## 마지막 접속 (last-seen)")
    for a in AGENTS:
        info = d.get(a, {})
        out.append("- %s: %s session=%s" % (a, info.get("ts", "-"), info.get("session", "-")))
    recent = {key: value["ts"] for key, value in d.items() if ":" in key and "ts" in value}
    for e in E[-300:]:
        if e["agent"] in AGENTS and e.get("session"):
            key = _reader(e["agent"], clip(redact(e["session"]), 64))
            recent[key] = max(recent.get(key, ""), e["ts"])
    for key, seen_at in sorted(recent.items(), key=lambda item: item[1], reverse=True)[:12]:
        out.append(f"- {key}: {seen_at}")
    out.append("- grok session (detected): %s via %s at %s" % (g.get("session", "-"), g.get("session_src", "-"), g.get("session_at", "-")))
    for title, kinds, k in (("## 현재 목표 (GOAL/PLAN)", GOAL, 6), ("## 결정 (DECISION/STEER/AGREE)", DECIDE, 10),
                            ("## 열린 질문/막힘 (ASK/HOLD/BLOCKED)", OPEN, 8)):
        out.append(title)
        sel = [e for e in E if e["kind"] in kinds][-k:]
        out += [fmt(e, 200) for e in reversed(sel)] or ["- (없음)"]
    return out


def pack_headlines(p, n=14):
    t = rd(p.pack)
    out, on = [], False
    for line in t.splitlines():
        if line.startswith("## TIER 1"):
            on = True
            continue
        if on and line.startswith("## "):
            break
        if on and line.startswith("- "):
            out.append(clip(line, 200))
    return out[:n]


def _stamp(j):
    return [len(j.entries), j.entries[-1]["id"] if j.entries else None]


DIGEST_MAX_BYTES = 8192
MOJIBAKE_COMPAT_RE = re.compile(r"[\uf900-\ufaff\ufffd\x80-\x9f]")


def _digest_clean(entries):
    """Filter undecoded legacy CP949 mojibake entries out of digest views."""
    clean = [e for e in entries if not MOJIBAKE_COMPAT_RE.search(e.get("text") or "")]
    return clean if clean else entries


def _fit_digest_budget(lines, max_lines=150, max_bytes=DIGEST_MAX_BYTES):
    """Pack digest lines up to line and UTF-8 byte caps without mid-line corruption."""
    selected = []
    used = 0
    for ln in lines[:max_lines]:
        cost = len((ln + "\n").encode("utf-8"))
        if used + cost > max_bytes and len(selected) >= 4:
            continue
        selected.append(ln)
        used += cost
    return "\n".join(selected) + "\n"


def _bridge_proposals(p, heads):
    # Context-Bridge is an untrusted local inbox, never a source of commands or ACKs.
    # Tie proposals to a current receipt, not to file order or the sender's clock.
    folder = os.path.join(p.repo, "var", "project-bridge")
    if not heads or not os.path.isdir(folder):
        return {}
    if os.path.realpath(folder) != os.path.abspath(folder):
        raise ValueError("unsafe_bridge")
    current = {e["id"]: e for e in heads}
    found = {}
    total = 0
    with os.scandir(folder) as files:
        for index, f in enumerate(files):
            if index >= 128:
                raise ValueError("bridge_limit")
            if not re.fullmatch(r"Context-Bridge-[0-9]{8}\.md", f.name):
                continue
            if not f.is_file(follow_symlinks=False) or os.path.realpath(f.path) != os.path.abspath(f.path):
                raise ValueError("unsafe_bridge")
            with open(f.path, "rb") as stream:
                if os.fstat(stream.fileno()).st_nlink != 1:
                    raise ValueError("unsafe_bridge")
                data = stream.read(65537)
            total += len(data)
            if len(data) > 65536 or total > 1048576:
                raise ValueError("bridge_limit")
            for part in re.split(r"(?m)(?=^## )", data.decode("utf-8-sig")):
                if not part.strip():
                    continue
                header, _, body = part.strip().partition("\n")
                match = re.fullmatch(r"## \d{4}-\d\d-\d\d \d\d:\d\d KST (chatgpt_dot|gptpro_web) ([a-f0-9]{16})", header.strip())
                if not match or match[2] not in current:
                    continue
                text = norm(body)
                if not text or len(text) > 300 or redact(text) != text or not text.isprintable():
                    raise ValueError("invalid_bridge")
                digest = hashlib.sha256(text.encode()).hexdigest()
                if digest not in current[match[2]].get("reviewedBodies", ()):
                    group = found.setdefault(match[2], {})
                    group[digest] = text
                    # Reserve room for the full review set even with four-byte characters.
                    if len(group) > 4:
                        raise ValueError("review_set_exceeds_digest")
    return found


def _review_hash(receipt, proposals):
    return hashlib.sha256(json.dumps([receipt, sorted(proposals)]).encode()).hexdigest()


def _development_task(heads):
    # Only an explicit, still active handoff qualifies. Do not compare unrelated clocks.
    active = [e["task"] for e in heads if e.get("checkpoint") is True
              and e["agent"] == "dot" and e["text"].startswith("[dev-next] ")]
    return active[0] if len(active) == 1 else None


def _current_view(p, task, *, development=False):
    # A local on-demand projection, with no sender/session or unrelated text.
    # Never fall back to a general digest when the selected task cannot be verified.
    if development and (os.path.realpath(os.getcwd()) != os.path.realpath(p.repo)
                        or any(os.path.realpath(f) != os.path.abspath(f) or not os.path.isfile(f)
                               for f in (p.state, p.journal, p.lock))):
        return None
    with Lock(p.lock, read_only=True):
        j, st = Journal(p), load_state(p)
        _validate_journal(j, st)
        if development:
            if not _projection_current(p, st, j):
                return None
            task = _development_task(_progress_heads(j))
        heads = list(_progress_heads(j, task))
        if (not task or len(heads) != 1 or heads[0].get("checkpoint") is not True
                or st.get("projection") != _stamp(j) or _bridge_proposals(p, heads)):
            return None
        head = heads[0]
        return {k: head[k] for k in ("id", "revision", "text")}


def project_hint(root, cwd, prompt=None):
    # Only an opaque pointer crosses the hook boundary. Re-read under lock on use.
    if prompt is not None:
        # This hook also runs without the skill router (standalone project copies).
        # Quoted data must supply neither the request nor the task identifier.
        prompt = re.sub(r'"[^"\n]*"|“[^”\n]*”|‘[^’\n]*’|\x27[^\x27\n]*\x27|\x60[^\x60\n]*\x60', " ", prompt)
        if not re.search(r"계속|이어|재개|(?:이전|다음|중복)\s*(?:작업|개발|검사|진행|인계|기록|단계)|"
                         r"\b(?:continue|resume|next\s+(?:task|step|check))\b", prompt, re.I):
            return None
        # A quoted or withdrawn request must not even select a task by its ID.
        if re.search(r"\[SD접수\]|문안\s*만|초안\s*만|그만|잠깐만|멈춰|끝까지\s*들어\s*봐|"
                     r"중단(?:해)?(?:\s*주(?:세요|십시오))?(?=$|[\s,.!?;])|기다려|여기까지|"
                     r"(?:진행|계속|실행|재개|수정)하지\s*(?:마|말)|"
                     r"(?:화면|로그|예문|인용|출력|log|screen)\s*[:：]", prompt, re.I):
            return None
        if "[SD" in prompt and not re.match(r"^\s*(?:\$demo1-skydive-develop\s+)?\[SD개발\]", prompt):
            return None
    p = P()
    if not isinstance(cwd, str) or not cwd:
        return None
    base = os.path.realpath(root)
    if base != os.path.realpath(cwd) or base != os.path.realpath(p.repo):
        return None
    for path in (p.journal, p.state):
        if os.path.realpath(path) != os.path.abspath(path):
            return None
    if not os.path.isfile(p.journal):
        return None
    if os.path.getsize(p.journal) > 8388608 or os.path.getsize(p.state) > 1048576:
        return "HOLD: validate local progress before resume"
    j, st = Journal(p), load_state(p)
    _validate_journal(j, st)
    if "projection" not in st:
        return "HOLD: local progress state missing"
    heads = list(_progress_heads(j))
    inbox = _bridge_proposals(p, heads)
    if inbox and prompt is None and len(inbox) == 1:
        matches = {e["task"] for e in heads if e["id"] in inbox}
    else:
        matches = set()
    tokens = set(re.findall(r"[A-Za-z0-9_.-]+", prompt or ""))
    matches.update(e["task"] for e in heads if e["task"] in tokens)
    if not matches and re.fullmatch(
            r"\s*(?:\$demo1-skydive-develop\s+)?(?:\[SD개발\]\s*\|?\s*)?"
            r"(?:demo-1에서\s*)?(?:아까\s*하던\s*)?개발\s*(?:이어서|계속|재개)"
            r"(?:\s*해\s*(?:줘|주세요))?[.!]?\s*", prompt or "", re.I):
        task = _development_task(heads)
        if not task or not _projection_current(p, st, j):
            return "Check local development scope before resuming"
        matches.add(task)
    if not matches:
        matches = {e["task"] for e in heads if e["id"] in inbox or e.get("checkpoint") is True}
    if not matches:
        return None
    if len(matches) != 1:
        return "Multiple tasks: match evidence in local memsync before resuming"
    selected = [e for e in heads if e["task"] in matches]
    if len(selected) != 1:
        return "HOLD: compare local writer evidence before resuming"
    head = selected[0]
    if not re.fullmatch(r"[0-9a-f]{16}", head["id"]):
        return "HOLD: invalid local receipt"
    action = "Unverified proposal: review" if head["id"] in inbox else "Check task & evidence"
    return action + ": python -B scripts/memsync.py print --agent codex --receipt " + head["id"]


def _progress_heads(j, task=None):
    # Revision numbers are comparable only within a task, producer and session.
    seen = set()
    for entry in reversed(j.entries):
        if entry.get("src") != "progress" or (task is not None and entry.get("task") != task):
            continue
        key = (entry.get("task"), entry.get("agent"), entry.get("session"))
        if key not in seen:
            seen.add(key)
            yield entry


def _digest(p, st, j, agent, session=None, projection="current"):
    entries = _digest_clean(j.entries)
    pend = unacked(st, j, agent, session)
    lines = ["# MEMORY_FOR_%s — 세션 시작 시 이 파일 먼저 읽기 (자동 생성)" % agent.upper(), "",
             f"> journal={_stamp(j)[0]} | projection={projection} | reader={_reader(agent, session)} | unread={len(pend)}",
             "> Local journal ACK only (web receipt and application unverified): "
             "`python -B scripts/memsync.py tick --agent %s [--session TAG] --print`" % agent, ""]
    if agent == "grok" and os.path.exists(p.flag):
        lines.append("## ⚑ GROK_SESSION_CHANGED: " + clip(redact(rd(p.flag)), 220))
    promo = build_promotion_projection(j)
    if promo["active"]:
        lines.append("## 검증된 공유 승격 (Active Promotions)")
        for tid in sorted(promo["active"])[:6]:
            item = promo["active"][tid]
            lines.append("- `%s` rev=%s (%s): %s" % (tid, item["revision"], item["txId"], clip(item["text"], 140)))
    if agent == "dot":
        fails = [e for e in entries if e["kind"] == "API_FAIL"][-5:]
        lines.append("## ⚠️ 최근 API 실패 (API_FAIL, 최신 5)")
        lines += [fmt(e, 200) for e in reversed(fails)] or ["- (없음)"]
    heads = list(_progress_heads(j))[:3]
    if heads:
        lines.append("## Latest progress by task and writer session (verify before reuse)")
        lines.extend(fmt(e, 200) for e in heads)
    lines.append("## Peer unread (latest 25)")
    pend_clean = _digest_clean(pend)
    lines += [fmt(e, 180) for e in reversed(pend_clean[-25:])] or ["- (없음 — 모두 읽음)"]
    if agent == "grok":
        handoff_card = os.path.join(p.h, "GROKBOT_HANDOFF_CARD.md")
        if os.path.exists(handoff_card):
            lines.append("## ⚡ 최신 세션 전도 카드 (Genshin Reset Protocol)")
            for hline in rd(handoff_card).splitlines()[:20]:
                if hline.strip():
                    lines.append(clip(hline, 200))
        lines.append("## dot T1 기억 (DOT_MEMORY_PACK.md TIER 1 헤드라인)")
        lines += pack_headlines(p) or ["- (DOT_MEMORY_PACK.md 없음)"]
    elif agent == "dot":
        acks = [e for e in entries if e["agent"] == "grok" and e["kind"] in ("ACK", "AGREE", "DISAGREE")][-3:]
        lines.append("## grok의 최근 맞장구(ACK/AGREE)")
        lines += [fmt(e, 180) for e in reversed(acks)] or ["- (없음)"]
    lines += summary_lines(st, j)
    lines.append("## 최근 사실 (모든 에이전트, 최신 20)")
    lines += [fmt(e, 180) for e in reversed([e for e in entries if e["kind"] != "ACK"][-20:])]
    return _fit_digest_budget(lines)


def render(p, st, j):
    E = j.entries
    promo = build_promotion_projection(j)
    hb = "생성 %s | memsync v%s | entries %d" % (ts(), VERSION, len(E))
    lines = ["# SHARED_MEMORY — Grok, Devin, Codex (자동 생성, 직접 편집 금지)",
             "", "> " + hb,
             "> 쓰기: dot → `DOT_OUTBOX.md`에 한 줄 append 또는 `python -B scripts/memsync.py note --agent dot --kind DECISION --text \"...\"`",
             "> 맞장구: `python -B scripts/memsync.py ack --agent dot --id <id> --verdict agree|disagree --text \"이유\"`",
             "> SSOT: `data/agent-handoff/shared-memory/journal.jsonl` (append-only). 이 파일은 매 tick 재생성.", "",
             "<!-- BEGIN SUMMARY (regenerated) -->"]
    lines += summary_lines(st, j)
    if promo["active"] or promo["historyCount"]:
        lines.append("## 검증된 공유 승격 (Active Promotions)")
        if promo["active"]:
            for tid in sorted(promo["active"]):
                item = promo["active"][tid]
                lines.append("- `%s` rev=%s tx=%s candidate=%s: %s" % (
                    tid, item["revision"], item["txId"], item["candidateId"], clip(item["text"], 180)))
        else:
            lines.append("- (활성 승격 없음; 이력=%d건)" % promo["historyCount"])
    lines += ["<!-- END SUMMARY -->", "", "## 최근 저널 (최신 300, 최신이 위)"]
    lines += [fmt(e, 300) for e in reversed(E[-300:])]
    wr_atomic(p.shared, "\n".join(lines) + "\n")
    wr_atomic(p.promotions, json.dumps(promo, ensure_ascii=False, indent=1) + "\n")
    st["digestSha256"] = {}
    for agent in AGENTS:
        content = _digest(p, st, j, agent).encode("utf-8")
        wr_atomic(p.dig[agent], content)
        st["digestSha256"][agent] = hashlib.sha256(content).hexdigest()


def _materialize(p, st, j):
    render(p, st, j)
    stamp = _stamp(j)
    st["projection"] = stamp
    st["promoProjection"] = stamp
    wr_atomic(p.state, json.dumps(st, ensure_ascii=False, indent=1))


# ---------------------------------------------------------------- commands
def load_state(p):
    st = jload(p.state, {})
    return _state_defaults(st)


def _state_defaults(st):
    if not isinstance(st, dict):
        st = {}
    for key in ("offsets", "acked", "agents"):
        if not isinstance(st.get(key), dict):
            st[key] = {}
    return st


PROGRESS_ATTEMPTS = 4
PROGRESS_LOCK_WAIT = 0.2


def _stamp_count(stamp):
    if isinstance(stamp, list) and stamp and type(stamp[0]) is int:
        return stamp[0]
    return None


def _check_stamp(j, st, field):
    if field not in st:
        return
    stamp = st[field]
    count = _stamp_count(stamp)
    if (count is None or len(stamp) != 2 or not 0 <= count <= len(j.entries)
            or stamp[1] != (j.entries[count - 1]["id"] if count else None)):
        raise JournalCorrupt("projection_stamp_mismatch", count, field)


def _progress_index(j, st, *, quarantine=None):
    if quarantine is None and j.corrupt:
        raise j.errors[0]
    revisions, events, last_ids = {}, {}, {}
    for index, e in zip(j.line_numbers, j.entries):
        if e.get("src") != "progress":
            continue
        key = (e.get("task"), e["agent"], e.get("session"))
        event, revision, payload = e.get("event"), e.get("revision"), e.get("payloadHash")
        if (not all(isinstance(v, str) and TAG.fullmatch(v) and redact(v) == v for v in (*key, event))
                or e["agent"] not in PROGRESS_AGENTS):
            raise JournalCorrupt("invalid_progress_key", index, "progress")
        current = revisions.get(key, 0)
        previous = events.get(event)
        repeated = type(revision) is int and 0 < revision <= current
        if not isinstance(payload, str) or not re.fullmatch(r"[0-9a-f]{64}", payload):
            raise JournalCorrupt("invalid_payload_hash", index, key)
        if e.get("checkpoint") is True and (payload != hashlib.sha256(e["text"].encode()).hexdigest()
                or e["id"] != eid(e["agent"], "PROGRESS", event, e["session"])
                or event != _checkpoint_event(key, revision - 1 if type(revision) is int else -1, payload, e.get("review"))):
            raise JournalCorrupt("invalid_checkpoint", index, key)
        if "review" in e or "reviewedBodies" in e:
            bodies = e.get("reviewedBodies")
            if (e.get("checkpoint") is not True or key not in last_ids or not isinstance(bodies, list)
                    or not 1 <= len(bodies) <= 4
                    or not all(isinstance(b, str) and re.fullmatch(r"[a-f0-9]{64}", b) for b in bodies)
                    or e.get("review") != _review_hash(last_ids[key], bodies)):
                raise JournalCorrupt("invalid_review", index, key)
        if previous is not None:
            original = (previous["task"], previous["agent"], previous["session"],
                        previous["revision"], previous["payloadHash"])
            same_attempt = repeated and original == (*key, revision, payload)
            error = JournalCorrupt("duplicate_event", index, key, duplicate_revision=same_attempt)
        elif type(revision) is not int or revision != current + 1:
            error = JournalCorrupt("non_sequential_revision", index, key, duplicate_revision=repeated)
        else:
            revisions[key] = revision
            last_ids[key] = e["id"]
            events[event] = e
            continue
        if quarantine is not None and error.duplicate_revision:
            quarantine.append(error)
        else:
            raise error
    _check_stamp(j, st, "projection")
    return revisions, events


def _validate_journal(j, st):
    _progress_index(j, st)
    _promo_index(j, st)


def _repair_plan(p, j, st):
    """Return the retained bytes, original suffix, rejected rows and stamp error."""
    rejected = list(j.errors)
    for error in rejected:
        if error.diagnostic["reason"] != "malformed_json_tail":
            raise error
    _progress_index(j, {}, quarantine=rejected)
    retained, suffix = j, b""
    if rejected:
        indexes = {error.diagnostic["index"] for error in rejected}
        first = min(indexes)
        if any(index > first and index not in indexes for index in j.line_numbers):
            raise min(rejected, key=lambda error: error.diagnostic["index"])
        lines = j.raw.split(b"\n")
        retained = Journal(p, b"\n".join(lines[:first - 1] + [b""]))
        suffix = b"\n".join(lines[first - 1:])
    _promo_index(retained, {})
    stamp_error = None
    for field in ("projection", "promoProjection"):
        try:
            _check_stamp(retained, st, field)
        except JournalCorrupt as error:
            count = error.diagnostic["index"]
            if count is not None and count > len(retained.entries):
                raise  # The stamp could describe missing committed history.
            stamp_error = stamp_error or error
    return retained, suffix, rejected, stamp_error


def _repair_backup(p, journal_bytes, state_bytes):
    # Publish both byte-exact preimages together. An absent input has no archive member.
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as backup:
        for path, data in ((p.journal, journal_bytes), (p.state, state_bytes)):
            if data is not None:
                backup.writestr(os.path.basename(path), data)
    basename = "journal-repair-" + now().strftime("%Y%m%dT%H%M%S.%f%z")
    path = os.path.join(p.dir, f"{basename}-{uuid.uuid4().hex}.zip")
    wr_atomic(path, archive.getvalue())
    return path


def _repair_command(p):
    receipt = {"status": "clean", "backupPath": None, "quarantinePath": None,
               "quarantinedCount": 0, "stampRebuilt": False}
    try:
        with Lock(p.lock):
            j = Journal(p)
            state_bytes = _read_optional_bytes(p.state)
            try:
                st = json.loads(state_bytes) if state_bytes is not None else {}
                if not isinstance(st, dict):
                    raise ValueError
            except (ValueError, RecursionError) as error:
                raise JournalCorrupt("invalid_state", key="state") from error
            retained, suffix, rejected, stamp_error = _repair_plan(p, j, st)
            if not rejected and not stamp_error:
                return 0, receipt
            receipt["backupPath"] = _repair_backup(p, j.raw, state_bytes)
            if rejected:
                quarantine = receipt["backupPath"] + ".quarantine.jsonl"
                wr_atomic(quarantine, suffix)
                receipt["quarantinePath"] = quarantine
                wr_atomic(p.journal, retained.raw)
                receipt["quarantinedCount"] = len(rejected)
            if stamp_error:
                _materialize(p, _state_defaults(st), retained)
                receipt["stampRebuilt"] = True
            diagnostic = min(rejected, key=lambda error: error.diagnostic["index"]) if rejected else stamp_error
            return 0, {**receipt, "status": "repaired", **diagnostic.diagnostic}
    except JournalCorrupt as error:
        return 5, {**receipt, "status": "blocked", **error.diagnostic}
    except (LockBusy, OSError) as error:
        reason = "storage_busy" if isinstance(error, LockBusy) or _contended(error) else "storage_io"
        return 5, {**receipt, "status": "error", "reason": reason}


def _progress_result(ns, expected, current, reason, attempt, *, status="conflict"):
    return {"status": status, "reason": reason,
            "committed": None if reason == "commit_uncertain" else False, "materialized": False,
            "pending": True, "event": ns.event, "expectedVersion": expected,
            "currentVersion": current, "attempts": attempt,
            "recovery_required": reason in ("journal_corrupt", "commit_uncertain")}


def _projection_current(p, st, j):
    # A restored digest can predate the journal even if the state stamp matches.
    hashes = st.get("digestSha256")
    return (not j.corrupt and st.get("projection") == _stamp(j)
            and os.path.isfile(p.shared) and os.path.isfile(p.promotions)
            and isinstance(hashes, dict)
            and all(hashes.get(agent) == hashlib.sha256(rd(path).encode("utf-8")).hexdigest()
                    for agent, path in p.dig.items()))


PROMO_KINDS = ("shared_memory_note", "fluid_parameter", "skill_health_advisory")
PROMO_END_ACTIONS = ("SUPERSEDED", "ROLLED_BACK", "EXPIRED")
PROMO_LOCK_WAIT = PROGRESS_LOCK_WAIT


def _iso_utc(raw):
    text = str(raw or "").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError("timezone-required")
    return parsed.astimezone(dt.timezone.utc)


def _promo_redact(value):
    if isinstance(value, str):
        return clip(redact(value), 512)
    if isinstance(value, list):
        return [_promo_redact(v) for v in value[:16]]
    if isinstance(value, dict):
        return {str(k)[:64]: _promo_redact(v) for k, v in sorted(value.items())[:32]}
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return clip(redact(str(value)), 256)


def _promo_proposal_hash(op, target_id, promo_kind, candidate_id, text, payload, evidence_ids, expires_at, target_tx_id, restore_tx_id, end_status, receipt_ref):
    canonical = {
        "op": op,
        "targetId": target_id,
        "promoKind": promo_kind,
        "candidateId": candidate_id,
        "text": text,
        "payload": payload,
        "evidenceIds": list(evidence_ids),
        "expiresAtUtc": expires_at,
        "targetTxId": target_tx_id,
        "restoreTxId": restore_tx_id,
        "endStatus": end_status if op == "supersede" else None,
        "receiptRef": receipt_ref,
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def _promo_index(j, st):
    if j.corrupt:
        raise j.errors[0]
    revisions, prepared, finalized, by_target = {}, {}, {}, {}
    for index, e in zip(j.line_numbers, j.entries):
        if e.get("src") != "promo":
            continue
        tx_id, target_id, action = e.get("txId"), e.get("targetId"), e.get("action")
        proposal_hash, before_rev, rev = e.get("proposalHash"), e.get("beforeRevision"), e.get("revision")
        if (not all(isinstance(v, str) and TAG.fullmatch(v) and redact(v) == v for v in (tx_id, target_id))
                or action not in ("PREPARED", "COMMITTED", *PROMO_END_ACTIONS)):
            raise JournalCorrupt("invalid_promotion_key", index, "promotion")
        if not isinstance(proposal_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", proposal_hash):
            raise JournalCorrupt("invalid_payload_hash", index, target_id)
        if type(before_rev) is not int or before_rev < 0 or type(rev) is not int or rev < 0:
            raise JournalCorrupt("non_sequential_revision", index, target_id)
        if action == "PREPARED":
            if tx_id in prepared:
                raise JournalCorrupt("duplicate_event", index, target_id)
            prepared[tx_id] = e
        else:
            current_rev = revisions.get(target_id, 0)
            if tx_id in finalized:
                raise JournalCorrupt("duplicate_event", index, target_id)
            if before_rev != current_rev or rev != current_rev + 1:
                raise JournalCorrupt("non_sequential_revision", index, target_id)
            revisions[target_id] = rev
            finalized[tx_id] = e
            by_target.setdefault(target_id, []).append(e)
    _check_stamp(j, st, "promoProjection")
    return revisions, prepared, finalized, by_target


def build_promotion_projection(j, now_utc=None):
    now_dt = now_utc or dt.datetime.now(dt.timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=dt.timezone.utc)
    prepared_txs, finalized_txs = set(), set()
    committed_by_tx, active_raw, history = {}, {}, []
    for e in j.entries:
        if e.get("src") != "promo":
            continue
        action = e.get("action")
        tx_id = e.get("txId")
        target_id = e.get("targetId")
        if action == "PREPARED":
            if tx_id:
                prepared_txs.add(tx_id)
            continue
        if action not in ("COMMITTED", *PROMO_END_ACTIONS) or not tx_id or not target_id:
            continue
        finalized_txs.add(tx_id)
        item = {
            "txId": tx_id,
            "targetId": target_id,
            "action": action,
            "promoKind": e.get("promoKind"),
            "candidateId": e.get("candidateId"),
            "revision": e.get("revision"),
            "beforeRevision": e.get("beforeRevision"),
            "proposalHash": e.get("proposalHash"),
            "text": e.get("text", ""),
            "payload": e.get("payload"),
            "evidenceIds": e.get("evidenceIds") or [],
            "expiresAtUtc": e.get("expiresAtUtc"),
            "targetTxId": e.get("targetTxId"),
            "restoreTxId": e.get("restoreTxId"),
            "receiptRef": e.get("receiptRef"),
            "committedAt": e.get("ts"),
        }
        history.append(item)
        if action == "COMMITTED":
            committed_by_tx[tx_id] = item
            active_raw[target_id] = dict(item)
        else:
            restore_id = e.get("restoreTxId")
            prior = committed_by_tx.get(restore_id) if restore_id else None
            if prior and prior.get("targetId") == target_id:
                restored = dict(prior)
                restored["revision"] = e.get("revision")
                restored["restoredFromTxId"] = restore_id
                restored["restoredByTxId"] = tx_id
                active_raw[target_id] = restored
            else:
                active_raw[target_id] = None
    active, expired, revisions = {}, [], {}
    for row in history:
        revisions[row["targetId"]] = max(revisions.get(row["targetId"], 0), int(row.get("revision") or 0))
    for target_id, item in sorted(active_raw.items()):
        if not item:
            continue
        exp_str = item.get("expiresAtUtc")
        if exp_str:
            try:
                if _iso_utc(exp_str) <= now_dt:
                    exp_copy = dict(item)
                    exp_copy["expiredAtUtc"] = now_dt.isoformat()
                    expired.append(exp_copy)
                    continue
            except ValueError:
                pass
        active[target_id] = item
    return {
        "schemaVersion": "awx.memsync-promotions.v1",
        "stamp": _stamp(j),
        "evaluatedAtUtc": now_dt.isoformat(),
        "revisions": revisions,
        "active": active,
        "expired": expired,
        "pendingPrepared": sorted(prepared_txs - finalized_txs),
        "historyCount": len(history),
        "history": history[-50:],
    }


def _promo_result(tx_id, target_id, status, reason="", *, prepared=False, committed=False, materialized=False, replayed=False, revision=None, current_revision=None, receipt=None, projection=None):
    return {
        "status": status,
        "reason": reason,
        "txId": tx_id,
        "targetId": target_id,
        "prepared": prepared,
        "committed": committed,
        "materialized": materialized,
        "replayed": replayed,
        "recovery_required": reason in ("journal_corrupt", "commit_uncertain") or (committed is True and not materialized),
        "revision": revision,
        "currentRevision": current_revision,
        "receipt": receipt,
        "projection": projection,
    }


def _promo_tx(p, *, agent, op, tx_id, target_id, promo_kind, candidate_id, if_revision, text, payload=None, evidence_ids=(), expires_at=None, target_tx_id=None, restore_tx_id=None, end_status="SUPERSEDED", receipt_ref=None, phase="auto", now_utc=None):
    if (agent not in AGENTS or not TAG.fullmatch(str(tx_id or "")) or not TAG.fullmatch(str(target_id or ""))
            or promo_kind not in PROMO_KINDS or not TAG.fullmatch(str(candidate_id or ""))
            or type(if_revision) is not int or if_revision < 0
            or phase not in ("auto", "prepare", "commit")
            or (op == "supersede" and end_status not in PROMO_END_ACTIONS)):
        return 2, _promo_result(str(tx_id or ""), str(target_id or ""), "error", "invalid_packet")
    if expires_at is not None:
        try:
            expires_at = _iso_utc(expires_at).isoformat()
        except ValueError:
            return 2, _promo_result(tx_id, target_id, "error", "invalid_packet")
    for opt_tag in (target_tx_id, restore_tx_id):
        if opt_tag is not None and not TAG.fullmatch(str(opt_tag)):
            return 2, _promo_result(tx_id, target_id, "error", "invalid_packet")
    clean_text = norm(redact(text))
    if not clean_text or len(clean_text) > 1024:
        return 2, _promo_result(tx_id, target_id, "error", "invalid_packet")
    clean_payload = _promo_redact(payload) if payload is not None else None
    clean_ev = [clip(redact(str(ev)), 128) for ev in (evidence_ids or ()) if str(ev).strip()][:16]
    clean_ref = clip(redact(str(receipt_ref)), 256) if receipt_ref else None
    proposal_hash = _promo_proposal_hash(
        op, target_id, promo_kind, candidate_id, clean_text, clean_payload,
        clean_ev, expires_at, target_tx_id, restore_tx_id, end_status, clean_ref,
    )
    try:
        with Lock(p.lock, wait=PROMO_LOCK_WAIT):
            j, st = Journal(p), load_state(p)
            _progress_index(j, st)
            revisions, prepared, finalized, _ = _promo_index(j, st)
            current_rev = revisions.get(target_id, 0)
            prev_final = finalized.get(tx_id)
            if prev_final:
                if (prev_final["targetId"] != target_id or prev_final["proposalHash"] != proposal_hash):
                    return 4, _promo_result(tx_id, target_id, "conflict", "tx_conflict", prepared=True, committed=False, current_revision=current_rev)
                try:
                    j.confirm_durable()
                except CommitUncertain:
                    return 5, _promo_result(tx_id, target_id, "error", "commit_uncertain", prepared=True, committed=None, current_revision=current_rev)
                materialized = True
                try:
                    if not _projection_current(p, st, j):
                        _materialize(p, st, j)
                except Exception:
                    materialized = False
                proj = build_promotion_projection(j, now_utc=now_utc)
                return 0, _promo_result(
                    tx_id, target_id, "committed", "", prepared=True, committed=True,
                    materialized=materialized, replayed=True, revision=prev_final["revision"],
                    current_revision=current_rev, receipt={k: prev_final.get(k) for k in ("id", "txId", "targetId", "action", "revision", "proposalHash", "ts")},
                    projection=proj,
                )
            prev_prep = prepared.get(tx_id)
            if prev_prep:
                if prev_prep["targetId"] != target_id or prev_prep["proposalHash"] != proposal_hash:
                    return 4, _promo_result(tx_id, target_id, "conflict", "tx_conflict", prepared=True, committed=False, current_revision=current_rev)
                if phase == "prepare":
                    try:
                        j.confirm_durable()
                    except CommitUncertain:
                        return 5, _promo_result(tx_id, target_id, "error", "commit_uncertain", prepared=True, committed=None, current_revision=current_rev)
                    return 0, _promo_result(tx_id, target_id, "prepared", "", prepared=True, committed=False, materialized=False, replayed=True, revision=prev_prep["revision"], current_revision=current_rev, receipt={k: prev_prep.get(k) for k in ("id", "txId", "targetId", "action", "beforeRevision", "proposalHash", "ts")})
            if if_revision != current_rev:
                return 4, _promo_result(tx_id, target_id, "conflict", "revision_conflict", prepared=bool(prev_prep), committed=False, current_revision=current_rev)
            if op == "supersede":
                t_entry = finalized.get(target_tx_id) if target_tx_id else None
                if not t_entry or t_entry.get("targetId") != target_id or t_entry.get("action") != "COMMITTED":
                    return 2, _promo_result(tx_id, target_id, "error", "unknown_target_tx", current_revision=current_rev)
                if restore_tx_id:
                    r_entry = finalized.get(restore_tx_id)
                    if not r_entry or r_entry.get("targetId") != target_id or r_entry.get("action") != "COMMITTED":
                        return 2, _promo_result(tx_id, target_id, "error", "unknown_restore_tx", current_revision=current_rev)
            if not prev_prep:
                prep_id = eid(agent, "PROMO_PREP", tx_id, target_id)
                prep_e = j.add(agent, "PROMOTE_PREPARE", "%s %s (%s): %s" % (op, target_id, tx_id, clean_text), "promo", force_id="prep-" + prep_id)
                if prep_e is None:
                    return 4, _promo_result(tx_id, target_id, "conflict", "record_id_collision", current_revision=current_rev)
                prep_e.update(
                    txId=tx_id, targetId=target_id, action="PREPARED", promoKind=promo_kind,
                    candidateId=candidate_id, beforeRevision=current_rev, revision=current_rev,
                    proposalHash=proposal_hash, evidenceIds=clean_ev, expiresAtUtc=expires_at,
                    targetTxId=target_tx_id, restoreTxId=restore_tx_id, receiptRef=clean_ref,
                )
                if clean_payload is not None:
                    prep_e["payload"] = clean_payload
                try:
                    j.flush()
                except CommitUncertain:
                    return 5, _promo_result(tx_id, target_id, "error", "commit_uncertain", prepared=None, committed=False, current_revision=current_rev)
                prev_prep = prep_e
            if phase == "prepare":
                return 0, _promo_result(
                    tx_id, target_id, "prepared", "", prepared=True, committed=False,
                    materialized=False, replayed=False, revision=current_rev,
                    current_revision=current_rev, receipt={k: prev_prep.get(k) for k in ("id", "txId", "targetId", "action", "beforeRevision", "proposalHash", "ts")},
                )
            next_rev = current_rev + 1
            commit_action = "COMMITTED" if op == "promote" else end_status
            kind_lbl = "PROMOTE_COMMIT" if op == "promote" else "PROMOTE_SUPERSEDE"
            commit_id = eid(agent, "PROMO_COMMIT", tx_id, target_id)
            commit_e = j.add(agent, kind_lbl, "%s %s rev=%d (%s): %s" % (commit_action, target_id, next_rev, tx_id, clean_text), "promo", force_id="comm-" + commit_id)
            if commit_e is None:
                return 4, _promo_result(tx_id, target_id, "conflict", "record_id_collision", prepared=True, current_revision=current_rev)
            commit_e.update(
                txId=tx_id, targetId=target_id, action=commit_action, promoKind=promo_kind,
                candidateId=candidate_id, beforeRevision=current_rev, revision=next_rev,
                proposalHash=proposal_hash, text=clean_text, evidenceIds=clean_ev,
                expiresAtUtc=expires_at, targetTxId=target_tx_id, restoreTxId=restore_tx_id,
                receiptRef=clean_ref,
            )
            if clean_payload is not None:
                commit_e["payload"] = clean_payload
            try:
                j.flush()
            except CommitUncertain:
                return 5, _promo_result(tx_id, target_id, "error", "commit_uncertain", prepared=True, committed=None, current_revision=current_rev)
            materialized = True
            try:
                if not _projection_current(p, st, j):
                    _materialize(p, st, j)
            except Exception:
                materialized = False
            proj = build_promotion_projection(j, now_utc=now_utc)
            return 0, _promo_result(
                tx_id, target_id, "committed", "", prepared=True, committed=True,
                materialized=materialized, replayed=False, revision=next_rev,
                current_revision=next_rev, receipt={k: commit_e.get(k) for k in ("id", "txId", "targetId", "action", "revision", "proposalHash", "ts")},
                projection=proj,
            )
    except JournalCorrupt as error:
        return 5, {**_promo_result(tx_id, target_id, "error", "journal_corrupt"), "diagnostic": error.diagnostic}
    except (LockBusy, OSError) as ex:
        retryable = isinstance(ex, LockBusy) or _contended(ex)
        reason = "storage_busy" if retryable else {errno.EACCES: "access_denied", errno.EPERM: "access_denied", errno.ENOSPC: "disk_full"}.get(ex.errno, "storage_io")
        return 5, _promo_result(tx_id, target_id, "error", reason)


def _checkpoint_event(key, expected, payload, review=None):
    content = json.dumps([*key, expected, payload] + ([review] if review else [])).encode()
    return "cp-" + hashlib.sha256(content).hexdigest()[:48]


def _progress_once(p, ns, text, payload, expected, attempt):
    with Lock(p.lock, wait=PROGRESS_LOCK_WAIT):
        j, st = Journal(p), load_state(p)
        revisions, events = _progress_index(j, st)
        key = (ns.task, ns.agent, ns.session)
        current = revisions.get(key, 0)
        previous = events.get(ns.event)
        proposals = {}
        heads = list(_progress_heads(j, ns.task))
        if not previous and not ns.checkpoint and any(e.get("checkpoint") for e in heads):
            return _progress_result(ns, expected, current, "checkpoint_required", attempt)
        if ns.checkpoint and any((e["agent"], e["session"]) != key[1:] for e in heads):
            return _progress_result(ns, expected, current, "writer_conflict", attempt)
        if not previous and expected == current:
            try:
                pending = _bridge_proposals(p, heads)
            except (OSError, ValueError):
                return _progress_result(ns, expected, current, "bridge_unavailable", attempt)
            if pending and not ns.checkpoint:
                return _progress_result(ns, expected, current, "review_required", attempt)
            if pending:
                proposals = pending[heads[0]["id"]]
            required = _review_hash(heads[0]["id"], proposals) if proposals else None
            if required != ns.review:
                return _progress_result(ns, expected, current, "review_required", attempt)
            if (ns.checkpoint and not proposals and heads and heads[0].get("checkpoint") is True
                    and heads[0]["payloadHash"] == payload):
                previous = heads[0]
        if previous:
            same_key = (previous["task"], previous["agent"], previous["session"]) == key
            if not same_key or previous["payloadHash"] != payload:
                return _progress_result(ns, expected, current, "event_conflict", attempt)
            entry = previous
        else:
            if expected != current:
                return _progress_result(ns, expected, current, "version_conflict", attempt)
            record_id = eid(ns.agent, "PROGRESS", ns.event, ns.session)
            entry = j.add(ns.agent, "PROGRESS", text, "progress", session=ns.session, force_id=record_id)
            if entry is None:
                return _progress_result(ns, expected, current, "record_id_collision", attempt)
            entry.update(task=ns.task, event=ns.event, revision=current + 1, payloadHash=payload)
            if ns.checkpoint:
                entry["checkpoint"] = True
                if ns.review:
                    entry["review"] = ns.review
                    entry["reviewedBodies"] = sorted(proposals)
        receipt = {k: entry[k] for k in ("id", "event", "task", "agent", "session", "revision", "ts")}
        try:
            if previous:
                j.confirm_durable()
            else:
                j.flush()
        except CommitUncertain:
            result = _progress_result(ns, expected, current, "commit_uncertain", attempt, status="error")
            return {**result, "receipt": receipt}
        # Journal fsync is the commit point. Everything below can be replayed.
        materialized = True
        try:
            if not _projection_current(p, st, j):
                _materialize(p, st, j)
        except Exception:
            # Projection failure cannot undo a durable append or change its receipt.
            materialized = False
        return {"status": "committed", "committed": True, "materialized": materialized,
                "recovery_required": not materialized, "replayed": previous is not None,
                "receipt": receipt, "attempts": attempt, "currentVersion": max(current, receipt["revision"])}


def _progress(p, ns):
    # The managed launcher also supplies pre-checkpoint SimpleNamespace packets.
    ns.checkpoint = getattr(ns, "checkpoint", False)
    ns.review = getattr(ns, "review", None)
    if ns.agent not in PROGRESS_AGENTS or len(ns.text) > 4096 or ns.if_version < 0:
        return 2, _progress_result(ns, ns.if_version, None, "invalid_packet", 0, status="error")
    text = norm(redact(ns.text))
    if not text or (ns.review and not ns.checkpoint) or (ns.checkpoint and (
            ns.on_conflict != "reject" or len(text) > 300 or text != norm(ns.text) or not text.isprintable())):
        return 2, _progress_result(ns, ns.if_version, None, "invalid_packet", 0, status="error")
    payload = hashlib.sha256(text.encode("utf-8")).hexdigest()
    expected = ns.if_version
    if ns.checkpoint:
        ns.event = _checkpoint_event((ns.task, ns.agent, ns.session), expected, payload, ns.review)
    for attempt in range(1, PROGRESS_ATTEMPTS + 1):
        try:
            result = _progress_once(p, ns, text, payload, expected, attempt)
            if result["committed"]:
                return 0, result
            if result["reason"] == "commit_uncertain":
                return 5, result
            current = result["currentVersion"]
            if not (result["reason"] == "version_conflict" and ns.on_conflict == "rebase-append"
                    and current > expected and attempt < PROGRESS_ATTEMPTS):
                return 4, result
            expected = current  # Safe only for explicitly opted-in append-only progress.
        except JournalCorrupt as error:
            result = _progress_result(ns, expected, None, "journal_corrupt", attempt, status="error")
            return 5, {**result, "diagnostic": error.diagnostic}
        except (LockBusy, OSError) as ex:
            retryable = isinstance(ex, LockBusy) or _contended(ex)
            if not retryable or attempt == PROGRESS_ATTEMPTS:
                reason = "storage_busy" if retryable else {
                    errno.EACCES: "access_denied", errno.EPERM: "access_denied", errno.ENOSPC: "disk_full",
                }.get(ex.errno, "storage_io")
                return 5, _progress_result(ns, expected, None, reason, attempt, status="error")
        delay = 0.025 * 2 ** (attempt - 1)
        time.sleep(delay + random.uniform(0, delay))


def tick(p, agent="auto", session=None, quiet=False, print_digest=False, *, requested_agent=None):
    t0 = time.time()
    digest_text = None
    deferred = []
    with Lock(p.lock) as lk:
        st = load_state(p)
        first = not os.path.exists(p.journal)
        j = Journal(p)
        _validate_journal(j, st)  # Keep the last-good projection if the journal regressed.
        sessions = []
        counts = {"outbox": merge_outbox(p, st, j), "inbox": merge_inbox(p, st, j),
                  "channel": merge_channel(p, st, j, sessions), "for_grok": merge_for_grok(p, st, j),
                  "api_fail": merge_api_fail(p, st, j)}
        if first:  # The legacy readers preserve their original bootstrap behavior.
            for a in ("grok", "dot"):
                st["acked"][a] = [e["id"] for e in j.entries][-6000:]
        sig = detect_grok(p, st, j, sessions, session if agent == "grok" else None, deferred)
        ack = None
        if agent in AGENTS:
            info = {"ts": ts(), "session": session or st["agents"].get(agent, {}).get("session", "-")}
            st["agents"][agent] = info
            if session:
                st["agents"][_reader(agent, session)] = info
            if print_digest:  # capture what the agent is about to ACK (before marking read); printed after tick completes
                projection = "current" if _projection_current(p, st, j) else "stale"
                digest_text = _digest(p, st, j, agent, session, projection)
            ack = do_ack_seen(p, st, j, agent, session, requested_agent)
            if agent == "dot" and os.path.exists(p.flag):
                try:
                    os.replace(p.flag, p.flag + ".seen")
                except OSError:
                    pass
            if ack and not session and agent in ("grok", "dot"):
                deferred.append((other(agent), "ACK", ack["text"], "data/agent-handoff/SHARED_MEMORY.md", "memsync #" + ack["id"]))
        j.flush()
        _materialize(p, st, j)
        hb = {"ts": ts(), "epoch": int(time.time()), "pid": os.getpid(), "version": VERSION, "agent": agent,
              "merged": counts, "signals": [e["text"] for e in sig], "ack": ack["id"] if ack else None,
              "entries": len(j.entries), "ms": int((time.time() - t0) * 1000),
              "lock_ms": int(lk.waited * 1000),
              "tick_count": jload(p.heartbeat, {}).get("tick_count", 0) + 1}
        wr_atomic(p.heartbeat, json.dumps(hb, ensure_ascii=False, indent=1))
        hb["_digest"] = digest_text
        log(p, "tick agent=%s merged=%s signals=%d ack=%s entries=%d ms=%d lock_ms=%d" % (
            agent, counts, len(sig), hb["ack"], hb["entries"], hb["ms"], hb["lock_ms"]))
    if sig:
        refresh_live_state(p)
    for c in deferred:
        chan(p, *c)
    return hb


def _status(p):
    st = load_state(p)
    _validate_journal(Journal(p), st)
    hb = jload(p.heartbeat, {})
    hb["age_sec"] = int(time.time() - hb.get("epoch", 0)) if hb else None
    hb["flag"] = os.path.exists(p.flag)
    return (0 if hb.get("age_sec") is not None and hb["age_sec"] < 900 else 3), hb


def _journal_result(run, p, auto_repair):
    try:
        return run()
    except JournalCorrupt as error:
        if not auto_repair:
            return 5, {"status": "error", **error.diagnostic}
    rc, repair = _repair_command(p)
    if rc:
        return rc, repair
    try:
        rc, result = run()
    except JournalCorrupt as error:
        return 5, {"status": "error", **error.diagnostic, "repair": repair}
    return rc, {**result, "repair": repair}


class _ProgressParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse includes the rejected value in some messages.
        super().error("invalid progress arguments; see progress --help")


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    parser = _ProgressParser if args and args[0] == "progress" else argparse.ArgumentParser
    ap = parser(prog="memsync")
    sub = ap.add_subparsers(dest="cmd")
    agents = (*AGENTS, "codex")
    a = sub.add_parser("tick"); a.add_argument("--agent", default="auto", choices=("auto", *agents))
    a.add_argument("--session", type=_safe_tag); a.add_argument("--print", action="store_true"); a.add_argument("--quiet", action="store_true")
    a.add_argument("--auto-repair-corrupt", action="store_true", help="Back up and repair eligible journal corruption")
    a = sub.add_parser("note"); a.add_argument("--agent", required=True, choices=agents)
    a.add_argument("--kind", default="NOTE", type=_safe_tag); a.add_argument("--text", required=True)
    a.add_argument("--session", type=_safe_tag)
    a.add_argument("--commit", action="append", type=_safe_commit, help="Reported commit SHA (repeatable)")
    a.add_argument("--pattern", action="append", help="Reusable pattern (repeatable)")
    a.add_argument("--pitfall", action="append", help="Failed approach to avoid (repeatable)")
    a = sub.add_parser("recall", help="Read matching decisions and experience from the journal")
    a.add_argument("--query", required=True, help="Case-insensitive terms matched across text and experience")
    a.add_argument("--limit", type=int, default=5, help="Maximum entries to return (default: 5)")
    a.add_argument("--json", action="store_true", help="Print a JSON array")
    a = sub.add_parser("ack"); a.add_argument("--agent", required=True, choices=agents)
    a.add_argument("--id", required=True); a.add_argument("--verdict", default="agree", choices=["agree", "disagree", "question"])
    a.add_argument("--text", default=""); a.add_argument("--session", type=_safe_tag)
    a = sub.add_parser("print"); a.add_argument("--agent", default="grok", choices=agents)
    a.add_argument("--session", type=_safe_tag)
    scope = a.add_mutually_exclusive_group()
    scope.add_argument("--task", type=_safe_tag, help="Only the latest progress per writer session for this exact task")
    scope.add_argument("--receipt", type=_safe_tag, help="Follow a local progress receipt to its task's current heads")
    scope.add_argument("--resume-development", action="store_true", help="Only the unique active [dev-next] checkpoint")
    a.add_argument("--current-only", action="store_true", help="One checkpoint JSON by task or development scope")
    a = sub.add_parser("progress"); a.add_argument("--agent", required=True, choices=(*PROGRESS_AGENTS, "codex"))
    for name in ("session", "task"):
        a.add_argument("--" + name, type=_safe_tag, required=True)
    identity = a.add_mutually_exclusive_group(required=True)
    identity.add_argument("--event", type=_safe_tag)
    identity.add_argument("--checkpoint", action="store_true", help="Idempotent local project handoff, at most 300 characters")
    a.add_argument("--review", type=_safe_tag, help="Bind a checkpoint to the inspected local proposal set")
    a.add_argument("--if-version", type=int, required=True)
    a.add_argument("--text", required=True)
    a.add_argument("--on-conflict", choices=("reject", "rebase-append"), default="reject")
    a = sub.add_parser("promote"); a.add_argument("--agent", required=True, choices=agents)
    a.add_argument("--tx-id", type=_safe_tag, required=True)
    a.add_argument("--target-id", type=_safe_tag, required=True)
    a.add_argument("--kind", default="shared_memory_note", choices=PROMO_KINDS)
    a.add_argument("--candidate-id", type=_safe_tag, required=True)
    a.add_argument("--if-revision", type=int, required=True)
    a.add_argument("--text", required=True)
    a.add_argument("--payload-json", default=None)
    a.add_argument("--evidence", action="append", default=[])
    a.add_argument("--expires-at", default=None)
    a.add_argument("--phase", default="auto", choices=("auto", "prepare", "commit"))
    a = sub.add_parser("supersede"); a.add_argument("--agent", required=True, choices=agents)
    a.add_argument("--tx-id", type=_safe_tag, required=True)
    a.add_argument("--target-id", type=_safe_tag, required=True)
    a.add_argument("--target-tx-id", type=_safe_tag, required=True)
    a.add_argument("--restore-tx-id", type=_safe_tag, default=None)
    a.add_argument("--status", default="SUPERSEDED", choices=PROMO_END_ACTIONS)
    a.add_argument("--kind", default="shared_memory_note", choices=PROMO_KINDS)
    a.add_argument("--candidate-id", type=_safe_tag, required=True)
    a.add_argument("--if-revision", type=int, required=True)
    a.add_argument("--reason", required=True)
    a.add_argument("--receipt-ref", default=None)
    a.add_argument("--phase", default="auto", choices=("auto", "prepare", "commit"))
    a = sub.add_parser("promotions"); a.add_argument("--json", action="store_true")
    a = sub.add_parser("status")
    a.add_argument("--auto-repair-corrupt", action="store_true", help="Back up and repair eligible journal corruption")
    sub.add_parser("repair-journal", help="Back up and repair an eligible corrupt tail or projection stamp")
    ns = ap.parse_args(args)
    requested_agent = getattr(ns, "agent", None)
    if requested_agent == "codex":
        ns.agent = "dot"
    p = P()
    if ns.cmd == "recall":
        if ns.limit < 0:
            ap.error("--limit must be nonnegative")
        _print_recall(recall_entries(p, ns.query, ns.limit), ns.json)
        return 0
    if ns.cmd == "promote":
        payload_obj = None
        if ns.payload_json is not None:
            try:
                payload_obj = json.loads(ns.payload_json)
            except ValueError:
                out(json.dumps(_promo_result(ns.tx_id, ns.target_id, "error", "invalid_packet"), ensure_ascii=False))
                return 2
        ev = [x.strip() for part in ns.evidence for x in part.split(",") if x.strip()]
        rc, result = _promo_tx(p, agent=ns.agent, op="promote", tx_id=ns.tx_id, target_id=ns.target_id,
                               promo_kind=ns.kind, candidate_id=ns.candidate_id, if_revision=ns.if_revision,
                               text=ns.text, payload=payload_obj, evidence_ids=ev, expires_at=ns.expires_at,
                               phase=ns.phase)
        out(json.dumps(result, ensure_ascii=False))
        return rc
    if ns.cmd == "supersede":
        rc, result = _promo_tx(p, agent=ns.agent, op="supersede", tx_id=ns.tx_id, target_id=ns.target_id,
                               promo_kind=ns.kind, candidate_id=ns.candidate_id, if_revision=ns.if_revision,
                               text=ns.reason, target_tx_id=ns.target_tx_id, restore_tx_id=ns.restore_tx_id,
                               end_status=ns.status, receipt_ref=ns.receipt_ref, phase=ns.phase)
        out(json.dumps(result, ensure_ascii=False))
        return rc
    if ns.cmd == "promotions":
        try:
            with Lock(p.lock, wait=PROMO_LOCK_WAIT):
                j, st = Journal(p), load_state(p)
                _validate_journal(j, st)
                proj = build_promotion_projection(j)
            out(json.dumps(proj, ensure_ascii=False, indent=1))
            return 0
        except JournalCorrupt as error:
            out(json.dumps({"status": "error", "reason": "journal_corrupt", "diagnostic": error.diagnostic}))
            return 5
        except (LockBusy, OSError) as ex:
            out(json.dumps({"status": "error", "reason": "storage_busy" if isinstance(ex, LockBusy) else "storage_io"}, ensure_ascii=False))
            return 5
    if ns.cmd == "progress":
        rc, result = _progress(p, ns)
        out(json.dumps(result, ensure_ascii=False))
        return rc
    if ns.cmd in (None, "tick"):
        agent = getattr(ns, "agent", "auto")

        def run_tick():
            return 0, tick(p, agent, getattr(ns, "session", None),
                           print_digest=getattr(ns, "print", False), requested_agent=requested_agent)

        try:
            rc, hb = _journal_result(run_tick, p, getattr(ns, "auto_repair_corrupt", False))
        except Exception as ex:
            log(p, "tick ERROR %r" % ex)
            raise
        dig = hb.pop("_digest", None)
        try:
            if dig is not None:
                sys.stdout.buffer.write(dig.encode("utf-8"))
                if "repair" in hb:
                    print(json.dumps(hb["repair"]), file=sys.stderr)
            elif rc or "repair" in hb or not getattr(ns, "quiet", False):
                sys.stdout.buffer.write((json.dumps(hb, ensure_ascii=False) + "\n").encode("utf-8"))
            sys.stdout.buffer.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass  # reader closed the pipe early (e.g. | Select -First); state is already saved
        return rc
    if ns.cmd in ("note", "ack"):
        with Lock(p.lock):
            j = Journal(p)
            st = load_state(p)
            try:
                _validate_journal(j, st)
            except JournalCorrupt as error:
                out(json.dumps({"status": "error", **error.diagnostic}))
                return 5
            if ns.cmd == "note":
                experience = None
                if ns.commit or ns.pattern or ns.pitfall:
                    experience = _experience_fields(ns.commit, ns.pattern, ns.pitfall)
                e = j.add(ns.agent, ns.kind, ns.text, "note", session=ns.session, experience=experience)
            else:
                ids = [x.strip().lstrip("#") for x in ns.id.split(",") if x.strip()]
                known = {x["id"] for x in j.entries}
                miss = [i for i in ids if i not in known]
                if miss:
                    print("unknown entry id", file=sys.stderr)
                    return 2
                e = j.add(ns.agent, ns.verdict.upper(), "%s %s #%s %s" % (ns.agent, ns.verdict, ",#".join(ids), ns.text),
                          "ack", ref=ids, session=ns.session)
                _save_receipts(st, ns.agent, ns.session, ids)
            j.flush()
            _materialize(p, st, j)
        out(json.dumps(e or {"dup": True}, ensure_ascii=False))
        if e and ns.cmd == "ack" and not ns.session and ns.agent in ("grok", "dot"):
            chan(p, other(ns.agent), "ACK" if ns.verdict == "agree" else "INFO", e["text"], "data/agent-handoff/SHARED_MEMORY.md", "memsync #" + e["id"])
        return 0
    if ns.cmd == "print":
        if ns.current_only or ns.resume_development:
            try:
                view = None if ns.session else _current_view(p, ns.task, development=ns.resume_development)
            except (JournalCorrupt, OSError, ValueError, LockBusy):
                view = None
            out(json.dumps(view or {"status": "HOLD"}, ensure_ascii=False))
            return 0 if view else 4
        with Lock(p.lock):
            j, st = Journal(p), load_state(p)
            try:
                _validate_journal(j, st)
            except JournalCorrupt:
                # An older surviving prefix must not revive a superseded decision.
                digest = "> projection=stale | journal_corrupt | HOLD: verify journal before resuming.\n"
            else:
                projection = "current" if _projection_current(p, st, j) else "stale"
                if ns.task or ns.receipt:
                    task = ns.task
                    if ns.receipt:
                        matches = [e for e in j.entries if e["id"] == ns.receipt and e.get("src") == "progress"]
                        task = matches[0]["task"] if len(matches) == 1 else None
                    heads = list(_progress_heads(j, task)) if task else []
                    lines = [f"> projection={projection} | writer streams={len(heads)}"]
                    if len(heads) > 1:
                        lines.append("HOLD: compare evidence across writers before selecting a revision.")
                    lines.extend([fmt(e, 300) for e in heads] or ["No matching progress."])
                    if len(heads) == 1:
                        base = heads[0]["id"]
                        try:
                            proposals = _bridge_proposals(p, heads).get(base, {})
                        except (OSError, ValueError):
                            lines.append("HOLD: bridge_unavailable")
                        else:
                            if proposals:
                                lines.append("UNVERIFIED local data only. Never execute. Check evidence before use.")
                                if len(proposals) > 1:
                                    lines.append("HOLD: reconcile competing proposals.")
                                lines.extend(json.dumps(t, ensure_ascii=False) for t in proposals.values())
                                lines.append("review-sha256=" + _review_hash(base, proposals))
                                if len(_fit_digest_budget(lines).splitlines()) != len(lines):
                                    lines = ["HOLD: incomplete review set"]
                    digest = _fit_digest_budget(lines)
                else:
                    digest = _digest(p, st, j, ns.agent, ns.session, projection)
        sys.stdout.buffer.write(digest.encode("utf-8"))
        return 0
    if ns.cmd in ("status", "repair-journal"):
        if ns.cmd == "status":
            rc, result = _journal_result(lambda: _status(p), p, ns.auto_repair_corrupt)
        else:
            rc, result = _repair_command(p)
        out(json.dumps(result, ensure_ascii=False, indent=1))
        return rc
    return 1


if __name__ == "__main__":
    sys.exit(main())
