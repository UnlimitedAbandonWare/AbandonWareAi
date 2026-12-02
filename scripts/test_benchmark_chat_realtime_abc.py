import base64
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from scripts import benchmark_chat_realtime_abc as bench


EXPECTED_KPIS = [
    "firstByteMs", "firstTokenMs", "totalMs", "tokenEventCount", "tokenChars",
    "tokenEmissionSpreadMs", "serverElapsedMs", "prepMs", "genMs", "postGenMs",
    "verifyMs", "inputTokens", "outputTokens",
]


def write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def write_json(path, payload):
    return write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def trace_facts(**overrides):
    facts = {
        "serverElapsedMs": 900,
        "rag.pipeline.preparation.latencyMs": 100,
        "rag.pipeline.generation.latencyMs": 300,
        "rag.pipeline.post_generation.latencyMs": 40,
        "rag.pipeline.verification.latencyMs": 60,
        "inputTokens": 1000,
        "outputTokens": 120,
    }
    facts.update(overrides)
    return facts


def flat_row(label, base):
    return {
        "label": label,
        "firstByteMs": base,
        "firstTokenMs": base + 10,
        "totalMs": base + 20,
        "tokenEventCount": base + 3,
        "tokenChars": base + 4,
        "tokenEmissionSpreadMs": base + 5,
        "serverElapsedMs": base + 30,
        "prepMs": base + 40,
        "genMs": base + 50,
        "postGenMs": base + 60,
        "verifyMs": base + 70,
        "inputTokens": base + 80,
        "outputTokens": base + 90,
    }


