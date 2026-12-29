"""Synthetic-fixture regression tests for scripts/runtime_source_receipt.py.

All filesystem state is a temp dir; process and HTTP seams are injected fakes.
No live port, no real process table, no network.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location(
    "rsr", Path(__file__).with_name("runtime_source_receipt.py"))
rsr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rsr)

PROC_MS = 1_700_000_000_000          # fixed fake process creation (epoch ms)
BUILT_S = PROC_MS / 1000 - 500       # built before process start
SRC_S = PROC_MS / 1000 - 1000        # source older than built


def _walk_keys(node):
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _walk_keys(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_keys(item)


class RuntimeSourceReceiptTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.src_rel = "main/resources/static/assets/app.js"
        self.src = self.root / self.src_rel
        self.built = self.root / "build/resources/main/static/assets/app.js"
        self.src.parent.mkdir(parents=True)
        self.built.parent.mkdir(parents=True)
        self.src.write_bytes(b"v1-body")
        self.built.write_bytes(b"v1-body")
        os.utime(self.src, (SRC_S, SRC_S))
        os.utime(self.built, (BUILT_S, BUILT_S))

    def listener(self, command_line=None, ancestors=()):
        if command_line is None:
            command_line = ('java -cp "%s\\build\\classes\\java\\main;'
                            '%s\\build\\resources\\main" com.example.lms.LmsApplication'
                            % (self.root, self.root))
        return {"pid": 4242, "name": "java.exe", "createdAtEpochMs": PROC_MS,
                "commandLine": command_line, "ancestors": list(ancestors)}

    def build(self, **kwargs):
        body = kwargs.pop("body", b"v1-body")
        sources = kwargs.pop("sources", [self.src_rel])
        kwargs.setdefault("http_get", lambda url, timeout=10: (200, body))
        kwargs.setdefault("listener_probe", lambda port: self.listener())
        return rsr.build_receipt(self.root, sources, 18180, **kwargs)

    def test_a_all_consistent_match(self):
        receipt = self.build()
        row = receipt["files"][0]
        self.assertEqual(row["verdict"], "MATCH")
        for stage in ("source", "built", "running", "served"):
            self.assertEqual(row["stages"][stage]["status"], "measured", stage)
        self.assertEqual(row["stages"]["served"]["httpStatus"], 200)
        self.assertEqual(receipt["summary"]["MATCH"], 1)

    def test_b_source_changed_build_stale(self):
        self.src.write_bytes(b"v2-body")
        receipt = self.build(body=b"v1-body")   # server still serves old build
        row = receipt["files"][0]
        self.assertEqual(row["verdict"], "STALE_BUILD")
        self.assertNotEqual(row["stages"]["source"]["sha256"],
                            row["stages"]["built"]["sha256"])

    def test_c_built_newer_than_process_stale_runtime(self):
        newer = PROC_MS / 1000 + 500
        os.utime(self.built, (newer, newer))
        receipt = self.build()
        row = receipt["files"][0]
        self.assertEqual(row["verdict"], "STALE_RUNTIME")
        self.assertTrue(row["stages"]["running"]["builtAfterProcessCreation"])

    def test_d_served_mismatch(self):
        receipt = self.build(body=b"DIFFERENT")
        row = receipt["files"][0]
        self.assertEqual(row["verdict"], "SERVED_MISMATCH")
        self.assertEqual(row["stages"]["served"]["status"], "measured")
        self.assertNotEqual(row["stages"]["served"]["sha256"],
                            row["stages"]["built"]["sha256"])

    def test_e_classpath_origin_unknown_running_unknown(self):
        receipt = self.build(listener_probe=lambda port: self.listener(
            command_line="java -Dfoo=1 com.example.lms.LmsApplication"))
        row = receipt["files"][0]
        self.assertEqual(row["verdict"], "UNKNOWN")
        self.assertEqual(row["stages"]["running"]["status"], "unknown")
        self.assertIn("classpath", row["stages"]["running"]["reason"])

    def test_g_static_classpath_copy_differs(self):
        cp = self.root / "fakecp/resources/main/static/assets"
        cp.mkdir(parents=True)
        (cp / "app.js").write_bytes(b"v1-EDITED-on-classpath")
        cmd = ('java -cp "%s\\fakecp\\resources\\main;%s\\build\\classes\\java\\main" '
               'com.example.lms.LmsApplication' % (self.root, self.root))
        receipt = self.build(listener_probe=lambda port: self.listener(command_line=cmd))
        row = receipt["files"][0]
        self.assertEqual(row["stages"]["served"]["status"], "measured")
        self.assertEqual(row["stages"]["served"]["sha256"],
                         row["stages"]["built"]["sha256"])
        self.assertEqual(row["stages"]["served"]["classpathCopy"]["equal"], False)
        self.assertEqual(row["verdict"], "CLASSPATH_MISMATCH")

    def test_h_java_classpath_class_differs(self):
        java_rel = "main/java/com/example/Foo.java"
        src = self.root / java_rel
        cls = self.root / "build/classes/java/main/com/example/Foo.class"
        src.parent.mkdir(parents=True)
        cls.parent.mkdir(parents=True)
        src.write_bytes(b"class Foo {}")
        cls.write_bytes(b"class-bytes-v1")
        os.utime(src, (SRC_S, SRC_S))
        os.utime(cls, (BUILT_S, BUILT_S))
        cp = self.root / "fakecls/classes/java/main/com/example"
        cp.mkdir(parents=True)
        (cp / "Foo.class").write_bytes(b"class-bytes-DIFFERENT-loaded")
        cmd = ('java -cp "%s\\fakecls\\classes\\java\\main;%s\\build\\resources\\main" '
               'com.example.lms.LmsApplication' % (self.root, self.root))
        receipt = self.build(sources=[java_rel],
                             listener_probe=lambda port: self.listener(command_line=cmd))
        row = receipt["files"][0]
        self.assertEqual(row["stages"]["running"]["status"], "measured")
        self.assertEqual(row["stages"]["running"]["classpathClass"]["equal"], False)
        self.assertEqual(row["verdict"], "CLASSPATH_MISMATCH")

    def test_executable_jar_requires_matching_outer_and_nested_classes(self):
        from zipfile import ZipFile
        java_rel = "main/java/com/example/Foo.java"
        src = self.root / java_rel
        src.parent.mkdir(parents=True)
        src.write_bytes(b"class Foo { class Inner {} }")
        os.utime(src, (SRC_S, SRC_S))
        base = self.root / "build/classes/java/main/com/example"
        base.mkdir(parents=True)
        for name, data in (("Foo", b"outer"), ("Foo$Inner", b"inner")):
            cls = base / (name + ".class")
            cls.write_bytes(data)
            os.utime(cls, (BUILT_S, BUILT_S))
        jar = self.root / "app.jar"
        for outer, inner, expected in ((b"outer", b"inner", "MATCH"),
                                       (b"outer", b"old", "CLASSPATH_MISMATCH"),
                                       (b"outer", None, "CLASSPATH_MISMATCH"),
                                       (b"old", b"inner", "CLASSPATH_MISMATCH"),
                                       (None, None, "UNKNOWN")):
            with self.subTest(outer=outer, inner=inner):
                prefix = "BOOT-INF/classes/com/example/Foo"
                with ZipFile(jar, "w") as z:
                    if outer:
                        z.writestr(prefix + ".class", outer)
                    if inner:
                        z.writestr(prefix + "$Inner.class", inner)
                    z.writestr(prefix + "Other.class", b"ignore")
                row = self.build(sources=[java_rel], listener_probe=lambda port:
                                 self.listener('java -jar "%s"' % jar))["files"][0]
                self.assertEqual(row["verdict"], expected)
                if expected == "MATCH":
                    proof = row["stages"]["built"]["runtimeJarEntry"]
                    self.assertEqual(proof["entry"], prefix + ".class")
                    self.assertEqual(proof["nested"]["Foo$Inner.class"],
                                     hashlib.sha256(b"inner").hexdigest())

    def test_i_classpath_absent_is_unknown(self):
        cmd = ('java -cp "%s\\fakecp\\resources\\main;%s\\build\\classes\\java\\main" '
               'com.example.lms.LmsApplication' % (self.root, self.root))
        receipt = self.build(listener_probe=lambda port: self.listener(command_line=cmd))
        row = receipt["files"][0]
        self.assertEqual(row["stages"]["served"]["classpathCopy"]["status"],
                         "absent-on-classpath")
        self.assertEqual(row["verdict"], "UNKNOWN")

    def test_j_multiple_listeners_are_ambiguous(self):
        second = dict(self.listener())
        second["pid"] = 4343
        receipt = self.build(listener_probe=lambda port: [self.listener(), second])
        row = receipt["files"][0]
        self.assertEqual(receipt["listener"]["listenerCount"], 2)
        self.assertIn(4343, receipt["listener"]["otherPids"])
        self.assertEqual(row["stages"]["running"]["status"], "unknown")
        self.assertEqual(row["stages"]["running"]["reason"], "multiple_listeners")
        self.assertEqual(row["verdict"], "UNKNOWN")

    def test_path_shaped_secret_is_dropped_before_property_split(self):
        tokens = rsr.extract_path_tokens(
            'java -Dapi.key=private/discard.jar --token other/hidden.jar '
            '@.env @conf/auth.json https://invalid.example/path -cp build/classes/java/main')
        self.assertEqual(tokens, ['build/classes/java/main'])

    def test_f_receipt_never_stores_raw_commandline(self):
        secret = "SECRETNINE99"
        receipt = self.build(listener_probe=lambda port: self.listener(
            command_line=('java -Dapi.key=%s -cp "%s\\build\\classes\\java\\main" '
                          'com.example.lms.LmsApplication' % (secret, self.root))))
        text = json.dumps(receipt)
        self.assertNotIn(secret, text)
        self.assertNotIn("api.key", text)
        for key in _walk_keys(receipt):
            self.assertNotIn(key.lower(), ("commandline", "command_line", "environment", "env"))
        self.assertEqual(receipt["files"][0]["verdict"], "MATCH")


if __name__ == "__main__":
    unittest.main()
