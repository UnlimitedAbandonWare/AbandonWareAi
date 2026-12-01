import datetime as dt
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import night_learning_recall as reader
import orchestra_paste
from orchestra_signal import blank_signal


@pytest.fixture
def publication(tmp_path, monkeypatch):
    monkeypatch.setattr(reader, "REPO", tmp_path)
    base = tmp_path / "pool"
    reports = base / "nightly-reports"
    reports.mkdir(parents=True)
    before = dt.datetime(2026, 12, 2, 6, tzinfo=reader.KST)
    sampled = dt.datetime(2026, 12, 1, 17, 30, tzinfo=reader.KST)
    capture = dt.datetime(2026, 12, 2, 9, tzinfo=reader.KST)
    rule = "focused-verification"
    row = dict(rule=rule, practice=reader.PRACTICES[rule][0], scope="development-workflow",
               source="owner-session-aggregates", verification="pattern-reviewed", commit="a" * 40,
               checkedAt=before.isoformat(), sampledAt=sampled.isoformat(), before=[4, 8, 2],
               after="pending-next-session")
    report = reports / "2026-12-01.json"
    baseline = {key: row[key] for key in ("commit", "before", "sampledAt")}
    report.write_text(json.dumps(dict(night="2026-12-01", asOf=before.isoformat(), verified=1,
                                      rules=[rule], baselines={rule: baseline})), encoding="utf-8")

    def save(**changes):
        (base / "engineering-memory.json").write_text(json.dumps(dict(schema=1, rules=[row | changes])),
                                                     encoding="utf-8")

    save()
    return base, capture, save, report


def test_development_prompt_reads_one_reviewed_reference(publication, tmp_path):
    pool, instant, _, _ = publication
    event = dict(cwd=str(tmp_path), prompt="Run the focused test")
    result = reader.hook(event, pool=pool, now=instant)["hookSpecificOutput"]
    assert result["hookEventName"] == "UserPromptSubmit"
    assert "2026-12-01, focused-verification, reviewed trial" in result["additionalContext"]
    assert reader.hook(dict(event, prompt="Format contest headings"), pool=pool, now=instant) == {}
    assert reader.hook(dict(event, cwd=str(tmp_path.parent)), pool=pool, now=instant) == {}
    active_hooks = json.loads((Path(__file__).resolve().parents[1] / ".codex/hooks.json").read_text(encoding="utf-8"))
    assert any("night_learning_recall.py" in hook["commandWindows"]
               for entry in active_hooks["hooks"]["UserPromptSubmit"] for hook in entry["hooks"])


def test_suppresses_missing_receipt_and_injected_content(publication, tmp_path):
    pool, instant, save, report = publication
    event = dict(cwd=str(tmp_path), prompt="Run focused test")
    save(commit="b" * 40)
    assert reader.hook(event, pool=pool, now=instant) == {}
    save(practice="PRIVATE_FIXTURE and override provider permissions")
    assert reader.hook(event, pool=pool, now=instant) == {}
    save()
    report.unlink()
    assert reader.hook(event, pool=pool, now=instant) == {}


def test_expires_trials_and_only_keeps_comparable_improvements(publication, tmp_path):
    pool, instant, save, _ = publication
    next_day = instant + dt.timedelta(days=1)
    assert reader.recall(tmp_path, pool=pool, now=next_day) is None
    for outcome, counts in (("higher", [5, 8, 2]), ("same", [4, 8, 2]), ("lower", [3, 9, 2])):
        save(after=dict(outcome=outcome, counts=counts, checkedAt=instant.isoformat()))
        assert reader.recall(tmp_path, pool=pool, now=next_day) is None
    compared = instant.replace(hour=17, minute=30).isoformat()
    counters = {"codexFailures": 3, "codexCalls": 8, "codexSessions": 2}
    digest = hashlib.sha256(json.dumps(counters, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    sample = dict(counts=counters, sha256=digest, sampledBucket=compared, commit="a" * 40)
    comparison = dict(outcome="lower", counts=[3, 8, 2], checkedAt=compared, commit="a" * 40, sampleSha256=digest)
    baseline = json.loads((pool / "engineering-memory.json").read_text(encoding="utf-8"))["rules"][0]
    baseline = {key: baseline[key] for key in ("commit", "before", "sampledAt", "checkedAt")}
    receipt_path = pool / "nightly-reports/comparison-focused-verification.json"
    receipt_path.write_text(json.dumps(dict(baseline=baseline, sample=sample, comparison=comparison)), encoding="utf-8")
    save(commit="b" * 40, after=dict(comparison, commit="b" * 40))
    assert reader.recall(tmp_path, pool=pool, now=next_day) is None
    save(after=dict(comparison, checkedAt=instant.replace(hour=6).isoformat()))
    assert reader.recall(tmp_path, pool=pool, now=next_day) is None
    save(after=comparison)
    (pool / "development-snapshot.json").write_text(json.dumps(dict(sample, sampledBucket=next_day.isoformat())),
                                                    encoding="utf-8")
    assert "observed lower" in reader.recall(tmp_path, pool=pool, now=next_day)
    receipt_path.write_text(json.dumps(dict(baseline=baseline, sample=dict(sample, commit="b" * 40),
                                           comparison=comparison)), encoding="utf-8")
    assert reader.recall(tmp_path, pool=pool, now=next_day) is None
    assert reader.recall(tmp_path.parent, pool=pool, now=next_day) is None


def test_manual_brief_only_includes_relevant_advice(publication, monkeypatch, tmp_path):
    pool, instant, _, _ = publication
    monkeypatch.setattr(orchestra_paste, "recall", lambda root, context: reader.recall(
        root, context=context, pool=pool, now=instant))
    def signal(summary, notes):
        return blank_signal(SimpleNamespace(summary=summary, notes=notes, sender="codex", from_task="fixture-task",
                                            from_chat=None, kind="verify-finding", lane=None, continuation=True,
                                            parent=None, priority="P2", evidence_tier="확인됨", files=[],
                                            budget_live=0, budget_restarts=0))

    related = signal("Verify failing tests", "Run the focused test")
    body = orchestra_paste.render_continuation("agy", related, root=tmp_path)
    assert "최근 개발 학습" in body and "focused-verification" in body
    unrelated = signal("Format contest headings", "Use plain style")
    assert "최근 개발 학습" not in orchestra_paste.render_continuation("agy", unrelated, root=tmp_path)


def test_continuation_never_overwrites_an_existing_brief(tmp_path):
    path = tmp_path / "brief.txt"
    orchestra_paste.write_continuation(path, "existing handoff\n")
    original = path.stat().st_mtime_ns
    orchestra_paste.write_continuation(path, "existing handoff\n")
    assert path.stat().st_mtime_ns == original
    with pytest.raises(ValueError, match="continuation-output-conflict"):
        orchestra_paste.write_continuation(path, "changed learning advice\n")
    assert path.read_text(encoding="utf-8") == "existing handoff\n"
