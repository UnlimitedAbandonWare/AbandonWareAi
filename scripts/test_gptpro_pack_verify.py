#!/usr/bin/env python3
"""Synthetic offline contracts for the GPT Pro pack verifier."""
from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts import gptpro_pack_verify as verify

SCRIPT = Path(verify.__file__)


def clean_scan(name, text):
    return []


class PackVerifyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="gptpro-verify-test-")
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.zip_path = self.work / "pack.zip"
        self.root = self.work / "repo"
        self.root.mkdir()

    def pack(self, extra=None, *, ready=True, compression=zipfile.ZIP_DEFLATED):
        members = {n: "# Synthetic readiness fixture\n"
                   for names in verify.READINESS.values() for n in names} if ready else {}
        members.update(extra or {})
        with zipfile.ZipFile(self.zip_path, "w", compression) as archive:
            for name, data in members.items():
                info = zipfile.ZipInfo(name)
                info.filename = info.orig_filename = name
                info.compress_type = compression
                archive.writestr(info, data)
        return members

    def check(self, **kwargs):
        kwargs.setdefault("scan_fn", clean_scan)
        return verify.verify_zip_archive(self.zip_path, **kwargs)

    def write_live(self, name, data):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)

    def raw_entry(self, info, data=b"fixture"):
        with zipfile.ZipFile(self.zip_path, "w") as archive:
            archive.writestr(info, data)

    def test_complete_archive_extracts_and_scans_every_utf8_member(self):
        members = self.pack({"docs/한국어.md": "안녕하세요", "empty/": b"",
                             "image.bin": b"\xff\xfe"})
        out = self.work / "extracted"
        result = self.check(extract_dir=out)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["integrity"], "PASS")
        self.assertEqual(result["compatibility"], "PASS")
        self.assertEqual(result["extraction"], "PASS")
        self.assertEqual(result["extractedFiles"], len(members) - 1)
        self.assertEqual(result["scannedMembers"], len(members) - 2)
        self.assertEqual(result["binaryMembers"], 1)
        expected = sum(len(d.encode("utf-8") if isinstance(d, str) else d)
                       for d in members.values())
        self.assertEqual(result["extractedBytes"], expected)
        self.assertEqual((out / "docs/한국어.md").read_text(encoding="utf-8"), "안녕하세요")

    def test_stored_and_deflated_are_supported(self):
        for compression in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            with self.subTest(compression=compression):
                self.pack(compression=compression)
                self.assertTrue(self.check()["ok"])

    def test_unsafe_paths_are_rejected_before_extraction(self):
        for name in ("../escape", "a/../escape", "/absolute", "C:/drive",
                     "a\\b.txt", "//server/share", "a//b", "./file", "a/./b",
                     "CON.txt", "a./file", "name:stream", "bad?.txt"):
            with self.subTest(name=name):
                self.pack({name: "payload"})
                out = self.work / "unused"
                result = self.check(extract_dir=out)
                self.assertFalse(result["ok"])
                self.assertEqual(result["extraction"], "NOT_RUN")
                self.assertFalse(out.exists())
        self.assertFalse((self.work / "escape").exists())

    def test_case_insensitive_duplicates_and_file_directory_alias(self):
        for names in (("Readme.md", "README.md"), ("folder", "FOLDER/"),
                      ("file.txt", "file.txt")):
            with self.subTest(names=names), warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                with zipfile.ZipFile(self.zip_path, "w") as archive:
                    for name in names:
                        archive.writestr(name, b"")
                result = self.check(check_readiness=False)
                self.assertIn("duplicate-member-path", result["errors"])

    def test_parent_file_conflict_is_rejected(self):
        self.pack({"A": "file", "a/child": "child"})
        self.assertIn("file-directory-conflict", self.check()["errors"])

    def test_symlink_members_are_rejected(self):
        info = zipfile.ZipInfo("link")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.raw_entry(info)
        self.assertIn("special-file-member", self.check()["errors"])

    def test_directory_payload_is_rejected(self):
        self.pack({"dir/": "unexpected"})
        self.assertIn("nonempty-directory-member", self.check()["errors"])

    def test_unsupported_compression(self):
        self.pack(compression=zipfile.ZIP_BZIP2)
        self.assertIn("unsupported-compression", self.check()["errors"])

    def test_old_dos_date_is_rejected(self):
        info = zipfile.ZipInfo("file")
        info.date_time = (1979, 12, 31, 0, 0, 0)
        self.assertIn("invalid-dos-date", verify._entry_errors(info, set()))

    def test_non_ascii_requires_utf8_flag(self):
        self.pack({"é.txt": "fixture"})
        raw = bytearray(self.zip_path.read_bytes())
        for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
            position = 0
            while (position := raw.find(signature, position)) >= 0:
                flags = struct.unpack_from("<H", raw, position + offset)[0]
                struct.pack_into("<H", raw, position + offset, flags & ~0x800)
                position += 4
        self.zip_path.write_bytes(raw)
        self.assertIn("missing-utf8-flag", self.check()["errors"])

    def test_nul_truncation_and_encryption_metadata(self):
        info = zipfile.ZipInfo("safe\x00hidden")
        info.flag_bits |= 1
        errors = verify._entry_errors(info, set())
        self.assertIn("unsafe-member-path", errors)
        self.assertIn("encrypted-member", errors)

    def test_crc_corruption_fails_real_testzip(self):
        self.pack({"file.txt": b"UNIQUE_PAYLOAD"}, compression=zipfile.ZIP_STORED)
        self.zip_path.write_bytes(self.zip_path.read_bytes().replace(
            b"UNIQUE_PAYLOAD", b"CORRUPTCONTENT", 1))
        result = self.check()
        self.assertEqual(result["integrity"], "FAIL")
        self.assertEqual(result["extraction"], "NOT_RUN")

    def test_testzip_returning_a_member_is_failure(self):
        self.pack()
        with patch.object(zipfile.ZipFile, "testzip", return_value="private-value"):
            result = self.check()
        self.assertIn("zip-integrity-failed", result["errors"])
        self.assertNotIn("private-value", json.dumps(result))

    def test_missing_and_nonzip_inputs_return_failure(self):
        self.assertFalse(self.check()["ok"])
        self.zip_path.write_text("not a ZIP", encoding="utf-8")
        self.assertFalse(self.check()["ok"])

    def test_extraction_counts_actual_bytes(self):
        self.pack()
        with patch.object(Path, "open", autospec=True) as opened:
            opened.return_value.__enter__.return_value = io.BytesIO(b"")
            result = self.check()
        self.assertIn("extracted-size-mismatch", result["errors"])

    def test_existing_extraction_files_are_preserved(self):
        self.pack({"file.txt": "new"})
        out = self.work / "out"
        out.mkdir()
        (out / "file.txt").write_text("original", encoding="utf-8")
        result = self.check(extract_dir=out)
        self.assertIn("extraction-failed", result["errors"])
        self.assertEqual((out / "file.txt").read_text(encoding="utf-8"), "original")

    def test_linked_extraction_directory_is_rejected(self):
        self.pack()
        with patch.object(verify, "_linked", return_value=True):
            result = self.check(extract_dir=self.work / "out")
        self.assertIn("extraction-failed", result["errors"])

    def test_temporary_extraction_directory_is_cleaned(self):
        self.pack()
        actual = verify._extract
        directories = []
        def record(archive, infos, directory, report):
            directories.append(directory)
            return actual(archive, infos, directory, report)
        with patch.object(verify, "_extract", side_effect=record):
            self.assertTrue(self.check()["ok"])
        self.assertEqual(len(directories), 1)
        self.assertFalse(directories[0].exists())

    def test_default_scanner_detects_secret_and_markdown_assignment_without_leak(self):
        value = "sk-" + "AbCd9" * 8
        assignment = "api_key: " + "Z9b" * 12
        self.pack({"secret.md": value, "assignment.md": assignment})
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            result = verify.verify_zip_archive(self.zip_path)
        self.assertGreaterEqual(result["secretHits"], 2)
        self.assertFalse(result["ok"])
        for private in (value, assignment):
            self.assertNotIn(private, json.dumps(result) + output.getvalue())

    def test_injected_scanner_runs_on_all_utf8_members_and_deduplicates_layers(self):
        members = self.pack({"notes.md": "SYNTHETIC_SUSPECT", "binary": b"\xff"})
        seen = []
        def scanner(name, text):
            seen.append(name)
            return [(1, "synthetic-pattern")] if "SYNTHETIC_SUSPECT" in text else []
        result = self.check(scan_fn=scanner)
        self.assertEqual(result["secretHits"], 1)
        self.assertEqual(len(seen), 2 * (len(members) - 1))

    def test_private_envelopes_detected_even_with_clean_injected_scanner(self):
        envelopes = ('{"role":"user","content":"synthetic"}',
                     '<|im_start|>assistant\nsynthetic',
                     '<|start_header_id|>system<|end_header_id|>',
                     '<private_prompt>synthetic</private_prompt>',
                     '<user_query>synthetic</user_query>',
                     '{"raw_prompt":"synthetic"}', '[INST] synthetic [/INST]',
                     'User: synthetic')
        for envelope in envelopes:
            with self.subTest(envelope=envelope):
                self.pack({"conversation.md": envelope})
                self.assertGreater(self.check()["secretHits"], 0)

    def test_scanner_failure_is_redacted(self):
        self.pack()
        def broken(name, text):
            raise ValueError("sensitive exception content")
        result = self.check(scan_fn=broken)
        self.assertFalse(result["ok"])
        self.assertNotIn("sensitive exception content", json.dumps(result))

    def test_worktree_parity_uses_bytes_and_reports_changed_missing_files(self):
        self.pack({"main/java/App.java": "class App {}\n",
                   "scripts/tool.py": "print(1)\n"}, ready=False)
        self.write_live("main/java/App.java", "class App {}\n")
        self.write_live("scripts/tool.py", "print(1)\n")
        self.assertTrue(self.check(root=self.root, check_readiness=False)["ok"])
        self.write_live("scripts/tool.py", "print(2)\n")
        changed = self.check(root=self.root, check_readiness=False)
        self.assertEqual(changed["parityMismatches"], 1)
        (self.root / "scripts/tool.py").unlink()
        missing = self.check(root=self.root, check_readiness=False)
        self.assertEqual(missing["missingFiles"], 1)

    def test_generated_sections_are_skipped_but_live_docs_are_compared(self):
        members = self.pack()
        for name in ("UAW.txt", "docs/PRIMARY_SURFACE.md"):
            self.write_live(name, members[name])
        result = self.check(root=self.root)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["parityChecked"], 2)
        self.assertEqual(result["generatedMembers"], len(members) - 2)

    def test_brief_skeleton_and_focus_full_source_are_counted_separately(self):
        self.pack({"_MANIFEST.md": "- profile: brief\n",
                   "main/java/App.java": "// [skeleton] 본문 제거됨 — 선언부만.\nclass App {}",
                   "main/java/Focus.java": "class Focus {}"}, ready=False)
        self.write_live("main/java/Focus.java", "class Focus {}")
        result = self.check(root=self.root, check_readiness=False)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["skeletonized"], 1)
        self.assertEqual(result["parityChecked"], 1)

    def test_skeleton_marker_does_not_bypass_nonbrief_parity(self):
        self.pack({"_MANIFEST.md": "- profile: core\n",
                   "App.java": "// [skeleton] 본문 제거됨\nclass App {}"}, ready=False)
        self.write_live("App.java", "class App {}")
        result = self.check(root=self.root, check_readiness=False)
        self.assertEqual(result["parityMismatches"], 1)
        self.assertEqual(result["skeletonized"], 0)

    def test_disabled_parity_does_not_read_root(self):
        self.pack({"main/java/Missing.java": "class Missing {}"})
        result = self.check(root=self.work / "missing", check_git_parity=False)
        self.assertTrue(result["ok"])
        self.assertEqual(result["gitParity"], "SKIP")

    def test_parity_rejects_linked_and_protected_local_targets(self):
        self.pack({".env": "placeholder"}, ready=False)
        original = Path.open
        def guarded_open(path, *args, **kwargs):
            if path.is_relative_to(self.root):
                raise AssertionError("must not read")
            return original(path, *args, **kwargs)
        with patch.object(Path, "open", guarded_open):
            result = self.check(root=self.root, check_readiness=False)
        self.assertIn("parity-read-failed", result["errors"])
        self.pack({"source.py": "pass"}, ready=False)
        with patch.object(verify, "_linked", return_value=True):
            result = self.check(root=self.root, check_readiness=False)
        self.assertIn("parity-read-failed", result["errors"])

    def test_each_readiness_file_is_required_and_directories_do_not_count(self):
        for gate, required in verify.READINESS.items():
            for absent in required:
                with self.subTest(absent=absent):
                    members = self.pack()
                    del members[absent]
                    members[absent + "/"] = b""
                    self.pack(members, ready=False)
                    result = self.check()
                    self.assertEqual(result["readiness"][gate], "FAIL")
                    self.assertFalse(result["ok"])
        self.pack(ready=False)
        self.assertTrue(self.check(check_readiness=False)["ok"])

    def test_cli_json_and_text_exit_statuses_and_no_bytecode(self):
        self.pack()
        for flags in (["--json"], []):
            proc = subprocess.run([sys.executable, "-B", str(SCRIPT), str(self.zip_path),
                                   *flags], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            if flags:
                self.assertTrue(json.loads(proc.stdout)["ok"])
            else:
                self.assertIn("PASS:", proc.stdout)
        self.pack(ready=False)
        proc = subprocess.run([sys.executable, "-B", str(SCRIPT), str(self.zip_path),
                               "--root", str(self.root), "--json"],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(json.loads(proc.stdout)["ok"])
        self.assertFalse(list(self.work.rglob("*.pyc")))

    def test_file_and_function_length_limits(self):
        for path in (SCRIPT, Path(__file__)):
            source = path.read_text(encoding="utf-8")
            if path == SCRIPT:
                self.assertLessEqual(len(source.splitlines()), 360)
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.assertLessEqual(node.end_lineno - node.lineno + 1, 60, node.name)


if __name__ == "__main__":
    unittest.main()
