import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile


SCRIPT = Path(__file__).with_name("runtime_hygiene_audit.py")
RUNTIME = "run/g2-runtime"
MAIN = "boot-" + "a" * 20
ROLLBACK = "boot-" + "b" * 20
DEV = "boot-" + "c" * 20
CANDIDATE = "boot-" + "d" * 20
OTHER = "boot-" + "e" * 20
BASE = """\
spring:
  lifecycle:
    timeout-per-shutdown-phase: ${SPRING_LIFECYCLE_SHUTDOWN_TIMEOUT:20s}
server:
  shutdown: ${SERVER_SHUTDOWN:graceful} # expected default
---
spring:
  config:
    activate:
      on-profile: unrelated
"""
META = """\
spring:
  datasource:
    url: ${LMS_DB_URL:jdbc:h2:file:./var/meta-display-db/lmsdb;MODE=MariaDB}
    driver-class-name: org.h2.Driver
"""


def write(root, relative, content):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def receipt(root, name, data):
    write(root, f"{RUNTIME}/{name}.json", json.dumps(data))


def artifact(root, release, base=BASE, meta=META):
    folder = root / RUNTIME / "releases" / release
    folder.mkdir(parents=True)
    with ZipFile(folder / "app.jar", "w") as jar:
        jar.writestr("BOOT-INF/classes/application.yml", base)
        jar.writestr("BOOT-INF/classes/application-meta-display.yml", meta)
    return folder


def audit(root):
    result = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--root", str(root), "--json"],
        capture_output=True, text=True, encoding="utf-8", timeout=15, check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout), result.stdout


def test_protection_comes_from_manager_receipts_and_keeps_missing_rollback(tmp_path):
    main_folder = artifact(tmp_path, MAIN)
    artifact(tmp_path, DEV)
    artifact(tmp_path, CANDIDATE)
    artifact(tmp_path, OTHER)
    receipt(tmp_path, "current", {"release": str(main_folder), "previousRelease": ROLLBACK})
    receipt(tmp_path, "main", {"release": f"{RUNTIME}/releases/{MAIN}"})
    receipt(tmp_path, "dev", {"release": f"releases/{DEV}"})
    receipt(tmp_path, "transaction", {
        "phase": "verified-candidate", "candidate": CANDIDATE,
        "previousSelection": {"release": MAIN, "previousRelease": ROLLBACK},
    })

    report, _ = audit(tmp_path)
    releases = report["protected_releases"]
    by_id = {release["id"]: release for release in releases["entries"]}
    assert set(by_id) == {MAIN, ROLLBACK, DEV, CANDIDATE}
    assert by_id[MAIN]["references"] == [
        "current.release", "main.release", "transaction.previousSelection.release",
    ]
    assert by_id[MAIN]["artifact_present"] is True
    assert by_id[ROLLBACK]["artifact_present"] is False
    assert releases["receipt_status"]["current"] == "read"


def test_reports_packaged_drift_without_claiming_effective_runtime_settings(tmp_path):
    write(tmp_path, "main/resources/application.yml", BASE)
    write(tmp_path, "main/resources/application-meta-display.yml", META)
    main_folder = artifact(tmp_path, MAIN, BASE.replace("20s", "5s"),
                           META.replace("file:./var/meta-display-db/", "mem:"))
    receipt(tmp_path, "current", {"release": str(main_folder)})
    write(tmp_path, "var/meta-display-db/lmsdb.mv.db", "placeholder")

    report, _ = audit(tmp_path)
    shutdown = report["graceful_shutdown"]
    assert shutdown["source"]["status"] == "configured"
    assert shutdown["source"]["timeout_seconds"] == 20
    assert shutdown["selected_release"]["status"] == "mismatch"
    assert shutdown["selected_release"]["timeout_seconds"] == 5
    database = report["h2_persistence"]
    assert database["source"]["status"] == "configured"
    assert database["selected_release"]["status"] == "mismatch"
    assert database["default_file_present"] is True


def test_records_read_errors_and_never_reports_raw_values(tmp_path):
    write(tmp_path, f"{RUNTIME}/current.json", "{not-json")
    receipt(tmp_path, "main", {"release": f"../private-fixture-value/{MAIN}"})
    write(tmp_path, "main/resources/application.yml", BASE.replace("20s", "private-fixture-value"))
    write(tmp_path, "main/resources/application-meta-display.yml",
          META.replace(";MODE=MariaDB", ";PASSWORD=private-fixture-value"))

    report, output = audit(tmp_path)
    releases = report["protected_releases"]
    assert releases["receipt_status"]["current"] == "unreadable"
    assert releases["invalid_references"] == ["main.release"]
    assert releases["entries"] == []
    assert report["graceful_shutdown"]["source"]["status"] == "unknown"
    assert report["h2_persistence"]["source"]["status"] == "configured"
    assert "private-fixture-value" not in output


def test_batch_warnings_ignore_comments_echo_and_unrelated_process_kills(tmp_path):
    write(tmp_path, "Legacy.bat", "\n".join([
        "@rem taskkill /F /IM java.exe", ":: gradlew bootRun", "echo taskkill /IM java.exe",
        "taskkill /F /IM notepad.exe", "taskkill /F /IM java.exe & echo private-fixture-value",
        "call gradlew.bat bootRun", r'powershell -File "%~dp0scripts\stop_rag_stack.ps1"',
        r"""powershell -Command "if (Test-Path 'guard') { & '.\scripts\start_rag_stack.ps1' }" """,
        r'if defined DRY_RUN echo powershell -File "scripts\start_rag_stack.ps1"',
    ]))
    write(tmp_path, "scripts/Managed.bat", r"python scripts\rag_bat_controller_bridge.py restart")
    write(tmp_path, "scripts/Preview.bat", "java -jar preview.jar --server.port=18790")
    write(tmp_path, "Archive/Unrelated.bat", "taskkill /F /IM java.exe")

    report, output = audit(tmp_path)
    findings = report["legacy_bat_conflicts"]["findings"]
    assert [(row["path"], row["line"], row["kind"]) for row in findings] == [
        ("Legacy.bat", 5, "jvm-image-stop"),
        ("Legacy.bat", 6, "direct-boot-run"),
        ("Legacy.bat", 7, "legacy-stack-stop"),
        ("Legacy.bat", 8, "legacy-stack-start"),
    ]
    assert "private-fixture-value" not in output


def test_reports_resource_footprint_and_leaves_fixture_untouched(tmp_path):
    artifact(tmp_path, MAIN)
    receipt(tmp_path, "current", {"release": MAIN})
    db = write(tmp_path, "var/meta-display-db/lmsdb.mv.db", "fixture")
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}

    report, _ = audit(tmp_path)
    resources = report["resource_usage"]
    assert resources["disk"]["volume_total_bytes"] > 0
    assert resources["disk"]["boot_jar_count"] == 1
    assert resources["disk"]["boot_jar_bytes"] > 0
    assert resources["disk"]["default_h2_file_bytes"] == db.stat().st_size
    assert "cpu_percent" in resources["host"] and "ram_available_bytes" in resources["host"]
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == before
