"""Pure method selection over schema version 1. See test_agent_method_policy.py for JSON.

Fields are required unless marked optional. Objects reject unknown fields.
* Packet: schemaVersion=1, taskId, scopeId, requestSha256, baselineId, candidates,
  assessment, constraints, progress, optional thresholds and evidence (null means absent).
* Candidate: id, source (user/sol/devin), lane (codex/devin), withinScope, reversible,
  successProbability, benefit, executionCost, verificationCost, switchCost, failureRiskCost.
  The baseline is the incumbent user method. All utility and value inputs share the
  assessment's declared, normalized unit; failureRiskCost is already expected cost.
  switchCost is prospective for alternatives; retaining the incumbent incurs no
  switching cost, so its supplied switchCost does not reduce baseline utility.
* Assessment: complexity, uncertainty, devinScopeEvidenceRef (id or null), utilityUnit.
* Constraints: authorityGranted, overlappingWriter, priorWriterFinished, snapshotId,
  pinnedLane (lane or null), maxMinutes (positive integer ceiling or null).
* Progress: taskId, scopeId, requestSha256, snapshotId, elapsedMinutes (integer >= 0),
  marginalValue, informationValue, measurementCost, acceptance [{id, mandatory,
  status (PASS/FAIL/PENDING), evidenceRefs [id, ...]}]. At least one check is mandatory.
* Evidence: same four binding fields as progress, kind (synthetic/replay/uncalibrated-real),
  evidenceRef, type. Choice adds probabilities {candidateId: p} for every candidate.
  Noul adds candidateId (alternative) and p (probability of sufficient gain).
  Score adds candidateId (alternative), levels (2..100), and probabilities with
  string keys "0" through str(levels - 1). Score gain is level / (levels - 1).
* Thresholds: any subset of DEFAULT_THRESHOLDS. Fractions and normalized value inputs
  are finite JSON numbers in [0,1]. IDs are 1..96 ASCII identifier characters; hashes
  are 64 lowercase hex digits. IDs and reference labels carry no free-form evidence.
  Distributions are normalized after checking their sum within 1e-9 of one.

Decision fields: action, lane, selectedMethod, reasonCodes, metrics, thresholds,
evidenceKind, nextStep ({kind, maxMinutes} or null). A null ratio means the second
Choice probability is zero. Thresholds are engineering defaults; utility estimates
are supplied judgments. SWITCH requires the independently computed request SHA.
"""

import argparse
import json
import math
import re
from pathlib import Path


DEFAULT_THRESHOLDS = {
    "highComplexity": 0.7, "highUncertainty": 0.6, "minNetGain": 0.04,
    "minDecisionProbability": 0.65, "minChoiceMargin": 0.05, "scoreGainCutoff": 0.6,
}
LANES = ("codex", "devin")
BINDING = "taskId scopeId requestSha256 snapshotId"
COSTS = "executionCost verificationCost switchCost failureRiskCost".split()
VALUE_FIELDS = "successProbability benefit " + " ".join(COSTS)


class InvalidPacket(ValueError):
    """Fixed reason codes only, safe for the decision receipt."""


def _object(value, required, optional="", code="INVALID_PACKET"):
    required = set(required.split())
    if type(value) is not dict or not required <= value.keys() <= required | set(optional.split()):
        raise InvalidPacket(code)
    return value


def _identifier(value):
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}", value):
        raise InvalidPacket("INVALID_IDENTIFIER")
    return value


def _sha(value):
    if type(value) is not str or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise InvalidPacket("INVALID_REQUEST_SHA")
    return value


def _number(value):
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise InvalidPacket("INVALID_NUMBER")
    return value


def _boolean(value):
    if type(value) is not bool:
        raise InvalidPacket("INVALID_BOOLEAN")


def _enum(value, options):
    if value not in options:
        raise InvalidPacket("INVALID_ENUM")
    return value


def _ids(rows):
    ids = [_identifier(row["id"]) for row in rows]
    if len(set(ids)) != len(ids):
        raise InvalidPacket("DUPLICATE_ID")
    return ids


def _rows(value, minimum, maximum):
    if type(value) is not list or not minimum <= len(value) <= maximum:
        raise InvalidPacket("INVALID_LIST")
    return value


def _bind(row, binding, code):
    actual = (_identifier(row["taskId"]), _identifier(row["scopeId"]),
              _sha(row["requestSha256"]), _identifier(row["snapshotId"]))
    if actual != binding:
        raise InvalidPacket(code)


