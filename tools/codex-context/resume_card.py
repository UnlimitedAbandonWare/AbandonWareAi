#!/usr/bin/env python3
"""resume_card.py - build a compact RESUME.md card (<=40 lines, <=3KB) from
repo state so a compaction/new-session resume never re-reads history.

Inputs (all optional; missing pieces are skipped, not errors):
  --status   legacy option; not authoritative for current task status
  --intent   var/intents/<task>.md         -> session/goal lines
  --lease    var/leases/<task>.json        -> agent/task paths
  --journal  data/agent-handoff/*/journal.json -> last 'last' note + recent events
  --extra    repeatable free-text line appended to Next section

Current status comes from the existing task state.md continuity contract, matched
to --latest-instruction-ref user:<ref> and --expected-revision. Without that
independent caller evidence status is UNVERIFIED; legacy COMPLETED is not inherited.

Budget: 40 lines / 3072 bytes hard caps (demo1-codex-context-compaction).

Usage:
  python -B tools/codex-context/resume_card.py --task devin-ctxmax-20261012 \
      --root . -o var/devin-ctxmax-20261012/RESUME.md
  python -B tools/codex-context/resume_card.py --task X --self-test
  python -B tools/codex-context/resume_card.py --battery-pack [--root .]
  python -B tools/codex-context/resume_card.py --battery-pack --write-battery
  python -B tools/codex-context/resume_card.py --battery-pack --battery-out <path> [--force]
"""
from __future__ import annotations
import argparse, json, os, re, stat, sys
from pathlib import Path

MAX_LINES = 40
MAX_BYTES = 3072
MAX_AUX_BYTES = 256 * 1024  # existing work_journal.load payload limit


def _read(p: Path, *, root=None, access_failures=(), environment=None,
          denied_targets=None, diagnostics=None, label="input") -> str:
    """Read optional metadata through the existing journal path/link contract."""
    text, reason = "", ""
    try:
        base = Path(os.path.abspath(root or Path.cwd()))
        target = Path(os.path.abspath(p))  # lexical only; never follow links to match denial
        key = os.path.normcase(str(target))
        # Missing environment evidence cannot establish that a recorded denial
        # is obsolete. An explicit different environment keeps its own inputs.
        denied = any(f.get("action") == "read"
                     and (environment is None or f.get("environment") == environment)
                     and os.path.normcase(os.path.abspath(f.get("target", ""))) == key
                     for f in access_failures)
        if denied or (denied_targets is not None and key in denied_targets):
            reason = "denied"
        else:
            sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
            import work_journal as journal
            checked = journal.ref_path(base, target.relative_to(base).as_posix())
            info = checked.stat()
            if not stat.S_ISREG(info.st_mode):
                reason = "invalid"
            elif info.st_size > MAX_AUX_BYTES:
                reason = "oversize"
            else:
                with checked.open("rb") as stream:
                    raw = stream.read(MAX_AUX_BYTES + 1)
                if len(raw) > MAX_AUX_BYTES:
                    reason = "oversize"
                else:
                    text = raw.decode("utf-8", errors="replace")
    except FileNotFoundError:
        reason = "missing"
    except PermissionError:
        reason = "denied"
        if denied_targets is not None:
            denied_targets.add(key)
    except OSError:
        reason = "unreadable"
    except (ValueError, TypeError) as exc:
        reason = "protected" if str(exc) in {"protected-ref-path", "git-metadata-protected"} else "invalid"
    if reason and diagnostics is not None:
        diagnostics.append(f"{label}={reason}")
    return text


def _first_kv(text: str, patterns):
    for pat in patterns:
        m = re.search(pat, text, re.M)
        if m:
            return m.group(1).strip()
    return ""


def _last_kv(text: str, patterns):
    for pat in patterns:
        m = re.findall(pat, text, re.M)
        if m:
            return m[-1].strip()
    return ""


