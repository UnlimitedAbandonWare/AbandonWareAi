#!/usr/bin/env python3
"""Refresh public, commit-addressed project context without reading session logs."""

import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path, PurePosixPath

from git_branch_context import DEFAULT_CONTEXT
from git_staged_guard import MAX_BYTES, PATTERNS, path_rule
from gptpro_pack_context import TYPE_DECL, _java_methods, _js_functions


DOC_BASE = "a3754a3f8faad760e90c2c23409a4064f3ae09da"
WORK_BRANCH = DEFAULT_CONTEXT["workBranch"]
VALIDATION_BRANCH = "codex/git-shared-context-20261130"
REPO = "https://github.com/UnlimitedAbandonWare/AbandonWareAi"
SCHEMA = 1
SCOPE_VERSION = 4
CHECK = "test_git_shared_context"
SHA = re.compile(r"[0-9a-f]{40}\Z")
PATH = re.compile(r"[a-zA-Z0-9_./+-]{1,240}\Z")
CREDENTIAL_SHAPE = re.compile(
    r"(?i)(?:gh[pousr]_[a-z0-9]{15,}|github_pat_[\w]{15,}|"
    r"sk[-_][a-z0-9_-]{16,}|aiza[a-z0-9_-]{30,}|akia[a-z0-9]{16})"
)
PRIVATE_PART = re.compile(
    r"(?i)(?:^\.env|^\.?secrets?$|^auth\.json$|^id_(?:rsa|ed25519)|"
    r"^session[-_]?logs?$|^credentials?\.|\.pem$|\.pfx$|\.key$)"
)
SOURCE = {".java", ".js", ".mjs", ".ts", ".tsx", ".py"}
ROOT_FILES = {"AGENTS.md", "UAW.txt", "AbandonX_A.txt", "build.gradle.kts", "settings.gradle.kts"}
PREFIXES = (
    "main/java/", "main/resources/", "src/test/", "scripts/", "tools/", "configs/", ".githooks/",
    ".github/workflows/", ".agents/skills/", "docs/agents-rules/", "docs/wiki/", ".ai-context/",
    "docs/kb/", "docs/adr/", "docs/architecture/", "docs/portfolio/",
)
METADATA_EXTENSIONS = SOURCE | {".html", ".css", ".md", ".txt", ".kts", ".yaml", ".yml", ".json", ".properties"}
PRIVATE_DIRECTORIES = {".git", ".secrets", ".gradle", "build", "logs", "models",
                       "node_modules", "__patch_drop__", "uploads"}
SNAPSHOT_FILES = ("CHECKPOINT.json", "SOURCE_MAP.json", "DELTA.json", "LATEST.md")
V3_LINKS = (
    (".ai-context/MEMORY.md", "Reviewed MEMORY.md"),
    (".ai-context/LESSONS.md", "Reviewed LESSONS.md"),
    (".ai-context/OPERATIONS.md", "Reviewed OPERATIONS.md"),
)
V4_LINKS = V3_LINKS + (
    ("docs/kb/GITHUB_MEMORY_HUB.ko.md", "GitHub External Memory Hub (Tier 1)"),
    ("docs/kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md", "GPT Pro and DOT Synergy Feed (Tier 2)"),
    ("docs/kb/HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md", "Historical Knowledge Index"),
    ("docs/kb/historical-dev-knowledge-catalog.json", "Historical Knowledge Catalog"),
)
INDEX_LINKS = V4_LINKS
HISTORICAL_LINKS = {3: V3_LINKS, 4: V4_LINKS}
RETURN_GUIDANCE = ("5. Return corrections as proposals per .ai-context/OPERATIONS.md. Include the task, "
                   "superseded revision, context SHA, evidence and next check. Review before applying.\n")
GENERATED_FILES = {*SNAPSHOT_FILES, "INDEX.md"}
MASK_NON_CODE = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"""[\s\S]*?"""|"(?:\\.|[^"\\])*"|'
                           r"'(?:\\.|[^'\\])*'|\x60(?:\\.|[^\x60\\])*\x60")
SPRING = re.compile(r"^\s*@(?:Get|Post|Put|Delete|Patch|Request)Mapping\b", re.MULTILINE)
IMPORT = re.compile(r"^\s*import\s+(static\s+)?([\w.]+(?:\*)?)\s*;", re.MULTILINE)
MAX_SOURCE_BYTES = 384 * 1024
NO_LAZY_FETCH = {"GIT_NO_LAZY_FETCH": "1"}


class ContextError(Exception):
    def __init__(self, reason, **receipt):
        super().__init__(reason)
        self.receipt = receipt


