"""brief_overlap_map.py — 지시서 겹침 지도 (stdlib only).

Scans PASTE_*.txt briefs (default: Downloads + user profile, today's date
suffix), extracts write scopes via scripts.orch.intent.brief_paths — the SAME
extractor `fk check`/`brief_preflight.py` uses — plus file:line references from
the '확인된 사실' section and dotted config keys. Pairwise overlap uses the
SAME predicate as `fk check` (scripts.orch.intent.overlaps); active-lease
overlap reads the same __patch_drop__/source-edit-locks inventory.

Verdicts per dispatch order (--order, default slug sort):
  GO                — no file/key overlap with any earlier brief
  QUEUED_BEHIND <x> — writes overlap an earlier brief <x>
  MERGE_INTO <x>    — defines a config key an earlier brief owns (same literal
                      key, or a key under <x>'s owned prefix in
                      configs/config-key-owners.yaml)
  UNKNOWN           — extraction produced no scope/keys (format drift; hold,
                      do not guess)

Outputs: data/agent-relay/BRIEF_MAP.md + BRIEF_MAP.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.orch.intent import intent  # noqa: E402

SCHEMA = "awx.brief-map.v1"
KST = timezone(timedelta(hours=9))
DEFAULT_DIRS = [r"C:\Users\nninn\Downloads", r"C:\Users\nninn"]
KEY_PREFIXES = ("search", "vision", "input", "router", "remote", "camera", "lens", "display")
# Filename suffixes are never config keys: `input.js`/`vision.md` are file
# references, not `input.*`/`vision.*` settings.
_FILE_EXTS = ("js", "cjs", "mjs", "ts", "md", "yaml", "yml", "py", "java",
              "html", "css", "txt", "json", "jsonl", "ps1", "bat", "cmd", "sh",
              "log", "bak", "zip", "png", "jpg", "jpeg", "gif", "lock",
              "toml", "cfg", "ini", "xml", "sql", "db", "exe", "dll",
              "test", "spec", "gradle", "flag", "v1")
KEY_RE = re.compile(r"\b((?:%s)\.[A-Za-z][A-Za-z0-9_-]*)" % "|".join(KEY_PREFIXES))
CLASS_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
# Repo-layout aliases: directives often write `static/...` for the canonical
# `main/resources/static/...` root.
PATH_ALIASES = (("static/", "main/resources/static/"),)
FILELINE_RE = re.compile(r"((?:[A-Za-z]:)?[\w./\\-]+\.[A-Za-z]{1,5}):(\d+)")
DATE_SUFFIX_RE = re.compile(r"_(\d{8})$")
LOCK_DIR = Path("__patch_drop__") / "source-edit-locks"


class Brief:
    def __init__(self, path: Path, text: str, sha: str, cls_index: dict | None = None):
        self.path = path
        self.slug = slug_of(path)
        self.sha256 = sha
        self.files_write = [_alias(p) for p in intent.brief_paths(text)]
        if cls_index:
            self.files_write += [p for p in class_scope_additions(text, cls_index)
                                 if not any(intent.overlaps(p, q) for q in self.files_write)]
        self.facts_refs = facts_refs(text)
        self.config_keys = config_keys(text)
        self.dupes: list[str] = []

    def as_dict(self):
        return {
            "slug": self.slug,
            "file": str(self.path),
            "sha256": self.sha256,
            "files_write": self.files_write,
            "facts_refs": [list(r) for r in self.facts_refs],
            "config_keys": sorted(self.config_keys),
            "duplicates": self.dupes,
        }


def slug_of(path: Path) -> str:
    stem = path.stem
    stem = re.sub(r"^PASTE_", "", stem, flags=re.I)
    stem = DATE_SUFFIX_RE.sub("", stem)
    parts = stem.split("_", 1)
    if len(parts) == 2 and parts[0].upper() in ("DEVIN", "CODEX", "GROK", "AGY", "DOT", "GROKBOT"):
        stem = parts[1]
    return stem.lower()


def facts_refs(text: str) -> list[tuple[str, int]]:
    """file:line refs inside the '확인된 사실' section only."""
    refs, in_facts = [], False
    for line in text.splitlines():
        if re.search(r"확인된\s*사실", line):
            in_facts = True
            continue
        if in_facts and re.match(r"^#{1,4}\s", line):
            break
        if in_facts:
            for match in FILELINE_RE.finditer(line):
                refs.append((match.group(1).replace("\\", "/"), int(match.group(2))))
    return refs


def _alias(path: str) -> str:
    low = path.lower()
    for short, full in PATH_ALIASES:
        if low.startswith(short) and not low.startswith(full):
            return full + path[len(short):]
    return path


def allowed_scope_lines(text: str) -> list[str]:
    """Lines inside 수정 허용/allowed sections — same trigger set the intent
    extractor keys on."""
    out, in_allowed = [], False
    for line in text.splitlines():
        if re.search(r"수정\s*허용|변경\s*허용|files_write|allowed_write_paths|쓰기\s*(?:범위|대상)", line, re.I):
            in_allowed = True
        elif re.match(r"\s*(?:#{1,6}\s|[-*]\s[^`]*(?:금지|보호|비용|규칙)|W\d+\.)", line):
            in_allowed = False
        if in_allowed:
            out.append(line)
    return out


def class_index(root) -> dict:
    """Bare class name -> repo path, for scope lines that name a file by its
    Java class (e.g. 'ChatWorkflow에 shadow 호출 1줄')."""
    root = Path(root)
    index = {}
    for base in ("main/java", "src/test/java", "src/main/java"):
        directory = root / base
        if not directory.is_dir():
            continue
        for path in directory.rglob("*.java"):
            index.setdefault(path.stem, f"{base}/{path.relative_to(directory).as_posix()}")
    return index


def class_scope_additions(text: str, index: dict) -> list[str]:
    found = []
    for line in allowed_scope_lines(text):
        for token in CLASS_TOKEN_RE.findall(line):
            if token in index:
                found.append(index[token])
    return list(dict.fromkeys(found))


def config_keys(text: str) -> set[str]:
    return {k.lower() for k in KEY_RE.findall(text)
            if k.rsplit(".", 1)[-1] not in _FILE_EXTS}


def scan_briefs(dirs, today: str | None = None, all_files: bool = False,
                include_dot: bool = False, root=None) -> list[Brief]:
    """Glob PASTE_*.txt across dirs; dedupe identical content by sha256.

    PASTE_DOT_* files are reference/helper docs (not dispatchable) and are
    skipped unless include_dot=True."""
    if today is None:
        today = datetime.now(KST).strftime("%Y%m%d")
    cls_index = class_index(root or intent.REPO)
    seen: dict[str, Brief] = {}
    for directory in dirs:
        root = Path(directory)
        if not root.is_dir():
            continue
        for path in sorted(root.glob("PASTE_*.txt")):
            if not include_dot and path.name.upper().startswith("PASTE_DOT_"):
                continue
            if not all_files:
                match = DATE_SUFFIX_RE.search(path.stem)
                if not match or match.group(1) != today:
                    continue
            try:
                raw = path.read_bytes()
            except OSError:
                continue
            sha = hashlib.sha256(raw).hexdigest()
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("utf-8", errors="replace")
            if sha in seen:
                keep = seen[sha]
                # Prefer the shorter stem as the canonical copy (a "-copy"/" (1)"
                # dupe should not rename the representative).
                if len(path.stem) < len(keep.path.stem):
                    fresh = Brief(path, text, sha, cls_index)
                    fresh.dupes = keep.dupes + [str(keep.path)]
                    seen[sha] = fresh
                    continue
                keep.dupes.append(str(path))
                continue
            seen[sha] = Brief(path, text, sha, cls_index)
    return list(seen.values())


def key_owned(key: str, owners: dict) -> str | None:
    """Owner slug for a key via config-key-owners.yaml prefix map."""
    for prefix, meta in owners.items():
        pat = prefix.rstrip("*")
        if key.startswith(pat):
            return (meta or {}).get("owner")
    return None


def load_owners(path) -> dict:
    """config-key-owners.yaml is JSON-compatible YAML (JSON is YAML 1.2)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data.get("owners") or {}


