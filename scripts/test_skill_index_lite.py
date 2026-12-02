import sys
import tempfile
import unittest
import contextlib
import io
import json
from unittest.mock import patch
from pathlib import Path

# [WHY 2026-10-25] `python -B -m unittest <path>` from the repo root imports
# [WHY 2026-10-25] this file as a namespace-package member, so the test's own
# [WHY 2026-10-25] directory never lands on sys.path; insert it and the repo
# [WHY 2026-10-25] root from __file__ so the imports below work under every
# [WHY 2026-10-25] documented invocation (04a006d9 wave5 convention).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root
sys.path.insert(0, str(Path(__file__).resolve().parent))      # sibling modules

import skill_index_lite as m


class SkillIndexLiteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        m.SKILLS_DIR = root / "skills"
        m.OUT = m.SKILLS_DIR / "INDEX-LITE.md"
        (m.SKILLS_DIR / "alpha").mkdir(parents=True)
        (m.SKILLS_DIR / "beta").mkdir()
        (m.SKILLS_DIR / "alpha" / "SKILL.md").write_text(
            '---\nname: alpha\ndescription: "do alpha things when files change"\n---\n', encoding="utf-8")
        (m.SKILLS_DIR / "beta" / "SKILL.md").write_text(
            '---\nname: beta\ndescription: "beta hook"\n---\n', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_gather_and_trigger_cap(self):
        rows = dict(m.gather())
        self.assertEqual(rows["alpha"], "do alpha things when files change")
        self.assertEqual(rows["beta"], "beta hook")

    def test_render_limit(self):
        content = m.render([("a" * 20, "w " * 20)])
        self.assertIn("- aaaaaaaaaaaaaaaaaaaa |", content)

    def test_check_mode_detects_stale(self):
        import io, contextlib, sys
        m.main.__globals__["sys"] = sys
        # fresh write then check passes
        m.OUT.write_text(m.render(m.gather()), encoding="utf-8")
        self.assertTrue(m.OUT.read_text(encoding="utf-8") == m.render(m.gather()))
        m.OUT.write_text("stale\n", encoding="utf-8")
        self.assertFalse(m.OUT.read_text(encoding="utf-8") == m.render(m.gather()))

    def test_cache_hit_skips_source_reads_and_matches_uncached(self):
        options = {'cache_root': Path(self.tmp.name)}
        expected = m.gather(cache=False, **options)
        self.assertEqual(m.gather(**options), expected)
        with patch.object(m._ScanCache, '_read_source', side_effect=AssertionError('reread')):
            self.assertEqual(m.gather(**options), expected)

    def test_cache_invalidation_add_delete_and_same_size_edit(self):
        options = {'cache_root': Path(self.tmp.name)}
        m.gather(**options)
        path = m.SKILLS_DIR / 'beta/SKILL.md'
        path.write_text(path.read_text(encoding='utf-8').replace('beta hook', 'next hook'), encoding='utf-8')
        (m.SKILLS_DIR / 'gamma').mkdir()
        (m.SKILLS_DIR / 'gamma/SKILL.md').write_text('---\nname: gamma\n---\n', encoding='utf-8')
        (m.SKILLS_DIR / 'alpha/SKILL.md').unlink()
        self.assertEqual(m.gather(**options), m.gather(cache=False, **options))
        self.assertEqual(dict(m.gather(**options)), {'beta': 'next hook', 'gamma': ''})

    def test_scan_limits_apply_to_warm_and_cold_cache(self):
        options = {'cache_root': Path(self.tmp.name)}
        m.gather(**options)
        for cache in (True, False):
            for limits in ({'max_files': 1}, {'max_bytes': 1}):
                with self.assertRaises(ValueError):
                    m.gather(cache=cache, **options, **limits)

    def test_corrupt_cache_falls_back_and_no_cache_creates_nothing(self):
        root = Path(self.tmp.name)
        expected = m.gather(cache=False, cache_root=root)
        self.assertFalse((root / 'var').exists())
        m.gather(cache_root=root)
        for path in (root / 'var/pytk-cache').glob('*.json'):
            path.write_text('{broken', encoding='utf-8')
        self.assertEqual(m.gather(cache_root=root), expected)

    def test_unwritable_cache_is_optional(self):
        root = Path(self.tmp.name)
        expected = m.gather(cache=False, cache_root=root)
        with patch.object(m.os, 'replace', side_effect=PermissionError('synthetic cache denied')):
            self.assertEqual(m.gather(cache_root=root), expected)
        self.assertEqual(list((root / 'var/pytk-cache').iterdir()), [])

    def test_cache_file_instead_of_object_falls_back(self):
        root = Path(self.tmp.name)
        expected = m.gather(cache_root=root)
        for path in (root / 'var/pytk-cache').glob('*.json'):
            path.write_text('[]', encoding='utf-8')
        self.assertEqual(m.gather(cache_root=root), expected)

    def test_cli_json_check_help_and_limits_do_not_overwrite_output(self):
        args = ['--root', self.tmp.name, '--skills-dir', str(m.SKILLS_DIR),
                '--out', str(m.OUT), '--json']
        def invoke(extra):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = m.main(args + extra)
            return code, json.loads(out.getvalue())
        code, result = invoke([])
        self.assertEqual(code, 0)
        self.assertEqual(result['schemaVersion'], 1)
        self.assertEqual(invoke(['--check'])[0], 0)
        before = m.OUT.read_bytes()
        self.assertEqual(invoke(['--max-files', '1'])[0], 2)
        self.assertEqual(m.OUT.read_bytes(), before)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as caught:
            m.main(['--help'])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn('--json', out.getvalue())


if __name__ == "__main__":
    unittest.main()
