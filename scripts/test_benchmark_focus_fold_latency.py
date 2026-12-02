import json
from pathlib import Path
import subprocess
import sys


BENCHMARK = Path(__file__).with_name("benchmark_focus_fold_latency.py")


def write_capture(path, useful_ms, terminal_ms):
    events = [
        {"event": "provider_delta", "tMs": 100, "text": "synthetic-private-text"},
        {"event": "first_useful", "tMs": useful_ms},
        {"event": "terminal", "tMs": terminal_ms},
    ]
    path.write_text(json.dumps(events), encoding="utf-8")
    return path


def run_benchmark(tmp_path, *args):
    out = tmp_path / "receipt.json"
    command = [sys.executable, "-B", str(BENCHMARK), *map(str, args), "--out", str(out)]
    process = subprocess.run(command, capture_output=True, text=True, check=False)
    receipt = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
    return process, receipt


def test_capture_series_uses_distinct_samples_and_emits_counts_only(tmp_path):
    a = write_capture(tmp_path / "first.json", 200, 500)
    b = write_capture(tmp_path / "second.json", 800, 1000)
    process, receipt = run_benchmark(tmp_path, "--events", a, "--events", b)

    assert process.returncode == 0
    summary = receipt["sampleSummary"]
    assert (summary["sampleCount"], summary["validCount"], summary["invalidCount"]) == (2, 2, 0)
    assert summary["firstUsefulPublishedMs"] == {"p50": 200, "p95": 800}
    assert summary["terminalMs"] == {"p50": 500, "p95": 1000}
    assert "synthetic-private-text" not in json.dumps(receipt)


def test_capture_with_out_of_order_timing_cannot_pass(tmp_path):
    good = write_capture(tmp_path / "good.json", 200, 500)
    bad = write_capture(tmp_path / "bad.json", 350, 250)
    process, receipt = run_benchmark(tmp_path, "--events", good, "--events", bad)

    assert process.returncode == 2
    assert receipt["verdict"] == "FAIL"
    summary = receipt["sampleSummary"]
    assert (summary["sampleCount"], summary["validCount"], summary["invalidCount"]) == (2, 1, 1)
    assert summary["firstUsefulPublishedMs"] == {"p50": 200, "p95": 200}


def test_capture_without_all_required_sse_timestamps_cannot_pass(tmp_path):
    capture = tmp_path / "partial.sse"
    capture.write_text(
        'event: provider_delta\ndata: {"tMs":100}\n\n'
        'event: first_useful\ndata: {}\n\n'
        'event: terminal\ndata: {"tMs":300}\n\n',
        encoding="utf-8",
    )
    process, receipt = run_benchmark(tmp_path, "--sse-file", capture)

    assert process.returncode == 2
    assert receipt["sampleSummary"]["validCount"] == 0
    assert receipt["sampleSummary"]["terminalMs"] == {"p50": None, "p95": None}


def test_repeatable_synthetic_runs_keep_existing_metric_fields(tmp_path):
    process, receipt = run_benchmark(tmp_path, "--dry-run", "--runs", 3)

    assert process.returncode == 0
    assert receipt["mode"] == "synthetic"
    assert receipt["eventCount"] == 10
    assert receipt["metrics"]["runCount"] == 3
    assert receipt["metrics"]["runsIdentical"] is True
    assert receipt["sampleSummary"]["sampleCount"] == 3


def test_duplicate_capture_paths_and_capture_replay_are_rejected(tmp_path):
    capture = write_capture(tmp_path / "first.json", 200, 500)
    alias = tmp_path / "alias.json"
    alias.hardlink_to(capture)

    for args in (("--events", capture, "--events", capture),
                 ("--events", capture, "--events", alias),
                 ("--events", capture, "--runs", 2)):
        process, receipt = run_benchmark(tmp_path, *args)
        assert process.returncode == 2
        assert receipt is None


def test_capture_hardlink_cannot_be_used_as_output(tmp_path):
    capture = write_capture(tmp_path / "first.json", 200, 500)
    before = capture.read_bytes()
    (tmp_path / "receipt.json").hardlink_to(capture)

    process, _ = run_benchmark(tmp_path, "--events", capture)

    assert process.returncode == 2
    assert capture.read_bytes() == before