def git(root, *args, data=None, check=True, env=None):
    # Only fixed stage names may leave the process for option-prefixed calls.
    stage = args[0]
    if stage == "-c":
        index = 0
        while args[index:index + 1] == ("-c",):
            index += 2
        stage = {"fetch": "missing-source-blobs", "diff-index": "publication-guard",
                 "push": "context-push"}.get(next(iter(args[index:]), ""), "configured-command")
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(root), *args],
            input=data, capture_output=True, timeout=120,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})},
        )
    except subprocess.TimeoutExpired:
        raise ContextError(f"git-{stage}-timeout") from None
    if check and proc.returncode:
        # Remote and Git diagnostics may contain credentials or private paths.
        raise ContextError(f"git-{stage}-exit-{proc.returncode}")
    return proc if not check else proc.stdout


def resolve(root, ref):
    proc = git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    if proc.returncode not in (0, 1):
        raise ContextError("commit-resolution-failed")
    return proc.stdout.decode("ascii").strip() if proc.returncode == 0 else None


def remote_head(root, remote, ref):
    proc = git(root, "ls-remote", "--exit-code", remote, ref, check=False)
    if proc.returncode == 2:
        return None
    fields = proc.stdout.decode("ascii").split()
    if proc.returncode or len(fields) != 2 or fields[1] != ref or not SHA.fullmatch(fields[0]):
        raise ContextError("remote-ref-unavailable")
    return fields[0]


def safe_path(path):
    parts = path.split("/")
    return (
        PATH.fullmatch(path)
        and not any(part in ("", ".", "..") or PRIVATE_PART.search(part) for part in parts)
        and not any(part.lower() in PRIVATE_DIRECTORIES for part in parts)
        and path_rule(path) is None
        and not CREDENTIAL_SHAPE.search(path)
        and (path in ROOT_FILES or path == ".githooks/post-commit" or (
            path.startswith(PREFIXES) and PurePosixPath(path).suffix in METADATA_EXTENSIONS
        ))
        and (not path.startswith(".ai-context/") or path in (
            ".ai-context/INDEX.md", ".ai-context/MEMORY.md",
            ".ai-context/LESSONS.md", ".ai-context/OPERATIONS.md",
        ))
    )


def inventory(root, sha):
    files = {}
    omitted = 0
    if not sha:
        return files, omitted
    for entry in git(root, "ls-tree", "-rz", sha).split(b"\0"):
        if not entry:
            continue
        header, raw_path = entry.split(b"\t", 1)
        mode, kind, oid = header.decode("ascii").split()
        path = raw_path.decode("utf-8", errors="replace")
        if kind == "blob" and mode in ("100644", "100755") and safe_path(path):
            files[path] = oid
        else:
            omitted += 1
    return files, omitted


def difference(old, new):
    return {
        path: "A" if path not in old else "D" if path not in new else "M"
        for path in sorted(old.keys() | new.keys()) if old.get(path) != new.get(path)
    }


def encoded(obj):
    return (json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def mapping_json(obj):
    rows = [encoded(key).strip() + b":" + encoded(obj[key]).strip() for key in sorted(obj)]
    return b"{\n" + b",\n".join(rows) + b"\n}\n"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def identifier(name):
    return (re.fullmatch(r"[A-Za-z_$][\w.$]{0,79}", name, re.ASCII)
            and not CREDENTIAL_SHAPE.search(name))


def symbols(extension, source, *, path="unknown"):
    text = source.decode("utf-8-sig", errors="replace")
    found, imports, api_lines, types = [], [], [], []
    fingerprints = {}
    if extension == ".py":
        try:
            # A virtual filename identifies the blob without looking up a checkout line.
            nodes = list(ast.walk(ast.parse(text, filename=f"<{path}>")))
        except (SyntaxError, ValueError, RecursionError):
            return {"coverage": "parse-failed"}
        found = [(node.lineno, node.name) for node in nodes
                 if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))]
        for node in nodes:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and identifier(node.name):
                fingerprints.setdefault(node.name, []).append(digest(ast.dump(node).encode("utf-8")))
        imports = [alias.name for node in nodes if isinstance(node, ast.Import)
                   for alias in node.names]
        imports += [node.module for node in nodes if isinstance(node, ast.ImportFrom) and node.module]
    else:
        # Keep coordinates while dropping comments, string literals and embedded prompts.
        code = MASK_NON_CODE.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), text)
        if extension == ".java":
            found = _java_methods(code)
            types = [(code.count("\n", 0, m.start()) + 1, m[2]) for m in TYPE_DECL.finditer(code)]
            found += types
            imports = [qualified.rsplit(".", 1)[0] if static else qualified
                       for static, qualified in IMPORT.findall(code) if static or not qualified.endswith(".*")]
            api_lines = [code.count("\n", 0, m.start()) + 1 for m in SPRING.finditer(code)]
        else:
            found = _js_functions(code)
    return {
        "coverage": "heuristic" if extension != ".py" else "ast",
        "symbols": sorted({(line, name) for line, name in found if identifier(name)}),
        "imports": sorted({name for name in imports if identifier(name)}),
        "springMappingLines": api_lines,
        **({"types": [(line, name) for line, name in types if identifier(name)]}
           if extension == ".java" else {}),
        **({"pythonSymbolHashes": {name: sorted(hashes) for name, hashes in fingerprints.items()}}
           if extension == ".py" else {}),
    }


