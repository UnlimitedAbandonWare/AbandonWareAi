#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Track five local Grok Bot slots and prepare a portable session handoff.

Lightweight stdlib-only CLI that tracks five Grok Bot account slots,
generates a compact bootstrap prompt for the target account, and can
copy that prompt to the Windows clipboard for one-paste session start.

Conduction relay: every switch appends a packet (from_slot -> to_slot,
note, task) to CONDUCTION_CHAIN.jsonl, refreshes LAST_CONDUCTION.json
and GROK_SESSION_CHANGED.flag, runs memsync tick by default, and the
bootstrap prompt carries the previous slot's context forward.

State file: data/agent-handoff/grokbot/account_slots.json
Override via env GROKBOT_ACCOUNT_SLOTS (tests / side lanes). When set,
all artifacts (chain, flag, LAST_SWITCH) stay inside that lane dir and
memsync tick is skipped.

Security: handles slot labels only. Never reads .env/.secrets/auth.json.
Free-text note/task/label are redacted for secret-like patterns.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from memsync import Lock

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE = ROOT / "data" / "agent-handoff" / "grokbot" / "account_slots.json"
HANDOFF_DIR = ROOT / "data" / "agent-handoff"
SESSION_FLAG_NAME = "GROK_SESSION_CHANGED.flag"
GUIDE = "docs/agents-rules/DEMO1-GROKBOT-MULTI-ACCOUNT-SWITCH.md"
KST = timezone(timedelta(hours=9), name="KST")
SLOT_IDS = ("slot1", "slot2", "slot3", "slot4", "slot5")
CONTEXT_TTL = timedelta(hours=24)
MAX_CHECKPOINT_BYTES = 4096


def now_kst() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")


def state_path() -> Path:
    env = os.environ.get("GROKBOT_ACCOUNT_SLOTS")
    return Path(env) if env else DEFAULT_STATE


def lane_dir() -> Path:
    return state_path().parent


def chain_path() -> Path:
    return lane_dir() / "CONDUCTION_CHAIN.jsonl"


def last_conduction_path() -> Path:
    return lane_dir() / "LAST_CONDUCTION.json"


def last_switch_path() -> Path:
    return lane_dir() / "LAST_SWITCH.json"


def session_flag_path() -> Path:
    if os.environ.get("GROKBOT_ACCOUNT_SLOTS"):
        return lane_dir() / SESSION_FLAG_NAME
    return HANDOFF_DIR / SESSION_FLAG_NAME


_SECRET_RX = re.compile("|".join([
    r"sk-[A-Za-z0-9_-]{8,}", r"Bearer\s+\S+", r"xox[baprs]-\S+",
    r"-----BEGIN[A-Z0-9 ]*-----[\s\S]*",
    r"(?:set-cookie|cookie|authorization)\s*[:=][^\r\n]*",
    r"""(?:[\w-]*(?:api[_-]?key|token|secret|password))\s*["']?\s*[:=]\s*["']?[^&\s"']+""",
]), re.IGNORECASE)


def redact(text):
    """Scrub known secret patterns and keep curated input on one bounded line."""
    return " ".join(_SECRET_RX.sub("<redacted>", text).split())[:480] if isinstance(text, str) else None


