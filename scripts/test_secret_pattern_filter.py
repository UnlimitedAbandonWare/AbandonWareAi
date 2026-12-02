import unittest
from scripts.secret_pattern_filter import classify_token, filter_false_positive_secrets

class TestSecretPatternFilter(unittest.TestCase):
    def test_uuid_not_secret(self):
        res = classify_token("e52f5f3b-64d3-400a-8d14-cfe8af7812bc")
        self.assertFalse(res["is_secret"])
        self.assertEqual(res["reason"], "uuid_fp")

    def test_git_sha_not_secret(self):
        res = classify_token("7ed5d93d401344265691456a06900f02377bcf42")
        self.assertFalse(res["is_secret"])
        self.assertEqual(res["reason"], "git_sha_fp")

    def test_sha256_not_secret(self):
        res = classify_token("b9bf3ecb695247af46430ff040e0bc9357c4cee74d62f3fd854747abf1d86ae6")
        self.assertFalse(res["is_secret"])
        self.assertEqual(res["reason"], "sha256_fp")

    def test_model_tag_not_secret(self):
        res = classify_token("gpt-4o-2024-08-06")
        self.assertFalse(res["is_secret"])
        self.assertEqual(res["reason"], "model_tag_fp")

    def test_true_secret_detected(self):
        res = classify_token("sk-proj-1234567890abcdef1234567890")
        self.assertTrue(res["is_secret"])
        self.assertIn("prefix", res["reason"])

    def test_filter_batch(self):
        tokens = [
            "e52f5f3b-64d3-400a-8d14-cfe8af7812bc",
            "sk-ant-api03-abcdef1234567890abcdef",
            "7ed5d93d401344265691456a06900f02377bcf42"
        ]
        risks = filter_false_positive_secrets(tokens)
        self.assertEqual(len(risks), 1)
        self.assertTrue(risks[0]["token"].startswith("sk-ant-"))

if __name__ == "__main__":
    unittest.main()
