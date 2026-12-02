"""Hash local files and verify or compare manifests using only the stdlib.

Usage: python -B scripts/pytk_hash.py sum file.bin --algo sha256 --json
JSON sum output is a reusable manifest; relative paths use its recorded root.
Text manifests use sha256sum syntax (other lengths infer md5 or blake2b).
hashverify.v1 SQLite snapshots support blake2b128, but not external xxh3.
Exit codes: 0 success/equal, 1 mismatch/difference, 2 input/usage error.
Imports are deferred so catalog discovery does no work or filesystem access.
"""


CHUNK_BYTES = 1024 * 1024
SCHEMA = "pytk.hash.v1"


def _hasher(algo):
    import hashlib

    if algo == "blake2b128":
        return hashlib.blake2b(digest_size=16)
    if algo not in ("sha256", "blake2b", "md5"):
        raise ValueError(f"unsupported algorithm: {algo}")
    return hashlib.new(algo)


def _hash_file(path, algo):
    digest = _hasher(algo)
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK_BYTES):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _sum(paths, algo, workers):
    from pathlib import Path

    if workers < 1:
        raise ValueError("workers must be at least 1")
    files = [Path(p) for p in paths]
    if any(not p.is_file() for p in files):
        raise ValueError("sum requires existing regular files")

    def one(path):
        digest, size = _hash_file(path, algo)
        return {"path": str(path), "hash": digest, "size": size}

    if workers == 1:
        rows = [one(p) for p in files]
    else:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=min(workers, len(files))) as pool:
            rows = list(pool.map(one, files))
    return {"schemaVersion": SCHEMA, "ok": True, "algo": algo,
            "root": str(Path.cwd()), "files": rows}


def _sqlite_manifest(path):
    from contextlib import closing
    import json
    import sqlite3

    # hashverify writes closed snapshots with journal_mode=OFF. Immutable mode
    # also prevents SQLite from creating sidecars alongside a supplied snapshot.
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            meta = dict(db.execute("SELECT k,v FROM meta"))
            if meta.get("schema") != "hashverify.v1":
                raise ValueError("unsupported SQLite manifest schema")
            algo = meta.get("algo")
            _hasher(algo)
            cfg = json.loads(meta.get("cfg", "{}"))
            if not isinstance(cfg, dict):
                raise ValueError("hashverify cfg must be an object")
            rows = [{"path": p, "hash": h} for p, h in db.execute("SELECT path,hash FROM files")]
        return {"algo": algo, "root": cfg.get("root", str(path.resolve().parent)), "files": rows}
    except sqlite3.Error as exc:
        raise ValueError(f"invalid SQLite manifest: {exc}") from exc


def _unescape_name(name):
    result = []
    index = 0
    while index < len(name):
        char = name[index]
        if char == "\\":
            index += 1
            if index >= len(name) or name[index] not in ("\\", "n", "r"):
                raise ValueError("invalid sha256sum filename escape")
            char = {"n": "\n", "r": "\r", "\\": "\\"}[name[index]]
        result.append(char)
        index += 1
    return "".join(result)


def _text_manifest(text):
    rows = []
    algos = set()
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        escaped = line.startswith("\\")
        if escaped:
            line = line[1:]
        digest, sep, name = line.partition(" ")
        if not sep or not name or name[0] not in (" ", "*"):
            raise ValueError("expected checksum, two spaces (or space-star), filename")
        algo = {32: "md5", 64: "sha256", 128: "blake2b"}.get(len(digest))
        if algo is None:
            raise ValueError("unsupported checksum length")
        algos.add(algo)
        rows.append({"path": _unescape_name(name[1:]) if escaped else name[1:], "hash": digest})
    if len(algos) != 1:
        raise ValueError("manifest must contain checksums with one algorithm")
    return {"algo": algos.pop(), "files": rows}


