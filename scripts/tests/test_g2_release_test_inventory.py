import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import g2_release_test_inventory as inventory


class TestG2ReleaseTestInventory(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='g2-release-tests-')
        self.addCleanup(self.temp.cleanup)
        self.app = Path(self.temp.name)
        (self.app / 'src').mkdir()
        (self.app / 'test' / 'nested').mkdir(parents=True)
        self.package('node --test "test/**/*.test.cjs" "src/*.test.cjs"')
        self.write('test/nested/core.test.cjs', 'CJS_TEST')
        self.write('src/answer.test.cjs', 'ANSWER_TEST')
        self.write('src/relay.test.mjs', 'ESM_TEST')

    def write(self, path, text):
        (self.app / path).write_text(text, encoding='utf-8')

    def package(self, command):
        self.write('package.json', json.dumps({'scripts': {'test': command}}))

    def test_existing_cjs_only_command_rejects_missing_esm_test(self):
        result = inventory.audit(self.app)
        self.assertEqual(result['status'], 'FAIL')
        self.assertEqual(result['omitted'], ['src/relay.test.mjs'])
        self.assertEqual(len(result['selected']), 2)
        self.assertEqual(result['testExecution'], 'NOT_RUN')

    def test_complete_patterns_pass_selection_only(self):
        self.package('node --test "test/**/*.test.cjs" "src/*.test.cjs" "src/*.test.mjs"')
        result = inventory.audit(self.app)
        self.assertEqual(result['status'], 'PASS')
        self.assertEqual(result['omitted'], [])
        self.assertEqual(len(result['files']), 3)
        for key in ('testExecution', 'build', 'publicDeployment', 'packageInterior', 'physicalDisplay'):
            self.assertEqual(result[key], 'NOT_RUN')

    def test_nested_esm_and_js_are_reported(self):
        self.write('test/nested/extra.test.mjs', 'NESTED_ESM')
        self.write('src/extra.test.js', 'JS_TEST')
        self.assertEqual(inventory.audit(self.app)['omitted'],
                         ['src/extra.test.js', 'src/relay.test.mjs', 'test/nested/extra.test.mjs'])

    def test_test_bytes_change_identity_and_inventory_is_stable(self):
        before = inventory.audit(self.app)
        self.assertEqual(before['inventorySha256'], inventory.audit(self.app)['inventorySha256'])
        self.write('src/relay.test.mjs', 'CHANGED_ASSERTION')
        after = inventory.audit(self.app)
        self.assertNotEqual(before['inventorySha256'], after['inventorySha256'])
        self.assertEqual(before['packageSha256'], after['packageSha256'])

    def test_command_bytes_change_identity(self):
        before = inventory.audit(self.app)
        self.package('node --test "test/**/*.test.cjs" "src/*.test.cjs" "src/*.test.mjs"')
        self.assertNotEqual(before['inventorySha256'], inventory.audit(self.app)['inventorySha256'])

    def test_unsupported_scripts_never_execute_and_remain_unknown(self):
        for command in ('node --test src/*.test.cjs && echo PRIVATE_LINK',
                        'npm run custom', 'node --test ../*.test.cjs',
                        'node --test src/../*.test.cjs', 'node --test --watch src/*.test.cjs'):
            with self.subTest(command=command):
                self.package(command)
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    code = inventory.main(['--app', str(self.app)])
                result = json.loads(stdout.getvalue())
                self.assertEqual(code, 2)
                self.assertEqual(result['status'], 'UNKNOWN')
                self.assertNotIn('PRIVATE_LINK', stdout.getvalue())
                self.assertNotIn(command, stdout.getvalue())

    def test_cli_omission_exit_is_failure_not_pass(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = inventory.main(['--app', str(self.app)])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(stdout.getvalue())['status'], 'FAIL')

    def test_empty_selection_cannot_pass(self):
        (self.app / 'src' / 'relay.test.mjs').unlink()
        (self.app / 'src' / 'answer.test.cjs').unlink()
        (self.app / 'test' / 'nested' / 'core.test.cjs').unlink()
        result = inventory.audit(self.app)
        self.assertEqual(result['status'], 'FAIL')
        self.assertEqual(result['reason'], 'no-tests')

    def test_non_test_sources_and_secrets_are_not_read(self):
        self.write('src/.env', 'SYNTHETIC_PRIVATE_CONTENT')
        self.write('src/main.ts', 'SYNTHETIC_SOURCE')
        result = inventory.audit(self.app)
        self.assertEqual(len(result['files']), 3)
        self.assertNotIn('SYNTHETIC_PRIVATE_CONTENT', json.dumps(result))
        self.assertNotIn('SYNTHETIC_SOURCE', json.dumps(result))


if __name__ == '__main__':
    unittest.main()