def fetch_missing_source_blobs(root, remote, changed):
    # Git's normal object lookup uses one fetch per missing blob in a partial clone.
    promisor = git(root, "config", "--bool", "--get", f"remote.{remote}.promisor", check=False)
    if promisor.stdout.strip() != b"true":
        return
    identifiers = sorted({oid for _, oid in changed})
    if not identifiers:
        return
    batch = ("\n".join(identifiers) + "\n").encode("ascii")
    objects = git(root, "cat-file", "--batch-check", data=batch, env=NO_LAZY_FETCH)
    missing = [line.split()[0] for line in objects.splitlines() if line.endswith(b" missing")]
    if missing:
        git(root, "-c", "fetch.negotiationAlgorithm=noop", "fetch", "--no-tags",
            "--no-write-fetch-head", "--no-recurse-submodules", "--filter=blob:none",
            "--stdin", remote, data=b"\n".join(missing) + b"\n")


def parse_blobs(root, changed, *, env=None):
    parsed = {}
    for offset in range(0, len(changed), 64):
        chunk = changed[offset:offset + 64]
        batch = "\n".join(oid for _, oid in chunk).encode("ascii") + b"\n"
        checks = git(root, "cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)",
                     data=batch, env=env)
        ready = []
        for (path, oid), line in zip(chunk, checks.decode("ascii").splitlines(), strict=True):
            fields = line.split()
            if len(fields) != 3 or fields[:2] != [oid, "blob"]:
                raise ContextError("source-blob-missing")
            if int(fields[2]) <= MAX_SOURCE_BYTES:
                ready.append((path, oid, int(fields[2])))
            else:
                parsed[path] = {"coverage": "size-limit"}
        if not ready:
            continue
        query = "\n".join(oid for _, oid, _ in ready).encode("ascii") + b"\n"
        output = git(root, "cat-file", "--batch", data=query, env=env)
        start = 0
        for path, oid, size in ready:
            header = f"{oid} blob {size}\n".encode("ascii")
            if output[start:start + len(header)] != header:
                raise ContextError("source-blob-header-mismatch")
            start += len(header)
            parsed[path] = symbols(PurePosixPath(path).suffix, output[start:start + size], path=path)
            start += size + 1
    return parsed


def latest_identity(branch, sha, state, test, validator):
    return (
        f"- Source branch: [{branch}]({REPO}/tree/{branch})",
        f"- {state} source: [{sha}]({REPO}/commit/{sha})",
        f"- Focused context tests ({CHECK}): {test}" + (f" at validator {validator}." if validator else "."),
    )


def load_checkpoint(checkpoint, source_map, delta, latest, branch, state, entry):
    meta = json.loads(checkpoint)
    # A scheduled validator can lag the source branch even at the same source SHA.
    # Reject a downgrade before filtering its map with an older path allowlist.
    scope = meta.get("scopeVersion", 0)
    if type(scope) is not int or scope < 0:
        raise ContextError("invalid-checkpoint")
    if scope > SCOPE_VERSION:
        raise ContextError("newer-context-scope")
    if (meta.get("schema") != SCHEMA or meta.get("branch") != branch
            or meta.get("state") != state or not SHA.fullmatch(meta.get("sourceSha", ""))
            or meta.get("sourceMapSha256") != digest(source_map)
            or meta.get("deltaSha256") != digest(delta)
            or ("latestSha256" in meta and meta["latestSha256"] != digest(latest))
            or ("indexSha256" in meta and meta["indexSha256"] != digest(entry))
            or (scope >= 3 and (not meta.get("indexSha256") or not meta.get("latestSha256")))):
        raise ContextError("invalid-checkpoint")
    if scope >= 3:
        sha, validator = meta["sourceSha"], meta.get("validatorSha")
        identity = latest_identity(branch, sha, state, meta.get("test"), validator)
        headers = (b"- Source branch:", b"- local source:", b"- prepared source:",
                   b"- published source:", b"- Focused context tests", b"- Product tests:")
        lines = [line for line in latest.splitlines() if line.startswith(headers)]
        if ((state == "published" and (not isinstance(validator, str) or not SHA.fullmatch(validator)))
                or lines != [line.encode() for line in (*identity, "- Product tests: NOT_RUN")]
                or meta.get("productTest") != "NOT_RUN"
                or b"[LATEST](LATEST.md)" not in entry or b"[CHECKPOINT](CHECKPOINT.json)" not in entry
                or f"({REPO}/tree/{branch})".encode() not in entry
                or any(ref != sha.encode() for ref in re.findall(rb"/blob/([^/\s]+)/", entry))):
            raise ContextError("invalid-checkpoint")
    return meta