# [WHY 2026-10-25] Status is only trustworthy from the existing state.md
# continuity contract matched to a caller-supplied user:<ref> and expected
# revision; legacy COMPLETED text is never inherited as current task state.
def current_task_status(task, root, latest_ref=None, expected_revision=None):
    unknown = ("UNVERIFIED", "Verify current user task status before resuming",
               "no matching current user task/revision", None)
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}", task)
            or not isinstance(latest_ref, str) or not latest_ref.startswith("user:")
            or not latest_ref[5:].strip() or type(expected_revision) is not int
            or expected_revision < 1):
        return unknown
    # Reuse the existing contract and protected-file validator; no new state store.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    import checkpoint_doctor as doctor
    state = root / "data" / "agent-handoff" / "codex-autonomy" / task / "state.md"
    try:
        doctor.file_digest(state)  # reject protected/link targets before reading
        doc = doctor.read_contract(state)
        if (doc["taskId"] != task or doc["instructionRef"] != latest_ref
                or doc["revision"] != expected_revision):
            return unknown
    except (OSError, ValueError, TypeError, KeyError):
        return unknown
    status = doc["taskStatus"]
    if status == "completed":
        status += " (recorded status; completion evidence not checked)"
    return status, doc["nextAction"], f"task={task} revision={doc['revision']} source=user", doc


def extract_intent(text: str):
    # [WHY 2026-10-25] Last goal wins: an appended intent doc may restate the
    # goal, and the newest line supersedes earlier ones.
    goal = _last_kv(text, [r"goal[:：]\s*(.+)", r"목표[:：]\s*(.+)"])
    sess = _first_kv(text, [r"session[_\s-]*id[:：]\s*[`'\"]?([A-Za-z0-9_-]+)",
                            r"세션\s*id[:：]\s*[`'\"]?([A-Za-z0-9_-]+)"])
    return sess, goal[:110]


def extract_lease(text: str):
    if not text:
        return "", [], ""
    try:
        d = json.loads(text)
    except Exception:
        return "", [], ""
    agent = d.get("agent") or d.get("holder") or ""
    paths = d.get("paths") or d.get("claimed_paths") or []
    exp = d.get("expires_at") or d.get("expiry") or ""
    return agent, list(paths)[:6], str(exp)[:19]


def _build_contract_card(task, status_selection, state_sha256):
    """Render the caller-validated checkpoint without loading auxiliary sources."""
    if not status_selection or len(status_selection) != 4:
        raise ValueError("bound-card-contract-required")
    _, _, _, doc = status_selection
    if (not doc or doc["taskId"] != task or doc["taskStatus"] != "active" or
            not re.fullmatch(r"[a-f0-9]{64}", state_sha256 or "")):
        raise ValueError("bound-card-contract-invalid")
    lines = [
        f"# RESUME - {task}",
        f"- checkpoint SHA-256: {state_sha256}",
        f"- instruction: {doc['instructionRef']} (revision {doc['revision']})",
        f"- status: {doc['taskStatus']}",
        f"- goal: {doc['goal']}",
    ]
    for field, label in (("nonGoals", "non-goal"), ("remaining", "remaining"), ("blockers", "blocker")):
        for item in doc[field]:
            value = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
            lines.append(f"- {label}: {value}")
    lines.append(f"- next action: {doc['nextAction']}")
    return "\n".join(lines) + "\n"