def pair_matrix(items: list[Brief]) -> list[dict]:
    matrix = []
    for i, left in enumerate(items):
        for right in items[i + 1:]:
            shared_files = [p for p in left.files_write
                            if any(intent.overlaps(p, q) for q in right.files_write)]
            shared_keys = sorted(left.config_keys & right.config_keys)
            if shared_files or shared_keys:
                matrix.append({"a": left.slug, "b": right.slug,
                               "files": shared_files, "keys": shared_keys})
    return matrix


def lease_overlaps(root, item: Brief) -> list[dict]:
    """Active foreign source-edit leases overlapping this brief's scope."""
    root = Path(root)
    hits = []
    locks = root / LOCK_DIR
    if not locks.is_dir():
        return hits
    prefix = root.as_posix().rstrip("/") + "/"
    for directory in sorted(locks.glob("*.lock")):
        lease_file = directory / "lease.json"
        try:
            lease = json.loads(lease_file.read_text(encoding="utf-8-sig"))
            if str(lease.get("status", "active")).lower() not in ("active", ""):
                continue
            targets = []
            for value in lease.get("targetPaths") or []:
                value = str(value).replace("\\", "/")
                if value.casefold().startswith(prefix.casefold()):
                    value = value[len(prefix):]
                targets.append(value)
            shared = [p for p in item.files_write
                      if any(intent.overlaps(p, q) for q in targets)]
        except (ValueError, OSError, KeyError, TypeError, AttributeError):
            continue
        if shared:
            hits.append({"owner": lease.get("taskId") or lease.get("ownerId") or directory.stem,
                         "files": shared})
    return hits


