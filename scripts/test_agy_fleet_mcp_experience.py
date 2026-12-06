"""Unit fixtures for optional experience in the MCP startup and evidence packets."""
import json
import sys
from unittest.mock import Mock

import pytest

from scripts import agy_fleet_mcp as mcp
from scripts import codex_turn_start_cli as cli


def _wire_bytes(packet):
    return len(json.dumps(packet, ensure_ascii=False, indent=2).encode("utf-8"))


@pytest.fixture
def cockpit(monkeypatch):
    for name in ("preflight", "scope_lease", "memsync", "checkpoint"):
        monkeypatch.setattr(cli, f"check_{name}", lambda *args: {"status": "ok"})
    monkeypatch.setattr(cli, "check_cockpit", lambda root, codex_home, *, probe_chat=True: {"status": "ok"})
    recall = Mock(return_value={"matches": [{"commitSha": "a" * 40}]})
    monkeypatch.setitem(sys.modules, "git_experience_recall", Mock(recall=recall))
    # Replace the subprocess boundary so the unit fixture controls both the
    # producer's optional module and the bridge's real CLI arguments.
    def run_script(_script, args, **options):
        cli_args = cli.build_parser().parse_args(args)
        report = cli.collect_report(cli_args)
        return {"ok": True, **report} if cli_args.json else {"ok": True, "text": cli.render_for_codemode(report)}

    monkeypatch.setattr(mcp, "_run_script", run_script)
    monkeypatch.setattr(mcp, "_coord_summary", lambda: {"activeClaims": 0, "verifyQueue": 0})
    return recall


@pytest.mark.parametrize(("kwargs", "ask", "targets"), [
    ({"focus": " prior fix "}, "prior fix", []),
    ({"target_paths": "a.py, b.py"}, None, ["a.py", "b.py"]),
])
def test_scoped_cockpit_reuses_one_recall(cockpit, kwargs, ask, targets):
    result = mcp.agy_turn_cockpit(**kwargs)
    cockpit.assert_called_once_with(mcp.ROOT, ask=ask, targets=targets, limit=3, max_bytes=900)
    assert result["gitExperience"] == cockpit.return_value
    assert "exp=" not in result["digest"]
    assert _wire_bytes(result) < 1400


def test_cockpit_is_fail_soft_and_skips_blank_scope(cockpit):
    result = mcp.agy_turn_cockpit(focus="  ", target_paths=" ")
    cockpit.assert_not_called()
    assert "gitExperience" not in result
    cockpit.side_effect = OSError("unavailable")
    result = mcp.agy_turn_cockpit(focus="prior fix")
    assert result["ok"]
    assert "gitExperience" not in result


def test_cockpit_caps_serialized_bytes_including_coordinator(monkeypatch, cockpit):
    monkeypatch.setattr(mcp, "_coord_summary", lambda: {
        "activeClaims": 1, "verifyQueue": 0, "claimWorkers": ["작업자" * 250],
    })
    cockpit.return_value = {"matches": ["한" * 235]}
    result = mcp.agy_turn_cockpit(focus="prior fix")
    assert result["gitExperience"] == cockpit.return_value
    assert result["coordinator"]["activeClaims"] == 1
    assert _wire_bytes(result) < 1400


@pytest.mark.parametrize("links_fit", [True, False])
def test_fleet_evidence_preserves_only_experience_fields_that_fit(monkeypatch, links_fit):
    links = ["git:prior-fix"] if links_fit else ["한" * 400]
    sha = "a" * 40
    monkeypatch.setattr(mcp.pkt, "load_result", lambda _: {
        "status": "DONE", "commitSha": sha, "experienceLinks": links,
    })
    result = mcp._fleet_evidence(str(mcp.SCRIPTS_DIR), 800)
    assert result["commitSha"] == sha
    assert ("experienceLinks" in result) is links_fit
    if links_fit:
        assert result["experienceLinks"] == links
    assert _wire_bytes(result) <= 800
