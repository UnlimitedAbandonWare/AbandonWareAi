# -*- coding: utf-8 -*-
"""Focused rationale integrity regressions; Git writes stay in the fixture repo."""
import importlib.util
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from test_rat_core import env  # noqa: F401 -- reuse the isolated repository fixture


def test_inferred_record_promotes_once_and_preserves_event_metadata(env):
    core, _, store, _ = env
    old = core.write_record("backup", "tag guess", rec_id="RAT-promote", inferred=True,
                            why_source="filename-tag", files=["source.py"], backup_path="source.py.bak",
                            sha_backup="a" * 12, ts="2020-01-01T00:00:00+09:00")
    core.ledger_sync()
    promoted = core.write_record("backup", "confirmed reason", rec_id=old["id"], agent="reviewer")
    assert promoted["why"] == "confirmed reason"
    assert promoted["inferred"] is False and promoted["why_source"] == "explicit"
    assert promoted["ts"] == old["ts"] and promoted["files"] == old["files"]
    assert promoted["backup_path"] == old["backup_path"] and promoted["sha_backup"] == old["sha_backup"]
    assert promoted["synced"] is False and "ledger_commit" not in promoted
    assert "confirmed reason" in (store / "md" / "RAT-promote.md").read_text(encoding="utf-8")
    assert core.ledger_sync()["synced"] == 1
    lines = core.read_jsonl(store / "ledger.jsonl")
    assert [r["inferred"] for r in lines] == [True, False]


@pytest.mark.parametrize("inferred,why", [(True, "new guess"), (False, "replacement"), (False, "")])
def test_explicit_record_cannot_be_replaced_or_downgraded(env, inferred, why):
    core, _, store, _ = env
    original = core.write_record("edit", "confirmed", rec_id="RAT-fixed")
    before = (store / "ledger.jsonl").read_bytes()
    assert core.write_record("edit", why, inferred=inferred, rec_id=original["id"]) == original
    assert (store / "ledger.jsonl").read_bytes() == before


def test_blank_reason_does_not_promote_inferred_record(env):
    core = env[0]
    original = core.write_record("edit", "guess", rec_id="RAT-guess", inferred=True)
    assert core.write_record("edit", "  ", rec_id=original["id"]) == original


def test_commit_note_keeps_confirmed_status_after_inferred_refresh(env):
    core, repo, _, g = env
    (repo / "unexplained.txt").write_text("fixture", encoding="utf-8")
    g("add", "unexplained.txt")
    g("commit", "-q", "-m", "fixture without reason")
    guessed = core.record_commit("HEAD", infer=True)
    confirmed = core.write_record("commit", "confirmed reason", rec_id=guessed["id"])
    refreshed = core.record_commit("HEAD", infer=True)
    note = json.loads(g("notes", "--ref", core.NOTES_REF, "show", "HEAD"))
    assert refreshed == confirmed
    assert note["why"] == confirmed["why"] and note["inferred"] is False


def test_record_cache_avoids_json_reads_and_isolates_mutation(env, monkeypatch):
    core, _, store, _ = env
    core.write_record("edit", "first", rec_id="RAT-cache", extra={"nested": ["original"]})
    reads = []
    read = Path.read_text

    def counted(path, *args, **kwargs):
        if path.parent == store / "records":
            reads.append(path)
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counted)
    first = core.load_records()
    first[0]["extra"]["nested"].append("caller mutation")
    second = core.load_records()
    assert len(reads) == 1
    assert second[0]["extra"]["nested"] == ["original"]


def test_record_cache_refreshes_changed_added_deleted_and_invalid_files(env):
    core, _, store, _ = env
    rec = core.write_record("edit", "first", rec_id="RAT-cache")
    assert core.load_records()[0]["why"] == "first"
    path = store / "records" / "RAT-cache.json"
    rec["why"] = "updated reason with a different size"
    core.atomic_write(path, json.dumps(rec))
    core.write_record("backup", "second", rec_id="RAT-second")
    assert {r["why"] for r in core.load_records()} == {rec["why"], "second"}
    assert core.load_records(limit=1, kind="backup")[0]["id"] == "RAT-second"
    path.unlink()
    (store / "records" / "RAT-broken.json").write_text("{", encoding="utf-8")
    assert [r["id"] for r in core.load_records()] == ["RAT-second"]


