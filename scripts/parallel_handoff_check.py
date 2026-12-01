#!/usr/bin/env python3
"""Read-only candidate assembly audit. JSON stdout; 0=PASS, 7=FAIL/HOLD, 2=UNKNOWN.

Consumes explicit awx.parallel-candidate-review.v1 manifests. Reuses the native
work_journal acceptance adapter and its complete bound-receipt validator.
PASS describes this snapshot only; it grants no installation/lease authority.
No discovery, writes, process control, service calls or automatic remediation.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
from datetime import datetime, timezone
import hashlib
import importlib
import json
from pathlib import Path
import re

SCHEMA = "awx.parallel-candidate-review.v1"
REPORT_SCHEMA = "awx.parallel-candidate-audit.v1"
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
SHA = re.compile(r"[0-9a-f]{64}\Z")
MAX_FILES = 200
MAX_BYTES = 2 * 1024 * 1024


def native_modules():
    sys.dont_write_bytecode = True
    # Two explicit layouts: proposed scripts installation, isolated ctrl02 copy.
    here = Path(__file__).resolve()
    directory = here.parent if here.parent.name == "scripts" else here.parents[4] / "scripts"
    if not (directory / "work_journal.py").is_file():
        raise ImportError("native-adapter-unavailable")
    sys.path.insert(0, str(directory))
    journal = importlib.import_module("work_journal")
    runner = importlib.import_module("run_verified_command")
    if any(Path(module.__file__).resolve().parent != directory.resolve() for module in (journal, runner)):
        raise ImportError("native-module-location-mismatch")
    return journal, runner


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate-json-key")
        result[key] = value
    return result


class Audit:
    def __init__(self, root, now, max_age):
        self.root, self.now, self.max_age = Path(root).resolve(), now, max_age
        self.journal, self.runner = native_modules()
        self.observed, self.issues, self.held = {}, [], []
        self.identity_conflicts = []

    def issue(self, code, lane=None, path=None, severity="UNKNOWN"):
        row = {"code": code, "severity": severity}
        if lane is not None:
            row["laneId"] = lane
        if path is not None:
            row["path"] = path
        self.issues.append(row)

    def path(self, name):
        # Existing protected-reference gate is retained, never relaxed here.
        if (not isinstance(name, str) or not name or "\\" in name or ":" in name or
                any(p in ("", ".", "..") for p in name.split("/"))):
            raise ValueError("noncanonical-path")
        path = self.journal.ref_path(self.root, name)
        current = self.root
        for part in name.split("/"):
            current = current / part
            try:
                stat = current.lstat()
            except FileNotFoundError:
                continue
            if current.is_symlink() or getattr(stat, "st_file_attributes", 0) & 1024:
                raise ValueError("reparse-path")
        return path

    def read(self, name, missing=False, limit=MAX_BYTES):
        path = self.path(name)
        try:
            if path.stat().st_size > limit:
                raise ValueError("oversize-input")
            data = self.runner.exact_file(self.root, name).read_bytes()
            digest = hashlib.sha256(data).hexdigest()
        except FileNotFoundError:
            if not missing:
                raise
            data, digest = None, None
        if name in self.observed and self.observed[name] != digest:
            raise ValueError("input-changed")
        self.observed[name] = digest
        return data, digest

    def document(self, name):
        raw, digest = self.read(name, limit=256 * 1024)
        doc = json.loads(raw, object_pairs_hook=unique_pairs)
        if not isinstance(doc, dict):
            raise ValueError("object-required")
        return doc, digest

    def fresh(self, value):
        try:
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return stamp.tzinfo is not None and 0 <= (self.now - stamp).total_seconds() <= self.max_age
        except (ValueError, TypeError, AttributeError):
            return False

    def ownership(self, lane):
        key = lane["laneId"]
        observation = lane.get("ownershipObservation")
        if not isinstance(observation, dict) or not self.fresh(observation.get("capturedAtUtc")):
            self.issue("OWNERSHIP_UNKNOWN_OR_STALE", key)
            return
        try:
            doc, digest = self.document(observation["ref"])
            if digest != observation.get("sha256"):
                self.issue("OWNERSHIP_SNAPSHOT_SHA_MISMATCH", key, severity="FAIL")
                return
            claims = doc.get("claims")
            if (doc.get("schemaVersion") != "awx.agent-scope-lease.v1" or doc.get("action") != "show" or
                    doc.get("taskId") != lane["taskId"] or not isinstance(claims, list) or not claims):
                self.issue("OWNERSHIP_SNAPSHOT_INCOMPLETE", key)
                return
            for row in claims:
                claim = row.get("claim") if isinstance(row, dict) else None
                if (not isinstance(claim, dict) or claim.get("schemaVersion") != "awx.agent-scope-claim.v1" or
                        claim.get("taskId") != lane["taskId"] or
                        claim.get("agent") != lane["authorId"]):
                    self.issue("OWNERSHIP_IDENTITY_UNKNOWN", key)
                elif claim.get("released") is False or row.get("leaseStatus") in ("active", "expired", "corrupt"):
                    self.issue("OWNERSHIP_UNRELEASED", key, severity="FAIL")
                elif claim.get("released") is not True or row.get("leaseStatus") != "absent":
                    self.issue("OWNERSHIP_STATE_UNKNOWN", key)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.issue("OWNERSHIP_UNREADABLE", key)

    def lane(self, lane, all_targets):
        key = lane.get("laneId")
        safe_key = key if isinstance(key, str) and ID.fullmatch(key) else None
        state = lane.get("handoffStatus", "UNKNOWN")
        if state in ("HOLD", "DENIED", "BLOCKED"):
            # A later PASS cannot authorize reading a held candidate. Consume
            # declared status only; skip its source/test/receipt/ownership files.
            self.issue("HANDOFF_HOLD", safe_key, severity="HOLD")
            self.held.append({"laneId": safe_key, "handoffStatus": state, "evidenceRead": "SKIPPED"})
            return
        if state != "READY":
            self.issue("HANDOFF_NOT_READY", safe_key,
                       severity="FAIL" if state in ("FAIL", "INVALIDATED") else "UNKNOWN")
            return
        if not all(isinstance(lane.get(k), str) and ID.fullmatch(lane[k])
                   for k in ("laneId", "taskId", "candidateId", "authorId")):
            self.issue("LANE_IDENTITY_MISSING")
            return
        targets, tests = lane.get("targets"), lane.get("testFiles")
        if (not isinstance(targets, list) or not targets or not isinstance(tests, list) or not tests or
                len(targets) + len(tests) > MAX_FILES):
            self.issue("FILE_SET_MISSING_OR_OVERSIZE", key)
            return
        latest, names = [], []
        for row in targets:
            try:
                name, candidate = row["path"], row["candidatePath"]
                self.path(name)
                self.path(candidate)
                # Windows names are case insensitive; prefix reservations overlap.
                folded = name.casefold()
                for old, old_lane in all_targets:
                    if folded == old or folded.startswith(old + "/") or old.startswith(folded + "/"):
                        self.issue("TARGET_OVERLAP", key, name, "FAIL")
                all_targets.append((folded, key))
                if name.casefold() == candidate.casefold():
                    self.issue("CANDIDATE_IS_SOURCE", key, name, "FAIL")
                    continue
                expected = row["candidateSha256"]
                preimage = row["preimageSha256"]  # null is an explicitly absent new source.
                if not SHA.fullmatch(expected) or (preimage is not None and not SHA.fullmatch(preimage)):
                    raise ValueError("invalid-sha")
                _, actual = self.read(candidate)
                if actual != expected:
                    self.issue("CANDIDATE_SHA_MISMATCH", key, candidate, "FAIL")
                _, current = self.read(name, missing=True)
                if current != preimage:
                    self.issue("EARLY_SOURCE_APPLICATION" if current == expected else "PREIMAGE_MISMATCH",
                               key, name, "FAIL")
                latest.append({"path": candidate, "currentSha256": expected})
                names.append(candidate)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                self.issue("TARGET_EVIDENCE_UNKNOWN", key)
        for row in tests:
            try:
                name, expected = row["path"], row["sha256"]
                if not SHA.fullmatch(expected):
                    raise ValueError("invalid-sha")
                _, actual = self.read(name)
                if actual != expected:
                    self.issue("TEST_SHA_MISMATCH", key, name, "FAIL")
                latest.append({"path": name, "currentSha256": expected})
                names.append(name)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                self.issue("TEST_EVIDENCE_UNKNOWN", key)
        if len({n.casefold() for n in names}) != len(names):
            self.issue("FILE_SET_DUPLICATE", key, severity="FAIL")
        if len(latest) != len(targets) + len(tests):
            self.issue("ACCEPTANCE_NOT_CHECKED_INCOMPLETE_FILES", key)
        else:
            try:
                # Existing native claim format. No PASS string/exit-only fallback.
                claim_ref = lane["acceptanceRef"]
                self.document(claim_ref)
                journal = {"taskId": lane["taskId"], "agent": lane["authorId"], "plannedScope": names}
                rows = self.journal._acceptance_evidence(self.root, journal, [claim_ref], latest)
                if len(rows) != 1 or rows[0].get("status") != "PASS":
                    self.issue("BOUND_ACCEPTANCE_NOT_PASS", key, severity="FAIL")
                elif rows[0].get("candidateId") != lane["candidateId"]:
                    self.issue("CANDIDATE_ID_MISMATCH", key, severity="FAIL")
            except (OSError, ValueError, KeyError, TypeError, AttributeError, ImportError):
                self.issue("ACCEPTANCE_UNKNOWN", key)
        self.ownership(lane)

    def plan_lanes(self, expected, lanes):
        """Collect metadata first. Any explicit HOLD skips all evidence IO.

        This only defers this manifest's integration audit. It never controls
        real work queues, native permissions or other sessions.
        """
        def identity(row):
            value = row.get("laneId") if isinstance(row, dict) else None
            return value.casefold() if isinstance(value, str) and ID.fullmatch(value) else None

        rows = lanes if isinstance(lanes, list) else []
        groups, holds = {}, []
        for row in rows:
            if not isinstance(row, dict):
                self.issue("LANE_OBJECT_REQUIRED")
                continue
            key = identity(row)
            if key is not None:
                groups.setdefault(key, []).append(row)
            if row.get("handoffStatus") in ("HOLD", "DENIED", "BLOCKED"):
                self.lane(row, [])  # Existing hold branch records metadata only.
                holds.append(row)

        expected_ok = (isinstance(expected, list) and 0 < len(expected) <= 64 and
                       all(isinstance(value, str) and ID.fullmatch(value) for value in expected) and
                       len({value.casefold() for value in expected}) == len(expected))
        plan_ok = expected_ok and isinstance(lanes, list) and len(lanes) <= 64
        if not plan_ok:
            self.issue("MANIFEST_LANE_SET_INVALID")
        actual = [row.get("laneId") for row in rows if isinstance(row, dict) and identity(row) is not None]
        if (any(len(group) > 1 for group in groups.values()) or
                expected_ok and (len(actual) != len(rows) or set(actual) != set(expected))):
            self.issue("LANE_SET_INCOMPLETE_OR_DUPLICATE", severity="FAIL")
        self.identity_conflicts = [
            {"identityKey": key, "kind": "alias" if len({r["laneId"] for r in group}) > 1 else "duplicate",
             "declaredLaneIds": [r["laneId"] for r in group]}
            for key, group in groups.items() if len(group) > 1]

        for row in rows:
            if isinstance(row, dict) and row.get("handoffStatus") not in ("READY", "HOLD", "DENIED", "BLOCKED"):
                self.lane(row, [])  # Non-READY status also requires no evidence.

        # Declared names cannot prove filesystem independence without probes.
        # A HOLD therefore leaves the entire evidence phase explicitly NOT_RUN.
        if self.held:
            return []

        admitted = []
        for row in rows:
            if not isinstance(row, dict) or row.get("handoffStatus") != "READY":
                continue
            key = identity(row)
            if (not plan_ok or key is None or row["laneId"] not in expected or
                    len(groups.get(key, [])) != 1):
                self.issue("LANE_EVIDENCE_QUARANTINED", row.get("laneId") if key is not None else None)
                continue
            admitted.append(row)
        return admitted

    def run(self, manifest_name):
        lanes, all_targets, checked_lanes = [], [], 0
        try:
            manifest, _ = self.document(manifest_name)
            expected, lanes = manifest.get("expectedLaneIds"), manifest.get("lanes")
            if manifest.get("schemaVersion") != SCHEMA or manifest.get("mode") != "candidate-only":
                raise ValueError("manifest-schema-or-mode")
            for lane in self.plan_lanes(expected, lanes):
                checked_lanes += 1
                self.lane(lane, all_targets)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.issue("MANIFEST_UNKNOWN_OR_INVALID")
        # Recheck exactly the observed inputs. No registry discovery or retries.
        observed = list(self.observed.items())
        for name, digest in observed:
            try:
                self.read(name, missing=digest is None)
            except (OSError, ValueError, TypeError):
                self.issue("INPUT_CHANGED_OR_UNAVAILABLE", path=name)
        result = ("HOLD" if self.held else "FAIL" if any(i["severity"] == "FAIL" for i in self.issues)
                  else "UNKNOWN" if self.issues else "PASS")
        evidence_status = result if checked_lanes else "NOT_RUN"
        return {"schemaVersion": REPORT_SCHEMA, "result": result,
                "checkedAtUtc": self.now.isoformat(), "manifest": manifest_name,
                "scope": "explicit-candidate-manifest-snapshot", "issues": self.issues, "heldLanes": self.held,
                "identityConflicts": self.identity_conflicts,
                "evidenceChecks": {"status": evidence_status, "phaseEntered": bool(checked_lanes),
                                   "admittedLaneCount": checked_lanes,
                                   "reason": "explicit-hold-manifest" if self.held else "native-per-lane-checks" if checked_lanes else "no-admitted-ready-lane",
                                   "heldAliasIdentityProbes": "NOT_RUN"},
                "observedFileCount": len(self.observed), "laneCount": len(lanes) if isinstance(lanes, list) else 0,
                "completionStages": {"candidateAssembly": result, "independentAcceptance": "NOT_RUN",
                                     "fileReadHashReceiptOwnershipChecks": evidence_status,
                                     "sourceApplication": "NOT_RUN", "runtimeVerification": "NOT_RUN"},
                "ownershipBasis": "explicit caller-captured native show snapshot; not live ownership authority",
                "receiptValidator": "work_journal._acceptance_evidence -> run_verified_command.validate_bound_receipt",
                "grantsAuthority": False, "mutationCount": 0}


def audit(root, manifest_name, *, now=None, max_age=3600):
    if type(max_age) is not int or not 1 <= max_age <= 86400:
        raise ValueError("invalid-max-age")
    return Audit(root, now or datetime.now(timezone.utc), max_age).run(manifest_name)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--manifest", required=True, help="canonical root-relative manifest path")
    parser.add_argument("--max-age-seconds", type=int, default=3600)
    args = parser.parse_args(argv)
    try:
        result = audit(args.root, args.manifest, max_age=args.max_age_seconds)
    except (ImportError, OSError, ValueError, AttributeError):
        result = {"schemaVersion": REPORT_SCHEMA, "result": "UNKNOWN",
                  "issues": [{"code": "NATIVE_ADAPTER_UNAVAILABLE_OR_INVALID_REQUEST", "severity": "UNKNOWN"}],
                  "grantsAuthority": False, "mutationCount": 0}
    print(json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2))
    return {"PASS": 0, "FAIL": 7, "HOLD": 7, "UNKNOWN": 2}[result["result"]]


if __name__ == "__main__":
    sys.exit(main())
