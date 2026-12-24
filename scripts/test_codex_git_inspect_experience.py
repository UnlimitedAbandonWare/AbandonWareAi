import json
import os
import subprocess

import pytest

import codex_git_inspect as inspect_git


class History:
    """Build disposable history with Git plumbing, without invoking add/commit."""

    def __init__(self, root):
        self.root = root
        root.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "--local", "demo1.gittest", "fixture")
        self.head = None
        self.paths = set()

    def git(self, *args, data=None, date="2026-01-01T12:00:00+00:00"):
        env = dict(os.environ, GIT_AUTHOR_NAME="Experience Fixture",
                   GIT_AUTHOR_EMAIL="fixture@example.invalid", GIT_AUTHOR_DATE=date,
                   GIT_COMMITTER_NAME="Experience Fixture",
                   GIT_COMMITTER_EMAIL="fixture@example.invalid", GIT_COMMITTER_DATE=date)
        return subprocess.run([inspect_git.gate.git_exe(), "-C", str(self.root), *args],
                              input=data, env=env, capture_output=True, check=True).stdout

    def record(self, files, message, *, date="2026-01-01T12:00:00+00:00"):
        for path in self.paths - files.keys():
            (self.root / path).unlink()
        self.git("read-tree", "--empty")
        items = []
        for path, content in files.items():
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            blob = self.git("hash-object", "-w", "--stdin", data=content).decode().strip()
            items.append(f"100644 {blob}\t{path}\0".encode())
        if items:
            self.git("update-index", "-z", "--index-info", data=b"".join(items))
        tree = self.git("write-tree").decode().strip()
        parents = ["-p", self.head] if self.head else []
        self.head = self.git("commit-tree", tree, *parents, data=message.encode(), date=date).decode().strip()
        self.git("update-ref", "refs/heads/main", self.head)
        self.paths = set(files)
        return self.head


@pytest.fixture
def history(tmp_path):
    return History(tmp_path / "repo")


def test_split_projection_recovers_four_candidates_without_claiming_a_missing_source(history):
    originals = []
    for n in range(4):
        msg = (f"Synthetic projection {n}\n\n"
               f"Task-Id: fixture-{n}\nAgent: fixture\n\nSource-Commit: {'a' * 40}\n")
        originals.append(history.record({"a.txt": str(n).encode()}, msg))
    bulk = history.record({"bulk.txt": b"bulk"}, f"Bulk\n\nReason: combined\n\nSource-Commit: {'b' * 40}\n")
    parsed = history.git("log", "--first-parent", "-5", "--format=%(trailers:only,unfold)")
    assert parsed.count(b"Task-Id:") == 0
    for n in range(4):
        history.record({"a.txt": str(n).encode()},
                       f"New projection {n}\n\nTask-Id: fixture-{n}\n"
                       f"Agent: fixture\nSource-Commit: {'a' * 40}\n")
    assert history.git("log", "-4", "--format=%(trailers:only,unfold)").count(b"Task-Id:") == 4
    rows = {row["sha"]: row for row in inspect_git.commit_experience(history.root, limit=9)}
    assert "taskIdCandidate" not in rows[bulk] and "taskId" not in rows[bulk]
    assert [rows[sha].get("taskIdCandidate") for sha in originals] == [
        f"fixture-{n}" for n in range(4)
    ]
    assert all("taskId" not in rows[sha] for sha in originals)


@pytest.mark.parametrize("block", [
    "> Task-Id: ignored\nAgent: fixture",
    "Task-Id: one\nTask-Id: other\nAgent: fixture",
    "Task-Id: ../invalid\nAgent: fixture",
    "Task-Id: ignored\nAgent: password=synthetic",
    "Task-Id: ignored\nArbitrary: unsupported",
])
def test_split_projection_rejects_ambiguous_preceding_block(history, block):
    history.record({"a.txt": b"a"}, f"Projection\n\n{block}\n\nSource-Commit: {'c' * 40}\n")
    row = inspect_git.commit_experience(history.root, limit=1)[0]
    assert "taskIdCandidate" not in row and "taskId" not in row


@pytest.mark.parametrize("variant", ["exact", "combined", "wrong-metadata", "wrong-preimage", "wrong-scope",
                                     "short-source-ref", "snapshot"])