def build_card(task: str, root: Path, status_p=None, intent_p=None,
               lease_p=None, journal_p=None, extra=None, status_selection=None,
               environment=None, *, contract_only=False, source_state_sha256=None):
    if contract_only:
        return _build_contract_card(task, status_selection, source_state_sha256)
    root = Path(os.path.abspath(root))
    sel = status_selection or current_task_status(task, root)
    st, st_next, status_source = sel[0], sel[1], sel[2]
    doc = sel[3] if len(sel) > 3 else None
    diagnostics = []
    read_options = dict(root=root, access_failures=(doc or {}).get("accessFailures", []),
                        environment=environment, denied_targets=set(), diagnostics=diagnostics)
    intent_txt = _read(intent_p or root / "var" / "intents" / f"{task}.md",
                       label="intent", **read_options)
    lease_txt = _read(lease_p or root / "var" / "leases" / f"{task}.json",
                      label="lease", **read_options)
    sess, goal = extract_intent(intent_txt)
    if doc and str(doc.get("goal") or "").strip():
        goal = str(doc["goal"])
    agent, paths, exp = extract_lease(lease_txt)
    last_note = ""
    event_notes = []
    # [WHY 2026-10-25] Journal path normalizes under codex-autonomy/<task>/ and
    # the card keeps the last note plus up to 3 recent events, so a resume sees
    # fresh context instead of only the single latest note.
    jp = journal_p or (root / "data" / "agent-handoff" / "codex-autonomy" / task / "journal.json")
    journal_txt = _read(jp, label="journal", **read_options)
    if journal_txt:
        try:
            j = json.loads(journal_txt)
            last_note = str(j.get("last") or "")[:90]
            for ev in (j.get("events") or [])[-3:]:
                note = str(ev.get("text") or "")[:90] if isinstance(ev, dict) else str(ev)[:90]
                if note and note != last_note and note not in event_notes:
                    event_notes.append(note)
        except Exception:
            pass
    lines = [f"# RESUME - {task}", ""]
    lines.append("## 1) 상태")
    lines.append(f"- 프로젝트 상태: {st or '(unparsed)'}")
    lines.append(f"- 상태 출처: {status_source}")
    if doc:
        lines.append(f"- continuity state: data/agent-handoff/codex-autonomy/{task}/state.md")
        lines.append(f"- current instruction: instructionRef={doc['instructionRef']} "
                     f"revision={doc['revision']} taskStatus={doc['taskStatus']}")
    if goal:
        lines.append(f"- 목표: {goal}")
    # Current scope precedes journal/background; rendering grants no authority.
    if doc:
        for non_goal in (doc.get("nonGoals") or []):
            lines.append(f"- non-goal: {str(non_goal)}")
    if last_note:
        lines.append(f"- 최근 journal: {last_note}")
    for note in event_notes:
        lines.append(f"- journal event: {note}")
    if doc:
        for blk in (doc.get("blockers") or []):
            lines.append(f"- blocker: {str(blk)}")
        # Keep scoped denial facts; rendering never retries their targets.
        for failure in (doc.get("accessFailures") or []):
            lines.append("- access failure: " + json.dumps(failure, ensure_ascii=False))
        for rem in (doc.get("remaining") or []):
            lines.append(f"- 미완료: {str(rem)}")
    lines.append("")
    lines.append("## 2) 컨텍스트")
    if sess:
        lines.append(f"- intent session: {sess}")
    if diagnostics:
        lines.append("- auxiliary input: " + ", ".join(diagnostics))
    if agent or exp:
        lines.append(f"- lease: {agent or '?'} exp {exp or '?'}")
    for pth in paths[:4]:
        lines.append(f"- scope: {pth}")
    lines.append("")
    lines.append("## 3) 다음 한 수")
    lines.append(f"- {st_next or '(set next step)'}")
    for e in (extra or []):
        lines.append(EXTRA_MARK + f"- {e[:90]}")
    lines.append("")
    lines.append("## 4) 금지 상기")
    lines.append("- no git push/remote, no .env/.secrets read")
    lines.append("- operating defaults yield to current instruction/revision, task status and non-goals above; card grants no permission")
    lines.append("- 대화 원문 저장 금지; 크기·카운트·이유코드만")
    return "\n".join(lines).rstrip() + "\n"


# [WHY 2026-10-25] EXTRA_MARK splits droppable --extra filler from protected
# lines: obligations are never silently cut — if mandatory lines alone exceed
# the budget the card goes out over-cap so --check/main fails explicitly.
EXTRA_MARK = "\x00"  # sentinel: droppable --extra filler; obligations are never silently cut


