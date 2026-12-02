"""Build the re-got judge graph from immediate child probe directories."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


# Same vocabulary as proc-toolkit/_shared/schema.py. Its result.json validator
# targets a different interface, so probe validation stays local to this lane.
ERROR_CLASSES = ("crash", "zombie", "timeout", "permission", "schema")
SUSPECT_FIELDS = ("pid", "port", "name", "score", "reason")
PROBE_FIELDS = ("probe", "ok", "error_class", "suspects", "evidence", "meta")


def _valid_suspect(value: object) -> bool:
    if not isinstance(value, dict) or not all(k in value for k in SUSPECT_FIELDS):
        return False
    if any(value[k] is not None and type(value[k]) is not int for k in ("pid", "port")):
        return False
    if value["name"] is not None and not isinstance(value["name"], str):
        return False
    score = value["score"]
    return (type(score) in (int, float) and 0 <= score <= 1
            and isinstance(value["reason"], str))


def _read_probe(path: Path) -> tuple[str | None, list[dict]]:
    """Keep usable suspects, but mark any unreadable/malformed probe as schema."""
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError, RecursionError):
        return "schema", []
    if not isinstance(value, dict):
        return "schema", []

    klass = value.get("error_class")
    evidence = value.get("evidence")
    meta = value.get("meta")
    valid = (all(k in value for k in PROBE_FIELDS)
             and isinstance(value.get("probe"), str) and bool(value["probe"])
             and type(value.get("ok")) is bool
             and klass in (None, *ERROR_CLASSES)
             and isinstance(evidence, list)
             and all(isinstance(item, str) for item in evidence)
             and isinstance(meta, dict)
             and type(meta.get("elapsed_ms")) is int
             and isinstance(meta.get("source"), str))

    records = value.get("suspects")
    suspects = []
    if not isinstance(records, list):
        valid = False
    else:
        for record in records:
            if _valid_suspect(record):
                suspects.append({key: record[key] for key in SUSPECT_FIELDS})
            else:
                valid = False
    return (klass if valid else "schema"), suspects


def build_graph(probes_dir: str | Path, attempt: int = 0,
                run_id: str | None = None) -> dict:
    """Aggregate every <probes_dir>/<probe>/probe.json, without running probes."""
    probes_dir = Path(probes_dir).resolve()
    if not probes_dir.is_dir():
        raise NotADirectoryError("probes directory is unavailable")
    probe_nodes = []
    suspect_scores: dict[str, float] = {}
    links: set[tuple[str, str]] = set()
    classes: set[str] = set()

    for folder in sorted(probes_dir.iterdir(), key=lambda item: item.name):
        if not folder.is_dir():
            continue
        klass, suspects = _read_probe(folder / "probe.json")
        # The containing directory also provides a stable name for bad files.
        probe_id = "probe:" + folder.name
        probe_nodes.append({"id": probe_id, "kind": "probe",
                            "error_class": klass, "suspects": suspects})
        if klass is not None:
            classes.add(klass)
        for suspect in suspects:
            identity = suspect["pid"]
            if identity is None:
                identity = suspect["port"]
            if identity is None:
                continue
            suspect_id = "suspect:" + str(identity)
            score = float(suspect["score"])
            suspect_scores[suspect_id] = max(suspect_scores.get(suspect_id, 0.0), score)
            links.add((probe_id, suspect_id))

    suspect_nodes = [{"id": key, "kind": "suspect", "score": suspect_scores[key]}
                     for key in sorted(suspect_scores)]
    return {"run_id": probes_dir.name if run_id is None else run_id,
            "attempt": attempt,
            "nodes": probe_nodes + suspect_nodes,
            "edges": [{"from": source, "to": target, "rel": "implicates"}
                      for source, target in sorted(links)],
            "classes": [klass for klass in ERROR_CLASSES if klass in classes]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--probes", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--attempt", type=int, default=0)
    parser.add_argument("--run-id", default=None)
    args = parser.parse_args(argv)
    try:
        result = build_graph(args.probes, attempt=args.attempt, run_id=args.run_id)
        output = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(output, encoding="utf-8")
    except (OSError, ValueError):
        print("graph: unable to read probes directory or write graph output", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