def session_tag(text: str) -> str:
    """Accept only an opaque label suitable for the memsync session receipt."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}", text) or redact(text) != text:
        raise argparse.ArgumentTypeError("use an opaque session tag, not an account or credential")
    return text


def _stored_tag(slot: dict) -> str | None:
    try:
        return session_tag(slot.get("session_tag") or "")
    except argparse.ArgumentTypeError:
        return None


def _wr_json(p: Path, obj: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def _read_chain(limit=None) -> list:
    p = chain_path()
    out = []
    if p.exists():
        for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                e = json.loads(ln)
                if isinstance(e, dict):
                    out.append(e)
            except json.JSONDecodeError:
                continue
    return out[-limit:] if limit else out


def _append_chain(packet: dict) -> None:
    p = chain_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(packet, ensure_ascii=False) + "\n")


def _read_last_conduction() -> dict:
    p = last_conduction_path()
    if p.exists():
        try:
            e = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(e, dict):
                return e
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def load_state() -> dict:
    p = state_path()
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("slots"), dict):
                for sid in SLOT_IDS:
                    data["slots"].setdefault(sid, _new_slot(sid))
                return data
        except (json.JSONDecodeError, OSError):
            pass
    data = {"version": 1, "slots": {sid: _new_slot(sid) for sid in SLOT_IDS}}
    if not p.exists():
        save_state(data)
    return data


def _new_slot(sid: str) -> dict:
    return {
        "label": "Account " + sid[-1],
        "active": sid == "slot1",
        "last_switch_kst": None,
        "session_tag": None,
        "switches": 0,
    }


def save_state(data: dict) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def norm_slot(n: str) -> str:
    sid = n if str(n).startswith("slot") else "slot" + str(n)
    if sid not in SLOT_IDS:
        raise SystemExit(f"error: slot must be 1..{len(SLOT_IDS)}")
    return sid


def port_open(host: str, port: int, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout):
            return True
    except OSError:
        return False


def active_slot(data: dict) -> str:
    for sid, s in data["slots"].items():
        if s.get("active"):
            return sid
    return "slot1"


def cmd_list(args) -> int:
    data = load_state()
    print("slot   label            active last_switch_kst        session_tag      switches")
    for sid in SLOT_IDS:
        s = data["slots"][sid]
        mark = "*" if s.get("active") else " "
        print("%s%s  %-16s %s     %-24s %-16s %s" % (
            sid, mark, s.get("label") or "-", mark,
            s.get("last_switch_kst") or "-", s.get("session_tag") or "-",
            s.get("switches", 0)))
    return 0


def _conduction_packet(data: dict, prev: str, sid: str, ts: str,
                       context: dict, fresh_eyes: bool) -> dict:
    prev_s = data["slots"].get(prev, {})
    return {
        "seq": len(_read_chain()) + 1,
        "ts_kst": ts,
        "from_slot": prev,
        "from_label": prev_s.get("label"),
        "to_slot": sid,
        "to_label": data["slots"][sid].get("label"),
        **context,
        "session_tag": data["slots"][sid]["session_tag"],
        "generation": data["slots"][sid]["switches"],
        "fresh_eyes": fresh_eyes,
        "from_last_switch_kst": prev_s.get("last_switch_kst"),
        "port_18180": "up" if port_open("127.0.0.1", 18180) else "down",
    }


def _write_session_flag(packet: dict) -> None:
    _wr_json(session_flag_path(), {
        "tag": packet["session_tag"],
        "seq": packet["seq"],
        "generation": packet["generation"],
        "source": "grokbot_account_hub.switch",
        "old": packet["from_slot"],
        "new": packet["to_slot"],
        "at": packet["ts_kst"],
        "note": None if packet["fresh_eyes"] else (packet.get("note") or "")[:80] or None,
        "task": (packet.get("task") or "")[:80] or None,
        "read": "data/agent-handoff/MEMORY_FOR_GROK.md",
        "reload": "grokbot/RELOAD.txt",
    })


def _archive_path(data: dict, sid: str) -> Path:
    generation = int(data["slots"][sid].get("switches", 0))
    return lane_dir() / "checkpoints" / f"{sid}-session-{generation}.zip"


def _live_context(row: dict) -> bool:
    # Inherited context retains the original expiration across successive hops.
    expiry = row.get("expires_at")
    return type(expiry) is int and datetime.now(KST).timestamp() < expiry


def _matches_generation(row: dict, slot: dict) -> bool:
    return (type(row.get("generation")) is int and row["generation"] == slot.get("switches", 0)
            and row.get("session_tag") == _stored_tag(slot))


def _previous_context(data: dict, sid: str) -> tuple[dict, str]:
    slot = data["slots"][sid]
    try:
        with ZipFile(_archive_path(data, sid)) as archive:
            member = archive.getinfo("CHECKPOINT.json")
            if member.file_size > MAX_CHECKPOINT_BYTES:
                raise ValueError("checkpoint too large")
            row = json.loads(archive.read(member))
        if (isinstance(row, dict) and row.get("schema") == "grokbot-checkpoint.v1"
                and row.get("slot") == sid
                and _matches_generation(row, slot)
                and _live_context(row)):
            return row, "checkpoint"
    except (OSError, BadZipFile, KeyError, ValueError, RuntimeError, NotImplementedError):
        pass  # The ZIP is optional; the current relay can still carry valid context.
    row = _read_last_conduction()
    if row.get("to_slot") == sid and _matches_generation(row, slot) and _live_context(row):
        return row, "relay"
    return {}, "none"


def _context(args, previous: dict, source: str) -> dict:
    explicit = args.note is not None or args.task is not None
    return {
        "note": redact(args.note if args.note is not None else previous.get("note")),
        "task": redact(args.task if args.task is not None else previous.get("task")),
        "expires_at": (previous.get("expires_at") if not explicit else
                       int((datetime.now(KST) + CONTEXT_TTL).timestamp())),
        "context_source": "explicit" if explicit else source,
    }


def cmd_checkpoint(args) -> int:
    """Archive the active generation and a bounded, sanitized continuation summary."""
    data = load_state()
    sid = active_slot(data)
    previous, source = _previous_context(data, sid)
    context = _context(args, previous, source)
    slot = data["slots"][sid]
    row = {"schema": "grokbot-checkpoint.v1", "slot": sid, "created_kst": now_kst(),
           "generation": slot.get("switches", 0), "session_tag": _stored_tag(slot), **context}
    path = _archive_path(data, sid)
    path.parent.mkdir(parents=True, exist_ok=True)
    chain = [{k: entry[k] for k in ("seq", "from_slot", "to_slot")}
             for entry in _read_chain(limit=20) if type(entry.get("seq")) is int
             and entry.get("from_slot") in SLOT_IDS and entry.get("to_slot") in SLOT_IDS]
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        staged = Path(temp) / path.name
        with ZipFile(staged, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("CHECKPOINT.json", json.dumps(row, ensure_ascii=False))
            archive.writestr("SWITCH_HISTORY.json", json.dumps(chain))
            archive.writestr("RELOAD.txt", _render_bootstrap(sid, data, row) + "\n")
        os.replace(staged, path)
    print(f"checkpoint: {path}")
    return 0


def cmd_switch(args) -> int:
    sid = norm_slot(args.slot)
    data = load_state()
    prev = active_slot(data)
    previous, source = _previous_context(data, prev)
    context = _context(args, previous, source)
    for k, s in data["slots"].items():
        s["active"] = k == sid
    slot = data["slots"][sid]
    slot["last_switch_kst"] = now_kst()
    slot["switches"] = int(slot.get("switches", 0)) + 1
    if args.label:
        slot["label"] = redact(args.label)
    slot["session_tag"] = args.session or f"grok-{sid}-{uuid4().hex[:12]}"

    packet = _conduction_packet(data, prev, sid, slot["last_switch_kst"],
                                context, args.fresh_eyes)
    _append_chain(packet)
    _wr_json(last_conduction_path(), packet)
    _wr_json(last_switch_path(), {
        "slot": sid, "label": slot["label"], "ts_kst": slot["last_switch_kst"],
        "conduction_seq": packet["seq"], "from_slot": prev, "generation": packet["generation"],
    })
    reload_path = lane_dir() / "RELOAD.txt"
    reload_text = _render_bootstrap(sid, data, packet)
    with tempfile.TemporaryDirectory(dir=lane_dir()) as temp:
        staged = Path(temp) / reload_path.name
        staged.write_text(reload_text + "\n", encoding="utf-8")
        os.replace(staged, reload_path)
    save_state(data)
    _write_session_flag(packet)

    memsync = "skipped"
    if args.memsync:
        memsync = "env-isolated" if os.environ.get("GROKBOT_ACCOUNT_SLOTS") \
            else run_memsync_tick()
    print("switched -> %s (%s) at %s [conduction:%s->%s seq=%s] [memsync:%s]" % (
        sid, slot["label"], slot["last_switch_kst"],
        prev, sid, packet["seq"], memsync))
    print(f"reload: {reload_path} [context:{context['context_source']}]")
    if args.print_bootstrap:
        print(reload_text)
    if args.clip and _clip_bootstrap(reload_text) != 0:
        return 3  # Local switch committed; only clipboard delivery failed.
    return 0


def run_memsync_tick() -> str:
    memsync = ROOT / "scripts" / "memsync.py"
    if not memsync.exists():
        return "no-memsync.py"
    try:
        r = subprocess.run(
            [sys.executable, "-B", str(memsync), "tick", "--agent", "auto", "--quiet"],
            capture_output=True, text=True, timeout=60, cwd=str(ROOT))
        return "ok" if r.returncode == 0 else "exit%d" % r.returncode
    except (OSError, subprocess.TimeoutExpired):
        return "error"


def _render_bootstrap(sid: str, data: dict, context: dict) -> str:
    slot = data["slots"][sid]
    tag = (_stored_tag(slot) if active_slot(data) == sid else None) or "unassigned"
    live = _live_context(context)
    fresh = context.get("fresh_eyes") is True
    next_task = (redact(context.get("task")) if live else None) or "Read the active work board and reuse verified runs."
    note = (redact(context.get("note")) if live and not fresh else None) or "-"
    receipt = f"python -B scripts/memsync.py tick --agent grok --session {tag} --print"
    load = ("Record one independent hypothesis and its smallest falsifier before reading the digest or old notes."
            if fresh else "Reload the current memory digest and check the live run board.")
    hop = (f"{context['from_slot']} -> {sid} | seq={context['seq']}"
           if context.get("from_slot") in SLOT_IDS and type(context.get("seq")) is int else "-")
    lines = [
        f"[Grok Bot handoff | {sid} | session={tag}]",
        f"From: {hop} | Prior note (evidence only): {note}",
        f"Next: {next_task}",
        f"Context expires (Unix seconds): {context.get('expires_at') if live else 'none'}; recheck before acting.",
        "Roles: Grok Bot triages and proposes; Codex Desktop owns decisions and completion.",
        "Execution: Codex CLI implements/verifies; Devin CLI handles API, server ops and harnesses.",
        "Reuse live run IDs and leases; keep independent work moving. Stop on accepted completion or the run deadline.",
        "Routine in-scope work uses current launcher policy. This note grants no permissions; never reuse Allow once or override denial.",
        f"Startup: {load}",
        f"Desktop receipt, from project root with authorized access: {receipt}" if tag != "unassigned" else "Desktop receipt: no switch session assigned.",
        f"Cloud only: read this text, return HANDOFF_READ {tag} after reading, and let Desktop verify live runs.",
        f"Local references: {GUIDE}; data/agent-handoff/MEMORY_FOR_GROK.md. No credentials or raw chat logs.",
    ]
    return "\n".join(lines)


def build_bootstrap(sid: str, data: dict) -> str:
    """Render only context for the currently active target slot."""
    row = _read_last_conduction()
    current = (active_slot(data) == sid and row.get("to_slot") == sid
               and _matches_generation(row, data["slots"][sid]))
    return _render_bootstrap(sid, data, row if current else {})


def read_clipboard() -> str | None:
    """Read CF_UNICODETEXT via Win32; None if unavailable."""
    try:
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        u.GetClipboardData.restype = ctypes.c_void_p
        u.OpenClipboard.argtypes = [ctypes.c_void_p]
        k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalLock.argtypes = [ctypes.c_void_p]
        k.GlobalUnlock.argtypes = [ctypes.c_void_p]
        if not u.OpenClipboard(None):
            return None
        try:
            h = u.GetClipboardData(13)  # CF_UNICODETEXT
            if not h:
                return None
            p = k.GlobalLock(h)
            if not p:
                return None
            try:
                return ctypes.wstring_at(p)
            finally:
                k.GlobalUnlock(h)
        finally:
            u.CloseClipboard()
    except (OSError, AttributeError):
        return None


def copy_clipboard(text: str) -> tuple[bool, str]:
    """Copy text to Windows clipboard. Returns (ok, method_or_error)."""
    def matches() -> bool:
        got = read_clipboard()
        return (got is not None and got.replace("\r\n", "\n").rstrip("\n")
                == text.replace("\r\n", "\n").rstrip("\n"))

    # clip.exe may report success even after replacing unencodable characters.
    try:
        raw = text.encode("mbcs", errors="replace")
        r = subprocess.run(["clip.exe"], input=raw, capture_output=True, timeout=15)
        if r.returncode == 0 and matches():
            return True, "clip.exe"
    except (OSError, subprocess.TimeoutExpired):
        pass
    # Path 2: PowerShell Set-Clipboard via UTF-8 temp file (interactive sessions).
    fd, tmpname = tempfile.mkstemp(prefix="grokbot_clip_", suffix=".txt")
    os.close(fd)
    tmp = Path(tmpname)
    try:
        tmp.write_text(text, encoding="utf-8")
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-Content -Raw -Encoding UTF8 '%s' | Set-Clipboard" % tmp],
            capture_output=True, text=True, timeout=20)
        if r.returncode == 0 and matches():
            return True, "Set-Clipboard"
        return False, "clipboard content could not be verified"
    except (OSError, subprocess.TimeoutExpired):
        return False, "clipboard unavailable in this session"
    finally:
        tmp.unlink(missing_ok=True)


def _clip_bootstrap(text: str) -> int:
    ok, how = copy_clipboard(text)
    print("[clip] %s" % ("copied via " + how if ok else "FAILED: " + how))
    return 0 if ok else 2


def cmd_bootstrap(args) -> int:
    data = load_state()
    sid = norm_slot(args.slot) if args.slot else active_slot(data)
    text = build_bootstrap(sid, data)
    print(text)
    return _clip_bootstrap(text) if args.clip else 0


def cmd_conduction(args) -> int:
    data = load_state()
    entries = _read_chain()
    last = _read_last_conduction()
    per = {sid: {"received": 0, "last_ts": None, "last_from": None}
           for sid in SLOT_IDS}
    for e in entries:
        t = e.get("to_slot")
        if t in per:
            per[t]["received"] += 1
            per[t]["last_ts"] = e.get("ts_kst")
            per[t]["last_from"] = e.get("from_slot")
    recent = entries[-args.tail:] if args.tail else []
    if args.json:
        print(json.dumps({
            "generated_kst": now_kst(),
            "active_slot": active_slot(data),
            "chain_file": str(chain_path()),
            "chain_entries": len(entries),
            "last_conduction": last or None,
            "per_slot": {sid: {
                "label": data["slots"][sid].get("label"),
                "active": bool(data["slots"][sid].get("active")),
                **per[sid],
            } for sid in SLOT_IDS},
            "recent": recent,
        }, ensure_ascii=False, indent=2))
        return 0
    print("conduction chain: %d entries | active=%s | last: %s -> %s @ %s" % (
        len(entries), active_slot(data),
        last.get("from_slot", "-"), last.get("to_slot", "-"),
        last.get("ts_kst", "-")))
    print("slot   received last_from last_ts                 note/task")
    for sid in SLOT_IDS:
        r = per[sid]
        nt = ""
        if last and last.get("to_slot") == sid:
            nt = "%s / %s" % (last.get("note") or "-", last.get("task") or "-")
        print("%-6s %-8s %-9s %-23s %s" % (
            sid, r["received"], r["last_from"] or "-", r["last_ts"] or "-", nt))
    for e in recent:
        print("  #%s %s %s -> %s note=%s task=%s" % (
            e.get("seq", "?"), e.get("ts_kst", "-"), e.get("from_slot", "-"),
            e.get("to_slot", "-"), e.get("note") or "-", e.get("task") or "-"))
    return 0


def cmd_status(args) -> int:
    data = load_state()
    out = {
        "generated_kst": now_kst(),
        "active_slot": active_slot(data),
        "port_18180": "up" if port_open("127.0.0.1", 18180) else "down",
        "state_file": str(state_path()),
        "slots": {
            sid: {
                "label": data["slots"][sid].get("label"),
                "active": bool(data["slots"][sid].get("active")),
                "last_switch_kst": data["slots"][sid].get("last_switch_kst"),
                "session_tag": data["slots"][sid].get("session_tag"),
                "switches": data["slots"][sid].get("switches", 0),
            } for sid in SLOT_IDS
        },
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="grokbot_account_hub",
                                 description="Grok Bot five-slot switch and session handoff")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="list account slots")

    sp = sub.add_parser("switch", help="switch active slot (writes conduction packet)")
    sp.add_argument("--slot", required=True, help="1..5")
    sp.add_argument("--label", help="slot label/alias")
    sp.add_argument("--session", type=session_tag, help="optional opaque session tag")
    sp.add_argument("--note", help="handoff note carried to the target slot")
    sp.add_argument("--task", help="next goal/task carried to the target slot")
    sp.add_argument("--memsync", dest="memsync", action="store_true", default=True,
                    help="refresh memsync without claiming a Grok read receipt (default: on)")
    sp.add_argument("--no-memsync", dest="memsync", action="store_false",
                    help="skip memsync tick")
    sp.add_argument("--fresh-eyes", action="store_true", help="defer prior hypotheses on the new session")
    delivery = sp.add_mutually_exclusive_group()
    delivery.add_argument("--clip", action="store_true", help="verify clipboard delivery for this switch")
    delivery.add_argument("--print-bootstrap", action="store_true", help="print this switch's reload memo")
    sp.set_defaults(fn=cmd_switch)

    cp_archive = sub.add_parser("checkpoint", help="save the active session's continuation ZIP")
    cp_archive.add_argument("--note", help="curated, shareable continuation note")
    cp_archive.add_argument("--task", help="current task and smallest next action")
    cp_archive.set_defaults(fn=cmd_checkpoint)

    bp = sub.add_parser("bootstrap", help="print compact bootstrap prompt")
    bp.add_argument("--slot", help="1..5 (default: active slot)")
    bp.add_argument("--clip", action="store_true", help="copy to clipboard")
    bp.set_defaults(fn=cmd_bootstrap)

    sub.add_parser("status", help="JSON runtime summary")

    cp = sub.add_parser("conduction", help="conduction relay status + chain history")
    cp.add_argument("--json", action="store_true", help="JSON output")
    cp.add_argument("--tail", type=int, default=5,
                    help="recent chain entries to show (0 = none)")
    cp.set_defaults(fn=cmd_conduction)

    args = ap.parse_args(argv)
    with Lock(str(lane_dir() / "account_hub.lock"), wait=5):
        if args.cmd == "list":
            return cmd_list(args)
        if args.cmd == "status":
            return cmd_status(args)
        return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
