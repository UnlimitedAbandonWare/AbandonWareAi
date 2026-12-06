"""Audit demo-1 receipts, packaged defaults, launcher hazards and resource usage.

Run with python -B and --json to capture one compact, read-only snapshot.
"""

import argparse
from collections import defaultdict
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import stat
import time
from zipfile import BadZipFile, ZipFile

try:
    import yaml
except ImportError:
    yaml = None

try:
    import psutil
except ImportError:
    psutil = None


ROOT = Path(__file__).resolve().parents[2]
RUNTIME = Path("run/g2-runtime")
RELEASES = RUNTIME / "releases"
DEFAULT_DB = Path("var/meta-display-db/lmsdb.mv.db")
BOOT_ID = re.compile(r"boot-[0-9a-f]{20}")
LEGACY_ID = re.compile(r"[0-9a-f]{20}")
MAX_TEXT_BYTES = 512 * 1024
CONFIGS = ("application.yml", "application-meta-display.yml")
RECEIPT_FIELDS = {
    "current": ("release", "previousRelease"),
    "main": ("release",),
    "dev": ("release",),
    "transaction": ("release", "candidate", "previous.release", "replacement.release",
                    "previousSelection.release", "previousSelection.previousRelease"),
    "pending-main-launch": ("release",),
}
BATCH_RULES = {
    "jvm-image-stop": (
        r'\btaskkill(?:\.exe)?\b[^&|]*?/im\s+"?javaw?(?:\.exe)?\b'
        r'|\bstop-process\b[^&|]*?-name\s+["\']?javaw?(?:\.exe)?\b'
        r'|\bget-process\s+["\']?javaw?(?:\.exe)?\b[^&]*?\|\s*stop-process\b'
    ),
    "direct-boot-run": r"\bgradle(?:w)?(?:\.bat)?\b[^&|]*\bbootrun\b",
    "direct-managed-jar": (
        r"\bjavaw?(?:\.exe)?\b[^&|]*\s-jar\s+[^&|]*"
        r"(?:[\\/]g2-runtime[\\/]|--server\.port[= ](?:18180|18190)\b)"
    ),
    "legacy-stack-start": r"""(?:\s-file\s+|&\s*)["']?[^"'&|]*\bstart_rag_stack\.ps1\b""",
    "legacy-stack-stop": r"""(?:\s-file\s+|&\s*)["']?[^"'&|]*\bstop_rag_stack\.ps1\b""",
}
BATCH_RULES = {kind: re.compile(pattern, re.I) for kind, pattern in BATCH_RULES.items()}
NON_COMMAND = re.compile(
    r"^\s*@?\s*(?:::|:[^:]|rem(?:\s|$)|(?:if\b[^&|]*?\s+)?echo(?:[.\s(/]|$))", re.I
)


