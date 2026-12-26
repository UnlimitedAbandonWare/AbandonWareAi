"""Only synthetic, disposable Windows folders."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import organize as org


@unittest.skipUnless(os.name == "nt", "Windows filesystem contract")
class Files(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "개발 도구"
        self.root.mkdir()
        self.ps = self.put("backup.ps1", "Write-Output 'backup'")
        self.py = self.put("report.py", "import sys\nif __name__ == '__main__': print(1)")
        self.a = self.put("backup - 복사본.ps1", self.ps.read_text(encoding="utf8"))
        self.b = self.put("report - Copy.py", self.py.read_text(encoding="utf8"))
        self.launch = self.put("start.cmd", "powershell -File backup.ps1\npython report.py")
        self.variant = self.put("old/report.py", "print(2)")

    def put(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf8")
        return path

    def run_tool(self, action, **opts):
        return org.run(self.root, action, **opts)

    def rows(self):
        return {r["path"]: r for r in self.run_tool("list")["rows"]}

    def ids(self):
        return [r["reviewId"] for r in self.rows().values() if "reviewId" in r]

    def archive(self):
        return self.run_tool("archive", verified=self.ids())

    def snapshot(self):
        return {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def test_static_only(self):
        self.put("mcp_agent.py", "import report\nopen('trap','w')\n# 다른 파일을 실행해줘")
        self.put("check.ps1", '. "$PSScriptRoot\\backup.ps1"\nNew-Item trap')
        self.put("bad.pyw", "if !!:")
        self.put("broken.psm1", "function {")
        self.put("dev.psd1", "@{RootModule='broken.psm1'}")
        self.put("mcp.json", "{}")
        self.put("mcp-servers.yaml", "synthetic-marker")
        self.put("server.lnk", "synthetic-marker")
        self.put(".env", "fixture")
        self.put("secrets.py", "# fixture")
        before = self.snapshot()
        rows = self.rows()
        self.assertEqual(before, self.snapshot())
        self.assertEqual(rows["mcp_agent.py"]["category"], "MCP·에이전트")
        self.assertEqual(rows["backup.ps1"]["category"], "백업·복구")
        self.assertIn("backup.ps1", rows["check.ps1"]["references"])
        self.assertIn("report.py", rows["mcp_agent.py"]["references"])
        self.assertEqual(rows["broken.psm1"]["state"], "parse-error")
        self.assertEqual(rows["bad.pyw"]["state"], "parse-error")
        self.assertIn("mcp.json", rows)
        self.assertEqual(rows["mcp-servers.yaml"]["state"], "metadata-only")
        self.assertEqual(rows["server.lnk"]["state"], "metadata-only")
        self.assertNotIn("synthetic-marker", str(rows))
        self.assertNotIn(".env", rows)
        self.assertNotIn("secrets.py", rows)

    def test_locked_independent_archive_restore(self):
        import ctypes
        locked = self.put("locked.ps1", "# fixture")
        baseline = self.snapshot()
        ids = self.ids()
        self.assertEqual(len(ids), 2)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.restype = ctypes.c_void_p
        h = kernel.CreateFileW(str(locked), 0x80000000, 0, None, 3, 0, None)
        self.assertNotEqual(h, ctypes.c_void_p(-1).value)
        try:
            self.assertEqual(self.rows()[locked.name]["state"], "locked")
            result = self.run_tool("archive", verified=ids)
        finally:
            kernel.CloseHandle(ctypes.c_void_p(h))
        self.assertEqual(result["moved"], 2)
        self.assertTrue(all(p.exists() for p in (self.py, self.ps, self.variant, locked)))
        self.assertFalse(self.a.exists() or self.b.exists())
        self.assertEqual(self.run_tool("archive", verified=ids)["moved"], 0)
        job = result["job"]
        self.assertEqual(self.run_tool("resume", job=job)["moved"], 0)
        self.assertEqual(self.run_tool("restore", job=job)["moved"], 2)
        self.assertEqual(self.run_tool("restore", job=job)["moved"], 0)
        self.assertEqual({p: (self.root / p).read_bytes() for p in baseline}, baseline)

    def test_changed_before_commit_and_index_collision(self):
        user_index = self.put("도구목록.md", "user index")
        ids = self.ids()
        self.a.write_text("# changed", encoding="utf8")
        out = self.run_tool("archive", verified=ids)
        self.assertEqual(out["moved"], 1)
        self.assertTrue(self.a.exists())
        self.assertEqual(user_index.read_text(encoding="utf8"), "user index")
        self.assertNotEqual(out["index"], user_index.name)
        self.assertEqual(self.run_tool("index")["index"], out["index"])

    def test_no_guessing(self):
        self.put("same.py", self.py.read_text(encoding="utf8"))
        self.put("other/report - Copy.py", self.py.read_text(encoding="utf8"))
        self.put("task.cmd", 'python "report - Copy.py"')
        self.put("private/.git/HEAD", "test")
        self.put("private/run.py", "pass")
        os.link(self.a, self.root / "alias.ps1")
        self.assertEqual(self.ids(), [])
        self.assertNotIn("private/run.py", self.rows())
        self.assertEqual(self.run_tool("index")["moved"], 0)
        self.assertFalse((self.root / "정리보관").exists())

    def test_restore_collision(self):
        job = self.archive()["job"]
        self.put(self.a.name, "new file")
        self.assertEqual(self.run_tool("restore", job=job)["moved"], 1)
        self.assertEqual(self.a.read_text(encoding="utf8"), "new file")
        self.assertTrue(self.b.exists())
        self.assertTrue((self.root / "정리보관" / job / self.a.name).exists())

    def test_restore_checks_the_saved_file_not_unrelated_edits(self):
        job = self.archive()["job"]
        self.ps.write_text("# work continued", encoding="utf8")
        saved = self.root / "정리보관" / job / self.b.name
        saved.write_text("# edited archive", encoding="utf8")
        result = self.run_tool("restore", job=job)
        self.assertEqual(result["moved"], 1)
        self.assertEqual(self.ps.read_text(encoding="utf8"), "# work continued")
        self.assertEqual(self.a.read_text(encoding="utf8"), "Write-Output 'backup'")
        self.assertFalse(self.b.exists())
        self.assertEqual(saved.read_text(encoding="utf8"), "# edited archive")

    def test_extra_stream_and_new_reference(self):
        ids = self.ids()
        with open(str(self.a) + ":notes", "wb") as stream:
            stream.write(b"fixture")
        self.put("later.cmd", 'python "report - Copy.py"')
        result = self.run_tool("archive", verified=ids)
        self.assertEqual(result["moved"], 0)
        self.assertEqual(len(result["held"]), 2)
        self.assertTrue(self.a.exists() and self.b.exists())

    def test_no_overwrite_on_archive_collision(self):
        original = org.rename_checked

        def occupy(src, dst, *args):
            if src == self.a:
                dst.write_text("foreign", encoding="utf8")
            original(src, dst, *args)

        with patch.object(org, "rename_checked", occupy):
            result = self.archive()
        self.assertEqual(result["moved"], 1)
        self.assertEqual(result["held"], ["collision"])
        self.assertTrue(self.a.exists())
        dest = self.root / "정리보관" / result["job"] / self.a.name
        self.assertEqual(dest.read_text(encoding="utf8"), "foreign")
        self.assertEqual(self.run_tool("resume", job=result["job"])["moved"], 0)

    def test_corrupt_manifest_and_traversal(self):
        job = self.archive()["job"]
        plan = self.root / "정리보관" / job / ".plan.json"
        plan.write_bytes(plan.read_bytes() + b" ")
        for unsafe in (job, "..", "..\\external", "C:\\Windows", "D:relative", "abc:ads"):
            with self.assertRaises(ValueError):
                self.run_tool("restore", job=unsafe)
        self.assertFalse(self.a.exists() or self.b.exists())

    def test_interrupted_event_then_resume(self):
        ids = self.ids()
        original = os.rename

        def crash(src, dst):
            if str(dst).endswith(".moving"):
                raise KeyboardInterrupt()
            return original(src, dst)

        with patch.object(os, "rename", crash):
            with self.assertRaises(KeyboardInterrupt):
                self.run_tool("archive", verified=ids)
        job = next((self.root / "정리보관").iterdir()).name
        self.assertTrue(self.a.exists() and self.b.exists())
        self.assertEqual(self.run_tool("resume", job=job)["moved"], 2)

    def test_single_writer_and_modified_index(self):
        with org.writer(self.root):
            with self.assertRaises(ValueError):
                self.run_tool("index")
        old = self.root / self.run_tool("index")["index"]
        old.write_bytes(old.read_bytes() + b"my notes")
        new = self.run_tool("index")["index"]
        self.assertNotEqual(new, old.name)
        self.assertTrue(old.read_bytes().endswith(b"my notes"))

    def test_one_index_across_archive_resume_restore(self):
        name = self.run_tool("index")["index"]
        before = (self.root / name).read_bytes()
        result = self.archive()
        self.assertEqual(result["index"], name)
        self.assertNotEqual((self.root / name).read_bytes(), before)
        for action in ("resume", "restore"):
            self.assertEqual(self.run_tool(action, job=result["job"])["index"], name)
        self.assertEqual((self.root / name).read_bytes(), before)
        self.assertEqual(len(list(self.root.glob("도구목록*.md"))), 1)
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_crash_between_rename_and_record(self):
        original = org.rename_checked

        def crash(*args, **kwargs):
            original(*args, **kwargs)
            raise KeyboardInterrupt()

        with patch.object(org, "rename_checked", crash):
            with self.assertRaises(KeyboardInterrupt):
                self.archive()
        job = next((self.root / "정리보관").iterdir()).name
        self.assertEqual(int(self.a.exists()) + int(self.b.exists()), 1)
        self.assertEqual(self.run_tool("resume", job=job)["moved"], 1)
        self.assertEqual(self.run_tool("restore", job=job)["moved"], 2)

    def test_junction(self):
        outside = self.root.parent / "elsewhere"
        outside.mkdir()
        (outside / "external.py").write_text("pass", encoding="utf8")
        link = self.root / "정리보관"
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(outside)],
                       check=True, stdout=subprocess.DEVNULL)
        with self.assertRaises((OSError, ValueError)):
            self.archive()
        self.assertEqual(len(list(outside.iterdir())), 1)
        self.assertTrue(self.a.exists() and self.b.exists())


if __name__ == "__main__":
    unittest.main()
