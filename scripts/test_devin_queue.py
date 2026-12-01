"""RED->GREEN tests for devin_queue.py `sync` (PASTE_DEVIN_devin-queue-sync_20261018).

모든 fixture는 tempfile 안의 가짜 devin.md / channel / inbox 만 쓴다.
실제 Downloads·data/agent-queue 파일에는 절대 닿지 않는다.
"""
from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts import devin_queue

HEADER = ["# Devin 작업 큐", "", "## 큐", ""]


def _write(path: Path, text: str, newline: str = "\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.replace("\n", newline).encode("utf-8"))


class SyncFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.queue = self.root / "data" / "agent-queue" / "devin.md"
        self.channel = self.root / "channel.md"
        self.inbox = self.root / "inbox"
        self.inbox.mkdir(parents=True, exist_ok=True)
        _write(self.channel, "")

    def write_queue(self, lines, newline: str = "\r\n", header=None) -> None:
        head = HEADER if header is None else header
        _write(self.queue, newline.join(head + lines) + newline, "\n")

    def run_action(self, argv):
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                rc = devin_queue.main(argv)
        except SystemExit as exc:  # argparse error path
            rc = exc.code if isinstance(exc.code, int) else 2
        return rc, buf.getvalue()

    def run_sync(self, *extra):
        return self.run_action(
            ["sync", "--root", str(self.root), "--channel", str(self.channel),
             "--inbox", str(self.inbox), *extra])

    def queue_text(self) -> str:
        return self.queue.read_text(encoding="utf-8")

    # T1: 채널 DONE -> [x] SYNCED channel:DONE
    def test_t1_channel_done_closes_line(self):
        self.write_queue(
            ["- [ ] PASTE_DEVIN_a_20261018.txt | abc123 | P1 | GrokBot | QUEUED #1"])
        _write(self.channel,
               "[2026-10-18 06:00 KST] devin-dispatch -> grok | DONE | "
               "PASTE_DEVIN_a_20261018 exit=0 | C:\\runs\\x\n")
        rc, out = self.run_sync("--apply")
        self.assertEqual(rc, 0)
        self.assertIn("- [x] PASTE_DEVIN_a_20261018.txt | abc123 | P1 | GrokBot | "
                      "QUEUED #1 -> SYNCED channel:DONE ", self.queue_text())
        self.assertIn("SYNC L5: PASTE_DEVIN_a_20261018 channel:DONE", out)
        self.assertIn("SYNC total=1 applied=1", out)

    # T2: CHANNEL_DONE 도 닫고, FAILED/EXITED_UNVERIFIED/CLAIM 은 그대로
    def test_t2_channel_done_variants(self):
        self.write_queue([
            "- [ ] PASTE_DEVIN_b_20261018.txt | 1 | P1 | G | open",
            "- [ ] PASTE_DEVIN_c_20261018.txt | 2 | P1 | G | open",
            "- [ ] PASTE_DEVIN_d_20261018.txt | 3 | P1 | G | open",
            "- [ ] PASTE_DEVIN_e_20261018.txt | 4 | P1 | G | open",
        ])
        _write(self.channel, "\n".join([
            "[t] devin-dispatch -> grok | CHANNEL_DONE | PASTE_DEVIN_b_20261018 | run",
            "[t] devin-dispatch -> grok | FAILED | PASTE_DEVIN_c_20261018 exit=1 | run",
            "[t] devin-dispatch -> grok | EXITED_UNVERIFIED | PASTE_DEVIN_d_20261018 | run",
            "[t] devin-dispatch -> grok | CLAIM | PASTE_DEVIN_e_20261018 pid=1 | run",
        ]) + "\n")
        rc, out = self.run_sync("--apply")
        self.assertEqual(rc, 0)
        body = self.queue_text()
        self.assertIn("- [x] PASTE_DEVIN_b_20261018.txt | 1 | P1 | G | open "
                      "-> SYNCED channel:DONE", body)
        for n in "cde":
            self.assertIn(f"- [ ] PASTE_DEVIN_{n}_20261018.txt", body)
        self.assertIn("SYNC total=1 applied=1", out)

    # T3: inbox 지시서 머리말 상태
    def test_t3_inbox_header_status(self):
        self.write_queue([
            "- [ ] PASTE_DEVIN_f_20261018.txt | a | P1 | G | open",
            "- [ ] PASTE_DEVIN_g_20261018.txt | b | P1 | G | open",
            "- [ ] PASTE_DEVIN_h_20261018.txt | c | P1 | G | open",
            "- [ ] PASTE_DEVIN_i_20261018.txt | d | P1 | G | open",
            "- [ ] PASTE_DEVIN_k_20261018.txt | e | P1 | G | open",
        ])
        _write(self.inbox / "PASTE_DEVIN_f_20261018.txt",
               "# brief\n상태: RETIRED (S32 중복)\nbody\n")
        _write(self.inbox / "PASTE_DEVIN_g_20261018.txt", "상태: DONE\nbody\n")
        _write(self.inbox / "PASTE_DEVIN_h_20261018.txt", "상태: QUEUED #2\nbody\n")
        _write(self.inbox / "PASTE_DEVIN_i_20261018.txt",
               "\n".join(["# h"] + ["x"] * 13 + ["상태: DONE"]))  # 15번째 줄 -> 범위 밖
        # 본문에 `` `상태: DONE` `` 언급이 있어도 실제 상태 줄(QUEUED)이 우선
        _write(self.inbox / "PASTE_DEVIN_k_20261018.txt",
               "# t\n[ANTI-STOP] x\n상태: QUEUED #4 (Grok Bot 작성)\n\n"
               "# DEVIN - t\nline\n본문 설명 `상태: DONE`/`상태: RETIRED`인 것\n")
        rc, out = self.run_sync("--apply")
        self.assertEqual(rc, 0)
        body = self.queue_text()
        self.assertIn("- [x] PASTE_DEVIN_f_20261018.txt | a | P1 | G | open "
                      "-> SYNCED header:RETIRED", body)
        self.assertIn("- [x] PASTE_DEVIN_g_20261018.txt | b | P1 | G | open "
                      "-> SYNCED header:DONE", body)
        self.assertIn("- [ ] PASTE_DEVIN_h_20261018.txt", body)
        self.assertIn("- [ ] PASTE_DEVIN_i_20261018.txt", body)
        self.assertIn("- [ ] PASTE_DEVIN_k_20261018.txt", body)
        self.assertIn("SYNC total=2 applied=2", out)

    # T4: 기본은 dry-run — 출력만, 파일 바이트 불변
    def test_t4_default_is_dry_run(self):
        self.write_queue(
            ["- [ ] PASTE_DEVIN_a_20261018.txt | abc | P1 | G | open"])
        _write(self.channel, "x | DONE | PASTE_DEVIN_a_20261018 exit=0 | run\n")
        before = self.queue.read_bytes()
        rc, out = self.run_sync()
        self.assertEqual(rc, 0)
        self.assertEqual(self.queue.read_bytes(), before)
        self.assertIn("SYNC L5: PASTE_DEVIN_a_20261018 channel:DONE", out)
        self.assertIn("SYNC total=1 applied=0", out)

    # T5: [~] 줄, 이름 없는 줄, ## 큐 위 머리말, 부분-일치 이름은 절대 안 바뀜
    def test_t5_never_closes_unrelated(self):
        self.write_queue(
            ["- [~] PASTE_DEVIN_j_20261018.txt | 1 | P1 | G | (codex, ts)",
             "- [ ] PASTE_DEVIN_a_2026.txt | 2 | P1 | G | open",
             "- [ ] no-name-task | 3 | P1 | G | open"],
            header=["# head", "",
                    "- [ ] PASTE_DEVIN_fake_20261018.txt head-item", "",
                    "## 큐", ""])
        _write(self.channel, "\n".join([
            "x | DONE | PASTE_DEVIN_j_20261018 exit=0 | run",
            "x | DONE | PASTE_DEVIN_ab_2026 exit=0 | run",
            "x | DONE | PASTE_DEVIN_fake_20261018 exit=0 | run",
        ]) + "\n")
        rc, out = self.run_sync("--apply")
        self.assertEqual(rc, 0)
        body = self.queue_text()
        self.assertIn("- [~] PASTE_DEVIN_j_20261018.txt | 1 | P1 | G | (codex, ts)", body)
        self.assertIn("- [ ] PASTE_DEVIN_a_2026.txt | 2 | P1 | G | open", body)
        self.assertIn("- [ ] no-name-task | 3 | P1 | G | open", body)
        self.assertIn("- [ ] PASTE_DEVIN_fake_20261018.txt head-item", body)
        self.assertIn("SYNC total=0 applied=0", out)

    # T6: 줄바꿈 형식·UTF-8(no BOM) 보존, 바뀐 줄 외 동일
    def test_t6_newline_and_utf8_preserved(self):
        self.write_queue(
            ["- [ ] PASTE_DEVIN_a_20261018.txt | abc | P1 | G | 한글 open"],
            newline="\r\n")
        _write(self.channel, "x | DONE | PASTE_DEVIN_a_20261018 exit=0 | run\n")
        before = self.queue.read_bytes()
        rc, _ = self.run_sync("--apply")
        self.assertEqual(rc, 0)
        after = self.queue.read_bytes()
        self.assertNotEqual(before, after)
        self.assertIn(b"\r\n", after)
        self.assertFalse(after.startswith(b"\xef\xbb\xbf"))
        bl = before.decode("utf-8").splitlines()
        al = after.decode("utf-8").splitlines()
        self.assertEqual(len(bl), len(al))
        for b, a in zip(bl, al):
            if "PASTE_DEVIN_a" in b:
                self.assertTrue(a.startswith("- [x]"))
                self.assertIn("한글", a)
            else:
                self.assertEqual(b, a)

    # T7: next/done 회귀 — 수정 전과 같은 출력 형식
    def test_t7_next_done_regression(self):
        self.write_queue(["- [ ] first task | P1", "- [ ] second task | P2"])
        rc, out = self.run_action(["next", "--root", str(self.root)])
        self.assertEqual(rc, 0)
        self.assertIn("NEXT L5: first task | P1", out)
        rc, out = self.run_action(
            ["next", "--root", str(self.root), "--claim", "--session", "tester"])
        self.assertEqual(rc, 0)
        self.assertIn("CLAIMED L5: first task | P1 (tester,", out)
        rc, out = self.run_action(["done", "--root", str(self.root)])
        self.assertEqual(rc, 0)
        self.assertIn("DONE L5: first task | P1 (tester,", out)
        self.assertRegex(
            self.queue_text(),
            r"- \[x\] first task \| P1 \(tester, \d{4}-\d{2}-\d{2} \d{2}:\d{2} "
            r"KST\) -> DONE \d{4}-\d{2}-\d{2} \d{2}:\d{2} KST")


class Cp949ConsoleHelp(unittest.TestCase):
    """cp949 콘솔(PS 5.1, PYTHONIOENCODING=cp949)에서 --help가 traceback 없이 동작해야 한다."""

    SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "devin_queue.py"

    def _run_help(self, *argv: str) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.pop("PYTHONIOENCODING", None)
        env["PYTHONIOENCODING"] = "cp949"  # cp949 콘솔 강제 재현
        return subprocess.run(
            [sys.executable, "-B", str(self.SCRIPT), *argv],
            capture_output=True,
            env=env,
        )

    def _assert_help_ok(self, *argv: str) -> None:
        proc = self._run_help(*argv)
        stderr = proc.stderr.decode("utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, stderr)
        self.assertNotIn("Traceback", stderr)

    def test_t8_help_root_cp949(self):
        self._assert_help_ok("--help")

    def test_t9_help_subcommand_cp949(self):
        self._assert_help_ok("sync", "--help")


if __name__ == "__main__":
    unittest.main()