def test_projected_task_is_attached_only_for_matching_journal_and_patch(history, variant):
    base = history.record({"a.txt": b"before\n"}, "Base")
    message = ("Repair lookup\n\nTask-Id: source-fixture\nAgent: fixture\n"
               "Decision: Keep both paths\nReport-Ref: docs/fixture.md\n"
               "Metric-Delta: 2/2 under fixture conditions\n")
    source = history.record({"a.txt": b"after\n"}, message)
    original = inspect_git.commit_experience(history.root, limit=1)[0]
    assert original["taskLinkStatus"] == "direct-journal-unconfirmed"
    history.head = base
    files = {"a.txt": b"after\n"}
    if variant == "combined":
        files["other.txt"] = b"additional\n"
    if variant == "wrong-preimage":
        history.record({"a.txt": b"other parent\n"}, "Other parent")
    projected_message = message
    if variant == "wrong-metadata":
        projected_message = message.replace("Keep both paths", "Discard both paths")
    source_key = "Source-Head" if variant == "snapshot" else "Source-Commit"
    signed = history.record(files, f"{projected_message}\n{source_key}: {source}\n")
    directory = history.root / "data/agent-handoff/codex-autonomy/source-fixture"
    directory.mkdir(parents=True)
    path = directory / "journal.json"
    path.write_text(json.dumps({"schemaVersion": "awx.work_journal.v1", "taskId": "source-fixture",
                                "plannedScope": ["other.txt"] if variant == "wrong-scope" else ["a.txt"],
                                "events": [{"commits": [source[:8] if variant == "short-source-ref" else source]}]}),
                    encoding="utf-8")
    row = inspect_git.commit_experience(history.root, limit=1)[0]
    assert row["sha"] == signed and signed != source
    if variant == "snapshot":
        assert row["taskLinkStatus"] == "snapshot-source-head"
        assert row["sourceHead"] == source and "taskId" not in row
    elif variant == "exact":
        assert row["taskLinkStatus"] == "projection-matched"
        assert row["sourceCommit"] == source and row["taskId"] == "source-fixture"
        for key in ("Decision", "Report-Ref", "Metric-Delta"):
            assert row["trailers"][key] == original["trailers"][key]
    else:
        assert row["taskLinkStatus"] == "legacy-candidate"
        assert row["taskIdCandidate"] == "source-fixture" and "taskId" not in row


