"""Run the four-surface browser measurements and write bounded local receipts."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from pathlib import Path

from campaign_core import execute_sample, live_entrypoints, monitor, utc, write_json
from campaign_report import (
    config_for_run as _config_for_run,
    metrics,
    offsets,
    report_for as _report_for,
)

ROOT = Path(__file__).resolve().parents[4]
SCRIPTS = Path(__file__).resolve().parent
OUTPUT = ROOT / "var" / "browser-quality"
CONFIG = "configs/codex-browser-agent-suites.json"
FINAL_SAMPLE_RESERVE = 120
SURFACES = {
    "chat": "/chat",
    "meta": "/assets/display/meta/index.html",
    "g2": "/assets/g2-display/index.html",
    "dabark": "/assets/dabark/index.html",
}
LAYERS = {
    "chat": "fixture_browser",
    "search": "fixture_search",
    "meta": "fixture_browser",
    "g2": "fixture_browser",
    "dabark": "fixture_browser",
}
EXPECTED_CHECKS = {
    "search": {
        "search-form-navigated", "answer-supported-by-current-source", "stale-source-rejected",
        "unsupported-claim-rejected", "isolated-no-page-errors",
    },
    "g2": {
        "answer-retains-day-and-time", "first-page-both-eyes", "keyboard-pages-both-eyes",
        "back-clears-answer", "one-fixture-send", "isolated-no-page-errors",
    },
}
MEASUREMENT_INPUTS = (
    SCRIPTS / "campaign.py", SCRIPTS / "campaign_core.py", SCRIPTS / "campaign_report.py",
    SCRIPTS / "observe.cjs",
    ROOT / "scripts/codex_browser_agent.js", ROOT / "scripts/chat_ui_browser_fault_fixture.js",
    ROOT / "scripts/mrbd_focus_browser.cjs", ROOT / "scripts/mrbd_visual_gate.cjs",
    ROOT / "scripts/dabark_voice_browser_tests.cjs",
)


def input_hashes(config: Path) -> dict:
    return {str(file.relative_to(ROOT)): hashlib.sha256(file.read_bytes()).hexdigest()
            for file in (*MEASUREMENT_INPUTS, config)}


def config_for_run(run: Path) -> Path:
    return _config_for_run(ROOT, CONFIG, run, write_json, input_hashes)


def report_for(group: str, expected: int, code: int, output: str, *,
               chat_run: str | None = None, chat_evidence: Path | None = None) -> dict:
    return _report_for(group, expected, code, output, ROOT, LAYERS, EXPECTED_CHECKS,
                       chat_run=chat_run, chat_evidence=chat_evidence)


def sample(run: Path, config: Path, seq: int, planned: int) -> dict:
    return execute_sample(ROOT, SCRIPTS, run, config, seq, planned, EXPECTED_CHECKS, report_for)


def campaign(args: argparse.Namespace) -> int:
    run = OUTPUT / args.run
    run.mkdir(parents=True, exist_ok=False)
    config = config_for_run(run)
    pinned = json.loads((run / "inputs.json").read_text(encoding="utf-8"))["measurementShas"]
    start, started_at = time.monotonic(), utc()
    duration = args.minutes * 60
    samples = []
    live = live_entrypoints(SURFACES) if args.live_entrypoints else {"status": "NOT_RUN"}
    write_json(run / "entrypoints.json", live)
    for seq, planned in enumerate(offsets(duration, args.interval_min * 60), start=1):
        monitor(run, samples, planned, start)
        if input_hashes(config) != pinned:
            break
        offset = round(time.monotonic() - start, 3)
        write_json(run / "heartbeat.json", {"at": utc(), "elapsedSec": offset,
                   "samplesComplete": len(samples), "startedSample": seq})
        row = sample(run, config, seq, planned)
        samples.append({**row, "actualStartOffsetSec": offset})
        if input_hashes(config) != pinned:
            break
    if input_hashes(config) != pinned or len(samples) != len(offsets(duration, args.interval_min * 60)):
        write_json(run / "report.json", {"runnerVerdict": "PARTIAL", "reason": "measurement_input_drift",
                   "requestedSec": duration, "elapsedSec": round(time.monotonic() - start, 3),
                   "durationMet": False, "samples": samples})
        write_json(run / "heartbeat.json", {"at": utc(), "samplesComplete": len(samples), "state": "INPUT_DRIFT"})
        print(json.dumps({"runnerVerdict": "PARTIAL", "reason": "measurement_input_drift"}))
        return 1
    monitor(run, samples, duration, start)
    elapsed = time.monotonic() - start
    passed = all(row["status"] == "PASS" for sample_row in samples
                 for row in sample_row["results"].values())
    result = {"schema": "demo1.browser-quality.v1", "runnerVerdict": "PASS" if passed else "PARTIAL",
              "startedAt": started_at, "endedAt": utc(), "requestedSec": duration,
              "elapsedSec": round(elapsed, 3), "durationMet": elapsed >= duration,
              "samples": samples, "liveEntrypoints": live, "liveModel": "NOT_RUN",
              "officialSimulators": "NOT_RUN", "physicalDevices": "NOT_RUN"}
    write_json(run / "report.json", result)
    write_json(run / "heartbeat.json", {"at": utc(), "elapsedSec": result["elapsedSec"],
               "samplesComplete": len(samples), "state": "ENDED"})
    print(json.dumps({"report": str(run / "report.json"), "runnerVerdict": result["runnerVerdict"],
                      "durationMet": result["durationMet"]}))
    return 0 if passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, help="unused local output directory name")
    parser.add_argument("--minutes", type=int, default=0)
    parser.add_argument("--interval-min", type=int, default=30)
    parser.add_argument("--live-entrypoints", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,50}", args.run):
        parser.error("invalid run id")
    if not 0 <= args.minutes <= 120 or not 3 <= args.interval_min <= 120:
        parser.error("minutes 0..120 and interval 3..120 required")
    return campaign(args)


if __name__ == "__main__":
    raise SystemExit(main())
