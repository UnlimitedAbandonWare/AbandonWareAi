"""api_health_alert_bridge 단위 테스트 - mock JSON만 사용, 외부 실호출 0회."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import api_health_alert_bridge as br


def report(*rows):
    return {"stamp": "synthetic", "cmd": "check", "argv": ["check", "--json"],
            "rows": list(rows), "allOk": not any(
                r.get("cls") != "OK" for r in rows)}


def row(provider, cls, detail="d", code=None, http=None):
    return {"provider": provider, "cls": cls, "code": code,
            "detail": detail, "http": http}


class ExtractAndSummary(unittest.TestCase):
    def test_ok_rows_filtered(self):
        rep = report(row("openai", "OK"), row("gemini", "OK"))
        self.assertEqual([], br.extract_anomalies(rep))

    def test_severity_order_key_expired_first(self):
        rep = report(
            row("upstash", "NETWORK"),
            row("mistral", "KEY_MISSING"),
            row("opencode", "KEY_INVALID_OR_EXPIRED", code="api_key_expired"),
            row("openai", "OK"),
        )
        bad = br.extract_anomalies(rep)
        self.assertEqual(["opencode", "mistral", "upstash"],
                         [r["provider"] for r in bad])

    def test_summary_single_line_and_limit(self):
        rep = report(*[row("p%d" % i, "KEY_MISSING") for i in range(40)])
        line = br.summarize(br.extract_anomalies(rep))
        self.assertLessEqual(len(line), 200)
        self.assertNotIn("\n", line)
        self.assertIn("+", line)

    def test_summary_names_provider_and_class(self):
        rep = report(row("opencode", "KEY_INVALID_OR_EXPIRED"),
                     row("groq", "KEY_MISMATCH"))
        line = br.summarize(br.extract_anomalies(rep))
        self.assertIn("opencode:KEY_INVALID_OR_EXPIRED", line)
        self.assertIn("groq:KEY_MISMATCH", line)


class ParseReport(unittest.TestCase):
    def test_control_chars_and_leading_noise(self):
        raw = "noise line\n" + json.dumps(report(row("a", "OK"))).replace(
            '"d"', '"\x07d"')
        rep = br.parse_report(raw)
        self.assertEqual("a", rep["rows"][0]["provider"])

    def test_no_json_raises(self):
        self.assertRaises(ValueError, br.parse_report, "not json")


class MainFlow(unittest.TestCase):
    def _write_input(self, tmp, rep):
        p = Path(tmp) / "in.json"
        p.write_text(json.dumps(rep), encoding="utf-8")
        return str(p)

    def _patched(self, tmp, prev=None):
        state = Path(tmp) / "state" / "api-health-latest-alert.json"
        if prev is not None:
            state.parent.mkdir(parents=True, exist_ok=True)
            state.write_text(json.dumps(prev), encoding="utf-8")
        return state

    def test_alert_broadcast_mapping(self):
        rep = report(row("opencode", "KEY_INVALID_OR_EXPIRED"),
                     row("groq", "KEY_MISMATCH"))
        calls = {"memsync": [], "append": []}
        with tempfile.TemporaryDirectory() as tmp:
            state = self._patched(tmp)
            with patch.object(br, "STATE_JSON", state), \
                 patch.object(br, "FOR_GROK", Path(tmp) / "FOR_GROK.md"), \
                 patch.object(br, "CHANNEL", Path(tmp) / "CH.md"), \
                 patch.object(br, "emit_memsync",
                              lambda k, t: calls["memsync"].append((k, t)) or {"exit": 0}), \
                 patch.object(br, "append_line",
                              lambda p, l: calls["append"].append((p, l))):
                code = br.main(["--input", self._write_input(tmp, rep)])
            self.assertEqual(1, code)
            self.assertEqual(1, len(calls["memsync"]))
            kind, text = calls["memsync"][0]
            self.assertEqual("ALERT", kind)
            self.assertIn("[API_HEALTH_DOWN]", text)
            self.assertIn("opencode", text)
            paths = [c[0].name for c in calls["append"]]
            self.assertEqual(["FOR_GROK.md", "CH.md"], paths)
            self.assertIn("API_HEALTH_FAIL", calls["append"][1][1])
            saved = json.loads(state.read_text(encoding="utf-8"))
            self.assertEqual("ALERT", saved["status"])
            self.assertEqual(2, saved["anomaly_count"])

    def test_recovery_after_alert(self):
        rep = report(row("openai", "OK"))
        calls = {"memsync": [], "append": []}
        with tempfile.TemporaryDirectory() as tmp:
            state = self._patched(tmp, prev={"status": "ALERT"})
            with patch.object(br, "STATE_JSON", state), \
                 patch.object(br, "FOR_GROK", Path(tmp) / "FOR_GROK.md"), \
                 patch.object(br, "CHANNEL", Path(tmp) / "CH.md"), \
                 patch.object(br, "emit_memsync",
                              lambda k, t: calls["memsync"].append((k, t)) or {"exit": 0}), \
                 patch.object(br, "append_line",
                              lambda p, l: calls["append"].append((p, l))):
                code = br.main(["--input", self._write_input(tmp, rep)])
            self.assertEqual(0, code)
            kind, text = calls["memsync"][0]
            self.assertEqual("INFO", kind)
            self.assertIn("[API_HEALTH_RECOVERED]", text)
            self.assertIn("API_HEALTH_RECOVERED", calls["append"][1][1])
            saved = json.loads(state.read_text(encoding="utf-8"))
            self.assertEqual("OK", saved["status"])

    def test_all_ok_no_alert_no_broadcast(self):
        rep = report(row("openai", "OK"))
        calls = {"append": []}
        with tempfile.TemporaryDirectory() as tmp:
            state = self._patched(tmp)
            with patch.object(br, "STATE_JSON", state), \
                 patch.object(br, "emit_memsync",
                              side_effect=AssertionError("must not call")), \
                 patch.object(br, "append_line",
                              lambda p, l: calls["append"].append(l)):
                code = br.main(["--input", self._write_input(tmp, rep),
                                "--quiet"])
            self.assertEqual(0, code)
            self.assertEqual([], calls["append"])
            self.assertEqual("OK", json.loads(
                state.read_text(encoding="utf-8"))["status"])

    def test_dry_run_writes_nothing(self):
        rep = report(row("opencode", "KEY_INVALID_OR_EXPIRED"))
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(br, "emit_memsync",
                              side_effect=AssertionError("dry-run")), \
                 patch.object(br, "append_line",
                              side_effect=AssertionError("dry-run")), \
                 patch.object(br, "save_state",
                              side_effect=AssertionError("dry-run")):
                code = br.main(["--input", self._write_input(tmp, rep),
                                "--dry-run"])
            self.assertEqual(1, code)

    def test_network_and_quota_classes(self):
        rep = report(row("upstash", "NETWORK"),
                     row("jev", "QUOTA_OR_BALANCE"))
        bad = br.extract_anomalies(rep)
        line = br.summarize(bad)
        self.assertEqual("QUOTA_OR_BALANCE", bad[0]["cls"])
        self.assertIn("upstash:NETWORK", line)


if __name__ == "__main__":
    unittest.main()
