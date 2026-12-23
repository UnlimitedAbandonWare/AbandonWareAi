import json

import pytest

import agent_git_vibe_commit as vibe
import work_journal
from test_codex_git_inspect_experience import History


@pytest.fixture
def commit_args(tmp_path):
    history = History(tmp_path / "repo")
    history.record({"owned.txt": b"baseline\n"}, "baseline")
    (history.root / "owned.txt").write_bytes(b"candidate\n")
    message = tmp_path / "message.txt"
    message.write_text("Preserve observations\n\nReason: fixture\nVerify: tests\nConstraint: local\n"
                       "\nSigned-off-by: Fixture <fixture@example.invalid>\n", encoding="utf-8-sig")
    return history, message, ["--repo", str(history.root), "--path", "owned.txt", "--message-file", str(message)]


def test_dry_run_shows_clean_repeatable_trailers_and_keeps_index(commit_args, capsys):
    history, message, argv = commit_args
    original = message.read_bytes()
    index = (history.root / ".git/index").read_bytes()
    code = vibe.main([*argv, "--dry-run", "--task-id", "git-experience", "--agent", "fixture",
                      "--failed-approach", "direct edit\r\nTest-Header: wrapped",
                      "--failed-approach", "unbounded dump", "--pattern", "reuse reader",
                      "--follow-up", "compare bytes", "--follow-up", "measure again",
                      "--acceptance", "UTF-8 tests pass"])
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert result["outcome"] == "plan"
    assert result["plan"]["experienceTrailers"] == {
        "Task-Id": ["git-experience"], "Failed-Approach": ["direct edit Test-Header: wrapped", "unbounded dump"],
        "Pattern": ["reuse reader"], "Follow-Up": ["compare bytes", "measure again"],
        "Agent": ["fixture"], "Acceptance": ["UTF-8 tests pass"],
    }
    assert "owned.txt" not in json.dumps(result["plan"]["experienceTrailers"])
    assert message.read_bytes() == original
    assert history.git("rev-parse", "HEAD").decode().strip() == history.head
    assert (history.root / ".git/index").read_bytes() == index


def test_commit_candidate_round_trips_existing_and_new_trailers_and_journal(commit_args, monkeypatch, capsys):
    history, message, argv = commit_args
    original = message.read_bytes()
    recorded = []
    messages = []

    def simulated_commit(repo, path, paths, *, allow_noop, task_id):
        assert repo == history.root and paths == ["owned.txt"] and allow_noop
        assert task_id == "journal-task"
        messages.append(path)
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf")
        parsed = history.git("interpret-trailers", "--parse", data=raw).decode().splitlines()
        assert parsed == ["Signed-off-by: Fixture <fixture@example.invalid>", "Task-Id: journal-task",
                          "Pattern: bounded parsing", "Pattern: UTF-8", "Follow-Up: check bytes",
                          "Agent: CLI", "Acceptance: fixture"]
        return {"ok": True, "exit": 0, "commit": "a" * 40}

    def note(repo, task, value, *, commit=None):
        recorded.append((repo, task, value, commit))
        return "ok"

    monkeypatch.setattr(vibe.gate, "commit_selected", simulated_commit)
    monkeypatch.setattr(vibe, "journal_note", note)
    code = vibe.main([*argv, "--task-id", "journal-task", "--pattern", "bounded parsing",
                      "--pattern", "UTF-8", "--agent", "CLI", "--experience-json",
                      json.dumps({"pattern": ["bounded parsing"], "followUp": "check bytes",
                                  "Agent": "JSON", "acceptance": "fixture"})])
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    sha = "a" * 40
    assert result["outcome"] == "committed" and result["journalNote"] == "ok"
    assert result["journalNoteExperience"] == "ok"
    assert recorded == [
        (history.root, "journal-task", "AUTO:committed=" + sha, sha),
        (history.root, "journal-task",
         "AUTO:experience committed=" + sha + "\nPattern: bounded parsing\nPattern: UTF-8\n"
         "Follow-Up: check bytes\nAgent: CLI\nAcceptance: fixture", sha),
    ]
    assert message.read_bytes() == original and not messages[0].exists()