def verdicts(items: list[Brief], order: list[str] | None = None,
             owners: dict | None = None) -> dict:
    """GO / QUEUED_BEHIND <x[,y]> / MERGE_INTO <x> / UNKNOWN per dispatch order.

    All blocking earlier peers are collected: file-overlap peers go to
    file_peers, key-overlap peers to key_peers. MERGE_INTO (same config key or
    owned prefix) wins over QUEUED_BEHIND when both exist."""
    owners = owners or {}
    rank = {slug: i for i, slug in enumerate(order or [])}
    ordered = sorted(items, key=lambda b: (rank.get(b.slug, len(rank)), b.slug))
    out = {}
    earlier: list[Brief] = []
    for item in ordered:
        if not item.files_write and not item.config_keys:
            out[item.slug] = Verdict("UNKNOWN", "-", "no-scope-extracted")
            earlier.append(item)
            continue
        file_peers, key_hits = [], {}
        for peer in earlier:
            if item.slug == peer.slug:
                continue
            same_keys = item.config_keys & peer.config_keys
            owned_keys = {k for k in item.config_keys
                          if key_owned(k, owners) in (peer.slug, peer.path.stem)}
            if same_keys or owned_keys:
                key_hits.setdefault(peer.slug, set()).update(same_keys | owned_keys)
            elif any(intent.overlaps(p, q) for p in item.files_write for q in peer.files_write):
                file_peers.append(peer.slug)
        if key_hits:
            peer = sorted(key_hits, key=lambda s: rank.get(s, len(rank)))[0]
            keys = sorted({k for v in key_hits.values() for k in v})
            why = "same-key:" + ",".join(keys)
            if file_peers:
                why += f"; queued-files:{','.join(file_peers)}"
            verdict = Verdict("MERGE_INTO", peer, why, file_peers, key_hits)
        elif file_peers:
            verdict = Verdict("QUEUED_BEHIND", ",".join(file_peers),
                              "shared-write-scope", file_peers, {})
        else:
            verdict = Verdict("GO", "-", "", [], {})
        out[item.slug] = verdict
        earlier.append(item)
    return out


class Verdict:
    def __init__(self, kind: str, peer: str, why: str,
                 file_peers: list | None = None, key_hits: dict | None = None):
        self.kind, self.peer, self.why = kind, peer, why
        self.file_peers = file_peers or []
        self.key_hits = key_hits or {}

    def label(self):
        return self.kind if self.peer == "-" else f"{self.kind} {self.peer}"

    def as_dict(self):
        return {"verdict": self.kind, "peer": self.peer, "why": self.why,
                "file_peers": self.file_peers,
                "key_peers": sorted(self.key_hits)}


def lanes(items: list[Brief], matrix: list[dict], order=None) -> list[list[str]]:
    """Connected components of the overlap graph = suggested lanes, members
    listed in dispatch order."""
    rank = {slug: i for i, slug in enumerate(order or [])}
    graph = {i.slug: set() for i in items}
    for edge in matrix:
        graph[edge["a"]].add(edge["b"])
        graph[edge["b"]].add(edge["a"])
    seen, out = set(), []
    for slug in sorted(graph, key=lambda s: (rank.get(s, len(rank)), s)):
        if slug in seen:
            continue
        stack, comp = [slug], []
        while stack:
            node = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            comp.append(node)
            stack.extend(graph[node] - seen)
        out.append(sorted(comp, key=lambda s: (rank.get(s, len(rank)), s)))
    out.sort(key=lambda c: (min(rank.get(s, len(rank)) for s in c), c[0]))
    return out


