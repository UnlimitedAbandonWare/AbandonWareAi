import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WRAPPER_SUFFIXES = {".bat", ".cmd", ".ps1"}

TARGET_RE = re.compile(
    r"(?P<token>"
    r"(?:%~dp0\.?|%ROOT%|%PROJECT_ROOT%|%AWX_DIGEST_ROOT%|%SCRIPT_DIR%)?"
    r"\\?(?:[A-Za-z0-9_.%\-]+\\)*"
    r"[A-Za-z0-9_.\-]+\.(?:py|ps1|bat|cmd|mjs|js)"
    r")",
    re.IGNORECASE,
)
JOIN_PATH_RE = re.compile(
    r"Join-Path\s+(?:-LiteralPath\s+)?\$[Rr]oot\s+['\"]([^'\"]+\.(?:py|ps1|bat|cmd|mjs|js))['\"]",
    re.IGNORECASE,
)
REPO_PREFIXES = (
    "%~dp0.",
    "%~dp0",
    "%ROOT%",
    "%PROJECT_ROOT%",
    "%AWX_DIGEST_ROOT%",
    "%SCRIPT_DIR%",
)
SKIPPED_TOP_LEVEL = {
    ".git",
    ".gradle",
    ".agents",
    ".windsurf",
    "bin",
    "build",
    "data",
    "docs",
    "gradle",
    "node_modules",
    "out",
    "temp",
    "tmp",
    "var",
    "__patch_drop__",
}
KNOWN_OUT_OF_SCOPE_UNGUARDED: set[str] = set()


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def root_wrappers() -> list[Path]:
    return sorted(
        path
        for path in ROOT.iterdir()
        if path.is_file() and path.suffix.lower() in WRAPPER_SUFFIXES
    )


def _strip_token(token: str) -> str:
    return token.strip().strip("\"'`(),;")


def _normalize_target(token: str, rooted: bool = False) -> str | None:
    token = _strip_token(token).replace("/", "\\")
    lower = token.lower()
    if lower.startswith(("http:", "https:", "\\\\")) or re.match(r"^[a-z]:\\", lower):
        return None
    explicit_root = rooted
    for prefix in REPO_PREFIXES:
        if token.lower().startswith(prefix.lower()):
            explicit_root = True
            token = token[len(prefix):]
            break
    token = token.lstrip("\\")
    if token.lower().startswith(".\\"):
        token = token[2:]
    if not token or "%" in token or "$" in token:
        return None
    if "\\" not in token and not explicit_root:
        return None
    parts = [part for part in token.split("\\") if part]
    if not parts or parts[0].lower() in SKIPPED_TOP_LEVEL:
        return None
    if len(parts) == 1 and not explicit_root:
        return None
    return "/".join(parts).lower()


def _is_comment_or_echo(stripped: str) -> bool:
    lower = stripped.lower()
    return (
        not stripped
        or lower.startswith("rem ")
        or lower.startswith("rem\t")
        or lower.startswith("::")
        or lower.startswith("#")
        or lower.startswith("echo")
    )


def extract_wrapper_targets(wrapper: Path) -> list[tuple[str, bool]]:
    targets: list[tuple[str, bool]] = []
    for line in read_text(wrapper).splitlines():
        stripped = line.strip()
        if _is_comment_or_echo(stripped):
            continue
        optional = bool(re.search(r"\bif\s+(?:not\s+)?exist\b", stripped, re.IGNORECASE))
        optional = optional or "test-path" in stripped.lower()
        for match in TARGET_RE.finditer(stripped):
            normalized = _normalize_target(match.group("token"))
            if normalized:
                targets.append((normalized, optional))
        for match in JOIN_PATH_RE.finditer(stripped):
            normalized = _normalize_target(match.group(1), rooted=True)
            if normalized:
                targets.append((normalized, optional))
    deduped: dict[str, bool] = {}
    for target, optional in targets:
        deduped[target] = deduped.get(target, True) and optional
    return sorted(deduped.items())


def has_explicit_missing_target_guard(text: str, target: str) -> bool:
    lower = text.lower()
    basename = target.rsplit("/", 1)[-1]
    return (
        "missing required target" in lower
        and basename in lower
        and re.search(r"exit\s+(?:/b\s+)?12\b", lower) is not None
    )


def run_process(args: list[str], cwd: Path = ROOT, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=False,
    )


def noninteractive_env() -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "AWX_AGENT": "1",
            "AWX_NO_PAUSE": "1",
            "AWX_RAG_NO_PAUSE": "1",
            "AWX_NONINTERACTIVE": "1",
            "NONINTERACTIVE": "1",
        }
    )
    return env


def test_root_wrapper_target_inventory_has_no_new_unguarded_missing_targets() -> None:
    wrappers = root_wrappers()
    assert wrappers, "no root .bat/.cmd/.ps1 wrappers found"
    missing_unguarded: set[str] = set()
    for wrapper in wrappers:
        text = read_text(wrapper)
        for target, optional in extract_wrapper_targets(wrapper):
            if optional or (ROOT / target).exists():
                continue
            if has_explicit_missing_target_guard(text, target):
                continue
            missing_unguarded.add(f"{wrapper.name}:{target}")
    unexpected = sorted(missing_unguarded - KNOWN_OUT_OF_SCOPE_UNGUARDED)
    assert unexpected == []


