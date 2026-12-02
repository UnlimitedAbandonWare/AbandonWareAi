"""Experience tags live in the existing journal and can be recalled read-only."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import pytest

if __package__:
    from . import memsync, work_journal
else:
    import memsync
    import work_journal


SHA = "abc1234def567890abc1234def567890abc1234d"


@pytest.fixture
def paths(monkeypatch):
    with TemporaryDirectory() as directory:
        monkeypatch.setenv("MEMSYNC_REPO", directory)
        monkeypatch.setenv("MEMSYNC_NO_CHANNEL", "1")
        yield memsync.P()


def cli(*args):
    return subprocess.run([sys.executable, "-B", memsync.__file__, *args],
                          env=os.environ, capture_output=True, text=True,
                          encoding="utf-8", timeout=30)


def note(text, *tags, kind="NOTE"):
    result = cli("note", "--agent", "codex", "--kind", kind, "--text", text, *tags)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_handoff_experience_links_through_one_append_only_note(paths):
    task = "experience-link"
    work_journal.open_journal(paths.repo, task, "Antigravity", "Record replay experience", [])
    work_journal.add_note(paths.repo, task, "info", f"AUTO:committed={SHA}", [])
    work_journal.add_note(paths.repo, task, "report", "PATTERN: Check receipt\nPITFALL: Blind replay", [])
    handoff = work_journal.handoff(paths.repo, task, write=False)
    commit = handoff["resolvedCommits"][0]
    pattern = handoff["reusablePatterns"][0]
    pitfall = handoff["failedApproaches"][0]

    entry = note("Replay policy agreed", "--commit", commit.upper(), "--pattern", pattern,
                 "--pitfall", pitfall, "--pattern", "Check    receipt", kind="DECISION")
    before = Path(paths.journal).read_bytes()
    retry = note("Replay policy agreed", "--pitfall", pitfall, "--pattern", pattern.lower(),
                 "--commit", commit, kind="DECISION")

    assert retry == {"dup": True}
    assert Path(paths.journal).read_bytes() == before
    assert json.loads(before) == entry
    assert entry["commits"] == [SHA]
    assert entry["patterns"] == [pattern]
    assert entry["pitfalls"] == [pitfall]
    assert not {"files", "plannedScope", "diff"}.intersection(entry)
    assert memsync.recall_entries(paths, f"{SHA[:8]} CHECK") == [entry]


def test_recall_is_read_only_searches_legacy_decisions_and_honors_limit(paths):
    missing = cli("recall", "--query", "replay", "--json")
    assert missing.returncode == 0, missing.stderr
    assert json.loads(missing.stdout) == []
    assert not Path(paths.h).exists()

    earlier = note("Replay decision for receipt", kind="DECISION")
    note("Replay without durable experience")
    newer = note("Review after restart", "--pitfall", "Replay expired receipt")
    root = Path(paths.h)
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}

    result = cli("recall", "--query", "rEpLaY receipt", "--limit", "1", "--json")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [newer]
    assert memsync.recall_entries(paths, "replay receipt") == [newer, earlier]
    assert memsync.recall_entries(paths, "  ") == []
    text_result = cli("recall", "--query", "expired")
    assert text_result.returncode == 0, text_result.stderr
    assert "Replay expired receipt" in text_result.stdout
    assert {path: path.read_bytes() for path in root.rglob("*") if path.is_file()} == before


def test_note_and_recall_keep_credentials_out_of_storage_and_output(paths):
    fake_key = "synthetic-credential-value"
    fake_cookie = "session=synthetic-cookie-value"
    quoted_tail = "synthetic password suffix"
    invalid = cli("note", "--agent", "dot", "--text", "Invalid commit", "--commit", fake_key)
    assert invalid.returncode == 2
    assert fake_key not in invalid.stdout + invalid.stderr
    assert not Path(paths.h).exists()

    entry = note("Record receipt safety", "--pattern", f'Review token={fake_key} password="{quoted_tail}"',
                 "--pitfall", f"Copied header\nCookie: {fake_cookie}")
    assert entry["patterns"] == ["Review [REDACTED] [REDACTED]"]
    assert entry["pitfalls"] == ["Copied header [REDACTED]"]
    recalled = cli("recall", "--query", "receipt", "--json")
    assert recalled.returncode == 0, recalled.stderr
    assert json.loads(recalled.stdout) == [entry]
    for secret in (fake_key, fake_cookie, quoted_tail, "password suffix"):
        assert secret not in Path(paths.journal).read_text(encoding="utf-8") + recalled.stdout


def test_recall_redacts_legacy_notes_and_omits_unrelated_entry_fields(paths):
    legacy = {"id": "legacy01", "ts": "2026-01-01T00:00:00+00:00", "agent": "devin",
              "kind": "DECISION", "text": "Keep the gate. Cookie: synthetic-cookie-value",
              "files": ["fixture-path"], "diff": "fixture-diff"}
    path = Path(paths.journal)
    path.parent.mkdir(parents=True)
    before = (json.dumps(legacy) + "\n").encode("utf-8")
    path.write_bytes(before)

    rows = memsync.recall_entries(paths, "gate")
    assert rows == [{key: legacy[key] for key in ("id", "ts", "agent", "kind")} |
                    {"text": "Keep the gate. [REDACTED]"}]
    assert memsync.recall_entries(paths, "synthetic-cookie-value") == []
    assert path.read_bytes() == before


def test_note_strips_nested_patch_and_file_list_markers(paths):
    entry = note("Keep Pattern: Files: synthetic-file.txt",
                 "--pattern", "Pattern: Files: synthetic-file.txt",
                 "--pitfall", "Avoid Pattern: diff --git a/x b/x")
    plain = note("Keep probe (Files: fixturefile-check2.py", kind="DECISION")
    assert "synthetic-file.txt" not in json.dumps(entry)
    assert "diff --git" not in json.dumps(entry)
    assert "fixturefile-check2.py" not in json.dumps(plain)
    recalled = memsync.recall_entries(paths, "Avoid")
    assert recalled and "diff --git" not in json.dumps(recalled)
    recalled_plain = memsync.recall_entries(paths, "probe")
    assert recalled_plain and "fixturefile-check2.py" not in json.dumps(recalled_plain)


@pytest.mark.parametrize("block", [
    "  diff --git a/file b/file\n+fixture-patch-content",
    "\t@@ -1 +1 @@\n+fixture-patch-content", "  --- a/file\n-removed",
    "  +++ b/file\n+added", "  index 0123456..abcdef0 100644\n+added",
    "Changed-Files: fixture.cpp\n  other.cpp", "  Files : fixture.cpp\n  other.cpp",
    "Modified-Files: fixture.cpp\n  other.cpp",
])
def test_experience_note_strips_patch_and_file_list_blocks(paths, block):
    entry = note(f"Safe note\n{block}", "--commit", SHA,
                 "--pattern", f"Safe pattern\n{block}", "--pitfall", f"Safe pitfall\n{block}")

    assert entry["text"] == "Safe note"
    assert entry["patterns"] == ["Safe pattern"]
    assert entry["pitfalls"] == ["Safe pitfall"]
    assert json.loads(Path(paths.journal).read_bytes()) == entry


@pytest.mark.parametrize("tag", ["--pattern", "--pitfall"])
def test_note_text_is_filtered_even_if_every_experience_tag_is_stripped(paths, tag):
    entry = note("Safe observation\nFiles: fixture.cpp", tag, "  diff --git a/file b/file")

    assert entry["text"] == "Safe observation"
    assert "patterns" not in entry and "pitfalls" not in entry
