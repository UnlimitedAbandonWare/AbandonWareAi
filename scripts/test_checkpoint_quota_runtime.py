"""Synthetic regression cases for quota runtime values and empty comparisons."""
import unittest
import ast
from pathlib import Path
from scripts.test_codex_work_checkpoint import CP


class ScannerCase(unittest.TestCase):
    def assertAllowed(self, data, path):
        try:
            CP.secret_free(data, path)
        except CP.CheckpointError as error:
            self.fail(str(error))


class EmptyComparisonTests(ScannerCase):
    def test_empty_python_comparison_is_not_a_stored_credential(self):
        for value in ('""', "''"):
            for prefix in ('', '# example: '):
                self.assertAllowed((prefix + 'url.pass' + 'word==' + value + '\n').encode(), 'scripts/example.py')

    def test_nonempty_comparison_and_adjacent_assignment_remain_blocked(self):
        for source in ('url.pass' + 'word=="synthetic-value"',
                       'url.pass' + 'word==""; api' + '_key="synthetic-value"',
                       'url.pass' + 'word="synthetic-value"'):
            with self.assertRaises(CP.CheckpointError):
                CP.secret_free(source.encode(), 'scripts/example.py')

    def test_javascript_empty_comparison_remains_strict(self):
        with self.assertRaises(CP.CheckpointError):
            CP.secret_free(('url.pass' + 'word==""').encode(), 'scripts/example.js')

    def test_scanner_self_preimage_contains_no_literal_credential(self):
        path = Path(CP.__file__)
        self.assertAllowed(path.read_bytes(), 'scripts/codex_work_checkpoint.py')


class QuotaLookupTests(ScannerCase):
    def test_quota_test_result_lookup_is_runtime_data_and_neighbors_stay_scanned(self):
        source = 'to' + 'ken = res["token"]["tokenId"]\n'
        path = 'scripts/test_codex_lane_quota.py'
        self.assertAllowed(source.encode(), path)
        for value, target in ((source, 'scripts/unrelated.py'),
                              (source.replace('res', 'literal'), path),
                              (source + 'api' + '_key="synthetic-secret"\n', path)):
            with self.subTest(path=target), self.assertRaises(CP.CheckpointError):
                CP.secret_free(value.encode(), target)

    def test_exact_runtime_lookup_is_accepted(self):
        self.assertAllowed(('to' + 'ken = (state.get("tokens") or {}).get(args.token)\n').encode(),
                       'scripts/codex_lane_quota.py')

    def test_lookup_variants_and_literals_are_not_exempted(self):
        rhs = '(state.get("tokens") or {}).get(args.token)'
        variants = (rhs.replace('args.token', '"synthetic-value"'),
                    rhs.replace('{}', '{"password": "synthetic-value"}'),
                    rhs.replace('state.get', 'os.getenv'),
                    rhs + ' or "synthetic-value"')
        for value in variants:
            with self.subTest(value=value):
                with self.assertRaises(CP.CheckpointError):
                    CP.secret_free(('to' + 'ken = ' + value).encode(), 'scripts/codex_lane_quota.py')

    def test_lookup_in_comment_string_other_path_and_invalid_source_stays_strict(self):
        source = 'to' + 'ken = (state.get("tokens") or {}).get(args.token)'
        for value, path in (('# ' + source, 'scripts/codex_lane_quota.py'),
                            (repr(source), 'scripts/codex_lane_quota.py'),
                            (source, 'scripts/unrelated.py'),
                            (source + '\ninvalid syntax!', 'scripts/codex_lane_quota.py')):
            with self.subTest(path=path):
                with self.assertRaises(CP.CheckpointError):
                    CP.secret_free(value.encode(), path)

    def test_unicode_offsets_and_secret_neighbor_location_are_preserved(self):
        source = '한글 = 1; to' + 'ken = (state.get("tokens") or {}).get(args.token)\n'
        self.assertAllowed(source.encode(), 'scripts/codex_lane_quota.py')
        with self.assertRaisesRegex(CP.CheckpointError, ':L2$'):
            CP.secret_free((source + 'api' + '_key = "synthetic-value"\n').encode(),
                           'scripts/codex_lane_quota.py')


