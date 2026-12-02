"""Fixture tests for scripts/codex_skills_sync.py (awx.codex-skills-sync.v1).

All sync tests run against temporary source/target directories; the real
~/.codex/skills tree is never touched.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

try:
    from scripts import codex_skills_sync as S
except ImportError:  # discover -s scripts puts scripts/ on sys.path
    import codex_skills_sync as S

GOOD = "---\nname: {n}\ndescription: 'Use when {n} runs.'\n---\n\n# {n}\n"
NO_FM = "# {n}\n\nno frontmatter here\n"
NAME_BAD = "---\nname: totally-different\ndescription: 'x'\n---\n\n# {n}\n"
DESC_EMPTY = "---\nname: {n}\ndescription: ''\n---\n\n# {n}\n"
YAML_OK = ('interface:\n  display_name: "Demo X"\n'
           '  short_description: "fixture"\n  default_prompt: "Use $demo-x."\n'
           "policy:\n  allow_implicit_invocation: true\n")
YAML_BROKEN = "interface: [unclosed\n  display_name: x\n"
YAML_NOIFACE = "policy:\n  allow_implicit_invocation: true\n"


def _write(root, rel, text):
    path = os.path.join(root, rel.replace("/", os.sep))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path


class SyncFixture(unittest.TestCase):
    def setUp(self):
        self.src = tempfile.mkdtemp(prefix="css-src-")
        self.tgt = tempfile.mkdtemp(prefix="css-tgt-")
        self.addCleanup(shutil.rmtree, self.src, True)
        self.addCleanup(shutil.rmtree, self.tgt, True)

    def skill(self, name, fm=GOOD, extra=None):
        base = os.path.join(self.src, name)
        _write(base, "SKILL.md", fm.format(n=name) if "{n}" in fm else fm)
        for rel, text in (extra or {}).items():
            _write(base, rel, text)
        return base

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = S.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_two_host_parity_then_explicit_antigravity_sync(self):
        self.skill("demo-shared")
        agy = Path(self.tgt) / "agy"
        codex = Path(self.tgt) / "codex"
        common = ("--source", self.src, "--skills", "demo-shared")
        parity = (*common, "--parity", "--codex-target", str(codex), "--antigravity-target", str(agy))
        rc, out, _ = self.run_cli(*parity)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["skills"][0]["hosts"]["antigravity"]["action"], "create")
        self.assertFalse(agy.exists())
        self.assertFalse(codex.exists())
        apply = (*common, "--host", "antigravity", "--target", str(agy), "--apply", "--json")
        rc, out, _ = self.run_cli(*apply)
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["skills"][0]["sha256Verified"])
        rc, out, _ = self.run_cli(*parity)
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["skills"][0]["hosts"]["antigravity"]["inSync"])
        _write(str(agy), "demo-shared/SKILL.md", "# local edit")
        rc, _, _ = self.run_cli(*apply)
        self.assertEqual(rc, 4)
        self.assertEqual((agy / "demo-shared/SKILL.md").read_text(), "# local edit")

    def report(self, *argv):
        code, out, err = self.run_cli(*(list(argv) + ["--json"]))
        self.assertIn(code, (0, 3), err)
        return code, json.loads(out)


class ValidateTest(SyncFixture):
    def test_good_skill_valid(self):
        self.skill("demo-x", extra={"agents/openai.yaml": YAML_OK})
        e = S.validate_skill(self.src, "demo-x")
        self.assertTrue(e["valid"], e["violations"])
        self.assertEqual([f["path"] for f in e["files"]],
                         ["SKILL.md", "agents/openai.yaml"])

    def test_unknown_skill(self):
        e = S.validate_skill(self.src, "nope")
        self.assertFalse(e["valid"])
        self.assertEqual(e["violations"][0]["code"], "unknown-skill")

    def test_missing_skill_md(self):
        os.makedirs(os.path.join(self.src, "demo-x"))
        _write(os.path.join(self.src, "demo-x"), "notes.txt", "hi")
        e = S.validate_skill(self.src, "demo-x")
        codes = [v["code"] for v in e["violations"]]
        self.assertIn("missing-skill-md", codes)

    def test_missing_frontmatter(self):
        self.skill("demo-x", fm=NO_FM)
        codes = [v["code"] for v in S.validate_skill(self.src, "demo-x")["violations"]]
        self.assertIn("missing-frontmatter", codes)

    def test_name_mismatch(self):
        self.skill("demo-x", fm=NAME_BAD)
        codes = [v["code"] for v in S.validate_skill(self.src, "demo-x")["violations"]]
        self.assertIn("name-mismatch", codes)

    def test_empty_description(self):
        self.skill("demo-x", fm=DESC_EMPTY)
        codes = [v["code"] for v in S.validate_skill(self.src, "demo-x")["violations"]]
        self.assertIn("empty-description", codes)

    def test_openai_yaml_variants(self):
        self.skill("bad-yaml", extra={"agents/openai.yaml": YAML_BROKEN})
        codes = [v["code"] for v in S.validate_skill(self.src, "bad-yaml")["violations"]]
        self.assertIn("openai-yaml-error", codes)
        self.skill("no-iface", extra={"agents/openai.yaml": YAML_NOIFACE})
        codes = [v["code"] for v in S.validate_skill(self.src, "no-iface")["violations"]]
        self.assertIn("openai-yaml-bad-interface", codes)

    def test_size_budget(self):
        big = "x" * 9000
        self.skill("demo-x", extra={"big.txt": big})
        e = S.validate_skill(self.src, "demo-x")
        codes = [v["code"] for v in e["violations"]]
        self.assertIn("file-too-large", codes)
        e2 = S.validate_skill(self.src, "demo-x", max_file_kb=16)
        self.assertTrue(e2["valid"], e2["violations"])

    def test_junk_excluded_from_budget(self):
        self.skill("demo-x", extra={"SKILL.md.bak-20260101": "x" * 9000,
                                    "scratch.tmp": "y" * 9000,
                                    "sub/__pycache__/a.pyc": "z" * 9000})
        e = S.validate_skill(self.src, "demo-x")
        self.assertTrue(e["valid"], e["violations"])
        self.assertEqual([f["path"] for f in e["files"]], ["SKILL.md"])
        self.assertEqual(len(e["excluded"]), 3)


class CliTest(SyncFixture):
    def test_verify_dry_run_json_exit0(self):
        self.skill("demo-x")
        self.skill("big-y", extra={"b.txt": "y" * 9000})
        code, out, err = self.run_cli("--source", self.src, "--target", self.tgt,
                                      "--verify", "--dry-run")
        self.assertEqual(code, 0, err)
        rep = json.loads(out)
        self.assertEqual(rep["schemaVersion"], "awx.codex-skills-sync.v1")
        self.assertEqual(rep["selected"], 2)
        self.assertEqual(rep["valid"], 1)
        self.assertEqual(rep["invalid"], 1)

    def test_apply_requires_skills(self):
        code, out, err = self.run_cli("--source", self.src, "--target", self.tgt, "--apply")
        self.assertEqual(code, 2)
        self.assertIn("--skills", err)

    def test_refused_name(self):
        for bad in (".system", "..", "a/b"):
            code, _, err = self.run_cli("--source", self.src, "--target", self.tgt,
                                        "--apply", "--skills", bad)
            self.assertEqual(code, 2, bad)

    def test_unknown_skill_apply(self):
        self.skill("demo-x")
        code, _, err = self.run_cli("--source", self.src, "--target", self.tgt,
                                    "--apply", "--skills", "nope")
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(os.path.join(self.tgt, "demo-x")))

    def test_dry_run_forces_no_writes(self):
        self.skill("demo-x")
        code, _, err = self.run_cli("--source", self.src, "--target", self.tgt,
                                    "--apply", "--dry-run", "--skills", "demo-x")
        self.assertEqual(code, 0, err)
        self.assertFalse(os.path.exists(os.path.join(self.tgt, "demo-x")))


class ApplyTest(SyncFixture):
    def test_apply_syncs_and_verifies(self):
        base = self.skill("demo-x", extra={"agents/openai.yaml": YAML_OK,
                                           "refs/guide.md": "guide\n"})
        code, rep = self.report("--source", self.src, "--target", self.tgt,
                                "--apply", "--skills", "demo-x")
        self.assertEqual(code, 0)
        entry = rep["skills"][0]
        self.assertEqual(entry["action"], "synced")
        self.assertTrue(entry["sha256Verified"])
        dst = os.path.join(self.tgt, "demo-x")
        self.assertTrue(os.path.isfile(os.path.join(dst, "SKILL.md")))
        self.assertTrue(os.path.isfile(os.path.join(dst, "agents", "openai.yaml")))
        self.assertEqual(S._sha256(os.path.join(base, "SKILL.md")),
                         S._sha256(os.path.join(dst, "SKILL.md")))

    def test_apply_backs_up_once_and_replaces(self):
        self.skill("demo-x", extra={"refs/new.md": "new\n"})
        old_dir = os.path.join(self.tgt, "demo-x")
        _write(old_dir, "SKILL.md", "old content\n")
        _write(old_dir, "stale.txt", "stale\n")
        code, rep = self.report("--source", self.src, "--target", self.tgt,
                                "--apply", "--skills", "demo-x")
        self.assertEqual(code, 0)
        entry = rep["skills"][0]
        self.assertEqual(entry["action"], "synced")
        self.assertFalse(os.path.exists(os.path.join(old_dir, "stale.txt")))
        bdir = os.path.join(self.tgt, ".backups")
        backups = os.listdir(bdir)
        self.assertEqual(len(backups), 1)
        self.assertTrue(backups[0].startswith("demo-x-"))
        with open(os.path.join(bdir, backups[0], "SKILL.md"), encoding="utf-8") as fh:
            self.assertIn("old content", fh.read())

    def test_second_apply_is_in_sync_no_new_backup(self):
        self.skill("demo-x")
        for _ in range(2):
            code, rep = self.report("--source", self.src, "--target", self.tgt,
                                    "--apply", "--skills", "demo-x")
            self.assertEqual(code, 0)
        self.assertEqual(rep["skills"][0]["action"], "in-sync")
        self.assertFalse(os.path.exists(os.path.join(self.tgt, ".backups")))

    def test_apply_skips_invalid_still_syncs_valid(self):
        self.skill("demo-x")
        self.skill("bad-y", fm=NO_FM)
        code, rep = self.report("--source", self.src, "--target", self.tgt,
                                "--apply", "--skills", "demo-x,bad-y")
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isdir(os.path.join(self.tgt, "demo-x")))
        self.assertFalse(os.path.exists(os.path.join(self.tgt, "bad-y")))
        acts = {e["name"]: e["action"] for e in rep["skills"]}
        self.assertEqual(acts["bad-y"], "skipped-validation")

    def test_never_touches_system_or_unrelated(self):
        self.skill("demo-x")
        keep = _write(os.path.join(self.tgt, ".system"), "keep.txt", "sys\n")
        other = _write(os.path.join(self.tgt, "other-skill"), "x.txt", "other\n")
        code, _ = self.report("--source", self.src, "--target", self.tgt,
                              "--apply", "--skills", "all")
        self.assertEqual(code, 0)
        self.assertEqual(Path(keep).read_text(encoding="utf-8"), "sys\n")
        self.assertEqual(Path(other).read_text(encoding="utf-8"), "other\n")
        self.assertFalse(os.path.exists(os.path.join(self.tgt, ".system", "demo-x")))

    def test_strict_blocks_writes(self):
        self.skill("bad-y", fm=NO_FM)
        code, rep = self.report("--source", self.src, "--target", self.tgt,
                                "--apply", "--strict", "--skills", "all")
        self.assertEqual(code, 3)
        self.assertFalse(os.path.exists(os.path.join(self.tgt, "bad-y")))
        code, rep = self.report("--source", self.src, "--target", self.tgt,
                                "--verify", "--strict")
        self.assertEqual(code, 3)

    def test_verify_reports_drift(self):
        self.skill("demo-x")
        _write(os.path.join(self.tgt, "demo-x"), "extra.txt", "extra\n")
        code, rep = self.report("--source", self.src, "--target", self.tgt, "--verify")
        self.assertEqual(code, 0)
        e = rep["skills"][0]
        self.assertFalse(e["inSync"])
        self.assertEqual(e["action"], "update")
        self.assertEqual(e["drift"]["extra"], ["extra.txt"])
        self.assertIn("SKILL.md", e["drift"]["missing"])


if __name__ == "__main__":
    unittest.main()
