"""Find maps by topic; prefer verified current source hashes over file mtimes."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
sys.path[0] = str(Path(__file__).resolve().parents[2])
from scripts.orch.common import entry, emit, local, parser, target


def lookup(root, topic):
    if not topic.strip() or len(topic) > 100 or any(ord(c) < 32 for c in topic):
        raise ValueError('invalid-topic')
    paths = set(local(root, 'docs/wiki').glob('*.md'))
    paths.update(local(root, 'data/agent-handoff').glob('*/MAP.md'))
    paths.update(local(root, 'data/agent-handoff/codex-autonomy').glob('*/MAP.md'))
    paths.update(local(root, 'tools/embed-kit').glob('MAP*.md'))
    paths.update(local(root, 'tools/rag-eval').glob('*retrieval*map*.md'))
    paths.update(local(root, 'tools/rag-eval').glob('MAP*.md'))
    rows = []
    for p in sorted(paths):
        local(root, p.relative_to(root).as_posix())
        if p.stat().st_size > 512000:
            continue
        text = p.read_text(encoding='utf-8-sig')
        if topic.casefold() not in (p.stem + '\n' + text).casefold():
            continue
        meta = {}; current = False; verified = None
        if text.startswith('---\n'):
            try:
                meta = json.loads(text[4:].split('\n---\n', 1)[0])
                parsed = datetime.fromisoformat(meta['verified_at'].replace('Z', '+00:00'))
                if parsed.tzinfo is None or parsed > datetime.now(timezone.utc):
                    raise ValueError('invalid-verification-time')
                verified = parsed.isoformat()
                sources = meta['sources']
                current = bool(sources) and all(
                    hashlib.sha256(local(root, target(s['path'])).read_bytes()).hexdigest()[:12] == s['sha12']
                    for s in sources)
            except (ValueError, KeyError, OSError, TypeError):
                current = False
        rows.append({'path': p.relative_to(root).as_posix(), 'verifiedAt': verified,
                     'current': current, 'verification': 'CURRENT' if current else 'evidence_needed'})
    return sorted(rows, key=lambda r: (r['current'], r['verifiedAt'] or '', r['path']), reverse=True)


def main():
    p = parser(__doc__); p.add_argument('topic'); args = p.parse_args()
    rows = lookup(args.root.resolve(), args.topic)
    return emit({'status': 'PASS' if rows and rows[0]['current'] else 'WARN', 'maps': rows,
                 'queryHash': hashlib.sha256(args.topic.encode()).hexdigest()[:12]},
                f'지도 {len(rows)}개; current=true인 근거부터 확인하세요.', args.json)


if __name__ == '__main__':
    sys.exit(entry(main))
