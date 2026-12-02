"""F1 regression and file-identity boundaries, using disposable synthetic files only."""
from copy import deepcopy
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_run_verified_receipts import ReceiptFixture

spec = importlib.util.spec_from_file_location("file_identity_candidate", Path(__file__).with_name("run_verified_command.py"))
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class PreparationFileIdentityTest(ReceiptFixture):
    def test_hardlinked_backup_is_rejected_without_modifying_synthetic_files(self):
        backup = self.root / "backup.py"
        backup.unlink()
        os.link(self.root / "source.py", backup)
        self.assertTrue(os.path.samefile(self.root / "source.py", backup))
        original = (self.root / "source.py").read_bytes()
        result = self.prepare(2)
        self.assertIn("preparation-file-identity-overlap", result["diagnostics"])
        self.assertEqual(result["fileIdentityStatus"], "OVERLAP")
        self.assertEqual(result["sourceWrites"], 0)
        self.assertEqual((self.root / "source.py").read_bytes(), original)
        self.assertEqual(backup.read_bytes(), original)

    def test_candidate_hardlinked_to_original_cannot_pass_even_when_all_hashes_match(self):
        candidate = self.root / "candidate.py"
        candidate.unlink()
        os.link(self.root / "source.py", candidate)
        self.manifest["files"][0]["candidateSha256"] = self.sha("candidate.py")
        self.manifest["files"][0]["expectedPostimageSha256"] = self.sha("candidate.py")
        self.write("preparation.json", self.manifest)
        self.assertTrue(os.path.samefile(self.root / "source.py", candidate))
        self.assertIn("preparation-file-identity-overlap", self.prepare(2)["diagnostics"])

    def test_file_identity_overlap_across_manifest_rows_is_rejected(self):
        (self.root / "source2.py").write_bytes((self.root / "source.py").read_bytes())
        (self.root / "candidate2.py").write_bytes((self.root / "candidate.py").read_bytes())
        os.link(self.root / "backup.py", self.root / "backup2.py")
        row = deepcopy(self.manifest["files"][0])
        row.update(path="source2.py", backupPath="backup2.py", candidatePath="candidate2.py")
        self.manifest["files"].append(row)
        self.context["files"]["sources"].append("candidate2.py")
        self.context["files"]["backups"].append("backup2.py")
        self.write("context.json", self.context)
        post = deepcopy(self.context)
        post["stage"] = "installed-source"
        post["files"]["sources"] = ["source.py", "source2.py"]
        self.write("installed-context.json", post)
        self.write("preparation.json", self.manifest)
        self.assertIn("preparation-file-identity-overlap", self.prepare(2)["diagnostics"])

    def test_normal_separate_backup_with_identical_bytes_remains_prepared(self):
        self.assertEqual(self.sha("source.py"), self.sha("backup.py"))
        self.assertFalse(os.path.samefile(self.root / "source.py", self.root / "backup.py"))
        result = self.prepare()
        self.assertEqual(result["fileIdentityStatus"], "DISTINCT")
        self.assertTrue(result["requiresCurrentOwnerAndPreimageCheck"])
        self.assertTrue(result["requiresExistingIndependentReview"])

    def test_three_separate_same_content_files_are_not_mistaken_for_hardlinks(self):
        (self.root / "candidate.py").write_bytes((self.root / "source.py").read_bytes())
        self.manifest["files"][0]["candidateSha256"] = self.sha("candidate.py")
        self.manifest["files"][0]["expectedPostimageSha256"] = self.sha("candidate.py")
        self.write("preparation.json", self.manifest)
        self.assertEqual(self.prepare()["fileIdentityStatus"], "DISTINCT")

    def test_unlisted_source_link_does_not_make_a_separate_backup_the_same_file(self):
        os.link(self.root / "source.py", self.root / "unlisted-alias.py")
        self.assertFalse(os.path.samefile(self.root / "source.py", self.root / "backup.py"))
        self.assertEqual(self.prepare()["status"], "PREPARED")

    def test_unavailable_file_identity_stays_unknown_and_never_prepared(self):
        # Stub only the new filesystem-observation boundary; existing path protection stays real.
        with patch.object(runner, "preparation_file_identity", create=True,
                          side_effect=ValueError("preparation-file-identity-unknown")):
            result = runner.preparation_report(self.root, "preparation.json")
        self.assertFalse(result["readyForExistingApplyProcedure"])
        self.assertEqual(result["fileIdentityStatus"], "UNKNOWN")
        self.assertIn("preparation-file-identity-unknown", result["diagnostics"])

    def test_missing_zero_negative_or_noninteger_identity_is_unknown(self):
        observe = getattr(runner, "preparation_file_identity", lambda path: None)
        for metadata in ({}, {"st_dev": 1, "st_ino": 0}, {"st_dev": -1, "st_ino": 123},
                         {"st_dev": 1, "st_ino": None}, {"st_dev": True, "st_ino": 123}):
            with self.subTest(metadata=metadata):
                fake = SimpleNamespace(stat=lambda: SimpleNamespace(**metadata))
                with self.assertRaisesRegex(ValueError, "preparation-file-identity-unknown"):
                    observe(fake)
        fake = SimpleNamespace(stat=lambda: (_ for _ in ()).throw(OSError("synthetic metadata query failure")))
        with self.assertRaisesRegex(ValueError, "preparation-file-identity-unknown"):
            observe(fake)


if __name__ == "__main__":
    unittest.main(verbosity=2)
