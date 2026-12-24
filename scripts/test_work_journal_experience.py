"""Experience in handoff retains the journal and evidence contracts."""
import json
import hashlib
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import pytest

if __package__:
    from . import work_journal as wj
else:
    import work_journal as wj


TASK = "experience-fixture"
FIRST_COMMIT = "abc1234def567890abc1234def567890abc1234d"
SECOND_COMMIT = "deaf012"


@pytest.fixture
def journal():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        wj.open_journal(root, TASK, "Antigravity", "Record synthetic experience", [])
        yield root


def test_handoff_extracts_full_history_and_keeps_reported_evidence_separate(journal):
    wj.add_note(journal, TASK, "info", f"AUTO:committed={FIRST_COMMIT.upper()}", [])
    wj.add_note(journal, TASK, "report", "\n".join([
        "PATTERN: Verify the receipt before reporting success",
        "- Pitfall: Replaying an already accepted request",
        "Follow-Up: Recheck the pending receipt",
    ]), [])
    for index in range(40):
        wj.add_note(journal, TASK, "info", f"Ordinary note {index}", [])
    wj.add_note(journal, TASK, "report", "\n".join([
        f"commit: {FIRST_COMMIT}",
        "Pattern: verify the receipt before reporting success",
        "Failed-Approach: Replaying an already accepted request",
        "FOLLOWUP: Review current evidence",
        "AUTO:committed=bad-sha",
    ]), [])

    packet = wj.handoff(journal, TASK, write=False)

    assert packet["schemaVersion"] == "awx.handoff.v1"
    assert len(packet["events"]) == 40
    assert packet["resolvedCommits"] == [FIRST_COMMIT]
    assert packet["reusablePatterns"] == ["Verify the receipt before reporting success"]
    assert packet["failedApproaches"] == ["Replaying an already accepted request"]
    assert packet["followUps"] == ["Recheck the pending receipt", "Review current evidence"]
    continuity = packet["agentContinuity"]
    assert continuity["reportedBy"] == "Antigravity"
    assert continuity["basis"] == "journal-reported"
    assert continuity["nextAction"] == "Review current evidence"
    assert continuity["latestCommit"] == FIRST_COMMIT
    assert continuity["sourceVerification"] == packet["sourceCloseEvidence"]["status"] == "NOT_RUN"


def test_note_accepts_commit_flag_and_typed_refs_without_replacing_path_refs(journal):
    script = Path(wj.__file__)
    result = subprocess.run([
        sys.executable, "-B", str(script), "note", "--root", str(journal), "--task", TASK,
        "--kind", "info", "--text", "Record linked receipts", "--commit", FIRST_COMMIT,
        "--ref", f"commit:{SECOND_COMMIT.upper()}", "--ref", "docs/fixture.md",
    ], capture_output=True, text=True, encoding="utf-8", timeout=30)

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["schemaVersion"] == "awx.work_journal.v1"
    assert payload["events"][-1]["refs"] == ["docs/fixture.md"]
    assert wj.handoff(journal, TASK, write=False)["resolvedCommits"] == [FIRST_COMMIT, SECOND_COMMIT]


def test_handoff_accepts_legacy_commit_refs_and_ignores_invalid_values(journal):
    directory, data = wj.load(journal, TASK, locked=False)
    data["events"].append({"at": wj.utcnow(), "kind": "info", "text": "Imported receipt",
                           "refs": [f"COMMIT:{SECOND_COMMIT}", "commit:89abcdef-retired"],
                           "commits": None})
    wj.save(directory, data)

    assert wj.handoff(journal, TASK, write=False)["resolvedCommits"] == [SECOND_COMMIT]
    with pytest.raises(wj.ck.CheckpointError, match="invalid-commit-sha"):
        wj.add_note(journal, TASK, "info", "Invalid receipt", ["commit:abcdefg"])
    assert len(wj.load(journal, TASK, locked=False)[1]["events"]) == 1


