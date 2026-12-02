"""Empty URL clearing versus synthetic credential writes; temporary roots only."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from scripts.test_codex_work_checkpoint import CP, decision


LABEL = "pass" + "word"
PATHS = ("main/fixture.js", "tools/fixture.cjs", "fixture.mjs")


def clearing(quote='"', gap=""):
    return "url." + LABEL + gap + "=" + gap + quote * 2 + gap + ";"


class EmptyPasswordScanTest(unittest.TestCase):
    def allowed(self, source):
        for path in PATHS:
            with self.subTest(path=path):
                CP.secret_free(source.encode(), path)

    def blocked(self, source, paths=PATHS):
        for path in paths:
            with self.subTest(path=path), self.assertRaisesRegex(CP.CheckpointError, "secret-pattern"):
                CP.secret_free(source.encode(), path)

    def test_exact_wp03_compound_url_sanitizer(self):
        source = ("      try{const url=new URL(value);url.username='';" + clearing("'")
                  + "url.search='';url.hash='';return url.href;}catch{return null;}")
        self.allowed(source)

    def test_standalone_quote_and_spacing_variants(self):
        for quote in ("'", '"'):
            for gap in ("", " ", "\t", "\n", "\r\n"):
                with self.subTest(quote=quote, gap=repr(gap)):
                    self.allowed("  " + clearing(quote, gap))

    def test_compound_statement_boundaries_and_neighbouring_strings(self):
        for quote in ("'", '"'):
            for prefix, suffix in (("const url=new URL(value);", "return url.href;"),
                                   ("try{", "}catch{}"),
                                   ("function f(){", "}"),
                                   ("if(ok){}", ""),
                                   ('const hint="text;{}";', ""),
                                   ('const hint="https://example.invalid/";', ""),
                                   ('const re=/[;{}]/;', "")):
                for gap in ("", " ", "\t", "\n"):
                    with self.subTest(prefix=prefix, gap=repr(gap), quote=quote):
                        self.allowed(prefix + gap + clearing(quote, gap) + suffix)

    def test_nonempty_and_expression_rhs_stay_blocked(self):
        for rhs in ('"synthetic-value"', "'synthetic-value'", '" "', '""+value',
                    '""||value', '"".concat(value)', '("synthetic-value")',
                    '`${value}`', '``', 'read(value)', '"\\x00"'):
            with self.subTest(rhsLength=len(rhs)):
                self.blocked("try{url." + LABEL + "=" + rhs + ";}catch{}")

    def test_comment_string_regex_and_template_mimics_stay_blocked(self):
        code = clearing("'")
        for source in ("// " + code, "/* " + code + " */", '"' + code + '"',
                       "`" + code + "`", "`prefix ${" + code + "}`",
                       "const r=/;" + code + "/;", "const r=/{" + code + "}/;",
                       "/*unterminated " + code, "`unterminated " + code,
                       '"unterminated ;' + code):
            with self.subTest(kind=source[:12]):
                self.blocked(source)

    def test_ambiguous_assignment_and_boundary_forms_stay_blocked(self):
        for source in ("object.url." + LABEL + '="";',
                       "object?.url." + LABEL + '="";',
                       "url ." + LABEL + "=\"\";",
                       "url." + LABEL + '= ""',
                       "url." + LABEL + '= "" + secret;',
                       "url." + LABEL + '== "";',
                       "url." + LABEL + "=/*comment*/\"\";",
                       "if(ok) " + clearing(),
                       "call(" + clearing() + ")",
                       "url." + LABEL + '="" /*comment*/;',
                       "url." + LABEL + '= ";',
                       "url." + LABEL + '= ""suffix;'):
            with self.subTest(length=len(source)):
                self.blocked(source)

    def test_only_assignment_label_is_masked(self):
        source = "try{" + clearing() + "}catch{}"
        masked = CP.nonliteral_ui_expressions(source, PATHS[0])
        self.assertEqual(source.replace(LABEL, " " * len(LABEL)), masked)
        self.assertEqual(len(source), len(masked))

    def test_unrecognized_slash_contexts_fail_closed(self):
        # The bounded lexer cannot disambiguate every division/regex context.
        # Unknown slash tokens must never grant the broader empty-write rule.
        for prefix in ("if(ok) /;", "while(ok) /;", "if(ok){}else /;", "call() / /;"):
            with self.subTest(prefix=prefix):
                self.blocked(prefix + clearing("'") + "/.test(value);")
        self.blocked("const ratio=a/b;" + clearing())

    def test_nested_template_text_keeps_the_old_strict_rule(self):
        code = "url." + LABEL + "='';"
        for inner in ("literal;" + code, "literal{" + code + "}text"):
            nested = "const view=`outer ${`" + inner + "`} tail`;"
            with self.subTest(boundary=inner[:8]):
                self.blocked(nested)
                self.blocked("<script>" + nested + "</script>", paths=("review.html",))

    def test_adjacent_values_and_existing_secret_families_stay_blocked(self):
        samples = ["api" + "Key='synthetic-value';", "to" + "ken='synthetic-value';",
                   "author" + "ization: synthetic-value", "coo" + "kie: synthetic-value",
                   "Bea" + "rer " + "x" * 24,
                   "-----BEGIN " + "PRIVATE KEY-----"]
        samples += [prefix + "x" * 25 for prefix in
                    ("sk" + "-", "AI" + "za", "gs" + "k_", "pc" + "sk_",
                     "sb_" + "secret_", "sb_" + "publishable_", "sb" + "p_")]
        for value in samples:
            with self.subTest(length=len(value)):
                self.blocked("try{" + clearing() + "}catch{}\n" + value)
                self.blocked(value + "\n" + clearing())

    def test_untyped_and_foreign_language_paths_stay_strict(self):
        self.blocked("try{" + clearing() + "}catch{}",
                     ("notes.md", "settings.yaml", "fixture.py", "Example.java", ""))


class EmptyPasswordCheckpointTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.target = "main/fixture.js"
        self.path = self.root / self.target
        self.path.parent.mkdir()
        self.path.write_text("// synthetic baseline\n")
        lease = self.root / "__patch_drop__/source-edit-locks/fixture.lock/lease.json"
        lease.parent.mkdir(parents=True)
        lease.write_text(json.dumps(dict(root=str(self.root), ownerId="synthetic-owner",
            mutationAllowed=True, coordinationMode="target-scoped", targetPaths=[self.target],
            expiresAtUtc=(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat())))
        self.lease = lease.relative_to(self.root).as_posix()
        self.run = "data/agent-handoff/codex-autonomy/synthetic-empty-clearing/cycle"

    def begin(self):
        return CP.begin(self.root, self.run, [self.target], decision(), self.lease)

    def test_begin_apply_seal_accept_exact_empty_clearing(self):
        source = "try{" + clearing() + "}catch{}\n"
        self.path.write_text(source)
        self.assertEqual("prepared", self.begin()["status"])
        replacement = self.root / "replacement.txt"
        replacement.write_text(source + "// synthetic change\n")
        self.assertEqual("applied", CP.apply(self.root, self.run, self.target, replacement)["status"])
        self.assertEqual("sealed", CP.seal(self.root, self.run)["status"])
        self.assertTrue((self.root / self.run / "change.diff").is_file())

    def unsafe(self):
        return "try{url." + LABEL + "='synthetic-value';}catch{}\n"

    def test_begin_rejects_nonempty_without_checkpoint_writes(self):
        self.path.write_text(self.unsafe())
        before = self.path.read_bytes()
        with self.assertRaisesRegex(CP.CheckpointError, "secret-pattern"):
            self.begin()
        self.assertEqual(before, self.path.read_bytes())
        self.assertFalse((self.root / self.run).exists())

    def test_apply_rejects_nonempty_without_target_or_receipt_change(self):
        self.begin()
        replacement = self.root / "replacement.txt"
        replacement.write_text(self.unsafe())
        before = self.path.read_bytes()
        state = (self.root / self.run / "checkpoint.json").read_bytes()
        with self.assertRaisesRegex(CP.CheckpointError, "secret-pattern"):
            CP.apply(self.root, self.run, self.target, replacement)
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(state, (self.root / self.run / "checkpoint.json").read_bytes())

    def test_seal_rejects_nonempty_without_diff_or_sealed_state(self):
        self.begin()
        self.path.write_text(self.unsafe())
        state = (self.root / self.run / "checkpoint.json").read_bytes()
        with self.assertRaisesRegex(CP.CheckpointError, "secret-pattern"):
            CP.seal(self.root, self.run)
        self.assertEqual(state, (self.root / self.run / "checkpoint.json").read_bytes())
        self.assertFalse((self.root / self.run / "change.diff").exists())


if __name__ == "__main__":
    unittest.main()