def enforce_budget(text: str):
    lines = text.splitlines()
    marks = [i for i, ln in enumerate(lines) if ln.startswith(EXTRA_MARK)]
    if not marks:
        # No optional filler means every line is protected, just as in the
        # marked-extra branch. Keep current facts and make over-cap output fail.
        out = "\n".join(lines).rstrip() + "\n"
        if len(lines) > MAX_LINES or len(out.encode("utf-8")) > MAX_BYTES:
            out += f"...(mandatory lines exceed {MAX_LINES}-line/{MAX_BYTES}B budget: explicit failure)\n"
        return out
    head = lines[:marks[0]]
    extras = [ln[len(EXTRA_MARK):] for ln in lines[marks[0]:marks[-1] + 1]
              if ln.startswith(EXTRA_MARK)]
    tail = lines[marks[-1] + 1:]
    prot = head + tail
    # Protected lines are never dropped; if they alone exceed the cap the card
    # is emitted over-budget so --check/main fails explicitly instead of a
    # silent obligation drop.
    pbytes = sum(len(l.encode("utf-8")) + 1 for l in prot)
    over = len(prot) >= MAX_LINES or pbytes > MAX_BYTES - 64
    # [WHY 2026-10-25] Residual budget is computed against protected lines with
    # ~1 line and ~64B pre-reserved for the drop marker, so the marker itself
    # can never push the card over the cap.
    room_l = MAX_LINES - 1 - len(prot)          # 1 slot reserved for the drop marker
    room_b = MAX_BYTES - 64 - 64 - pbytes       # ~64B reserved for the drop marker
    kept, kb, dropped = [], 0, 0
    for e in reversed(extras):                  # newest extra wins (latest instruction)
        b = len(e.encode("utf-8")) + 1
        if room_l > 0 and kb + b <= room_b:
            kept.append(e)
            kb += b
            room_l -= 1
        else:
            dropped += 1
    kept.reverse()
    out = head + ([f"...(+{dropped} earlier lines skipped: budget)"] if dropped else []) \
        + kept + tail
    if over:
        out.append(f"...(mandatory lines exceed {MAX_LINES}-line/{MAX_BYTES}B budget: explicit failure)")
    return "\n".join(out).rstrip() + "\n"


# [WHY 2026-10-25] Auxiliary Battery digest (wave1 aux-battery-snapshot-cli):
# a <=40-line sub-memory card built from local files only — no network, no
# auth, no server calls — so a resumed agent gets the tool cheat-sheet, ready
# Devin candidates and the talent matrix in <1s without re-reading handoffs.
# [WHY 2026-10-25] Default write target is the machine digest AUTO file:
# AUX_BATTERY_SUBMEMORY.md is hand-curated Grok Bot sub-memory, and one
# --write-battery run would overwrite it, so the safe default moved aside.
BATTERY_DEFAULT_OUT = "data/agent-handoff/AUX_BATTERY_AUTO.md"
# [WHY 2026-10-25] Hand-curated memory files refuse battery overwrite unless
# the caller names the path via --battery-out AND passes --force.
BATTERY_PROTECTED_NAMES = frozenset(
    {"AUX_BATTERY_SUBMEMORY.md", "DOT_MEMORY_PACK.md"})


def _by_mtime_desc(paths):
    hits = []
    for p in paths:
        try:
            hits.append((p.stat().st_mtime, p))
        except OSError:
            pass
    hits.sort(key=lambda t: t[0], reverse=True)
    return [p for _, p in hits]


def _battery_journal_lines(root: Path, limit=3):
    base = root / "data" / "agent-handoff" / "codex-autonomy"
    out = []
    for p in _by_mtime_desc(base.glob("*/journal.json"))[:limit]:
        note = ""
        try:
            note = str(json.loads(_read(p, root=root)).get("last") or "")
        except Exception:
            pass
        out.append(f"- journal {p.parent.name}: {note[:80] or '(no last note)'}")
    return out or ["- journal: (none under data/agent-handoff/codex-autonomy)"]