def test_record_cache_ignores_file_removed_after_glob(env, monkeypatch):
    core, _, store, _ = env
    core.write_record("edit", "gone", rec_id="RAT-gone")
    original = Path.glob

    def disappearing(path, pattern):
        found = list(original(path, pattern))
        if path == store / "records":
            for file in found:
                file.unlink()
        return iter(found)

    monkeypatch.setattr(Path, "glob", disappearing)
    assert core.load_records() == []


def test_ref_race_retries_once_and_keeps_competing_tree(env, monkeypatch):
    core, repo, store, g = env
    record = core.write_record("edit", "own record", rec_id="RAT-race")
    real_git = core.git
    updates = []
    competing = []
    ident = {"GIT_AUTHOR_NAME": "fixture", "GIT_AUTHOR_EMAIL": "fixture@localhost",
             "GIT_COMMITTER_NAME": "fixture", "GIT_COMMITTER_EMAIL": "fixture@localhost"}

    def racing(*args, **kwargs):
        if args[0] == "update-ref":
            updates.append(args)
            if len(updates) == 1:
                tree = core.git_out("rev-parse", args[2] + "^{tree}")
                index_env = {"GIT_INDEX_FILE": str(store / "state" / "competing-index")}
                real_git("read-tree", tree, env=index_env, check=True)
                blob = real_git("hash-object", "-w", "--stdin", inp=b"competing record\n", check=True).stdout.decode().strip()
                real_git("update-index", "--add", "--cacheinfo", f"100644,{blob},competitor.txt", env=index_env, check=True)
                other_tree = core.git_out("write-tree", env=index_env)
                parent = ["-p", args[3]] if args[3] != "0" * 40 else []
                other = core.git_out("commit-tree", other_tree, "-m", "fixture competitor", *parent, env=ident)
                real_git("update-ref", args[1], other, args[3], check=True)
                competing.append(other)
        return real_git(*args, **kwargs)

    monkeypatch.setattr(core, "git", racing)
    index_before = (repo / ".git" / "index").read_bytes()
    result = core.ledger_sync()
    assert result["synced"] == 1 and len(updates) == 2
    assert set(result) == {"synced", "branch", "commit"}
    assert g("rev-parse", "rationale/ledger^").strip() == competing[0]
    tree_paths = g("ls-tree", "-r", "--name-only", "rationale/ledger")
    assert "competitor.txt" in tree_paths and record["id"] in tree_paths
    assert (repo / ".git" / "index").read_bytes() == index_before


def test_ref_race_exhaustion_keeps_record_pending_for_next_call(env, monkeypatch):
    core, _, store, _ = env
    core.write_record("edit", "pending", rec_id="RAT-pending")
    real_git = core.git
    updates = []

    def blocked(*args, **kwargs):
        if args[0] == "update-ref":
            updates.append(args)
            return subprocess.CompletedProcess(args, 1, b"", b"fixture ref contention")
        return real_git(*args, **kwargs)

    monkeypatch.setattr(core, "git", blocked)
    result = core.ledger_sync()
    assert result["error"] == "ref_race" and result["synced"] == 0 and len(updates) == 2
    assert set(result) == {"synced", "error", "detail"}
    assert json.loads((store / "records" / "RAT-pending.json").read_text(encoding="utf-8"))["synced"] is False
    monkeypatch.setattr(core, "git", real_git)
    assert core.ledger_sync()["synced"] == 1
    assert not list((store / "state").glob("ledger-index-*"))


