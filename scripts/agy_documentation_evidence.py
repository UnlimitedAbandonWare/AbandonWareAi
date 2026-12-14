"""Read the current Antigravity draft manifest without admitting training data.

Hashes establish snapshot consistency, not producer authentication or quality.
Only fixed local reference names and bounded aggregate metadata leave this reader.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from uaw_evidence_index import safe_file

ROOT = Path(__file__).resolve().parents[1]
MAX_AGE = dt.timedelta(hours=2)
MAX_BYTES = 2_000_000
SCHEDULED_RECEIPT_PAIRS = (
    ('antigravity-sidecar', 'scheduled'),
    ('windows-task', '--windows'),
)
REFERENCES = {
    'agent-additions': ('docs/kb/SESSION-CLI-QUICKSTART.md',
                        {'agent', 'agents', 'codex', 'devin', 'session', 'routing', '에이전트', '세션', '코덱스'}),
    'meta-display': ('docs/kb/2026-11-13-meta-rayban-display-spec-ssot.md',
                     {'meta', 'display', 'rayban', '메타', '안경'}),
    'hard-to-find-docs': ('docs/kb/daily-document-maintenance.md',
                         {'documentation', 'maintenance', '문서', '정리'}),
    'even-g2-add-agent': ('docs/kb/even-g2-add-agent-signals-ko.md',
                          {'even', 'g2', 'agent', 'glasses', 'add', 'signals', '연결', '안경', '에이전트'}),
}
GUIDE_CHECK_ANCHORS = (
    ('displayChecks', 'meta-display', 'docs/kb/2026-11-13-meta-rayban-display-spec-ssot.md',
     'Meta Ray-Ban Display Spec and Lens Verification SSOT'),
    ('g2SourceChecks', 'even-g2-add-agent', 'docs/kb/even-g2-add-agent-signals-ko.md',
     'Even Realities G2 Add-Agent Signals and 8s Budget SSOT'),
    ('agentChecks', 'agent-additions', 'docs/kb/SESSION-CLI-QUICKSTART.md',
     'Session CLI Quickstart and Agent Routing Guide'),
)
_DOC_GAP_SLUG_RE = re.compile(r'^document-[0-9a-f]{32}$')
_SAFE_DOCS_MD_RE = re.compile(r'^docs/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+\.md$')
_SENSITIVE_PATH_RE = re.compile(r'(?:\.env|secret|token|credential|password|apikey|keypair)', re.I)


def count(value, maximum=10**7):
    return value if type(value) is int and 0 <= value <= maximum else 0


def timestamp(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError('timestamp')
    parsed = dt.datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError('timezone')
    return parsed


def read_bound(path):
    if path.lstat().st_nlink != 1:
        raise ValueError('hardlink')
    with path.open('rb') as stream:
        if os.fstat(stream.fileno()).st_nlink != 1:
            raise ValueError('hardlink')
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('size')
    return raw


def _safe_existing_doc_sha(root_path: Path, anchor: str) -> str | None:
    if (not isinstance(anchor, str)
            or '..' in anchor.split('/')
            or not _SAFE_DOCS_MD_RE.fullmatch(anchor)
            or _SENSITIVE_PATH_RE.search(anchor)):
        return None
    target = root_path / anchor
    if not target.exists() or not safe_file(target, root_path):
        return None
    try:
        raw = target.read_bytes()
    except OSError:
        return None
    if len(raw) > MAX_BYTES:
        return None
    return hashlib.sha256(raw).hexdigest()


def status(root=ROOT, clock=None):
    clock = clock or dt.datetime.now(dt.timezone.utc)
    root_path = Path(root)
    result = {'state': 'missing', 'references': [], 'priorityGaps': [], 'verifiedGuides': [],
              'candidateCount': 0, 'draftCount': 0,
              'modelInference': 'not-observed', 'productValidation': 'not-run', 'coverage': {}}
    latest = root_path / 'var/agy-documentation-loop/runs/latest'
    receipt_path, report_path = latest / 'run-receipt.json', latest / 'result.json'
    if not receipt_path.exists() or not report_path.exists():
        return result
    result['state'] = 'invalid'
    try:
        if not all(safe_file(path, root_path) for path in (receipt_path, report_path)):
            return result
        raw_receipt = read_bound(receipt_path)
        receipt = json.loads(raw_receipt)
        raw = read_bound(report_path)
        report = json.loads(raw)
        if (not isinstance(receipt, dict) or not isinstance(report, dict)
                or read_bound(receipt_path) != raw_receipt or receipt.get('schemaVersion') != 1
                or (receipt.get('source'), receipt.get('mode')) not in SCHEDULED_RECEIPT_PAIRS
                or report.get('schema') != 1
                or receipt.get('resultSha256') != hashlib.sha256(raw).hexdigest()):
            return result
        started, slot = timestamp(receipt['startedAtKst']), timestamp(receipt['slot'])
        kst_slot = slot.astimezone(dt.timezone(dt.timedelta(hours=9)))
        if kst_slot.minute not in (0, 30) or kst_slot.second or kst_slot.microsecond:
            return result
        if not dt.timedelta(0) <= started - slot < dt.timedelta(minutes=30):
            return result
        age = clock - started
        if age < dt.timedelta(minutes=-1):
            return result
        candidates = report['candidates']
        if (not isinstance(candidates, list) or len(candidates) > 24
                or type(receipt.get('candidateCount')) is not int
                or receipt['candidateCount'] != len(candidates)):
            return result
        refs, seen = [], set()
        priority_gaps, seen_gaps = [], set()
        for card in candidates:
            if not isinstance(card, dict):
                return result
            slug = card.get('slug')
            anchor = card.get('anchor')
            if isinstance(slug, str) and slug in REFERENCES and slug not in seen and anchor == REFERENCES[slug][0]:
                seen.add(slug)
                refs.append({'slug': slug, 'anchor': REFERENCES[slug][0], 'status': 'draft',
                             'accuracy': count(card.get('accuracy'), 100),
                             'reproducibility': count(card.get('reproducibility'), 100),
                             'successfulReads': count(card.get('success_sessions'))})
                continue
            if (isinstance(slug, str) and _DOC_GAP_SLUG_RE.fullmatch(slug)
                    and isinstance(anchor, str) and anchor not in seen_gaps):
                anchor_sha = _safe_existing_doc_sha(root_path, anchor)
                if anchor_sha is not None:
                    seen_gaps.add(anchor)
                    priority_gaps.append({
                        'slug': slug,
                        'anchor': anchor,
                        'status': 'draft-gap',
                        'priority': count(card.get('priority'), 10),
                        'attemptSessions': count(card.get('attempt_sessions')),
                        'successfulReads': count(card.get('success_sessions')),
                        'accuracy': count(card.get('accuracy'), 100),
                        'anchorSha256Prefix': anchor_sha[:12],
                    })
        verified_guides = []
        for check_key, g_slug, g_anchor, g_title in GUIDE_CHECK_ANCHORS:
            checks = receipt.get(check_key)
            if isinstance(checks, list) and checks and all(x is True for x in checks):
                anchor_sha = _safe_existing_doc_sha(root_path, g_anchor)
                if anchor_sha is not None:
                    verified_guides.append({
                        'slug': g_slug,
                        'checkKey': check_key,
                        'anchor': g_anchor,
                        'title': g_title,
                        'status': 'verified-guide',
                        'checksPassed': len(checks),
                        'checksTotal': len(checks),
                        'anchorSha256': anchor_sha,
                    })
        coverage = report.get('coverage', {})
        if not isinstance(coverage, dict):
            return result
        result.update(state='fresh' if age <= MAX_AGE else 'stale',
                      observedAt=started.isoformat(), slot=slot.isoformat(),
                      receiptSha256=hashlib.sha256(raw_receipt).hexdigest(),
                      candidateCount=len(candidates), draftCount=len(refs),
                      references=refs, priorityGaps=priority_gaps, verifiedGuides=verified_guides,
                      coverage={out: count(coverage.get(key)) for key, out in (
                          ('selected_sessions', 'selectedSessions'), ('eligible_sessions', 'eligibleSessions'),
                          ('tail_cut_sessions', 'tailCutSessions'), ('unreadable_sessions', 'unreadableSessions'))})
        return result
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return result


def query(text, *, root=ROOT, clock=None, limit=5):
    result = status(root, clock)
    cap = max(0, min(24, limit))
    terms = set(re.findall(r'[a-z0-9]+|[가-힣]+', str(text).lower()))
    if result['state'] != 'fresh':
        result['references'] = []
        result['priorityGaps'] = []
        result['verifiedGuides'] = []
        return result
    result['references'] = [row for row in result['references']
                            if terms & REFERENCES[row['slug']][1]][:cap]
    result['priorityGaps'] = [
        row for row in result.get('priorityGaps', [])
        if terms & set(re.findall(r'[a-z0-9]+|[가-힣]+', row['anchor'].lower()))
    ][:cap]
    result['verifiedGuides'] = [
        row for row in result.get('verifiedGuides', [])
        if (terms & REFERENCES.get(row['slug'], ('', set()))[1])
        or (terms & set(re.findall(r'[a-z0-9]+|[가-힣]+', f"{row['anchor']} {row['title']}".lower())))
    ][:cap]
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Bounded Scheduled Documentation Loop Evidence Reader')
    sub = parser.add_subparsers(dest='cmd')
    p_st = sub.add_parser('status', help='Show latest scheduled documentation loop status')
    p_st.add_argument('--root', default=str(ROOT))
    p_st.add_argument('--json', action='store_true')

    p_q = sub.add_parser('query', help='Query allowlisted fresh documentation references and verified guides')
    p_q.add_argument('--root', default=str(ROOT))
    p_q.add_argument('--ask', required=True)
    p_q.add_argument('--limit', type=int, default=5)
    p_q.add_argument('--json', action='store_true')

    args = parser.parse_args(argv)
    if args.cmd in (None, 'status'):
        root_arg = getattr(args, 'root', str(ROOT))
        res = status(Path(root_arg))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get('state') == 'fresh' else 1
    if args.cmd == 'query':
        res = query(args.ask, root=Path(args.root), limit=args.limit)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get('state') == 'fresh' else 1
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