def _battery_for_dot_lines(root: Path):
    base = root / "data" / "agent-handoff"
    out = []
    for p in _by_mtime_desc(base.glob("devin-wave1-*/FOR_DOT.md")):
        first = ""
        for ln in _read(p, root=root).splitlines():
            s = ln.strip()
            if s and not s.startswith("#"):
                first = s[:80]
                break
        out.append(f"- {p.parent.name}: {first or '(empty)'}")
    return out


def build_battery_card(root: Path):
    lines = ["# AUX BATTERY - sub-memory digest",
             "- offline digest: local files only, no network/auth/server calls; cap <=40 lines",
             "",
             "## 1) Tool trigger cheat-sheet",
             "- tool/skill pick : python -B scripts/dot_tool_pick.py \"<ask>\" [--recipe]",
             "- local DB (RO)   : python -B scripts/db_agent.py preset <name>",
             "- work ledger     : python -B scripts/work_journal.py ... --no-status-doc",
             "- local git gate  : python -B scripts/conditional_local_git.py",
             "- display verify  : Verify-Meta-Display.bat",
             "",
             "## 2) Autonomy journal + ready Devin candidates"]
    journal_lines = _battery_journal_lines(root)
    cands = _battery_for_dot_lines(root)
    cand_header = f"- devin-wave1 FOR_DOT: {len(cands)} file(s)"
    sec3 = ["",
            "## 3) Right-Talent-Right-Tool",
            "- Devin (swe-2-max): executor, parallel dispatch lanes (20-slot burst), impl+verify",
            "- Codex `dot`: judge + heavy source fixes; brief/directive writer",
            "- Grok Bot: orchestrator aux battery - chan.py / GROK_DOT_CHANNEL.md",
            "- quota order: OAuth (chatgpt-oauth:* / gpt-5.6-luna) > paid API > local Ollama"]
    room = MAX_LINES - (len(lines) + len(journal_lines) + 1 + len(sec3))
    keep = max(room - 1, 0)
    shown = cands[:keep]
    if len(cands) > keep and room > 0:
        shown.append(f"  ...(+{len(cands) - keep} more)")
    lines += journal_lines + [cand_header] + shown + sec3
    return "\n".join(lines).rstrip() + "\n"


# [WHY 2026-10-25] Battery write target: explicit --battery-out wins, else
# --write-battery falls back to BATTERY_DEFAULT_OUT under --root; plain
# --battery-pack prints to stdout. Relative paths resolve against --root.
# Protected curated names (SUBMEMORY/DOT_MEMORY_PACK) refuse the write unless
# --battery-out named them explicitly AND --force was passed.
def battery_main(a):
    root = Path(a.root)
    card = build_battery_card(root)
    ok = len(card.splitlines()) <= MAX_LINES
    if a.check:
        print("CHECK", "PASS" if ok else "FAIL",
              f"lines={len(card.splitlines())}")
    out = a.battery_out or (BATTERY_DEFAULT_OUT if a.write_battery else None)
    if out:
        op = Path(out)
        if not op.is_absolute():
            op = root / op
        if op.name in BATTERY_PROTECTED_NAMES and not (a.battery_out and a.force):
            print("refused:", op.name,
                  "is a protected hand-curated file; pass --battery-out <path> --force to overwrite",
                  file=sys.stderr)
            return 3
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(card, encoding="utf-8")
        print("wrote", op, len(card.encode("utf-8")), "bytes")
    else:
        sys.stdout.write(card)
    return 0 if ok else 2