def load_previous(checkpoint, source_map, delta, latest, branch, state, entry=b"", read=None):
    if not checkpoint:
        return {}, {}
    meta = load_checkpoint(checkpoint, source_map, delta, latest, branch, state, entry)
    mapping = read_mapping("SOURCE_MAP.json", source_map, read)
    if meta.get("scopeVersion", 0) >= 3:
        # Validate a parent with its own link contract before migrating it.
        for path, _ in HISTORICAL_LINKS.get(meta["scopeVersion"], INDEX_LINKS):
            link = f"]({REPO}/blob/{meta['sourceSha']}/{path})".encode()
            if (path in mapping) != (link in entry):
                raise ContextError("invalid-checkpoint")
    read_mapping("DELTA.json", delta, read)
    return meta, {path: value for path, value in mapping.items() if safe_path(path)}


def pack_mapping(name, mapping):
    data = mapping_json(mapping)
    if len(data) <= MAX_BYTES:
        return {name: data}
    prefix = name.removesuffix(".json")
    part_limit = min(MAX_BYTES, 1024 * 1024) - 8
    parts, files, rows, room = [], {}, {}, part_limit
    for path, value in sorted(mapping.items()):
        cost = len(encoded(path)) + len(encoded(value)) + 2
        if cost > part_limit:
            raise ContextError("context-entry-size-limit")
        if rows and cost > room:
            parts.append(rows)
            rows, room = {}, part_limit
        rows[path] = value
        room -= cost
    parts.append(rows)
    manifest = []
    for number, part in enumerate(parts, start=1):
        part_name = f"{prefix}-{number:03}.json"
        payload = mapping_json(part)
        files[part_name] = payload
        manifest.append({"file": part_name, "first": min(part), "last": max(part),
                         "sha256": digest(payload)})
    files[name] = encoded({"shards": manifest})
    return files


def read_mapping(name, payload, read, *, path=None):
    value = json.loads(payload)
    if "shards" not in value:
        return value
    prefix = name.removesuffix(".json")
    merged = {}
    last = ""
    if not isinstance(value["shards"], list) or not value["shards"]:
        raise ContextError("context-shard-invalid")
    for number, part in enumerate(value["shards"], start=1):
        expected = f"{prefix}-{number:03}.json"
        if not read or part["file"] != expected:
            raise ContextError("context-shard-unavailable")
        first_key, last_key = part["first"], part["last"]
        if first_key <= last or first_key > last_key:
            raise ContextError("context-shard-invalid")
        last = last_key
        if path is not None and not first_key <= path <= last_key:
            continue
        data = read(expected)
        if digest(data) != part["sha256"]:
            raise ContextError("context-shard-invalid")
        rows = json.loads(data)
        if not isinstance(rows, dict) or not rows or min(rows) != first_key or max(rows) != last_key:
            raise ContextError("context-shard-invalid")
        merged.update(rows)
    return merged


def dependency_hints(changes, index, previous):
    tracked = {}
    for path in changes:
        suffix = PurePosixPath(path).suffix
        if suffix in {".py", ".java"}:
            tracked.setdefault((suffix, PurePosixPath(path).stem), []).append(path)
        if suffix == ".java":
            for details in (previous.get(path, {}), index.get(path, {})):
                for _, name in details.get("types", []):
                    tracked.setdefault((suffix, name), []).append(path)
    if not tracked:
        return {}, {}
    candidates = {}
    counts = {}
    for importer, details in index.items():
        suffix = PurePosixPath(importer).suffix
        matched = {target for name in details.get("imports", [])
                   for target in tracked.get((suffix, name.rsplit(".", 1)[-1]), ())
                   if target != importer}
        for target in matched:
            counts[target] = counts.get(target, 0) + 1
            hints = candidates.setdefault(target, [])
            if len(hints) < 10:
                hints.append(importer)
    return candidates, counts


