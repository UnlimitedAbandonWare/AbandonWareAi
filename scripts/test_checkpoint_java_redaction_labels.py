"""Name-only Java redaction predicates contain no credential values."""
import unittest
from pathlib import Path
if __name__ == "__main__" and not __package__:
    from test_codex_work_checkpoint import CP
else:
    from scripts.test_codex_work_checkpoint import CP


class RedactionLabelCheckpointTest(unittest.TestCase):
    def test_name_only_predicates_and_adversarial_neighbours(self):
        names = ("to" + "ken", "api" + "_key", "api" + "key",
                 "pass" + "word")
        for name in names:
            expression = 'lower.contains("' + name + '=")'
            code = 'class E { boolean f(String lower) { return ' + expression + '; } }'
            with self.subTest(name=name):
                CP.secret_free(code.encode(), "main/java/E.java")
                for bad in (code.replace('="', '=synthetic-value"'),
                            '// ' + code, '/* ' + code + ' */',
                            '"""' + code + '"""',
                            code + '\nAuthorization: synthetic header',
                            r'\u0022' + code):
                    with self.assertRaisesRegex(CP.CheckpointError, "secret-pattern"):
                        CP.secret_free(bad.encode(), "main/java/E.java")
                with self.assertRaisesRegex(CP.CheckpointError, "secret-pattern"):
                    CP.secret_free(code.encode(), "docs/example.md")


class AuthorizationLabelCheckpointTest(unittest.TestCase):
    @staticmethod
    def verdict(text, path="main/java/Example.java"):
        try:
            CP.secret_free(text.encode("utf-8"), path)
        except CP.CheckpointError:
            return "hold"
        return "pass"

    @staticmethod
    def source(expression):
        return "class E { boolean f(String lower) { return " + expression + "; } }\n"

    def test_empty_authorization_label_in_executable_java_is_not_a_value(self):
        code = self.source('lower.contains("authorization:")')
        for newline in ("\n", "\r\n"):
            with self.subTest(newline=repr(newline)):
                self.assertEqual("pass", self.verdict(code.replace("\n", newline)))

    def test_existing_defensive_chain_keeps_its_empty_header_label(self):
        code = self.source('lower.contains("ownertoken=") || lower.contains("authorization:")\n'
                           ' || lower.contains("api_key=")')
        self.assertEqual("pass", self.verdict(code))

    def test_header_values_and_unreviewed_delimiters_remain_blocking(self):
        for expression in ('lower.contains("authorization: synthetic-header-value")',
                           'lower.contains("authorization=synthetic-header-value")',
                           'lower.contains("authorization=\")',
                           'lower.contains("token:\")'):
            with self.subTest(expression=expression):
                self.assertEqual("hold", self.verdict(self.source(expression)))

    def test_concatenated_and_multiline_header_arguments_remain_blocking(self):
        for expression in ('lower.contains("authorization:" + value)',
                           'lower.contains("authorization:" +\n "synthetic-header-value")',
                           'lower.contains("authorization:" /* ambiguous */)',
                           r'lower.contains("authorization:\nsynthetic-header-value")'):
            with self.subTest(length=len(expression)):
                self.assertEqual("hold", self.verdict(self.source(expression)))

    def test_string_comment_text_block_and_unicode_mimics_remain_blocking(self):
        code = self.source('lower.contains("authorization:")')
        for text in ('// ' + code, '/* ' + code + ' */',
                     '"""\n' + code + '\n"""',
                     'String mimic = "lower.contains(\\"authorization:\\")";',
                     r'\u0022' + code, r'\uu0022' + code,
                     '/* unterminated\n' + code):
            with self.subTest(length=len(text)):
                self.assertEqual("hold", self.verdict(text))

    def test_credentials_next_to_empty_predicate_are_still_scanned(self):
        code = self.source('lower.contains("authorization:")')
        header = "Author" + "ization"
        token = "to" + "ken"
        synthetic_key = "sk-" + "D" * 24
        neighbours = (header + ": synthetic-header-value", "Cookie: synthetic-cookie-value",
                      "Bearer " + "E" * 24, token + ' = "' + synthetic_key + '";',
                      token + ' =\n "synthetic-token-value";',
                      "-----BEGIN " + "PRIVATE KEY-----")
        for separator in (" ", "\n", "\r\n"):
            for neighbour in neighbours:
                with self.subTest(separator=repr(separator), length=len(neighbour)):
                    self.assertEqual("hold", self.verdict(code + separator + neighbour))

    def test_empty_header_predicate_needs_java_source_context(self):
        code = self.source('lower.contains("authorization:")')
        for path in ("docs/example.md", "scripts/example.py", "config/example.txt", ""):
            with self.subTest(path=path):
                self.assertEqual("hold", self.verdict(code, path))

    def test_credential_shaped_receiver_is_not_exempted(self):
        receiver = "gsk_" + "F" * 32
        code = self.source(receiver + '.contains("authorization:")')
        self.assertEqual("hold", self.verdict(code))