def self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "docs").mkdir()
        (root / "var" / "intents").mkdir(parents=True)
        (root / "var" / "leases").mkdir(parents=True)
        (root / "docs" / "PROJECT_STATUS.md").write_text(
            "# 상태 v5\n현재상태: RAG 파이프라인 안정화 단계\n다음 작업: 인덱스 재빌드 검증\n", encoding="utf-8")
        (root / "var" / "intents" / "t1.md").write_text(
            "session_id: t1\ngoal: brief - test goal\n", encoding="utf-8")
        (root / "var" / "leases" / "t1.json").write_text(
            json.dumps({"agent": "devin", "paths": ["tools/x"], "expires_at": "2026-10-12T20:00:00Z"}))
        state = root / "data/agent-handoff/codex-autonomy/t1/state.md"
        state.parent.mkdir(parents=True)
        state.write_text("continuity: " + json.dumps({
            "schemaVersion": "awx.task-continuity.v1", "taskId": "t1", "revision": 1,
            "instructionRef": "user:self-test", "observedAt": "2026-10-24T03:00:00Z",
            "goal": "test goal", "nonGoals": [], "taskStatus": "active", "supersedes": None,
            "remaining": ["verify"], "blockers": [], "nextAction": "인덱스 재빌드 검증",
            "accessFailures": [], "preferenceEvents": [], "deliverables": []}) + "\n", encoding="utf-8")
        card = build_card("t1", root, status_selection=current_task_status("t1", root, "user:self-test", 1))
        card = enforce_budget(card)
        assert len(card.splitlines()) <= MAX_LINES, "line cap"
        assert len(card.encode("utf-8")) <= MAX_BYTES, "byte cap"
        assert "t1" in card and "인덱스 재빌드" in card, "content"
        # This synthetic background is explicitly optional; cap asserts stay intact.
        big = "\n".join(EXTRA_MARK + f"- line {i} " + "x" * 200 for i in range(100))
        capped = enforce_budget(big)
        assert len(capped.splitlines()) <= MAX_LINES
        assert len(capped.encode("utf-8")) <= MAX_BYTES
        print("self-test OK")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--task")
    ap.add_argument("--root", default=".")
    ap.add_argument("--status"); ap.add_argument("--intent"); ap.add_argument("--lease")
    ap.add_argument("--journal"); ap.add_argument("--extra", action="append")
    ap.add_argument("--latest-instruction-ref"); ap.add_argument("--expected-revision", type=int)
    ap.add_argument("--environment", help="current environment label for scoped access failures")
    ap.add_argument("-o", "--out"); ap.add_argument("--check", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    # [WHY 2026-10-25] --battery-pack selects the offline Auxiliary Battery
    # digest mode; --battery-out writes to an explicit path, --write-battery
    # writes to BATTERY_DEFAULT_OUT. Card mode still errors without --task.
    ap.add_argument("--battery-pack", action="store_true")
    ap.add_argument("--battery-out", metavar="PATH")
    ap.add_argument("--write-battery", action="store_true")
    # [WHY 2026-10-25] --force is the second half of the protected-target gate:
    # it only matters together with an explicit --battery-out that names a
    # protected hand-curated file.
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if a.battery_pack or a.battery_out or a.write_battery:
        return battery_main(a)
    if not a.task:
        ap.error("the following arguments are required: --task")
    root = Path(a.root)
    g = lambda v: Path(v) if v else None
    card = build_card(a.task, root, g(a.status), g(a.intent), g(a.lease),
                      g(a.journal), a.extra,
                      status_selection=current_task_status(a.task, root, a.latest_instruction_ref, a.expected_revision),
                      environment=a.environment)
    card = enforce_budget(card)
    ok = len(card.splitlines()) <= MAX_LINES and len(card.encode("utf-8")) <= MAX_BYTES
    if a.check:
        print("CHECK", "PASS" if ok else "FAIL",
              f"lines={len(card.splitlines())} bytes={len(card.encode('utf-8'))}")
    if a.out:
        Path(a.out).write_text(card, encoding="utf-8")
        print("wrote", a.out, len(card.encode("utf-8")), "bytes")
    else:
        sys.stdout.write(card)
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