def test_real_commit_links_sha_and_experience_summary_in_work_journal(commit_args, capsys):
    history, _, argv = commit_args
    history.git("config", "--local", "user.name", "Experience Fixture")
    history.git("config", "--local", "user.email", "fixture@example.invalid")
    work_journal.open_journal(history.root, "experience-task", "fixture", "journal integration", ["owned.txt"])

    code = vibe.main([*argv, "--task-id", "experience-task", "--pattern", "bounded parsing",
                      "--follow-up", "recheck recall", "--acceptance", "journal linked"])

    assert code == 0
    result = json.loads(capsys.readouterr().out)
    sha = result["committed"]
    assert result["outcome"] == "committed" and len(sha) == 40
    _, journal = work_journal.load(history.root, "experience-task", locked=False)
    events = journal["events"]
    committed = next(event for event in events if event["text"] == "AUTO:committed=" + sha)
    assert committed["commits"] == [sha]
    experience = next(event for event in events if event["text"].startswith("AUTO:experience "))
    assert sha in experience["text"]
    assert "Pattern: bounded parsing" in experience["text"]
    assert "Follow-Up: recheck recall" in experience["text"]
    assert "Acceptance: journal linked" in experience["text"]
    assert experience["commits"] == [sha]
    packet = work_journal.handoff(history.root, "experience-task", write=False)
    assert packet["reusablePatterns"] == ["bounded parsing"]
    assert packet["followUps"] == ["recheck recall"]
    assert packet["agentContinuity"]["latestCommit"] == sha
    body = history.git("log", "-1", "--pretty=%B").decode()
    assert "Task-Id: experience-task" in body
    assert "Pattern: bounded parsing" in body
    assert "Acceptance: journal linked" in body
    assert "diff --git" not in body and "Changed-Files:" not in body


def test_experience_json_file_is_combined_with_cli(commit_args, tmp_path, capsys):
    _, _, argv = commit_args
    document = tmp_path / "experience.json"
    document.write_text(json.dumps({
        "failed_approach": "direct write",
        "follow-up": ["measure twice"],
        "agent": "json-agent",
        "acceptance": "file evidence",
    }), encoding="utf-8")

    code = vibe.main([*argv, "--dry-run", "--experience-json", str(document),
                      "--follow-up", "verify again", "--pattern", "bounded parsing"])

    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert result["plan"]["experienceTrailers"] == {
        "Failed-Approach": ["direct write"], "Pattern": ["bounded parsing"],
        "Follow-Up": ["measure twice", "verify again"], "Agent": ["json-agent"],
        "Acceptance": ["file evidence"],
    }


@pytest.mark.parametrize(("name", "content"), [
    ("missing.json", None),
    ("experience.txt", "{}"),
    ("secret-experience.json", "{}"),
])
def test_experience_json_file_rejects_missing_nonjson_and_secret_named_files(
        commit_args, tmp_path, name, content, capsys):
    _, _, argv = commit_args
    document = tmp_path / name
    if content is not None:
        document.write_text(content, encoding="utf-8")

    assert vibe.main([*argv, "--dry-run", "--experience-json", str(document)]) == 2
    assert json.loads(capsys.readouterr().out)["deferred"] == "invalid-experience-json"


def test_new_trailer_block_is_blank_separated_when_message_has_no_trailer(commit_args):
    history, message, _ = commit_args
    text = message.read_text(encoding="utf-8")
    message.write_text(text.replace("\nSigned-off-by: Fixture <fixture@example.invalid>\n", "\n"),
                       encoding="utf-8")

    body = vibe._message_with_experience(history.root, message, {"Pattern": ["bounded parsing"]})

    assert body is not None
    assert body.endswith("\n\nPattern: bounded parsing\n")


def test_existing_matching_experience_trailer_is_not_duplicated(commit_args):
    history, message, _ = commit_args
    with message.open("a", encoding="utf-8") as handle:
        handle.write("Pattern: bounded parsing\n")

    body = vibe._message_with_experience(
        history.root, message, {"Pattern": ["bounded parsing"], "Agent": ["CLI"]})

    assert body is not None
    assert body.count("Pattern: bounded parsing") == 1
    assert body.rstrip().endswith("Agent: CLI")


def test_conflicting_singleton_trailer_defers(commit_args, capsys):
    _, message, argv = commit_args
    with message.open("a", encoding="utf-8") as handle:
        handle.write("Task-Id: earlier-task\n")
    assert vibe.main([*argv, "--task-id", "different-task", "--dry-run"]) != 0
    row = json.loads(capsys.readouterr().out)
    assert row["deferred"] == "conflicting-experience-trailers"