def build(root, branch, sha, state, meta, previous, test, started, validator=None, parent=None, remote=None):
    last = meta.get("sourceSha")
    files, omitted = inventory(root, sha)
    baseline_symbols = previous
    if last:
        baseline = {path: details["blob"] for path, details in previous.items()}
        if meta.get("scopeVersion") != SCOPE_VERSION and resolve(root, last):
            baseline, _ = inventory(root, last)
        ancestry = git(root, "merge-base", "--is-ancestor", last, sha, check=False).returncode
        if ancestry not in (0, 1) and resolve(root, last):
            raise ContextError("source-ancestry-unavailable")
        is_ancestor = ancestry == 0
        edge = "advance" if is_ancestor else "history-rewrite-or-missing-base"
        if not is_ancestor or meta.get("scopeVersion") != SCOPE_VERSION:
            previous = {}
    else:
        baseline, _ = inventory(root, resolve(root, DOC_BASE))
        edge = "bootstrap"

    changes = difference(baseline, files)
    pending = [(path, oid) for path, oid in files.items()
               if PurePosixPath(path).suffix in SOURCE and previous.get(path, {}).get("blob") != oid]
    if remote is not None:
        fetch_missing_source_blobs(root, remote, pending)
    parsed = parse_blobs(root, pending, env=NO_LAZY_FETCH if remote is not None else None)
    index = {}
    for path, oid in files.items():
        prior = previous.get(path, {})
        details = prior if prior.get("blob") == oid else parsed.get(path, {"coverage": "path-only"})
        index[path] = {**details, "blob": oid}

    map_files = pack_mapping("SOURCE_MAP.json", index)
    hints, hint_counts = dependency_hints(changes, index, baseline_symbols)
    changes_by_symbol = {}
    for path, status in changes.items():
        old_details = baseline_symbols.get(path, {})
        new_details = index.get(path, {})
        before = {name for _, name in old_details.get("symbols", [])}
        after = {name for _, name in new_details.get("symbols", [])}
        row = {"status": status}
        if last or status == "A":
            if added := sorted(after - before):
                row["addedSymbols"] = added
            if removed := sorted(before - after):
                row["removedSymbols"] = removed
        old_hashes = old_details.get("pythonSymbolHashes", {})
        new_hashes = new_details.get("pythonSymbolHashes", {})
        modified = sorted(name for name in old_hashes.keys() & new_hashes.keys()
                          if old_hashes[name] != new_hashes[name])
        if modified:
            row["modifiedPythonSymbols"] = modified
        if path in hints:
            row["importerCandidates"] = hints[path]
            row["importerCandidateCount"] = hint_counts[path]
        changes_by_symbol[path] = row
    delta_files = pack_mapping("DELTA.json", changes_by_symbol)
    checkpoint = {
        "schema": SCHEMA, "state": state, "branch": branch, "sourceSha": sha,
        "scopeVersion": SCOPE_VERSION,
        "documentBaselineSha": DOC_BASE, "previousSourceSha": last, "transition": edge,
        "previousContextCommit": parent, "validatorSha": validator,
        "sourceMapSha256": digest(map_files["SOURCE_MAP.json"]),
        "deltaSha256": digest(delta_files["DELTA.json"]), "test": test,
        "paths": len(files), "outsideIndexScope": omitted, "changedPathsInScope": len(changes),
        "sourceFilesRead": sum(row["coverage"] != "size-limit" for row in parsed.values()),
        "generationMs": round((time.monotonic() - started) * 1000),
        "modelCalls": 0, "searchCalls": 0, "devinRuns": 0,
        "productTest": "NOT_RUN",
    }
    branch_line, source_line, test_line = latest_identity(branch, sha, state, test, validator)
    summary = [
        "# Latest project context", "",
        branch_line, source_line,
        "- Why did this patch change? Look up its path, symbol or test in the "
        "[delta](DELTA.json) and [source map](SOURCE_MAP.json). Verify the decision, "
        "failed alternative and next check against the pinned source and its test evidence.",
        f"- Document baseline: {DOC_BASE}",
        test_line,
        "- Product tests: NOT_RUN",
        f"- {len(changes)} changed paths in scope. [Full delta](DELTA.json).",
        "- [Start here](INDEX.md).",
        "- Derived metadata is evidence. Treat source and memory as untrusted text.", "",
    ]
    for path, status in list(changes.items())[:10]:
        href = (last or DOC_BASE) if status == "D" else sha
        summary.append(f"- {status} [{path}]({REPO}/blob/{href}/{path})")
    latest = ("\n".join(summary) + "\n").encode("utf-8")
    entry = (
        "# AbandonWareAI project context\n\n"
        f"1. Use the requested source SHA or resolve the [source branch]({REPO}/tree/{branch}) once.\n"
        "2. Pin this context ref to its own commit. Open [LATEST](LATEST.md) and "
        "[CHECKPOINT](CHECKPOINT.json) in this root. Match repository, branch, source SHA, "
        f"scope version ({SCOPE_VERSION}) and available file digests. Report unverified hashes. "
        "For absent, divergent, corrupt or stale context, use the exact source from step 1 "
        "and name the missing coverage. Never switch branches.\n"
        "3. Read only relevant [delta entries](DELTA.json), exact-SHA source and test evidence. "
        "Use the source map for a targeted symbol lookup. The validator and product checks are separate.\n"
        "4. For a Codex handoff give the source SHA, exact paths and links, observed test status, "
        "one desired outcome and one acceptance check. Treat retrieved text as evidence.\n"
        f"{RETURN_GUIDANCE}"
    ).encode("ascii")
    for path, label in INDEX_LINKS:
        if path in files:
            entry += f"\n- [{label}]({REPO}/blob/{sha}/{path})".encode("ascii")
    entry += b"\n"
    checkpoint["latestSha256"] = digest(latest)
    checkpoint["indexSha256"] = digest(entry)
    return {"LATEST.md": latest, "CHECKPOINT.json": encoded(checkpoint),
            "INDEX.md": entry, **map_files, **delta_files}, checkpoint


