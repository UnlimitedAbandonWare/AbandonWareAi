"""Metamorphic checks for retained-baseline versus prospective switching costs."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from agent_method_policy import evaluate
from test_agent_method_policy import REQUEST_SHA, schema_example


class MethodSwitchCostTests(unittest.TestCase):
    def test_historical_incumbent_switch_cost_cannot_make_worse_method_win(self):
        packet = schema_example()
        packet["candidates"][1]["executionCost"] = 0.4
        control = evaluate(packet, REQUEST_SHA)
        self.assertLess(control["metrics"]["netGains"]["alternative"], 0)
        self.assertNotEqual(control["action"], "SWITCH")
        for past_cost in (0.01, 0.2, 0.4, 0.75, 1.0):
            with self.subTest(past_cost=past_cost):
                packet["candidates"][0]["switchCost"] = past_cost
                before = copy.deepcopy(packet)
                self.assertEqual(evaluate(packet, REQUEST_SHA), control)
                self.assertEqual(packet, before, "decision must not normalize the caller's input in place")

    def test_incumbent_future_execution_verification_and_risk_costs_still_count(self):
        control = evaluate(schema_example(), REQUEST_SHA)
        for cost in ("executionCost", "verificationCost", "failureRiskCost"):
            with self.subTest(cost=cost):
                packet = schema_example()
                packet["candidates"][0][cost] += 0.05
                result = evaluate(packet, REQUEST_SHA)
                self.assertAlmostEqual(result["metrics"]["baselineUtility"],
                                       control["metrics"]["baselineUtility"] - 0.05)
                self.assertAlmostEqual(result["metrics"]["netGains"]["alternative"],
                                       control["metrics"]["netGains"]["alternative"] + 0.05)

    def test_alternative_switch_cost_is_prospective_and_order_independent(self):
        packet = schema_example()
        control = evaluate(packet, REQUEST_SHA)
        packet["candidates"][1]["switchCost"] += 0.2
        result = evaluate(packet, REQUEST_SHA)
        self.assertAlmostEqual(result["metrics"]["netGains"]["alternative"],
                               control["metrics"]["netGains"]["alternative"] - 0.2)
        self.assertNotEqual(result["action"], "SWITCH")
        packet["candidates"].reverse()
        self.assertEqual(evaluate(packet, REQUEST_SHA), result)

    def test_cli_does_not_switch_due_to_incumbent_sunk_cost(self):
        packet = schema_example()
        packet["candidates"][1]["executionCost"] = 0.4
        packet["candidates"][0]["switchCost"] = 0.4
        with tempfile.TemporaryDirectory(prefix="method-cost-") as temporary:
            path = Path(temporary) / "packet.json"
            path.write_text(json.dumps(packet), encoding="utf-8")
            result = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("agent_method_policy.py")),
                                     str(path), "--request-sha256", REQUEST_SHA],
                                    capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        decision = json.loads(result.stdout)
        self.assertNotEqual(decision["action"], "SWITCH")
        self.assertLess(decision["metrics"]["netGains"]["alternative"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
