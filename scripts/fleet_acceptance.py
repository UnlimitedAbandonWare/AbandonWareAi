"""Bind independent checklist coverage to one attempt without changing native receipts."""
import hashlib
import json
from pathlib import Path
import re


def expanded(job):
    full = job.get("fullAcceptance") or job.get("full_acceptance")
    direct = job.get("acceptance")
    extra = job.get("nextCheck") or job.get("next_check") or []
    return bool((job.get("reviewRunId") == job.get("run_id") and job.get("reviewAcceptance"))
                or job.get("omittedAcceptance") or job.get("omitted_acceptance")
                or job.get("fullAcceptanceRef") or job.get("full_acceptance_ref")
                or (full and (not isinstance(full, list) or not isinstance(direct, list)
                              or sorted(map(str, full)) != sorted(map(str, direct))))
                or (extra and any(c not in (direct or []) for c in (extra if isinstance(extra, list) else [extra]))))


def required(job, spec=None):
    """Read the digest-bound replacement file, never a predecessor PASS flag."""
    from devin_context_reset_plan import _check_line
    sources = [job, spec or {}]
    rid = job.get("run_id")
    refs = {src.get(k) for src in sources for k in ("fullAcceptanceRef", "full_acceptance_ref") if src.get(k)}
    if refs:
        from devin_fleet_rebalancer import _load_sidecar_ref
        ref = next(iter(refs))
        p = Path(ref)
        if (len(refs) != 1 or p.parent.name != "recovery-specs" or p.resolve() != p.absolute()
                or not re.fullmatch(r"[\w.-]+-[0-9a-f]{12}\.json", p.name)):
            raise ValueError("invalid_acceptance_reference")
        doc = _load_sidecar_ref(dict(job, fullAcceptanceRef=ref), spec or {}, old_run_id=rid)
        matches = [h for h in job.get("replacementHistory") or [] if isinstance(h, dict)
                   and h.get("newRunId") == rid and h.get("replacedRunId") == doc.get("replaces")]
        # Older replacements stored the ref only on the current job. Require matching inline checks too.
        if (not rid or not doc.get("fullAcceptance") or len(matches) != 1
                or matches[0].get("fullAcceptanceRef", ref) != ref
                or ("fullAcceptanceRef" not in matches[0] and (
                    job.get("fullAcceptanceRef") != ref or job.get("fullAcceptance") != doc["fullAcceptance"]))):
            raise ValueError("unconfirmed_acceptance_reference")
        sources.append(doc)
    if job.get("reviewRunId") == rid and job.get("reviewAcceptance"):
        sources.append({"acceptance": job["reviewAcceptance"]})
    checks = {}
    for src in sources:
        for key in ("fullAcceptance", "full_acceptance", "acceptance", "omittedAcceptance",
                    "omitted_acceptance", "nextCheck", "next_check"):
            values = src.get(key) or []
            if key in ("nextCheck", "next_check") and not isinstance(values, list):
                values = [values]
            if not isinstance(values, list):
                raise ValueError("invalid_acceptance_list")
            for item in values:
                line = _check_line(item)
                if not line:
                    raise ValueError("invalid_acceptance_item")
                checks[line] = None
    return list(checks)


def binding(job, spec=None):
    import sol62_fallback_executor as sol
    paths = job.get("allowed_paths") or []
    current = sol._scoped_hashes(paths, sol.REPO_ROOT)
    base = sol._current_head(sol.REPO_ROOT)
    if (not base or set(current) != set(paths) or (job.get("access") == "edit" and not paths)
            or not (job.get("run_id") or job.get("worker"))):
        raise ValueError("unconfirmed_acceptance_scope")
    return dict(worker=job.get("worker"), run=job.get("run_id") or "", base=base, paths=current,
                checks=required(job, spec), epoch=job.get("instructionEpoch", 1), result=job.get("resultSha256"),
                ref=job.get("fullAcceptanceRef") or job.get("full_acceptance_ref"), access=job.get("access"))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def missing(job, spec=None):
    if not (expanded(job) or expanded(spec or {}) or job.get("acceptanceCoverage")):
        return False
    try:
        return not job.get("acceptanceCoverage") or job["acceptanceCoverage"] != digest(binding(job, spec))
    except (OSError, RuntimeError, TypeError, ValueError):
        return True


def record(job, result):
    """Only the independent verifier's projection may close expanded checks."""
    job.pop("acceptanceCoverage", None)
    try:
        expected = binding(job)
        handoff = result.get("handoff") or {}
        ver = result.get("verification") or {}
        checks = ver.get("checks")
        if (result.get("accepted") is True and result.get("stage") == "PASS"
                and ver.get("independentSession") is True and ver.get("ok") is True
                and ver.get("verdict") == "PASS" and (ver.get("threadId") or ver.get("sessionDir"))
                and handoff.get("originalRunId") == expected["run"] and handoff.get("worker") == expected["worker"]
                and handoff.get("baseCommit") == expected["base"] and ver.get("livePostimages") == expected["paths"]
                and expected["checks"] and handoff.get("acceptance") == expected["checks"]
                and isinstance(checks, list) and all(isinstance(c, dict) and c.get("result") == "PASS"
                    and isinstance(c.get("evidence"), str) and c["evidence"].strip() for c in checks)
                and sorted(c.get("check") for c in checks) == sorted(expected["checks"])):
            job["acceptanceCoverage"] = digest(expected)
            return True
    except (OSError, RuntimeError, TypeError, ValueError):
        pass
    return False


def native_review(job, row):
    """No model switch. Verify an accepted, exact native result once per fingerprint."""
    key = job.get("pendingAcceptanceReview")
    for source in (job, row):
        if (str(source.get("httpStatus") or source.get("statusCode")) in {"401", "403", "429"}
                or re.search(r"401|403|429|auth[_-]failed|rate[_-]limit|stop_no_retry",
                             str(source.get("reason") or "") + " " + str(source.get("verdict") or ""), re.I)):
            return False
    if not (key and key != job.get("attemptedAcceptanceReview") and row.get("run_id") == job.get("run_id")
            and row.get("terminal") is True and row.get("returned") is True and row.get("state") == "DONE"
            and row.get("accepted") is True and row.get("acceptanceStatus") == "PASS"
            and not row.get("fallbackProvider") and row.get("sessionId") == job.get("nativeReviewSession")
            and row.get("sessionId") and job.get("stage") == "REVIEW" and job.get("resultSha256")):
        return False
    try:
        return key == digest(binding(job))
    except (OSError, RuntimeError, TypeError, ValueError):
        return False