def test_projects_body_labels_trailers_and_full_path_names(history, capsys):
    sha = history.record({"src/가나다.txt": b"a\n", "other.txt": b"b\n"}, """Repair retrieval

Pattern: this paragraph is ordinary body text.

Reason: preserve input
  across lines
검증: synthetic suite
Constraint: offline

Task-Id: recall-test
Failed-Approach: reset index
Pattern: bounded reads
Pattern: reuse journal
Follow-Up: measure twice
Agent: fixture
Acceptance: all checks pass
Signed-off-by: Fixture <fixture@example.invalid>
""")
    path = history.root / "data/agent-handoff/codex-autonomy/recall-test/journal.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"schemaVersion": "awx.work_journal.v1", "taskId": "recall-test",
                                "status": "closed", "result": "verified", "events": [{"text": "extra"}]}),
                    encoding="utf-8")
    index = (history.root / ".git/index").read_bytes()
    code = inspect_git.main(["--root", str(history.root), "commit-experience", "--path", "src",
                             "--path", "no-match", "--grep", "RETRIEVAL", "--since", "2025-12-31", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    row = payload["commits"][0]
    assert row["sha"] == sha and sha.startswith(row["short"])
    assert row["authorDate"] == "2026-01-01T12:00:00+00:00"
    assert row["subject"] == "Repair retrieval"
    assert set(row["changedFiles"]) == {"other.txt", "src/가나다.txt"}
    assert row["labels"] == {"Reason": "preserve input across lines", "Verify": "synthetic suite",
                             "Constraint": "offline"}
    assert row["trailers"] == {"Task-Id": ["recall-test"], "Failed-Approach": ["reset index"],
                               "Pattern": ["bounded reads", "reuse journal"], "Follow-Up": ["measure twice"],
                               "Agent": ["fixture"], "Acceptance": ["all checks pass"]}
    assert row["journal"] == {"taskId": "recall-test", "status": "closed", "result": "verified"}
    assert row["sourceFreshness"] == "current"
    assert "fixture@example.invalid" not in json.dumps(row)
    assert (history.root / ".git/index").read_bytes() == index
    assert history.git("rev-parse", "HEAD").decode().strip() == sha
    assert not (path.parent / "journal.lock").exists()


def test_checks_head_worktree_and_deleted_paths(history):
    original = history.record({"a.txt": b"first\n", "gone.txt": b"gone\n"}, "original")
    historical = history.record({"a.txt": b"second\n", "gone.txt": b"gone\n"}, "historical",
                                date="2026-02-01T12:00:00+00:00")
    current = history.record({"a.txt": b"third\n", "stable.txt": b"stable\n"}, "current",
                             date="2026-03-01T12:00:00+00:00")
    # A current commit also records deletions. Its full changed-file set stays visible.
    rows = {row["sha"]: row for row in inspect_git.commit_experience(history.root)}
    assert rows[original]["sourceFreshness"] == "deleted"
    assert rows[historical]["sourceFreshness"] == "drifted"
    assert rows[current]["sourceFreshness"] == "deleted"
    tip = history.record({"a.txt": b"tip\n", "stable.txt": b"stable\n"}, "tip",
                         date="2026-04-01T12:00:00+00:00")
    assert inspect_git.commit_experience(history.root, limit=1)[0]["sourceFreshness"] == "current"
    (history.root / "a.txt").write_bytes(b"uncommitted\n")
    row = inspect_git.commit_experience(history.root, limit=1)[0]
    assert row["sha"] == tip and row["sourceFreshness"] == "drifted"
    assert row["pathFreshness"] == {"a.txt": "drifted"}
    (history.root / "a.txt").unlink()
    assert inspect_git.commit_experience(history.root, limit=1)[0]["sourceFreshness"] == "deleted"


def test_target_path_freshness_preserves_current_part_of_a_drifted_commit(history):
    source = history.record({"changed.txt": b"a", "same.txt": b"b"}, "two paths")
    history.record({"changed.txt": b"c", "same.txt": b"b"}, "change one")
    row = inspect_git.commit_experience(history.root, revision=source)[0]
    assert row["sourceFreshness"] == "drifted"
    assert row["pathFreshness"] == {"changed.txt": "drifted", "same.txt": "current"}


def test_handles_empty_commits_and_unresolved_task_ids(history):
    base = history.record({"a.txt": b"a\n"}, "base\n\nTask-Id: missing\n")
    broken = history.root / "data/agent-handoff/codex-autonomy/broken/journal.json"
    broken.parent.mkdir(parents=True)
    broken.write_text("[]", encoding="utf-8")
    tip = history.record({"a.txt": b"a\n"}, "metadata\n\nTask-Id: broken\n")
    a, b = inspect_git.commit_experience(history.root)
    assert (a["sha"], b["sha"]) == (tip, base)
    assert a["changedFiles"] == [] and b["changedFiles"] == ["a.txt"]
    assert a["journal"] is None and b["journal"] is None


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_checks_worktree_changes_hidden_by_the_index(history, flag):
    history.record({"a.txt": b"original\n"}, "baseline")
    history.git("update-index", flag, "--", "a.txt")
    index = (history.root / ".git/index").read_bytes()

    assert inspect_git.commit_experience(history.root, limit=1)[0]["sourceFreshness"] == "current"
    (history.root / "a.txt").write_bytes(b"changed\n")
    assert inspect_git.commit_experience(history.root, limit=1)[0]["sourceFreshness"] == "drifted"
    assert (history.root / ".git/index").read_bytes() == index


def test_file_replaced_with_directory_is_deleted(history):
    history.record({"a.txt": b"original\n"}, "baseline")
    target = history.root / "a.txt"
    target.unlink()
    target.mkdir()

    assert inspect_git.commit_experience(history.root, limit=1)[0]["sourceFreshness"] == "deleted"


def test_filters_date_grep_limit_and_snapshots_same_content(history):
    old = history.record({"a.txt": b"a\n"}, "old retrieval")
    history.record({"a.txt": b"b\n"}, "a different edit", date="2026-02-01T12:00:00+00:00")
    new = history.record({"a.txt": b"a\n"}, "retrieval restored", date="2026-03-01T12:00:00+00:00")
    assert [row["sha"] for row in inspect_git.commit_experience(history.root, limit=1)] == [new]
    assert [row["sha"] for row in inspect_git.commit_experience(history.root, since="2026-02-02")] == [new]
    rows = inspect_git.commit_experience(history.root, grep="restored|old")
    assert [(row["sha"], row["sourceFreshness"]) for row in rows] == [(new, "current"), (old, "current")]


@pytest.mark.parametrize("limit", [0, 101, True])
def test_rejects_out_of_range_limits(limit, tmp_path):
    with pytest.raises(inspect_git.Denied, match="invalid-experience-limit"):
        inspect_git.commit_experience(tmp_path, limit=limit)


def test_refuses_protected_filters_and_redacts_historical_secrets(history):
    secret = "sk-" + "X" * 30
    history.record({".env.example": b"synthetic\n", "safe.txt": b"safe\n"},
                   f"Historical {secret}\n\nReason: {secret}\n\nPattern: {secret}\n")
    with pytest.raises(inspect_git.Denied, match="forbidden-path"):
        inspect_git.commit_experience(history.root, paths=[".env.example"])
    [row] = inspect_git.commit_experience(history.root)
    assert row["changedFiles"] == ["safe.txt"]
    assert row["subject"] == row["labels"]["Reason"] == row["trailers"]["Pattern"][0] == "[redacted]"


@pytest.mark.parametrize("value", [
    "token=fixture-token", 'password="fixture value with spaces"',
    "secret='fixture value with spaces'", "API_KEY=fixture-api-value",
    "Cookie: session=fixture-cookie; other=fixture-extra",
    "Authorization: Basic fixture-auth", '"api_key": "fixture JSON value"',
])
def test_experience_redacts_credential_assignments_and_headers(value):
    assert inspect_git.experience_secret(value)
    assert inspect_git.experience_text(f"Historical observation {value}") == "[redacted]"


def test_experience_reference_checks_the_exact_commit_against_current_source(history):
    old = history.record({"retired.txt": b"old\n"}, "Historical observation")
    history.record({"present.txt": b"new\n"}, "Remove retired file")

    [row] = inspect_git.commit_experience(history.root, revision=old[:12], limit=1)

    assert row["sha"] == old
    assert row["sourceFreshness"] == "deleted"
