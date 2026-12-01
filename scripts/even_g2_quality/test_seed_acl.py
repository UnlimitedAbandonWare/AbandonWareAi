"""Verify real Windows seed ACLs and restoration by the unchanged Java store.

Usage: python -B -m unittest scripts.even_g2_quality.test_seed_acl -v
Set EVEN3_TEST_CLASSPATH_FILE for Java integration; no provider requests are sent.
"""

import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import unittest

from scripts.even_g2_quality import run_harness as harness


def powershell(script: str, path: Path) -> dict:
    """Observe ACL metadata only; synthetic credential contents never enter a command."""
    environment = dict(os.environ, EVEN3_ACL_TEST_PATH=str(path))
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env=environment, capture_output=True, text=True, timeout=20,
    )
    if result.returncode:
        raise AssertionError("ACL test operation failed")
    return json.loads(result.stdout)


ACL_METADATA = r"""
$ErrorActionPreference='Stop'
$acl=Get-Acl -LiteralPath $env:EVEN3_ACL_TEST_PATH
$owner=$acl.GetOwner([Security.Principal.SecurityIdentifier]).Value
$rules=@($acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]) | ForEach-Object {
    @{sid=$_.IdentityReference.Value;allow=($_.AccessControlType -eq 'Allow');inherited=$_.IsInherited}
})
@{owner=$owner;protected=$acl.AreAccessRulesProtected;rules=$rules}|ConvertTo-Json -Depth 4 -Compress
"""

ADD_FOREIGN_ALLOW = r"""
$ErrorActionPreference='Stop'
& icacls $env:EVEN3_ACL_TEST_PATH /grant '*S-1-1-0:R' | Out-Null
if($LASTEXITCODE -ne 0){throw 'foreign-acl-test-setup-failed'}
@{added=$true}|ConvertTo-Json -Compress
"""


@unittest.skipUnless(os.name == "nt", "Windows DACL semantics required")
class SeedAclTests(unittest.TestCase):
    """Exercise the filesystem, including explicit foreign grants left by icacls."""

    def test_protection_replaces_inherited_and_explicit_foreign_rules(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.json"
            path.write_text("[]", encoding="utf-8")
            powershell(ADD_FOREIGN_ALLOW, path)
            harness.protect_owner_private(path)
            metadata = powershell(ACL_METADATA, path)
            self.assertTrue(metadata["protected"])
            self.assertEqual(len(metadata["rules"]), 1, "only the actual owner may remain")
            self.assertEqual(metadata["rules"][0],
                             {"sid": metadata["owner"], "allow": True, "inherited": False})

    def test_seed_is_readable_and_private_to_its_actual_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.json"
            harness.seed_token(path, "awxe_" + secrets.token_urlsafe(32))
            metadata = powershell(ACL_METADATA, path)
            self.assertEqual(len(json.loads(path.read_text(encoding="utf-8"))), 1)
            self.assertEqual(len(metadata["rules"]), 1)
            self.assertEqual(metadata["rules"][0]["sid"], metadata["owner"])


@unittest.skipUnless(os.environ.get("EVEN3_TEST_CLASSPATH_FILE"),
                     "set EVEN3_TEST_CLASSPATH_FILE for actual Java restore")
class JavaSeedRestoreTests(unittest.TestCase):
    """Compile the real store source in isolation; use no modified security checks."""

    @classmethod
    def setUpClass(cls):
        cls.scratch = tempfile.TemporaryDirectory(prefix="even3-java-restore-")
        cls.addClassCleanup(cls.scratch.cleanup)
        cls.base = Path(cls.scratch.name)
        classpath = Path(os.environ["EVEN3_TEST_CLASSPATH_FILE"]).read_text(encoding="utf-8")
        java_home = Path(os.environ.get("EVEN3_TEST_JAVA_HOME", r"C:\jdk\jdk-17.0.13"))
        cls.java = java_home / "bin/java.exe"
        cls.classpath = str(cls.base) + os.pathsep + classpath
        sources = [harness.ROOT / "main/java/com/example/lms/api/even/G2OwnerTokenHashStore.java",
                   Path(__file__).with_name("tests") / "G2SeedRestoreProbe.java"]
        arguments = ["-encoding", "UTF-8", "-cp", classpath, "-d", str(cls.base),
                     *(str(source) for source in sources)]
        argument_file = cls.base / "javac.args"
        argument_file.write_text("\n".join(json.dumps(arg.replace("\\", "/"))
                                           for arg in arguments), encoding="utf-8")
        result = subprocess.run([str(java_home / "bin/javac.exe"), "@" + str(argument_file)],
                                capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise AssertionError("real Java store compilation failed")

    def probe(self, path: Path, mode: str) -> dict:
        """Run restore in a separate JVM and return its fixed, redacted receipt."""
        result = subprocess.run([str(self.java), "-cp", self.classpath,
                                 "com.example.lms.api.even.G2SeedRestoreProbe", str(path), mode],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, "Java restore probe failed")
        return json.loads(result.stdout.strip().splitlines()[-1])

    def test_harness_snapshot_restores_in_fresh_jvm(self):
        path = self.base / "restore/credentials.json"
        harness.seed_token(path, "awxe_" + secrets.token_urlsafe(32))
        self.assertEqual(self.probe(path, "restore"), {"restored": True, "entryMatches": True})

    @unittest.skipUnless(os.name == "nt", "Windows DACL semantics required")
    def test_java_still_rejects_foreign_allow(self):
        path = self.base / "foreign/credentials.json"
        harness.seed_token(path, "awxe_" + secrets.token_urlsafe(32))
        powershell(ADD_FOREIGN_ALLOW, path)
        self.assertEqual(self.probe(path, "reject"), {"foreignRejected": True})


if __name__ == "__main__":
    unittest.main()
