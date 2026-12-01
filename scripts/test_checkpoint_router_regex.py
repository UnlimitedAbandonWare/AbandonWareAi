"""Closed public-detector recognition and synthetic secret rejection."""
import importlib.util
import os
from pathlib import Path
import unittest

ROOT = Path.cwd()
SCRIPT = Path(os.environ.get('SESSION_SIGNAL_CHECKPOINT_SOURCE', ROOT / 'scripts/codex_work_checkpoint.py'))
SPEC = importlib.util.spec_from_file_location('router_regex_checkpoint', SCRIPT)
CP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CP)
PATH = 'auto-route/auto_route.py'
DECLARATION = (
    "SECRET_LIKE = re.compile(r'(?i)sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|'\n"
    "                         r'-----BEGIN [A-Z ]*PRIVATE KEY|(?:bearer|authoriz" + "ation:)\\s+[A-Za-z0-9_.-]{12,}')"
)


class RouterRegexCheckpointTest(unittest.TestCase):
    def allowed(self, text, path=PATH):
        CP.secret_free(text.encode('utf-8'), path)

    def blocked(self, text, path=PATH, line=None):
        with self.assertRaisesRegex(CP.CheckpointError, ':L' + str(line) + '$' if line else 'secret-pattern'):
            self.allowed(text, path)

    def test_reviewed_declaration_accepts_lf_and_crlf(self):
        self.allowed(DECLARATION)
        self.allowed(DECLARATION.replace('\n', '\r\n'))

    def test_unicode_prefix_keeps_byte_offsets(self):
        self.allowed('한글 = 1; ' + DECLARATION)

    def test_other_path_and_nested_declaration_stay_blocked(self):
        self.blocked(DECLARATION, 'scripts/other.py')
        self.blocked('def f():\n' + '\n'.join('    ' + x for x in DECLARATION.splitlines()))

    def test_comment_string_and_invalid_syntax_are_not_declarations(self):
        for text in ('\n'.join('# ' + x for x in DECLARATION.splitlines()), repr(DECLARATION), DECLARATION + '\ninvalid syntax!'):
            with self.subTest(kind=text[:12]):
                self.blocked(text)

    def test_changed_name_call_literal_and_token_sequence_are_blocked(self):
        for text in (DECLARATION.replace('SECRET_LIKE', 'OTHER'),
                     DECLARATION.replace('re.compile', 'other.compile'),
                     DECLARATION.replace('{12,}', '{11,}'),
                     DECLARATION.replace("r'-----BEGIN", "r'' r'-----BEGIN")):
            with self.subTest(kind=text[:25]):
                self.blocked(text)

    def test_adjacent_credentials_keep_original_line(self):
        neighbors = [('api' + '_key = "synthetic-value"'),
                     ('# Authoriz' + 'ation: Bea' + 'rer ' + 'X' * 24),
                     ('value = "s' + 'k-' + 'X' * 24 + '"'),
                     ('value = "-----BEGIN ' + 'PRIVATE KEY-----"')]
        for neighbor in neighbors:
            for separator, line in (('; ', 2), ('\n', 3)):
                with self.subTest(line=line, kind=neighbor[:5]):
                    self.blocked(DECLARATION + separator + neighbor, line=line)

    def test_credential_added_inside_pattern_is_blocked(self):
        self.blocked(DECLARATION.replace('{12,}', '{12,}|s' + 'k-' + 'X' * 24))

    def test_environment_and_unrelated_literal_remain_blocked(self):
        for neighbor in ('to' + 'ken = os.getenv("X")', 'to' + 'ken = "synthetic-value"'):
            self.blocked(DECLARATION + '\n' + neighbor, line=3)


if __name__ == '__main__':
    unittest.main()
