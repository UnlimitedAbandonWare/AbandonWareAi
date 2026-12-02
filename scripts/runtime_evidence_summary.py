"""Bounded read-only summary of explicit source and historical JSON evidence.

No discovery, dependencies, environment reads, HTTP, model calls, process queries,
or writes. Stdout contains only allowlisted metadata. Historical evidence never
becomes a current runtime/browser/device verdict. Exit 0 means collection worked,
not product acceptance; exit 2 means collection stopped with a safe reason code.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat

JSON_LIMIT = 1_048_576
SOURCE_LIMIT = 2_097_152
TOTAL_LIMIT = 16_777_216
MAX_SOURCES = 64
HASH = re.compile(r"[0-9a-f]{64}")


class EvidenceError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def hash_value(value):
    if not isinstance(value, str) or not HASH.fullmatch(value):
        raise EvidenceError("INVALID_HASH")
    return value


def timestamp(value, now):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise EvidenceError("INVALID_TIMESTAMP")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        current = datetime.fromisoformat(now.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed > current:
            raise ValueError
    except (ValueError, TypeError):
        raise EvidenceError("INVALID_TIMESTAMP") from None
    return value


class Reader:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.cache = {}
        self.bytes = 0

    def path(self, rel, kind):
        if (not isinstance(rel, str) or len(rel) > 400 or "\\" in rel or ":" in rel or
                any(ord(char) < 32 for char in rel)):
            raise EvidenceError("PATH_NOT_ALLOWED")
        parts = PurePosixPath(rel).parts
        if not parts or any(p.startswith(".") or p.lower() == "auth.json" for p in parts):
            raise EvidenceError("PATH_NOT_ALLOWED")
        p = PurePosixPath(rel)
        artifact = parts[:2] == ("data", "agent-handoff") and p.suffix == ".json"
        source = ((parts[:2] == ("main", "java") and p.suffix == ".java") or
                  (parts[:5] == ("main", "resources", "static", "assets", "display")
                   and p.suffix in {".html", ".js", ".css"}))
        if p.is_absolute() or not (artifact if kind == "json" else source):
            raise EvidenceError("PATH_NOT_ALLOWED")
        path = self.root.joinpath(*parts)
        for ancestor in [*reversed(path.parents), path]:
            if ancestor == self.root or self.root in ancestor.parents:
                try:
                    info = ancestor.lstat()
                    if (stat.S_ISLNK(info.st_mode) or
                            getattr(info, "st_file_attributes", 0) & 0x400):
                        raise EvidenceError("LINK_NOT_ALLOWED")
                except FileNotFoundError:
                    break
                except PermissionError:
                    raise EvidenceError("READ_DENIED") from None
                except OSError:
                    raise EvidenceError("READ_ERROR") from None
        return path

    def read(self, rel, kind="json"):
        path = self.path(rel, kind)
        if rel in self.cache:
            return self.cache[rel]
        limit = JSON_LIMIT if kind == "json" else SOURCE_LIMIT
        try:
            with path.open("rb") as f:
                data = f.read(limit + 1)
        except FileNotFoundError:
            if kind == "source":
                self.cache[rel] = None
                return None
            raise EvidenceError("MISSING_INPUT") from None
        except PermissionError:
            raise EvidenceError("READ_DENIED") from None
        except OSError:
            raise EvidenceError("READ_ERROR") from None
        self.bytes += len(data)
        if len(data) > limit or self.bytes > TOTAL_LIMIT:
            raise EvidenceError("INPUT_TOO_LARGE")
        self.cache[rel] = data
        return data

    def json(self, rel):
        data = self.read(rel)
        try:
            obj = json.loads(data.decode("utf-8-sig"))
        except (ValueError, UnicodeError, RecursionError):
            raise EvidenceError("INVALID_JSON") from None
        if not isinstance(obj, dict):
            raise EvidenceError("INVALID_SCHEMA")
        return obj, sha(data)


def rows(obj, key, required=False):
    value = obj.get(key, [])
    if (not isinstance(value, list) or len(value) > MAX_SOURCES or
            (required and not value) or any(not isinstance(r, dict) for r in value)):
        raise EvidenceError("INVALID_SCHEMA")
    return value


def not_run():
    return {"status": "NOT_RUN", "lastVerifiedAtUtc": None}


def collect(root, manifest, served=None, identity=None, now=None):
    now = now or datetime.now(timezone.utc).isoformat()
    timestamp(now, now)
    reader = Reader(root)
    installed, manifest_hash = reader.json(manifest)
    recorded_at = timestamp(installed.get("atUtc"), now)
    expected_digest = hash_value(installed.get("sourceSetDigestSha256"))
    source_rows, current, source_keys = [], {}, set()
    selected = rows(installed, "files", required=True)
    # Validate all source paths before opening the first source.
    for row in selected:
        rel = row.get("path")
        reader.path(rel, "source")
        hash_value(row.get("installedSha256"))
        if rel.casefold() in source_keys:
            raise EvidenceError("DUPLICATE_SOURCE")
        source_keys.add(rel.casefold())
        current[rel] = None
    for row in selected:
        rel = row["path"]
        body = reader.read(rel, "source")
        raw = sha(body) if body is not None else None
        lf = sha(body.replace(b"\r\n", b"\n")) if body is not None else None
        same = raw == row["installedSha256"]
        item = {"path": rel, "status": "MATCH" if same else
                ("MISSING" if body is None else "DRIFT"), "rawSha256": raw,
                "lfSha256": lf, "rawMatchesInstalled": same}
        source_rows.append(item)
        current[rel] = item
    matches = sum(r["rawMatchesInstalled"] for r in source_rows)
    source_digest = sha(json.dumps([(r["path"], r["rawSha256"]) for r in source_rows],
                                   separators=(",", ":")).encode())
    result = {
        "schemaVersion": "demo1.runtime-evidence-summary.v1",
        "collectedAtUtc": now, "liveCompletionEligible": False,
        "source": {"status": "MATCH" if matches == len(selected) else "DRIFT",
                   "observedAtUtc": now, "matches": matches, "total": len(selected),
                   "acceptedSourceSetDigestSha256": expected_digest,
                   "currentSourceSetDigestSha256": source_digest,
                   "setDigestMatches": source_digest == expected_digest,
                   "consistency": "SEQUENTIAL_READS_NOT_ATOMIC", "files": source_rows},
        "build": not_run(), "served": not_run(),
        "loadedJava": {"status": "NOT_PROVEN", "lastVerifiedAtUtc": None},
        "actualChrome": not_run(), "virtualFixture": not_run(),
        "physicalGlasses": not_run(),
        "immutableEvidence": {"manifestSha256": manifest_hash, "recordedAtUtc": recorded_at,
                              "recordedTestReceiptCount": len(rows(installed, "postInstallTestReceipts")),
                              "productSuitesRerun": 0}}
    if served:
        observation, pin = reader.json(served)
        observed = timestamp(observation.get("atUtc"), now)
        asset_rows = rows(observation, "servedAssetReads", required=True)
        compared = raw_matches = lf_matches = 0
        asset_keys = set()
        for row in asset_rows:
            rel = row.get("canonicalPath")
            reader.path(rel, "source")
            if rel.casefold() in asset_keys:
                raise EvidenceError("DUPLICATE_ASSET")
            asset_keys.add(rel.casefold())
            item = current.get(row.get("canonicalPath"))
            if item is None or row.get("httpStatus") != 200:
                continue
            served_raw = hash_value(row.get("servedRawSha256"))
            served_lf = hash_value(row.get("servedLfSha256"))
            compared += 1
            raw_matches += served_raw == item["rawSha256"]
            lf_matches += served_lf == item["lfSha256"]
        status = "RECORDED_MISMATCH"
        complete = compared == len(asset_rows)
        if not complete:
            status = "RECORDED_INCOMPLETE"
        elif compared and raw_matches == compared:
            status = "RECORDED_RAW_MATCH"
        elif compared and lf_matches == compared:
            status = "RECORDED_LF_MATCH"
        if not observed:
            status = "RECORDED_WITHOUT_TIMESTAMP"
        result["served"] = {"status": status, "observedAtUtc": observed,
                            "lastVerifiedAtUtc": observed if complete and
                            compared and lf_matches == compared else None,
                            "total": len(asset_rows), "compared": compared, "rawMatches": raw_matches,
                            "lfMatches": lf_matches, "inputSha256": pin,
                            "freshHttpRequests": 0}
    if identity:
        recorded, pin = reader.json(identity)
        observed = timestamp(recorded.get("atUtc"), now)
        build_rows = rows(recorded, "files", required=True)
        bound = [r for r in build_rows if isinstance(r.get("path"), str) and
                 r["path"] in current and
                 r.get("actual") == current[r["path"]]["rawSha256"] and
                 current[r["path"]]["rawSha256"] is not None]
        bound_paths = {r["path"].casefold() for r in bound}
        old = len({r["path"].casefold() for r in bound if r.get("buildOlderThanSource") is True})
        missing = len({r["path"].casefold() for r in bound if r.get("buildExists") is False})
        status = "RECORDED_IDENTITY_ONLY"
        if len(bound_paths) != len(selected):
            status = "RECORDED_UNBOUND"
        elif old or missing:
            status = "RECORDED_STALE_OR_MISSING"
        result["build"] = {"status": status, "observedAtUtc": observed,
                           "lastVerifiedAtUtc": None, "boundFiles": len(bound_paths),
                           "olderThanSource": old, "missing": missing,
                           "inputSha256": pin, "buildFilesRead": 0}
    result["reads"] = {"files": len(reader.cache), "bytes": reader.bytes}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--served")
    parser.add_argument("--identity")
    parser.add_argument("--details", action="store_true", help="Include per-source hashes")
    args = parser.parse_args()
    try:
        result = collect(args.root, args.manifest, args.served, args.identity)
    except EvidenceError as e:
        print(json.dumps({"status": "HOLD", "reasonCode": e.code,
                          "liveCompletionEligible": False}))
        return 2
    if not args.details:
        result["source"].pop("files")
    print(json.dumps(result, separators=(",", ":"), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
