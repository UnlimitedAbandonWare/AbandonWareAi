#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for UAW Root Signal Enhancement Engine (scripts/uaw_root_signal_enhancer.py)."""

import math
from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.uaw_root_signal_enhancer import UawRootSignalEnhancer


class TestUawRootSignalEnhancer(unittest.TestCase):

    def setUp(self):
        self.enhancer = UawRootSignalEnhancer(base_temperature=1.0, min_temperature=0.15)

    def test_temperature_annealing(self):
        """Test logarithmic temperature annealing: τ = max(τ_min, 1 / ln(2 + N))."""
        tau_0 = self.enhancer.compute_temperature(0)
        self.assertEqual(tau_0, 1.0)

        tau_10 = self.enhancer.compute_temperature(10)
        expected_10 = 1.0 / math.log(12.0)
        self.assertAlmostEqual(tau_10, expected_10, places=4)

        # High N should anneal down to min_temperature (0.15)
        tau_1000 = self.enhancer.compute_temperature(1000)
        self.assertEqual(tau_1000, 0.15)

    def test_boltzmann_gain(self):
        """Test Boltzmann Softmax distribution properties."""
        scores = [1.0, 2.0, 3.0]
        tau = 0.5
        weights = self.enhancer.apply_boltzmann_gain(scores, tau)
        self.assertEqual(len(weights), 3)
        self.assertAlmostEqual(sum(weights), 1.0, places=5)
        # Highest score must have highest weight
        self.assertGreater(weights[2], weights[1])
        self.assertGreater(weights[1], weights[0])

    def test_overdrive_weights(self):
        """Test Overdrive 4-signal weighting (Authority, Rarity, Contradiction, Recovery)."""
        auth_weights = self.enhancer.compute_overdrive_weights("ssot")
        self.assertEqual(auth_weights["authority"], 1.5)

        rare_weights = self.enhancer.compute_overdrive_weights("hypernova")
        self.assertEqual(rare_weights["rarity"], 1.8)

        contra_weights = self.enhancer.compute_overdrive_weights("mismatch")
        self.assertEqual(contra_weights["contradiction"], 1.4)

        recov_weights = self.enhancer.compute_overdrive_weights("fallback")
        self.assertEqual(recov_weights["recovery"], 1.3)

    def test_root_signal_isolation(self):
        """Test isolating root signal from noisy text."""
        text = "RFC standard SSOT AnchorNarrower debug help random text search."
        res = self.enhancer.analyze_root_signals(text, top_k=3)
        self.assertIn("root_signal", res)
        self.assertTrue(len(res["anchors"]) > 0)
        # Stopwords like 'help', 'search' should be excluded
        token_list = [a["token"].lower() for a in res["anchors"]]
        self.assertNotIn("help", token_list)
        self.assertNotIn("search", token_list)

    def test_invariance_brief_header(self):
        """Test generation of zero-drift invariance header for Devin."""
        text = "AnchorNarrower OverdriveGuard CFVM"
        res = self.enhancer.analyze_root_signals(text, top_k=2)
        header = self.enhancer.generate_invariance_brief_header(res)
        self.assertIn("[UAW-ROOT-SIGNAL: PRIME INVARIANCE ANCHOR]", header)
        self.assertIn("Maintain root signal invariance", header)


if __name__ == "__main__":
    unittest.main()