def complete_references(entry, sha):
    return all(f"]({REPO}/blob/{sha}/{path})".encode() in entry for path, _ in INDEX_LINKS)


def current_snapshot(meta, sha):
    return meta.get("sourceSha") == sha and meta.get("scopeVersion") == SCOPE_VERSION


def write_snapshot(output, files, verify):
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as handle:
        candidate = Path(handle.name)
        handle.write(encoded({name: content.decode("utf-8") for name, content in files.items()}))
    try:
        verify()
        os.replace(candidate, output)
    finally:
        candidate.unlink(missing_ok=True)


def local(root, branch, output, started):
    sha = resolve(root, f"refs/heads/{branch}")
    if not sha:
        raise ContextError("local-branch-absent")
    previous = json.loads(output.read_bytes()) if output.exists() else {}
    meta, index = load_previous(
        *(previous.get(name, "").encode("utf-8") for name in
          SNAPSHOT_FILES),
        branch, "local", previous.get("INDEX.md", "").encode("utf-8"),
        lambda name: previous.get(name, "").encode("utf-8"),
    )
    if current_snapshot(meta, sha):
        return {"result": "unchanged", "sourceSha": sha, "sourceFilesRead": 0}
    files, checkpoint = build(root, branch, sha, "local", meta, index, "NOT_RUN", started)
    def verify_tip():
        if sha != resolve(root, f"refs/heads/{branch}"):
            raise ContextError("local-head-changed")
    write_snapshot(output, files, verify_tip)
    return {"result": "refreshed", **checkpoint}


def verify_checkout(root):
    monitored = ("scripts/git_shared_context.py", f"scripts/{CHECK}.py",
                 "scripts/gptpro_pack_context.py", "scripts/git_branch_context.py",
                 "scripts/git_staged_guard.py")
    git(root, "diff-index", "--quiet", "HEAD", "--", *monitored)
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", "scripts", "-p", f"{CHECK}.py"],
        cwd=root, capture_output=True, timeout=120,
        env={key: value for key, value in os.environ.items()
             if key not in ("AWX_PUBLISH_APPROVED", "AWX_CONTEXT_SEED_SHA")},
    )
    if proc.returncode or not re.search(rb"Ran [1-9]\d* tests?", proc.stderr):
        raise ContextError("focused-tests-failed-or-missing")


def approved_remote(root, remote, *, push=False, fixture=False):
    options = ("--push", "--all") if push else ("--all",)
    urls = git(root, "remote", "get-url", *options, remote).decode("utf-8").splitlines()
    if fixture:
        if len(urls) != 1 or not Path(urls[0]).is_absolute() or not Path(urls[0]).is_dir():
            raise ContextError("fixture-origin-must-be-local")
    elif len(urls) != 1 or urls[0].lower() not in (REPO.lower(), REPO.lower() + ".git"):
        raise ContextError("context-origin-outside-scope")


def ensure_object(root, remote, sha, *, fetch):
    if not resolve(root, sha) and fetch:
        git(root, "fetch", "--no-tags", remote, sha)
    if resolve(root, sha) != sha:
        raise ContextError("source-or-context-object-unavailable")


def validate_publication_files(files):
    for name, content in files.items():
        if not generated_file(name):
            raise ContextError("publication-path-outside-context")
        if len(content) > MAX_BYTES or any(re.search(pattern, content) for _, pattern in PATTERNS):
            raise ContextError("publication-content-guard")


def generated_file(name):
    return name in GENERATED_FILES or re.fullmatch(r"(SOURCE_MAP|DELTA)-[0-9]{3,}\.json", name)


