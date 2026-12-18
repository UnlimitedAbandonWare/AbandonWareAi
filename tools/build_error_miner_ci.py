"""CI policy around the strict tools/build_error_miner.py scan command."""
import argparse
from collections import Counter
import csv
import json
import os
from pathlib import Path
import tempfile
from zipfile import BadZipFile

import build_error_miner as miner


LOGS = Path("build-logs")
REPORT = "ci_build_error_report"


class ReportFailure(Exception):
    """Only fixed, non-sensitive reasons can be printed in Actions."""


def append_line(variable: str, line: str) -> None:
    with open(os.environ[variable], "a", encoding="utf-8") as stream:
        print(line, file=stream)


def has_inputs() -> bool:
    # Never follow a checkout symlink to a file outside the supplied logs.
    if LOGS.is_symlink() or (LOGS.exists() and not LOGS.is_dir()):
        raise ReportFailure("invalid log directory")
    return bool(miner.collect_inputs([str(LOGS)], strict=True))


def scan(source: Path, directory: Path, marker: str = "") -> None:
    base = directory / REPORT
    if miner.main(["scan", "--in", str(source), "--out", str(base)], strict=True) != 0:
        raise ReportFailure("miner failed")
    reports = {}
    for ext in ("json", "csv", "ndjson", "md"):
        path = base.with_suffix("." + ext)
        if path.is_symlink() or not path.is_file():
            raise ReportFailure(f"missing {ext} report")
        text = path.read_text(encoding="utf-8")
        if miner.SECRET_FRAGMENT_RE.search(text) or (marker and marker in text):
            raise ReportFailure(f"unsafe {ext} report")
        if not text.strip() and ext != "ndjson":
            raise ReportFailure(f"empty {ext} report")
        reports[ext] = text

    data = json.loads(reports["json"])
    counts = Counter()
    markdown = reports["md"]
    for scope, name, hits in miner.report_sources(data):
        if f"## {scope.upper()}: {name}\n" not in markdown:
            raise ReportFailure("missing Markdown source")
        for code, hit in hits.items():
            counts[code] += hit["count"]
    summary = {row["code"]: row["count"] for row in data["summary"]}
    if len(summary) != len(data["summary"]) or summary != dict(counts):
        raise ReportFailure("inconsistent JSON summary")
    rows = [[code, str(count)] for code, count in summary.items()]
    if list(csv.reader(reports["csv"].splitlines())) != [["code", "count"], *rows]:
        raise ReportFailure("inconsistent CSV summary")
    if "\n---\n" not in markdown or any(f"- **{code}**: {count}\n" not in markdown for code, count in rows):
        raise ReportFailure("inconsistent Markdown summary")
    records = [json.loads(line) for line in reports["ndjson"].split("\n") if line]
    if records != list(miner.report_examples(data)):
        raise ReportFailure("inconsistent NDJSON examples")
    if marker and (counts != {"JavacCannotFindSymbol": 1} or "<secret>" not in reports["ndjson"]):
        raise ReportFailure("self-test failed")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("self-test", "detect", "mine"))
    action = parser.parse_args().action
    if action == "self-test":
        with tempfile.TemporaryDirectory() as temp:
            marker = "Z" * 24
            sample = Path(temp) / "sample.log"
            sample.write_text("error: cannot find symbol\ntoken=" + marker, encoding="utf-8")
            scan(sample, Path(temp), marker)
    elif action == "detect":
        available = has_inputs()
        if not available:
            append_line("GITHUB_STEP_SUMMARY",
                        "Miner self-test passed. Real analysis and upload skipped: no matching build-logs inputs.")
        append_line("GITHUB_OUTPUT", f"available={str(available).lower()}")
    else:
        # After detection the input is required. A race or failed producer must fail the step.
        if not has_inputs():
            raise ReportFailure("required logs unavailable")
        directory = Path(tempfile.mkdtemp(prefix="miner-", dir=os.environ["RUNNER_TEMP"]))
        scan(LOGS, directory)
        append_line("GITHUB_OUTPUT", f"report_dir={directory}")


if __name__ == "__main__":
    try:
        main()
    except ReportFailure as failure:
        raise SystemExit(f"build-error-miner-ci: {failure}") from None
    except (OSError, ValueError, KeyError, TypeError, BadZipFile) as failure:
        # A filesystem exception may contain a sensitive source name.
        raise SystemExit(f"build-error-miner-ci: {type(failure).__name__}") from None
