from pathlib import Path
import tempfile
import unittest

import bench_git_autocommit_cycle as bench


class BenchmarkTest(unittest.TestCase):
    def test_measures_verified_retry_and_counts_actual_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            row = bench.measure(Path(directory) / "fixture",
                                bench.SCRIPTS / "git_auto_commit_orchestrator.py", reuse=True)
        self.assertEqual((row["firstExit"], row["retryExit"], row["verificationReuse"]), (2, 0, "reused"))
        self.assertEqual((row["attempts"], row["failures"], row["validCommits"]), (2, 1, 1))
        self.assertEqual(row["redundantVerifications"], 0)
        self.assertGreater(row["elapsedMs"], 0)
        metrics = bench.summarize([row, row])
        self.assertEqual(metrics["failureRatePct"], 50.0)
        self.assertEqual(metrics["validCommitsProduced"], 2)
        self.assertEqual(metrics["totalCycleElapsedMs"], 2 * row["elapsedMs"])


if __name__ == "__main__":
    unittest.main()