def _probabilities(value, labels):
    labels = set(labels)
    if type(value) is not dict or value.keys() != labels:
        raise InvalidPacket("INVALID_DISTRIBUTION_LABELS")
    probabilities = {label: _number(value[label]) for label in sorted(labels)}
    total = math.fsum(probabilities.values())
    if not math.isclose(total, 1, rel_tol=0, abs_tol=1e-9):
        raise InvalidPacket("INVALID_DISTRIBUTION_SUM")
    return {label: p / total for label, p in probabilities.items()}


def _evidence(row, binding, candidates, baseline, cutoff):
    if row is None:
        return "absent", {}, {}
    if type(row) is not dict:
        raise InvalidPacket("INVALID_EVIDENCE")
    kind_type = _enum(row.get("type"), ("Choice", "Noul", "Score"))
    extra = {"Choice": "probabilities", "Noul": "candidateId p",
             "Score": "candidateId levels probabilities"}
    _object(row, f"{BINDING} kind evidenceRef type {extra[kind_type]}", code="INVALID_EVIDENCE")
    _bind(row, binding, "EVIDENCE_BINDING_MISMATCH")
    _identifier(row["evidenceRef"])
    kind = _enum(row["kind"], ("synthetic", "replay", "uncalibrated-real"))
    if kind_type == "Choice":
        probabilities = _probabilities(row["probabilities"], candidates)
        ranked = sorted(probabilities, key=lambda label: (-probabilities[label], label))
        top, second = (probabilities[label] for label in ranked[:2])
        uniform = 1 / len(ranked)
        entropy = math.fsum(-p * math.log(p) for p in probabilities.values() if p)
        margin = top - second
        return kind, {
            "type": kind_type, "topProbability": top, "topSecondMargin": margin,
            "topSecondRatio": top / second if second and math.isfinite(top / second) else None,
            "normalizedEntropy": min(1.0, entropy / math.log(len(ranked))),
            "confidence": max(0.0, (top - uniform) / (1 - uniform)),
        }, {ranked[0]: top} if margin > 0 else {}
    candidate = _identifier(row["candidateId"])
    if candidate == baseline or candidate not in candidates:
        raise InvalidPacket("INVALID_EVIDENCE_CANDIDATE")
    if kind_type == "Noul":
        p = _number(row["p"])
        return kind, {"type": kind_type, "p": p}, {candidate: p}
    levels = row["levels"]
    if type(levels) is not int or not 2 <= levels <= 100:
        raise InvalidPacket("INVALID_SCORE_LEVELS")
    probabilities = _probabilities(row["probabilities"], map(str, range(levels)))
    scaled = [(int(level) / (levels - 1), p) for level, p in probabilities.items()]
    mass = math.fsum(p for score, p in scaled if score > cutoff)
    return kind, {"type": kind_type, "normalizedMean": math.fsum(score * p for score, p in scaled),
                  "probabilityAboveGainCutoff": mass}, {candidate: mass}


