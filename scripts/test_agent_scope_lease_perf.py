"""Focused bounded-scan and schema tests for agent_scope_lease hot reads."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import agent_scope_lease as scope  # noqa: E402


def _write_claim(path: Path, task_id: str) -> None:
    path.write_text(json.dumps({
        "schemaVersion": scope.CLAIM_SCHEMA,
        "taskId": task_id,
        "agent": "perf-test",
    }), encoding="utf-8")


def test_iter_claims_stops_after_bounded_matches(tmp_path, monkeypatch):
    base = tmp_path / scope.BASE
    for index in range(600):
        task = base / f"task-{index:03d}"
        task.mkdir(parents=True)
        _write_claim(task / "scope-claim-a.json", task.name)

    scanned = []
    real_scandir = os.scandir

    def counting_scandir(path):
        scanned.append(os.fspath(path))
        return real_scandir(path)

    monkeypatch.setattr(scope.os, "scandir", counting_scandir)
    claims = list(scope.iter_claims(tmp_path))

    assert len(claims) == 512
    task_dir_scans = {
        path for path in scanned
        if Path(path).parent == base and Path(path) != base
    }
    assert len(task_dir_scans) <= 512


def test_iter_task_docs_preserves_legacy_sorted_first_match_order(tmp_path):
    base = tmp_path / scope.BASE
    names = ["task-010", "task-002", "task-001", "task-020"]
    for name in names:
        folder = base / name
        folder.mkdir(parents=True)
        (folder / "journal.json").write_text(json.dumps({
            "taskId": name,
            "status": "in_progress",
        }), encoding="utf-8")

    paths = list(scope._iter_task_file_paths(tmp_path, "journal.json", limit=3))

    assert [path.parent.name for path in paths] == [
        "task-001", "task-002", "task-010"]


def test_who_activity_docs_matches_separate_bounded_iterators(tmp_path):
    base = tmp_path / scope.BASE
    first = base / "task-001"
    first.mkdir(parents=True)
    _write_claim(first / "scope-claim-b.json", "task-001")
    _write_claim(first / "scope-claim-a.json", "task-001")
    (first / "scope-claim-corrupt.json").write_text("not json", encoding="utf-8")
    (first / "journal.json").write_text(json.dumps({
        "taskId": "task-001", "status": "in_progress"}), encoding="utf-8")
    second = base / "task-002"
    second.mkdir()
    _write_claim(second / "scope-claim-c.json", "task-002")
    (second / "journal.json").write_text(json.dumps({
        "taskId": "task-002", "status": "closed"}), encoding="utf-8")

    expected_claims = list(scope.iter_claims(tmp_path))
    expected_journals = list(scope.iter_journals(tmp_path))

    assert scope._who_activity_docs(tmp_path, use_cache=False) == (
        expected_claims, expected_journals)


def test_who_activity_cache_hit_avoids_candidate_rereads(tmp_path, monkeypatch):
    task = tmp_path / scope.BASE / "task-001"
    task.mkdir(parents=True)
    _write_claim(task / "scope-claim-a.json", "task-001")
    (task / "journal.json").write_text(json.dumps({
        "taskId": "task-001", "status": "in_progress"}), encoding="utf-8")
    first = scope._who_activity_docs(tmp_path)
    assert (tmp_path / scope._WHO_ACTIVITY_REL).is_file()

    candidate_reads = []
    real_read_bytes = Path.read_bytes

    def counting_read_bytes(path):
        if path.name == "journal.json" or path.name.startswith("scope-claim-"):
            candidate_reads.append(str(path))
        return real_read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", counting_read_bytes)

    assert scope._who_activity_docs(tmp_path) == first
    assert candidate_reads == []


def test_who_activity_cache_invalidates_on_candidate_change(tmp_path):
    task = tmp_path / scope.BASE / "task-001"
    task.mkdir(parents=True)
    claim_path = task / "scope-claim-a.json"
    _write_claim(claim_path, "task-001")
    first = scope._who_activity_docs(tmp_path)

    _write_claim(claim_path, "task-001-changed-size")

    second = scope._who_activity_docs(tmp_path)
    assert second != first
    assert second[0][0]["taskId"] == "task-001-changed-size"


def test_who_compact_output_schema_keys_are_stable(tmp_path, monkeypatch):
    monkeypatch.setattr(scope, "lease_summary", lambda root, use_cache=True: {
        "sourceLeaseActiveCount": 0,
        "sourceLeaseExpiredCount": 0,
        "sourceLeaseCorruptCount": 0,
        "sourceLeaseBlockingCount": 0,
        "sourceLeases": [],
    })
    monkeypatch.setattr(scope, "iter_claims", lambda root: iter(()))
    monkeypatch.setattr(scope, "iter_journals", lambda root: iter(()))
    stdout = io.StringIO()

    with contextlib.redirect_stdout(stdout):
        rc = scope.main(["--root", str(tmp_path), "who", "--json"])

    assert rc == 0
    payload = json.loads(stdout.getvalue())
    assert list(payload) == [
        "schemaVersion", "action", "view", "leaseCounts",
        "leaseLifecycleCounts", "leases", "leasesOmitted", "claims",
        "claimsOmitted", "claimCounts", "activeJournals",
        "activeJournalCount", "limit", "hint",
    ]
    assert payload["schemaVersion"] == scope.SCHEMA
    assert payload["action"] == "who"