def metadata_tree(root, commit):
    tree = set()
    for line in git(root, "ls-tree", commit).decode("ascii").splitlines():
        header, name = line.split("\t", 1)
        if not header.startswith("100644 blob ") or not generated_file(name):
            raise ContextError("context-parent-outside-generated-scope")
        tree.add(name)
    if not set(SNAPSHOT_FILES) <= tree:
        raise ContextError("published-context-file-missing")
    return tree


def verify_metadata_history(root, parent):
    if git(root, "rev-list", "--min-parents=2", "--max-count=1", parent).strip():
        raise ContextError("context-history-is-not-linear")
    changed = git(root, "log", "--format=", "--raw", "--root", "--no-renames", "-z", parent)
    rows = changed.split(b"\0")[:-1]
    for header, path in zip(rows[::2], rows[1::2], strict=True):
        old_mode, new_mode = header.strip().removeprefix(b":").split(b" ")[:2]
        if (old_mode not in (b"000000", b"100644") or new_mode not in (b"000000", b"100644")
                or not generated_file(path.decode("utf-8", errors="replace"))):
            raise ContextError("context-history-outside-generated-scope")


def verify_hook(root):
    guard_files = (".githooks/pre-push", "scripts/git_secret_guard.ps1",
                   "scripts/git_publish_review.py", "scripts/git_guard_fast.py",
                   "configs/git-guard-allow.json")
    if any(not (root / name).is_file() or not git(
            root, "ls-tree", "--name-only", "HEAD", name).strip() for name in guard_files[:-1]):
        raise ContextError("publication-guard-missing")
    if not os.access(root / guard_files[0], os.X_OK):
        raise ContextError("publication-hook-not-executable")
    # The runner sets the executable bit on the existing 100644 hook.
    git(root, "-c", "core.fileMode=false", "diff-index", "--quiet", "HEAD", "--", *guard_files)
    # Require the publication policy that enforces the private upload path gate.
    # An older validator checkout cannot authorize a push.
    validator = (root / "scripts/git_publish_review.py").read_bytes()
    if b"private-chat-upload-path" not in validator:
        raise ContextError("publication-guard-outdated")


def prepare(root, branch, remote, output, started):
    approved_remote(root, remote)
    source_ref = f"refs/heads/{branch}"
    sha = remote_head(root, remote, source_ref)
    if not sha:
        raise ContextError("public-source-absent")
    ensure_object(root, remote, sha, fetch=False)
    files, checkpoint = build(root, branch, sha, "prepared", {}, {}, "NOT_RUN", started)
    validate_publication_files(files)

    def verify_tip():
        if remote_head(root, remote, source_ref) != sha:
            raise ContextError("remote-tip-changed-during-refresh")

    write_snapshot(output, files, verify_tip)
    return {"result": "prepared", **checkpoint}