def _validate(packet, request_sha256):
    _object(packet, "schemaVersion taskId scopeId requestSha256 baselineId candidates "
            "assessment constraints progress", "thresholds evidence")
    if type(packet["schemaVersion"]) is not int or packet["schemaVersion"] != 1:
        raise InvalidPacket("INVALID_SCHEMA_VERSION")
    request = _sha(packet["requestSha256"])
    if request_sha256 is not None and _sha(request_sha256) != request:
        raise InvalidPacket("REQUEST_SHA_MISMATCH")
    thresholds = _object(packet.get("thresholds", {}), "", " ".join(DEFAULT_THRESHOLDS))
    thresholds = DEFAULT_THRESHOLDS | {key: _number(value) for key, value in thresholds.items()}
    candidates = _rows(packet["candidates"], 2, 100)
    for row in candidates:
        _object(row, f"id source lane withinScope reversible {VALUE_FIELDS}")
        _enum(row["source"], ("user", "sol", "devin"))
        _enum(row["lane"], LANES)
        for key in ("withinScope", "reversible"):
            _boolean(row[key])
        for key in VALUE_FIELDS.split():
            _number(row[key])
    candidates = dict(zip(_ids(candidates), candidates))
    baseline = _identifier(packet["baselineId"])
    if baseline not in candidates or candidates[baseline]["source"] != "user":
        raise InvalidPacket("INVALID_BASELINE")
    assessment = _object(packet["assessment"], "complexity uncertainty devinScopeEvidenceRef utilityUnit")
    _identifier(assessment["utilityUnit"])
    if assessment["devinScopeEvidenceRef"] is not None:
        _identifier(assessment["devinScopeEvidenceRef"])
    for key in ("complexity", "uncertainty"):
        _number(assessment[key])
    constraints = _object(packet["constraints"], "authorityGranted overlappingWriter "
                          "priorWriterFinished snapshotId pinnedLane maxMinutes")
    for key in ("authorityGranted", "overlappingWriter", "priorWriterFinished"):
        _boolean(constraints[key])
    _enum(constraints["pinnedLane"], (*LANES, None))
    maximum = constraints["maxMinutes"]
    if maximum is not None and (type(maximum) is not int or maximum < 1):
        raise InvalidPacket("INVALID_MAXIMUM")
    binding = (_identifier(packet["taskId"]), _identifier(packet["scopeId"]), request,
               _identifier(constraints["snapshotId"]))
    progress = _object(packet["progress"], f"{BINDING} elapsedMinutes marginalValue "
                       "informationValue measurementCost acceptance")
    _bind(progress, binding, "PROGRESS_BINDING_MISMATCH")
    if type(progress["elapsedMinutes"]) is not int or progress["elapsedMinutes"] < 0:
        raise InvalidPacket("INVALID_ELAPSED")
    for key in ("marginalValue", "informationValue", "measurementCost"):
        _number(progress[key])
    acceptance = _rows(progress["acceptance"], 1, 100)
    for row in acceptance:
        _object(row, "id mandatory status evidenceRefs")
        _boolean(row["mandatory"])
        _enum(row["status"], ("PASS", "FAIL", "PENDING"))
        for ref in _rows(row["evidenceRefs"], 0, 100):
            _identifier(ref)
    _ids(acceptance)
    if not any(row["mandatory"] for row in acceptance):
        raise InvalidPacket("MISSING_MANDATORY_ACCEPTANCE")
    evidence = _evidence(packet.get("evidence"), binding, candidates, baseline,
                         thresholds["scoreGainCutoff"])
    return thresholds, candidates, evidence


def _decision(action, reason, thresholds, *, lane=None, method=None,
              kind="absent", metrics=None, step=None, minutes=None):
    return {"action": action, "lane": lane, "selectedMethod": method,
            "reasonCodes": [reason], "metrics": metrics if metrics is not None else {},
            "thresholds": thresholds.copy(), "evidenceKind": kind,
            "nextStep": {"kind": step, "maxMinutes": minutes} if step else None}


