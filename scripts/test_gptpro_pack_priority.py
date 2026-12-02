"""Synthetic contracts for priority planning; no provider or Git calls."""
import ast
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import gptpro_pack_priority as priority


class PriorityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def touch(self, path):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('// synthetic 테스트\n', encoding='utf-8')
        return path

    def plan(self, **kwargs):
        args = dict(root=self.root, profile='core', purpose='general',
                    included=[], changed=[], focus=[], kst_now='2026-12-01 17:00 KST')
        args.update(kwargs)
        return priority.build_priority_plan(**args)

    def test_tiers_and_purpose_contract(self):
        self.assertEqual(priority.TIERS, ('core_source', 'structure_and_order',
            'recent_changes', 'errors_and_traces', 'test_results', 'agent_handoff'))
        self.assertEqual(set(priority.PURPOSE_WEIGHTS),
                         {'general', 'architecture', 'bugfix', 'directive', 'review'})
        for weights in priority.PURPOSE_WEIGHTS.values():
            self.assertEqual(tuple(weights), priority.TIERS)
            self.assertEqual(sum(weights.values()), 100)
            self.assertTrue(all(value > 0 for value in weights.values()))

    def test_dirty_category_order_normalization_and_focus(self):
        paths = ['data/z.json', '.agents/a.md', 'docs/a.md', 'scripts/a.py',
                 'configs/a.yml', 'src/test/java/ATest.java',
                 r'main\resources\a.js', 'main/java/A.java', 'main/java/Z.java']
        ranked = priority.prioritize_changed_files(paths + ['./main/java/A.java'],
                                                   ['main/java/Z.java', 'data'])
        self.assertEqual(ranked, ['main/java/Z.java', 'main/java/A.java',
            'main/resources/a.js', 'src/test/java/ATest.java', 'configs/a.yml',
            'scripts/a.py', 'docs/a.md', '.agents/a.md', 'data/z.json'])
        self.assertEqual(priority.prioritize_changed_files(list(reversed(paths))),
                         priority.prioritize_changed_files(paths))

    def test_build_config_precedes_scripts(self):
        self.assertEqual(priority.prioritize_changed_files(
            ['scripts/a.py', 'build.gradle.kts', '.agents/a.md']),
            ['build.gradle.kts', 'scripts/a.py', '.agents/a.md'])

    def test_java_pairs_package_preference_and_variants(self):
        exact = self.touch('src/test/java/com/acme/FooTest.java')
        variant = self.touch('src/test/java/com/acme/FooIntegrationTest.java')
        fallback = self.touch('src/test/java/aaa/FooTest.java')
        self.touch('src/test/java/com/acme/FoobarTest.java')
        self.touch('src/test/java/com/acme/BarTest.java')
        self.assertEqual(priority.find_paired_tests(self.root,
            ['main/java/com/acme/Foo.java']), [variant, exact, fallback])

    def test_js_pairs_variants_and_no_content_reads(self):
        adjacent = self.touch('main/resources/static/chat.test.cjs')
        variant = self.touch('scripts/chat-layout.test.cjs')
        self.touch('scripts/chatty.test.cjs')
        self.touch('data/chat.test.cjs')
        self.touch('node_modules/chat.test.cjs')
        with mock.patch.object(Path, 'read_text', side_effect=AssertionError('read')):
            pairs = priority.find_paired_tests(self.root,
                ['main/resources/static/chat.js', 'main/resources/static/chat.js'])
        self.assertEqual(pairs, [adjacent, variant])

    def test_pair_limit_zero_missing_and_unsupported(self):
        for name in ('a', 'b', 'c'):
            self.touch(f'scripts/chat-{name}.test.cjs')
        self.assertEqual(len(priority.find_paired_tests(self.root, ['scripts/chat.js'], 2)), 2)
        self.assertEqual(priority.find_paired_tests(self.root, ['scripts/chat.js'], 0), [])
        self.assertEqual(priority.find_paired_tests(self.root, ['docs/chat.md']), [])
        self.assertEqual(priority.find_paired_tests(self.root / 'missing', ['Foo.java']), [])
        for limit in (-1, True, 1.5):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                priority.find_paired_tests(self.root, ['Foo.java'], limit)

    def test_java_package_names_are_not_root_exclusions(self):
        paired = self.touch('src/test/java/com/data/app/FooTest.java')
        self.assertEqual(priority.find_paired_tests(self.root,
            ['main/java/com/data/app/Foo.java']), [paired])

    def test_resolved_external_test_is_excluded(self):
        self.touch('scripts/chat.test.cjs')
        original = Path.resolve

        def redirected(path, *args, **kwargs):
            if path.name == 'chat.test.cjs':
                return self.root.parent / 'outside.test.cjs'
            return original(path, *args, **kwargs)

        with mock.patch.object(Path, 'resolve', redirected):
            self.assertEqual(priority.find_paired_tests(self.root, ['scripts/chat.js']), [])

    def test_caller_inputs_are_preserved(self):
        included = [('docs/z.md', 2), ('main/java/A.java', 3)]
        changed = ['docs/z.md', 'main/java/A.java', 'docs/z.md']
        focus = ['docs']
        before = (list(included), list(changed), list(focus))
        self.plan(included=included, changed=changed, focus=focus)
        self.assertEqual((included, changed, focus), before)

    def test_plan_roundtrip_and_fixed_time_are_deterministic(self):
        included = [('docs/한글.md', 17), ('main/java/Foo.java', 83)]
        a, meta = self.plan(included=included, changed=['docs/한글.md'])
        b, _ = self.plan(included=list(reversed(included)), changed=['docs/한글.md'])
        self.assertEqual(a, b)
        self.assertEqual(json.loads(a), meta)
        self.assertIn('한글', a)
        self.assertEqual(meta['generatedAtKst'], '2026-12-01 17:00 KST')
        self.assertEqual(meta['includedBytes'], 100)
        self.assertEqual(meta['fileName'], '_PACK_PRIORITY_PLAN.json')

    def test_allocation_exact_totals_and_original_reservation(self):
        for purpose in priority.PURPOSE_WEIGHTS:
            with self.subTest(purpose=purpose):
                _, meta = self.plan(purpose=purpose, budget_mb=1001 / priority.MIB,
                                    included=[('main/java/Foo.java', 101)])
                self.assertEqual(sum(meta['byteAllocations'].values()), 1001)
                self.assertGreaterEqual(meta['byteAllocations']['core_source'], 101)
                self.assertEqual(meta['budgetExceededBytes'], 0)
                self.assertEqual(meta['tierWeights'], priority.PURPOSE_WEIGHTS[purpose])
                self.assertTrue(all(v >= 0 for v in meta['byteAllocations'].values()))

    def test_tiny_budget_never_replaces_originals_with_summaries(self):
        included = [('main/java/Foo.java', 300), ('main/resources/chat.js', 90),
                    ('_CODE_MAP.md', 10), ('_CHANGES.md', 20)]
        _, meta = self.plan(profile='brief', included=included, budget_mb=0)
        policy = meta['sourcePolicy']
        self.assertFalse(policy['summariesReplaceCoreSources'])
        self.assertTrue(policy['preserveCoreOriginals'])
        self.assertEqual(policy['coreOriginalFiles'], [p for p, _ in included[:2]])
        self.assertEqual(meta['budgetExceededBytes'], 390)
        self.assertEqual(meta['byteAllocations']['core_source'], 390)
        self.assertEqual(sum(meta['byteAllocations'].values()), 390)

    def test_default_budgets_empty_inventory_and_clock(self):
        _, brief = self.plan(profile='brief')
        _, full = self.plan(profile='full', kst_now='')
        self.assertEqual(brief['budgetBytes'], 6 * priority.MIB)
        self.assertEqual(full['budgetBytes'], 64 * priority.MIB)
        self.assertTrue(full['generatedAtKst'].endswith('+09:00'))
        self.assertEqual(full['sourcePolicy']['coreOriginalFiles'], [])

    def test_tier_classification_and_dirty_focused_test_union(self):
        foo = self.touch('src/test/java/FooTest.java')
        bar = self.touch('scripts/bar.test.cjs')
        paths = ['main/java/Foo.java', '_CODE_MAP.md', '_CHANGES.md',
                 '_evidence/debug/error.md', '_evidence/tests/test-summary.md',
                 '.agents/handoff.md']
        _, meta = self.plan(included=[(p, 10) for p in paths],
                            changed=['main/java/Foo.java'], focus=['scripts/bar.js'])
        for tier, path in zip(priority.TIERS, paths):
            self.assertEqual(meta['tiers'][tier]['files'], [path])
        self.assertEqual(meta['pairedTests'], [foo, bar])
        self.assertEqual(meta['prioritizedDirtyFiles'], ['main/java/Foo.java'])

    def test_invalid_inputs_and_conflicting_duplicates(self):
        for path in ('../escape.java', '/absolute.java', r'C:\bad.java', ''):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.plan(included=[(path, 1)])
        for size in (-1, 1.2, True):
            with self.subTest(size=size), self.assertRaises(ValueError):
                self.plan(included=[('main/java/Foo.java', size)])
        for budget in (-1, float('nan'), float('inf'), True):
            with self.subTest(budget=budget), self.assertRaises(ValueError):
                self.plan(budget_mb=budget)
        with self.assertRaises(ValueError):
            self.plan(purpose='unknown')
        with self.assertRaises(ValueError):
            self.plan(included=[('docs/a.md', 1), ('./docs/a.md', 2)])
        _, meta = self.plan(included=[('docs/a.md', 1), ('./docs/a.md', 1)])
        self.assertEqual(meta['includedBytes'], 1)

    def test_code_size_function_size_and_stdlib_only(self):
        path = Path(priority.__file__)
        text = path.read_text(encoding='utf-8')
        self.assertLessEqual(len(text.splitlines()), 360)
        for source in (text, Path(__file__).read_text(encoding='utf-8')):
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.assertLessEqual(node.end_lineno - node.lineno + 1, 60, node.name)
        imports = [n for n in ast.walk(ast.parse(text)) if isinstance(n, (ast.Import, ast.ImportFrom))]
        allowed = {'__future__', 'json', 'math', 'os', 're', 'datetime', 'pathlib'}
        for node in imports:
            names = [node.module] if isinstance(node, ast.ImportFrom) else [n.name for n in node.names]
            self.assertTrue(set(names) <= allowed)


if __name__ == '__main__':
    unittest.main()
