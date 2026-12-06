"""Unit tests for stale-vs-live work journal advisories in agent_scope_lease.py."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_scope_lease as asl  # noqa: E402


def _write_journal(root: Path, task_id: str, paths: list[str], *, updated_at: str | None) -> None:
    tdir = root / asl.BASE / task_id
    tdir.mkdir(parents=True, exist_ok=True)
    doc = {
        "schemaVersion": "awx.work_journal.v1",
        "taskId": task_id,
        "agent": "codex",
        "purpose": f"test journal {task_id}",
        "plannedScope": paths,
        "status": "in_progress",
    }
    if updated_at is not None:
        doc["updatedAtUtc"] = updated_at
    (tdir / "journal.json").write_text(json.dumps(doc), encoding="utf-8")


def _write_claim(root: Path, task_id: str, path: str, *, released: bool = False) -> None:
    tdir = root / asl.BASE / task_id
    tdir.mkdir(parents=True, exist_ok=True)
    doc = {
        "schemaVersion": asl.CLAIM_SCHEMA,
        "taskId": task_id,
        "agent": "codex",
        "topic": task_id,
        "ownerId": f"owner-{task_id}",
        "released": released,
        "targets": [{"path": path}],
    }
    (tdir / f"scope-claim-{task_id}.json").write_text(json.dumps(doc), encoding="utf-8")


def test_stale_unclaimed_journal_becomes_non_blocking_advisory(tmp_path: Path):
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=72)).isoformat()
    _write_journal(tmp_path, "old-unclaimed-task", ["scripts/foo.py"], updated_at=old_ts)

    advs = asl.advisories_for(tmp_path, ["scripts/foo.py"], [])
    assert len(advs) == 1
    assert advs[0]["kind"] == "stale-journal-scope-overlap"
    assert advs[0]["blockingStrict"] is False
    assert advs[0]["staleCandidate"] is True
    assert advs[0]["ageHours"] >= 71.0


def test_recent_or_timestamp_missing_or_open_claim_journal_stays_strict_blocking(tmp_path: Path):
    recent_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()

    _write_journal(tmp_path, "recent-task", ["scripts/a.py"], updated_at=recent_ts)
    _write_journal(tmp_path, "notime-task", ["scripts/b.py"], updated_at=None)
    _write_journal(tmp_path, "claimed-old-task", ["scripts/c.py"], updated_at=old_ts)
    _write_claim(tmp_path, "claimed-old-task", "scripts/c.py", released=False)

    adv_a = asl.advisories_for(tmp_path, ["scripts/a.py"], [])
    assert len(adv_a) == 1 and adv_a[0]["kind"] == "journal-scope-overlap" and adv_a[0]["blockingStrict"] is True

    adv_b = asl.advisories_for(tmp_path, ["scripts/b.py"], [])
    assert len(adv_b) == 1 and adv_b[0]["kind"] == "journal-scope-overlap" and adv_b[0]["blockingStrict"] is True

    adv_c = asl.advisories_for(tmp_path, ["scripts/c.py"], [])
    assert any(a["kind"] == "claim-overlap" and a["blockingStrict"] is True for a in adv_c)
    assert any(a["kind"] == "journal-scope-overlap" and a["blockingStrict"] is True for a in adv_c)
