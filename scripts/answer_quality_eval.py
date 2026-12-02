"""Offline synthetic answer-quality CLI.

python -X utf8 -B scripts/answer_quality_eval.py validate --dataset <jsonl> --manifest <json>
Exit 0 verified, 1 quality failure/regression, 2 invalid input, 4 incomplete, 5 live HOLD.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.answer_quality import core, jev_adapter, runs

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "docs/evaluation/answer-quality"
OUTPUT_ROOT = ROOT / "output/answer-quality"


def _source_identity() -> str:
    paths = [Path(__file__), *sorted((ROOT / 'scripts/answer_quality').glob('*.py')),
             ROOT / 'main/resources/static/assets/display/display-focus.js',
             ROOT / 'main/resources/static/assets/display/display-focus-flow.js',
             ROOT / 'main/resources/static/assets/display/meta/index.html']
    return core.digest({str(path.relative_to(ROOT)).replace('\\', '/'): runs.file_hash(path) for path in paths})


def _validate(args: argparse.Namespace) -> tuple[int, dict]:
    inputs = runs.load_inputs(Path(args.dataset), Path(args.manifest))
    return 0, {"caseCount": len(inputs["cases"]), "observationCount": inputs["manifest"]["observationCount"],
               "datasetHash": inputs["datasetHash"], "status": "VALIDATED"}


def _score(args: argparse.Namespace) -> tuple[int, dict]:
    inputs = runs.load_inputs(Path(args.dataset), Path(args.manifest))
    receipts = {}
    if args.judge_mode == "replay":
        core.require(bool(args.replay_run), "replay_run_required")
        original = runs.read_run(Path(args.replay_run))
        receipts = {row["caseId"] + ':' + row["candidateId"]: row["receipt"] for row in original["rows"]}
    core.require(core.ID.fullmatch(args.run) is not None, "invalid_run_id")
    result = runs.score_cases(inputs, args.candidate, {"mode": args.judge_mode, "runId": args.run,
                              "sourceIdentity": _source_identity(), "receipts": receipts})
    out = Path(args.out) if args.out else OUTPUT_ROOT / args.run
    core.require(out.resolve().name == args.run, "run_path_mismatch")
    runs.write_run(result, out, OUTPUT_ROOT)
    return result["exitCode"], {"runId": args.run, "output": str(out.resolve()),
                                "judgeMode": args.judge_mode, "summary": result["summary"]}


def _compare(args: argparse.Namespace) -> tuple[int, dict]:
    result = runs.compare_runs(runs.read_run(Path(args.baseline)), runs.read_run(Path(args.candidate)))
    result["runId"] = Path(args.out).name
    runs.write_run(result, Path(args.out), OUTPUT_ROOT)
    return result["exitCode"], {key: result[key] for key in
                              ("runId", "pairs", "wins", "losses", "ties", "incomplete", "meanDelta", "exitCode")}


def _verify(args: argparse.Namespace) -> tuple[int, dict]:
    result = runs.read_run(Path(args.run_dir))
    expectations = core.read_json(Path(args.expectations))
    if result["kind"] == "score":
        expected = expectations[result["candidateId"]]
        for key in ("rows", "objectiveFailures", "semanticMean", "semanticCoverage", "metricStates",
                    "qualityFailures", "qualityReviews", "requiredWeightSum", "objectiveRequired"):
            core.require(result["summary"][key] == expected[key], "expected_count_mismatch")
        core.require(result["exitCode"] == expected["scoreExit"], "expected_exit_mismatch")
    else:
        expected = expectations["compare"]
        for key in ("pairs", "wins", "losses", "ties"):
            core.require(result[key] == expected[key], "expected_comparison_mismatch")
        core.require(result["exitCode"] == expected["exit"], "expected_exit_mismatch")
    return 0, {"status": "EXPECTED_RESULTS_VERIFIED", "runId": result["runId"],
               "qualityExit": result["exitCode"], "deviceObserved": False}


def _verify_source(args: argparse.Namespace) -> tuple[int, dict]:
    preimage = core.read_json(Path(args.baseline))
    allowed = core.read_json(Path(args.allowed_manifest))
    core.require(isinstance(preimage.get("files"), dict) and bool(preimage["files"]), "missing_preimage")
    core.require(allowed.get("schemaVersion") == "demo1.answer-quality.allowed-files.v1", "allowed_manifest_schema")
    changed = []
    for relative, expected in preimage["files"].items():
        path = ROOT / relative
        core.require(path.resolve().is_relative_to(ROOT), "source_path_escape")
        current = runs.file_hash(path) if path.is_file() else None
        if current != expected and relative not in allowed["allowedFiles"]:
            changed.append(relative)
    return (1 if changed else 0), {"status": "SOURCE_DRIFT" if changed else "PINNED_SOURCE_PRESERVED",
                                  "checked": len(preimage["files"]), "changedPaths": changed}


def parser() -> argparse.ArgumentParser:
    """Declare one CLI with bounded offline commands and an explicit live HOLD."""
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)
    for name in ("validate", "score"):
        sub = commands.add_parser(name)
        sub.add_argument("--dataset", default=str(FIXTURES / 'cases.synthetic.jsonl'))
        sub.add_argument("--manifest", default=str(FIXTURES / 'dataset.manifest.json'))
        if name == "score":
            sub.add_argument("--judge-mode", choices=("mock", "replay"), default="mock")
            sub.add_argument("--candidate", required=True)
            sub.add_argument("--run", required=True)
            sub.add_argument("--out")
            sub.add_argument("--replay-run")
    sub = commands.add_parser("compare")
    for name in ("baseline", "candidate", "out"):
        sub.add_argument('--' + name, required=True)
    for name in ("report", "verify-run"):
        sub = commands.add_parser(name)
        sub.add_argument("--run-dir", required=True)
        if name == "verify-run":
            sub.add_argument("--expectations", default=str(FIXTURES / 'expected-runs.json'))
    sub = commands.add_parser("verify-source")
    sub.add_argument("--baseline", required=True)
    sub.add_argument("--allowed-manifest", required=True)
    sub = commands.add_parser("judge")
    sub.add_argument("--mode", choices=("live",), required=True)
    sub.add_argument("--spec")
    return root


def main(argv: list[str] | None = None) -> int:
    """Execute a selected boundary and emit only sanitized machine-readable status."""
    args = parser().parse_args(argv)
    try:
        handlers = {"validate": _validate, "score": _score, "compare": _compare,
                    "verify-run": _verify, "verify-source": _verify_source}
        if args.command == "judge":
            code, output = 5, jev_adapter.evaluate("live", {}, [])
        elif args.command == "report":
            folder = Path(args.run_dir)
            if (folder / 'browser-result.json').is_file():
                core.require(folder.resolve().parent == OUTPUT_ROOT.resolve(), 'output_escape')
                runs.browser_report(folder)
            else:
                runs.read_run(folder)
            code, output = 0, {"status": "REPORT_BYTES_VERIFIED", "browserOpened": False,
                               "report": str((Path(args.run_dir) / 'report.html').resolve())}
        else:
            code, output = handlers[args.command](args)
    except (core.ContractError, OSError, KeyError, TypeError, ValueError) as exc:
        code = 2
        output = {"status": "INVALID_INPUT", "reasonCode": str(exc) if isinstance(exc, core.ContractError)
                  else "input_io_or_schema_error"}
    print(json.dumps(dict(output, schemaVersion="demo1.answer-quality.cli.v1", exitCode=code),
                     ensure_ascii=False, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
