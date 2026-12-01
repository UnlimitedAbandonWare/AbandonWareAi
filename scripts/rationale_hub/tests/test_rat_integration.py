"""Read-only checks against the canonical hub; an unavailable hub is a failure.

Only loopback HTTP GETs and read-only Git commands reach the real workspace.
These tests intentionally ignore RAT_* fixture paths used by the unit tests.
"""
import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

import pytest


ROOT = Path(__file__).resolve().parents[3]
STORE = ROOT / "var" / "rationale-hub"
BASE_URL = "http://127.0.0.1:18310"
SNAPSHOT_KEYS = {
    "schema", "ts", "hour", "git", "backups", "devin", "codex",
    "queues", "live", "records", "tasks",
}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get(route):
    # Ignore machine proxies and reject redirects outside the fixed endpoint.
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(BASE_URL + route, timeout=5) as response:
            assert response.status == 200
            return response.read()
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        code = getattr(exc, "code", None)
        pytest.fail(f"Hub GET {route} failed: {type(exc).__name__}, status={code}")


def _fresh(snapshot, now):
    stamp = datetime.fromisoformat(snapshot["ts"])
    assert stamp.tzinfo is not None, "Snapshot timestamp must include its timezone"
    age = (now - stamp).total_seconds()
    assert -60 <= age <= 65 * 60, f"Snapshot age outside [-60, 3900] seconds: {age:.1f}"


def _git(*args):
    result = subprocess.run(
        ["git", "-C", str(ROOT), *args], capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=20,
    )
    assert result.returncode == 0, f"Read-only Git check failed: exit={result.returncode}"
    return result.stdout


def test_live_dashboard_responds_with_refresh():
    html = _get("/").decode("utf-8")
    assert 'http-equiv="refresh" content="30"' in html
    assert "<html" in html.lower()


def test_live_healthz_identifies_canonical_store():
    health = json.loads(_get("/healthz"))
    assert health["ok"] is True
    assert Path(health["store"]).resolve() == STORE.resolve()
    assert {"uptime_s", "last_sample", "last_collect", "errors", "last_error"} <= health.keys()


def test_live_latest_has_backward_compatible_keys():
    snapshot = json.loads(_get("/api/latest"))
    assert SNAPSHOT_KEYS <= snapshot.keys()
    assert snapshot["schema"] == "awx.rationale.v1.hourly"
    assert {"branch", "head", "notes_total", "ledger_branch", "commits_24h"} <= snapshot["git"].keys()
    assert {"total", "unsynced", "issues"} <= snapshot["records"].keys()
    assert isinstance(snapshot["tasks"], list)
    for key in ("backups", "devin", "codex", "queues", "live"):
        assert isinstance(snapshot[key], dict)
    _fresh(snapshot, datetime.now(timezone.utc))


def test_latest_json_is_fresh():
    assert (STORE / "latest.json").is_file(), "Canonical latest.json is missing"
    snapshot = json.loads((STORE / "latest.json").read_text(encoding="utf-8"))
    assert SNAPSHOT_KEYS <= snapshot.keys()
    _fresh(snapshot, datetime.now(timezone.utc))


def test_ledger_branch_exists():
    assert _git("rev-parse", "--verify", "-q", "refs/heads/rationale/ledger").strip()


def test_rationale_notes_contain_at_least_one_entry():
    notes = _git("notes", "--ref", "refs/notes/rationale", "list").splitlines()
    assert len(notes) >= 1, "No rationale Git notes exist"


def test_live_agents_view_is_loaded():
    html = _get("/agents").decode("utf-8")
    assert "<table" in html.lower()


def test_live_analysis_endpoint_is_loaded():
    assert isinstance(json.loads(_get("/api/analysis")), dict)


def test_stale_snapshot_is_rejected():
    now = datetime.now(timezone.utc)
    with pytest.raises(AssertionError, match="Snapshot age"):
        _fresh({"ts": (now - timedelta(minutes=66)).isoformat()}, now)


def test_future_snapshot_is_rejected():
    now = datetime.now(timezone.utc)
    with pytest.raises(AssertionError, match="Snapshot age"):
        _fresh({"ts": (now + timedelta(minutes=2)).isoformat()}, now)


def test_unavailable_server_is_a_failure(monkeypatch):
    class Unavailable:
        def open(self, *args, **kwargs):
            raise URLError("synthetic offline fixture")

    monkeypatch.setitem(_get.__globals__, "build_opener", lambda *args: Unavailable())
    with pytest.raises(pytest.fail.Exception, match="Hub GET /healthz failed"):
        _get("/healthz")