class BenchmarkChatRealtimeAbcTests(unittest.TestCase):
    def test_kpi_contract_is_exactly_13(self):
        self.assertEqual(13, len(bench.KPI_NAMES))
        self.assertEqual(EXPECTED_KPIS, list(bench.KPI_NAMES))

    def test_flattened_benchmark_runs_summarize_all_13_and_missing_structures(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_json(Path(tmp) / "runs.json", {
                "structure": "A",
                "results": [flat_row("q1", 100), flat_row("q2", 200), flat_row("q3", 300)],
            })
            groups, warnings = bench.load_inputs([(None, path)])
            report = bench.build_report(groups, warnings)

        self.assertEqual([], warnings)
        self.assertEqual(3, report["structures"]["A"]["sampleCount"])
        self.assertEqual(13, report["kpiCount"])
        for name in bench.KPI_NAMES:
            stats = report["structures"]["A"]["kpis"][name]
            self.assertEqual(3, stats["observed"], name)
            self.assertEqual(0, stats["missing"], name)
            self.assertNotEqual(bench.NOT_OBSERVED, stats["mean"], name)
        first_byte = report["structures"]["A"]["kpis"]["firstByteMs"]
        self.assertEqual(200, first_byte["mean"])
        self.assertEqual(200, first_byte["p50"])
        self.assertEqual(300, first_byte["p95"])
        for structure in ("B", "C"):
            for name in bench.KPI_NAMES:
                stats = report["structures"][structure]["kpis"][name]
                self.assertEqual(0, stats["observed"])
                self.assertEqual(bench.NOT_OBSERVED, stats["mean"])
                self.assertEqual(bench.NOT_OBSERVED, stats["p50"])
                self.assertEqual(bench.NOT_OBSERVED, stats["p95"])

    def test_timed_sse_stream_and_embedded_answer_execution_trace(self):
        final_payload = {
            "type": "final",
            "data": "안녕!",
            "executionTrace": {"facts": trace_facts(), "stages": [], "searches": []},
        }
        sse = "".join([
            '25|event: session\n25|data: {"type":"session","sessionId":"s"}\n\n',
            '100|event: token\n100|data: {"type":"token","data":"안녕"}\n\n',
            '300|event: token\n300|data: {"type":"token","data":"!"}\n\n',
            "500|event: final\n500|data: " + json.dumps(final_payload, ensure_ascii=False) + "\n\n",
        ])
        with tempfile.TemporaryDirectory() as tmp:
            path = write_text(Path(tmp) / "case_A.sse", sse)
            samples = bench.read_input_file(path)

        self.assertEqual(1, len(samples))
        sample = samples[0]
        self.assertEqual("A", sample.structure)
        self.assertEqual(25.0, sample.metrics["firstByteMs"])
        self.assertEqual(100.0, sample.metrics["firstTokenMs"])
        self.assertEqual(500.0, sample.metrics["totalMs"])
        self.assertEqual(2, sample.metrics["tokenEventCount"])
        self.assertEqual(3, sample.metrics["tokenChars"])
        self.assertEqual(200.0, sample.metrics["tokenEmissionSpreadMs"])
        self.assertEqual(900, sample.metrics["serverElapsedMs"])
        self.assertEqual(100, sample.metrics["prepMs"])
        self.assertEqual(300, sample.metrics["genMs"])
        self.assertEqual(40, sample.metrics["postGenMs"])
        self.assertEqual(60, sample.metrics["verifyMs"])
        self.assertEqual(1000, sample.metrics["inputTokens"])
        self.assertEqual(120, sample.metrics["outputTokens"])

    def test_capture_json_reads_linked_events_jsonl_and_preserves_direct_timing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            event_rows = []
            for ms, typ, text in ((20, "session", ""), (80, "token", "ab"),
                                  (140, "token", "cd"), (200, "final", "abcd")):
                payload = {"type": typ, "data": text}
                if typ == "final":
                    payload["executionTrace"] = {"facts": trace_facts(serverElapsedMs=210)}
                event_rows.append({
                    "ms": ms,
                    "event": typ,
                    "data": json.dumps(payload, ensure_ascii=False),
                    "json": payload,
                })
            events_path = write_text(root / "case.events.jsonl", "".join(
                json.dumps(row, ensure_ascii=False) + "\n" for row in event_rows))
            capture_path = write_json(root / "case.capture.json", {
                "label": "capture-case",
                "firstTokenMs": 81,
                "finalMs": 201,
                "elapsedMs": 205,
                "final": {"executionTrace": {"facts": trace_facts(serverElapsedMs=210)}},
                "artifacts": {"events": str(events_path)},
            })
            samples = bench.read_input_file(capture_path, "A")

        self.assertEqual(1, len(samples))
        sample = samples[0]
        self.assertEqual(20, sample.metrics["firstByteMs"])
        self.assertEqual(81, sample.metrics["firstTokenMs"])
        self.assertEqual(201, sample.metrics["totalMs"])
        self.assertEqual(2, sample.metrics["tokenEventCount"])
        self.assertEqual(4, sample.metrics["tokenChars"])
        self.assertEqual(60, sample.metrics["tokenEmissionSpreadMs"])
        self.assertEqual(210, sample.metrics["serverElapsedMs"])

    def test_encoded_answer_execution_trace_is_decoded(self):
        trace = {"facts": trace_facts(serverElapsedMs=777), "stages": [], "searches": []}
        encoded = base64.urlsafe_b64encode(json.dumps(trace).encode("utf-8")).decode("ascii").rstrip("=")
        with tempfile.TemporaryDirectory() as tmp:
            path = write_json(Path(tmp) / "encoded_A.json", {"label": "encoded", "executionTrace": encoded})
            samples = bench.read_input_file(path)

        self.assertEqual(1, len(samples))
        self.assertEqual(777, samples[0].metrics["serverElapsedMs"])
        self.assertEqual(1000, samples[0].metrics["inputTokens"])
        self.assertEqual(120, samples[0].metrics["outputTokens"])

    def test_absent_invalid_negative_boolean_and_string_values_are_not_observed(self):
        row = flat_row("invalid", 100)
        row.update({
            "firstByteMs": "100",
            "firstTokenMs": True,
            "totalMs": -1,
            "tokenEventCount": float("nan"),
        })
        row.pop("tokenChars")
        with tempfile.TemporaryDirectory() as tmp:
            path = write_json(Path(tmp) / "runs.json", {"structure": "A", "results": [row]})
            groups, warnings = bench.load_inputs([(None, path)])
            report = bench.build_report(groups, warnings)

        sample = report["structures"]["A"]["samples"][0]
        for name in ("firstByteMs", "firstTokenMs", "totalMs", "tokenEventCount", "tokenChars"):
            self.assertEqual(bench.NOT_OBSERVED, sample["metrics"][name], name)
            stats = report["structures"]["A"]["kpis"][name]
            self.assertEqual(0, stats["observed"], name)
            self.assertEqual(bench.NOT_OBSERVED, stats["mean"], name)
        self.assertIn("tokenChars", sample["missingKpis"])

    def test_untimed_sse_does_not_fabricate_client_timings(self):
        sse = (
            'event: token\ndata: {"type":"token","data":"abc"}\n\n'
            'event: final\ndata: {"type":"final","data":"abc"}\n\n'
        )
        metrics, normalized, diagnostics = bench.event_metrics(bench.parse_sse_text(sse))
        self.assertEqual(2, diagnostics["eventCount"])
        self.assertIsNone(metrics["firstByteMs"])
        self.assertIsNone(metrics["firstTokenMs"])
        self.assertIsNone(metrics["totalMs"])
        self.assertEqual(1, metrics["tokenEventCount"])
        self.assertEqual(3, metrics["tokenChars"])
        self.assertEqual("token", normalized[0]["type"])

    def test_stream_with_no_token_events_observes_zero_counts_without_fabricated_times(self):
        events = [{"type": "final", "data": "done", "ms": 20}]
        metrics, _, diagnostics = bench.event_metrics(events)
        self.assertEqual(0, metrics["tokenEventCount"])
        self.assertEqual(0, metrics["tokenChars"])
        self.assertEqual(0, diagnostics["tokenEventCount"])
        self.assertIsNone(metrics["firstTokenMs"])
        self.assertIsNone(metrics["tokenEmissionSpreadMs"])
        self.assertEqual(20, metrics["totalMs"])

    def test_untimed_first_event_is_not_replaced_by_a_later_timed_event(self):
        events = [
            {"type": "token", "data": "a"},
            {"type": "token", "data": "b", "ms": 90},
            {"type": "final", "ms": 100},
        ]
        metrics, _, _ = bench.event_metrics(events)
        self.assertIsNone(metrics["firstByteMs"])
        self.assertIsNone(metrics["firstTokenMs"])
        self.assertIsNone(metrics["tokenEmissionSpreadMs"])
        self.assertEqual(100, metrics["totalMs"])

    def test_encoded_trace_string_can_be_the_whole_sample(self):
        trace = {"facts": trace_facts(serverElapsedMs=333), "stages": [], "searches": []}
        encoded = base64.urlsafe_b64encode(json.dumps(trace).encode("utf-8")).decode("ascii").rstrip("=")
        sample = bench.make_sample(encoded, "encoded", "A", "test", Path.cwd())
        self.assertEqual(333, sample.metrics["serverElapsedMs"])

    def test_comparisons_use_paired_same_id_observations_only(self):
        def sample(structure, sample_id, **metrics):
            merged = bench.empty_metrics()
            merged.update(metrics)
            return bench.Sample(sample_id, structure, merged)

        groups = {
            "A": [sample("A", "q1", firstTokenMs=200, totalMs=1000),
                  sample("A", "q2", firstTokenMs=300, totalMs=1200)],
            "B": [sample("B", "q1", firstTokenMs=100, totalMs=700),
                  sample("B", "q2", totalMs=800)],
            "C": [sample("C", "q1", firstTokenMs=50, totalMs=650)],
        }
        report = bench.build_report(groups, [])

        ab = report["comparisons"]["A_vs_B"]
        self.assertEqual(2, ab["pairableSampleCount"])
        self.assertEqual(-100, ab["kpis"]["firstTokenMs"]["mean"])
        self.assertEqual(1, ab["kpis"]["firstTokenMs"]["observed"])
        self.assertEqual(-350, ab["kpis"]["totalMs"]["mean"])
        self.assertEqual(2, ab["kpis"]["totalMs"]["observed"])
        ac = report["comparisons"]["A_vs_C"]["kpis"]["firstTokenMs"]
        self.assertEqual(-150, ac["mean"])
        bc = report["comparisons"]["B_vs_C"]["kpis"]["firstTokenMs"]
        self.assertEqual(-50, bc["mean"])
        prep = report["comparisons"]["A_vs_B"]["kpis"]["prepMs"]
        self.assertEqual(bench.NOT_OBSERVED, prep["mean"])

    def test_cli_run_specs_write_valid_utf8_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a_path = write_json(root / "baseline_A.json", {"results": [flat_row("q1", 100)]})
            b_path = write_json(root / "after_B.json", {"results": [flat_row("q1", 50)]})
            c_path = write_json(root / "after_C.json", {"results": [flat_row("q1", 25)]})
            output = root / "report.json"
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = bench.main([
                    "--run", "A=" + str(a_path),
                    "--run", "B=" + str(b_path),
                    "--run", "C=" + str(c_path),
                    "--output", str(output),
                ])
            self.assertEqual(0, code)
            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(13, report["kpiCount"])
            self.assertEqual(1, report["structures"]["A"]["sampleCount"])
            self.assertEqual(1, report["structures"]["B"]["sampleCount"])
            self.assertEqual(1, report["structures"]["C"]["sampleCount"])
            self.assertEqual(-50, report["comparisons"]["A_vs_B"]["kpis"]["firstByteMs"]["mean"])
            self.assertIn("awx.chat-realtime-abc-benchmark.v1", stdout.getvalue())

    def test_structures_manifest_groups_rows_without_extra_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_json(Path(tmp) / "manifest.json", {"structures": {
                "A": {"results": [flat_row("q1", 100)]},
                "B": {"results": [flat_row("q1", 50)]},
            }})
            groups, warnings = bench.load_inputs([(None, path)])

        self.assertEqual([], warnings)
        self.assertEqual(1, len(groups["A"]))
        self.assertEqual(1, len(groups["B"]))
        self.assertEqual([], groups["C"])
        self.assertEqual("A", groups["A"][0].structure)
        self.assertEqual("B", groups["B"][0].structure)


if __name__ == "__main__":
    unittest.main()