class PythonFixtureSelfScanTest(unittest.TestCase):
    fixture_path = "scripts/test_checkpoint_java_redaction_labels.py"

    @staticmethod
    def source_text():
        return Path(__file__).read_text(encoding="utf-8")

    def assert_blocked(self, source, path=None):
        with self.assertRaisesRegex(CP.CheckpointError, "secret-pattern"):
            CP.secret_free(source.encode("utf-8"), self.fixture_path if path is None else path)

    def test_complete_dedicated_file_self_scan(self):
        source = self.source_text()
        for text in (source, source.replace("\n", "\r\n"), "# 공개 합성 fixture\n" + source):
            with self.subTest(bytes=len(text.encode("utf-8"))):
                CP.secret_free(text.encode("utf-8"), self.fixture_path)

    def test_same_file_requires_exact_dedicated_path(self):
        for path in ("scripts/other.py", "docs/example.md", "", self.fixture_path.upper()):
            with self.subTest(path=path):
                self.assert_blocked(self.source_text(), path)

    def test_changed_reviewed_literal_remains_blocking(self):
        source = self.source_text()
        original = 'lower.contains("authorization:")'
        for value in ('lower.contains("authorization: synthetic-unreviewed-value")',
                      'lower.contains("authorization: sk-SYNTHETICONLY0123456789ABCDE")',
                      r'lower.contains("authorization:\nsynthetic-unreviewed-value")'):
            changed = source.replace(original, value, 1)
            self.assertNotEqual(source, changed)
            self.assert_blocked(changed)

    def test_actual_secret_shapes_in_neighbouring_literals_remain_blocking(self):
        for suffix in ('\nextra = "Authorization: Bearer SYNTHETIC_ONLY_HEADER_0123456789"\n',
                       '\nextra = "Cookie: SYNTHETIC_ONLY_COOKIE_0123456789"\n',
                       '\nextra = "sk-SYNTHETICONLY0123456789ABCDE"\n',
                       '\nextra = "Bearer SYNTHETIC_ONLY_BEARER_0123456789"\n',
                       '\nextra = "-----BEGIN PRIVATE KEY-----"\n',
                       '\nextra = "token = SYNTHETIC_ONLY_TOKEN_0123456789"\n'):
            with self.subTest(bytes=len(suffix)):
                self.assert_blocked(self.source_text() + suffix)

    def test_comment_bytes_inside_reviewed_method_are_not_masked(self):
        source = self.source_text()
        anchor = "        for newline in ("
        for comment in ('        # Authorization: SYNTHETIC_ONLY_HEADER_0123456789\n',
                        '        # sk-SYNTHETICONLY0123456789ABCDE\n'):
            changed = source.replace(anchor, comment + anchor, 1)
            self.assertNotEqual(source, changed)
            self.assert_blocked(changed)

    def test_unreviewed_method_and_class_context_remain_blocking(self):
        source = self.source_text()
        for old, new in (("test_empty_authorization_label_in_executable_java_is_not_a_value",
                          "test_unreviewed_empty_label"),
                         ("class AuthorizationLabelCheckpointTest(unittest.TestCase):",
                          "class AuthorizationLabelCheckpointTest(object):"),
                         ('self.assertEqual("pass", self.verdict(code))',
                          'self.assertEqual("hold", self.verdict(code))')):
            changed = source.replace(old, new, 1)
            self.assertNotEqual(source, changed)
            self.assert_blocked(changed)

    def test_known_literal_outside_reviewed_method_is_not_a_marker(self):
        self.assert_blocked(self.source_text() + '\noutside = \'lower.contains("authorization:")\'\n')

    def test_implicit_concatenation_and_fstrings_are_not_single_reviewed_tokens(self):
        source = self.source_text()
        original = "'lower.contains(\"authorization:\")'"
        for changed_literal in (original + " ''", "f" + original):
            changed = source.replace(original, changed_literal, 1)
            self.assertNotEqual(source, changed)
            self.assert_blocked(changed)

    def test_invalid_syntax_and_encoding_cannot_prove_fixture_context(self):
        source = self.source_text()
        self.assert_blocked(source + "\nif incomplete\n")
        with self.assertRaisesRegex(CP.CheckpointError, "secret-pattern"):
            CP.secret_free(b"\xff" + source.encode("utf-8"), self.fixture_path)

    def test_other_unreviewed_string_in_reviewed_method_remains_blocking(self):
        source = self.source_text()
        anchor = '        code = self.source(\'lower.contains("authorization:")\')'
        extra = '\n        unreviewed = "Authorization: SYNTHETIC_ONLY_HEADER_0123456789"'
        changed = source.replace(anchor, anchor + extra, 1)
        self.assertNotEqual(source, changed)
        self.assert_blocked(changed)


if __name__ == "__main__":
    unittest.main()