@pytest.mark.parametrize("flag", ["--failed-approach", "--pattern", "--follow-up", "--agent", "--acceptance"])
def test_secret_values_defer_before_index_plan(commit_args, flag, monkeypatch, capsys):
    history, _, argv = commit_args
    secret = "sk-" + "X" * 30
    index = (history.root / ".git/index").read_bytes()
    monkeypatch.setattr(vibe, "build_plan", lambda *args: pytest.fail("secret reached plan"))
    code = vibe.main([*argv, "--dry-run", flag, f"text\n{secret}"])
    out = capsys.readouterr().out
    assert code == 2 and json.loads(out)["deferred"] == "experience-trailer-secret"
    assert secret not in out and (history.root / ".git/index").read_bytes() == index


@pytest.mark.parametrize(("extra", "reason"), [
    (["--pattern", "가" * 107], "invalid-experience-trailer"),
    (["--failed-approach", "diff --git a/a b/a\n@@ -1 +1 @@"], "invalid-experience-trailer"),
    (["--experience-json", "{"], "invalid-experience-json"),
    (["--experience-json", '{"changedFiles": ["owned.txt"]}'], "invalid-experience-json"),
    (["--experience-json", '{"Agent": ["one"]}'], "invalid-experience-trailer"),
    (["--experience-json", json.dumps({"pattern": ["p"] * 9})], "too-many-experience-trailers"),
    (["--experience-json", json.dumps({"pattern": "sk-" + "A" * 30})], "experience-trailer-secret"),
])
def test_invalid_experience_input_is_deferred(commit_args, extra, reason, capsys):
    _, _, argv = commit_args
    assert vibe.main([*argv, "--dry-run", *extra]) == 2
    assert json.loads(capsys.readouterr().out)["deferred"] == reason


def test_validates_preexisting_trailer_values(commit_args, capsys):
    _, message, argv = commit_args
    secret = "github_pat_" + "X" * 30
    with message.open("a", encoding="utf-8") as handle:
        handle.write(f"Pattern: {secret}\n")
    assert vibe.main([*argv, "--dry-run", "--acceptance", "fixture"]) == 2
    out = capsys.readouterr().out
    assert json.loads(out)["deferred"] == "experience-trailer-secret"
    assert secret not in out


@pytest.mark.parametrize("value", [
    "token=fixture-token", 'password="fixture value with spaces"', "secret=fixture-secret",
    "api_key='fixture api value'", "Cookie: session=fixture-cookie",
    "Authorization: Basic fixture-auth",
])
def test_credential_assignments_and_headers_defer_in_new_and_existing_trailers(commit_args, value, capsys):
    _, message, argv = commit_args
    assert vibe.main([*argv, "--dry-run", "--pattern", value]) == 2
    new = capsys.readouterr().out
    with message.open("a", encoding="utf-8") as handle:
        handle.write(f"Pattern: {value}\n")
    assert vibe.main([*argv, "--dry-run"]) == 2
    existing = capsys.readouterr().out

    assert json.loads(new)["deferred"] == json.loads(existing)["deferred"] == "experience-trailer-secret"
    assert "fixture" not in new + existing


@pytest.mark.parametrize("line", [
    "  diff --git a/owned.txt b/owned.txt", "\t@@ -1 +1 @@",
    "  --- a/owned.txt", "  +++ b/owned.txt", "  index 0123456..abcdef0 100644",
    "Changed-Files: owned.txt", "  files : owned.txt", "Modified-Files: owned.txt",
])
def test_patch_and_file_list_lines_defer_in_new_trailers_and_original_message(commit_args, line, capsys):
    _, message, argv = commit_args
    assert vibe.main([*argv, "--dry-run", "--pattern", f"Safe context\n{line}"]) == 2
    new = json.loads(capsys.readouterr().out)
    with message.open("a", encoding="utf-8") as handle:
        handle.write(f"\n{line}\n")
    assert vibe.main([*argv, "--dry-run", "--acceptance", "fixture"]) == 2
    existing = json.loads(capsys.readouterr().out)

    assert new["deferred"] == existing["deferred"] == "invalid-experience-trailer"


@pytest.mark.parametrize("value", ["Files: owned.txt", "diff --git a/owned.txt b/owned.txt"])
def test_patch_or_file_list_inside_preexisting_pattern_is_deferred(commit_args, value, capsys):
    _, message, argv = commit_args
    with message.open("a", encoding="utf-8") as handle:
        handle.write(f"Pattern: {value}\n")

    assert vibe.main([*argv, "--dry-run"]) == 2
    assert json.loads(capsys.readouterr().out)["deferred"] == "invalid-experience-trailer"
