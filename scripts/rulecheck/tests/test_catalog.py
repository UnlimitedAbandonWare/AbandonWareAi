import pathlib, sys, tempfile, textwrap, unittest, warnings
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import catalog  # noqa: E402


class CatalogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat = catalog.load()

    def test_load_returns_dict_of_rules(self):
        self.assertIsInstance(self.cat, dict)
        self.assertGreaterEqual(len(self.cat), 30)
        for rid, rule in self.cat.items():
            self.assertEqual(rid, rule.id)
            self.assertIn(rule.severity, ("BLOCK", "WARN", "INFO"))
            self.assertTrue(rule.detector)
            self.assertTrue(rule.applies_to)
            self.assertTrue(rule.rationale)
            self.assertTrue(rule.title)

    def test_get(self):
        r = catalog.get("GIT-NO-DESTRUCTIVE-OPS", self.cat)
        self.assertIsNotNone(r)
        self.assertEqual(r.severity, "BLOCK")
        self.assertIsNone(catalog.get("NOPE-NOTHING", self.cat))

    def test_for_file_glob(self):
        java = catalog.for_file(
            "main/java/com/nova/protocol/fusion/NovaNextFusionService.java", self.cat)
        ids = {r.id for r in java}
        self.assertIn("NOVA-MAX-ADJUSTMENT-GUARD", ids)
        ps1 = catalog.for_file("scripts/git_secret_guard.ps1", self.cat)
        self.assertNotIn("NOVA-MAX-ADJUSTMENT-GUARD", {r.id for r in ps1})
        # windows backslash path normalizes and still matches java globs
        win = catalog.for_file("main\\java\\com\\x\\Y.java", self.cat)
        self.assertTrue(any(r.id.startswith(("GUARD-", "NOVA-", "CONF-")) for r in win))

    def test_validate_real_catalog_clean(self):
        # every rule.source file:line must exist in the live tree
        self.assertEqual(catalog.validate(self.cat), [])

    def test_missing_yaml_failsoft(self):
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            cat = catalog.load(pathlib.Path("nonexistent_xyz_9f3.yaml"))
        self.assertEqual(cat, {})
        self.assertTrue(w)

    def test_validate_detects_issues(self):
        yml = textwrap.dedent(
            """\
            version: 1
            rules:
              - id: BAD-1
                title: t
                severity: NOPE
                source: "no/such/file.md:1"
                applies_to: ["**/*.java"]
                detector: det_x
                autofix: false
                rationale: r
              - id: BAD-1
                title: t2
                severity: WARN
                source: "UAW.txt:99999999"
                applies_to: []
                detector: bogusname
                autofix: false
                rationale: r
            """)
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "rules_catalog.yaml"
            p.write_text(yml, encoding="utf-8")
            cat = catalog.load(p)
            joined = "\n".join(catalog.validate(cat, p))
        self.assertIn("duplicate", joined.lower())
        self.assertIn("severity", joined.lower())
        self.assertIn("source", joined.lower())
        self.assertIn("detector", joined.lower())


if __name__ == "__main__":
    unittest.main()
