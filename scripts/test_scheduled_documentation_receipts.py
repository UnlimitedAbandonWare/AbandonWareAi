"""Receipt binding tests. Do not start a worker, contact a provider or read session data."""
import hashlib
import importlib.util
from pathlib import Path
import sys
from types import ModuleType
from unittest.mock import patch

import pytest

PRODUCER = Path(__file__).resolve().parents[1] / "var/devin-orchestrator-cutover-20261116/documentation_run.py"


@pytest.fixture
def scheduled(tmp_path):
    if not PRODUCER.is_file():
        pytest.skip("Desktop scheduled worker is not installed")
    spec = importlib.util.spec_from_file_location("scheduled_documentation", PRODUCER)
    mod = importlib.util.module_from_spec(spec)
    priorities = ModuleType("session_priorities")
    priorities.gather = lambda *_: pytest.fail("a receipt test must not access sessions")
    with patch.dict(sys.modules, {"session_priorities": priorities}):
        spec.loader.exec_module(mod)
    mod.ROOT = tmp_path
    return mod


def test_document_digests_require_verified_bytes_of_each_exact_anchor(scheduled, tmp_path):
    docs = {"docs/kb/SESSION-CLI-QUICKSTART.md": "--scope-only handoff",
            "docs/kb/even-g2-add-agent-signals-ko.md": "/api/public/g2/even-agent-connection finish_reason",
            "docs/kb/2026-11-13-meta-rayban-display-spec-ssot.md": "600×600 280 URL 0"}
    for path, text in docs.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_bytes((text + "\r\n").encode())
    checks = {"agentChecks": [True], "displayChecks": [True] * 3, "g2SourceChecks": [True]}
    expected = {key: hashlib.sha256((tmp_path / key).read_bytes()).hexdigest() for key in docs}
    assert scheduled.guide_hashes(checks) == expected
    checks["agentChecks"].append(False)
    expected.pop("docs/kb/SESSION-CLI-QUICKSTART.md")
    assert scheduled.guide_hashes(checks) == expected
    meta = "docs/kb/2026-11-13-meta-rayban-display-spec-ssot.md"
    (tmp_path / meta).write_text("unrelated", encoding="utf8")
    expected.pop(meta)
    assert scheduled.guide_hashes(checks) == expected


def test_missing_or_linked_guide_must_not_be_attested(scheduled, tmp_path):
    checks = {"agentChecks": [True]}
    assert scheduled.guide_hashes(checks) == {}
    anchor = tmp_path / "docs/kb/SESSION-CLI-QUICKSTART.md"
    anchor.parent.mkdir(parents=True)
    anchor.write_text("--scope-only handoff", encoding="utf8")
    (tmp_path / "another.md").hardlink_to(anchor)
    assert scheduled.guide_hashes(checks) == {}
