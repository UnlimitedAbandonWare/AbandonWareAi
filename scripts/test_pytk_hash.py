"""Verify hashing and manifests using temporary files and standard digests."""

import hashlib
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("pytk_hash.py")


class HashTests(unittest.TestCase):
    """Check digest correctness and failure semantics across manifest formats."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.payload = self.root / "payload space.bin"
        self.data = b"abc\x00" * (1024 * 1024 + 7)
        self.payload.write_bytes(self.data)

    def cli(self, *args, expected=0):
        """Run the CLI with captured output and check its exit status."""
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), *map(str, args)],
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        return result

    def manifest(self, name="manifest.json", **kwargs):
        """Save an actual sum result as a roundtrip manifest."""
        args = ["sum", self.payload, "--json"]
        if "algo" in kwargs:
            args += ["--algo", kwargs["algo"]]
        result = json.loads(self.cli(*args).stdout)
        path = self.root / name
        path.write_text(json.dumps(result), encoding="utf-8")
        return path

    def test_help(self):
        self.assertIn("verify", self.cli("--help").stdout)

    def test_all_algorithms_chunked_and_parallel(self):
        other = self.root / "empty"
        other.write_bytes(b"")
        for algo in ("sha256", "blake2b", "md5"):
            result = json.loads(self.cli("--json", "sum", self.payload, other,
                                         "--algo", algo, "--workers", 2).stdout)
            digests = {Path(row["path"]).name: row["hash"] for row in result["files"]}
            self.assertEqual(digests[self.payload.name], hashlib.new(algo, self.data).hexdigest())
            self.assertEqual(digests["empty"], hashlib.new(algo, b"").hexdigest())

    def test_json_roundtrip_and_mismatch(self):
        for algo in ("sha256", "blake2b", "md5"):
            manifest = self.manifest(algo=algo)
            result = json.loads(self.cli("verify", manifest, "--json").stdout)
            self.assertTrue(result["ok"])
        self.payload.write_bytes(b"changed")
        result = json.loads(self.cli("verify", manifest, "--json", expected=1).stdout)
        self.assertEqual(result["files"][0]["status"], "MISMATCH")

    def test_sha256sum_relative_space_and_missing(self):
        digest = hashlib.sha256(self.data).hexdigest()
        manifest = self.root / "sha256sum.txt"
        manifest.write_text(f"{digest} *{self.payload.name}\n", encoding="utf-8")
        self.cli("verify", manifest)
        self.payload.unlink()
        result = json.loads(self.cli("verify", manifest, "--json", expected=1).stdout)
        self.assertEqual(result["files"][0]["status"], "MISSING")

    def test_text_sum_is_verifiable(self):
        manifest = self.root / "sums.txt"
        manifest.write_text(self.cli("sum", self.payload).stdout, encoding="utf-8")
        self.cli("verify", manifest)

    def test_sha256sum_escaped_filename(self):
        import pytk_hash

        digest = hashlib.sha256(b"x").hexdigest()
        standard_line = "\\" + digest + "  line\\nbreak\n"
        self.assertEqual(pytk_hash._text_manifest(standard_line)["files"][0]["path"], "line\nbreak")
        self.assertEqual(pytk_hash._checksum_line({"path": "line\nbreak", "hash": digest}),
                         standard_line.rstrip("\n"))

    def test_diff_added_removed_changed_and_equal(self):
        first = self.manifest("first.json")
        self.payload.write_bytes(b"changed")
        second = self.manifest("second.json")
        result = json.loads(self.cli("diff", first, second, "--json", expected=1).stdout)
        self.assertEqual(result["changed"], [str(self.payload)])
        self.cli("diff", first, first)
        second.write_text(json.dumps({"algo":"sha256", "files":[
            {"path":"new", "hash":"0" * 64}]}), encoding="utf-8")
        result = json.loads(self.cli("diff", first, second, "--json", expected=1).stdout)
        self.assertEqual(result["added"], ["new"])
        self.assertEqual(result["removed"], [str(self.payload)])

    def test_diff_algorithm_changes_are_changes(self):
        first = self.manifest("sha.json")
        second = self.manifest("md5.json", algo="md5")
        self.assertTrue(json.loads(self.cli("diff", first, second, "--json", expected=1).stdout)["changed"])

    def test_invalid_and_empty_manifests(self):
        for content in ('{}', '[]', '{"algo":"nope","files":[]}',
                        '{"algo":"sha256","files":[]}', 'invalid sum',
                        '{"files":[{"path":"x","hash":"bad"}]}'):
            manifest = self.root / "bad.json"
            manifest.write_text(content, encoding="utf-8")
            self.assertFalse(json.loads(self.cli("verify", manifest, "--json", expected=2).stdout)["ok"])

    def test_duplicates_rejected(self):
        manifest = self.manifest()
        obj = json.loads(manifest.read_text(encoding="utf-8"))
        obj["files"] *= 2
        manifest.write_text(json.dumps(obj), encoding="utf-8")
        self.cli("verify", manifest, expected=2)

    def test_missing_sum_and_invalid_workers(self):
        self.cli("sum", self.root / "absent", "--json", expected=2)
        self.cli("sum", self.payload, "--workers", 0, expected=2)
        self.cli("sum", self.root, expected=2)

    def test_hashverify_blake2b128_sqlite_readonly(self):
        manifest = self.root / "base.hvs"
        with closing(sqlite3.connect(manifest)) as db, db:
            db.execute("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)")
            db.execute("CREATE TABLE files(key TEXT PRIMARY KEY,path TEXT,size INTEGER,mtime_ns INTEGER,hash TEXT)")
            db.executemany("INSERT INTO meta VALUES(?,?)", [
                ("schema", "hashverify.v1"), ("algo", "blake2b128"),
                ("cfg", json.dumps({"root": str(self.root)}))])
            db.execute("INSERT INTO files VALUES(?,?,?,?,?)", (
                "payload", self.payload.name, len(self.data), 0,
                hashlib.blake2b(self.data, digest_size=16).hexdigest()))
        before = hashlib.sha256(manifest.read_bytes()).hexdigest()
        self.cli("verify", manifest)
        import pytk_hash

        pytk_hash._load_manifest(manifest)
        renamed = manifest.with_suffix(".moved.hvs")
        manifest.rename(renamed)
        renamed.rename(manifest)
        self.assertEqual(before, hashlib.sha256(manifest.read_bytes()).hexdigest())
        with closing(sqlite3.connect(manifest)) as db, db:
            db.execute("UPDATE meta SET v='xxh3_128' WHERE k='algo'")
        result = self.cli("verify", manifest, "--json", expected=2)
        self.assertIn("unsupported", json.loads(result.stdout)["error"].lower())


if __name__ == "__main__":
    unittest.main()
