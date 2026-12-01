import unittest
from scripts.bounded_polling_runner import poll_with_timeout, run_command_with_poll_bounds

class TestBoundedPollingRunner(unittest.TestCase):
    def test_immediate_success(self):
        res = poll_with_timeout(lambda: "SUCCESS", interval=0.1, timeout=2)
        self.assertEqual(res, "SUCCESS")

    def test_timeout_fallback(self):
        res = poll_with_timeout(lambda: None, interval=0.1, timeout=0.3, fail_soft_value="FALLBACK")
        self.assertEqual(res, "FALLBACK")

    def test_probe_only_command(self):
        code, out = run_command_with_poll_bounds("echo hello", timeout=5, probe_only=True)
        self.assertEqual(code, 0)
        self.assertIn("hello", out)

if __name__ == "__main__":
    unittest.main()
