# -*- coding: utf-8 -*-
import json, os, subprocess, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__)); KIT = os.path.dirname(HERE)
sys.path.insert(0, KIT)
import absorb


def mkplugin(d):
    def w(p, t):
        os.makedirs(os.path.dirname(os.path.join(d, p)), exist_ok=True); open(os.path.join(d, p), "w", encoding="utf-8").write(t)
    w("hooks/hooks.json", json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "node \"${CLAUDE_PLUGIN_ROOT}/scripts/g/g.cjs\""}]}]}}))
    w("scripts/g/g.cjs", "// guard\nprocess.exit(2)\n")
    for i in range(12):
        w("skills/s%d/SKILL.md" % i, "---\nname: s%d\ndescription: d\n---\nbody" % i * (i + 1))
        w("skills/s%d/references/r.md" % i, "x" * (500 * (i + 1)))
    return d


class T(unittest.TestCase):
    def test_analyze(self):
        with tempfile.TemporaryDirectory() as d:
            inv = absorb.analyze(mkplugin(d))
            self.assertEqual(inv["hooks"][0]["event"], "PreToolUse"); self.assertEqual(len(inv["skills"]), 12)
            self.assertIn("blocks(exit2)", [t for f in inv["files"] if f["path"].endswith("g.cjs") for t in f["tags"]])

    def test_partition_disjoint_complete(self):
        with tempfile.TemporaryDirectory() as d:
            inv = absorb.analyze(mkplugin(d)); fl = absorb.text_files(inv)
            for n in (1, 3, 7, 20, 100):
                parts = absorb.partition(fl, n)
                flat = [r["path"] for p in parts for r in p]
                self.assertEqual(sorted(flat), sorted(r["path"] for r in fl)); self.assertEqual(len(flat), len(set(flat)))
                self.assertLessEqual(len(parts), min(n, len(fl))); self.assertTrue(all(parts))

    def test_fanout_and_collect(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as root:
            plug = mkplugin(d)
            r = subprocess.run([sys.executable, "-B", os.path.join(KIT, "absorb.py"), "--root", root, "fanout", "--plugin", plug, "--run", "u1", "--devin", "5"], capture_output=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            man = json.load(open(os.path.join(root, "var", "skill_absorb", "runs", "u1", "manifest.json")))
            self.assertEqual((man["codex_lanes"], man["devin_lanes"]), (8, 5))
            self.assertTrue(all(os.path.exists(l["spec"]) for l in man["lanes"]))
            lane = man["lanes"][0]["lane"]; od = os.path.join(root, "data", "agent-handoff", "skill-absorb-u1", lane); os.makedirs(od)
            json.dump({"lane": lane, "status": "DONE", "files_read": ["a"], "dropped": [{"item": "x", "why": "y"}],
                       "strengths": [{"id": "S1", "title": "A guard", "impact": 5, "effort": 1, "risk": 1, "evidence": ["a:1"], "port": "p"},
                                     {"id": "S2", "title": "no evidence", "impact": 5, "effort": 1, "risk": 1, "evidence": [], "port": "p"}]}, open(os.path.join(od, "result.json"), "w"))
            r = subprocess.run([sys.executable, "-B", os.path.join(KIT, "absorb.py"), "--root", root, "--tools", root, "collect", "--run", "u1"], capture_output=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            base = os.path.join(root, "data", "agent-handoff", "skill-absorb-u1")
            self.assertIn("A guard", open(os.path.join(base, "STRENGTHS.md"), encoding="utf-8").read())
            rep = open(os.path.join(base, "RUN_REPORT.md"), encoding="utf-8").read()
            self.assertIn("evidence", rep)  # S2 증거 없음 → 문제로 보고
            self.assertIn("MISSING", rep)

    def test_install_dry_and_apply_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            hf = os.path.join(d, "hooks.json")
            with open(hf, "w", encoding="utf-8") as f_out:
                json.dump({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "x"}]}]}}, f_out)
            base = [sys.executable, "-B", os.path.join(KIT, "absorb.py"), "install", "--hooks-file", hf]
            self.assertEqual(subprocess.run(base, capture_output=True).returncode, 0)
            with open(hf, "r", encoding="utf-8") as f_in:
                self.assertNotIn("PreToolUse", json.load(f_in)["hooks"])  # dry-run 은 무변경
            self.assertEqual(subprocess.run(base + ["--apply"], capture_output=True).returncode, 0)
            with open(hf, "r", encoding="utf-8") as f_in:
                doc = json.load(f_in)
            self.assertIn("PreToolUse", doc["hooks"])
            self.assertEqual(len(doc["hooks"]["Stop"]), 1)
            self.assertTrue(any(".bak-skill-absorb-" in f for f in os.listdir(d)))
            n = len(json.dumps(doc))
            subprocess.run(base + ["--apply"], capture_output=True)
            with open(hf, "r", encoding="utf-8") as f_in:
                self.assertEqual(len(json.dumps(json.load(f_in))), n)  # 멱등


if __name__ == "__main__":
    unittest.main()
