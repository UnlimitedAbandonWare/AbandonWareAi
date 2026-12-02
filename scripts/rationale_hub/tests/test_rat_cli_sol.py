"""Hourly CLI regression checks using a private store and offline stage fixtures."""
import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture()
def hourly(tmp_path, monkeypatch):
    """Keep CLI stages away from Git, providers, and the real hub store."""
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    monkeypatch.setenv("RAT_ROOT", str(tmp_path))
    monkeypatch.setenv("RAT_STORE", str(tmp_path / "store"))
    for name in ("rat_cli", "rat_core", "collect"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    cli = importlib.import_module("rat_cli")
    calls = []
    snap = {"ts": "2026-11-10T11:34:00+09:00", "hour": "20261110-11"}

    def stage(name, value):
        def run(*args, **kwargs):
            calls.append(name)
            return value
        return run

    monkeypatch.setattr(cli.core, "load_config_notes", stage("notes", {}))
    monkeypatch.setattr(cli.core, "index_backups", stage("index", {"created": 0}))
    monkeypatch.setattr(cli.collect, "record_task_samples", stage("samples", {"sampled": 0}))
    monkeypatch.setattr(cli.collect, "write_snapshot", stage("snapshot", snap))
    monkeypatch.setattr(cli.collect, "render_md", lambda s: "# snapshot " + s["hour"])
    monkeypatch.setattr(cli.core, "ledger_sync", stage("ledger", {"synced": 0}))
    monkeypatch.setattr(cli.core, "gh_authenticated", lambda: (False, "gh_not_logged_in"))
    original_flush = cli.core.flush_issues

    def flush():
        calls.append("flush")
        return original_flush()

    monkeypatch.setattr(cli.core, "flush_issues", flush)
    return cli, snap, calls


def pending(cli):
    """Read only fixture queue entries."""
    return [json.loads(p.read_text(encoding="utf-8"))
            for p in (cli.core.STORE / "issues" / "pending").glob("*.json")]


def test_hourly_preserves_existing_result_values(hourly):
    cli, snap, calls = hourly
    result = cli.cmd_hourly()
    assert result["index"] == {"created": 0}
    assert result["samples"] == {"sampled": 0}
    assert result["snapshot"] == snap["hour"]
    assert result["ledger"] == {"synced": 0}
    assert result["flush"]["reason"] == "gh_not_logged_in"
    assert calls == ["notes", "index", "samples", "snapshot", "ledger", "flush"]


def test_hourly_daily_issue_key(hourly):
    cli, _, _ = hourly
    cli.cmd_hourly()
    items = pending(cli)
    assert len(items) == 1
    assert items[0]["kind"] == "issue" and items[0]["key"] == "daily-2026-11-10"


def test_hourly_known_daily_key_enqueues_comment(hourly):
    cli, _, _ = hourly
    cli.core.atomic_write(cli.core.STORE / "issues" / "index.json",
                          json.dumps({"daily-2026-11-10": {"number": 7}}))
    cli.cmd_hourly()
    assert [item["kind"] for item in pending(cli)] == ["comment"]


def test_hourly_main_outputs_one_json_object(hourly, monkeypatch):
    cli, _, _ = hourly
    output = []
    monkeypatch.setattr(cli, "pj", lambda obj: output.append(json.dumps(obj)))
    assert cli.main(["hourly"]) == 0
    assert len(output) == 1
    assert {"index", "samples", "snapshot", "ledger", "flush"} <= json.loads(output[0]).keys()


@pytest.mark.parametrize("owner,attribute,step", [
    ("core", "load_config_notes", "index"),
    ("core", "index_backups", "index"),
    ("collect", "record_task_samples", "samples"),
    ("collect", "write_snapshot", "snapshot"),
    ("core", "ledger_sync", "ledger"),
    ("collect", "render_md", "enqueue"),
    ("core", "flush_issues", "flush"),
])
def test_each_stage_failure_is_isolated(hourly, monkeypatch, owner, attribute, step):
    cli, _, calls = hourly
    output = []
    private = "private-fixture-value-123456789"

    def broken(*args, **kwargs):
        calls.append(step)
        raise RuntimeError(private)

    monkeypatch.setattr(getattr(cli, owner), attribute, broken)
    monkeypatch.setattr(cli, "pj", output.append)
    assert cli.main(["hourly"]) == 2
    assert len(output) == 1
    result = output[0]
    assert {"index", "samples", "snapshot", "ledger", "flush"} <= result.keys()
    assert result["steps"][step] == "error:RuntimeError"
    assert "ledger" in calls and "flush" in calls
    assert private not in json.dumps(result)


@pytest.mark.parametrize("result", [{"synced": 0, "error": "secret_guard_block"},
                                  {"synced": 0, "error": "ref_race"}])
def test_reported_ledger_failure_is_partial(hourly, monkeypatch, result):
    cli, _, calls = hourly
    output = []
    monkeypatch.setattr(cli.core, "ledger_sync", lambda: result)
    monkeypatch.setattr(cli, "pj", output.append)
    assert cli.main(["hourly"]) == 2
    assert output[0]["steps"]["ledger"].startswith("error:")
    assert "flush" in calls


def test_reported_flush_failure_is_partial(hourly, monkeypatch):
    cli, _, _ = hourly
    output = []
    monkeypatch.setattr(cli.core, "flush_issues", lambda: {"flushed": 0, "results": ["ERR fixture"]})
    monkeypatch.setattr(cli, "pj", output.append)
    assert cli.main(["hourly"]) == 2
    assert output[0]["steps"]["flush"].startswith("error:")


def test_pending_daily_issue_same_hour_is_idempotent(hourly):
    cli, _, _ = hourly
    cli.cmd_hourly()
    before = pending(cli)
    cli.cmd_hourly()
    assert pending(cli) == before


def test_unpublished_daily_issue_absorbs_next_hour_without_comment(hourly):
    cli, snap, _ = hourly
    cli.cmd_hourly()
    snap.update(hour="20261110-12", ts="2026-11-10T12:34:00+09:00")
    cli.cmd_hourly()
    items = pending(cli)
    assert len(items) == 1 and items[0]["kind"] == "issue"
    assert snap["hour"] in items[0]["body"]


@pytest.mark.parametrize("sent", [False, True])
def test_comment_same_hour_is_idempotent_in_pending_or_sent(hourly, sent):
    cli, _, _ = hourly
    cli.core.atomic_write(cli.core.STORE / "issues" / "index.json",
                          json.dumps({"daily-2026-11-10": {"number": 7}}))
    cli.cmd_hourly()
    if sent:
        source = next((cli.core.STORE / "issues" / "pending").glob("*.json"))
        source.rename(cli.core.STORE / "issues" / "sent" / source.name)
    before = pending(cli)
    cli.cmd_hourly()
    assert pending(cli) == before


def test_next_day_uses_distinct_daily_key(hourly):
    cli, snap, _ = hourly
    cli.cmd_hourly()
    snap.update(hour="20261111-00", ts="2026-11-11T00:01:00+09:00")
    cli.cmd_hourly()
    cli.cmd_hourly()
    assert sorted(i["key"] for i in pending(cli)) == ["daily-2026-11-10", "daily-2026-11-11"]


def test_comment_cap_merges_oldest_without_losing_bodies_or_unrelated_items(hourly):
    cli, _, _ = hourly
    key = "daily-2026-11-10"
    cli.core.atomic_write(cli.core.STORE / "issues" / "index.json", json.dumps({key: {"number": 7}}))
    for i in range(60):
        cli.core.enqueue_issue(f"legacy-{i:03}", f"payload-{i:03}", kind="comment", key=key)
    unrelated = cli.core.enqueue_issue("unrelated", "keep", kind="comment", key="manual")
    cli.cmd_hourly()
    items = pending(cli)
    comments = [i for i in items if i["kind"] == "comment" and i["key"].startswith("daily-")]
    assert len(comments) == 48
    combined = "\n".join(i["body"] for i in comments)
    assert all(f"payload-{i:03}" in combined for i in range(60))
    assert unrelated in items


def test_legacy_comment_title_prevents_duplicate(hourly):
    cli, snap, _ = hourly
    key = "daily-2026-11-10"
    cli.core.atomic_write(cli.core.STORE / "issues" / "index.json", json.dumps({key: {"number": 7}}))
    cli.core.enqueue_issue(f"[rationale] {snap['hour']}", "old body", kind="comment", key=key)
    cli.cmd_hourly()
    assert len(pending(cli)) == 1


def test_corrupt_pending_does_not_skip_flush_stage(hourly):
    cli, _, _ = hourly
    cli.core.atomic_write(cli.core.STORE / "issues" / "pending" / "bad.json", "{bad")
    result = cli.cmd_hourly()
    assert result["steps"]["enqueue"].startswith("error:")
    assert result["steps"]["flush"] == "error:JSONDecodeError"


def test_full_queue_with_distinct_days_defers_new_comment(hourly):
    cli, _, _ = hourly
    keys = [f"daily-2026-{month:02}-{day:02}" for month in (1, 2) for day in range(1, 25)]
    known = {k: {"number": i + 1} for i, k in enumerate(keys + ["daily-2026-11-10"])}
    cli.core.atomic_write(cli.core.STORE / "issues" / "index.json", json.dumps(known))
    for key in keys:
        cli.core.enqueue_issue("old", "keep " + key, kind="comment", key=key)
    result = cli.cmd_hourly()
    assert len(pending(cli)) == 48
    assert result["steps"]["enqueue"].startswith("error:")


def test_legacy_orphan_comments_fold_into_pending_daily_issue(hourly, monkeypatch):
    cli, _, _ = hourly
    key = "daily-2026-11-10"
    cli.core.enqueue_issue("daily", "original", key=key)
    cli.core.enqueue_issue("old", "legacy-body", kind="comment", key=key)

    def flush():
        items = pending(cli)
        assert [i["kind"] for i in items] == ["issue"]
        return {"flushed": 0}

    monkeypatch.setattr(cli.core, "flush_issues", flush)
    result = cli.cmd_hourly()
    assert result["steps"]["flush"] == "ok"
    assert "legacy-body" in pending(cli)[0]["body"]


def test_sent_issue_missing_index_does_not_publish_duplicate(hourly, monkeypatch):
    cli, _, _ = hourly
    key = "daily-2026-11-10"
    cli.core.enqueue_issue("already sent", "old", key=key)
    source = next((cli.core.STORE / "issues" / "pending").glob("*.json"))
    source.rename(cli.core.STORE / "issues" / "sent" / source.name)
    cli.core.enqueue_issue("retry", "would duplicate", key=key)
    published = []
    monkeypatch.setattr(cli.core, "flush_issues", lambda: published.append(True) or {"flushed": 1})
    result = cli.cmd_hourly()
    assert result["steps"]["enqueue"].startswith("error:")
    assert result["steps"]["flush"].startswith("error:")
    assert published == []


def test_indexed_issue_retry_becomes_comment(hourly):
    cli, _, _ = hourly
    key = "daily-2026-11-10"
    cli.core.atomic_write(cli.core.STORE / "issues" / "index.json", json.dumps({key: {"number": 7}}))
    cli.core.enqueue_issue("retry", "keep update", key=key)
    cli.cmd_hourly()
    assert all(i["kind"] == "comment" for i in pending(cli))
    assert any("keep update" in i["body"] for i in pending(cli))


def test_legacy_orphans_without_parent_become_one_issue(hourly):
    cli, _, _ = hourly
    key = "daily-2026-11-10"
    for i in range(3):
        cli.core.enqueue_issue(f"legacy-{i}", f"body-{i}", kind="comment", key=key)
    cli.cmd_hourly()
    items = pending(cli)
    assert len(items) == 1 and items[0]["kind"] == "issue"
    assert all(f"body-{i}" in items[0]["body"] for i in range(3))


def test_merged_hour_remains_idempotent(hourly):
    cli, snap, _ = hourly
    key = "daily-2026-11-10"
    cli.core.atomic_write(cli.core.STORE / "issues" / "index.json", json.dumps({key: {"number": 7}}))
    for i in range(60):
        cli.core.enqueue_issue(f"legacy-{i}", f"body-{i}", kind="comment", key=key,
                               record=f"hourly-20261110-{i:02}")
    original = {i["id"]: i for i in pending(cli)}
    cli.cmd_hourly()
    remaining = pending(cli)
    removed = next(i for key, i in original.items() if key not in {r["id"] for r in remaining})
    snap["hour"] = removed["record"][7:]
    cli.cmd_hourly()
    assert pending(cli) == remaining


def test_merge_write_failure_keeps_all_source_files(hourly, monkeypatch):
    cli, _, _ = hourly
    key = "daily-2026-11-10"
    cli.core.atomic_write(cli.core.STORE / "issues" / "index.json", json.dumps({key: {"number": 7}}))
    for i in range(49):
        cli.core.enqueue_issue(f"old-{i}", f"body-{i}", kind="comment", key=key)
    directory = cli.core.STORE / "issues" / "pending"
    before = {p.name: p.read_bytes() for p in directory.glob("*.json")}

    def unavailable(*args, **kwargs):
        raise OSError("fixture disk unavailable")

    monkeypatch.setattr(cli.core, "atomic_write", unavailable)
    result = cli.cmd_hourly()
    assert result["steps"]["enqueue"] == "error:OSError"
    assert {p.name: p.read_bytes() for p in directory.glob("*.json")} == before


@pytest.mark.parametrize("failed", [False, True])
def test_real_cli_process_stdout_json_and_exit(hourly, failed):
    cli, _, _ = hourly
    program = """
import sys
sys.path.insert(0, sys.argv[1])
import rat_cli as cli
cli.core.load_config_notes = lambda *a: {}
cli.core.index_backups = lambda *a: {"created": 0}
cli.collect.record_task_samples = lambda: {"sampled": 0}
cli.collect.write_snapshot = lambda: {"ts": "2026-11-10T11:00:00+09:00", "hour": "20261110-11"}
cli.collect.render_md = lambda snap: "fixture body"
cli.core.ledger_sync = lambda: {"synced": 0}
cli.core.gh_authenticated = lambda: (False, "gh_not_logged_in")
if sys.argv[2] == "True":
    def failed():
        raise RuntimeError("private-fixture-message")
    cli.core.ledger_sync = failed
raise SystemExit(cli.main(["hourly"]))
"""
    result = subprocess.run([sys.executable, "-B", "-c", program, str(Path(cli.__file__).parent), str(failed)],
                            capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert result.returncode == (2 if failed else 0)
    assert result.stderr == ""
    assert len(result.stdout.splitlines()) == 1
    data = json.loads(result.stdout)
    assert {"index", "samples", "snapshot", "ledger", "flush"} <= data.keys()
    assert "private-fixture-message" not in result.stdout
