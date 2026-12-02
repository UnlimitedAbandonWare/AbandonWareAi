"""Pure break-gate decisions and a JSON-file CLI; no executor dependencies."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys


PRIORITY = ("permission", "crash", "zombie", "timeout", "schema")
SEVERITY = {"crash": 0.9, "zombie": 0.8, "permission": 0.7, "timeout": 0.5, "schema": 0.3}
EXIT_CODES = {"PASS": 0, "RETRY": 2, "PROMOTE": 3, "ABANDON": 4}


def _nonnegative_integer(value: object, field: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{field}_must_be_nonnegative_integer")
    return value


def _score(value: object) -> float:
    if type(value) not in (int, float) or not 0 <= value <= 1 or not math.isfinite(value):
        raise ValueError("suspect_score_must_be_finite_number_in_unit_interval")
    return float(value)


def _max_suspect_score(nodes: object) -> float:
    if not isinstance(nodes, list):
        raise ValueError("nodes_must_be_array")
    maximum = 0.0
    for node in nodes:
        if not isinstance(node, dict):
            raise ValueError("node_must_be_object")
        if node.get("kind") == "suspect":
            maximum = max(maximum, _score(node.get("score", 0.0)))
        suspects = node.get("suspects", [])
        if not isinstance(suspects, list):
            raise ValueError("suspects_must_be_array")
        for suspect in suspects:
            if not isinstance(suspect, dict):
                raise ValueError("suspect_must_be_object")
            maximum = max(maximum, _score(suspect.get("score", 0.0)))
    return maximum


def decide(graph: dict, max_retry=1) -> dict:
    """Return the contract verdict without mutation, file I/O, or execution.

    The graph's classes array determines priority. The highest suspect score
    across probe records and suspect nodes is weighted by the primary class.
    Missing optional decision inputs default to an empty graph at attempt zero;
    invalid supplied inputs raise ValueError. No suspects means score zero.
    """
    if not isinstance(graph, dict):
        raise ValueError("graph_must_be_object")
    max_retry = _nonnegative_integer(max_retry, "max_retry")
    attempt = _nonnegative_integer(graph.get("attempt", 0), "attempt")
    classes = graph.get("classes", [])
    if not isinstance(classes, list) or any(
        not isinstance(klass, str) or klass not in SEVERITY for klass in classes
    ):
        raise ValueError("classes_must_be_array_of_known_error_classes")
    maximum = _max_suspect_score(graph.get("nodes", []))
    ordered = [klass for klass in PRIORITY if klass in classes]
    primary = ordered[0] if ordered else None

    if primary is None:
        verdict, executor, why = "PASS", "none", "No error classes detected."
    elif primary == "permission":
        verdict, executor = "ABANDON", "human"
        why = "Permission failures require human action; never retry 401/403/429 or access denied."
    elif primary in ("crash", "zombie"):
        verdict, executor = "PROMOTE", "codex-sol61"
        why = "Crash or zombie evidence requires SOL 6.1 confirmation."
    elif attempt < max_retry:
        verdict, executor = "RETRY", "none"
        why = f"Retry permitted for {primary}: attempt {attempt} < max_retry {max_retry}."
    elif primary == "timeout":
        verdict, executor = "PROMOTE", "codex-sol61"
        why = "Timeout retry budget exhausted; request SOL 6.1 confirmation."
    else:
        verdict, executor = "ABANDON", "human"
        why = "Schema retry budget exhausted; human action required."

    reasons = (["Class priority: " + " > ".join(ordered) + "."] if ordered else [])
    reasons.append(why)
    return {
        "verdict": verdict,
        "score": 1.0 if primary is None else maximum * SEVERITY[primary],
        "reasons": reasons,
        "primary_class": primary,
        "next": {"executor": executor, "why": why},
    }


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        # Argument errors must not masquerade as the RETRY exit code (2).
        raise ValueError("invalid_arguments")


def main(argv=None) -> int:
    parser = _ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--graph", required=True, help="Input graph JSON file")
    parser.add_argument("--out", required=True, help="Output verdict JSON file")
    parser.add_argument("--max-retry", type=int, default=1)
    args = argparse.Namespace(graph=None, out=None, max_retry=1)
    try:
        parser.parse_args(argv, namespace=args)
        try:
            graph = json.loads(Path(args.graph).read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError):
            raise ValueError("graph_unreadable") from None
        except json.JSONDecodeError:
            raise ValueError("graph_invalid_json") from None
        result = decide(graph, args.max_retry)
        exit_code = EXIT_CODES[result["verdict"]]
    except ValueError as exc:
        result = {"verdict": None, "error": str(exc)}
        exit_code = 1
    except Exception:
        result = {"verdict": None, "error": "judge_internal_error"}
        exit_code = 1

    try:
        if args.out is None:
            sys.stderr.write(json.dumps(result, allow_nan=False) + "\n")
        else:
            output = Path(args.out)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    except Exception:
        sys.stderr.write('{"verdict":null,"error":"verdict_write_failed"}\n')
        return 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
