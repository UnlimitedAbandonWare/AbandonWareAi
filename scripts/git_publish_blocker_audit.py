"""Resolve publication findings to redacted, commit-bound audit records."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys

from git_auto_commit_policy import write_json
import git_publish_review as review
from git_staged_guard import MAX_BYTES, PATTERNS, path_rule

REAL = "REAL_SECRET_EXPOSURE"
PRIVATE = "INTERNAL_PRIVATE_PATH"
BINARY = "TRACKED_BINARY_OR_CACHE"
SYNTHETIC = "SYNTHETIC_TEST_FALSE_POSITIVE"
FIXTURE_MARKER = re.compile(
    rb"(?:^|[-_])(?:dummy|fake|fixture|mock|synthetic|example|test|placeholder|sample|invalid)(?:[-_]|$)",
    re.I,
)
FIXTURE_PHRASE = re.compile(rb"[a-z]{2,}([-_][a-z]{2,}){2,}(?:[-_0-9]*)", re.I)
METHOD = re.compile(rb"[A-Za-z_][A-Za-z0-9_.]*")
ORDERED_DIGITS = b"0123456789" * 3
ORDERED_LETTERS = b"abcdefghijklmnopqrstuvwxyz" * 2
REMEDIATION = {
    REAL: "Treat this credential-shaped match as exposed. Verify provenance offline, and rotate or revoke confirmed credentials before publication.",
    PRIVATE: "Exclude internal chat uploads and other restricted paths from the publication tree and outgoing history.",
    BINARY: "Exclude generated or opaque assets from the approved change. Resolve inherited findings with an independently approved clean base.",
    SYNTHETIC: "Supply independently reviewed clean source or fixtures that preserve the tests and pass the unchanged publication guard.",
}


def tree_versions(root, commit):
    raw = review.git(root, "ls-tree", "-r", "-z", "--full-tree", commit)
    for row in raw.split(b"\0"):
        if not row:
            continue
        header, path = row.split(b"\t", 1)
        _, kind, oid = header.split()
        name = path.decode("utf-8", "surrogateescape")
        if kind == b"blob" or review.is_private_chat_path(name):
            yield commit, name, oid.decode("ascii")


def history_versions(root, base, candidate):
    raw = review.git(root, "rev-list", f"--max-count={review.HISTORY_COMMIT_LIMIT + 1}",
                     f"{base}..{candidate}")
    commits = raw.decode("ascii").splitlines()
    if len(commits) > review.HISTORY_COMMIT_LIMIT:
        raise ValueError("history-limit")
    for commit in commits:
        raw = review.git(root, "diff-tree", "-r", "--root", "--no-commit-id",
                         "--diff-merges=first-parent", "--no-renames", "--ignore-submodules=none",
                         "--diff-filter=AMT", "-z", commit)
        fields = iter(raw.rstrip(b"\0").split(b"\0"))
        for header, path in zip(fields, fields):
            yield commit, path.decode("utf-8", "surrogateescape"), header.split()[3].decode("ascii")


def nonliteral_call(path, rule, hit, after):
    if not path.endswith(".java") or rule != "sensitive-assignment":
        return False
    value = re.split(rb"[:=][ \t]*", hit, maxsplit=1)[-1]
    return bool(METHOD.fullmatch(value) and after.lstrip(b" \t").startswith(b"("))


def test_fixture(path, rule, match):
    name = path.lower()
    leaf = name.rsplit("/", 1)[-1]
    test_path = (name.startswith(("src/test/", "scripts/fixtures/"))
                 or (name.startswith("scripts/") and
                     (leaf.startswith("test_") or leaf.endswith("_tests.ps1"))))
    if not test_path:
        return False
    value = re.split(rb"[:=][ \t]*", match.group(), maxsplit=1)[-1].strip(b"'\x22")
    if rule == "sensitive-assignment":
        return bool(FIXTURE_MARKER.search(value) or FIXTURE_PHRASE.fullmatch(value))
    if rule in ("github-token", "provider-key", "slack-token"):
        # A test directory alone cannot establish provenance for a token-shaped literal.
        groups = re.findall(rb"[a-z]{8,}|[0-9]{8,}", value.lower())
        synthetic_mock = b"synthetic" in value.lower() and b"mock" in value.lower()
        return bool(FIXTURE_MARKER.search(value) or
                    any(group in ORDERED_DIGITS or group in ORDERED_LETTERS for group in groups)
                    or synthetic_mock)
    return False


def classify(reader, path, oid, rule_id):
    if review.is_private_chat_path(path):
        return PRIVATE, []
    if path_rule(path):
        return (BINARY if rule_id in {"private-or-generated-path", "generated-extension"}
                else PRIVATE), []
    rules = set(rule_id.split(","))
    if rules <= {"blob-size-limit", "binary-scan-unavailable"}:
        return BINARY, []
    _, blob = reader.read(oid, max_keep=MAX_BYTES)
    lines, synthetic = set(), True
    for rule, pattern in PATTERNS:
        if rule not in rules:
            continue
        for match in re.finditer(pattern, blob):
            lines.add(blob.count(b"\n", 0, match.start()) + 1)
            after = blob[match.end():match.end() + 32]
            if not (nonliteral_call(path, rule, match.group(), after)
                    or test_fixture(path, rule, match)):
                synthetic = False
    if not lines:
        raise ValueError("unmapped-rule")
    if not synthetic:
        return REAL, sorted(lines)
    if "binary-scan-unavailable" in rules:
        return BINARY, sorted(lines)
    return SYNTHETIC, sorted(lines)


def map_findings(root, findings, versions, allow_entries):
    expected = Counter((row["pathHash"], row["rule"]) for row in findings)
    paths = {path_hash for path_hash, _ in expected}
    seen, replayed, rows = set(), Counter(), []
    with review.CatFileBatch(root) as reader:
        for commit, path, oid in versions:
            path_hash = hashlib.sha256(path.encode()).hexdigest()
            if path_hash not in paths:
                continue
            matches = []
            review.scan_blob(reader, oid, path, matches, seen, [], allow_entries)
            for match in matches:
                rule_id = match["rule"]
                replayed[path_hash, rule_id] += 1
                classification, lines = classify(reader, path, oid, rule_id)
                rows.append({"path": path, "commitSha": commit, "ruleId": rule_id,
                             "lineNumbers": lines, "classification": classification})
    if replayed != expected:
        raise ValueError("finding-identity-mismatch")
    return rows


def resolve_commit(root, ref):
    return review.git(root, "rev-parse", "--verify", "--end-of-options",
                      f"{ref}^{{commit}}").decode("ascii").strip()


def audit(root, base, candidate, expected_history=None, expected_tree=None):
    base, candidate = resolve_commit(root, base), resolve_commit(root, candidate)
    allow, _ = review.load_allowlist(root, None, None)
    history = review.scan_history(root, base, candidate, allow)
    tree = review.scan_tree(root, candidate, allow)
    if history["truncated"]:
        raise ValueError("history-truncated")
    rows = {
        "historyScan": map_findings(root, history["findings"], history_versions(root, base, candidate), allow),
        "treeScan": map_findings(root, tree["findings"], tree_versions(root, candidate), allow),
    }
    counts = {scope: len(findings) for scope, findings in rows.items()}
    for scope, expected in (("historyScan", expected_history), ("treeScan", expected_tree)):
        if expected is not None and counts[scope] != expected:
            raise ValueError("finding-count-mismatch")
    totals = Counter(row["classification"] for findings in rows.values() for row in findings)
    return {"schemaVersion": "awx.git-publish-blocker-audit.v1", "baseSha": base,
            "candidateSha": candidate, "findingCounts": counts,
            "classificationCounts": {kind: totals[kind] for kind in REMEDIATION},
            "realSecretFound": bool(totals[REAL]), **rows, "remediation": REMEDIATION}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--base", default="origin/codex/owned-runtime-browser-restart")
    parser.add_argument("--candidate", default="HEAD")
    parser.add_argument("--expect-history", type=int)
    parser.add_argument("--expect-tree", type=int)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = audit(args.root.resolve(), args.base, args.candidate,
                       args.expect_history, args.expect_tree)
        write_json(args.output, result)
    except (review.ReviewError, OSError, ValueError, KeyError):
        print("publish-blocker-audit: incomplete or inconsistent evidence", file=sys.stderr)
        return 2
    print(json.dumps({"findingCounts": result["findingCounts"],
                      "classificationCounts": result["classificationCounts"],
                      "realSecretFound": result["realSecretFound"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
