import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.gptpro_pack_active_legacy import build_active_vs_legacy


class ActiveLegacyTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def write(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="")
        return hashlib.sha256(target.read_bytes()).hexdigest()

    def build(self, included=(), changed=(), **kwargs):
        return build_active_vs_legacy(
            self.root, list(included), list(changed), kst_now="2026-12-01 12:00 KST", **kwargs
        )

    def test_defaults_profiles_locations_and_snapshot(self):
        java = "main/java/Feature.java"
        yaml = "main/resources/application.yml"
        prop = "main/resources/application.properties"
        self.write(java, "class Feature {}\n")
        self.write(yaml, "feature:\n  enabled: true\n  other: true\n"
                         "---\nspring.config.activate.on-profile: local\nfeature.enabled: true\n")
        self.write(prop, "feature.enabled=${FEATURE_ENABLED:false}\nfeature.dynamic=${DYNAMIC}\n")
        self.write("main/resources/application-dev.properties", "feature.enabled=true\n")
        self.write("main/resources/application-secrets.yml", "feature.enabled: true\n")
        source = """// @Profile("ignore")
@ConditionalOnProperty(prefix="feature", name={"enabled", "other"},
    havingValue="true")
@Profile({"dev", "local & !prod"})
class Feature {
    @Value("${feature.other:false}") boolean other;
    @Value("${feature.dynamic:true}") boolean dynamic;
    @Value("${absent:${also.absent:false}}") boolean fallback;
    @ConditionalOnProperty(value="missing", matchIfMissing=true) void open() {}
    @ConditionalOnProperty("missing") void closed() {}
    @Profile("!prod & default") void baseline() {}
    @Profile("!(default | prod)") void neverHere() {}
    @Value("false") boolean literal;
} """
        options = {"source_texts": {java: source}}
        report, data = self.build([java], **options)
        rows = {row["line"]: row for row in data["features"]}
        self.assertEqual({line: row["status"] for line, row in rows.items()}, {
            2: "DISABLED_BY_DEFAULT", 4: "CONDITIONAL_GATED", 6: "ACTIVE_BY_DEFAULT",
            7: "CONDITIONAL_GATED", 8: "DISABLED_BY_DEFAULT", 9: "ACTIVE_BY_DEFAULT",
            10: "DISABLED_BY_DEFAULT", 11: "ACTIVE_BY_DEFAULT",
            12: "CONDITIONAL_GATED", 13: "DISABLED_BY_DEFAULT",
        })
        self.assertIn(f"{java}:2", report)
        self.assertIn(f"{prop}:1", rows[2]["defaults"])
        self.assertIn(f"{yaml}:3", rows[6]["defaults"])
        self.assertEqual(self.build([java, java], **options), (report, data))

    def test_explicit_baseline_profile_selects_profile_config(self):
        java = "main/java/Feature.java"
        self.write(java, '@Profile("dev") class Feature { @Value("${feature.enabled}") boolean enabled; }')
        base = "main/resources/application.properties"
        overlay = "main/resources/application-dev.properties"
        self.write(base, "spring.profiles.default=dev\nfeature.enabled=false\n")
        self.write(overlay, "feature.enabled=true\n")
        _, data = self.build([java])
        self.assertEqual([row["status"] for row in data["features"]], ["ACTIVE_BY_DEFAULT"] * 2)
        self.assertEqual([row["defaults"] for row in data["features"]], [[f"{base}:1"], [f"{overlay}:1"]])

    def test_callers_ignore_tests_comments_strings_imports_and_declarations(self):
        self.write("main/java/Legacy.java", """package a;
class Legacy {
    void unusedLegacy() { unusedLegacy(); }
    static void referenced() {}
    void separatelyCalled() {}
    @Scheduled(fixedDelay=100) void timer() {}
    @EventListener void event() {}
    boolean stub() { return false; }
    boolean real() { if (test()) return false; return true; }
}
class Peer { void use(Legacy target) { target.separatelyCalled(); } }
""")
        self.write("main/java/Caller.java", """import a.Forgotten;
class Caller {
    Runnable receiver = Legacy::referenced;
    String ignored = "Forgotten unusedLegacy()"; // Forgotten unusedLegacy()
    void unusedLegacy() {}
} """)
        self.write("main/java/Forgotten.java", "class Forgotten {}")
        self.write("src/test/java/OnlyTest.java", "class OnlyTest { Forgotten x; void call() { x.unusedLegacy(); } }")
        self.write("main/java/Entrypoints.java", """@Controller class ControllerEntry { void route() {} }
@RestController class RestEntry { void route() {} }
@Configuration class ConfigurationEntry { void configure() {} }
@Aspect class Advice { void advice() {} }
class Adapter implements DeviceSurfaceAdapter { void handle() {} }
class UnusedRunnable implements Runnable { @Override public void run() {} }
""")
        _, data = self.build()
        rows = {row["symbol"]: row["status"] for row in data["legacy"]}
        self.assertEqual(rows["Legacy#unusedLegacy"], "ZERO_INBOUND_OBSERVED")
        self.assertEqual(rows["Forgotten"], "ZERO_INBOUND_OBSERVED")
        self.assertEqual(rows["Legacy#stub"], "LITERAL_FALSE_STUB")
        self.assertEqual(rows["Legacy#real"], "ZERO_INBOUND_OBSERVED")
        self.assertEqual(rows["UnusedRunnable"], "ZERO_INBOUND_OBSERVED")
        for name in ("Legacy", "Legacy#referenced", "Legacy#separatelyCalled", "Legacy#timer",
                     "Legacy#event", "ControllerEntry#route", "RestEntry", "ConfigurationEntry",
                     "Advice#advice", "Adapter#handle"):
            self.assertNotIn(name, rows)

    def test_named_checks_distinguish_observed_paths(self):
        self.write("main/java/ContextOrchestrator.java", """class ContextOrchestrator {
    AnchorNarrower overdriveAnchorNarrower;
    void run() { maybeApplyOverdriveAnchorNarrowing(); }
    void maybeApplyOverdriveAnchorNarrowing() { if (overdriveAnchorNarrower == null) return; }
}""")
        self.write("main/java/OnnxRuntimeService.java", """class OnnxRuntimeService {
    boolean available() { return false; }
    boolean active() { return isReady(); }
}""")
        self.write("main/java/ProviderGuard.java", """class ProviderGuard {
    boolean isRetiredGroq(String provider) { return provider.equals("groq"); }
    boolean isRetiredDuckDuckGo(String provider) { return provider.equals("duckduckgo"); }
}""")
        self.write("main/java/UawAutolearnOrchestrator.java", """class UawAutolearnOrchestrator {
    @Scheduled(fixedDelay=100) void tick() {}
}""")
        self.write("scripts/uaw_autolearn_boot.py", "def main():\n    return {'requiresProductValidation': True}\n")
        self.write("build.gradle.kts", 'sourceSets { main { java { srcDirs("main/java") } } }\n'
                   'inputs.dir("app/src/main/java_clean")\n// srcDirs("project/src/main/java")\n')
        self.write("app/src/main/java_clean/Shadow.java", "class Shadow {}")
        self.write("project/src/main/java/Shadow.java", "class Shadow {}")
        _, data = self.build()
        rows = {row["symbol"]: row for row in data["knownTraps"]}
        self.assertEqual(rows["ContextOrchestrator#overdriveAnchorNarrower"]["status"], "CONDITIONAL_GATED")
        self.assertEqual(rows["OnnxRuntimeService#available"]["status"], "LITERAL_FALSE_STUB")
        self.assertEqual(rows["OnnxRuntimeService#active"]["status"], "OTHER_IMPLEMENTATION")
        self.assertEqual(rows["Groq"]["status"], "RETIREMENT_GUARD_OBSERVED")
        self.assertEqual(rows["DuckDuckGo"]["status"], "RETIREMENT_GUARD_OBSERVED")
        self.assertIn("scripts/uaw_autolearn_boot.py:2", rows["UawAutolearnOrchestrator"]["evidence"])
        for name in ("app/src/main/java_clean", "project/src/main/java"):
            self.assertEqual(rows[name]["status"], "INACTIVE_SOURCE_TREE")

    def test_gradle_source_registration_is_observed(self):
        self.write("build.gradle.kts", 'sourceSets { main { java { setSrcDirs(listOf(\n'
                   '    "main/java", "app/src/main/java_clean"\n)) } } }\n')
        _, data = self.build()
        rows = {row["symbol"]: row for row in data["knownTraps"]}
        self.assertEqual(rows["app/src/main/java_clean"]["status"], "DECLARED_SOURCE")
        self.assertEqual(rows["app/src/main/java_clean"]["evidence"], ["build.gradle.kts:2"])

    def test_drift_uses_live_bytes_and_symbols_inside_section_only(self):
        path = "main/java/Tracked.java"
        digest = self.write(path, "class Tracked { void live() {} }\r\n")
        row = f"UAW_DRIFT|core|{path}|Tracked#live|{digest}|focus"
        wrong = f"UAW_DRIFT|core|{path}|live(|{'0' * 64}|stale"
        missing = f"UAW_DRIFT|core|{path}|removed|{digest}|missing method"
        escaped = f"UAW_DRIFT|core|../outside.java|outside|{digest}|outside root"
        raw = f"{row}\n[uaw:drift-review] notes\n{row}\n{wrong}\n{missing}\n{escaped}\n[uaw:next]\n{row}\n"
        self.write("UAW.txt", raw)
        _, data = self.build([path], source_texts={path: "class Tracked { void removed() {} }"})
        rows = data["uawDrift"]
        self.assertEqual([row["status"] for row in rows], ["MATCH", "MODIFIED_SINCE_UAW", "MISSING", "MISSING"])
        self.assertEqual(rows[0]["liveSha256"], digest)
        self.assertEqual(rows[0]["line"], 3)
        self.assertEqual((self.root / "UAW.txt").read_bytes(), raw.encode("utf-8"))

    def test_dirty_summary_combines_head_untracked_and_supplied_paths(self):
        (self.root / ".git").mkdir()
        result = lambda output: subprocess.CompletedProcess([], 0, output, "")
        with patch("scripts.gptpro_pack_active_legacy.subprocess.run", side_effect=[
            result("main/java/A.java\0configs/example.yml\0outside.txt\0"),
            result("src/test/java/T.java\0docs/two words.md\0"),
        ]) as run:
            _, data = self.build(changed=["scripts\\added.py", "main/java/A.java", "other.txt"])
        self.assertIn("HEAD", run.call_args_list[0].args[0])
        self.assertEqual(run.call_args_list[0].kwargs["encoding"], "utf-8")
        self.assertEqual(data["dirty"]["count"], 5)
        self.assertEqual(data["dirty"]["groups"]["docs"], ["docs/two words.md"])
        self.assertEqual(data["dirty"]["groups"]["scripts"], ["scripts/added.py"])
        self.assertEqual(data["dirty"]["source"], "HEAD_AND_SUPPLIED")


if __name__ == "__main__":
    unittest.main()
