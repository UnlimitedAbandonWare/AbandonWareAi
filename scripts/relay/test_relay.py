"""relay test_relay.py — stdlib unittest for scripts/relay.

Covers: dedup (same files+claim twice -> one item), triage routing
(hot file -> owning role), adapter swap (roles edit changes owner+brief tag),
stale flag, Codex guard-budget clause, PARTIAL x3 escalation.

Fixtures under scripts/relay/fixtures/: masked copies of recent real
data/agent-handoff reports (devin-agy-*, devin-black-photo-*) plus one
synthetic codex-run summary.json marked 'synthetic'.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.relay import brief, close, core, ingest, status, triage  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def make_cfg(**over):
    cfg = json.loads(json.dumps(core.DEFAULT_CONFIG))
    cfg["adapters"] = {
        "devin": {
            "enabled": True,
            "brief_agent_tag": "DEVIN",
            "output_globs": ["in/devin-report.md"],
            "handoff": {"kind": "queue_append", "queue": "data/agent-queue/devin.md"},
        },
        "codex": {
            "enabled": True,
            "brief_agent_tag": "CODEX",
            "output_globs": ["in/codex-run/summary.json"],
            "handoff": {"kind": "dispatch", "script": "x.ps1", "auto_run": False},
        },
        "grok-cli": {
            "enabled": True,
            "brief_agent_tag": "GROK",
            "output_globs": ["in/grok/*.md"],
            "handoff": {"kind": "file_drop", "dir": "drops"},
        },
        "grok-super": {"enabled": False, "output_globs": [], "handoff": {"kind": "none"}},
    }
    cfg["hot_files"] = {"main/java/com/example/lms/config/LangChainConfig.java": "precise-patch",
                        "LangChainConfig.java": "precise-patch"}
    cfg.update(over)
    return cfg


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


REPORT_A = """# report
상태: PARTIAL — chat.js fallback patch applied, runtime re-check pending
FILES_TOUCHED:
- scripts/foo_bar.py
- main/java/com/example/lms/config/LangChainConfig.java
A1 PARTIAL evidence exit 0 12/12
"""

REPORT_B = """# status
state: DONE — display snapshot fastpath verified
변경: scripts/other_tool.py
A1 PASS exit 0 9/9
"""


class RelayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="relay-test-"))
        self.cfg = make_cfg()
        (self.tmp / "data/agent-queue").mkdir(parents=True, exist_ok=True)
        write(self.tmp, "data/agent-queue/devin.md",
              "# queue\n\n## 큐\n\n- [x] old item | abc | P1 | user | done\n")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _seed_inbox(self, item):
        core.append_jsonl(core.state_dir(self.tmp) / core.INBOX, item)

    # 1. dedup: same files+claim twice -> one inbox row
    def test_dedup_same_claim_files(self):
        write(self.tmp, "in/devin-report.md", REPORT_A)
        r1 = ingest.cmd_ingest(self.tmp, self.cfg)
        r2 = ingest.cmd_ingest(self.tmp, self.cfg)
        self.assertEqual(r1["added"], 1)
        self.assertEqual(r2["added"], 0)
        self.assertEqual(r2["inbox_total"], 1)

    # 2. triage: hot file forces owning role even when type says otherwise
    def test_triage_hot_file_routing(self):
        item = {
            "id": "h0t", "source_agent": "devin", "type": "finding",
            "claim": "verify LangChainConfig branch", "files_touched":
                ["main/java/com/example/lms/config/LangChainConfig.java"],
            "evidence": [], "severity": "low", "goal_key": "gk1",
        }
        self._seed_inbox(item)
        out = triage.cmd_triage(self.tmp, self.cfg)
        self.assertEqual(out["added"], 1)
        self.assertEqual(out["items"][0]["role"], "precise-patch")

    # 3. adapter swap: roles edit changes owner and PASTE tag
    def test_adapter_swap_changes_owner(self):
        item = {
            "id": "swp1", "source_agent": "devin", "type": "fix",
            "claim": "patch scripts/foo_bar.py boundary",
            "files_touched": ["scripts/foo_bar.py"],
            "evidence": ["exit 0"], "severity": "low", "goal_key": "gk2",
        }
        self._seed_inbox(item)
        triage.cmd_triage(self.tmp, self.cfg)
        q = core.read_jsonl(core.state_dir(self.tmp) / core.QUEUE)[0]
        self.assertEqual(q["owner"], "codex")
        text1 = brief.render_brief(self.cfg, q)
        self.assertIn("PASTE_CODEX" if False else "CODEX", text1)
        cfg2 = make_cfg(roles={"precise-patch": "grok-cli",
                               "live-verify": "grok-cli", "doc": "grokbot"})
        q2 = dict(q, owner=triage.owner_for_role(cfg2, "precise-patch"))
        self.assertEqual(q2["owner"], "grok-cli")
        text2 = brief.render_brief(cfg2, q2)
        self.assertIn("→ GROK", text2)

    # 4. stale flag on old queue rows
    def test_stale_flag(self):
        rec = {
            "schemaVersion": "awx.orch.ticket.v1", "id": "relay-old1",
            "owner": "codex", "state": "OPEN", "targets": ["scripts/x.py"],
            "dependencies": [], "role": "precise-patch", "claim": "old item",
            "severity": "low", "source_item": "old1", "goal_key": "gko",
            "updatedAtKst": "2020-01-01 00:00:00 KST", "result": None,
        }
        core.append_jsonl(core.state_dir(self.tmp) / core.QUEUE, rec)
        text = status.render_board(self.tmp, self.cfg, "relay-test")
        self.assertIn("STALE", text)

    # 5. Codex brief carries the guard-budget clause; others do not
    def test_codex_guard_budget_clause(self):
        rec = {"id": "relay-g1", "owner": "codex", "role": "precise-patch",
               "claim": "fix thing", "targets": ["scripts/a.py"],
               "evidence": [], "source_item": "g1", "source_agent": "devin",
               "severity": "low", "raw_ref": "x"}
        text = brief.render_brief(self.cfg, rec)
        self.assertIn(brief.GUARD_BUDGET_CLAUSE, text)
        rec2 = dict(rec, owner="grok-cli")
        text2 = brief.render_brief(self.cfg, rec2)
        self.assertNotIn(brief.GUARD_BUDGET_CLAUSE, text2)
        # lint: generated brief must not FAIL brief_lint
        ok, _findings = brief.lint_pass(text, "PASTE_CODEX_x_20261013.txt")
        self.assertNotEqual(ok, False)

    # 6. PARTIAL x same-goal threshold -> escalation ticket + queue line
    def test_partial3_escalation(self):
        ev = write(self.tmp, "data/agent-relay/ev.md", "evidence")
        ids = []
        for n in range(3):
            rec = {
                "schemaVersion": "awx.orch.ticket.v1", "id": f"relay-e{n}",
                "owner": "codex", "state": "OPEN", "targets": ["scripts/e.py"],
                "dependencies": [], "role": "precise-patch",
                "claim": "same goal retries", "severity": "medium",
                "source_item": f"e{n}", "goal_key": "samegoal",
                "updatedAtKst": core.kst_now(), "result": None,
                "escalated": False,
            }
            core.append_jsonl(core.state_dir(self.tmp) / core.QUEUE, rec)
            ids.append(rec["id"])
        out = None
        for rid in ids:
            out, code = close.cmd_close(self.tmp, self.cfg, rid, str(ev), "PARTIAL")
            self.assertEqual(code, 0)
        self.assertIn("escalation", out)
        self.assertEqual(out["same_goal_partial_count"], 3)
        tickets = list((self.tmp / "data/agent-queue").glob("orch-ticket-relay-esc-*.json"))
        self.assertTrue(tickets, "escalation orch-ticket missing")
        t = json.loads(tickets[0].read_text(encoding="utf-8-sig"))
        self.assertEqual(t["schemaVersion"], "awx.orch.ticket.v1")
        md = (self.tmp / "data/agent-queue/devin.md").read_text(encoding="utf-8")
        self.assertIn("ESC relay", md)

    # 7. real fixture reports ingest end-to-end (masked copies)
    def test_fixture_reports_ingest(self):
        fx = sorted(FIXTURES.glob("*.md"))
        self.assertTrue(fx, "fixtures missing")
        self.cfg["adapters"] = {
            "devin": {"enabled": True, "brief_agent_tag": "DEVIN",
                      "output_globs": [str(FIXTURES / "*.md")],
                      "handoff": {"kind": "none"}}
        }
        out = ingest.cmd_ingest(self.tmp, self.cfg)
        self.assertGreaterEqual(out["added"], len(fx))
        self.assertEqual(out["added"], len(fx))

    # 9. session-stale: shared predicate (no STATUS + old journal + no live lease)
    def test_session_stale_column(self):
        task = "devin-withered-abc123"
        ledger = self.tmp / "data" / "agent-handoff" / task
        ledger.mkdir(parents=True)
        journal = ledger / "journal.json"
        journal.write_text('{"status":"in_progress"}', encoding="utf-8")
        old = core.dt.datetime.now(core.KST) - core.dt.timedelta(hours=5)
        ts = old.timestamp()
        import os as _os
        _os.utime(journal, (ts, ts))
        rec = {
            "schemaVersion": "awx.orch.ticket.v1", "id": "relay-st1",
            "owner": "codex", "state": "DISPATCHED", "targets": [],
            "dependencies": [], "role": "precise-patch", "claim": task,
            "severity": "medium", "source_item": "st1", "goal_key": "gks",
            "updatedAtKst": core.kst_now(), "result": None,
            "raw_ref": f"data/agent-handoff/{task}/journal.json",
        }
        core.append_jsonl(core.state_dir(self.tmp) / core.QUEUE, rec)
        text = status.render_board(self.tmp, self.cfg, "relay-test")
        self.assertIn("STALE", text)
        # control: STATUS file present -> not stale
        (ledger / "STATUS.md").write_text("상태: DONE\n", encoding="utf-8")
        text2 = status.render_board(self.tmp, self.cfg, "relay-test")
        self.assertNotIn("STALE", text2)

    # 8. brief handoff queue_append adds one line, never rewrites old ones
    def test_brief_queue_append(self):
        rec = {
            "schemaVersion": "awx.orch.ticket.v1", "id": "relay-q1",
            "owner": "devin", "state": "OPEN", "targets": ["scripts/a.py"],
            "dependencies": [], "role": "doc", "claim": "write doc",
            "severity": "low", "source_item": "q1", "goal_key": "gkq",
            "updatedAtKst": core.kst_now(), "result": None,
        }
        core.append_jsonl(core.state_dir(self.tmp) / core.QUEUE, rec)
        out, code = brief.cmd_brief(self.tmp, self.cfg, "relay-q1")
        self.assertEqual(code, 0)
        self.assertEqual(out["lint"], "PASS")
        md = (self.tmp / "data/agent-queue/devin.md").read_text(encoding="utf-8")
        self.assertIn("PASTE_DEVIN_", md)
        self.assertIn("- [x] old item", md)


if __name__ == "__main__":
    unittest.main()
