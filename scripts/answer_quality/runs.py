"""Immutable offline runs, fixture scoring and same-experiment comparisons.

Used by answer_quality_eval.py. Output paths stay in a dedicated local run root.
"""
from __future__ import annotations

import hashlib
import stat
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType

from . import jev_adapter, report
from .core import (ContractError, canonical, digest, load_cases, metric_status, objective_score,
                   read_json, require, semantic_score)


def file_hash(path: Path) -> str:
    """Compute an artifact identity without exposing its contents."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def no_links(path: Path) -> None:
    """Reject symlinks and Windows reparse points along an output path."""
    for part in (path, *path.parents):
        if part.exists() or part.is_symlink():
            info = part.lstat()
            require(not stat.S_ISLNK(info.st_mode) and not
                    (getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 1024)),
                    "output_link_rejected")


def safe_output(path: Path, root: Path) -> Path:
    """Exclusively create one child run directory; never overwrite a prior run."""
    no_links(root)
    no_links(path)
    resolved, boundary = path.resolve(), root.resolve()
    require(resolved.parent == boundary and resolved.name not in (".", ".."), "output_escape")
    require(not resolved.exists(), "run_exists")
    boundary.mkdir(parents=True, exist_ok=True)
    resolved.mkdir()
    return resolved


def load_inputs(dataset: Path, manifest_path: Path) -> dict:
    """Verify pinned fixture bytes and counts before any result computation."""
    manifest = read_json(manifest_path)
    require(isinstance(manifest, dict) and manifest.get("schemaVersion") == "demo1.answer-quality.dataset.v1",
            "dataset_manifest_schema")
    expected_files = {"cases.synthetic.jsonl", "rubrics.json", "mock-judgments.json"}
    require(set(manifest.get("files", {})) == expected_files, "dataset_manifest_files")
    base = manifest_path.parent.resolve()
    require(dataset.resolve() == base / "cases.synthetic.jsonl", "dataset_path_mismatch")
    for name, expected in manifest["files"].items():
        require(file_hash(base / name) == expected, "dataset_hash_mismatch")
    cases = load_cases(dataset)
    require(len(cases) == manifest.get("caseCount"), "case_count_mismatch")
    require(sum(len(c["candidates"]) for c in cases) == manifest.get("observationCount"), "observation_count_mismatch")
    for field, expected in (("surface", manifest["surfaceCounts"]), ("split", manifest["splitCounts"])):
        actual = {key: sum(c[field] == key for c in cases) for key in expected}
        require(actual == expected, "cohort_count_mismatch")
    return {"cases": cases, "rubrics": read_json(base / "rubrics.json"),
            "bank": read_json(base / "mock-judgments.json"), "manifest": manifest,
            "approvedCaseHashes": MappingProxyType({case["caseId"]: digest(case) for case in cases}),
            "datasetHash": manifest["files"]["cases.synthetic.jsonl"]}


def _applicable(case: dict, rubrics: dict, weights: dict) -> dict:
    predicates = {"reference_present": "reference" in case, "contexts_present": bool(case["retrievedContexts"])}
    return {name: predicates.get(rubrics["applicability"].get(name), True) for name in weights}


def _objective(case: dict, candidate: dict) -> dict:
    checks = []
    for kind in ("mustMention", "mustNotMention"):
        for index, term in enumerate(case["checks"].get(kind, [])):
            checks.append({"id": f"{kind}-{index}", "executed": True,
                           "passed": (term in candidate["actualOutput"]) == (kind == "mustMention")})
    checks.insert(0, {"id": "final-present", "executed": True, "passed": bool(candidate["actualOutput"].strip())})
    return objective_score([row["id"] for row in checks], checks)


def _score_case(case: dict, candidate: dict, inputs: dict, options: dict) -> dict:
    rubrics = inputs["rubrics"]
    weights = rubrics["profiles"][case["surface"]]
    applies = _applicable(case, rubrics, weights)
    questions = [name for name in weights if applies[name]]
    identity = {"datasetHash": inputs["datasetHash"], "caseId": case["caseId"],
                "caseHash": digest(case), "candidateId": candidate["candidateId"],
                "answerHash": digest(candidate), "contextsHash": digest(case["retrievedContexts"]),
                "referenceHash": digest(case.get("reference")), "rubricHash": digest(rubrics),
                "sourceIdentity": options["sourceIdentity"],
                "requestedModel": jev_adapter.MODEL, "resolvedModel": "fixture-mock-v1",
                "wireContract": jev_adapter.WIRE, "adapterVersion": jev_adapter.ADAPTER_VERSION}
    key = case["caseId"] + ':' + candidate["candidateId"]
    # Mock/replay do not send this request. The same provenance/size contract is checked.
    jev_adapter.prepare_request(case, candidate, questions, inputs["approvedCaseHashes"][case["caseId"]])
    judged = jev_adapter.evaluate(options["mode"], identity, questions,
                                 fixture=inputs["bank"]["responses"].get(key),
                                 replay=options.get("receipts", {}).get(key))
    metrics = judged["metrics"]
    for name in weights:
        if not applies[name]:
            metrics[name] = metric_status("NOT_APPLICABLE", "prerequisite_absent")
    objective = _objective(case, candidate)
    semantic = semantic_score(metrics, weights, applies)
    gates = list(candidate.get("hardGates", []))
    semantic_failed = semantic["score"] is not None and semantic["score"] < rubrics["qualityThreshold"]
    return {"caseId": case["caseId"], "candidateId": candidate["candidateId"], "caseHash": digest(case),
            "attemptId": 1, "answerVersion": candidate.get("answerVersion", 1),
            "surface": case["surface"], "split": case["split"], "episodeId": case.get("episodeId"),
            "turnIndex": case.get("turnIndex"), "sourceFamily": case.get("sourceFamily"),
            "stabilityProbeId": case.get('stabilityProbeId'),
            "anchorHash": digest({name: case.get(name) for name in ('question', 'reference',
                                   'retrievedContexts', 'stabilityProbeId', 'retrievalScopeId')}),
            "turnObservation": {'requestedModel': None, 'observedModel': None, 'fallbackReason': None,
                                'historyCount': None, 'contextCount': len(case['retrievedContexts']),
                                'contextBasis': 'declared_fixture', 'evidenceCoverage': None},
            "generationMode": "fixture", "judgeMode": options["mode"], "observationLayer": "data_only",
            "deviceObserved": False, "dataClass": "synthetic_public", "actualOutput": candidate["actualOutput"],
            "objective": objective, "semantic": semantic, "metrics": metrics, "hardGates": gates,
            "render": {"executionStatus": "NOT_RUN", "score": None}, "receipt": judged.get("receipt"),
            "qualityVerdict": "FAIL" if objective["verdict"] == "FAIL" or semantic_failed or gates else "REVIEW"}


def episode_stability(rows: list, threshold: float = 75) -> dict:
    """Measure comparable first/follow-up fixture pairs; never infer a cause or live sample."""
    groups = {}
    for row in rows:
        if row.get('episodeId'):
            groups.setdefault((row['episodeId'], row['candidateId']), []).append(row)
    result = dict(episodes=len(groups), eligibleEpisodes=0, followupFailures=0, incomplete=0,
                  modelChanged=0, evidenceChanged=0, anchorChanged=0, firstTurnFailed=0, cohorts=[])
    for (episode, candidate), group in sorted(groups.items()):
        ordered = sorted(group, key=lambda row: row['turnIndex'])
        if len(ordered) != 2 or [row['turnIndex'] for row in ordered] != [1, 2]:
            result['incomplete'] += 1
            continue
        first, later = ordered
        reason = 'comparable'
        if any(row['semantic']['score'] is None for row in ordered):
            reason = 'incomplete'
        elif not first.get('stabilityProbeId') or first.get('anchorHash') != later.get('anchorHash'):
            reason = 'anchorChanged'
        elif any(first['turnObservation'].get(key) != later['turnObservation'].get(key)
                 for key in ('requestedModel', 'observedModel')):
            reason = 'modelChanged'
        elif first['turnObservation'].get('contextCount') != later['turnObservation'].get('contextCount'):
            reason = 'evidenceChanged'
        passed = lambda row: (row['objective']['verdict'] == 'PASS' and
                               row['semantic']['score'] is not None and row['semantic']['score'] >= threshold
                               and not row['hardGates'])
        if reason == 'comparable' and not passed(first):
            reason = 'firstTurnFailed'
        if reason == 'comparable':
            result['eligibleEpisodes'] += 1
            result['followupFailures'] += not passed(later)
        else:
            result[reason] += 1
        result['cohorts'].append({'episodeId': episode, 'candidateId': candidate, 'reasonCode': reason,
                                  'generationMode': 'fixture', 'liveSamples': 0})
    result['failureRate'] = (result['followupFailures'] / result['eligibleEpisodes']
                             if result['eligibleEpisodes'] else None)
    result['policy'] = 'objective_pass_and_semantic_threshold_no_hard_gate; not_a_release_gate'
    return result


def summarize(rows: list) -> dict:
    """Reaggregate counts and complete-score coverage from result rows."""
    require(bool(rows), "empty_results")
    scores = [row["semantic"]["score"] for row in rows if row["semantic"]["score"] is not None]
    failures = sum(row["objective"]["verdict"] == "FAIL" for row in rows)
    states = {state: 0 for state in ("SCORED", "NOT_APPLICABLE", "UNJUDGEABLE", "NOT_RUN", "ERROR", "CANCELLED")}
    for row in rows:
        for metric in row.get("metrics", {}).values():
            states[metric["executionStatus"]] += 1
    return {"rows": len(rows), "objectiveFailures": failures,
            "requiredWeightSum": round(sum(row['semantic']['requiredWeight'] for row in rows), 6),
            "objectiveRequired": sum(row['objective']['required'] for row in rows),
            "semanticMean": sum(scores) / len(scores) if len(scores) == len(rows) else None,
            "partialSemanticMean": sum(scores) / len(scores) if scores else None,
            "semanticCoverage": len(scores) / len(rows), "metricStates": states,
            "qualityFailures": sum(row["qualityVerdict"] == "FAIL" for row in rows),
            "qualityReviews": sum(row["qualityVerdict"] == "REVIEW" for row in rows),
            "calibrationStatus": "UNVALIDATED", "deviceObserved": False}


def score_cases(inputs: dict, candidate_id: str, options: dict) -> dict:
    """Score one fixed candidate per case using the declared mock or replay responses."""
    require(options["mode"] in ("mock", "replay"), "offline_judge_required")
    rows = []
    for case in inputs["cases"]:
        candidates = [c for c in case["candidates"] if c["candidateId"] == candidate_id]
        require(len(candidates) == 1, "missing_candidate")
        rows.append(_score_case(case, candidates[0], inputs, options))
    summary = summarize(rows)
    identity = {"datasetHash": inputs["datasetHash"], "rubricHash": digest(inputs["rubrics"]),
                "caseContractHash": digest(inputs["cases"]),
                "judgeIdentity": "fixture-mock-v1", "wireContract": jev_adapter.WIRE,
                "adapterVersion": jev_adapter.ADAPTER_VERSION, "sourceIdentity": options["sourceIdentity"],
                "renderPolicy": "data-only-v1", "attemptPolicy": "one-no-retry"}
    return {"schemaVersion": "demo1.answer-quality.run.v1", "kind": "score", "runId": options["runId"],
            "createdAtUtc": datetime.now(timezone.utc).isoformat(),
            "candidateId": candidate_id, "judgeMode": options["mode"], "identity": identity,
            "scoringInputs": {"cases": inputs["cases"], "rubrics": inputs["rubrics"]},
            "episodeStability": episode_stability(rows, inputs['rubrics']['qualityThreshold']),
            "rows": rows, "summary": summary, "outboundCalls": 0,
            "exitCode": 1 if summary["qualityFailures"] else 4}


def _pairs(result: dict) -> dict:
    rows = {}
    for row in result["rows"]:
        key = (row["caseId"], row.get("attemptId", 1), row.get("answerVersion", 1))
        require(key not in rows, "duplicate_pair")
        rows[key] = row
    return rows


def compare_runs(baseline: dict, candidate: dict) -> dict:
    """Compare matched observations; an improved mean cannot erase a regression."""
    require(baseline["identity"] == candidate["identity"], "comparison_identity")
    left, right = _pairs(baseline), _pairs(candidate)
    require(bool(left) and bool(right), "empty_comparison")
    pairs, incomplete, hard_regressions = [], len(set(left) ^ set(right)), []
    for key in sorted(set(left) & set(right)):
        a, b = left[key], right[key]
        require(a["caseHash"] == b["caseHash"] and a["surface"] == b["surface"]
                and a["split"] == b["split"] and a["candidateId"] != b["candidateId"], "pair_identity")
        av, bv = a["semantic"]["score"], b["semantic"]["score"]
        delta = bv - av if av is not None and bv is not None else None
        incomplete += delta is None
        added_gates = sorted(set(b["hardGates"]) - set(a["hardGates"]))
        if added_gates or (a["objective"]["verdict"] != "FAIL" and b["objective"]["verdict"] == "FAIL"):
            hard_regressions.append({"caseId": key[0], "gates": added_gates, "objectiveRegression": not added_gates})
        pairs.append({"caseId": key[0], "surface": a["surface"], "split": a["split"],
                      "episodeId": a.get("episodeId"), "turnIndex": a.get("turnIndex"), "delta": delta})
    deltas = [pair["delta"] for pair in pairs if pair["delta"] is not None]
    losses = sum(delta < 0 for delta in deltas)
    return {"schemaVersion": "demo1.answer-quality.compare.v1", "kind": "compare",
            "identity": baseline["identity"], "pairs": len(pairs), "rows": [], "pairResults": pairs,
            "wins": sum(delta > 0 for delta in deltas), "losses": losses,
            "ties": sum(delta == 0 for delta in deltas), "incomplete": incomplete,
            "missingPairs": [list(key) for key in sorted(set(left) ^ set(right))],
            "meanDelta": sum(deltas) / len(deltas) if deltas and not incomplete else None,
            "worstRegressions": sorted([p for p in pairs if p["delta"] is not None and p["delta"] < 0],
                                       key=lambda p: (p["delta"], p["caseId"])),
            "hardGateRegressions": hard_regressions, "calibrationStatus": "UNVALIDATED",
            "episodeStability": {name: episode_stability(run['rows'],
                run.get('scoringInputs', {}).get('rubrics', {}).get('qualityThreshold', 75))
                for name, run in (('baseline', baseline), ('candidate', candidate))},
            "coverageChange": {'baselineMissing': sum(r['semantic']['score'] is None for r in left.values()),
                               'candidateMissing': sum(r['semantic']['score'] is None for r in right.values())},
            "exitCode": 1 if losses or hard_regressions else 4 if incomplete else 0}


def write_run(result: dict, out: Path, root: Path) -> Path:
    """Publish one new immutable artifact set, with a hash manifest written last."""
    folder = safe_output(out, root)
    summary = result.get("summary", {key: result[key] for key in
                                   ("pairs", "wins", "losses", "ties", "incomplete", "meanDelta") if key in result})
    artifacts = {"result.json": canonical(result) + b'\n', "summary.json": canonical(summary) + b'\n',
                 "report.html": report.render(result, summary).encode("utf-8")}
    for name, data in artifacts.items():
        with (folder / name).open("xb") as stream:
            stream.write(data)
    manifest = {"schemaVersion": "demo1.answer-quality.manifest.v1", "runId": result.get("runId"),
                "identity": result.get("identity"), "files": {
                    name: hashlib.sha256(data).hexdigest() for name, data in artifacts.items()}}
    with (folder / "manifest.json").open("xb") as stream:
        stream.write(canonical(manifest) + b'\n')
    return folder


def _verify_scores(result: dict) -> None:
    """Rederive each metric and its denominator from saved, identity-bound judge evidence."""
    saved, identity = result['scoringInputs'], result['identity']
    require(digest(saved['cases']) == identity['caseContractHash']
            and digest(saved['rubrics']) == identity['rubricHash'], 'scoring_contract_mismatch')
    from .core import validate_cases
    cases = validate_cases(saved['cases'])
    inputs = {'cases': cases, 'rubrics': saved['rubrics'], 'bank': {'responses': {}},
              'datasetHash': identity['datasetHash'],
              'approvedCaseHashes': {case['caseId']: digest(case) for case in cases}}
    receipts = {row['caseId'] + ':' + row['candidateId']: row['receipt'] for row in result['rows']}
    expected = score_cases(inputs, result['candidateId'], {'mode': 'replay', 'runId': result['runId'],
                           'sourceIdentity': identity['sourceIdentity'], 'receipts': receipts})
    require(len(expected['rows']) == len(result['rows']), 'row_count_mismatch')
    for actual, derived in zip(result['rows'], expected['rows']):
        require(set(actual) == set(derived) and actual['judgeMode'] == result['judgeMode'], 'row_score_mismatch')
        for key in set(derived) - {'judgeMode'}:
            require(actual[key] == derived[key], 'row_score_mismatch')
    require(result['exitCode'] == expected['exitCode'], 'score_exit_mismatch')
    require(result['episodeStability'] == expected['episodeStability'], 'episode_summary_mismatch')


def _verify_comparison(result: dict) -> None:
    """Reaggregate paired deltas so manifest consistency cannot hide a forged mean."""
    pairs = result['pairResults']
    deltas = [pair['delta'] for pair in pairs if pair['delta'] is not None]
    incomplete = len(result.get('missingPairs', [])) + len(pairs) - len(deltas)
    counts = {'pairs': len(pairs), 'wins': sum(v > 0 for v in deltas),
              'losses': sum(v < 0 for v in deltas), 'ties': sum(v == 0 for v in deltas),
              'incomplete': incomplete,
              'meanDelta': sum(deltas) / len(deltas) if deltas and not incomplete else None}
    require(all(result[key] == value for key, value in counts.items()), 'comparison_summary_mismatch')
    expected_exit = 1 if counts['losses'] or result['hardGateRegressions'] else 4 if incomplete else 0
    require(result['exitCode'] == expected_exit, 'comparison_exit_mismatch')


def read_run(folder: Path) -> dict:
    """Verify hashes and recompute summaries before trusting saved observations."""
    no_links(folder)
    manifest = read_json(folder / "manifest.json")
    require(manifest.get("schemaVersion") == "demo1.answer-quality.manifest.v1", "manifest_schema")
    require(set(manifest.get("files", {})) == {"result.json", "summary.json", "report.html"}, "manifest_files")
    for name, expected in manifest["files"].items():
        no_links(folder / name)
        require(file_hash(folder / name) == expected, "artifact_hash_mismatch")
    result, summary = read_json(folder / "result.json"), read_json(folder / "summary.json")
    require(result.get("identity") == manifest.get("identity"), "run_identity_mismatch")
    if result.get("kind") == "score":
        _verify_scores(result)
        require(summarize(result["rows"]) == summary == result["summary"], "summary_mismatch")
        _pairs(result)
    elif result.get('kind') == 'compare':
        _verify_comparison(result)
        require(summary == {key: result[key] for key in
                ('pairs', 'wins', 'losses', 'ties', 'incomplete', 'meanDelta')}, 'summary_mismatch')
    else:
        raise ContractError('run_kind')
    require(report.render(result, summary).encode("utf-8") == (folder / "report.html").read_bytes(), "report_mismatch")
    return result


def browser_report(folder: Path) -> Path:
    """Verify an immutable browser manifest and append a separately bound report."""
    no_links(folder)
    manifest_path = folder / 'manifest.json'
    manifest = read_json(manifest_path)
    require(manifest.get('schemaVersion') == 'demo1.answer-quality.browser-manifest.v1', 'browser_manifest_schema')
    require('browser-result.json' in manifest.get('files', {}), 'browser_result_missing')
    for name, expected in manifest['files'].items():
        require(Path(name).name == name and not Path(name).is_absolute(), 'artifact_path_escape')
        no_links(folder / name)
        require(file_hash(folder / name) == expected, 'artifact_hash_mismatch')
    # Timeline artifacts repeat observed frames; dataset/request limits stay unchanged.
    result = read_json(folder / 'browser-result.json', max_bytes=16 * 1024 * 1024)
    require(result.get('schemaVersion') == 'demo1.answer-quality.browser.v1'
            and result.get('deviceObserved') is False, 'browser_result_schema')
    content = report.render_browser(result).encode('utf-8')
    target = folder / 'report.html'
    no_links(target)
    receipt = {'schemaVersion': 'demo1.answer-quality.report-manifest.v1',
               'sourceManifestHash': file_hash(manifest_path), 'reportHash': hashlib.sha256(content).hexdigest()}
    if target.exists():
        require(target.read_bytes() == content and read_json(folder / 'report-manifest.json') == receipt,
                'report_mismatch')
    else:
        with target.open('xb') as stream:
            stream.write(content)
        with (folder / 'report-manifest.json').open('xb') as stream:
            stream.write(canonical(receipt) + b'\n')
    return target
