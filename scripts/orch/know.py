"""Find maps and conditional decision rationales; prefer verified current source hashes."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
sys.path[0] = str(Path(__file__).resolve().parents[2])
from scripts.orch.common import entry, emit, local, parser, target

REPO_ROOT = Path(__file__).resolve().parents[2]
REGISTRY_REL_PATH = 'configs/decision-rationale-registry.json'
REGISTRY_SCHEMA = 'awx.decision-rationale-registry.v1'
REGISTRY_CANONICAL_SHA256 = 'd52ab085436d3ca7af0ea06c8de9671a1d1fcb003c409e747c408731591ea14a'
_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
_MAP_INDEX_CACHE: dict[str, tuple[tuple[tuple[str, int], ...], list[dict]]] = {}


def _dir_sig(root: Path):
    dirs = (
        root / 'docs' / 'wiki',
        root / 'data' / 'agent-handoff',
        root / 'data' / 'agent-handoff' / 'codex-autonomy',
        root / 'tools' / 'embed-kit',
        root / 'tools' / 'rag-eval',
    )
    sig = []
    for d in dirs:
        try:
            sig.append((str(d), d.stat().st_mtime_ns))
        except OSError:
            sig.append((str(d), -1))
    return tuple(sig)


def _load_map_entries(root: Path):
    key = str(root.resolve())
    sig = _dir_sig(root)
    cached = _MAP_INDEX_CACHE.get(key)
    if cached is not None and cached[0] == sig:
        rows = cached[1]
        # Verify cached map files themselves did not change mtime in place
        if all(
            (root / r['path']).is_file() and (root / r['path']).stat().st_mtime_ns == r['mtime_ns']
            for r in rows
        ):
            return rows
    paths = set(local(root, 'docs/wiki').glob('*.md'))
    paths.update(local(root, 'data/agent-handoff').glob('*/MAP.md'))
    paths.update(local(root, 'data/agent-handoff/codex-autonomy').glob('*/MAP.md'))
    paths.update(local(root, 'tools/embed-kit').glob('MAP*.md'))
    paths.update(local(root, 'tools/rag-eval').glob('*retrieval*map*.md'))
    paths.update(local(root, 'tools/rag-eval').glob('MAP*.md'))
    rows = []
    for p in sorted(paths):
        rel = p.relative_to(root).as_posix()
        local(root, rel)
        try:
            st = p.stat()
        except OSError:
            continue
        if st.st_size > 512000:
            continue
        text = p.read_text(encoding='utf-8-sig')
        meta = {}
        verified = None
        sources = []
        meta_valid = False
        if text.startswith('---\n'):
            try:
                meta = json.loads(text[4:].split('\n---\n', 1)[0])
                parsed = datetime.fromisoformat(meta['verified_at'].replace('Z', '+00:00'))
                if parsed.tzinfo is None or parsed > datetime.now(timezone.utc):
                    raise ValueError('invalid-verification-time')
                verified = parsed.isoformat()
                sources = list(meta['sources'] or [])
                meta_valid = bool(sources)
            except (ValueError, KeyError, OSError, TypeError):
                meta_valid = False
        rows.append({
            'path': rel,
            'mtime_ns': st.st_mtime_ns,
            'haystack': (p.stem + '\n' + text).casefold(),
            'verifiedAt': verified,
            'sources': sources,
            'metaValid': meta_valid,
        })
    _MAP_INDEX_CACHE[key] = (sig, rows)
    return rows


def _no_dup_pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f'duplicate-json-key:{k}')
        out[k] = v
    return out


def _canonical_json_sha256(doc):
    payload = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _verify_entry_sources(root, sources):
    if not isinstance(sources, dict) or not sources:
        return False
    for rel_path, expected in sources.items():
        if not isinstance(rel_path, str) or not isinstance(expected, str):
            return False
        if not _SHA256_RE.fullmatch(expected.lower()):
            return False
        try:
            src_path = local(root, target(rel_path))
            actual = hashlib.sha256(src_path.read_bytes()).hexdigest()
        except (ValueError, OSError):
            return False
        if actual != expected.lower():
            return False
    return True


def list_rationales(root, *, expected_sha256=None, verify_sources=True):
    """Sole reader for configs/decision-rationale-registry.json; fail-closed on drift/corruption."""
    root_path = Path(root)
    try:
        reg_path = local(root_path, target(REGISTRY_REL_PATH))
        if not reg_path.is_file() or reg_path.stat().st_size > 512000:
            return []
        doc = json.loads(reg_path.read_text(encoding='utf-8-sig'), object_pairs_hook=_no_dup_pairs)
    except (ValueError, OSError):
        return []
    if not isinstance(doc, dict) or doc.get('schema') != REGISTRY_SCHEMA or doc.get('version') != 1:
        return []
    if root_path.resolve() == REPO_ROOT.resolve():
        if expected_sha256 is not None and (
            not isinstance(expected_sha256, str) or expected_sha256.lower() != REGISTRY_CANONICAL_SHA256
        ):
            return []
        pin = REGISTRY_CANONICAL_SHA256
    else:
        raw_pin = REGISTRY_CANONICAL_SHA256 if expected_sha256 is None else expected_sha256
        if not isinstance(raw_pin, str) or not _SHA256_RE.fullmatch(raw_pin.lower()):
            return []
        pin = raw_pin.lower()
    if _canonical_json_sha256(doc) != pin:
        return []
    raw_entries = doc.get('entries')
    if not isinstance(raw_entries, list):
        return []
    verified = []
    for item in raw_entries:
        if not isinstance(item, dict):
            continue
        eid = item.get('id')
        topic = item.get('topic')
        summary = item.get('summary')
        sources = item.get('sources')
        if not all(isinstance(v, str) and v.strip() for v in (eid, topic, summary)):
            continue
        if '\n' in summary or '\r' in summary:
            continue
        if not isinstance(sources, dict) or not sources:
            continue
        aliases = item.get('aliases') or []
        if not isinstance(aliases, list) or not all(isinstance(a, str) and a.strip() for a in aliases):
            continue
        norm_sources = {}
        bad_source = False
        for sp, digest in sources.items():
            try:
                norm_sources[target(sp)] = str(digest).lower()
            except ValueError:
                bad_source = True
                break
        if bad_source:
            continue
        if verify_sources and not _verify_entry_sources(root_path, norm_sources):
            continue
        verified.append({
            'id': eid.strip(),
            'topic': topic.strip(),
            'aliases': [a.strip() for a in aliases],
            'summary': summary.strip(),
            'conclusion': str(item.get('conclusion') or '').strip(),
            'whyMetrics': str(item.get('whyMetrics') or '').strip(),
            'validConditions': str(item.get('validConditions') or '').strip(),
            'revalidateWhen': str(item.get('revalidateWhen') or '').strip(),
            'counterexamples': str(item.get('counterexamples') or '').strip(),
            'verifiedAt': str(item.get('verifiedAt') or '').strip(),
            'sources': norm_sources,
        })
    return verified


def match_rationale(root, *, topic='', paths=None, expected_sha256=None):
    """Return at most one current registry entry when explicit topic and/or validated paths identify it uniquely."""
    norm_topic = str(topic or '').strip().casefold()
    norm_paths = set()
    for p in (paths or ()):
        if not isinstance(p, str) or not p.strip():
            continue
        try:
            norm_paths.add(target(p))
        except ValueError:
            continue
    if not norm_topic and not norm_paths:
        return None
    matches = []
    for item in list_rationales(root, expected_sha256=expected_sha256, verify_sources=True):
        topic_ok = True
        if norm_topic:
            keys = {item['id'].casefold(), item['topic'].casefold(), *(a.casefold() for a in item['aliases'])}
            topic_ok = norm_topic in keys
        path_ok = True
        if norm_paths:
            path_ok = bool(norm_paths & set(item['sources']))
        if topic_ok and path_ok:
            matches.append(item)
    return matches[0] if len(matches) == 1 else None


def lookup(root, topic):
    if not topic.strip() or len(topic) > 100 or any(ord(c) < 32 for c in topic):
        raise ValueError('invalid-topic')
    tfold = topic.strip().casefold()
    scored_rows = []
    for item in _load_map_entries(root):
        if tfold not in item['haystack']:
            continue
        current = False
        if item['metaValid']:
            try:
                current = all(
                    hashlib.sha256(local(root, target(s['path'])).read_bytes()).hexdigest()[:12] == s['sha12']
                    for s in item['sources']
                )
            except (ValueError, KeyError, OSError, TypeError):
                current = False
        rel_score = 190 if tfold in Path(item['path']).stem.casefold() else 90
        scored_rows.append((rel_score, {
            'path': item['path'],
            'verifiedAt': item['verifiedAt'],
            'current': current,
            'verification': 'CURRENT' if current else 'evidence_needed',
        }))
    seen_ids = set()
    for rat in list_rationales(root, verify_sources=True):
        hay = ' '.join([rat['id'], rat['topic'], *rat['aliases'], rat['summary'], *rat['sources']]).casefold()
        if tfold in hay:
            seen_ids.add(rat['id'])
            exact_keys = {rat['id'].casefold(), rat['topic'].casefold(), *(a.casefold() for a in rat['aliases'])}
            rel_score = 220 if tfold in exact_keys else 25
            scored_rows.append((rel_score, {
                'path': f"{REGISTRY_REL_PATH}#{rat['id']}",
                'id': rat['id'],
                'topic': rat['topic'],
                'summary': rat['summary'],
                'revalidateWhen': rat['revalidateWhen'],
                'verifiedAt': rat['verifiedAt'] or None,
                'current': True,
                'verification': 'CURRENT',
            }))
    cat_file = Path(root) / 'docs' / 'kb' / 'historical-dev-knowledge-catalog.json'
    if cat_file.is_file():
        try:
            import dev_knowledge_catalog as dkc
        except ImportError:
            from scripts import dev_knowledge_catalog as dkc
        q = dkc.query_catalog(root, ask=topic, limit=5, max_bytes=2200, include_obsolete=True)
        for e in q.get('entries') or []:
            eid = str(e.get('id') or '')
            if not eid or eid in seen_ids or eid.startswith('CDR-'):
                continue
            seen_ids.add(eid)
            fresh = str(e.get('sourceFreshness') or '')
            is_cur = fresh in ('current', 'doc-only')
            scored_rows.append((int(e.get('score') or 0), {
                'path': f"docs/kb/historical-dev-knowledge-catalog.json#{eid}",
                'id': eid,
                'topic': str(e.get('domain') or ''),
                'summary': str(e.get('summary') or ''),
                'revalidateWhen': str(e.get('revalidateWhen') or e.get('reuseGuidance') or ''),
                'verifiedAt': str(e.get('lastVerifiedAt') or e.get('period') or '') or None,
                'current': is_cur,
                'verification': 'CURRENT' if is_cur else 'evidence_needed',
            }))
        for w in q.get('warnings') or []:
            wid = str(w.get('id') or '')
            if not wid or wid in seen_ids:
                continue
            seen_ids.add(wid)
            scored_rows.append((120, {
                'path': f"docs/kb/historical-dev-knowledge-catalog.json#{wid}",
                'id': wid,
                'topic': str(w.get('validityClass') or ''),
                'summary': str(w.get('warning') or ''),
                'revalidateWhen': '',
                'verifiedAt': '2026-12-13T00:00:00+09:00',
                'current': True,
                'verification': 'CURRENT',
            }))
    scored_rows.sort(key=lambda item: (item[1]['current'], item[0], item[1]['verifiedAt'] or '', item[1]['path']), reverse=True)
    return [r for _rel, r in scored_rows]


def main():
    p = parser(__doc__); p.add_argument('topic'); args = p.parse_args()
    rows = lookup(args.root.resolve(), args.topic)
    return emit({'status': 'PASS' if rows and rows[0]['current'] else 'WARN', 'maps': rows,
                 'queryHash': hashlib.sha256(args.topic.encode()).hexdigest()[:12]},
                f'지도 {len(rows)}개; current=true인 근거부터 확인하세요.', args.json)


if __name__ == '__main__':
    sys.exit(entry(main))
