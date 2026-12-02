import json
import tempfile
from datetime import date
from pathlib import Path

import codex_efficiency_audit as audit
from test_codex_efficiency_audit import _exec, _write_rollout


def _report(tmp, records, **kwargs):
    root = Path(tmp)
    _write_rollout(root, f"rollout-{date.today()}T09-00-00-reuse.jsonl", records)
    return audit.build_report(root, 3, 5, 10, repo_root=root, **kwargs)


def test_experience_reuse_reports_only_counts_and_output_token_estimates():
    skill = "Get-Content private_skill/SKILL.md"
    doc = "Get-Content private_docs/AGENTS.md"
    failed = "python scripts/synthetic.py --arg PRIVATE_ARGUMENT"
    records = [
        _exec("t1", skill, stdout="12345678"),
        _exec("t2", skill, stdout="12345678"),
        _exec("t1", doc, stdout="1234"),
        _exec("t2", doc, stdout="1234"),
        _exec("t2", failed, status="failed", exit_code=2, stderr="FAILURE!"),
        _exec("t2", failed, status="failed", exit_code=2, stderr="FAILURE!"),
        _exec("t2", failed, status="failed", exit_code=2, stderr="FAILURE!"),
        _exec("t2", failed + " different", status="failed", exit_code=2),
        _exec("t2", failed, status="failed", exit_code=2),
        _exec("t2", failed),
        _exec("t2", failed, status="failed", exit_code=2),
        _exec("t3", failed, status="failed", exit_code=2),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        report = _report(tmp, records)
    signals = report["experienceReuseSignals"]
    assert signals["repeatedDocReads"] == 1
    assert signals["repeatedSkillReads"] == 1
    assert signals["repeatFailureStreaks"] == 1
    assert signals["repeatFailureExtraAttempts"] == 2
    assert signals["estDocReadTokensSaved"] == 3
    assert signals["estRepeatFailureTokensSaved"] == 4
    assert signals["estTokensSaved"] == 7
    assert all(type(v) is int and v >= 0 for v in signals.values())
    assert not any(s in json.dumps(signals) for s in (
        "private_skill", "private_docs", "PRIVATE_ARGUMENT", "FAILURE!",
    ))
    assert "## experienceReuseSignals" in audit.render_md(report)


def test_experience_reuse_respects_the_sample_tail_and_excludes_failed_reads():
    doc = "Get-Content AGENTS.md"
    records = [
        _exec("before", doc, stdout="rules"),
        {"type": "event_msg", "payload": {"padding": "x" * 2048}},
        _exec("inside", doc, stdout="rules"),
        _exec("inside", doc, status="failed", exit_code=1, stderr="missing"),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        report = _report(tmp, records, tail_kib=1)
    assert report["coverage"]["clipped_files"] == 1
    signals = report["experienceReuseSignals"]
    assert all(v == 0 for v in signals.values())
