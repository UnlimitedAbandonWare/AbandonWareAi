#!/usr/bin/env python3
"""Offline GPT Pro ZIP verification; reports contain counts and reason codes only."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import re
import stat
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

READINESS = {
    "FM1": ("_START_HERE.md", "_MANIFEST.md", "_README_FOR_GPTPRO.md"),
    "FM2": ("_ARCHITECTURE_AND_FLOW.md",),
    "FM3": ("_ACTIVE_VS_LEGACY.md",),
    "FM4": ("_EVIDENCE_DIGEST.md",),
    "FM5": ("UAW.txt", "docs/PRIMARY_SURFACE.md"),
}
GENERATED = frozenset(n for names in READINESS.values() for n in names
                      if n.startswith("_")) | {
    "_RULES_AND_ROLES.md", "_CURRENT_WORK.md", "_CHANGES.md", "_CODE_MAP.md",
    "_RUNTIME.md", "_TEST_INDEX.md", "_PACK_PRIORITY_PLAN.json",
    "00_START_HERE.md", "manifest.json", "coverage.json",
    "DEBUG_TIMELINE.md", "GPTPRO_EVIDENCE_MANIFEST.md", "PACK_WARNINGS.txt",
}
CODE_EXTS = (".java", ".kt", ".js", ".cjs", ".mjs", ".ts", ".tsx", ".py")
REPO_TEXT_PREFIXES = ("main/", "src/", "frontend/", "configs/", "scripts/",
                      "docs/", ".agents/", "gradle/", "tools/")
REPO_TEXT_EXACT = frozenset({
    "agents.md", "gemini.md", "uaw.txt", "readme.md",
    "_rules_and_roles.md", "_changes.md", "_code_map.md",
})
PRIVATE_ENVELOPE = re.compile(
    r'(?im)<\|(?:im_start|start|start_header_id)\|>\s*(?:user|assistant|system|developer)\b'
    r'|<\s*(?:user|assistant|system|developer|(?:private|user)[_-]?(?:prompt|query|message))\b[^>]*>'
    r'|["\x27]role["\x27]\s*:\s*["\x27](?:user|assistant|system|developer)["\x27]'
    r'|["\x27](?:user_prompt|system_prompt|private_prompt|raw_prompt|'
    r'raw_query|raw_response|chat_history|transcript)["\x27]\s*:'
    r'|^\s*(?:user|assistant|system|developer|private[ _-]prompt)\s*:\s*\S'
    r'|\[/?INST\]|<<SYS>>'
)
SKELETON = re.compile(r"\A// \[skeleton\] 본문 제거됨")
RESERVED = re.compile(r"(?i)^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)")


def _error(report: dict, code: str) -> None:
    if code not in report["errors"]:
        report["errors"].append(code)


def _default_scan():
    """Import the existing stdlib scanner without changing caller streams/path."""
    script_dir = str(Path(__file__).resolve().parent)
    previous = sys.path[:]
    try:
        sys.path.insert(0, script_dir)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            from gptpro_pack import scan_text
        return scan_text
    finally:
        sys.path[:] = previous


def _entry_errors(info: zipfile.ZipInfo, known: set) -> list[str]:
    name = info.orig_filename
    parts = name.rstrip("/").split("/")
    errors = []
    if (not name or name != info.filename or name.startswith(("/", "\\"))
            or "\\" in name or ":" in name or any(p in ("", ".", "..") for p in parts)):
        errors.append("unsafe-member-path")
    if any(p.endswith((".", " ")) or RESERVED.match(p)
           or any(ord(c) < 32 or c in '<>"|?*' for c in p) for p in parts):
        errors.append("windows-incompatible-path")
    key = name.rstrip("/").casefold()
    if key in known:
        errors.append("duplicate-member-path")
    known.add(key)
    if info.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED):
        errors.append("unsupported-compression")
    if info.date_time[0] < 1980:
        errors.append("invalid-dos-date")
    if not name.isascii() and not info.flag_bits & 0x800:
        errors.append("missing-utf8-flag")
    if info.flag_bits & 1:
        errors.append("encrypted-member")
    mode = stat.S_IFMT(info.external_attr >> 16)
    if mode not in (0, stat.S_IFREG, stat.S_IFDIR):
        errors.append("special-file-member")
    if info.is_dir() and info.file_size:
        errors.append("nonempty-directory-member")
    return errors


def _validate_entries(infos: list, report: dict) -> None:
    known = set()
    files = {i.filename.rstrip("/").casefold() for i in infos if not i.is_dir()}
    for info in infos:
        for code in _entry_errors(info, known):
            _error(report, code)
        parts = info.filename.rstrip("/").casefold().split("/")
        if any("/".join(parts[:n]) in files for n in range(1, len(parts))):
            _error(report, "file-directory-conflict")
    report["compatibility"] = "PASS" if not report["errors"] else "FAIL"


def _linked(path: Path) -> bool:
    metadata = path.lstat()
    return stat.S_ISLNK(metadata.st_mode) or bool(
        getattr(metadata, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _target(base: Path, name: str) -> Path:
    target = base.joinpath(*name.rstrip("/").split("/"))
    for part in (target, *target.parents):
        if part.exists() or part.is_symlink():
            if _linked(part):
                raise ValueError("linked-target")
    if not target.resolve().is_relative_to(base.resolve()):
        raise ValueError("outside-target")
    return target


def _extract(archive, infos: list, directory: Path, report: dict) -> None:
    targets = [_target(directory, i.filename) for i in infos]
    if any(p.exists() and not (i.is_dir() and p.is_dir()) for i, p in zip(infos, targets)):
        raise ValueError("occupied-target")
    directory.mkdir(parents=True, exist_ok=True)
    for info in infos:
        output = Path(archive.extract(info, directory))
        if not info.is_dir():
            with output.open("rb") as stream:
                count = sum(len(block) for block in iter(lambda: stream.read(65536), b""))
            if count != info.file_size:
                _error(report, "extracted-size-mismatch")
            report["extractedFiles"] += 1
            report["extractedBytes"] += count
    report["extraction"] = ("FAIL" if "extracted-size-mismatch" in report["errors"] else "PASS")


def _scan_member(name: str, data: bytes, scanner, report: dict) -> str | None:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        report["binaryMembers"] += 1
        return None
    report["scannedMembers"] += 1
    # Layer 1: provider patterns; layer 2: assignments even in Markdown/code;
    # layer 3: private conversation envelopes, independent of the injected scanner.
    low = name.lower()
    hits = set(scanner(low, text))
    hits.update(scanner(low if low.endswith(CODE_EXTS) else "rescan.txt", text))
    skip_env = low in REPO_TEXT_EXACT or low.startswith(REPO_TEXT_PREFIXES)
    env_hits = 0 if skip_env else len(PRIVATE_ENVELOPE.findall(text))
    report["secretHits"] += len(hits) + env_hits
    return text


def _generated(name: str) -> bool:
    return name in GENERATED or name.startswith("_GPTPRO_EVIDENCE/")


def _parity(name: str, data: bytes, text: str | None, root: Path,
            brief: bool, report: dict) -> None:
    if _generated(name):
        report["generatedMembers"] += 1
        return
    if brief and name.endswith(".java") and text and SKELETON.match(text):
        report["skeletonized"] += 1
        return
    try:
        path = _target(root, name)
        # Name-only exclusions must never cause local secret files to be read.
        if (any(p.lower() in (".git", ".secrets") for p in Path(name).parts)
                or re.search(r"(?i)(?:^|/)(?:\.env(?!\.(?:example|sample|template)$)[^/]*|"
                             r"auth\.json|credentials[^/]*|shared\.env|apikey[^/]*|"
                             r"application-secrets\.[^/]+)$", name)
                or Path(name).suffix.lower() in {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"}):
            raise ValueError("protected-target")
        if not path.is_file():
            report["missingFiles"] += 1
            _error(report, "parity-file-missing")
            return
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(65536), b""):
                digest.update(block)
        report["parityChecked"] += 1
        if digest.digest() != hashlib.sha256(data).digest():
            report["parityMismatches"] += 1
            _error(report, "parity-sha256-mismatch")
    except (OSError, ValueError, RuntimeError):
        _error(report, "parity-read-failed")


def _inspect(archive, infos: list, root: Path | None, scanner, report: dict) -> None:
    manifest = archive.read("_MANIFEST.md") if "_MANIFEST.md" in archive.namelist() else b""
    brief = bool(re.search(rb"(?m)^- profile:[ \t]*brief[ \t]*\r?$", manifest))
    for info in infos:
        if info.is_dir():
            continue
        data = archive.read(info)
        text = _scan_member(info.filename, data, scanner, report)
        if root is not None:
            _parity(info.filename, data, text, root, brief, report)
    report["secretScan"] = "PASS" if report["secretHits"] == 0 else "FAIL"
    if report["secretHits"]:
        _error(report, "secret-or-conversation-detected")
    if root is not None:
        report["gitParity"] = "FAIL" if any(
            e.startswith("parity-") for e in report["errors"]) else "PASS"


def _readiness(infos: list, enabled: bool, report: dict) -> None:
    names = {i.filename for i in infos if not i.is_dir()}
    report["readiness"] = {
        gate: ("PASS" if all(n in names for n in required) else "FAIL")
        if enabled else "SKIP" for gate, required in READINESS.items()
    }
    if enabled and "FAIL" in report["readiness"].values():
        _error(report, "readiness-members-missing")


def _report() -> dict:
    return dict(ok=False, status="FAIL", errors=[], integrity="NOT_RUN",
                compatibility="NOT_RUN", extraction="NOT_RUN", secretScan="NOT_RUN",
                gitParity="SKIP", readiness={}, members=0, extractedFiles=0,
                extractedBytes=0, scannedMembers=0, binaryMembers=0, secretHits=0,
                parityChecked=0, parityMismatches=0, missingFiles=0,
                skeletonized=0, generatedMembers=0)


def verify_zip_archive(zip_path: Path, root: Path | None = None, *, scan_fn=None,
                       extract_dir: Path | None = None, check_git_parity: bool = True,
                       check_readiness: bool = True) -> dict:
    """Verify offline; scan_fn follows scan_text(rel, text) -> [(line, id)].

    Parity compares archive bytes to the current worktree (including dirty files),
    never to historical Git blobs. Brief Java skeletons are counted separately.
    Caller extraction directories must have no conflicting files or links.
    """
    report = _report()
    parity_root = Path(root).absolute() if root is not None and check_git_parity else None
    if parity_root is not None:
        report["gitParity"] = "NOT_RUN"
    try:
        with zipfile.ZipFile(zip_path) as archive:
            infos = archive.infolist()
            report["members"] = len(infos)
            _validate_entries(infos, report)
            _readiness(infos, check_readiness, report)
            try:
                bad = archive.testzip()
                report["integrity"] = "PASS" if bad is None else "FAIL"
            except (OSError, ValueError, RuntimeError, NotImplementedError,
                    EOFError, zlib.error, zipfile.BadZipFile):
                report["integrity"] = "FAIL"
            if report["integrity"] != "PASS":
                _error(report, "zip-integrity-failed")
            if report["compatibility"] != "PASS" or report["integrity"] != "PASS":
                return report
            scanner = scan_fn if scan_fn is not None else _default_scan()
            try:
                if extract_dir is None:
                    with tempfile.TemporaryDirectory(prefix="gptpro-verify-") as temp:
                        _extract(archive, infos, Path(temp), report)
                else:
                    _extract(archive, infos, Path(extract_dir).absolute(), report)
            except (OSError, ValueError, RuntimeError, zipfile.BadZipFile):
                report["extraction"] = "FAIL"
                _error(report, "extraction-failed")
            _inspect(archive, infos, parity_root, scanner, report)
    except (OSError, ValueError, RuntimeError, NotImplementedError, zipfile.BadZipFile,
            ImportError, TypeError, EOFError, zlib.error):
        _error(report, "archive-verification-failed")
    report["ok"] = not report["errors"]
    report["status"] = "PASS" if report["ok"] else "FAIL"
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip_path", type=Path)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = verify_zip_archive(args.zip_path, args.root)
    if args.json:
        print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    else:
        print(f'{report["status"]}: members={report["members"]} '
              f'secretHits={report["secretHits"]} skeletonized={report["skeletonized"]}')
        if report["errors"]:
            print("Reasons: " + ", ".join(report["errors"]))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
