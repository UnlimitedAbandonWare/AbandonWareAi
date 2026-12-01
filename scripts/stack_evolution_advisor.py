"""Offline multi-stack role advisor for demo-1 work planning.

The advisor is read-only and deterministic.  It chooses among the existing
Java Spring core, Python eval/data/worker, and Node.js/Next.js UI/stream
lanes, then keeps the incumbent unless a cross-stack candidate is explicitly
proposed.  Candidates are never promoted here: they receive a benchmark gate
that includes IPC/HTTP hop latency, operational-complexity penalty, quality
parity, and a rollback path.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

SCHEMA = "awx.stack-evolution-advisory.v1"
MATRIX_SCHEMA = "awx.stack-role-matrix.v1"
MATRIX_REL = Path("configs") / "stack-role-matrix.json"
MAX_MATRIX_BYTES = 1024 * 1024

ADOPTION_KINDS = {
    "text-request",
    "new-dependency",
    "new-marker",
    "pinned-version",
    "prior-held-proposal",
}
CHANGE_RE = re.compile(
    r"(?:\bmigrat\w*\b|\breplac\w*\b|\brewrit\w*\b|\bintroduc\w*\b|"
    r"\badopt\w*\b|\bmove\b|\bswitch\b|"
    r"\bnew\s+(?:runtime|service|server|framework)\b|"
    r"\badd\s+(?:a\s+)?(?:new\s+)?(?:runtime|service|server|framework)\b|"
    r"전환|이전|재작성|도입|교체|바꿔|새\s*(?:런타임|서버|프레임워크))",
    re.I,
)


class MatrixError(ValueError):
    """Raised when the stack-role matrix is absent or structurally invalid."""


def _validate_matrix(data):
    if not isinstance(data, dict) or data.get("schemaVersion") != MATRIX_SCHEMA:
        raise MatrixError("matrix-schema")
    if not isinstance(data.get("incumbent"), dict) or not data["incumbent"].get("stack"):
        raise MatrixError("matrix-incumbent")
    if not isinstance(data.get("crossStackChecks"), dict):
        raise MatrixError("matrix-cross-checks")
    if not isinstance(data.get("promotionGate"), dict):
        raise MatrixError("matrix-promotion-gate")
    rows = data.get("roleMatrix")
    if not isinstance(rows, list) or not rows:
        raise MatrixError("matrix-roles")
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("id"), str) or
                not isinstance(row.get("stack"), str) or not isinstance(row.get("role"), str) or
                not isinstance(row.get("signals"), dict)):
            raise MatrixError("matrix-roles")
    return data


def _read_matrix(root):
    path = Path(root).resolve() / MATRIX_REL
    try:
        raw = path.read_bytes()
        if len(raw) > MAX_MATRIX_BYTES:
            raise MatrixError("matrix-too-large")
        text = raw.decode("utf-8-sig")
    except (OSError, UnicodeError):
        raise MatrixError("matrix-unreadable") from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        raise MatrixError("matrix-invalid-json") from None
    return _validate_matrix(data), hashlib.sha256(raw).hexdigest()


def load_matrix(root):
    """Load and validate configs/stack-role-matrix.json below *root*."""
    return _read_matrix(root)[0]


def _norm(text):
    return " ".join(str(text or "").casefold().split())


def _keyword_hit(text, keyword):
    needle = _norm(keyword)
    if not needle:
        return False
    if re.fullmatch(r"[a-z0-9_+-]{1,3}", needle):
        return re.search(r"(?<![a-z0-9_])" + re.escape(needle) + r"(?![a-z0-9_])", text) is not None
    return needle in text


def _hits(text, values):
    seen = set()
    out = []
    for value in values or []:
        if isinstance(value, str) and _keyword_hit(text, value) and value not in seen:
            out.append(value)
            seen.add(value)
    return out


def _lanes(execution_lanes):
    if not isinstance(execution_lanes, list):
        return []
    return [row for row in execution_lanes if isinstance(row, dict) and row.get("id")]


def _incumbent_role(matrix):
    incumbent = matrix["incumbent"]["stack"]
    rows = matrix["roleMatrix"]
    return next((row for row in rows if row.get("default") and row["stack"] == incumbent),
                next((row for row in rows if row["stack"] == incumbent), rows[0]))


def _score_roles(matrix, text, lanes):
    lane_ids = {row.get("id") for row in lanes}
    scored = []
    for index, role in enumerate(matrix["roleMatrix"]):
        signals = role.get("signals") or {}
        keyword_hits = _hits(text, signals.get("keywords"))
        alias_hits = _hits(text, signals.get("stackAliases"))
        usefor_hits = _hits(text, role.get("useFor"))
        lane_hits = [lane for lane in signals.get("laneIds", []) if lane in lane_ids]
        score = len(keyword_hits) + len(usefor_hits) + 2 * len(alias_hits) + 3 * len(lane_hits)
        scored.append({
            "index": index,
            "role": role,
            "score": score,
            "signals": ([f"keyword:{item}" for item in keyword_hits] +
                        [f"stack:{item}" for item in alias_hits] +
                        [f"use:{item}" for item in usefor_hits] +
                        [f"lane:{item}" for item in lane_hits]),
        })
    positive = [row for row in scored if row["score"] > 0]
    positive.sort(key=lambda row: (-row["score"], row["index"]))
    if positive:
        return positive
    incumbent = next(row for row in scored if row["role"] is _incumbent_role(matrix))
    incumbent = dict(incumbent)
    incumbent["signals"] = ["default:incumbent"]
    return [incumbent]


def _alias_map(matrix):
    aliases = {}
    for role in matrix["roleMatrix"]:
        values = [role["stack"], *(role.get("adoptionTechAliases") or []),
                  *((role.get("signals") or {}).get("stackAliases") or [])]
        for value in values:
            if isinstance(value, str):
                aliases[_norm(value)] = role["stack"]
    return aliases


def _canonical_stack_order(matrix):
    return {row["stack"]: index for index, row in enumerate(matrix["roleMatrix"])}


def _candidate_stacks_from_findings(matrix, stack_fit):
    aliases = _alias_map(matrix)
    found = set()
    findings = stack_fit.get("findings") if isinstance(stack_fit, dict) else []
    if not isinstance(findings, list):
        findings = []
    for finding in findings:
        if not isinstance(finding, dict):
            continue
        if finding.get("kind") not in ADOPTION_KINDS:
            continue
        tech = _norm(finding.get("tech"))
        if tech in aliases:
            found.add(aliases[tech])
    order = _canonical_stack_order(matrix)
    return sorted(found, key=lambda stack: (order.get(stack, 999), stack))


def _mentions_known_stack(text, matrix):
    aliases = _alias_map(matrix)
    return {stack for alias, stack in aliases.items() if _keyword_hit(text, alias)}


def _runtime_change_requested(text, matrix, candidate_stacks):
    if candidate_stacks:
        return True
    if not CHANGE_RE.search(text):
        return False
    return bool(_mentions_known_stack(text, matrix) or re.search(
        r"runtime|service|server|framework|런타임|서버|프레임워크", text, re.I))


def _lane_fit(matrix, lanes):
    out = []
    for lane in lanes:
        lane_id = lane.get("id")
        language = _norm(lane.get("language"))
        matched = None
        for role in matrix["roleMatrix"]:
            signals = role.get("signals") or {}
            if lane_id in (signals.get("laneIds") or []):
                matched = role
                break
            aliases = {_norm(item) for item in signals.get("stackAliases") or []}
            if language and (language == role["stack"] or language in aliases):
                matched = role
                break
        out.append({
            "laneId": lane_id,
            "language": lane.get("language"),
            "roleId": matched["id"] if matched else None,
            "stack": matched["stack"] if matched else None,
            "fit": "existing-role" if matched else "owner-review",
        })
    return out


def _role_output(scored):
    return [{
        "id": row["role"]["id"],
        "stack": row["role"]["stack"],
        "role": row["role"]["role"],
        "label": row["role"].get("label"),
        "score": row["score"],
        "signals": row["signals"],
        "verification": list(row["role"].get("verification") or []),
    } for row in scored]


def _modules_for(roles):
    modules = []
    seen = set()
    for role in roles:
        for module in role.get("reuseModules") or []:
            if not isinstance(module, dict) or module.get("id") in seen:
                continue
            seen.add(module.get("id"))
            modules.append({
                "id": module.get("id"),
                "path": module.get("path"),
                "useFor": list(module.get("useFor") or []),
            })
    return modules


def _cross_checks(matrix, selected, candidate_roles, adoption_required):
    checks = matrix["crossStackChecks"]
    ipc_policy = checks.get("ipcHop") or {}
    ops_policy = checks.get("opsComplexity") or {}
    reuse_policy = checks.get("moduleReuse") or {}
    incumbent = _incumbent_role(matrix)

    if adoption_required and candidate_roles:
        added_hops = max(int(row.get("ipc", {}).get("addedHopCountWhenNew", 0)) for row in candidate_roles)
        additional_processes = max(int(row.get("ops", {}).get("additionalProcessesWhenNew", 0)) for row in candidate_roles)
        complexity_units = max(float(row.get("ops", {}).get("complexityUnits", 1.0)) for row in candidate_roles)
    else:
        added_hops = 0
        additional_processes = 0
        complexity_units = float(incumbent.get("ops", {}).get("complexityUnits", 1.0))

    max_hops = int(ipc_policy.get("maxAddedHopCount", 0))
    if not adoption_required:
        ipc_status = "PASS"
    elif added_hops > max_hops:
        ipc_status = "HOLD"
    elif added_hops:
        ipc_status = "MEASURE"
    else:
        ipc_status = "PASS"

    max_processes = int(ops_policy.get("maxAdditionalProcesses", 0))
    max_complexity = float(ops_policy.get("maxComplexityUnits", 1.0))
    if additional_processes > max_processes or complexity_units > max_complexity:
        ops_status = "HOLD"
    elif adoption_required and (additional_processes or complexity_units > float(incumbent.get("ops", {}).get("complexityUnits", 1.0))):
        ops_status = "WARN"
    else:
        ops_status = "PASS"

    module_roles = candidate_roles if adoption_required and candidate_roles else [row["role"] for row in selected]
    modules = _modules_for(module_roles)
    if not modules:
        modules = _modules_for([incumbent])
    reuse_status = "PASS" if modules else "REVIEW"

    return {
        "ipcHop": {
            "status": ipc_status,
            "addedHopCount": added_hops,
            "maxAddedHopCount": max_hops,
            "latencyBudgetMs": float(ipc_policy.get("latencyBudgetMs", 0.0)),
            "latencyMsObserved": None,
            "measurementRequired": bool(adoption_required and added_hops),
            "measuredFields": list(ipc_policy.get("measuredFields") or []),
        },
        "opsComplexity": {
            "status": ops_status,
            "additionalProcesses": additional_processes,
            "maxAdditionalProcesses": max_processes,
            "complexityUnits": complexity_units,
            "maxComplexityUnits": max_complexity,
            "unitPenaltyMs": float(ops_policy.get("unitPenaltyMs", 0.0)),
            "measuredField": ops_policy.get("measuredField"),
        },
        "moduleReuse": {
            "status": reuse_status,
            "required": bool(reuse_policy.get("requiredBeforeNewRuntime")),
            "rule": reuse_policy.get("rule"),
            "reusableModules": modules,
        },
    }


def _benchmark_gate(matrix, required):
    gate = matrix["promotionGate"]
    metrics = ", ".join(gate.get("zeroRegressionMetrics") or [])
    includes = ", ".join(gate.get("latencyIncludes") or [])
    return {
        "required": bool(required),
        "status": "NOT_RUN" if required else "NOT_REQUIRED",
        "comparator": gate.get("benchmarkComparator"),
        "requiredVerdict": gate.get("requiredVerdict"),
        "minLatencyImprovementPct": float(gate.get("minLatencyImprovementPct", 0.0)),
        "promotionRule": (
            f"{gate.get('requiredVerdict')} with at least "
            f"{float(gate.get('minLatencyImprovementPct', 0.0))}% adjusted latency improvement, "
            f"zero regression in {metrics}, and latency including {includes}; "
            "IPC/HTTP hop latency and operational complexity penalty stay in candidate totals."
        ),
        "zeroRegressionMetrics": list(gate.get("zeroRegressionMetrics") or []),
        "latencyIncludes": list(gate.get("latencyIncludes") or []),
        "rollbackPath": gate.get("rollbackPath"),
    }


def _matrix_hold(reason):
    return {
        "schemaVersion": SCHEMA,
        "matrix": {"path": str(MATRIX_REL).replace("\\", "/"), "schemaVersion": MATRIX_SCHEMA},
        "verdict": "HOLD",
        "reason": reason,
        "keepIncumbentPreference": {
            "applied": True,
            "policy": "matrix missing or invalid; keep the incumbent by default",
        },
        "selectedRoles": [],
        "candidateStacks": [],
        "executionLaneFit": [],
        "crossStackChecks": {
            "ipcHop": {"status": "HOLD", "measurementRequired": True},
            "opsComplexity": {"status": "HOLD"},
            "moduleReuse": {"status": "REVIEW", "reusableModules": []},
        },
        "benchmarkGate": {
            "required": True,
            "status": "NOT_RUN",
            "comparator": "scripts/stack_experiment_bench.py",
        },
    }


def advise(brief="", *, stack_fit=None, execution_lanes=None, root=None, matrix=None):
    """Return the deterministic stack advisory for one planning brief."""
    root = Path(root or Path(__file__).resolve().parents[1])
    matrix_sha = None
    try:
        if matrix is None:
            matrix, matrix_sha = _read_matrix(root)
        else:
            matrix = _validate_matrix(matrix)
    except MatrixError as exc:
        return _matrix_hold(str(exc) or "matrix-unreadable")

    text = _norm(brief)
    lanes = _lanes(execution_lanes)
    scored = _score_roles(matrix, text, lanes)
    stack_fit = stack_fit if isinstance(stack_fit, dict) else {}
    candidate_stacks = _candidate_stacks_from_findings(matrix, stack_fit)
    explicit_change = _runtime_change_requested(text, matrix, candidate_stacks)

    incumbent_stack = matrix["incumbent"]["stack"]
    if explicit_change and not candidate_stacks:
        mentioned = _mentions_known_stack(text, matrix)
        candidate_stacks = sorted((stack for stack in mentioned if stack != incumbent_stack),
                                  key=lambda stack: (_canonical_stack_order(matrix).get(stack, 999), stack))

    sf_verdict = stack_fit.get("verdict")
    findings = stack_fit.get("findings") if isinstance(stack_fit.get("findings"), list) else []
    adoption_finding_present = any(
        isinstance(finding, dict) and finding.get("kind") in ADOPTION_KINDS for finding in findings
    )
    declined = sf_verdict == "DECLINE" and adoption_finding_present
    unknown_candidate = not declined and (explicit_change or adoption_finding_present) and not candidate_stacks
    adoption_required = bool(candidate_stacks) and not declined

    roles_by_stack = {row["stack"]: row for row in matrix["roleMatrix"]}
    candidate_roles = [roles_by_stack[stack] for stack in candidate_stacks if stack in roles_by_stack]
    unsupported = [stack for stack in candidate_stacks if stack not in roles_by_stack]
    cross = _cross_checks(matrix, scored, candidate_roles, adoption_required or unknown_candidate)

    if unknown_candidate or unsupported:
        verdict, reason = "HOLD", "candidate-stack-unknown"
        benchmark_required = True
    elif declined:
        verdict, reason = "KEEP_INCUMBENT", "stack-fit-declined"
        benchmark_required = False
    elif adoption_required:
        verdict, reason = "BENCHMARK_REQUIRED", "cross-stack-candidate-must-beat-incumbent"
        benchmark_required = True
    else:
        verdict, reason = "KEEP_INCUMBENT", "existing-role-fit"
        benchmark_required = False

    if sf_verdict == "DECLINE" and not candidate_stacks and stack_fit.get("reason"):
        verdict, reason = "HOLD", "stack-fit-input-unreadable"
        benchmark_required = True

    return {
        "schemaVersion": SCHEMA,
        "matrix": {
            "path": str(MATRIX_REL).replace("\\", "/"),
            "schemaVersion": matrix["schemaVersion"],
            "sha256": matrix_sha,
        },
        "verdict": verdict,
        "reason": reason,
        "keepIncumbentPreference": {
            "applied": True,
            "incumbentStack": incumbent_stack,
            "policy": matrix["incumbent"].get("preference"),
            "reason": matrix["incumbent"].get("reason"),
        },
        "selectedRoles": _role_output(scored),
        "candidateStacks": candidate_stacks,
        "executionLaneFit": _lane_fit(matrix, lanes),
        "crossStackChecks": cross,
        "benchmarkGate": _benchmark_gate(matrix, benchmark_required),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--text", default="")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    print(json.dumps(advise(args.text, root=args.root), ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
