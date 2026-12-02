import hashlib
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import verify_chat_library_invariants as checker


class LiveWorkspaceTests(unittest.TestCase):
    def test_live_workspace(self):
        report = checker.audit(Path(__file__).resolve().parents[1])
        self.assertEqual(report["schemaVersion"], "awx.chat-library-invariants.v1")
        self.assertTrue(report["ok"], report["violations"])
        self.assertEqual(report["progressive"]["externalAssetCount"], 0)
        self.assertEqual(len(report["progressive"]["vendorSha256"]), 3)
        self.assertTrue(all(
            len(digest) == 64 for digest in report["progressive"]["vendorSha256"].values()
        ))


class FixtureTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.build = "build.gradle.kts"
        self.lock = "gradle.lockfile"
        self.properties = "main/resources/application.yml"
        self.meta = "main/resources/application-meta-display.yml"
        self.template = "main/resources/templates/chat-ui.html"
        self.css = "main/resources/static/css/chat-fixture.css"
        self.js = "main/resources/static/js/chat-fixture.js"
        self.lab = "main/resources/static/assets/chat-lab/nested"
        self.vendor = "main/resources/static/js/vendor/chat"
        declarations = {
            "dev.langchain4j:langchain4j": "1.0.1",
            "dev.langchain4j:langchain4j-open-ai": "1.0.1",
            "dev.langchain4j:langchain4j-embeddings-all-minilm-l6-v2-q": "1.0.1-beta6",
            "org.apache.lucene:lucene-core": "9.10.0",
            "org.apache.pdfbox:pdfbox": "3.0.3",
            "io.github.resilience4j:resilience4j-spring-boot3": "2.2.0",
            "org.neo4j.driver:neo4j-java-driver": "5.23.0",
            "org.jsoup:jsoup": "1.17.2",
        }
        self.write(self.build, """
plugins { id("org.springframework.boot") version "3.3.4" }
java { sourceCompatibility = JavaVersion.VERSION_17 }
apply(from = rootProject.file("gradle/spring-reliability.gradle.kts"))
dependencies {
    implementation(platform("org.springframework.boot:spring-boot-dependencies:3.3.4"))
""" + "".join(f'    implementation("{module}:{version}")\n'
               for module, version in declarations.items()) + "}\n")
        locked = {
            **declarations,
            "dev.langchain4j:langchain4j-embeddings": "1.0.1-beta6",
            "dev.langchain4j:langchain4j-core": "1.0.1",
            "org.springframework.boot:spring-boot": "3.3.4",
            "com.h2database:h2": "2.2.224",
        }
        self.write(self.lock, "".join(
            f"{module}:{version}=runtimeClasspath\n" for module, version in locked.items()
        ))
        self.write("gradle/spring-reliability.gradle.kts", """
dependencyLocking { lockMode.set(LockMode.STRICT) }
val invalidBoot = id.group == "org.springframework.boot" && id.version != "3.3.4"
val invalidLangchain = id.group == "dev.langchain4j" && id.version != "1.0.1" &&
    !(id.module.startsWith("langchain4j-embeddings") && id.version.startsWith("1.0.1-"))
""")
        settings = """spring:
  lifecycle:
    timeout-per-shutdown-phase: ${SPRING_LIFECYCLE_SHUTDOWN_TIMEOUT:20s}
server:
  shutdown: ${SERVER_SHUTDOWN:graceful}
"""
        self.write(self.properties, settings)
        self.write(self.meta, settings.replace("server:", """  datasource:
    url: ${LMS_DB_URL:jdbc:h2:file:./var/meta-display-db/lmsdb;MODE=MariaDB}
server:"""))
        pins = {}
        for name in (
            "marked-18.0.14.min.js", "dompurify-3.4.15.min.js", "katex-0.18.7.min.js",
        ):
            content = f"// fixture {name}\n"
            self.write(f"{self.vendor}/{name}", content)
            pins[name] = hashlib.sha256(content.encode("utf-8")).hexdigest()
        pin_patch = patch.object(checker, "VENDOR_SHA256", pins)
        pin_patch.start()
        self.addCleanup(pin_patch.stop)
        self.write(self.template, """
<link rel="stylesheet" href="/css/chat-fixture.css">
<script src="/js/chat-fixture.js"></script>
<a href="https://example.test/docs">Docs</a>
<!-- <script src="https://example.test/unloaded.js"></script> -->
""")
        self.write(self.css, """
/* @import "https://example.test/unloaded.css"; */
.answer { color: oklch(70% 0.2 20); background-image: url(/images/fixture.png); }
@media (prefers-reduced-motion: reduce) { .answer { animation: none; } }
""")
        self.write(self.js, 'const informationLink = "https://example.test/docs";\n')

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))

    def replace(self, relative, old, new):
        text = (self.root / relative).read_text(encoding="utf-8")
        self.assertIn(old, text)
        self.write(relative, text.replace(old, new))

    def assert_violation(self, code, path):
        report = checker.audit(self.root)
        self.assertFalse(report["ok"])
        self.assertIn(
            (code, path), [(item["code"], item["path"]) for item in report["violations"]],
            report["violations"],
        )

    def test_fixture_metadata_and_adoption(self):
        self.write(f"{self.lab}/plain.css", ".sample { color: black; }\n")
        report = checker.audit(self.root)
        self.assertTrue(report["ok"], report["violations"])
        readiness = report["conservative"]["upgradeReadiness"]
        self.assertEqual(
            {item["readiness"] for item in readiness},
            {"preserve", "tier_a_candidate", "tier_b_sandbox_only", "tier_c_blocked_java21"},
        )
        coverage = report["progressive"]["stylesheetCoverage"]
        self.assertEqual(coverage["total"], 2)
        self.assertEqual(coverage["oklch"]["paths"], [self.css])
        self.assertEqual(coverage["prefersReducedMotion"]["paths"], [self.css])
        self.assertEqual(report["progressive"]["chatLab"]["filesAudited"], 1)

    def test_declared_langchain_drift(self):
        self.replace(self.build, "langchain4j-open-ai:1.0.1", "langchain4j-open-ai:1.0.2")
        self.assert_violation("langchain4j_pin", self.build)

    def test_unapproved_locked_langchain_beta(self):
        self.replace(self.lock, "langchain4j-core:1.0.1", "langchain4j-core:1.0.1-beta6")
        self.assert_violation("langchain4j_pin", self.lock)

    def test_embeddings_beta_drift(self):
        self.replace(self.lock, "langchain4j-embeddings:1.0.1-beta6",
                     "langchain4j-embeddings:1.0.1-beta7")
        self.assert_violation("langchain4j_pin", self.lock)

    def test_java_21_source_compatibility(self):
        self.replace(self.build, "VERSION_17", "VERSION_21")
        self.assert_violation("java_version", self.build)

    def test_java_21_toolchain_with_java_17_source_compatibility(self):
        self.replace(self.build, "sourceCompatibility =", """
    toolchain { languageVersion.set(JavaLanguageVersion.of(21)) }
    sourceCompatibility =""")
        self.assert_violation("java_version", self.build)

    def test_missing_shutdown_default(self):
        self.replace(self.meta, "shutdown: ${SERVER_SHUTDOWN:graceful}", "")
        self.assert_violation("shutdown_mode", self.meta)

    def test_invalid_h2_path_and_shutdown_timeout(self):
        self.replace(self.meta, "/lmsdb;", "/lmsdb-alt;")
        self.replace(self.properties, "TIMEOUT:20s", "TIMEOUT:50s")
        self.assert_violation("h2_path", self.meta)
        self.assert_violation("shutdown_timeout", self.properties)

    def test_boot_h2_and_tier_a_lock_drift(self):
        self.replace(self.lock, "spring-boot:3.3.4", "spring-boot:3.4.0")
        self.replace(self.lock, "h2:2.2.224", "h2:2.3.232")
        self.replace(self.lock, "jsoup:1.17.2", "jsoup:1.18.1")
        for code in ("spring_boot_pin", "h2_pin", "tier_a_baseline"):
            with self.subTest(code=code):
                self.assert_violation(code, self.lock)

    def test_external_script_and_link_in_html_and_js(self):
        self.write(self.template, '<SCRIPT data-other=">" SRC=//cdn.example.test/remote.js>')
        self.write(self.js, """const fragment = '<link href="https://cdn.example.test/remote.css">';""")
        self.assert_violation("external_asset", self.template)
        self.assert_violation("external_asset", self.js)

    def test_external_css_references_in_nested_lab(self):
        path = f"{self.lab}/fixture.css"
        self.write(path, """
@import 'https://cdn.example.test/remote.css';
@import url(//cdn.example.test/another.css);
.answer { background: URL( "https://cdn.example.test/image.png" ); }
""")
        report = checker.audit(self.root)
        self.assertFalse(report["ok"])
        matches = [item for item in report["violations"] if item["code"] == "external_asset"]
        self.assertEqual(len(matches), 3)
        self.assertEqual({item["path"] for item in matches}, {path})

    def test_changed_and_missing_vendor(self):
        changed = f"{self.vendor}/marked-18.0.14.min.js"
        missing = f"{self.vendor}/katex-0.18.7.min.js"
        self.write(changed, "// modified\n")
        (self.root / missing).unlink()
        self.assert_violation("vendor_checksum", changed)
        self.assert_violation("missing_file", missing)

    def test_json_exit_codes(self):
        with patch.object(checker, "ROOT", self.root):
            with redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(checker.main(["--json"]), 0)
                self.assertTrue(json.loads(stdout.getvalue())["ok"])
            self.replace(self.properties, "SERVER_SHUTDOWN:graceful", "SERVER_SHUTDOWN:immediate")
            with redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(checker.main(["--json"]), 2)
                self.assertFalse(json.loads(stdout.getvalue())["ok"])


if __name__ == "__main__":
    unittest.main()
