"""Verify the T12 follow-up briefs against the installed, unmodified UAW gate.

Run: python -B -m pytest -q -p no:cacheprovider scripts/tests/test_wave_goal_gate.py
The queue snapshot pins selection even after the runner consumes the requeue patch.
"""

import hashlib
import json
from pathlib import Path
import re
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[2]
BACKUPS = ROOT / "var/codex-loop/waves/goals/_backup-t12"
GATE = Path("C:/Users/nninn/grokbot-tools/uaw-gate/uaw_gate.ps1")
TARGET_IDS = (
    "F19-build-input-hardlink",
    "F25-tf-watch-pid-identit",
    "F28-l01-utf8-wrapper-loc",
    "F29-input-doc-watch-fetc",
    "F30-f14-rulecheck-caller",
    "F32-f14-doc-tier-python-",
    "F35-autoroute-offline-su",
    "F37-f14-standard-junit-r",
    "F38-f26-external-preimag",
)


@pytest.fixture(scope="module")
def manifest():
    """Load the immutable selection and byte-backup receipt for this migration."""
    return json.loads((BACKUPS / "manifest.json").read_text(encoding="utf-8"))


@pytest.fixture(params=TARGET_IDS)
def target(request, manifest):
    """Bind each check to a selected goal rather than a mutable queue status."""
    return next(row for row in manifest["targets"] if row["id"] == request.param)


def _run_gate(text, tmp_path):
    brief = tmp_path / "brief.md"
    brief.write_text(text, encoding="utf-8")
    assert GATE.is_file(), f"Required installed gate unavailable: {GATE}"
    result = subprocess.run(
        [
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(GATE), "-Action", "Brief", "-Kind", "codex",
            "-BriefPath", str(brief),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    verdict = json.loads(result.stdout.lstrip("\ufeff"))
    (tmp_path / "verdict.json").write_text(
        json.dumps(verdict, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    # A warning/off mode would conceal a malformed brief; it is not proof.
    assert verdict["mode"] == "enforce", verdict
    return verdict


def test_selection_recomputed_from_recorded_queue(manifest):
    """Require every eligible F goal and exclude running/unrelated work."""
    snapshot = (
        ROOT / "backups" / ("loop-" + manifest["loopId"])
        / "evidence/selected-queue.json"
    ).read_bytes()
    assert hashlib.sha256(snapshot).hexdigest() == manifest["queueSha256"]
    selected = {
        row["id"]
        for row in json.loads(snapshot)["goals"]
        if row["id"].startswith("F")
        and row.get("status") in {"QUEUED", "PARTIAL"}
        and any(
            marker in str(row.get("evidence", "")) + str(row.get("launchFail", ""))
            for marker in ("uaw_brief_gate", "done_cmd_required")
        )
    }
    assert selected == set(TARGET_IDS)
    assert selected == {row["id"] for row in manifest["targets"]}
    assert len(manifest["targets"]) == len(selected)


def test_original_byte_backups_exist(target, manifest):
    """Both required backup locations retain the exact captured preimage."""
    copies = (
        BACKUPS / Path(target["goalFile"]).name,
        ROOT / "backups" / ("loop-" + manifest["loopId"]) / target["goalFile"],
    )
    for path in copies:
        assert path.is_file(), path
        assert hashlib.sha256(path.read_bytes()).hexdigest() == target["beforeSha256"]


def test_goal_headers_preserve_original_intent_and_acceptance(target, manifest):
    """Only the heading/preamble change; the original body stays byte-identical."""
    original = (BACKUPS / Path(target["goalFile"]).name).read_bytes()
    rewritten = (ROOT / target["goalFile"]).read_bytes()
    assert rewritten.endswith(original.partition(b"\n")[2])
    text = rewritten.decode("utf-8-sig")
    heading = text.splitlines()[0]
    assert heading == "# " + target["title"]
    assert " + " not in heading
    goal = re.search(r"(?im)^goal:\s*(.+)$", text)
    assert goal is not None and " + " not in goal[1]
    for label, value in (
        ("SCOPE", ", ".join(target["scope"])),
        ("VERIFY", target["verify"]),
        ("RESEARCH", ", ".join(target["research"])),
    ):
        assert re.findall(rf"(?m)^{label}: ([^\r\n]+)", text) == [value]
    for path in target["scope"] + target["research"]:
        assert path in manifest["rgVerifiedPaths"]
        assert (ROOT / path).is_file(), path
    assert target["verify"].strip()


def test_each_goal_passes_installed_gate(target, tmp_path):
    """Match the supervisor's done-command append without launching any agent."""
    text = (ROOT / target["goalFile"]).read_text(encoding="utf-8-sig")
    verdict = _run_gate(text + "\nVERIFY: " + target["verify"] + "\n", tmp_path)
    assert verdict["ok"] is True, verdict
    assert verdict["reasons"] == [], verdict
    assert verdict["kind"] == "codex"


@pytest.mark.parametrize(
    ("text", "reason"),
    (
        (
            "# Repair a synthetic fixture\nVERIFY: python -B -m pytest synthetic.py\n",
            "scope_missing:",
        ),
        (
            "# Repair fixture + change routing\nSCOPE: synthetic.py\n"
            "VERIFY: python -B -m pytest synthetic.py\n",
            "compound_goal:",
        ),
    ),
)
def test_installed_gate_still_rejects_invalid_write_briefs(text, reason, tmp_path):
    """Positive migrations must not rely on a disabled or weakened gate."""
    verdict = _run_gate(text, tmp_path)
    assert verdict["ok"] is False, verdict
    assert any(item.startswith(reason) for item in verdict["reasons"]), verdict


def test_gate_and_loop_source_hashes_unchanged(manifest):
    """The migration modifies briefs, never the enforcing gate or loop source."""
    hashes = manifest["protectedHashes"]
    assert GATE.as_posix() in hashes
    assert any(path.endswith("/uaw_gate_lib.ps1") for path in hashes)
    assert any(path.endswith("/codex_loop.py") for path in hashes)
    for path, expected in hashes.items():
        assert hashlib.sha256(Path(path).read_bytes()).hexdigest() == expected, path