def evaluate(packet, request_sha256=None):
    """Evaluate caller-supplied data without I/O or mutation."""
    try:
        thresholds, candidates, (kind, evidence_metrics, support) = _validate(packet, request_sha256)
    except InvalidPacket as error:
        return _decision("HOLD", str(error), DEFAULT_THRESHOLDS, kind="invalid")
    constraints, assessment, progress = (packet[key] for key in ("constraints", "assessment", "progress"))
    baseline, pinned = packet["baselineId"], constraints["pinnedLane"]
    required = [row for row in progress["acceptance"] if row["mandatory"]]
    passed = sum(row["status"] == "PASS" and bool(row["evidenceRefs"]) for row in required)
    metrics = {"mandatoryPassed": passed, "mandatoryTotal": len(required),
               "complexity": assessment["complexity"], "uncertainty": assessment["uncertainty"],
               "utilityUnit": assessment["utilityUnit"], "judgment": evidence_metrics}
    gates = ((not constraints["authorityGranted"], "AUTHORITY_DENIED"),
             (constraints["overlappingWriter"], "OVERLAPPING_WRITER"),
             (not constraints["priorWriterFinished"], "PRIOR_WRITER_UNFINISHED"),
             (any(row["status"] == "FAIL" for row in required), "MANDATORY_ACCEPTANCE_FAILED"))
    for blocked, reason in gates:
        if blocked:
            return _decision("HOLD", reason, thresholds, lane=pinned, kind=kind, metrics=metrics)
    if passed == len(required):
        return _decision("STOP", "MANDATORY_ACCEPTANCE_COMPLETE", thresholds,
                         lane=pinned, kind=kind, metrics=metrics)
    maximum = constraints["maxMinutes"]
    remaining = maximum - progress["elapsedMinutes"] if maximum is not None else None
    if remaining is not None and remaining <= 0:
        return _decision("HOLD", "EXPLICIT_MAXIMUM_REACHED", thresholds,
                         lane=pinned, kind=kind, metrics=metrics)

    needs_codex = (assessment["complexity"] >= thresholds["highComplexity"]
                   or assessment["uncertainty"] >= thresholds["highUncertainty"])
    devin_ready = not needs_codex and assessment["devinScopeEvidenceRef"] is not None
    eligible = {method for method, row in candidates.items()
                if row["withinScope"] and row["reversible"] and pinned in (None, row["lane"])
                and (row["lane"] == "codex" or devin_ready)}
    utility = {method: row["successProbability"] * row["benefit"] - math.fsum(
                   row[cost] for cost in COSTS if cost != "switchCost" or method != baseline)
               for method, row in sorted(candidates.items())}
    gains = {method: utility[method] - utility[baseline] for method in utility if method != baseline}
    plausible = {method for method in eligible & gains.keys()
                 if gains[method] > 0 and gains[method] >= thresholds["minNetGain"]}
    metrics.update(baselineUtility=utility[baseline], netGains=gains,
                   informationValueNet=progress["informationValue"] - progress["measurementCost"])
    strong_margin = (evidence_metrics.get("type") != "Choice"
                     or evidence_metrics["topSecondMargin"] >= thresholds["minChoiceMargin"])
    supported = {method for method in plausible if strong_margin and support.get(method, 0) > 0
                 and support[method] >= thresholds["minDecisionProbability"]}
    if supported and kind == "uncalibrated-real" and request_sha256 is not None:
        selected = min(supported, key=lambda method: (-gains[method], method))
        return _decision("SWITCH", "REVERSIBLE_NET_GAIN_SUPPORTED", thresholds,
                         lane=candidates[selected]["lane"], method=selected, kind=kind,
                         metrics=metrics, step="verify-required-acceptance",
                         minutes=min(10, remaining) if remaining is not None else 10)
    if baseline not in eligible:
        return _decision("HOLD", "BASELINE_INELIGIBLE", thresholds, lane=pinned or "codex",
                         kind=kind, metrics=metrics, step="review-eligible-method",
                         minutes=min(5, remaining) if remaining is not None else 5)
    lane = candidates[baseline]["lane"]
    if plausible and metrics["informationValueNet"] > 0:
        return _decision("MEASURE", "INFORMATION_VALUE_EXCEEDS_COST", thresholds, lane=lane,
                         method=baseline, kind=kind, metrics=metrics, step="assess-within-scope-method",
                         minutes=min(5, remaining) if remaining is not None else 5)
    action = "CONTINUE" if not plausible and progress["marginalValue"] > 0 else "KEEP"
    reason = "MANDATORY_ACCEPTANCE_PENDING" if action == "CONTINUE" else "KEEP_BASELINE"
    if supported and kind == "uncalibrated-real" and request_sha256 is None:
        reason = "EXTERNAL_REQUEST_BINDING_REQUIRED"
    step = "verify-required-acceptance" if progress["marginalValue"] > 0 else "verify-required-only"
    return _decision(action, reason, thresholds, lane=lane, method=baseline, kind=kind,
                     metrics=metrics, step=step, minutes=min(10, remaining) if remaining is not None else 10)


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise InvalidPacket("DUPLICATE_JSON_KEY")
    return result


def _reject_constant(_):
    raise InvalidPacket("INVALID_NUMBER")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("packet", type=Path)
    parser.add_argument("--request-sha256")
    args = parser.parse_args(argv)
    try:
        with args.packet.open("rb") as stream:
            payload = stream.read(262145)
        if len(payload) > 262144:
            raise InvalidPacket("PACKET_TOO_LARGE")
        packet = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_object,
                            parse_constant=_reject_constant)
        decision = evaluate(packet, args.request_sha256)
    except (OSError, ValueError, RecursionError) as error:
        reason = str(error) if isinstance(error, InvalidPacket) else "INVALID_JSON_INPUT"
        decision = _decision("HOLD", reason, DEFAULT_THRESHOLDS, kind="invalid")
    print(json.dumps(decision, sort_keys=True, allow_nan=False))
    return 2 if decision["evidenceKind"] == "invalid" else 0


if __name__ == "__main__":
    raise SystemExit(main())
