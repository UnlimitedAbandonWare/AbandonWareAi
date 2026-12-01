import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import build_freshness_probe as probe


class BuildFreshnessIdentityTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.write_file("main/java/A.java", "class A {}", 100)

    def write_file(self, relative, text, mtime):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        os.utime(path, (mtime, mtime))
        return path

    def write_jar(self, build_dir, build_id, mtime, entry="BOOT-INF/classes/git.properties"):
        path = self.root / build_dir / "libs" / "app.jar"
        path.parent.mkdir(parents=True)
        with zipfile.ZipFile(path, "w") as bundle:
            bundle.writestr(entry, f"awx.build.id={build_id}\ngit.commit.id.abbrev=abc123\n")
        os.utime(path, (mtime, mtime))
        return path

    def run_probe(self, *flags, pids=(99,), live_id=None):
        output = io.StringIO()
        args = ["probe", "--root", str(self.root), "--port", "25099", "--json", *flags]
        with contextlib.redirect_stdout(output), patch.object(probe.sys, "argv", args), \
                patch.object(probe, "listening_pids", return_value=list(pids)), \
                patch.object(probe, "process_start", return_value=("java", 500)), \
                patch.object(probe, "read_live_build_id", return_value=live_id) as read_live:
            with self.assertRaises(SystemExit) as raised:
                probe.main()
        return raised.exception.code, json.loads(output.getvalue()), read_live

    def test_auto_discovers_flat_and_nested_split_build_dirs(self):
        self.write_jar("build-lane", "flat", 200)
        nested = self.write_jar("build/host", "nested", 300)
        code, result, live = self.run_probe()
        self.assertEqual(0, code)
        self.assertEqual("FRESH", result["verdict"])
        self.assertEqual("nested", result["artifactIdentity"]["awx.build.id"])
        self.assertEqual("abc123", result["artifactIdentity"]["git.commit.id.abbrev"])
        self.assertEqual(str(nested), result["artifactIdentity"]["path"])
        live.assert_not_called()

    def test_default_jar_is_preferred_and_explicit_dirs_override_it(self):
        self.write_jar("build", "default", 200)
        self.write_jar("build-other", "other", 260)
        self.write_jar("custom", "chosen", 300, "META-INF/build-info.properties")
        self.assertEqual("default", self.run_probe()[1]["artifactIdentity"]["awx.build.id"])
        code, result, _ = self.run_probe("--build-dir", "build-other", "--build-dir", str(self.root / "custom"))
        self.assertEqual(0, code)
        self.assertEqual("chosen", result["artifactIdentity"]["awx.build.id"])

    def test_classes_only_uses_generated_git_properties(self):
        self.write_file("build-lane/classes/A.class", "fixture", 200)
        self.write_file(
            "build-lane/generated/awx-buildinfo/git.properties",
            "awx.build.id : classes-run\ngit.commit.id.abbrev=abc123\n", 490,
        )
        code, result, _ = self.run_probe()
        self.assertEqual(0, code)
        self.assertEqual("classes-run", result["artifactIdentity"]["awx.build.id"])
        self.assertEqual(1, result["artifacts"]["classesDir"]["fileCount"])

    def test_live_mismatch_and_warn_only_have_distinct_exit_codes(self):
        self.write_jar("build", "artifact", 200)
        for flags, expected in (((), 10), (("--warn-only",), 0)):
            with self.subTest(flags=flags):
                code, result, live = self.run_probe("--check-live-info", *flags, live_id="running")
                live.assert_called_once_with(25099)
                self.assertEqual(expected, code)
                self.assertEqual(10, result["exitCode"])
                self.assertEqual("STALE_BUILD_ID", result["verdict"])
                self.assertEqual("FRESH", result["artifactVerdict"])
                self.assertFalse(result["freshnessPassed"])

    def test_newer_classes_do_not_mask_stale_jar_in_jar_mode(self):
        self.write_jar("build-lane", "old-jar", 90)
        self.write_file("build/classes/A.class", "compiled", 200)
        self.assertEqual((0, "FRESH"), self._verdict())
        code, result, _ = self.run_probe("--artifact-kind", "jar")
        self.assertEqual((6, "STALE_JAR"), (code, result["verdict"]))
        self.assertEqual("STALE_JAR", result["jarVerdict"])
        self.assertEqual("FRESH", result["classesVerdict"])
        self.assertFalse(result["freshnessPassed"])
        code, result, _ = self.run_probe("--artifact-kind", "jar", "--warn-only")
        self.assertEqual((0, 6, False), (code, result["exitCode"], result["freshnessPassed"]))
        code, result, _ = self.run_probe("--artifact-kind", "jar", "--check-live-info", live_id="other")
        self.assertEqual((6, "STALE_JAR"), (code, result["verdict"]))

    def _verdict(self, *flags):
        code, result, _ = self.run_probe(*flags)
        return code, result["verdict"]

    def test_classes_mode_uses_its_own_mtime_and_identity(self):
        self.write_jar("build", "jar", 200)
        classes = self.write_file("build/classes/A.class", "compiled", 90)
        self.write_file("build/generated/awx-buildinfo/git.properties", "awx.build.id=classes", 450)
        self.assertEqual((6, "STALE_CLASSES"), self._verdict("--artifact-kind", "classes"))
        os.utime(classes, (300, 300))
        code, result, _ = self.run_probe("--artifact-kind", "classes", "--check-live-info", live_id="classes")
        self.assertEqual((0, "FRESH", True), (code, result["verdict"], result["freshnessPassed"]))
        self.assertEqual("classes", result["artifactIdentity"]["awx.build.id"])

    def test_missing_selected_artifact_does_not_use_other_kind(self):
        self.write_file("build/classes/A.class", "compiled", 200)
        code, result, _ = self.run_probe("--artifact-kind", "jar")
        self.assertEqual((8, "NO_ARTIFACT", "NO_JAR"), (code, result["verdict"], result["jarVerdict"]))
        self.assertEqual("FRESH", result["classesVerdict"])
        self.write_jar("build-other", "jar", 200)
        code, result, _ = self.run_probe("--build-dir", "build-other", "--artifact-kind", "classes")
        self.assertEqual((8, "NO_ARTIFACT", "NO_CLASSES"), (code, result["verdict"], result["classesVerdict"]))

    def test_warn_only_preserves_stale_jvm_in_json(self):
        self.write_jar("build", "newer-than-jvm", 600)
        code, result, _ = self.run_probe("--artifact-kind", "jar", "--warn-only")
        self.assertEqual((0, 7, "STALE_JVM", False),
                         (code, result["exitCode"], result["verdict"], result["freshnessPassed"]))

    def test_fingerprint_hashes_paths_and_contents_but_not_mtime(self):
        config = self.write_file("gradle.properties", "key=first", 100)
        baseline = probe.compute_input_fingerprint(self.root, ("main/java", "main"))
        self.assertEqual((2, 0), (baseline["fileCount"], baseline["ignoredVolatileCount"]))
        os.utime(config, (200, 200))
        self.assertEqual(baseline, probe.compute_input_fingerprint(self.root, ("main", "main/java")))
        self.write_file("gradle.properties", "key=second", 200)
        self.assertNotEqual(baseline["fingerprint"], probe.compute_input_fingerprint(self.root)["fingerprint"])
        before_rename = probe.compute_input_fingerprint(self.root)["fingerprint"]
        (self.root / "main/java/A.java").rename(self.root / "main/java/B.java")
        self.assertNotEqual(before_rename, probe.compute_input_fingerprint(self.root)["fingerprint"])

    def test_fingerprint_ignores_generated_outputs_and_metadata_timestamps(self):
        for directory in ("build", ".gradle", ".git", "node_modules"):
            self.write_file(f"main/java/{directory}/ignored.txt", "fixture", 100)
        for filename, key in (("git.properties", "git.build.time"), ("build-info.properties", "build.time")):
            self.write_file(f"main/resources/{filename}", f"name=demo\n{key}=2001-01-01\n", 100)
        self.write_file("main/resources/bootBuildInfo", "#Mon Jan 01\nbootBuildInfo.time=2001-01-01", 100)
        baseline = probe.compute_input_fingerprint(self.root)
        self.assertEqual((4, 3), (baseline["fileCount"], baseline["ignoredVolatileCount"]))
        self.write_file("main/java/build/ignored.txt", "changed", 200)
        self.write_file("main/resources/git.properties", "name=demo\ngit.build.time=2002-01-01\n", 200)
        self.write_file("main/resources/build-info.properties", "name=demo\nbuild.time=2002-01-01\n", 200)
        self.write_file("main/resources/bootBuildInfo", "#Tue Jan 01\nbootBuildInfo.time=2002-01-01", 200)
        self.assertEqual(baseline, probe.compute_input_fingerprint(self.root))
        self.write_file("main/resources/build-info.properties", "name=other\nbuild.time=2002-01-01\n", 200)
        self.assertNotEqual(baseline["fingerprint"], probe.compute_input_fingerprint(self.root)["fingerprint"])

    def test_cache_reuse_requires_both_input_and_artifact_hashes(self):
        jar = self.write_jar("build", "recorded", 200)
        cache = self.root / "fingerprint.json"
        flags = ("--artifact-kind", "jar", "--fingerprint-cache", str(cache))
        self.assertFalse(self.run_probe(*flags)[1]["artifactReuse"]["reuseAllowed"])
        self.assertFalse(cache.exists())
        code, recorded, _ = self.run_probe(*flags, "--record-verified-fingerprint")
        self.assertEqual(0, code)
        self.assertFalse(recorded["artifactReuse"]["reuseAllowed"])
        saved = json.loads(cache.read_text(encoding="utf-8"))
        self.assertEqual({"fingerprint", "artifactSha256", "awxBuildId", "recordedAtUtc"}, set(saved))
        self.assertEqual("recorded", saved["awxBuildId"])
        self.assertEqual(hashlib.sha256(jar.read_bytes()).hexdigest(), saved["artifactSha256"])
        self.assertTrue(self.run_probe(*flags)[1]["artifactReuse"]["reuseAllowed"])
        self.write_file("main/java/A.java", "class A { int n; }", 100)
        self.assertFalse(self.run_probe(*flags)[1]["artifactReuse"]["reuseAllowed"])
        self.write_file("main/java/A.java", "class A {}", 100)
        with jar.open("ab") as output:
            output.write(b"changed")
        os.utime(jar, (200, 200))
        self.assertFalse(self.run_probe(*flags)[1]["artifactReuse"]["reuseAllowed"])
        jar.unlink()
        reuse = self.run_probe(*flags)[1]["artifactReuse"]
        self.assertFalse(reuse["reuseAllowed"])
        self.assertFalse(reuse["artifactSha256"])

    def test_corrupt_cache_fails_soft_and_warn_only_cannot_record_stale_jar(self):
        self.write_jar("build", "stale", 90)
        cache = self.write_file("fingerprint.json", "{broken", 100)
        code, result, _ = self.run_probe("--artifact-kind", "jar", "--fingerprint-cache", str(cache),
                                         "--record-verified-fingerprint", "--warn-only")
        self.assertEqual((0, 6, False), (code, result["exitCode"], result["artifactReuse"]["reuseAllowed"]))
        self.assertEqual("{broken", cache.read_text(encoding="utf-8"))

    def test_classes_cache_hash_covers_every_class_file(self):
        self.write_file("build/classes/com/example/build/A.class", "compiled A", 200)
        self.write_file("build/classes/B.class", "compiled B", 300)
        flags = ("--artifact-kind", "classes", "--fingerprint-cache", str(self.root / "fingerprint.json"))
        self.assertEqual((0, "FRESH"), self._verdict(*flags, "--record-verified-fingerprint"))
        self.assertTrue(self.run_probe(*flags)[1]["artifactReuse"]["reuseAllowed"])
        self.write_file("build/classes/com/example/build/A.class", "changed", 200)
        self.assertFalse(self.run_probe(*flags)[1]["artifactReuse"]["reuseAllowed"])

    def test_auto_freshness_from_newer_classes_does_not_record_stale_jar(self):
        self.write_jar("build", "old-jar", 90)
        self.write_file("build/classes/A.class", "compiled", 200)
        cache = self.root / "fingerprint.json"
        code, result, _ = self.run_probe("--fingerprint-cache", str(cache), "--record-verified-fingerprint")
        self.assertEqual((0, "FRESH", "STALE_JAR"), (code, result["verdict"], result["jarVerdict"]))
        self.assertFalse(cache.exists())

    def test_missing_listener_or_usable_live_identity_preserves_mtime_verdict(self):
        self.write_jar("build", "artifact", 200)
        code, result, live = self.run_probe("--check-live-info", pids=())
        self.assertEqual((9, "JVM_DOWN"), (code, result["verdict"]))
        live.assert_not_called()
        for live_id in (None, "artifact"):
            code, result, live = self.run_probe("--check-live-info", live_id=live_id)
            self.assertEqual((0, "FRESH"), (code, result["verdict"]))
            live.assert_called_once_with(25099)

    def test_bad_jar_is_fail_soft(self):
        self.write_file("build/libs/broken.jar", "not a zip", 200)
        code, result, _ = self.run_probe()
        self.assertEqual((0, "FRESH"), (code, result["verdict"]))
        self.assertIsNone(result["artifactIdentity"]["awx.build.id"])

    def test_live_reader_uses_actual_actuator_shape_proxy_free_and_bounded(self):
        with patch("urllib.request.build_opener") as build_opener, \
                patch("urllib.request.getproxies", side_effect=AssertionError("proxy discovery")):
            opener = build_opener.return_value
            opener.open.return_value.__enter__.return_value.read.return_value = b'{"awx":{"buildId":"running"}}'
            self.assertEqual("running", probe.read_live_build_id(25099))
            opener.open.assert_called_once_with("http://127.0.0.1:25099/actuator/info", timeout=3)
            self.assertEqual({}, build_opener.call_args.args[0].proxies)
            opener.open.side_effect = TimeoutError
            self.assertIsNone(probe.read_live_build_id(25099))


if __name__ == "__main__":
    unittest.main()
