"""Project existing command receipts onto current hashes; claims alone never pass."""
from collections import Counter, defaultdict
from datetime import timedelta
import json
from pathlib import Path
import re
import time
from .common import bounded, digest, plain, read_json, utc, walk_files, write_json


def adjudicate(receipt, root, receipt_dir=None):
    contradictions, missing = [], []
    status = str(receipt.get("status","")).lower()
    code = receipt.get("exitCode")
    checked = receipt.get("verificationExitCode")
    totals = receipt.get("totals",{}) or {}
    if status == "passed" and (type(code) is int and code != 0 or type(checked) is int and checked != 0):
        contradictions.append("pass-with-nonzero-exit")
    if status == "passed" and (receipt.get("failures") or totals.get("failures",0) or totals.get("errors",0)):
        contradictions.append("pass-with-failing-tests")
    if type(code) is int and code != 0 and totals.get("tests",0)>totals.get("skipped",0) and not totals.get("failures",0) and not totals.get("errors",0):
        contradictions.append("tests-passed-wrapper-failed")
    if status in ("deferred","skipped"):
        return {"verdict":"DEFERRED","contradictions":contradictions,"evidence_needed":[]}
    identity = receipt.get("sourceIdentity",[])
    if not identity:
        missing.append("source-identity-missing")
    for row in identity:
        try:
            name = str(row["path"])
            if any(part.startswith(".env") or part in (".secrets","secrets") for part in Path(name).parts) or Path(name).suffix.lower() in (".key",".pem",".pfx",".p12",".jks"):
                raise ValueError("sensitive-path-refused")
            path = bounded(root,name)
            if not path.is_file() or digest(path.read_bytes()) != row.get("sha256"):
                missing.append("source-hash-drift")
        except (ValueError,OSError,KeyError,TypeError):
            missing.append("source-identity-invalid")
    if "sourceIdentityEnd" in receipt and receipt["sourceIdentityEnd"] != identity:
        missing.append("source-changed-during-run")
    if not missing:
        if receipt_dir is not None and receipt.get("contractBinding"):
            from run_verified_command import validate_bound_receipt
            confirmed = validate_bound_receipt(receipt_dir,expected_root=root)
            if not confirmed["ok"]:
                missing.append("bound-receipt-invalid")
        else:
            missing.append("bound-receipt-required")
    if contradictions:
        outcome = "FAIL"
    elif missing:
        outcome = "NOT_RUN"
    elif status in ("failed","timed_out","evidence_incomplete") or (type(code) is int and code != 0):
        outcome = "FAIL"
    elif status == "passed" and type(code) is int and code == 0 and type(checked) is int and checked == 0:
        outcome = "PASS"
    else:
        outcome = "NOT_RUN"
    return {"verdict":outcome,"contradictions":contradictions,"evidence_needed":sorted(set(missing))}


def verdict(root, output, days=7, now=None, max_seconds=30):
    now = utc(now)
    since = (now-timedelta(days=days)).timestamp()
    handoffs = Path(root)/"data/agent-handoff"
    claims, receipts = defaultdict(dict), defaultdict(list)
    diagnostics = {"unreadable":0,"partial":False}
    deadline = time.monotonic()+max_seconds
    for path in walk_files(handoffs,{"STATUS.md","EVIDENCE.md"},diagnostics,deadline):
        try:
            if path.is_symlink() or path.stat().st_mtime < since or path.stat().st_size > 2*1024*1024:
                continue
            text = path.read_text(encoding="utf-8-sig")
        except (OSError,UnicodeError) as error:
            diagnostics["unreadable"] += 1
            classes = diagnostics.setdefault("error_classes",{})
            key = "document:"+type(error).__name__
            classes[key] = classes.get(key,0)+1
            continue
        session = plain(path.parent).relative_to(root).as_posix()
        for match in re.finditer(r"\b(A[1-5])\s*[:|=-]?\s*(PASS|FAIL|NOT_RUN|DEFERRED)\b",text,re.I):
            claims[session].setdefault(match[1].upper(),set()).add(match[2].upper())
    for base in (handoffs,Path(root)/"var/verified-command",Path(root)/"var/selfimprove/verification"):
        if not base.exists():
            continue
        for path in walk_files(base,{"run.json","report.json"},diagnostics,deadline):
            try:
                if path.is_symlink() or path.stat().st_mtime < since or path.stat().st_size>2*1024*1024:
                    continue
                data = read_json(path)
                if not isinstance(data,dict) or "exitCode" not in data:
                    continue
                result = adjudicate(data,root,receipt_dir=plain(path.parent))
                result["source_file"] = plain(path).relative_to(root).as_posix()
                relative = plain(path).relative_to(root).parts
                if relative[:3] == ("data","agent-handoff","codex-autonomy") and len(relative)>3:
                    session = "/".join(relative[:4])
                elif relative[:2] == ("data","agent-handoff"):
                    session = "/".join(relative[:3])
                else:
                    session = "run:"+digest(plain(path.parent).relative_to(root).as_posix().encode())[:16]
                receipts[session].append(result)
            except (ValueError,TypeError,OSError) as error:
                diagnostics["unreadable"] += 1
                classes = diagnostics.setdefault("error_classes",{})
                key = "receipt:"+type(error).__name__
                classes[key] = classes.get(key,0)+1
    acceptance = {"A"+str(i):Counter() for i in range(1,6)}
    sessions = []
    for session in sorted(set(claims)|set(receipts)):
        runs = receipts[session]
        contradictions = sorted({c for run in runs for c in run["contradictions"]})
        mapped = {}
        for criterion, states in claims[session].items():
            if len(states) > 1:
                contradictions.append("conflicting-"+criterion+"-claims")
            claim = "FAIL" if "FAIL" in states else "DEFERRED" if "DEFERRED" in states else "NOT_RUN"
            # A passing command cannot prove every A1-A5 criterion. Explicit
            # criterion bindings are required before a PASS claim is promoted.
            mapped[criterion] = claim
            acceptance[criterion][claim] += 1
        sessions.append({"session":session,"acceptance":mapped,"runs":runs,
                         "contradictions":contradictions})
    result = {"sessions":sessions,"session_count":len(sessions),
              "acceptance":{key:dict(value) for key,value in acceptance.items()},
              "contradictions":sum(bool(s["contradictions"]) for s in sessions),**diagnostics}
    write_json(output/"verdict.json",result)
    return result
