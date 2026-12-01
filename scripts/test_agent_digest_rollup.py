"""Self-check for agent_digest_rollup.py — read-only on INDEX.md, $0, no network.

Builds a fake data/agent-digest/INDEX.md in a temp root (duplicate ids,
UNKNOWN rows, a >=3x repeated topic, PARTIAL/HOLD rows, an out-of-window row)
and verifies the weekly rollup aggregation + artifacts.

Run: python -B scripts/test_agent_digest_rollup.py
Exit 0 = all cases behaved as expected; 1 = a case disagreed.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "scripts" / "agent_digest_rollup.py"
SCHEMA = "awx.agent-digest-rollup.v1"

FAKE_INDEX = """# Agent session digest index (append-only)
| when(KST) | agent | verdict | id | task | digest |
|---|---|---|---|---|---|
| 10-20 09:00 | codex | DONE | olddone001 |  | data\\agent-digest\\20251020\\codex_olddone001.md |
| 10-28 10:00 | codex | UNKNOWN | dup0000001 |  | data\\agent-digest\\20251028\\codex_dup0000001.md |
| 10-29 10:00 | codex | DONE | dup0000001 |  | data\\agent-digest\\20251029\\codex_dup0000001.md |
| 10-30 08:00 | devin | UNKNOWN | assist-memory-sync-0015_20251030-0015_aaa111 |  | data\\agent-digest\\20251030\\devin_a.md |
| 10-30 09:00 | devin | UNKNOWN | assist-memory-sync-0115_20251030-0115_bbb222 |  | data\\agent-digest\\20251030\\devin_b.md |
| 10-30 10:00 | devin | PARTIAL | assist-memory-sync-0215_20251030-0215_ccc333 |  | data\\agent-digest\\20251030\\devin_c.md |
| 10-31 11:00 | devin | FAIL?(only red) | fix-alpha-20251031 |  | data\\agent-digest\\20251031\\devin_fix-alpha-20251031.md |
| 11-01 09:00 | devin | DONE?(green log) | fix-beta-20251101 |  | data\\agent-digest\\20251101\\devin_fix-beta-20251101.md |
| 11-01 10:00 | devinrun | HOLD | 120000_hold-task_20251101_dd4444 |  | data\\agent-digest\\20251101\\devinrun_120000_hold-task.md |
| 11-01 11:00 | codex | UNKNOWN | ee5555555555 |  | data\\agent-digest\\20251101\\codex_ee5555555555.md |
"""


def run_tool(*args: str) -> tuple[int, str, str]:
    proc = subprocess.run(
        [sys.executable, "-B", str(TOOL), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(ROOT), timeout=30)
    return proc.returncode, proc.stdout, proc.stderr


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_root(tmp: str, index_text: str | None) -> Path:
    root = Path(tmp)
    digest_dir = root / "data" / "agent-digest"
    digest_dir.mkdir(parents=True, exist_ok=True)
    if index_text is not None:
        (digest_dir / "INDEX.md").write_text(index_text, encoding="utf-8")
    return root


def load_json(out: str):
    try:
        return json.loads(out)
    except ValueError:
        return None


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    cases = []

    # --- fixture root: fake INDEX with dedupe/window/repeat/attention cases ---
    with tempfile.TemporaryDirectory() as tmp:
        root = make_root(tmp, FAKE_INDEX)
        index_path = root / "data" / "agent-digest" / "INDEX.md"
        before = sha256(index_path)
        code, out, err = run_tool("--root", str(root), "--json",
                                  "--today", "20251101", "--days", "7")
        d = load_json(out)
        cases.append(("json-exit0", code == 0, {"exit": code, "stderr": err[:200]}))
        cases.append(("json-schema", isinstance(d, dict)
                      and d.get("schemaVersion") == SCHEMA,
                      {"keys": sorted(d.keys()) if isinstance(d, dict) else out[:200]}))
        if isinstance(d, dict):
            cases.append(("dedupe-last-wins",
                          d.get("rowsParsed") == 10 and d.get("rowsDeduped") == 9,
                          {"parsed": d.get("rowsParsed"),
                           "deduped": d.get("rowsDeduped")}))
            cases.append(("window-filter",
                          d.get("rowsInWindow") == 8,
                          {"inWindow": d.get("rowsInWindow"),
                           "window": d.get("window")}))
            agents = d.get("agents") or {}
            devin = agents.get("devin") or {}
            codex = agents.get("codex") or {}
            run = agents.get("devinrun") or {}
            cases.append(("devin-verdict-dist",
                          devin.get("total") == 5
                          and (devin.get("verdicts") or {}).get("UNKNOWN") == 2
                          and (devin.get("verdicts") or {}).get("PARTIAL") == 1
                          and (devin.get("verdicts") or {}).get("FAIL") == 1
                          and (devin.get("verdicts") or {}).get("DONE") == 1,
                          {"devin": devin}))
            cases.append(("codex-unknown-ratio",
                          codex.get("total") == 2
                          and (codex.get("verdicts") or {}).get("DONE") == 1
                          and abs((codex.get("unknownRatio") or 0) - 0.5) < 1e-6,
                          {"codex": codex}))
            cases.append(("devinrun-hold",
                          run.get("total") == 1
                          and (run.get("verdicts") or {}).get("HOLD") == 1,
                          {"devinrun": run}))
            reps = {(r.get("agent"), r.get("topic")): r
                    for r in (d.get("repeatedTopics") or [])}
            rep = reps.get(("devin", "assist-memory-sync"))
            cases.append(("repeat-topic-3x",
                          rep is not None and rep.get("count") == 3,
                          {"repeatedTopics": d.get("repeatedTopics")}))
            att = {(a.get("agent"), a.get("verdict")) for a in
                   (d.get("attention") or [])}
            cases.append(("partial-hold-list",
                          ("devin", "PARTIAL") in att and ("devinrun", "HOLD") in att,
                          {"attention": d.get("attention")}))
        else:
            for name in ("dedupe-last-wins", "window-filter", "devin-verdict-dist",
                         "codex-unknown-ratio", "devinrun-hold",
                         "repeat-topic-3x", "partial-hold-list"):
                cases.append((name, False, {"stdout": out[:200]}))
        md_path = root / "data" / "agent-digest" / "rollup" / "WEEKLY_20251101.md"
        md_lines = md_path.read_text(encoding="utf-8").splitlines() \
            if md_path.is_file() else []
        cases.append(("weekly-md-written",
                      md_path.is_file() and 1 <= len(md_lines) <= 120,
                      {"exists": md_path.is_file(), "lines": len(md_lines)}))
        cases.append(("weekly-md-content",
                      any("assist-memory-sync" in l for l in md_lines)
                      and any("devin" in l and "UNKNOWN" in l for l in md_lines),
                      {"head": md_lines[:3]}))
        json_path = root / "data" / "agent-digest" / "rollup" / "WEEKLY_20251101.json"
        cases.append(("weekly-json-written", json_path.is_file(),
                      {"exists": json_path.is_file()}))
        cases.append(("index-readonly", sha256(index_path) == before, {}))

    # --- empty root: no INDEX.md -> graceful, exit 0, zeroed payload ---
    with tempfile.TemporaryDirectory() as tmp:
        root = make_root(tmp, None)
        code, out, err = run_tool("--root", str(root), "--json")
        d = load_json(out)
        cases.append(("empty-root-exit0", code == 0 and isinstance(d, dict)
                      and d.get("rowsInWindow") == 0
                      and "Traceback" not in err,
                      {"exit": code, "stderr": err[:200]}))

    # --- live root: real INDEX.md parses, index file untouched ---
    real_index = ROOT / "data" / "agent-digest" / "INDEX.md"
    if real_index.is_file():
        before = sha256(real_index)
        code, out, err = run_tool("--root", str(ROOT), "--json", "--days", "7")
        d = load_json(out)
        ok = (code == 0 and isinstance(d, dict)
              and isinstance(d.get("rowsInWindow"), int)
              and isinstance(d.get("agents"), dict))
        cases.append(("live-root-parse", ok,
                      {"exit": code, "inWindow": (d or {}).get("rowsInWindow"),
                       "stderr": err[:160]}))
        cases.append(("live-index-readonly", sha256(real_index) == before, {}))

    failed = [n for n, ok, _ in cases if not ok]
    for n, ok, o in cases:
        print(f"{'PASS' if ok else 'FAIL'} {n} :: "
              f"{json.dumps(o, ensure_ascii=False)[:200]}")
    print(f"{len(cases) - len(failed)}/{len(cases)} cases behaved")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
