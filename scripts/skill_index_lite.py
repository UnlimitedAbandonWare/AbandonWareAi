#!/usr/bin/env python3
"""Generate .agents/skills/INDEX-LITE.md — one line per skill: name | trigger(<=8 words).

Sources: .agents/skills/*/SKILL.md YAML frontmatter (name, description).
Usage:
  python -B scripts/skill_index_lite.py            # write INDEX-LITE.md
  python -B scripts/skill_index_lite.py --check    # verify INDEX-LITE.md is current (exit 0/1)
"""
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = ROOT / ".agents" / "skills"
OUT = SKILLS_DIR / "INDEX-LITE.md"
MAX_WORDS = 8
MAX_FILES = 1024  # Bound source discovery even when every entry is cached.
MAX_SCAN_BYTES = 16 * 1024 * 1024

FRONT_RE = re.compile(r"\A---\s*\r?\n(.*?)\r?\n---", re.S)


class _ScanCache:
    """Cache derived records by absolute path, mode, mtime, size and ctime.

    Limits apply equally to warm/cold scans. Cache failures are optional I/O;
    source failures and budget violations must still reach the caller.
    """

    def __init__(self, root, namespace, enabled=True, max_files=MAX_FILES,
                 max_bytes=MAX_SCAN_BYTES):
        import hashlib
        if max_files < 1 or max_bytes < 1:
            raise ValueError('scan limits must be positive')
        key = hashlib.sha256(namespace.encode('utf-8')).hexdigest()[:16]
        self.path = Path(root) / 'var/pytk-cache' / f'{key}.json'
        self.enabled = enabled
        self.max_files, self.max_bytes = max_files, max_bytes
        self.files = self.bytes = self.hits = 0
        self.old, self.entries = {}, {}
        if enabled:
            try:
                if self.path.stat().st_size <= MAX_SCAN_BYTES * 2:
                    stored = json.loads(self.path.read_text(encoding='utf-8'))
                    if stored.get('version') == 1 and isinstance(stored.get('entries'), dict):
                        self.old = stored['entries']
            except (OSError, ValueError, AttributeError):
                pass

    @staticmethod
    def _signature(stat, mode):
        return [stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns, mode]

    def _read_source(self, path, remaining):
        with path.open('rb') as stream:
            raw = stream.read(remaining + 1)
        if len(raw) > remaining:
            raise ValueError('scan max-bytes exceeded')
        return raw

    def get(self, path, mode, decode):
        path = Path(path)
        stat = path.stat()
        self.files += 1
        self.bytes += stat.st_size
        if self.files > self.max_files:
            raise ValueError('scan max-files exceeded')
        if self.bytes > self.max_bytes:
            raise ValueError('scan max-bytes exceeded')
        key = os.path.abspath(path)
        signature = self._signature(stat, mode)
        entry = self.old.get(key)
        if (isinstance(entry, dict) and entry.get('signature') == signature
                and isinstance(entry.get('value'), dict)):
            self.hits += 1
        else:
            raw = self._read_source(path, self.max_bytes - self.bytes + stat.st_size)
            if self._signature(path.stat(), mode) != signature:
                raise ValueError('source changed during scan')
            entry = {'signature': signature, 'value': decode(raw)}
        self.entries[key] = entry
        return entry['value']

    def save(self):
        if not self.enabled or self.entries == self.old:
            return
        temporary = None
        try:
            import tempfile
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8',
                                             dir=self.path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                json.dump({'version': 1, 'entries': self.entries}, stream, ensure_ascii=False)
            os.replace(temporary, self.path)
        except OSError:
            pass  # Cache persistence must not make a readable scan fail.
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass


def _skill_paths(directory, max_files=MAX_FILES):
    paths = []
    if not Path(directory).is_dir():
        return paths
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.is_dir():
                path = Path(entry.path) / 'SKILL.md'
                if path.is_file():
                    paths.append(path)
                    if len(paths) > max_files:
                        raise ValueError('scan max-files exceeded')
    return sorted(paths)


def parse_frontmatter(text):
    m = FRONT_RE.match(text)
    if not m:
        return {}
    data = {}
    for line in m.group(1).splitlines():
        mm = re.match(r"^(name|description)\s*:\s*(.*)$", line.strip())
        if mm:
            val = mm.group(2).strip().strip('"').strip("'")
            data[mm.group(1)] = val
    return data


def trigger_from(desc):
    if not desc:
        return ""
    # first clause before a bullet/dot separator keeps it short
    cut = re.split(r"[·•]|(?<=[a-zA-Z가-힣])\.\s", desc, maxsplit=1)[0].strip()
    words = cut.split()
    if len(words) > MAX_WORDS:
        cut = " ".join(words[:MAX_WORDS])
    return cut


def gather(skills_dir=None, *, cache=True, cache_root=None,
           max_files=MAX_FILES, max_bytes=MAX_SCAN_BYTES):
    """Return the existing sorted rows, reusing unchanged parsed frontmatter."""
    directory = Path(skills_dir) if skills_dir is not None else SKILLS_DIR
    scan = _ScanCache(cache_root or ROOT, 'skill-index:' + str(directory.resolve()),
                      cache, max_files, max_bytes)
    rows = []
    for sk in _skill_paths(directory, max_files):
        try:
            fm = scan.get(sk, 'frontmatter', lambda raw: parse_frontmatter(
                raw.decode('utf-8', 'replace').replace('\r\n', '\n').replace('\r', '\n')))
        except OSError:
            continue
        name = fm.get("name") or sk.parent.name
        rows.append((name, trigger_from(fm.get("description", ""))))
    scan.save()
    return rows


def render(rows):
    lines = [
        "# INDEX-LITE (generated by scripts/skill_index_lite.py; do not hand-edit)",
        "Use: pick one skill name, then read only that SKILL.md. Full index: INDEX.md.",
        "",
    ]
    lines += [f"- {n} | {t}" for n, t in rows]
    return "\n".join(lines) + "\n"


def main(argv=None):
    """Generate/check the index; explicit JSON adds a versioned result."""
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--skills-dir', type=Path)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--no-cache', action='store_true')
    parser.add_argument('--max-files', type=int, default=MAX_FILES,
                        help='maximum scanned source files (default: %(default)s)')
    parser.add_argument('--max-bytes', type=int, default=MAX_SCAN_BYTES,
                        help='maximum total source bytes (default: %(default)s)')
    args = parser.parse_args(argv)
    directory = args.skills_dir or (SKILLS_DIR if args.root == ROOT else args.root / '.agents/skills')
    out = args.out or (OUT if args.root == ROOT and args.skills_dir is None else directory / 'INDEX-LITE.md')
    try:
        rows = gather(directory, cache=not args.no_cache, cache_root=args.root,
                      max_files=args.max_files, max_bytes=args.max_bytes)
        content = render(rows)
        if args.check:
            ok = out.exists() and out.read_text(encoding='utf-8') == content
            result = {'check': 'PASS' if ok else 'STALE', 'skills': len(rows)}
            code = 0 if ok else 1
        else:
            out.write_text(content, encoding='utf-8')
            name = str(out.relative_to(args.root)) if out.is_relative_to(args.root) else str(out)
            result = {'wrote': name, 'skills': len(rows), 'bytes': len(content.encode('utf-8'))}
            code = 0
    except (OSError, ValueError) as error:
        result, code = {'error': str(error)}, 2
    if args.json:
        result = {'schemaVersion': 1, **result}
    print(json.dumps(result))
    return code


if __name__ == "__main__":
    sys.exit(main())