def test_continuity_uses_the_latest_report_even_if_it_repeats_earlier_experience(journal):
    for commit, follow_up in [(FIRST_COMMIT, "Check sender"), (SECOND_COMMIT, "Check receiver"),
                              (FIRST_COMMIT, "check sender")]:
        wj.add_note(journal, TASK, "report", f"FOLLOWUP: {follow_up}", [], commit=commit)

    packet = wj.handoff(journal, TASK, write=False)
    assert packet["followUps"] == ["Check sender", "Check receiver"]
    assert packet["resolvedCommits"] == [FIRST_COMMIT, SECOND_COMMIT]
    assert packet["agentContinuity"]["latestCommit"] == FIRST_COMMIT
    assert packet["agentContinuity"]["nextAction"] == "Check sender"


def test_decision_and_measurement_retain_their_context_without_promoting_a_check(journal):
    wj.add_note(journal, TASK, "report", "\n".join([
        "Decision: Preserve retry state until the page is processed",
        "Report-Ref: docs/reconciliation.md",
        "Metric-Delta: 2 to 3 cases using the same fixture",
        "Follow-Up: Confirm timeout behavior under the same input",
    ]), [], commit=FIRST_COMMIT)
    packet = wj.handoff(journal, TASK, write=False)
    assert packet["decisions"] == ["Preserve retry state until the page is processed"]
    assert packet["reportRefs"] == ["docs/reconciliation.md"]
    assert packet["metricDeltas"] == ["2 to 3 cases using the same fixture"]
    assert packet["resolvedCommits"] == [FIRST_COMMIT]
    assert packet["completionStages"]["independentAcceptance"]["status"] == "NOT_RUN"


def test_bound_green_receipt_preserves_actual_time_and_count_across_source_drift(journal, monkeypatch):
    import run_verified_command as runner

    source = journal / "source.py"
    source.write_text("value = 1\n", encoding="utf-8")
    child = journal / "check.py"
    child.write_text(
        "from pathlib import Path\n"
        "Path('TEST-example.Suite.xml').write_text('"
        '<testsuite name="example.Suite" tests="3" skipped="1"><testcase name="one"/>'
        '<testcase name="two"/><testcase name="deferred"><skipped/></testcase></testsuite>'
        "')\n", encoding="utf-8",
    )
    command = [str(Path(sys.executable).resolve()), str(child)]
    contract = {"schemaVersion": "awx.request-contract.v1", "taskId": TASK,
                "revision": 1, "instructionRef": "synthetic-instruction", "stages": [{
                    "id": "one", "sourceFiles": ["source.py"], "testFiles": ["check.py"],
                    "successTests": [{"id": "focused", "commandId": "focused",
                                      "expectation": "synthetic pass", "knowledgeRef": "known",
                                      "argvSha256": hashlib.sha256(json.dumps(command).encode()).hexdigest(),
                                      "expectedSuites": ["example.Suite"]}],
                }]}
    (journal / "request-contract.json").write_text(json.dumps(contract), encoding="utf-8")
    monkeypatch.setattr(runner, "check_request_contract",
                        lambda *a, **kw: {"status": "READY", "stages": [{"id": "one", "status": "READY"}],
                                         "errors": []}, raising=False)
    report = runner.run(command, journal, journal / "receipt", suites=("example.Suite",), xml_dir=journal,
                        timeout=10, sources=["source.py", "check.py"], contract="request-contract.json",
                        stage="one", phase="GREEN", command_id="focused")
    assert report["verificationPhaseOutcome"] == "GREEN"
    data = {"taskId": TASK, "plannedScope": ["source.py"], "endedAtUtc": wj.utcnow(),
            "events": [{"kind": "verify", "refs": ["receipt/run.json"]}]}
    result = wj.journal_verification(journal, data)
    assert result["status"] == "PASS"
    assert result["verifiedCheckCount"] == 2
    assert result["verifiedAt"] == report["endedAt"]
    (journal / "request-contract.json").write_text(json.dumps({**contract, "revision": 2}), encoding="utf-8")
    assert wj.journal_verification(journal, data)["status"] == "INVALIDATED"
    (journal / "request-contract.json").write_text(json.dumps(contract), encoding="utf-8")
    source.write_text("value = 2\n", encoding="utf-8")
    assert wj.journal_verification(journal, data)["status"] == "INVALIDATED"
