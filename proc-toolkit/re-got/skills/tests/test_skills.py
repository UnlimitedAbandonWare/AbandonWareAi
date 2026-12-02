"""Check draft structure and references against the read-only interface SSOT."""

from pathlib import Path
import re
import unittest


SKILLS = Path(__file__).resolve().parents[1]
CONTRACT_PATH = SKILLS.parent / "_contract" / "CONTRACT.md"
NAMES = ("re-backtrack-got-sol61", "devin-cli-headless-spec")
SOURCE_PATH = re.compile(
    r"(?<![\w./<>-])((?:[\w.<>-]+/)+[\w.<>-]+\.(?:py|md))\b"
)


def layout_sources(contract):
    """Expand the layout's directory/file pairs, including all six probes."""
    section = contract.split("## Layout", 1)[1].split("## Fixtures", 1)[0]
    paths = set()
    for line in section.splitlines():
        if not line.startswith("- "):
            continue
        spans = re.findall(r"`([^`]+)`", line)
        directories = [span for span in spans if span.endswith("/")]
        for span in spans:
            if not re.fullmatch(r"[\w./-]+\.(?:py|md)", span):
                continue
            for directory in directories:
                paths.add(span if span.startswith(directory) else directory + span)
    # The SSOT file itself belongs to the explicitly declared _contract/ lane.
    if "`_contract/`" in section:
        paths.add("_contract/CONTRACT.md")
    return paths


def unknown_sources(text, declared):
    unknown = set()
    for path in SOURCE_PATH.findall(text):
        if path.startswith("<") or path.startswith("var/re-store/"):
            continue  # Output artifacts and the repository-level raw store.
        if "<name>" in path:
            pattern = re.escape(path).replace(re.escape("<name>"), r"[^/]+")
            if not any(re.fullmatch(pattern, item) for item in declared):
                unknown.add(path)
        elif path not in declared:
            unknown.add(path)
    return unknown


class SkillDraftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.contract = CONTRACT_PATH.read_text(encoding="utf-8-sig")
        cls.declared = layout_sources(cls.contract)
        cls.drafts = {
            name: (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
            for name in NAMES
        }
        cls.readme = (SKILLS / "README.md").read_text(encoding="utf-8")

    def test_frontmatter_and_line_limits(self):
        for name, text in self.drafts.items():
            with self.subTest(skill=name):
                lines = text.splitlines()
                self.assertLessEqual(len(lines), 70)
                self.assertEqual(lines[0], "---")
                closing = lines.index("---", 1)
                # These drafts deliberately use a strict, valid YAML subset.
                self.assertEqual(closing, 3)
                self.assertEqual(lines[1], "name: " + name)
                self.assertRegex(lines[2], r'^description: "[^"\r\n]+"$')
                self.assertTrue(lines[closing + 1].startswith("# "))

    def test_source_references_belong_to_contract_layout(self):
        for name, text in self.drafts.items():
            with self.subTest(skill=name):
                self.assertGreater(len(SOURCE_PATH.findall(text)), 5)
                self.assertEqual(unknown_sources(text, self.declared), set())

    def test_path_validation_rejects_undeclared_sources(self):
        self.assertEqual(
            unknown_sources("Use `invented/runner.py`.", self.declared),
            {"invented/runner.py"},
        )

    def test_probe_template_resolves_to_all_six_layout_sources(self):
        probes = {path for path in self.declared if path.startswith("probes/")}
        self.assertEqual(
            probes,
            {f"probes/{name}/probe.py" for name in (
                "portscan", "deadpid", "restartloop", "reportstate", "logfail", "load"
            )},
        )
        self.assertEqual(
            unknown_sources("`probes/<name>/probe.py`", self.declared), set()
        )
        self.assertEqual(
            unknown_sources("`probes/<wrong>/probe.py`", self.declared),
            {"probes/<wrong>/probe.py"},
        )

    def test_cli_synopses_are_verbatim_contract_interfaces(self):
        contract_commands = set(re.findall(r"`(python -B [^`]+)`", self.contract))
        for name, text in self.drafts.items():
            with self.subTest(skill=name):
                commands = re.findall(r"`(python -B [^`]+)`", text)
                self.assertGreaterEqual(len(commands), 3)
                for command in commands:
                    self.assertIn(command, contract_commands)
                codex_commands = re.findall(r"`(exec --json [^`]+)`", text)
                self.assertEqual(len(codex_commands), 1)
                self.assertIn("`" + codex_commands[0] + "`", self.contract)

    def test_exit_contracts_match_their_producing_components(self):
        judge_exits = (
            "Exit codes: PASS 0, RETRY 2, PROMOTE 3, ABANDON 4, judge internal error 1."
        )
        runner_exits = "Exit: 0 ok/dry_run, 2 child failed/blocked/cap_full, 3 timeout, 1 internal."
        self.assertIn(judge_exits, self.contract)
        self.assertIn(runner_exits, self.contract)
        for text in self.drafts.values():
            self.assertIn(judge_exits, text)
        self.assertIn(runner_exits, self.drafts["devin-cli-headless-spec"])

    def test_five_fixture_cases_match_contract(self):
        pattern = r"\b(crash|zombie|timeout|permission|schema)\s*->\s*(\w+)\((\d+)\)"
        expected = set(re.findall(pattern, self.contract))
        self.assertEqual(len(expected), 5)
        for name, text in self.drafts.items():
            with self.subTest(skill=name):
                self.assertEqual(set(re.findall(pattern, text)), expected)

    def test_runner_result_keys_match_contract(self):
        spec_section = self.contract.split("Out: `<out_dir>/result.json`", 1)[1]
        spec_section = spec_section.split("and `<out_dir>/result.md`", 1)[0]
        expected = set(re.findall(r'"(\w+)"\s*(?=[:,}])', spec_section))
        text = self.drafts["devin-cli-headless-spec"]
        keys = re.search(r"Require result.json keys `([^`]+)`", text).group(1)
        actual = {key.strip() for key in keys.split(",")}
        self.assertEqual(actual, expected)

    def test_readme_limit_and_blocker_line(self):
        self.assertLessEqual(len(self.readme.splitlines()), 40)
        self.assertRegex(self.readme, r"(?m)^BLOCKED: (none|[^\n]+)$")


if __name__ == "__main__":
    unittest.main()
