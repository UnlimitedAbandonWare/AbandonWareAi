"""Read the current Antigravity draft manifest without admitting training data.

Hashes establish snapshot consistency, not producer authentication or quality.
Only fixed local reference names and bounded aggregate metadata leave this reader.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re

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
}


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


def status(root=ROOT, clock=None):
    clock = clock or dt.datetime.now(dt.timezone.utc)
    result = {'state': 'missing', 'references': [], 'candidateCount': 0, 'draftCount': 0,
              'modelInference': 'not-observed', 'productValidation': 'not-run', 'coverage': {}}
    latest = Path(root) / 'var/agy-documentation-loop/runs/latest'
    receipt_path, report_path = latest / 'run-receipt.json', latest / 'result.json'
    if not receipt_path.exists() or not report_path.exists():
        return result
    result['state'] = 'invalid'
    try:
        if not all(safe_file(path, Path(root)) for path in (receipt_path, report_path)):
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
        for card in candidates:
            if not isinstance(card, dict):
                return result
            slug = card.get('slug')
            if (not isinstance(slug, str) or slug not in REFERENCES or slug in seen
                    or card.get('anchor') != REFERENCES[slug][0]):
                continue
            seen.add(slug)
            refs.append({'slug': slug, 'anchor': REFERENCES[slug][0], 'status': 'draft',
                         'accuracy': count(card.get('accuracy'), 100),
                         'reproducibility': count(card.get('reproducibility'), 100),
                         'successfulReads': count(card.get('success_sessions'))})
        coverage = report.get('coverage', {})
        if not isinstance(coverage, dict):
            return result
        result.update(state='fresh' if age <= MAX_AGE else 'stale',
                      observedAt=started.isoformat(), slot=slot.isoformat(),
                      receiptSha256=hashlib.sha256(raw_receipt).hexdigest(),
                      candidateCount=len(candidates), draftCount=len(refs), references=refs,
                      coverage={out: count(coverage.get(key)) for key, out in (
                          ('selected_sessions', 'selectedSessions'), ('eligible_sessions', 'eligibleSessions'),
                          ('tail_cut_sessions', 'tailCutSessions'), ('unreadable_sessions', 'unreadableSessions'))})
        return result
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return result


def query(text, *, root=ROOT, clock=None, limit=5):
    result = status(root, clock)
    terms = set(re.findall(r'[a-z0-9]+|[가-힣]+', str(text).lower()))
    result['references'] = ([row for row in result['references']
                             if terms & REFERENCES[row['slug']][1]][:max(0, min(24, limit))]
                            if result['state'] == 'fresh' else [])
    return result