def local_stat(root, path):
    """Stat a root-relative path, rejecting symlinks and Windows reparse points."""
    if path.is_absolute() or ".." in path.parts:
        raise OSError("out-of-scope path")
    full = root
    for part in ("", *path.parts):
        full /= part
        item = full.lstat()
        if stat.S_ISLNK(item.st_mode) or (
            getattr(item, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise OSError("linked path")
    return item


def local_file_size(root, path):
    try:
        item = local_stat(root, path)
        return item.st_size if stat.S_ISREG(item.st_mode) else None
    except OSError:
        return None


def read_text(root, path, errors="strict"):
    if not stat.S_ISREG(local_stat(root, path).st_mode):
        raise OSError("not a regular file")
    with (root / path).open("rb") as stream:
        data = stream.read(MAX_TEXT_BYTES + 1)
    if len(data) > MAX_TEXT_BYTES:
        raise ValueError("file too large")
    return data.decode("utf-8-sig", errors=errors)


def lookup(mapping, dotted_key):
    for key in dotted_key.split("."):
        mapping = mapping.get(key) if isinstance(mapping, dict) else None
    return mapping


def read_receipts(root):
    records, statuses = {}, {}
    for name in RECEIPT_FIELDS:
        try:
            record = json.loads(read_text(root, RUNTIME / f"{name}.json"))
            if not isinstance(record, dict):
                raise ValueError("expected object")
        except FileNotFoundError:
            statuses[name] = "missing"
        except (OSError, ValueError):
            statuses[name] = "unreadable"
        else:
            records[name], statuses[name] = record, "read"
    return records, statuses


def release_id(root, reference):
    """Return a validated Boot ID, or None for a legacy classpath release."""
    if not isinstance(reference, str):
        raise ValueError("invalid release reference")
    path = Path(reference)
    name = path.name
    if path not in (Path(name), Path("releases") / name, RELEASES / name,
                    root / RELEASES / name):
        raise ValueError("release reference outside releases")
    if BOOT_ID.fullmatch(name):
        return name
    if LEGACY_ID.fullmatch(name):
        return None
    raise ValueError("invalid release id")


def protected_releases(root, records, statuses):
    references, invalid = defaultdict(list), []
    selected = None
    for name, fields in RECEIPT_FIELDS.items():
        for field in fields:
            reference = lookup(records.get(name), field)
            if reference is None:
                continue
            label = f"{name}.{field}"
            try:
                release = release_id(root, reference)
            except ValueError:
                invalid.append(label)
                continue
            if release:
                references[release].append(label)
                if label == "current.release":
                    selected = release
    entries = [
        {
            "id": release, "references": sorted(labels),
            "artifact_present": local_file_size(root, RELEASES / release / "app.jar") is not None,
        }
        for release, labels in sorted(references.items())
    ]
    return {"entries": entries, "receipt_status": statuses,
            "invalid_references": sorted(invalid)}, selected


def yaml_documents(text):
    try:
        return [doc for doc in yaml.safe_load_all(text) if isinstance(doc, dict)]
    except yaml.YAMLError:
        return None


def config_documents(root, selected=None, *, packaged=False):
    if yaml is None:
        return {}, "yaml-unavailable"
    if packaged and selected is None:
        return {}, "no-selected-boot-release"
    documents = {}
    if not packaged:
        for name in CONFIGS:
            try:
                documents[name] = yaml_documents(read_text(root, Path("main/resources") / name))
            except (OSError, ValueError):
                documents[name] = None
        return documents, "source-defaults"
    path = RELEASES / selected / "app.jar"
    if local_file_size(root, path) is None:
        return {}, "selected-jar-unavailable"
    try:
        with ZipFile(root / path) as jar:
            for name in CONFIGS:
                entry = f"BOOT-INF/classes/{name}"
                try:
                    info = jar.getinfo(entry)
                    if info.file_size <= MAX_TEXT_BYTES:
                        documents[name] = yaml_documents(jar.read(info).decode("utf-8-sig"))
                except (KeyError, UnicodeError):
                    documents[name] = None
    except (OSError, BadZipFile, RuntimeError, NotImplementedError):
        return {}, "selected-jar-unreadable"
    return documents, "packaged-defaults"


def configured_default(value):
    if not isinstance(value, str):
        return None
    placeholder = re.fullmatch(r"\$\{[A-Za-z0-9_.-]+:([^{}]*)\}", value)
    if placeholder:
        value = placeholder.group(1)
    value = value.strip()
    return value if value and not value.startswith("$") else None


def values(documents, key, parse):
    raw = [lookup(doc, key) for doc in documents]
    return {parse(value) for value in raw if value is not None}


def timeout_seconds(value):
    value = str(value) if type(value) is int else configured_default(value)
    match = re.fullmatch(r"([0-9]{1,12})(ms|s|m)?", value or "")
    if not match:
        return None
    number, unit = match.groups()
    return int(number) * {None: .001, "ms": .001, "s": 1, "m": 60}[unit]


def shutdown_mode(value):
    mode = (configured_default(value) or "").lower()
    return mode if mode in ("graceful", "immediate") else None


def shutdown_config(configs, scope):
    base = configs.get("application.yml") or []
    profile = configs.get("application-meta-display.yml") or []
    modes = values(base, "server.shutdown", shutdown_mode)
    timeouts = values(base, "spring.lifecycle.timeout-per-shutdown-phase", timeout_seconds)
    observed_modes = modes | values(profile, "server.shutdown", shutdown_mode)
    observed_timeouts = timeouts | values(
        profile, "spring.lifecycle.timeout-per-shutdown-phase", timeout_seconds
    )
    if (observed_modes - {None, "graceful"}) or (observed_timeouts - {None, 20}):
        status = "mismatch"
    elif modes and timeouts and None not in (observed_modes | observed_timeouts):
        status = "configured"
    else:
        status = "unknown"
    return {
        "status": status, "scope": scope,
        "mode": next(iter(observed_modes)) if len(observed_modes) == 1 else None,
        "timeout_seconds": next(iter(observed_timeouts)) if len(observed_timeouts) == 1 else None,
    }


def h2_file_lmsdb(value):
    default = configured_default(value)
    if default is None:
        return None
    prefix = "jdbc:h2:file:"
    location = default.split(";", 1)[0]
    database = location[len(prefix):].replace("\\", "/").split("/")[-1]
    return location.startswith(prefix) and database == "lmsdb"


def h2_config(configs, scope):
    profile = configs.get("application-meta-display.yml") or []
    urls = values(profile, "spring.datasource.url", h2_file_lmsdb)
    drivers = values(profile, "spring.datasource.driver-class-name", configured_default)
    if False in urls or drivers - {None, "org.h2.Driver"}:
        status = "mismatch"
    elif urls == {True} and None not in drivers:
        status = "configured"
    else:
        status = "unknown"
    return {"status": status, "scope": scope, "profile": "meta-display"}


def list_folder(root, path):
    if not stat.S_ISDIR(local_stat(root, path).st_mode):
        raise OSError("not a directory")
    return sorted((root / path).iterdir())


def batch_conflicts(root):
    findings, unreadable = [], []
    scanned = 0
    for folder in (Path("."), Path("scripts")):
        try:
            paths = list_folder(root, folder)
        except FileNotFoundError:
            continue
        except OSError:
            unreadable.append(folder.as_posix())
            continue
        for path in paths:
            if path.suffix.lower() != ".bat" or re.search(
                r"auth|credential|password|secret|token|(?:^|[-_])key(?:[-_.]|$)", path.name, re.I
            ):
                continue
            relative = path.relative_to(root)
            try:
                content = read_text(root, relative, errors="replace")
            except (OSError, ValueError):
                unreadable.append(relative.as_posix())
                continue
            scanned += 1
            for number, line in enumerate(content.splitlines(), 1):
                if NON_COMMAND.match(line):
                    continue
                for kind, pattern in BATCH_RULES.items():
                    if pattern.search(line):
                        findings.append({"path": relative.as_posix(), "line": number, "kind": kind})
    return {"scanned_files": scanned, "unreadable": unreadable, "findings": findings}


def runtime_process(record):
    pid, created = record.get("pid"), record.get("created")
    if type(pid) is not int or pid <= 0 or not isinstance(created, str):
        return None
    try:
        process = psutil.Process(pid)
        started = datetime.fromisoformat(created.replace("Z", "+00:00"))
        if started.tzinfo is not None and abs(process.create_time() - started.timestamp()) < 1:
            process.cpu_percent()
            return process
    except (psutil.Error, OSError, ValueError, OverflowError):
        pass
    return None


def cpu_ram(records):
    host = {"cpu_percent": None, "ram_total_bytes": None, "ram_available_bytes": None}
    roles = {role: {"status": "unobserved"} for role in ("main", "dev")}
    if psutil is None:
        host["status"] = "psutil-unavailable"
        return host, roles
    try:
        psutil.cpu_percent()
        processes = {role: runtime_process(records.get(role, {})) for role in roles}
        time.sleep(.1)
        memory = psutil.virtual_memory()
        host.update(status="observed", cpu_percent=psutil.cpu_percent(),
                    ram_total_bytes=memory.total, ram_available_bytes=memory.available)
    except (psutil.Error, OSError):
        host["status"] = "metrics-unavailable"
        return host, roles
    for role, process in processes.items():
        if process is None:
            continue
        try:
            cpu, rss = process.cpu_percent(), process.memory_info().rss
            if process.is_running():
                roles[role] = {"status": "observed", "cpu_percent": cpu, "rss_bytes": rss}
        except (psutil.Error, OSError):
            pass
    return host, roles


def disk_footprint(root, db_size):
    disk = {"volume_total_bytes": None, "volume_used_bytes": None, "volume_free_bytes": None,
            "boot_jar_count": None, "boot_jar_bytes": None, "unavailable_boot_jars": None,
            "default_h2_file_bytes": db_size}
    try:
        volume = shutil.disk_usage(root)
        disk.update(volume_total_bytes=volume.total, volume_used_bytes=volume.used,
                    volume_free_bytes=volume.free)
    except OSError:
        pass
    try:
        paths = list_folder(root, RELEASES)
    except OSError:
        return disk
    sizes = [local_file_size(root, RELEASES / path.name / "app.jar") for path in paths
             if BOOT_ID.fullmatch(path.name)]
    observed = [size for size in sizes if size is not None]
    disk.update(boot_jar_count=len(observed), boot_jar_bytes=sum(observed),
                unavailable_boot_jars=len(sizes) - len(observed))
    return disk


def audit(root):
    records, statuses = read_receipts(root)
    protection, selected = protected_releases(root, records, statuses)
    source, source_scope = config_documents(root)
    packaged, packaged_scope = config_documents(root, selected, packaged=True)
    host, processes = cpu_ram(records)
    db_size = local_file_size(root, DEFAULT_DB)
    return {
        "protected_releases": protection,
        "graceful_shutdown": {
            "source": shutdown_config(source, source_scope),
            "selected_release": shutdown_config(packaged, packaged_scope),
        },
        "h2_persistence": {
            "source": h2_config(source, source_scope),
            "selected_release": h2_config(packaged, packaged_scope),
            "default_file_present": db_size is not None,
        },
        "legacy_bat_conflicts": batch_conflicts(root),
        "resource_usage": {"host": host, "runtime_processes": processes,
                           "disk": disk_footprint(root, db_size)},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root")
    parser.add_argument("--json", action="store_true", help="emit compact JSON")
    args = parser.parse_args()
    root = Path(os.path.abspath(args.root))
    try:
        if not stat.S_ISDIR(local_stat(root, Path(".")).st_mode):
            raise OSError("not a directory")
    except OSError:
        parser.error("repository root is unavailable or linked")
    print(json.dumps(audit(root), indent=None if args.json else 2))


if __name__ == "__main__":
    main()