def test_wrapper_target_extractor_covers_all_root_wrappers() -> None:
    wrappers = root_wrappers()
    extracted = {wrapper.name: dict(extract_wrapper_targets(wrapper)) for wrapper in wrappers}
    assert len(wrappers) >= 56
    assert sum(len(targets) for targets in extracted.values()) >= 80
    assert "tools/local_dev/aw_dev.py" in extracted["aw-dev.cmd"]
    assert "tools/local_dev/aw_dev.py" in extracted["aw-dev.ps1"]
    assert "scripts/script_doctor.py" in extracted["Doctor-Scripts.bat"]
    assert "scripts/verify_codex_recent_hotspots.py" in extracted["Verify-Codex-Hotspots.bat"]
    assert "scripts/antigravity_skill_doctor.py" in extracted["Doctor-Agents.bat"]


def test_aw_dev_missing_target_guard_static() -> None:
    cmd_text = read_text(ROOT / "aw-dev.cmd")
    ps1_text = read_text(ROOT / "aw-dev.ps1")
    for text in (cmd_text, ps1_text):
        assert "missing required target tools\\local_dev\\aw_dev.py" in text
    assert "exit /b 12" in cmd_text
    assert re.search(r"^\s*exit 12\s*$", ps1_text, re.MULTILINE)
    assert 'set "AW_DEV_PY=%ROOT%tools\\local_dev\\aw_dev.py"' in cmd_text
    assert '"%AW_DEV_PY%"' in cmd_text
    assert "$AwDevPy = Join-Path $Root 'tools\\local_dev\\aw_dev.py'" in ps1_text
    assert "& $Py -B $AwDevPy @args" in ps1_text


def test_aw_dev_missing_target_behavior_is_clean() -> None:
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_root = Path(temp_dir)
        for wrapper_name in ("aw-dev.cmd", "aw-dev.ps1"):
            shutil.copy2(ROOT / wrapper_name, temp_root / wrapper_name)

        cmd_result = run_process(["cmd.exe", "/c", str(temp_root / "aw-dev.cmd"), "--help"], cwd=temp_root)
        ps1_result = run_process(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(temp_root / "aw-dev.ps1"),
                "--help",
            ],
            cwd=temp_root,
        )
        for result in (cmd_result, ps1_result):
            assert result.returncode == 12
            assert "missing required target tools\\local_dev\\aw_dev.py" in result.stdout
            assert "can't open file" not in result.stdout
            assert "Traceback" not in result.stdout


def test_doctor_and_hotspots_batch_hardening_static() -> None:
    doctor = read_text(ROOT / "Doctor-Scripts.bat")
    hotspots = read_text(ROOT / "Verify-Codex-Hotspots.bat")

    assert 'set "PYTHONUTF8=1"' in doctor
    assert 'set "PYTHONIOENCODING=utf-8"' in doctor
    assert 'set "DOCTOR_PY=python"' in doctor
    assert "where %DOCTOR_PY%" in doctor
    assert 'set "EXITCODE=%ERRORLEVEL%"' in doctor
    assert "endlocal & exit /b %EXITCODE%" in doctor
    assert not re.search(r"^\s*pause\b", doctor, re.IGNORECASE | re.MULTILINE)

    assert 'set "PYTHONUTF8=1"' in hotspots
    assert 'set "PYTHONIOENCODING=utf-8"' in hotspots
    assert 'set "HOTSPOT_PY=python"' in hotspots
    assert "where %HOTSPOT_PY%" in hotspots
    assert 'set "VRF_EXIT=%ERRORLEVEL%"' in hotspots
    assert "endlocal & exit /b %VRF_EXIT%" in hotspots
    for marker in (
        "AWX_AGENT",
        "CI",
        "DEVIN",
        "AGENT_SESSION",
        "AWX_AGENT_WORKER",
        "CONTINUOUS_INTEGRATION",
        "CODEX",
        "CODEX_SESSION",
        "CODEX_THREAD_ID",
        "NONINTERACTIVE",
        "AWX_NONINTERACTIVE",
        "AWX_NO_PAUSE",
        "AWX_RAG_NO_PAUSE",
    ):
        assert marker in hotspots


@pytest.mark.parametrize(
    ("wrapper", "invalid_exit"),
    [
        ("Doctor-Scripts.bat", 3),
        ("Verify-Codex-Hotspots.bat", 2),
    ],
)
def test_doctor_and_hotspots_noninteractive_exit_forwarding(wrapper: str, invalid_exit: int) -> None:
    env = noninteractive_env()
    help_result = run_process(["cmd.exe", "/c", wrapper, "--help"], env=env)
    invalid_result = run_process(["cmd.exe", "/c", wrapper, "--definitely-invalid"], env=env)

    assert help_result.returncode == 0, help_result.stdout
    assert invalid_result.returncode == invalid_exit, invalid_result.stdout
    assert "Press any key to continue" not in help_result.stdout
    assert "Press any key to continue" not in invalid_result.stdout


def test_doctor_agents_and_tb_foreign_cwd_execution() -> None:
    import json

    env = noninteractive_env()
    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    foreign_cwd = system_root / "System32"
    if not foreign_cwd.is_dir():
        foreign_cwd = ROOT.parent

    doctor_result = run_process(["cmd.exe", "/c", str(ROOT / "Doctor-Agents.bat"), "--json"], cwd=foreign_cwd, env=env)
    assert doctor_result.returncode == 0, doctor_result.stdout
    payload = json.loads(doctor_result.stdout)
    assert payload.get("ok") is True
    assert "workspace" in (payload.get("summary") or {})

    tb_doctor = run_process(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "scripts" / "tb.ps1"), "doctor"],
        cwd=foreign_cwd,
        env=env,
    )
    assert tb_doctor.returncode == 0, tb_doctor.stdout

    tb_trace = run_process(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "scripts" / "tb.ps1"), "trace", "--help"],
        cwd=foreign_cwd,
        env=env,
    )
    assert tb_trace.returncode == 12, tb_trace.stdout
    assert "tb: trace unavailable" in tb_trace.stdout