def _load_manifest(filename):
    import json
    from pathlib import Path

    path = Path(filename)
    with path.open("rb") as stream:
        is_sqlite = stream.read(16) == b"SQLite format 3\x00"
    if is_sqlite:
        obj = _sqlite_manifest(path)
    else:
        text = path.read_text(encoding="utf-8-sig")
        obj = json.loads(text) if path.suffix.lower() == ".json" or text.lstrip().startswith(("{", "[")) else _text_manifest(text)
    if not isinstance(obj, dict):
        raise ValueError("manifest must be an object")
    algo = obj.get("algo", "sha256")
    digest_length = _hasher(algo).digest_size * 2
    rows = obj.get("files")
    if not isinstance(rows, list) or not rows:
        raise ValueError("manifest files must be a nonempty array")
    root = obj.get("root", str(path.resolve().parent))
    if not isinstance(root, str):
        raise ValueError("manifest root must be a string")
    root = Path(root)
    if not root.is_absolute():
        root = path.resolve().parent / root
    entries = {}
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("path"), str) or not row["path"]:
            raise ValueError("each file needs a nonempty path")
        name = row["path"]
        digest = row.get("hash", row.get("sha256"))
        if not isinstance(digest, str) or len(digest) != digest_length or any(c not in "0123456789abcdefABCDEF" for c in digest):
            raise ValueError(f"invalid {algo} digest")
        identity = (root / name).resolve()
        if identity in seen:
            raise ValueError("duplicate manifest path")
        seen.add(identity)
        entries[name] = digest.lower()
    return algo, root, entries


def _verify(filename):
    algo, root, entries = _load_manifest(filename)
    rows = []
    for name, expected in entries.items():
        path = root / name
        row = {"path": name, "expected": expected}
        try:
            actual, _ = _hash_file(path, algo)
            row.update(hash=actual, status="OK" if actual == expected else "MISMATCH")
        except FileNotFoundError:
            row["status"] = "MISSING"
        except OSError:
            row["status"] = "ERROR"
        rows.append(row)
    ok = all(row["status"] == "OK" for row in rows)
    return {"schemaVersion": SCHEMA, "ok": ok, "algo": algo, "files": rows}, 0 if ok else 1


def _diff(first, second):
    algo_a, _, entries_a = _load_manifest(first)
    algo_b, _, entries_b = _load_manifest(second)
    added = sorted(entries_b.keys() - entries_a.keys())
    removed = sorted(entries_a.keys() - entries_b.keys())
    changed = sorted(p for p in entries_a.keys() & entries_b.keys()
                     if algo_a != algo_b or entries_a[p] != entries_b[p])
    ok = not (added or removed or changed)
    return {"schemaVersion": SCHEMA, "ok": ok, "added": added,
            "removed": removed, "changed": changed}, 0 if ok else 1


def _checksum_line(row):
    name = row["path"]
    escaped = any(c in name for c in "\\\n\r")
    name = name.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")
    return ("\\" if escaped else "") + row["hash"] + "  " + name


def _parser():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit one JSON document")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("sum", "verify", "diff"):
        child = commands.add_parser(name)
        child.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        if name == "sum":
            child.add_argument("paths", nargs="+")
            child.add_argument("--algo", choices=("sha256", "blake2b", "md5"), default="sha256")
            child.add_argument("--workers", type=int, default=1, help="file hashing threads (default: 1)")
        elif name == "verify":
            child.add_argument("manifest")
        else:
            child.add_argument("first")
            child.add_argument("second")
    return parser


def main(argv=None) -> int:
    """Run the CLI without changing input files; return its documented exit code."""
    import json
    import sys

    args = _parser().parse_args(argv)
    try:
        if args.command == "sum":
            result, code = _sum(args.paths, args.algo, args.workers), 0
        elif args.command == "verify":
            result, code = _verify(args.manifest)
        else:
            result, code = _diff(args.first, args.second)
    except (OSError, ValueError, TypeError) as exc:
        result, code = {"schemaVersion": SCHEMA, "ok": False, "error": str(exc)}, 2
    if args.json:
        print(json.dumps(result, ensure_ascii=True))
    elif "error" in result:
        print(result["error"], file=sys.stderr)
    elif args.command == "sum":
        print("\n".join(_checksum_line(row) for row in result["files"]))
    elif args.command == "verify":
        for row in result["files"]:
            print(f"{row['path']}: {row['status']}")
    else:
        for kind in ("added", "removed", "changed"):
            for path in result[kind]:
                print(f"{kind}: {path}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