def test_ledger_temp_indexes_are_absolute_and_unique(env, monkeypatch):
    core, _, store, _ = env
    real_git = core.git
    indexes = []
    relative = Path(os.path.relpath(store, Path.cwd()))
    monkeypatch.setattr(core, "STORE", relative)

    def capture(*args, **kwargs):
        index = (kwargs.get("env") or {}).get("GIT_INDEX_FILE")
        if index:
            assert Path(index).is_absolute()
            assert Path(index).parent == store / "state"
            if index not in indexes:
                indexes.append(index)
        return real_git(*args, **kwargs)

    monkeypatch.setattr(core, "git", capture)
    for n in range(2):
        core.write_record("edit", "index scope", rec_id=f"RAT-index-{n}")
        assert core.ledger_sync()["synced"] == 1
    assert len(indexes) == 2


@pytest.mark.parametrize("prefix", ["sb_secret_", "sb_publishable_", "sbp_"])
def test_redaction_covers_staged_guard_supabase_patterns(env, prefix):
    core = env[0]
    value = prefix + "A" * 24
    clean, flags = core.redact(value)
    assert value not in clean and "supabase-key" in flags and core.scan_clean(clean)
    assert not core.scan_clean(value)


def test_all_staged_guard_pattern_samples_are_covered(env):
    core = env[0]
    path = Path(__file__).resolve().parents[2] / "git_staged_guard.py"
    spec = importlib.util.spec_from_file_location("rat_guard_fixture", path)
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    samples = ["AK" + "IA" + "A" * 16, "gh" + "p_" + "A" * 24,
               "xox" + "b-" + "A" * 24, "sk" + "-" + "A" * 24,
               "sb" + "p_" + "A" * 24, "-----BEGIN PRIVATE KEY-----", "password=" + "A" * 24]
    for kind, pattern in guard.PATTERNS:
        matching = [s for s in samples if re.search(pattern, s.encode())]
        assert matching, kind
        assert all(core.redact(s)[0] != s and not core.scan_clean(s) for s in matching), kind


@pytest.mark.parametrize("footer", ["\n-----END PRIVATE KEY-----", ""])
def test_private_key_payload_is_removed_even_when_truncated(env, footer):
    core = env[0]
    payload = "A" * 64
    clean, flags = core.redact("-----BEGIN PRIVATE KEY-----\n" + payload + footer)
    assert payload not in clean and "private-key" in flags and core.scan_clean(clean)


def test_recursive_redaction_covers_dict_keys_and_tuple_values(env):
    core = env[0]
    value = "sk" + "-" + "A" * 24
    clean, flags = core.redact_obj({value: (value, {"nested": value})})
    assert value not in json.dumps(clean) and "provider-key" in flags


def test_issue_metadata_is_redacted_before_queue_persistence(env):
    core, _, store, _ = env
    value = "gh" + "o_" + "A" * 24
    item = core.enqueue_issue("title", "body", labels=[value], key=value, record=value)
    assert value not in json.dumps(item)
    saved = (store / "issues" / "pending" / f"{item['id']}.json").read_text(encoding="utf-8")
    assert value not in saved and item["redacted"] == ["github-token"]


def test_commit_paths_preserve_unicode_spaces_and_newlines(env, monkeypatch):
    core = env[0]
    paths = ["자료/한글 파일.py", "line\nbreak.txt"]
    calls = []

    def fake_git(*args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, ("\0".join(paths) + "\0").encode("utf-8"), b"")

    monkeypatch.setattr(core, "git", fake_git)
    assert core.commit_files("fixture") == paths
    assert "-z" in calls[0]


def test_repeat_backup_scan_does_not_hash_indexed_files(env, tmp_path, monkeypatch):
    core = env[0]
    directory = tmp_path / "backups"
    directory.mkdir()
    for n in range(3):
        (directory / f"source-{n}.py.bak-tag").write_text("old", encoding="utf-8")
    calls = []
    real_hash = core.sha12_file

    def counted(path):
        calls.append(path)
        return real_hash(path)

    monkeypatch.setattr(core, "sha12_file", counted)
    assert core.index_backups([directory], {})["created"] == 3
    assert len(calls) == 3
    calls.clear()
    assert core.index_backups([directory], {})["skipped"] == 3
    assert calls == []
