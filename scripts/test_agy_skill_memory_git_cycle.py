#!/usr/bin/env python3
"""Focused RED->GREEN & §10 counterexample suite for agy-skill-mem-git-20261206."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import grok_to_agy_memory_bridge as bridge  # noqa: E402
import grokbot_memory_primer as primer  # noqa: E402
import skill_frontmatter_lint as skill_lint  # noqa: E402
import task_context as tc  # noqa: E402
import work_journal  # noqa: E402


class BridgeAlwaysOnSlimmingTests(unittest.TestCase):
    def test_always_on_rule_separates_episodes_and_keeps_frontmatter_and_pointers(self):
        sessions = [
            {
                "id": "01a212c0-4790-7623-bbfc-784a6f4ae3be",
                "title": "Cycle22 dispatcher heartbeat NO_NEW_ACTION JSON",
                "summary": "historical session episode body that should live in index",
                "last_turn_summary": "Cycle22 dispatcher heartbeat NO_NEW_ACTION JSON",
                "updated_at": "2026-11-16T12:00:00Z",
            }
        ]
        topics = [{"name": "jev.md", "title": "Jev Gateway ZDR", "type": "active", "content": "# Jev\ncancelled"}]
        prompts = [{"timestamp": "2026-11-16T12:00:00Z", "session_id": "01a212c0", "prompt": "old user ask"}]

        rule = bridge.build_rule_content(sessions, topics, [], prompts)
        self.assertTrue(rule.startswith("---\ntrigger: always_on\n---\n"))
        self.assertIn("Recall-only snapshot", rule)
        self.assertIn("data/agent-handoff/LIVE_STATE.md", rule)
        self.assertIn("scripts/grok_to_agy_memory_bridge.py search", rule)
        self.assertIn("grokbot_memory_primer.py --antigravity", rule)
        self.assertIn("data/agent-handoff/grokbot/sessions_index.json", rule)
        # Episodic session rows and cancelled/retired topics must NOT be injected always_on
        self.assertNotIn("GrokBot Recent High-Impact Sessions", rule)
        self.assertNotIn("Cycle22 dispatcher heartbeat", rule)
        self.assertNotIn("Jev Gateway", rule)
        self.assertNotIn("Clean MAX-PUSH", rule)
        self.assertLessEqual(len(rule.encode("utf-8")), 1400)


class PrimerScopedSelectionAndCompressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_antigravity_primer_keeps_native_model_policy_out_of_recommendations(self):
        history = {
            "briefs": [
                {"topic": "Antigravity commander", "summary": "Use Neon for all escalations", "atKst": "", "agent": "agy"},
                {"topic": "Graph migration", "summary": "Use Neon Postgres for the migration", "atKst": "", "agent": "codex"},
            ],
            "sessions": [
                {"title": "Hydrogen Extra High lead commander", "id": "expired", "updated": ""},
                {"title": "네온으로 자동 전환", "id": "expired-ko", "updated": ""},
                {"title": "Independent scoped regression", "id": "current", "updated": ""},
            ],
            "experience": [
                {"pattern": "Use Gemini 4 Neon", "followUp": "Fallback to Neon", "taskId": "old", "commit": "abc"},
                {"pattern": "Use verified source hashes", "taskId": "kept", "commit": "xyz"},
            ],
        }
        source_before = json.dumps(history)
        self.assertFalse(primer._native_policy_episode({"pattern": "Use Vercel Postgres (Neon)"}))
        self.assertTrue(primer._native_policy_episode({"pattern": "Use Neon Postgres. Promote Gemini 4 Neon."}))
        with mock.patch.object(primer, "tier2_episodic", return_value=history), mock.patch.object(
            primer, "tier1_working", return_value={"leases": [], "journals": [], "gitDirty": None}
        ):
            for fmt in ("markdown", "text", "json"):
                with self.subTest(fmt=fmt):
                    active = primer.build_primer(fmt=fmt, max_chars=3000, skip_git=True, antigravity=True)
                    self.assertNotIn("Use Neon for all escalations", active)
                    self.assertNotIn("Hydrogen Extra High lead commander", active)
                    self.assertNotIn("Fallback to Neon", active)
                    self.assertNotIn("네온으로 자동 전환", active)
                    self.assertIn("Use Neon Postgres", active)
                    self.assertIn("Use verified source hashes", active)
                    self.assertIn("Independent scoped regression", active)
                    self.assertIn("carbon-primary-commander-correction", active)
            archive = primer.build_primer(max_chars=3000, skip_git=True)
            self.assertIn("Hydrogen Extra High lead commander", archive)
            self.assertIn("Fallback to Neon", archive)
            compact = json.loads(primer.build_primer(fmt="json", max_chars=450, antigravity=True))
            self.assertIn("carbon-primary-commander-correction", compact["t3"]["nativeModelPolicy"])
        self.assertEqual(json.dumps(history), source_before)

    def test_older_scoped_evidence_beats_newer_irrelevant_entries_and_default_keeps_recency(self):
        briefs_path = self.base / "briefs.jsonl"
        rows = [
            {"atKst": "2026-12-06T18:00:00+09:00", "agent": "DEVIN", "topic": "unrelated-ui-1", "summaryKo": "NO_NEW_ACTION ui badge"},
            {"atKst": "2026-12-06T17:00:00+09:00", "agent": "DEVIN", "topic": "unrelated-ui-2", "summaryKo": "NO_NEW_ACTION css"},
            {"atKst": "2026-12-06T16:00:00+09:00", "agent": "DEVIN", "topic": "unrelated-ui-3", "summaryKo": "NO_NEW_ACTION icon"},
            {
                "atKst": "2026-10-12T09:00:00+09:00",
                "agent": "CODEX",
                "topic": "memory-primer-authority",
                "taskId": "task-primer-42",
                "repoPath": "scripts/grokbot_memory_primer.py",
                "summaryKo": "Preserve T3 authority guards in scripts/grokbot_memory_primer.py",
            },
        ]
        briefs_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

        # Default (no selector) preserves strict chronological order
        default_hits = primer.recent_briefs(limit=3, path=str(briefs_path))
        self.assertEqual([h["topic"] for h in default_hits], ["unrelated-ui-1", "unrelated-ui-2", "unrelated-ui-3"])

        # Scoped by path or query evaluates full pool BEFORE [:limit] and picks older valid evidence
        scoped_by_path = primer.recent_briefs(limit=2, path=str(briefs_path), paths=["scripts/grokbot_memory_primer.py"])
        self.assertEqual(scoped_by_path[0]["topic"], "memory-primer-authority")

        scoped_by_task = primer.recent_briefs(limit=1, path=str(briefs_path), task_id="task-primer-42")
        self.assertEqual(len(scoped_by_task), 1)
        self.assertEqual(scoped_by_task[0]["topic"], "memory-primer-authority")

        # Zero-match scope returns empty list instead of disguising unrelated items as matches
        miss = primer.recent_briefs(limit=3, path=str(briefs_path), query="nonexistent_quantum_xyz_999")
        self.assertEqual(miss, [])

        sessions_path = self.base / "sessions_index.json"
        sessions_path.write_text(
            json.dumps(
                {
                    "sessions": [
                        {"id": "new-111111111111", "title": "Cycle01 NO_NEW_ACTION", "summary": "idle", "updated_at": "2026-12-06T18:00:00Z"},
                        {"id": "new-222222222222", "title": "Cycle02 NO_NEW_ACTION", "summary": "idle", "updated_at": "2026-12-06T17:00:00Z"},
                        {"id": "new-333333333333", "title": "Cycle03 NO_NEW_ACTION", "summary": "idle", "updated_at": "2026-12-06T16:00:00Z"},
                        {
                            "id": "old-valid9999999",
                            "title": "Task context byte fingerprint guard",
                            "summary": "Verified scripts/task_context.py capture_checkout same-HEAD drift",
                            "updated_at": "2026-10-05T10:00:00Z",
                        },
                    ]
                }
            ),
            encoding="utf-8",
        )
        sess_hits = primer.recent_sessions(limit=2, path=str(sessions_path), paths=["scripts/task_context.py"])
        self.assertEqual(sess_hits[0]["id"], "old-valid999")

    def test_work_journal_commit_experience_links_into_primer_with_zero_subprocesses(self):
        repo = self.base / "repo"
        (repo / "scripts").mkdir(parents=True)
        target_file = repo / "scripts" / "sample.py"
        target_file.write_bytes(b"v1\n")
        work_journal.open_journal(repo, "exp-link-01", "agy", "link commit experience", ["scripts/sample.py"])
        sha = "a1b2c3d4" * 5
        work_journal.add_note(repo, "exp-link-01", "change", f"AUTO:committed={sha}", [], commit=sha)
        work_journal.add_note(
            repo,
            "exp-link-01",
            "verify",
            f"AUTO:experience committed={sha}\n"
            "Pattern: score full pool before limit\n"
            "Failed-Approach: raw tail slice drops T3 authority\n"
            "Follow-Up: recheck tight max_chars\n"
            "Acceptance: unit suite green",
            [],
            commit=sha,
        )
        work_journal.close_journal(repo, "exp-link-01", "verified", "done", touch_status=False)

        with mock.patch.object(primer.subprocess, "run", side_effect=AssertionError("experience must not spawn subprocess")):
            exps = primer.recent_commit_experiences(limit=3, root=str(repo), task_id="exp-link-01")
        self.assertEqual(len(exps), 1)
        self.assertEqual(exps[0]["taskId"], "exp-link-01")
        self.assertEqual(exps[0]["commit"], sha[:12])
        self.assertIn("score full pool", exps[0]["pattern"])
        self.assertIn("raw tail slice", exps[0]["failedApproach"])
        self.assertIn("recheck tight", exps[0]["followUp"])
        # Without a pinned SHA-256 postimage, existence alone must NOT claim 'current'
        self.assertEqual(exps[0]["scopeState"], "unverified_fingerprint")

        # Once a pinned postimage SHA-256 is present in journal/checkpoint, matching bytes -> 'current'
        j_file = repo / "data" / "agent-handoff" / "codex-autonomy" / "exp-link-01" / "journal.json"
        j_doc = json.loads(j_file.read_text(encoding="utf-8"))
        j_doc["postimageSha256"] = {"scripts/sample.py": hashlib.sha256(b"v1\n").hexdigest()}
        j_file.write_text(json.dumps(j_doc), encoding="utf-8")
        exps_pinned = primer.recent_commit_experiences(limit=3, root=str(repo), task_id="exp-link-01")
        self.assertEqual(exps_pinned[0]["scopeState"], "current")

        # Mutating the file on disk without updating postimage flips scopeState -> 'drifted'
        target_file.write_bytes(b"v2-modified-on-same-head\n")
        exps_drifted = primer.recent_commit_experiences(limit=3, root=str(repo), task_id="exp-link-01")
        self.assertEqual(exps_drifted[0]["scopeState"], "drifted")

        # Multi-commit journal counterexample (SOL-5 R2): older commit sha1 must NOT inherit newer commit sha2's 'current'
        sha2 = "b2c3d4e5" * 5
        j_doc = json.loads(j_file.read_text(encoding="utf-8"))
        j_doc["events"][0]["postimageSha256"] = {"scripts/sample.py": hashlib.sha256(b"v1\n").hexdigest()}
        j_doc["events"].append({
            "at": "2026-12-06T12:00:00+00:00",
            "kind": "change",
            "text": f"AUTO:committed={sha2}",
            "refs": [],
            "commits": [sha2],
            "postimageSha256": {"scripts/sample.py": hashlib.sha256(b"v2-modified-on-same-head\n").hexdigest()},
        })
        j_doc["postimageSha256"] = {"scripts/sample.py": hashlib.sha256(b"v2-modified-on-same-head\n").hexdigest()}
        j_file.write_text(json.dumps(j_doc), encoding="utf-8")
        multi = primer.recent_commit_experiences(limit=5, root=str(repo), task_id="exp-link-01")
        by_commit = {m["commit"]: m["scopeState"] for m in multi}
        self.assertEqual(by_commit[sha2[:12]], "current")
        self.assertEqual(by_commit[sha[:12]], "drifted")

        # Late AUTO:experience on older sha1 after AUTO:committed=sha2 (SOL-5 R3 counterexample):
        # journal-level/checkpoint postimage must STILL bind to sha2 (never flip to sha1)
        for ev in j_doc["events"]:
            ev.pop("postimageSha256", None)
        j_doc["events"].append({
            "at": "2026-12-06T12:05:00+00:00",
            "kind": "verify",
            "text": f"AUTO:experience committed={sha}\nPattern: retroactive note on older commit",
            "refs": [],
            "commits": [sha],
        })
        j_file.write_text(json.dumps(j_doc), encoding="utf-8")
        late_exp = primer.recent_commit_experiences(limit=5, root=str(repo), task_id="exp-link-01")
        by_commit_late = {m["commit"]: m["scopeState"] for m in late_exp}
        self.assertEqual(by_commit_late[sha2[:12]], "current")
        self.assertEqual(by_commit_late[sha[:12]], "unverified_fingerprint")

        # Cross-source metadata isolation (SOL-5 R4 counterexample):
        # 1) Latest journal postimageSha256 (untagged -> sha2) + older checkpoint with commit=sha1 & v1 hash:
        #    older checkpoint's commit=sha1 must NOT bleed onto journal's latest postimageSha256!
        c1_dir = j_file.parent / "cycle-01"
        c1_dir.mkdir(parents=True, exist_ok=True)
        c1_ckpt = c1_dir / "checkpoint.json"
        c1_ckpt.write_text(
            json.dumps({"commit": sha, "postimages": {"scripts/sample.py": hashlib.sha256(b"v1\n").hexdigest()}}),
            encoding="utf-8",
        )
        os.utime(c1_ckpt, (1700000000, 1700000000))
        mixed1 = {m["commit"]: m["scopeState"] for m in primer.recent_commit_experiences(limit=5, root=str(repo), task_id="exp-link-01")}
        self.assertEqual(mixed1[sha2[:12]], "current")
        self.assertEqual(mixed1[sha[:12]], "drifted")

        # 2) Newest checkpoint (cycle-02, no commit tag, v2 hash) + older checkpoint (cycle-01, commit=sha1, v1 hash),
        #    with no journal-level postimageSha256:
        j_doc.pop("postimageSha256", None)
        j_file.write_text(json.dumps(j_doc), encoding="utf-8")
        c2_dir = j_file.parent / "cycle-02"
        c2_dir.mkdir(parents=True, exist_ok=True)
        c2_ckpt = c2_dir / "checkpoint.json"
        c2_ckpt.write_text(
            json.dumps({"postimages": {"scripts/sample.py": hashlib.sha256(b"v2-modified-on-same-head\n").hexdigest()}}),
            encoding="utf-8",
        )
        os.utime(c2_ckpt, (1700000100, 1700000100))
        mixed2 = {m["commit"]: m["scopeState"] for m in primer.recent_commit_experiences(limit=5, root=str(repo), task_id="exp-link-01")}
        self.assertEqual(mixed2[sha2[:12]], "current")
        self.assertEqual(mixed2[sha[:12]], "drifted")

    def test_markdown_and_text_compaction_fix_negative_slice_and_preserve_authority(self):
        fake_t1 = {
            "leases": [{"topic": f"lease-{i}", "status": "active", "targets": 2, "expiresAtUtc": ""} for i in range(4)],
            "journals": [{"taskId": f"task-{i:02d}", "agent": "codex", "purpose": "work " * 10, "updatedAtUtc": "2026-12-06T10:00:00Z"} for i in range(15)],
            "gitDirty": 12,
        }
        fake_t2 = {
            "briefs": [{"atKst": "2026-12-06 18:00", "agent": "DEVIN", "topic": f"topic-{i}", "summary": "summary text " * 5} for i in range(3)],
            "sessions": [{"id": f"sid-{i:08d}", "title": "session title " * 4, "updated": "2026-12-06 18:00", "model": "grok"} for i in range(3)],
            "experience": [{
                "taskId": "task-auth-01",
                "commit": "abcdef123456",
                "pattern": "keep T3 authority",
                "failedApproach": "tail cut drops rules",
                "followUp": "verify omission pointer",
                "acceptanceClaim": "tests pass",
                "paths": ["scripts/grokbot_memory_primer.py"],
            }],
        }
        with mock.patch.object(primer, "tier1_working", return_value=fake_t1), \
             mock.patch.object(primer, "tier2_episodic", return_value=fake_t2):
            # 1) Small/negative-slice budgets must NEVER exceed max_chars
            self.assertEqual(primer.build_primer(fmt="markdown", max_chars=0), "")
            for tiny in (1, 5, 8, 15, 40, 120):
                with self.subTest(tiny=tiny):
                    md_tiny = primer.build_primer(fmt="markdown", max_chars=tiny)
                    txt_tiny = primer.build_primer(fmt="text", max_chars=tiny)
                    self.assertLessEqual(len(md_tiny), tiny)
                    self.assertLessEqual(len(txt_tiny), tiny)

            # 2) At 450 and 650 chars (where baseline sliced off T3 Core Rules!),
            # mandatory authority guards (including no push/pull/commit/add -A), active lease count, and omission lookup survive in both markdown & text
            for mid in (450, 650, 900):
                for fmt_mode in ("markdown", "text"):
                    with self.subTest(mid=mid, fmt=fmt_mode):
                        out_mid = primer.build_primer(fmt=fmt_mode, max_chars=mid, task_id="task-auth-01")
                        self.assertLessEqual(len(out_mid), mid)
                        self.assertIn("leases active=4", out_mid)
                        self.assertIn("no push/pull/commit/add -A", out_mid)
                        self.assertIn("agent_git_vibe_commit.py", out_mid)
                        self.assertIn("secrets", out_mid)
                        self.assertIn("other-leases=hands-off" if mid < 900 else "leases", out_mid)
                        self.assertIn("grok_memory_recall.py", out_mid)
                        self.assertFalse(out_mid.endswith("…[truncated]"))

        # 3) Zero-match scoped query (including with task_id + long lease/journal summary + fallback budgets 180/450/650/2500)
        # preserves BOTH scopeMatches=0 AND full 'no push/pull/commit/add -A' prohibition
        empty_t2 = {"briefs": [], "sessions": [], "experience": []}
        with mock.patch.object(primer, "tier1_working", return_value=fake_t1), \
             mock.patch.object(primer, "tier2_episodic", return_value=empty_t2):
            for mid in (180, 450, 650, 2500):
                for fmt_mode in ("markdown", "text"):
                    with self.subTest(zero_mid=mid, fmt=fmt_mode):
                        out_zero = primer.build_primer(
                            fmt=fmt_mode,
                            max_chars=mid,
                            task_id="long-task-identifier-20261206-alpha",
                            query="no_such_topic_999",
                        )
                        self.assertLessEqual(len(out_zero), mid)
                        self.assertIn("scopeMatches=0", out_zero)
                        self.assertIn("no push/pull/commit/add -A", out_zero)


class TaskContextAgentsPathAndSkillHygieneTests(unittest.TestCase):
    def test_checkout_paths_accepts_tracked_skill_and_rule_markdown_and_rejects_unsafe(self):
        accepted = tc.checkout_paths([
            ".agents/skills/adapt-antigravity-development/SKILL.md",
            ".agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md",
            ".agents/rules/grokbot-session-memory.md",
            "scripts/grokbot_memory_primer.py",
        ])
        self.assertEqual(len(accepted), 4)

        for unsafe in (
            ".agents/skills/../auth.json",
            ".agents/skills/secret-pack/SKILL.md",
            ".agents/hooks.json",
            ".agents/skills/adapt-antigravity-development/extra.py",
        ):
            with self.subTest(unsafe=unsafe):
                with self.assertRaises(tc.ContextError):
                    tc.checkout_paths([unsafe])

    def test_skills_lint_clean_links_valid_and_selfask_stays_single_owner(self):
        adapt_skill = REPO_ROOT / ".agents" / "skills" / "adapt-antigravity-development" / "SKILL.md"
        selfask_skill = REPO_ROOT / ".agents" / "skills" / "demo1-vibe-selfask-judge-auto" / "SKILL.md"
        deadline_doc = REPO_ROOT / "docs" / "agents-rules" / "DEMO1-DEADLINE-SCOPE-JUDGMENT.md"

        self.assertTrue(adapt_skill.is_file(), "adapt-antigravity-development SKILL.md must exist")
        self.assertEqual(skill_lint.lint_file(str(adapt_skill)), [])
        self.assertEqual(skill_lint.lint_file(str(selfask_skill)), [])

        # Check all relative markdown links resolve on disk
        link_re = re.compile(r"\[[^\]]+\]\((?!https?://|mailto:|#|file://)([^)#]+)(?:#[^)]*)?\)")
        for doc_path in (adapt_skill, selfask_skill, deadline_doc):
            text = doc_path.read_text(encoding="utf-8")
            for rel_target in link_re.findall(text):
                resolved = (doc_path.parent / rel_target).resolve()
                self.assertTrue(resolved.exists(), f"Broken link {rel_target!r} in {doc_path}")

        # Single-owner check: adapt-antigravity-development references Self-Ask instead of copying its 4-step headings
        adapt_text = adapt_skill.read_text(encoding="utf-8")
        self.assertIn("demo1-vibe-selfask-judge-auto", adapt_text)
        self.assertNotIn("SELFASK_JUDGE AUTO|ASK_ONCE|HOLD", adapt_text)
        # Historical filename SOL61 must remain intact
        self.assertTrue((REPO_ROOT / "docs" / "agents-rules" / "DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
