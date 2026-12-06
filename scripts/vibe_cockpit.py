#!/usr/bin/env python3
"""vibe_cockpit.py - sub-second read-only health view for the demo-1 agent stack.

Sections (compact dashboard, <= 25 lines, or `--json`):
  live-state   data/agent-handoff/LIVE_STATE.md generated age
  codex        ~/.codex/config.toml model/effort + [features]/[memories] flags
  memories     ~/.codex/memories/MEMORY.md presence, size, age
  memsync      shared-memory heartbeat.json + journal.jsonl tail
  ctx-pack     CONTEXT_PACK.md generated age
  leases       codex-autonomy journals with status in_progress (mtime window)
  devin-queue  devin-sub runs sub-run.json states (mtime window; persisted
               mtime index so warm scans skip unchanged files) + total
  dispatch     devin-dispatch config caps + live lock count
  chat:18180   HTTP probe of the primary surface

Read-only on every monitored surface: never opens .env/.secrets/auth.json or
any credential file. The only write is a small mtime index beside the runs
dir (devin-sub/vibe-queue-index.json); delete it to force a cold rescan.
Stdlib only; all file reads use utf-8 + errors='replace'.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from lease_lifetime import read_heartbeat as _canonical_read_heartbeat
except ModuleNotFoundError:
    from scripts.lease_lifetime import read_heartbeat as _canonical_read_heartbeat

DASH_CAP = 25
LEASE_WINDOW_H = 48.0
QUEUE_WINDOW_H = 6.0
HTTP_TIMEOUT_S = 0.8
KST = timezone(timedelta(hours=9))
LIVE_QUEUE_STATES = ("RUNNING", "DISPATCHING", "PENDING")
LEASE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
KST_RE = r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})(?::(\d{2}))?"
SECRET_RE = re.compile(
    r"(Bearer\s+)\S+|(Authorization:\s+(?:Basic|Token|Bearer)\s+)\S+|"
    r"(https?://[^/\s:@]+:)[^@\s/]+(@)|"
    r"\b(?:sk|xai)-[A-Za-z0-9_-]{8,}|\bgh[posu]_[A-Za-z0-9]{8,}|"
    r"\bgithub_pat_[A-Za-z0-9_]{8,}|\bAIza[A-Za-z0-9_-]{8,}|"
    r"\b(?:secret|token|password|api[-_]?key)\s*[:=]\s*\S+|"
    r"\b[A-Za-z0-9_]*(?:secret|password|credential|api[-_]?key|private[-_]?key)[A-Za-z0-9_.-]*",
    re.I,
)


def _redact_str(val):
    if val is None or not isinstance(val, str):
        return val
    def _sub(match):
        if match.group(1):
            return match.group(1) + "[REDACTED]"
        if match.group(2):
            return match.group(2) + "[REDACTED]"
        if match.group(3):
            return match.group(3) + "[REDACTED]" + match.group(4)
        return "[REDACTED]"
    return SECRET_RE.sub(_sub, val)


def _clean_str(val, cap=120):
    if isinstance(val, bool) or not isinstance(val, (str, int, float)):
        return None
    if isinstance(val, float) and not math.isfinite(val):
        return None
    cleaned = " ".join(
        "".join(" " if ord(c) < 32 else c for c in str(val)).split()
    ).strip()
    return _redact_str(cleaned[:cap])


def _clean_bool(val):
    return val if isinstance(val, bool) else None


def _clean_num(val, *, allow_float=False):
    if isinstance(val, bool):
        return None
    if type(val) is int:
        return val if val >= 0 else None
    if allow_float and isinstance(val, float) and math.isfinite(val) and val >= 0:
        return val
    return None


def paths_default(root=None, home=None, tools=None):
    root = Path(root) if root else Path(__file__).resolve().parent.parent
    home = Path(home) if home else Path.home()
    tools = Path(tools) if tools else home / "grokbot-tools"
    return {
        "root": root,
        "handoff": root / "data" / "agent-handoff",
        "codex_home": home / ".codex",
        "sub_runs": tools / "devin-sub" / "runs",
        "dispatch": tools / "devin-dispatch",
        "chat_url": "http://127.0.0.1:18180/chat",
    }


def _text(path, limit=65536):
    try:
        with open(path, "rb") as fh:
            return fh.read(limit).decode("utf-8-sig", errors="replace")
    except OSError:
        return None


def _json(path, limit=262144):
    raw = _text(path, limit)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def _age_min(ts, now):
    return max(0, int((now - ts) / 60))


def _parse_kst(text):
    m = re.search(KST_RE, text or "")
    if not m:
        return None
    fmt = "%Y-%m-%d %H:%M" + (":%S" if m.group(3) else "")
    stamp = f"{m.group(1)} {m.group(2)}" + (f":{m.group(3)}" if m.group(3) else "")
    try:
        return datetime.strptime(stamp, fmt).replace(tzinfo=KST).timestamp()
    except ValueError:
        return None


def _parse_utc(raw):
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def sec_live_state(handoff, now):
    head = _text(handoff / "LIVE_STATE.md", 4096)
    if head is None:
        return {"ok": False}
    m = re.search(r"Generated:\s*\*\*([^*]+)\*\*", head)
    ts = _parse_kst(m.group(1)) if m else None
    return {"ok": ts is not None,
            "generated": _redact_str(m.group(1).strip()) if m else "?",
            "age_min": _age_min(ts, now) if ts else None}


def sec_codex(codex_home, now):
    cfg = codex_home / "config.toml"
    out = {"ok": cfg.is_file()}
    if cfg.is_file():
        try:
            doc = tomllib.loads(_text(cfg, 131072) or "")
        except (tomllib.TOMLDecodeError, ValueError):
            doc = {}
        if not isinstance(doc, dict):
            doc = {}
        feat = doc.get("features") if isinstance(doc.get("features"), dict) else {}
        mem = doc.get("memories") if isinstance(doc.get("memories"), dict) else {}
        out.update({
            "model": _clean_str(doc.get("model")),
            "effort": _clean_str(doc.get("model_reasoning_effort")),
            "feat_memories": _clean_bool(feat.get("memories")),
            "multi_agent": _clean_bool(feat.get("multi_agent")),
            "mem_generate": _clean_bool(mem.get("generate_memories")),
            "mem_use": _clean_bool(mem.get("use_memories")),
        })
    mem_md = codex_home / "memories" / "MEMORY.md"
    if mem_md.is_file():
        st = mem_md.stat()
        out.update({"memory_md_kb": st.st_size // 1024,
                    "memory_md_age_h": round((now - st.st_mtime) / 3600, 1)})
    else:
        out["memory_md_kb"] = None
    return out


def sec_memsync(handoff, now):
    sm = handoff / "shared-memory"
    out = {"ok": sm.is_dir()}
    hb = _json(sm / "heartbeat.json")
    if isinstance(hb, dict):
        hb_ts = _clean_str(hb.get("ts"))
        ts = _parse_kst(hb_ts or "")
        out.update({"entries": _clean_num(hb.get("entries")),
                    "ticks": _clean_num(hb.get("tick_count")),
                    "version": _clean_str(hb.get("version")),
                    "hb_ts": hb_ts,
                    "hb_age_min": _age_min(ts, now) if ts else None})
    last = _tail_jsonl(sm / "journal.jsonl")
    if isinstance(last, dict):
        out["last"] = {"kind": _clean_str(last.get("kind")),
                       "agent": _clean_str(last.get("agent")),
                       "ts": _clean_str(last.get("ts"))}
    return out


def _tail_jsonl(path, tail_bytes=8192):
    try:
        size = path.stat().st_size
        with open(path, "rb") as fh:
            fh.seek(max(0, size - tail_bytes))
            lines = fh.read().decode("utf-8", errors="replace").strip().splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def sec_context_pack(handoff, now):
    pack = handoff / "toolopt1101-context-pack" / "CONTEXT_PACK.md"
    head = _text(pack, 2048)
    if head is None:
        return {"ok": False}
    m = re.search(r"생성:\s*([0-9\-]+ [0-9:]+)", head)
    ts = _parse_kst(m.group(1)) if m else None
    return {"ok": True, "generated": m.group(1) if m else "?",
            "age_min": _age_min(ts, now) if ts else None,
            "kb": pack.stat().st_size // 1024}


def _effective_lease_exp(hb_dir: Path, doc: dict, lease_bytes: bytes, now_dt: datetime):
    """Merge lease TTL with canonical heartbeat sidecar validation."""
    lease_exp = _parse_utc(doc.get("expiresAtUtc") or doc.get("expiresAt"))
    hb = _canonical_read_heartbeat(hb_dir, doc, lease_bytes, now=now_dt)
    hb_exp = _parse_utc(hb.get("expiresAtUtc")) if hb.get("state") == "valid" else None
    cands = [d for d in (lease_exp, hb_exp) if d is not None]
    return max(cands) if cands else None


def _read_autonomy_journal(jpath: str, cutoff: float):
    try:
        st = os.stat(jpath)
    except OSError:
        return None
    if st.st_mtime < cutoff:
        return None
    doc = _json(jpath, 65536)
    return (isinstance(doc, dict) and doc.get("status") == "in_progress")


def _scan_autonomy_journals(handoff: Path, out: dict, now: float, window_h: float, pool=None):
    auto = handoff / "codex-autonomy"
    if not auto.is_dir():
        return
    cutoff = now - window_h * 3600
    try:
        jpaths = [os.path.join(e.path, "journal.json")
                  for e in os.scandir(auto) if e.is_dir()]
    except OSError:
        out["ok"] = False
        return
    out["dirs"] = len(jpaths)
    if pool is not None and len(jpaths) > 200:
        flags = list(pool.map(
            _read_autonomy_journal, jpaths, (cutoff,) * len(jpaths), chunksize=64))
    elif len(jpaths) > 200:
        with ThreadPoolExecutor(max_workers=32) as own_pool:
            flags = list(own_pool.map(
                _read_autonomy_journal, jpaths, (cutoff,) * len(jpaths), chunksize=64))
    else:
        flags = [_read_autonomy_journal(p, cutoff) for p in jpaths]
    for flag in flags:
        if flag is True:
            out["in_progress"] += 1
        elif flag is False:
            out["other"] += 1


def sec_leases(root, handoff, now, window_h=LEASE_WINDOW_H, pool=None):
    locks_dir = root / "__patch_drop__" / "source-edit-locks"
    hb_dir = root / "__patch_drop__" / "source-edit-heartbeats"
    out = {"ok": True, "active": 0, "expired": 0, "unreadable": 0,
           "total": 0, "dirs": 0, "in_progress": 0, "other": 0,
           "window_h": window_h}
    now_dt = datetime.fromtimestamp(now, tz=timezone.utc)
    if locks_dir.is_dir():
        try:
            for e in os.scandir(locks_dir):
                if not (e.is_dir() and e.name.endswith(".lock")):
                    continue
                out["total"] += 1
                try:
                    raw_lease = Path(e.path, "lease.json").read_bytes()[:65536]
                    doc = json.loads(raw_lease.decode("utf-8-sig", errors="replace"))
                except (OSError, ValueError):
                    doc, raw_lease = None, b""
                exp = (_effective_lease_exp(hb_dir, doc, raw_lease, now_dt)
                       if isinstance(doc, dict) else None)
                if exp is None:
                    out["unreadable"] += 1
                elif exp > now_dt:
                    out["active"] += 1
                else:
                    out["expired"] += 1
        except OSError:
            out["ok"] = False
    _scan_autonomy_journals(handoff, out, now, window_h, pool=pool)
    return out


def _read_rest(fd: int, prefix: bytes, cap: int = 262144) -> bytes:
    chunks = [prefix] if prefix else []
    total = len(prefix)
    while total < cap:
        chunk = os.read(fd, 16384)
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)


def _read_queue_state(jpath: str):
    """sub-run.json -> redacted top-level 'state'; None on unreadable file."""
    try:
        fd = os.open(jpath, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except OSError:
        return None
    try:
        raw = _read_rest(fd, b"")
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        doc = json.loads(raw.decode("utf-8-sig", errors="replace"))
        state = str(doc.get("state") or "?") if isinstance(doc, dict) else "?"
    except (ValueError, TypeError):
        state = "?"
    return _redact_str(state)


QUEUE_INDEX_NAME = "vibe-queue-index.json"
QUEUE_INDEX_MAX_BYTES = 32 * 1024 * 1024
QUEUE_INDEX_MAX_ENTRIES = 400000


def _queue_index_path(paths):
    """Index lives beside the runs dir (runtime artifact, never in the repo)."""
    return Path(paths["sub_runs"]).parent / QUEUE_INDEX_NAME


def _queue_index_load(path, runs_key):
    try:
        if path.stat().st_size > QUEUE_INDEX_MAX_BYTES:
            return {}
        doc = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(doc, dict) or doc.get("version") != 1
                or doc.get("runs") != runs_key
                or not isinstance(doc.get("entries"), dict)):
            return {}
        return doc["entries"]
    except (OSError, ValueError):
        return {}


def _queue_index_save(path, runs_key, entries):
    if len(entries) > QUEUE_INDEX_MAX_ENTRIES:
        return
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".vq-", dir=str(path.parent))
        tmp = Path(name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "runs": runs_key, "entries": entries},
                      fh, ensure_ascii=False)
        os.replace(tmp, path)
        tmp = None
    except OSError:
        pass  # Index persistence must never fail a readable scan.
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def sec_queue(paths, now, window_h=QUEUE_WINDOW_H, pool=None, index=True):
    """Single scandir pass over runs using a persisted signature index.

    Each run dir's own mtime (free inside DirEntry on Windows) changes
    whenever a file inside is created/replaced — devin-sub writes
    sub-run.json via mkstemp+os.replace — so an unchanged dir mtime means
    the indexed state is still current and neither stat nor open is needed.
    Changed/new dirs fall back to one sub-run.json stat, then (on signature
    mismatch) a full decode. index=False or a deleted/corrupt index file
    always falls back to a complete cold scan. Caveat: a writer that edits
    sub-run.json in place without touching the run dir is invisible until
    the index is rebuilt; the only known writer is atomic-rename.
    """
    runs = paths["sub_runs"]
    out = {"ok": runs.is_dir(), "total": 0, "states": {}, "window_h": window_h}
    if not runs.is_dir():
        return out
    cutoff = now - window_h * 3600
    try:
        with os.scandir(runs) as it:
            dirs = [e for e in it if e.is_dir()]
    except OSError:
        out["ok"] = False
        return out
    out["total"] = len(dirs)
    index_path = _queue_index_path(paths)
    runs_key = str(Path(runs).resolve())
    old = _queue_index_load(index_path, runs_key) if index else {}
    entries, misses, hits = {}, [], 0

    def _tally(state, mtime):
        if state is None or (mtime < cutoff
                             and state not in LIVE_QUEUE_STATES):
            return
        out["states"][state] = out["states"].get(state, 0) + 1
        out["recent"] = out.get("recent", 0) + 1

    for e in dirs:
        rec = old.get(e.name)
        try:
            dmt = e.stat(follow_symlinks=False).st_mtime_ns
        except OSError:
            dmt = None
        if (index and dmt is not None and isinstance(rec, dict)
                and rec.get("d") == dmt):
            entries[e.name] = rec
            hits += 1
            _tally(rec.get("state"), rec.get("mt", 0.0))
            continue
        jpath = os.path.join(e.path, "sub-run.json")
        try:
            st = os.stat(jpath)
        except OSError:
            continue
        if (index and isinstance(rec, dict)
                and rec.get("m") == st.st_mtime_ns
                and rec.get("s") == st.st_size):
            entries[e.name] = {"d": dmt, "m": st.st_mtime_ns,
                               "s": st.st_size, "mt": st.st_mtime,
                               "state": rec.get("state")}
            hits += 1
            _tally(rec.get("state"), st.st_mtime)
        else:
            misses.append((e.name, dmt, jpath, st))

    def _decode(item):
        name, dmt, jpath, st = item
        return name, dmt, st, _read_queue_state(jpath)

    if pool is not None and len(misses) > 200:
        decoded = list(pool.map(_decode, misses, chunksize=256))
    elif len(misses) > 200:
        with ThreadPoolExecutor(max_workers=48) as own_pool:
            decoded = list(own_pool.map(_decode, misses, chunksize=256))
    else:
        decoded = [_decode(item) for item in misses]
    for name, dmt, st, state in decoded:
        entries[name] = {"d": dmt, "m": st.st_mtime_ns, "s": st.st_size,
                         "mt": st.st_mtime, "state": state}
        _tally(state, st.st_mtime)
    out["index"] = {"hits": hits, "miss": len(misses)}
    if index:
        _queue_index_save(index_path, runs_key, entries)
    return out


def sec_dispatch(paths, now):
    disp = paths["dispatch"]
    cfg_path = disp / "dispatch.config.json"
    cfg_raw = _json(cfg_path)
    bad_cfg = cfg_path.is_file() and not isinstance(cfg_raw, dict)
    cfg = cfg_raw if isinstance(cfg_raw, dict) else {}
    locks = 0
    try:
        locks = sum(1 for e in os.scandir(disp / "locks") if e.is_dir()
                    and not e.name.startswith("_stale"))
    except OSError:
        locks = -1
    return {"ok": disp.is_dir() and not bad_cfg,
            "maxConcurrent": _clean_num(cfg.get("maxConcurrent")),
            "minFreeRamGB": _clean_num(cfg.get("minFreeRamGB"), allow_float=True),
            "locks": locks}


def sec_http(url):
    from urllib import parse as urlparse
    t0 = time.monotonic()
    parsed = urlparse.urlsplit(str(url))
    if parsed.scheme == "http" and parsed.hostname:
        import http.client
        conn = None
        try:
            conn = http.client.HTTPConnection(
                parsed.hostname, parsed.port or 80, timeout=HTTP_TIMEOUT_S)
            path = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
            conn.request("GET", path, headers={"User-Agent": "vibe-cockpit"})
            resp = conn.getresponse()
            resp.read(64)
            return {"ok": 200 <= resp.status < 400, "code": resp.status,
                    "ms": int((time.monotonic() - t0) * 1000)}
        except Exception as exc:
            return {"ok": False, "error": type(exc).__name__,
                    "ms": int((time.monotonic() - t0) * 1000)}
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    import urllib.error
    import urllib.request
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "vibe-cockpit"})
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
            return {"ok": 200 <= resp.status < 400, "code": resp.status,
                    "ms": int((time.monotonic() - t0) * 1000)}
    except urllib.error.HTTPError as exc:
        return {"ok": 200 <= exc.code < 400, "code": exc.code,
                "ms": int((time.monotonic() - t0) * 1000)}
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__,
                "ms": int((time.monotonic() - t0) * 1000)}


def collect(paths, now=None, queue_index=True, probe_chat=True):
    now = now if now is not None else time.time()
    hand = paths["handoff"]
    with ThreadPoolExecutor(max_workers=64) as pool:
        f_http = pool.submit(sec_http, paths["chat_url"]) if probe_chat else None
        leases = sec_leases(paths["root"], hand, now, pool=pool)
        queue = sec_queue(paths, now, pool=pool, index=queue_index)
        chat = f_http.result() if f_http is not None else {"status": "not-run"}
    return {
        "now": datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"),
        "live_state": sec_live_state(hand, now),
        "codex": sec_codex(paths["codex_home"], now),
        "memsync": sec_memsync(hand, now),
        "ctx_pack": sec_context_pack(hand, now),
        "leases": leases,
        "queue": queue,
        "dispatch": sec_dispatch(paths, now),
        "chat": chat,
    }


def _one(val):
    return " ".join(str(val).splitlines()).strip()


def render(d, elapsed_ms):
    c, q, m, l = d["codex"], d["queue"], d["memsync"], d["leases"]
    chat_info = d.get("chat") or {}
    if chat_info.get("status") == "not-run":
        chat = "not-run"
    elif chat_info.get("ok"):
        chat = f"HTTP {chat_info['code']} ({chat_info['ms']}ms)"
    elif "code" in chat_info:
        chat = f"ERR HTTP {chat_info['code']} ({chat_info['ms']}ms)"
    else:
        chat = f"DOWN {chat_info.get('error')} ({chat_info.get('ms')}ms)"
    states = " ".join(f"{_one(k)}={v}" for k, v in sorted(q["states"].items())) or "-"
    lines = [
        f"vibe-cockpit {d['now']} KST-local | {elapsed_ms}ms | read-only",
        f"live-state   {_one(d['live_state'].get('generated', 'MISSING'))} "
        f"({d['live_state'].get('age_min', '?')}m ago)",
        f"codex        model={_one(c.get('model'))} effort={_one(c.get('effort'))} "
        f"feat.memories={str(c.get('feat_memories')).lower()} "
        f"use={str(c.get('mem_use')).lower()}",
        f"memories     MEMORY.md={c.get('memory_md_kb')}KB "
        f"age={c.get('memory_md_age_h')}h",
        f"memsync      entries={m.get('entries')} ticks={m.get('ticks')} "
        f"hb={_one(m.get('hb_ts'))} last={_one((m.get('last') or {}).get('kind'))}/"
        f"{_one((m.get('last') or {}).get('ts'))}",
        f"ctx-pack     gen={_one(d['ctx_pack'].get('generated', 'MISSING'))} "
        f"({d['ctx_pack'].get('age_min', '?')}m ago) {d['ctx_pack'].get('kb', '?')}KB",
        f"leases       active={l.get('active', 0)} expired={l.get('expired', 0)} "
        f"journals_in_progress~={l['in_progress']} (win={l['window_h']}h)",
        f"devin-queue  {states} | recent<{q['window_h']}h={q.get('recent', 0)} "
        f"total={q['total']}",
        f"dispatch     maxConcurrent={d['dispatch'].get('maxConcurrent')} "
        f"minFreeRAM={d['dispatch'].get('minFreeRamGB')}GB "
        f"locks={d['dispatch'].get('locks')}",
        f"chat:18180   {chat}",
    ]
    return [_one(ln) for ln in lines][:DASH_CAP]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true", help="emit full JSON instead of the dashboard")
    ap.add_argument("--root", help="repo root (default: parent of scripts/)")
    ap.add_argument("--home", help="user home (default: Path.home())")
    ap.add_argument("--tools", help="grokbot-tools dir (default: <home>/grokbot-tools)")
    ap.add_argument("--url", help="chat health URL (default: http://127.0.0.1:18180/chat)")
    ap.add_argument("--no-queue-index", action="store_true",
                    help="cold rescan of devin-sub runs (ignore/skip index)")
    ap.add_argument("--no-chat", action="store_true",
                    help="skip the live 18180 /chat HTTP probe")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    paths = paths_default(args.root, args.home, args.tools)
    if args.url:
        paths["chat_url"] = args.url
    t0 = time.monotonic()
    data = collect(paths, queue_index=not args.no_queue_index, probe_chat=not args.no_chat)
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    if args.json:
        data["elapsed_ms"] = elapsed_ms
        print(json.dumps(data, ensure_ascii=False, indent=1))
    else:
        print("\n".join(render(data, elapsed_ms)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
