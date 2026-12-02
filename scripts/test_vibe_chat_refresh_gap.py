"""Unit tests for vibe_chat_refresh.release_gap.

Pure-function tests only: nothing here runs a refresh, a Gradle build, or
touches a live service port.
"""
import importlib.util
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


wrapper = load('vibe_refresh_wrapper', 'scripts/vibe_chat_refresh.py')


class ReleaseGapTest(unittest.TestCase):
    def test_missing_either_side_is_not_observed(self):
        self.assertEqual(wrapper.release_gap(None, 'a' * 20),
                         'NOT_OBSERVED')
        self.assertEqual(wrapper.release_gap('a' * 64, None),
                         'NOT_OBSERVED')
        self.assertEqual(wrapper.release_gap('', ''), 'NOT_OBSERVED')

    def test_identical_hashes_match(self):
        sha = 'f' * 64
        self.assertEqual(wrapper.release_gap(sha, sha), 'MATCH')

    def test_case_and_whitespace_are_normalized(self):
        sha = '0123456789ABCDEF' * 4
        self.assertEqual(wrapper.release_gap(sha, '  ' + sha.lower() + ' '),
                         'MATCH')

    def test_boot_release_name_prefix_matches_candidate(self):
        sha = '0123456789abcdef' * 4
        self.assertEqual(wrapper.release_gap(sha, 'boot-' + sha[:20]),
                         'MATCH')

    def test_different_hashes_are_public_behind(self):
        self.assertEqual(wrapper.release_gap('a' * 64, 'b' * 64),
                         'PUBLIC_BEHIND')
        self.assertEqual(wrapper.release_gap('a' * 64,
                                             'boot-' + 'b' * 20),
                         'PUBLIC_BEHIND')

    def test_non_hash_public_identity_is_not_observed(self):
        self.assertEqual(wrapper.release_gap('a' * 64, 'mutable-dev'),
                         'NOT_OBSERVED')
        self.assertEqual(wrapper.release_gap('a' * 64, 'boot-'),
                         'NOT_OBSERVED')
        self.assertEqual(wrapper.release_gap('a' * 64, 'zzz-not-hex'),
                         'NOT_OBSERVED')

    def test_non_hash_candidate_is_not_observed(self):
        self.assertEqual(wrapper.release_gap('not-a-sha', 'a' * 64),
                         'NOT_OBSERVED')


if __name__ == '__main__':
    unittest.main()