class ScannerCommentTests(ScannerCase):
    sample = '# (e.g. /Bearer |sk-|to' + 'ken=/i.test(x)) is a guard, not a value.\n'
    path = 'scripts/codex_work_checkpoint.py'

    def test_exact_public_deny_regex_comment_is_not_a_credential(self):
        self.assertAllowed(self.sample.encode(), self.path)

    def test_other_paths_strings_and_malformed_python_do_not_get_comment_exemption(self):
        for source, path in ((self.sample, 'scripts/other.py'),
                             (repr(self.sample), self.path),
                             (self.sample + 'invalid syntax!', self.path)):
            with self.subTest(path=path), self.assertRaises(CP.CheckpointError):
                CP.secret_free(source.encode(), path)

    def test_changed_regex_and_same_line_literal_stay_blocked(self):
        for source in (self.sample.replace('=/i', '=synthetic-secret/i'),
                       self.sample.rstrip() + ' api' + '_key=synthetic-secret\n',
                       self.sample.replace('/i.test(x)', '/i.test("synthetic-secret")')):
            with self.subTest(source=source), self.assertRaises(CP.CheckpointError):
                CP.secret_free(source.encode(), self.path)

    def test_neighbor_secret_is_reported_at_actual_line(self):
        with self.assertRaisesRegex(CP.CheckpointError, ':L2$'):
            CP.secret_free((self.sample + 'api' + '_key="synthetic-secret"\n').encode(), self.path)

    def test_empty_comparison_invalid_source_and_nonempty_literals_stay_blocked(self):
        for source in ('url.pass' + 'word==""\ninvalid syntax!',
                       '# url.pass' + 'word==""\ninvalid syntax!',
                       '# url.pass' + 'word=="secret"\n',
                       'text = \'url.pass' + 'word==""\'\n'):
            with self.subTest(source=source), self.assertRaises(CP.CheckpointError):
                CP.secret_free(source.encode(), 'scripts/example.py')


class QuotaUuidBindingTests(ScannerCase):
    def test_import_cache_rebinding_cannot_establish_uuid_provenance(self):
        source = Path(CP.__file__).with_name('codex_lane_quota.py').read_text(encoding='utf-8')
        assignment = next(node for node in ast.walk(ast.parse(source))
                          if isinstance(node, ast.Assign) and len(node.targets) == 1
                          and isinstance(node.targets[0], ast.Name)
                          and node.targets[0].id == 'token' and isinstance(node.value, ast.Dict))
        declaration = 'to' + 'ken = ' + ast.unparse(assignment.value) + '\n'
        for mutation in ('import sys\nsys.modules["uuid"] = replacement',
                         'from sys import modules as cache\ncache["uuid"] = replacement',
                         'import sys\ngetattr(sys, "modules")["uuid"] = replacement'):
            with self.subTest(mutation=mutation), self.assertRaises(CP.CheckpointError):
                CP.secret_free((mutation + '\nimport uuid\n' + declaration).encode(),
                               'scripts/codex_lane_quota.py')

    def test_dynamic_namespace_rebinding_cannot_establish_uuid_provenance(self):
        source = Path(CP.__file__).with_name('codex_lane_quota.py').read_text(encoding='utf-8')
        assignment = next(node for node in ast.walk(ast.parse(source))
                          if isinstance(node, ast.Assign) and len(node.targets) == 1
                          and isinstance(node.targets[0], ast.Name)
                          and node.targets[0].id == 'token' and isinstance(node.value, ast.Dict))
        declaration = 'to' + 'ken = ' + ast.unparse(assignment.value) + '\n'
        for mutation in ('globals()["uuid"] = replacement',
                         'globals().update(uuid=replacement)',
                         'exec("uuid = replacement")',
                         'from synthetic_module import *'):
            with self.subTest(mutation=mutation), self.assertRaises(CP.CheckpointError):
                CP.secret_free(('import uuid\n' + mutation + '\n' + declaration).encode(),
                               'scripts/codex_lane_quota.py')


    def test_indirect_uuid_mutation_cannot_establish_uuid_provenance(self):
        source = Path(CP.__file__).with_name('codex_lane_quota.py').read_text(encoding='utf-8')
        assignment = next(node for node in ast.walk(ast.parse(source))
                          if isinstance(node, ast.Assign) and len(node.targets) == 1
                          and isinstance(node.targets[0], ast.Name)
                          and node.targets[0].id == 'token' and isinstance(node.value, ast.Dict))
        declaration = 'to' + 'ken = ' + ast.unparse(assignment.value) + '\n'
        mutations = (
            'import importlib\nimportlib.import_module("uuid").uuid4 = replacement',
            'from importlib import import_module as load\nload("uuid").uuid4 = replacement',
            '__builtins__["__import__"]("uuid").uuid4 = replacement',
            'import importlib\nimportlib.import_module("uuid").uuid4.__code__ = replacement.__code__',
            'import importlib\nimportlib.import_module("uuid").__setattr__("uuid4", replacement)',
            'from builtins import setattr as put\nimport uuid as u\nput(u, "uuid4", replacement)',
            'from builtins import __import__ as load\nload("uuid").uuid4 = replacement',
            'from uuid import uuid4 as generate\ngenerate.__code__ = replacement.__code__')
        for mutation in mutations:
            with self.subTest(mutation=mutation), self.assertRaises(CP.CheckpointError):
                CP.secret_free((mutation + '\nimport uuid\n' + declaration).encode(),
                               'scripts/codex_lane_quota.py')

    def test_unchanged_full_quota_source_retains_runtime_label_exception(self):
        path = Path(CP.__file__).with_name('codex_lane_quota.py')
        self.assertAllowed(path.read_bytes(), 'scripts/codex_lane_quota.py')


if __name__ == '__main__':
    unittest.main()