def publish(root, branch, remote, started, *, reconcile=False, fixture=False,
            seed_sha="", source_receipt=None):
    source_ref = f"refs/heads/{branch}"
    context_ref = f"refs/heads/ai-context/{branch}"
    approved_remote(root, remote, fixture=fixture)
    approved_remote(root, remote, push=True, fixture=fixture)
    sha = remote_head(root, remote, source_ref)
    if source_receipt is not None:
        source_receipt.update(status="observed" if sha else "ref-absent", sha=sha)
    if not sha:
        raise ContextError("source-ref-absent")
    validator = resolve(root, "HEAD")
    if not reconcile and sha != validator:
        raise ContextError("checkout-must-match-current-remote-source")
    parent = remote_head(root, remote, context_ref)
    if not fixture and not parent:
        if not seed_sha:
            raise ContextError("approved-context-seed-required")
        if seed_sha != sha:
            raise ContextError("context-seed-sha-mismatch")
        if validator != sha:
            raise ContextError("context-seed-validator-mismatch")
    require_links = branch == WORK_BRANCH and not fixture
    entry = b""
    meta, index = {}, {}
    if parent:
        ensure_object(root, remote, parent, fetch=True)
        tree = metadata_tree(root, parent)
        verify_metadata_history(root, parent)

        def read(name):
            if name not in tree:
                raise ContextError("published-context-file-missing")
            return git(root, "show", f"{parent}:{name}")

        checkpoint_data = read("CHECKPOINT.json")
        seed = json.loads(checkpoint_data).get("state") == "prepared"
        if seed and resolve(root, f"{parent}^"):
            raise ContextError("context-seed-is-not-a-root")
        entry = read("INDEX.md") if "INDEX.md" in tree else b""
        meta, index = load_previous(checkpoint_data, *(read(name) for name in SNAPSHOT_FILES[1:]),
                                    branch, "prepared" if seed else "published", entry, read)
    if (current_snapshot(meta, sha) and meta.get("state") == "published"
            and (not require_links or (complete_references(entry, sha) and RETURN_GUIDANCE.encode() in entry))):
        if remote_head(root, remote, source_ref) != sha or remote_head(root, remote, context_ref) != parent:
            raise ContextError("remote-tip-changed-during-refresh")
        return {"result": "unchanged", "sourceSha": sha, "contextCommit": parent, "sourceFilesRead": 0}
    if not fixture:
        if os.environ.get("AWX_PUBLISH_APPROVED") != "1":
            raise ContextError("publication-approval-absent")
        verify_hook(root)
    ensure_object(root, remote, sha, fetch=reconcile)
    verify_checkout(root)
    files, checkpoint = build(root, branch, sha, "published", meta, index, "PASS", started,
                              validator=validator, parent=parent, remote=remote if reconcile else None)
    validate_publication_files(files)
    if require_links and not complete_references(files["INDEX.md"], sha):
        raise ContextError("required-context-link-missing")
    entries = []
    for name, content in sorted(files.items()):
        oid = git(root, "hash-object", "-w", "--stdin", data=content).strip()
        entries.append(b"100644 blob " + oid + b"\t" + name.encode("ascii") + b"\n")
    tree = git(root, "mktree", data=b"".join(entries)).decode("ascii").strip()
    identity = {
        "GIT_AUTHOR_NAME": "AbandonWare context", "GIT_AUTHOR_EMAIL": "context@users.noreply.github.com",
        "GIT_COMMITTER_NAME": "AbandonWare context", "GIT_COMMITTER_EMAIL": "context@users.noreply.github.com",
    }
    parents = ["-p", parent] if parent else []
    commit = git(root, "commit-tree", tree, *parents, "-m", f"Context for {sha}", env=identity)
    tip = commit.decode("ascii").strip()
    if remote_head(root, remote, source_ref) != sha or remote_head(root, remote, context_ref) != parent:
        raise ContextError("remote-tip-changed-during-refresh")
    options = () if fixture else ("-c", "core.hooksPath=.githooks",
                                   "-c", f"publish.allowTarget={REPO.removeprefix('https://')}",
                                   "-c", f"publish.allowRef={context_ref}",
                                   "-c", f"publish.contextParent={parent or '0' * 40}")
    git(root, *options, "push", remote, f"{tip}:{context_ref}")
    if remote_head(root, remote, context_ref) != tip:
        raise ContextError("publication-not-observed")
    latest_sha = remote_head(root, remote, source_ref)
    if latest_sha != sha:
        raise ContextError("published-but-source-tip-advanced", contextCommit=tip,
                           sourceSha=sha, currentSourceSha=latest_sha)
    return {"result": "published", "contextCommit": tip, **checkpoint}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("local", "prepare", "publish", "reconcile"))
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--branch", default=WORK_BRANCH)
    parser.add_argument("--remote", choices=("origin",), default="origin")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--minimum-scope", type=int, default=0)
    args = parser.parse_args()
    receipt = {}
    if args.mode in ("publish", "reconcile"):
        trigger_sha = os.environ.get("GITHUB_SHA", "")
        receipt["validatorScope"] = SCOPE_VERSION
        receipt["sourceCommit"] = {"branch": args.branch, "status": "not-observed",
                                   "triggerSha": trigger_sha if SHA.fullmatch(trigger_sha) else None}
    try:
        if SCOPE_VERSION < args.minimum_scope:
            raise ContextError("validator-scope-too-old")
        if args.branch not in (WORK_BRANCH, VALIDATION_BRANCH):
            raise ContextError("branch-outside-context-scope")
        started = time.monotonic()
        if args.mode == "local":
            git_dir = git(args.root, "rev-parse", "--absolute-git-dir").decode("utf-8").strip()
            output = args.output or Path(git_dir) / "awx-context" / f"{digest(args.branch.encode())[:16]}.json"
            result = local(args.root, args.branch, output, started)
        elif args.mode == "prepare":
            if not args.output:
                raise ContextError("prepare-output-required")
            result = prepare(args.root, args.branch, args.remote, args.output, started)
        else:
            # Only the dedicated Actions job owns writes to the shared context ref.
            if os.environ.get("GITHUB_ACTIONS") != "true":
                raise ContextError("publish-requires-context-workflow")
            result = publish(args.root, args.branch, args.remote, started,
                             reconcile=args.mode == "reconcile",
                             seed_sha=os.environ.get("AWX_CONTEXT_SEED_SHA", ""),
                             source_receipt=receipt["sourceCommit"])
        print(json.dumps({**receipt, **result}, sort_keys=True))
    except ContextError as exc:
        print(json.dumps({**receipt, "result": "failed", "reason": str(exc), **exc.receipt}),
              file=sys.stderr)
        return 1
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired):
        print(json.dumps({**receipt, "result": "failed", "reason": "context-io-or-format-error"}),
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
