# -*- coding: utf-8 -*-
import json, os, subprocess, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
CSG = os.path.join(HERE, "context_sync_guard.py")


def run(env, *a):
    r = subprocess.run([sys.executable, "-B", CSG] + list(a), env=env, capture_output=True)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.repo = os.path.join(self.d, "repo"); self.home = os.path.join(self.d, "home")
        self.h = os.path.join(self.repo, "data", "agent-handoff")
        os.makedirs(self.h); os.makedirs(os.path.join(self.home, "Downloads"))
        self.tmp = os.path.join(self.d, "temp"); os.makedirs(self.tmp)
        self.env = dict(os.environ, MEMSYNC_REPO=self.repo, MEMSYNC_HOME=self.home,
                        MEMSYNC_TEMP=self.tmp, MEMSYNC_NO_CHANNEL="1",
                        CSG_REPO=self.repo, PYTHONIOENCODING="utf-8")
        self.w("DOT_OUTBOX.md", "# outbox\n2026-11-01 dot -> grok | DONE | 예전 일 | x | y\n")
        self.w("GROK_INBOX_FOR_DOT.md", "## [t1u 2026-11-09T10:00:00+09:00] GrokBot -> dot | STEER | 첫 지시\n- 내용 하나\n")
        self.w("DOT_MEMORY_PACK.md", "# P\n## TIER 1 - core\n- 원칙 A\n- 원칙 B\n## TIER 2\n- x\n")
        self.sm = os.path.join(self.h, "shared-memory")
        self.anchor = os.path.join(self.sm, "RESUME_ANCHOR.md")

    def w(self, name, text, mode="w"):
        with open(os.path.join(self.h, name), mode, encoding="utf-8") as f:
            f.write(text)

    def rd(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def metrics(self, chars):
        m = os.path.join(self.d, "metrics.json")
        with open(m, "w", encoding="utf-8") as f:
            json.dump({"chars": chars, "events": 9}, f)
        return m

    def jguard(self, *a):
        rc, out, err = run(self.env, *a)
        self.assertEqual(rc, 0, err + out[:400])
        return json.loads(out.strip().splitlines()[-1])

    def test_guard_flow(self):
        rep = self.jguard("guard", "--agent", "dot", "--input", self.metrics(400000))
        self.assertEqual(rep["phases"]["tick"]["run"], "done")
        self.assertTrue(rep["phases"]["journal"]["journalExists"])
        self.assertGreater(rep["phases"]["journal"]["journalEntries"], 0)
        a = rep["phases"]["anchor"]
        self.assertEqual(a["run"], "done")
        self.assertLessEqual(a["lines"], 40); self.assertLessEqual(a["bytes"], 3072)
        self.assertTrue(a["cardIntegrated"], rep)          # resume_card 연동 확인
        self.assertFalse(rep["contextWarn"])               # 100k/180k = 55% -> 경고 없음
        self.assertFalse(rep["overBudget"])
        text = self.rd(self.anchor)
        self.assertIn("원칙 A", text)                      # T1 기억 앵커 복원
        self.assertIn("RESUME_ANCHOR", text)
        self.assertTrue(os.path.exists(os.path.join(self.sm, "guard-heartbeat.json")))
        # 두 번째 실행도 멱등(exit 0) — 압축 경계 전후 반복 동기화 안전
        rep2 = self.jguard("guard", "--agent", "grok", "--input", self.metrics(400000))
        self.assertIn("grok", self.rd(self.anchor))

    def test_context_warn_and_overbudget(self):
        rep = self.jguard("guard", "--agent", "dot", "--input", self.metrics(600000))
        ctx = rep["phases"]["context"]
        self.assertEqual(ctx["recommendedAction"], "compress")   # 150k/180k = 83%
        self.assertTrue(rep["contextWarn"]); self.assertFalse(rep["overBudget"])
        rc, out, err = run(self.env, "guard", "--agent", "dot", "--input", self.metrics(800000))
        self.assertEqual(rc, 4, out[:400])                        # 200k/180k = 111% -> over
        rep = json.loads(out.strip().splitlines()[-1])
        self.assertTrue(rep["overBudget"])

    def test_trim_and_memsync_offset_heal(self):
        big = "".join("2026-11-0%d dot -> grok | NOTE | 라인 %d | f | e\n" % (i % 9 + 1, i) for i in range(60))
        self.w("DOT_OUTBOX.md", "# outbox\n" + big)
        rep = self.jguard("trim", "--max-kb", "1", "--keep-lines", "5")
        t = [x for x in rep["files"] if x["file"] == "DOT_OUTBOX.md"][0]
        self.assertEqual(t["run"], "done")
        self.assertLess(t["afterBytes"], t["beforeBytes"])
        arch = os.path.join(self.h, t["archivedTo"])
        self.assertTrue(os.path.exists(arch))
        self.assertIn("라인 0", self.rd(arch))                            # 원본 보존
        cur = self.rd(os.path.join(self.h, "DOT_OUTBOX.md"))
        self.assertIn("라인 59", cur); self.assertNotIn("라인 0\n", cur)  # 꼬리만 남김
        # 파일 축소 후에도 memsync tick은 offset 자동 복구로 정상 동작
        rep = self.jguard("tick", "--agent", "dot")
        self.assertEqual(rep["run"], "done")
        rep = self.jguard("status", "--skip-context")
        self.assertGreaterEqual(rep["journalEntries"], 1)

    def test_restore_after_compaction(self):
        self.assertFalse(os.path.exists(self.anchor))
        rc, out, err = run(self.env, "restore", "--agent", "dot")
        self.assertEqual(rc, 0, err)
        self.assertIn("RESUME_ANCHOR", out)                 # 없으면 재생성 후 출력
        self.assertIn("첫 지시", out)                       # 미열람 항목이 앵커에 포함
        size = os.path.getsize(self.anchor)
        rc, out, err = run(self.env, "restore", "--agent", "dot", "--stale-min", "30")
        self.assertEqual(rc, 0, err)
        self.assertEqual(size, os.path.getsize(self.anchor))  # 신선하면 재생성 안 함(내용 동일)


if __name__ == "__main__":
    unittest.main()
