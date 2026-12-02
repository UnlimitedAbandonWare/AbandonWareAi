"""Regression coverage for official API documentation signals."""
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

import provider_api_change_watch as watch


GEMINI_LIFECYCLE = """
# Deprecations
## Gemini 2.5 Flash models {% id="gemini-2.5-flash-models" %}
Effective December 1, 2026, all API requests to `gemini-2.5-flash`
will automatically route to [`gemini-3.5-flash-lite`](/docs/models/gemini-3.5-flash-lite)
and be billed at [current rates](/docs/pricing#gemini-3.5-flash-lite).
{% table %}
  * Model
  * Release date
  * Shutdown date
  * Replacement
  ---
  * `gemini-2.5-flash`
  * June 17, 2025
  * December 1, 2026
  * `gemini-3.5-flash-lite`
  ---
  * `gemini-2.0-flash`
  * February 5, 2025
  * June 1, 2026
  * `gemini-3.5-flash-lite`
  ---
  * `gemini-3.5-flash-lite`
  * July 21, 2026
  * No shutdown date announced
  *
{% /table %}
"""
GEMINI_PRICING = """
# Pricing
## Gemini 3.5 Flash-Lite {% id="gemini-3.5-flash-lite" %}
{% tab title="Standard" %}
{% table %}
  * Feature
  * Free Tier
  * Paid Tier, per 1M tokens in USD
  ---
  * Input price
  * Free of charge
  * $0.30
  ---
  * Grounding with Google Search{% sup %}*{% /sup %}
  * Not available
  * 5,000 free search requests per month, then $14 per 1,000 requests.
{% /table %}
{% /tab %}
"""
OPENAI_LIFECYCLE = """
# Deprecations
## Upcoming deprecations
| Shutdown date | Affected model | Status | Recommended replacement | Notice date |
| **Dec 11, 2026** | `gpt-5` | Deprecated | `gpt-6.1-sol` | Jun 11, 2026 |
## Feature and endpoint deprecations
| **Nov 30, 2026** | `/v1/prompts` and reusable prompt objects | Deprecated | inline prompts | Jun 3, 2026 |
## Past deprecations
| **Oct 23, 2026** | `gpt-3.5-turbo-0125`, `gpt-3.5-turbo` | `gpt-5.6-terra` | Apr 22, 2026 |
| **Sep 28, 2026** | `babbage-002` | `gpt-5.6-terra` | Apr 22, 2026 |
| **Oct 28, 2024** | `babbage-002` | `gpt-4o-mini` | Apr 22, 2024 |
"""
OPENAI_PRICING = """
# Pricing
### Standard pricing data
| Model | Short context input | Short context output |
| --- | --- | --- |
| gpt-6.1-sol | $2.00 | $10.00 |
### Batch pricing data
| Model | Input | Output |
| gpt-6.1-sol | $1.00 | $5.00 |
"""


GEMINI_LIMITS = """
### Spend-based rate limits  {% id="spend-rate-limits" %}

| Usage tier | Spend rate limit (per 10 minutes) |
| :--- | :--- |
| **Free** | N/A |
| **Tier 1** | $10 |
| **Tier 2** | $200 |
"""

OPENAI_LIMITS = """
## Usage tiers

| Tier | Qualification | Usage limits |
| ---- | ------------- | ------------ |
| Free | Allowed geography | $100 / month |
| Build | $5 in credit purchases | $500 / month |
| Launch | $100 in credit purchases | $5,000 / month |
"""


class OfficialProviderWatchTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.state = self.root / "watch.sqlite3"
        resources = self.root / "main" / "resources"
        resources.mkdir(parents=True)
        (resources / "application.properties").write_text(
            "flash=gemini-2.5-flash\nlite=gemini-3.5-flash-lite\n"
            "sol=gpt-6.1-sol\nendpoint=/v1/prompts\n# old=gpt-3.5-turbo\n",
            encoding="utf-8",
        )
        self.docs = dict(zip(watch.PUBLIC_DOCS, (GEMINI_LIFECYCLE, GEMINI_PRICING, OPENAI_LIFECYCLE, OPENAI_PRICING)))

    def write_reference(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_local_references_add_actionable_alerts_with_coverage_and_dedup(self):
        self.write_reference("docs/provider-limits/gemini-limits.md", "Use `gemini-2.5-flash` here.\n")
        self.write_reference(".codex/config.toml", '# model = "ignored"\nmodel = "gpt-3.5-turbo"\n')
        self.write_reference("data/agent-handoff/DOT_MEMORY_PACK.md", "Use `chatgpt-oauth:gpt-3.5-turbo`.\n")
        self.write_reference("docs/grokbot-handoff/MEMORY_FACTS.md", "Old model `gpt-3.5-turbo-preview`.\n")
        self.write_reference(
            "configs/deprecations.yaml",
            "watch:\n  - id: gemini-2.5-flash\n    provider: gemini\n"
            "    eol: '2026-12-01'\n    replacement: gemini-3.8-flash\n",
        )
        coverage, index = watch.index_references(self.root)
        coverage = {item["role"] + ":" + item["file"]: item["status"] for item in coverage}
        self.assertEqual(coverage["documentation:docs/provider-limits/openai-api-limits.md"], "missing")
        self.assertEqual(coverage["shared-memory:data/agent-handoff/DOT_MEMORY_PACK.md"], "read")
        facts = watch.normalized_facts(self.docs)
        alerts = watch.record(self.root, self.state, facts, references=index)
        old = next(row for row in alerts if row["subject"] == "gpt-3.5-turbo")
        self.assertEqual(old["locations"], [])
        self.assertEqual([(row["role"], row["line"]) for row in old["localReferences"]],
                         [("codex-project-pin", 2), ("shared-memory", 1)])
        flash = next(row for row in alerts if row["subject"] == "gemini-2.5-flash" and row["kind"] == "structure")
        self.assertTrue(flash["locations"])
        self.assertEqual(flash["localReferences"][0]["role"], "documentation")
        self.assertEqual(flash["localReferences"][1]["fields"], ["replacement"])
        self.assertEqual(watch.record(self.root, self.state, facts, references=index), [])

    def test_references_do_not_infer_oauth_prices_or_read_an_unsafe_path(self):
        self.write_reference("data/agent-handoff/DOT_MEMORY_PACK.md", "Pin `chatgpt-oauth:gpt-6.1-sol`.\n")
        self.write_reference(".codex/config.toml", '[profiles.example]\nmodel = "gpt-6.1-sol"\n')
        self.write_reference("docs/provider-limits/gemini-limits.md", "`gemini-2.5-flash`\n")
        target = self.root / "docs" / "provider-limits" / "gemini-limits.md"
        info = target.stat()
        with patch.object(Path, "lstat", autospec=True) as probe:
            probe.side_effect = lambda path: (
                type("Reparse", (), {"st_mode": info.st_mode, "st_file_attributes": 1024})()
                if path == target else path.stat(follow_symlinks=False)
            )
            coverage, index = watch.index_references(self.root)
        by_file = {item["file"]: item["status"] for item in coverage}
        self.assertEqual(by_file["docs/provider-limits/gemini-limits.md"], "unsafe-path")
        self.assertEqual(by_file[".codex/config.toml"], "no-reference-ids")
        self.assertNotIn("gemini-2.5-flash", index)
        price = {"subject": "gpt-6.1-sol", "provider": "openai", "kind": "pricing"}
        self.assertEqual(watch.local_references(price, index), [])

    def test_known_retirement_reports_new_reference_files_once(self):
        codex_pin = ".codex/config.toml"
        grok_memory = "docs/grokbot-handoff/MEMORY_FACTS.md"
        facts = [row for row in watch.normalized_facts(self.docs) if row["subject"] == "gpt-3.5-turbo"]
        (self.root / "main/resources/application.properties").write_text("model=gpt-3.5-turbo\n", encoding="utf-8")
        original, = watch.record(self.root, self.state, facts)
        self.assertEqual(original["localReferences"], [])

        self.write_reference(codex_pin, 'model = "gpt-3.5-turbo"\n')
        self.write_reference(grok_memory, "Similar model `gpt-3.5-turbo-preview`.\n")
        _, index = watch.index_references(self.root)
        codex_alert, = watch.record(self.root, self.state, facts, references=index)
        self.assertEqual(codex_alert["reason"], "new-local-reference")
        self.assertEqual(codex_alert["locations"], [])
        self.assertEqual([ref["file"] for ref in codex_alert["localReferences"]], [codex_pin])
        self.assertIn("New local reference to a known change", next(watch.summary_lines([codex_alert])))

        self.write_reference(codex_pin, '# Move the pin down one line.\nmodel = "gpt-3.5-turbo"\n')
        self.write_reference(grok_memory, "Pins `gpt-3.5-turbo` and `gpt-3.5-turbo-preview`.\n")
        _, index = watch.index_references(self.root)
        memory_alert, = watch.record(self.root, self.state, facts, references=index)
        self.assertEqual([ref["file"] for ref in memory_alert["localReferences"]], [grok_memory])
        self.assertEqual(watch.record(self.root, self.state, facts, references=index), [])
        self.assertEqual(watch.list_alerts(self.state), [original, codex_alert, memory_alert])

    def test_parses_policy_retirement_and_endpoint_and_filters_unused_ids(self):
        facts = watch.normalized_facts(self.docs)
        turbo = next(row for row in facts if row["subject"] == "gpt-3.5-turbo")
        self.assertEqual((turbo["effective"], turbo["replacement"]), ("2026-10-23", "gpt-5.6-terra"))
        self.assertFalse(any(row["subject"] == "gemini-3.5-flash-lite" and row["kind"] == "retirement" for row in facts))
        alerts = watch.record(self.root, self.state, facts)
        self.assertEqual({(row["kind"], row["subject"]) for row in alerts}, {
            ("pricing", "gemini-2.5-flash"), ("structure", "gemini-2.5-flash"), ("structure", "/v1/prompts"),
        })
        change = next(row for row in alerts if row["kind"] == "pricing")
        self.assertEqual(change["effective"], "2026-12-01")
        self.assertEqual(change["locations"], [{"file": "main/resources/application.properties", "line": 1}])
        self.assertEqual(watch.record(self.root, self.state, facts), [])
        self.assertEqual(watch.list_alerts(self.state), alerts)

    def test_free_to_paid_quota_and_openai_price_changes_are_stable(self):
        watch.record(self.root, self.state, watch.normalized_facts(self.docs))
        self.docs["gemini_pricing"] = GEMINI_PRICING.replace("Free of charge", "Not available").replace("5,000", "2,000")
        self.docs["openai_pricing"] = OPENAI_PRICING.replace("$2.00", "$2.50")
        changed = watch.normalized_facts(self.docs)
        alerts = watch.record(self.root, self.state, changed)
        self.assertEqual({(row["kind"], row["subject"]) for row in alerts}, {
            ("pricing", "gemini-3.5-flash-lite"), ("limits", "gemini-3.5-flash-lite"), ("pricing", "gpt-6.1-sol"),
        })
        price = next(row for row in alerts if row["metric"] == "Input price")
        self.assertEqual(price["previous"][0], "Free of charge")
        self.assertEqual(price["value"][0], "Not available")
        self.assertEqual(watch.record(self.root, self.state, changed), [])
        self.docs["gemini_pricing"] = GEMINI_PRICING
        self.assertEqual(len(watch.record(self.root, self.state, watch.normalized_facts(self.docs))), 2)
        self.assertEqual(len(watch.record(self.root, self.state, changed)), 2)

    def test_latest_official_shutdown_wins_over_older_history(self):
        source = self.root / "main" / "resources" / "babbage.properties"
        source.write_text("model=babbage-002\n", encoding="utf-8")
        records = watch.normalized_facts(self.docs)
        alerts = watch.record(self.root, self.state, records)
        latest = [row for row in alerts if row["subject"] == "babbage-002"]
        self.assertEqual([row["effective"] for row in latest], ["2026-09-28"])
        self.assertEqual(watch.record(self.root, self.state, reversed(records)), [])

    def test_overlap_commits_one_set_of_alerts(self):
        facts = watch.normalized_facts(self.docs)
        with ThreadPoolExecutor(max_workers=2) as workers:
            tasks = [workers.submit(watch.record, self.root, self.state, facts, started_ns=1) for _ in range(2)]
            results = [len(task.result()) for task in tasks]
        self.assertEqual(sorted(results), [0, 3])
        self.assertEqual(len(watch.list_alerts(self.state)), 3)

    def test_replay_and_stale_scan_cannot_change_a_newer_live_baseline(self):
        facts = watch.normalized_facts(self.docs)
        alerts = watch.record(self.root, self.state, facts, mode="live", started_ns=2)
        with self.assertRaisesRegex(ValueError, "separate state"):
            watch.record(self.root, self.state, facts, started_ns=3)
        with self.assertRaisesRegex(ValueError, "newer scan"):
            watch.record(self.root, self.state, facts, mode="live", started_ns=1)
        self.assertEqual(watch.list_alerts(self.state), alerts)

    def test_summary_groups_new_change_actions_and_is_quiet_on_repeat(self):
        self.write_reference("docs/provider-limits/gemini-limits.md", "Use `gemini-2.5-flash`.\n")
        state = self.root / "var" / "watch.sqlite3"
        state.parent.mkdir()
        args = ["--state", str(state), "--summary"]
        with patch.object(watch, "ROOT", self.root), patch.object(watch, "read_documents", return_value=self.docs):
            with redirect_stdout(StringIO()) as first:
                self.assertEqual(watch.main(args), 0)
            with redirect_stdout(StringIO()) as repeat:
                self.assertEqual(watch.main(args), 0)
        flash, = [line for line in first.getvalue().splitlines() if "gemini gemini-2.5-flash [" in line]
        self.assertIn("[pricing/structure] effective 2026-12-01 -> gemini-3.5-flash-lite", flash)
        self.assertIn("Code (1): main/resources/application.properties:1", flash)
        self.assertIn("Docs/config/memory (1): docs/provider-limits/gemini-limits.md:1", flash)
        self.assertIn("Review usage, budget limits", flash)
        self.assertIn("Review the request adapter", flash)
        self.assertIn(watch.PUBLIC_DOCS["gemini_deprecations"], flash)
        self.assertEqual(repeat.getvalue(), "")
        self.assertEqual(len(watch.list_alerts(state)), 3)

    def test_summary_bounds_groups_and_shows_changed_price(self):
        alerts = watch.record(self.root, self.state, watch.normalized_facts(self.docs))
        row = dict(alerts[0], metric="Input price", value="$0.25\nper million tokens", previous="Free")
        lines = list(watch.summary_lines([dict(row, subject=f"model-{i}") for i in range(14)]))
        self.assertEqual(len(lines), 13)
        self.assertIn("Input price: Free -> $0.25 per million tokens", lines[0])
        self.assertEqual(lines[-1], "2 more change groups in local outbox (--list-alerts).")

    def test_summary_slots_prioritize_actionable_code_changes(self):
        alerts = watch.record(self.root, self.state, watch.normalized_facts(self.docs))
        row = dict(alerts[0], kind="limits", locations=[], metric="Quota", value=10, previous=20)
        doc_only = [dict(row, subject=f"doc-model-{i}") for i in range(13)]
        code = [{"file": "main/resources/application.properties", "line": 1}]
        pricing = dict(row, subject="priced-model", kind="pricing", locations=code,
                       metric="Tier", value="Paid", previous="Free")
        retirement = dict(row, subject="retiring-model", kind="retirement", locations=code)

        lines = list(watch.summary_lines([*doc_only, pricing, retirement]))
        self.assertIn("retiring-model [retirement]", lines[0])
        self.assertIn("main/resources/application.properties:1", lines[0])
        self.assertIn("priced-model [pricing]", lines[1])
        self.assertIn("Free -> Paid", lines[1])
        self.assertIn("doc-model-0", lines[2])
        self.assertEqual(lines[-1], "3 more change groups in local outbox (--list-alerts).")

    def test_denial_and_rate_limit_stop_collection_before_any_state_write(self):
        state = self.root / "var" / "watch.sqlite3"
        state.parent.mkdir()
        for status in (401, 403, 429):
            with self.subTest(status=status), redirect_stdout(StringIO()) as stdout:
                with patch.object(watch, "ROOT", self.root), patch.object(watch, "build_opener") as opener:
                    url = watch.PUBLIC_DOCS["gemini_deprecations"]
                    opener.return_value.open.side_effect = HTTPError(url, status, "", {}, None)
                    self.assertEqual(watch.main(["--state", str(state), "--summary"]), 3)
                    opener.return_value.open.assert_called_once()
                self.assertEqual(stdout.getvalue().strip(), f'{{"http":{status},"status":"blocked"}}')
                self.assertFalse(state.exists())

    def test_changed_public_usage_limits_match_direct_api_callers_and_deduplicate(self):
        self.write_reference("main/resources/urls.properties",
                             "gemini=https://generativelanguage.googleapis.com/v1beta\n"
                             "openai=https://api.openai.com/v1\n"
                             "other=https://api.openai.com.example/v1\n"
                             "compat=https://other.example/api.openai.com/v1\n"
                             "userinfo=https://api.openai.com@other.example/v1\n"
                             "plaintext=http://api.openai.com/v1\n")
        docs = dict(self.docs, gemini_rate_limits=GEMINI_LIMITS, openai_rate_limits=OPENAI_LIMITS)
        watch.record(self.root, self.state, watch.normalized_facts(docs))
        docs["gemini_rate_limits"] = GEMINI_LIMITS.replace("$10", "$20")
        docs["openai_rate_limits"] = OPENAI_LIMITS.replace("$5,000 / month", "$7,000 / month")
        facts = watch.normalized_facts(docs)
        alerts = watch.record(self.root, self.state, facts)
        self.assertEqual([(row["provider"], row["kind"]) for row in alerts],
                         [("gemini", "limits"), ("openai", "limits")])
        self.assertEqual(alerts[0]["previous"]["Tier 1"], "$10")
        self.assertEqual(alerts[0]["value"]["Tier 1"], "$20")
        self.assertEqual(alerts[1]["previous"]["Launch"], "$5,000")
        self.assertEqual(alerts[1]["value"]["Launch"], "$7,000")
        for line, row in enumerate(alerts, start=1):
            self.assertEqual(row["locations"], [{"file": "main/resources/urls.properties", "line": line}])
            self.assertIn("rate-limits#", row["source"])
        self.assertEqual(watch.record(self.root, self.state, facts), [])
        docs["openai_rate_limits"] = docs["openai_rate_limits"].replace("$7,000", "$7000")
        self.assertEqual(watch.record(self.root, self.state, watch.normalized_facts(docs)), [])

    def test_public_usage_limit_replay_requires_both_valid_tables(self):
        fixtures = self.root / "fixtures"
        fixtures.mkdir()
        for name, contents in self.docs.items():
            (fixtures / f"{name}.md").write_bytes(contents.encode("utf-8"))
        self.assertEqual(watch.read_documents(fixtures), self.docs)
        (fixtures / "gemini_rate_limits.md").write_text(GEMINI_LIMITS, encoding="utf-8")
        with self.assertRaises(FileNotFoundError):
            watch.read_documents(fixtures)
        (fixtures / "openai_rate_limits.md").write_text(
            OPENAI_LIMITS.replace("$500 / month", "Unpublished"), encoding="utf-8"
        )
        with self.assertRaisesRegex(ValueError, "invalid public limit row"):
            watch.normalized_facts(watch.read_documents(fixtures))

    def test_missing_document_and_ambiguous_prices_do_not_advance_state(self):
        self.docs["gemini_pricing"] = "# Pricing undergoing maintenance"
        with self.assertRaisesRegex(ValueError, "Gemini standard pricing"):
            watch.normalized_facts(self.docs)
        self.docs["gemini_pricing"] = GEMINI_PRICING
        observations = watch.normalized_facts(self.docs)
        watch.record(self.root, self.state, observations)
        with closing(sqlite3.connect(self.state)) as conn:
            before = conn.execute("SELECT * FROM facts ORDER BY key").fetchall()
        row = next(row for row in observations if row["metric"] == "Input price")
        conflict = dict(row, value=["Not available", "$0.30"])
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            watch.record(self.root, self.state, [*observations, conflict])
        with closing(sqlite3.connect(self.state)) as conn:
            self.assertEqual(conn.execute("SELECT * FROM facts ORDER BY key").fetchall(), before)
        self.assertEqual(len(watch.list_alerts(self.state)), 3)

    def test_redirect_cannot_leave_a_canonical_document(self):
        url = watch.PUBLIC_DOCS["openai_deprecations"]
        handler = watch.CanonicalDocRedirect()
        redirected = handler.redirect_request(Request(url), None, 302, "", {}, url + "/")
        self.assertEqual(redirected.full_url, url + "/")
        for target in ("https://example.com/api/docs/deprecations", url + "?prompt=data", "/api/docs/pricing"):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, "redirect"):
                handler.redirect_request(Request(url), None, 302, "", {}, target)


if __name__ == "__main__":
    unittest.main()