def build_map(root, items: list[Brief], order=None, owners=None) -> dict:
    matrix = pair_matrix(items)
    v = verdicts(items, order=order, owners=owners)
    lease_rows = {i.slug: lease_overlaps(root, i) for i in items}
    # Unranked briefs still appear after the explicitly ordered ones.
    rank = set(order or [])
    full_order = list(order or []) + sorted(i.slug for i in items if i.slug not in rank)
    return {
        "schema": SCHEMA,
        "generatedAt": datetime.now(KST).isoformat(timespec="seconds"),
        "order": full_order,
        "briefs": [i.as_dict() for i in items],
        "matrix": matrix,
        "lanes": lanes(items, matrix, order=full_order),
        "leaseOverlaps": lease_rows,
        "verdicts": {k: v[k].as_dict() for k in v},
    }


def render(result: dict) -> tuple[str, dict]:
    lines = [
        "# Brief Overlap Map",
        "",
        f"generated: {result['generatedAt']} | schema {SCHEMA}",
        "",
        "## verdicts (dispatch order: " + " → ".join(result["order"]) + ")",
        "",
        "| brief | verdict | peer | why | files_write | config_keys |",
        "|---|---|---|---|---|---|",
    ]
    by_slug = {b["slug"]: b for b in result["briefs"]}
    for slug in result["order"]:
        brief = by_slug.get(slug)
        if brief is None:
            continue
        v = result["verdicts"][slug]
        files = "<br>".join(brief["files_write"][:6]) or "-"
        keys = ", ".join(brief["config_keys"]) or "-"
        lines.append(f"| {slug} | {v['verdict']} | {v['peer']} | {v['why'] or '-'} | {files} | {keys} |")
    lines += ["", "## pairwise overlap", "",
              "| a | b | shared files | shared keys |", "|---|---|---|---|"]
    if not result["matrix"]:
        lines.append("| - | - | none | - |")
    for edge in result["matrix"]:
        lines.append(f"| {edge['a']} | {edge['b']} | {'<br>'.join(edge['files']) or '-'} | {', '.join(edge['keys']) or '-'} |")
    lines += ["", "## active-lease overlaps", "",
              "| brief | lease owner | shared files |", "|---|---|---|"]
    any_lease = False
    for slug, hits in result["leaseOverlaps"].items():
        for hit in hits:
            any_lease = True
            lines.append(f"| {slug} | {hit['owner']} | {'<br>'.join(hit['files'])} |")
    if not any_lease:
        lines.append("| - | - | none |")
    lines += ["", "## suggested lanes", ""]
    for idx, lane in enumerate(result["lanes"], 1):
        lines.append(f"- lane {idx}: " + " → ".join(lane))
    lines.append("")
    return "\n".join(lines), result


def write_map(out_dir, md: str, payload: dict) -> tuple[Path, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / "BRIEF_MAP.md"
    json_path = out_dir / "BRIEF_MAP.json"
    intent.atomic_write(md_path, md)
    intent.atomic_write(json_path, json.dumps(payload, ensure_ascii=False, indent=1) + "\n")
    return md_path, json_path


def parse_order(raw: str) -> list[str]:
    return [s.strip().lower() for s in raw.split(",") if s.strip()]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(intent.REPO))
    parser.add_argument("--brief-dirs", nargs="*", default=DEFAULT_DIRS)
    parser.add_argument("--order", default="", help="comma-separated slugs, first = dispatch first")
    parser.add_argument("--all", action="store_true", help="ignore today's-date filename filter")
    parser.add_argument("--owners", default="configs/config-key-owners.yaml")
    parser.add_argument("--out", default="data/agent-relay")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args(argv)

    items = scan_briefs(args.brief_dirs, all_files=args.all, root=args.root)
    owners = load_owners(Path(args.root) / args.owners)
    result = build_map(Path(args.root), items,
                       order=parse_order(args.order) or None, owners=owners)
    md, payload = render(result)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(md)
    if not args.no_write:
        md_path, json_path = write_map(Path(args.root) / args.out, md, payload)
        print(f"WROTE {md_path}", file=sys.stderr)
        print(f"WROTE {json_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
