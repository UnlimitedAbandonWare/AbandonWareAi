# -*- coding: utf-8 -*-
"""Temporary-fixture tests for scripts/dauto_report_check.py."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_name("dauto_report_check.py")
REQUIRED_KEYS = (
    "lane",
    "root",
    "verdict",
    "protected",
    "recover",
    "merge",
    "quarantine",
    "hold",
    "counts",
    "evidence",
)
VERDICTS = ("protect", "recover", "merge", "quarantine", "hold")


def make_report(verdict="hold"):
    return {
        "lane": "fixture-lane",
        "root": "fixture-root",
        "verdict": verdict,
        "protected": [],
        "recover": [],
        "merge": [],
        "quarantine": [],
        "hold": [],
        "counts": {"files": 0, "script_files_opened": 0},
        "evidence": {"sampled": False},
    }


def valid_quarantine_row():
    return {
        "path": "fixture-cache/old.log",
        "why": "unreferenced residue",
        "refs": 0,
        "evidence": "fixture inventory observed zero references",
    }


def write_json(tmp: Path, name: str, data) -> Path:
    path = tmp / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def run_checker(*paths: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *[str(path) for path in paths]],
        capture_output=True,
        text=True,
    )


def main() -> int:
    failures = []
    checks = 0

    def expect_exit(label: str, paths, want: int) -> None:
        nonlocal checks
        checks += 1
        if not isinstance(paths, (list, tuple)):
            paths = [paths]
        proc = run_checker(*paths)
        if proc.returncode != want:
            stdout = proc.stdout.strip().replace("\n", " | ")[:240]
            stderr = proc.stderr.strip().replace("\n", " | ")[:240]
            failures.append(
                f"{label}: want exit {want}, got {proc.returncode}; "
                f"stdout={stdout!r}; stderr={stderr!r}"
            )

    if not SCRIPT.exists():
        print(f"FAIL: missing {SCRIPT}")
        return 1

    with tempfile.TemporaryDirectory(prefix="dauto-report-check-") as temp_dir:
        tmp = Path(temp_dir)

        for verdict in VERDICTS:
            path = write_json(tmp, f"valid-{verdict}.json", make_report(verdict))
            expect_exit(f"valid verdict {verdict}", path, 0)

        quarantined = make_report("quarantine")
        quarantined["quarantine"] = [valid_quarantine_row()]
        valid_quarantine = write_json(tmp, "valid-quarantine.json", quarantined)
        expect_exit("valid quarantine row", valid_quarantine, 0)

        for key in REQUIRED_KEYS:
            bad = make_report()
            bad.pop(key)
            path = write_json(tmp, f"missing-{key}.json", bad)
            expect_exit(f"missing required key {key}", path, 2)

        bad_verdict = make_report("delete")
        path = write_json(tmp, "bad-verdict.json", bad_verdict)
        expect_exit("verdict outside allowed set", path, 2)

        malformed = tmp / "malformed.json"
        malformed.write_text('{"lane": ', encoding="utf-8")
        expect_exit("malformed JSON", malformed, 2)

        expect_exit("missing file", tmp / "missing.json", 2)

        scalar = tmp / "scalar.json"
        scalar.write_text("[]", encoding="utf-8")
        expect_exit("top-level JSON array", scalar, 2)

        bad_counts_shape = make_report()
        bad_counts_shape["counts"] = []
        path = write_json(tmp, "bad-counts-shape.json", bad_counts_shape)
        expect_exit("counts not an object", path, 2)

        bad_counts_value = make_report()
        bad_counts_value["counts"] = {"files": "0"}
        path = write_json(tmp, "bad-counts-value.json", bad_counts_value)
        expect_exit("counts string value", path, 2)

        bad_counts_bool = make_report()
        bad_counts_bool["counts"] = {"files": True}
        path = write_json(tmp, "bad-counts-bool.json", bad_counts_bool)
        expect_exit("counts boolean value", path, 2)

        bad_evidence = make_report()
        bad_evidence["evidence"] = "not an object"
        path = write_json(tmp, "bad-evidence.json", bad_evidence)
        expect_exit("evidence not an object", path, 2)

        bad_class_shape = make_report()
        bad_class_shape["hold"] = {}
        path = write_json(tmp, "bad-class-shape.json", bad_class_shape)
        expect_exit("class key not a list", path, 2)

        bad_row_shape = make_report()
        bad_row_shape["quarantine"] = ["not-a-row"]
        path = write_json(tmp, "bad-row-shape.json", bad_row_shape)
        expect_exit("quarantine row not an object", path, 2)

        def bad_quarantine_case(label: str, mutate) -> None:
            row = valid_quarantine_row()
            mutate(row)
            bad = make_report("quarantine")
            bad["quarantine"] = [row]
            path = write_json(tmp, f"{label}.json", bad)
            expect_exit(label, path, 2)

        bad_quarantine_case("quarantine-missing-evidence", lambda row: row.pop("evidence"))
        bad_quarantine_case("quarantine-empty-evidence", lambda row: row.update(evidence=" "))
        bad_quarantine_case("quarantine-missing-path", lambda row: row.pop("path"))
        bad_quarantine_case("quarantine-missing-why", lambda row: row.pop("why"))
        bad_quarantine_case("quarantine-missing-refs", lambda row: row.pop("refs"))
        bad_quarantine_case("quarantine-nonzero-refs", lambda row: row.update(refs=1))
        bad_quarantine_case("quarantine-boolean-refs", lambda row: row.update(refs=False))

        valid_a = write_json(tmp, "multi-valid-a.json", make_report("hold"))
        valid_b = write_json(tmp, "multi-valid-b.json", quarantined)
        expect_exit("multiple valid reports", [valid_a, valid_b], 0)

        invalid_b = make_report("invalid")
        invalid_b = write_json(tmp, "multi-invalid-b.json", invalid_b)
        expect_exit("one invalid report among many", [valid_a, invalid_b], 2)

    if failures:
        print("FAIL:")
        for failure in failures:
            print(" -", failure)
        return 1
    print(f"PASS ({checks} checks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
