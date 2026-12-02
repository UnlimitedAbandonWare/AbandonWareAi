"""Incremental local retrieval of reviewed public evidence, never executable advice.

Envelope hashes establish consistency, not producer authentication. The existing
AutoLearn coordinator remains responsible for native research/reviewer receipts.
This opt-in consumer preserves the product-validation boundary on every result.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile

import uaw_web_evidence as policy

VERSION = 1
CYCLE = re.compile(r'\d{8}(?:[-T_][A-Za-z0-9_-]{1,60})?\Z')
HASH = re.compile(r'[a-f0-9]{64}\Z')
RUN = re.compile(r'[A-Za-z0-9_-]{10,160}\Z')
SOURCE = re.compile(r'https://arxiv\.org/abs/\d{4}\.\d{4,5}(?:v[1-9]\d*)?\Z')
MAX_RECEIPT_BYTES = 2_000_000
FUNCTION_WORDS = frozenset('''a an the and or but if of to in on at by for from with as
    is are was were be been being do does did have has had can could should would
    will may might must not no this that these those it its there here how what
    which who when where why i me my we our you your they their them he she his
    her into onto over under up down out than then so such about through'''.split())


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def safe_file(path: Path, base: Path) -> bool:
    """Reject reparse points throughout the input path before opening a file."""
    path, base = Path(os.path.abspath(path)), Path(os.path.abspath(base))
    try:
        path.relative_to(base)
        current = path
        while True:
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return False
            if current == current.parent:
                break
            current = current.parent
        return path.is_file() and path.stat().st_size <= MAX_RECEIPT_BYTES
    except (OSError, ValueError):
        return False


def validate_envelope(value, cycle):
    """Fail the whole envelope if any provenance binding is malformed."""
    if not isinstance(value, dict) or value.get('cycle') != cycle or not CYCLE.fullmatch(cycle):
        raise ValueError('cycle-unbound')
    rows, reviews = value.get('candidates'), value.get('reviewRunIds')
    if not isinstance(rows, list) or len(rows) > 100 or value.get('sha256') != digest(rows):
        raise ValueError('payload-unbound')
    if not isinstance(reviews, list) or len(reviews) != 2 or len(set(reviews)) != 2:
        raise ValueError('review-pair-unbound')
    if any(not isinstance(run, str) or not RUN.fullmatch(run) for run in reviews):
        raise ValueError('review-id-invalid')
    if value.get('requiresProductValidation') is not True or value.get('productRunOnce') != 'not-run':
        raise ValueError('unsupported-product-status')
    result = []
    for card in rows:
        if not isinstance(card, dict):
            raise ValueError('card-invalid')
        required = ('candidateId', 'topic', 'question', 'claim', 'url', 'observedOn', 'sourceSha256', 'researchRunId', 'reviewRunId')
        if any(not isinstance(card.get(key), str) for key in required):
            raise ValueError('card-fields-invalid')
        if (card['topic'] not in policy.TOPICS and card['topic'] not in policy.LEGACY_TOPICS
                or not SOURCE.fullmatch(card['url']) or not HASH.fullmatch(card['sourceSha256'])
                or not RUN.fullmatch(card['researchRunId']) or card['reviewRunId'] != reviews[1]
                or card['candidateId'] != policy.candidate_id(card['topic'], card['claim'])):
            raise ValueError('card-provenance-unbound')
        observed = date.fromisoformat(card['observedOn'])
        if observed.strftime('%Y%m%d') != cycle[:8]:
            raise ValueError('observation-cycle-unbound')
        if not 20 <= len(card['question']) <= 420 or not 20 <= len(card['claim']) <= 420:
            raise ValueError('card-size-invalid')
        if policy.quality_reason(card['topic'], card['question'], card['claim']):
            raise ValueError('card-quality-invalid')
        clean = {key: card[key] for key in required}
        clean.update(reviewRunIds=list(reviews), cycle=cycle, productValidation='not-run')
        result.append(clean)
    return result


def portable_records(document, pool):
    """Yield approved rows only when each canonical in-pool receipt binds its row."""
    if document["schema"] != 1 or not isinstance(document["records"], list):
        raise ValueError("invalid-dataset")
    pool = Path(pool)
    legacy = Path.home() / "grokbot-tools/auto-reinforce/data/learning-pool"
    by_receipt, seen = {}, set()
    for row in document["records"]:
        path = Path(row["receipt"])
        # The old tools path is the known migration junction.
        if path.is_relative_to(legacy):
            path = pool / path.relative_to(legacy)
        relative = path.relative_to(pool / "candidates")
        if (len(relative.parts) != 3 or not re.fullmatch(r"[0-9a-f]{32}", relative.parts[0])
                or path.name != "reviewed.json" or not safe_file(path, pool)):
            raise ValueError("unsafe-receipt")
        if path not in by_receipt:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
            by_receipt[path] = {item["candidateId"]: item for item in validate_envelope(value, path.parent.name)}
        identity = row["candidateId"]
        approved = by_receipt[path].get(identity)
        if identity in seen or not approved or row != dict(approved, receipt=row["receipt"]):
            raise ValueError("unbound-dataset-row")
        seen.add(identity)
        yield approved


def _read_cache(path):
    if not path.exists() or not safe_file(path, path.parent):
        return {}
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        if (value.get('version') == VERSION and isinstance(value.get('receipts'), dict)
                and value.get('cacheSha256') == digest(value['receipts'])):
            return value
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return {}


def _write_cache(path, value):
    # The target may not exist yet, so check its existing ancestors separately.
    for parent in (path, *path.parents):
        if parent.is_symlink() or (parent.exists() and getattr(parent.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError('index-reparse-path')
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def sync_index(workspace: Path, index_path: Path):
    """Derive rows from authoritative receipts every time; persist only on delta."""
    workspace, index_path = Path(workspace), Path(index_path)
    old = _read_cache(index_path)
    prior = old.get('receipts', {}) if old.get('workspace') == str(workspace.absolute()) else {}
    receipts, reasons = {}, Counter()
    stats = dict(scannedReceipts=0, unchangedReceipts=0, parsedReceipts=0, rejectedReceipts=0,
                 duplicateRows=0, conflictingRows=0, indexedRows=0)
    for path in sorted(workspace.glob('*/reviewed.json')):
        if not CYCLE.fullmatch(path.parent.name):
            continue
        stats['scannedReceipts'] += 1
        if not safe_file(path, workspace):
            stats['rejectedReceipts'] += 1
            reasons['unsafe-path'] += 1
            continue
        key = path.relative_to(workspace).as_posix()
        try:
            raw = path.read_bytes()
            checksum = hashlib.sha256(raw).hexdigest()
            cached = prior.get(key, {})
            if isinstance(cached, dict) and cached.get('sha256') == checksum:
                stats['unchangedReceipts'] += 1
            # An unkeyed cache checksum cannot bind cached rows to this source.
            # Rebuild from the already-read receipt bytes, even on a cache hit.
            stats['parsedReceipts'] += 1
            rows = validate_envelope(json.loads(raw.decode('utf-8-sig')), path.parent.name)
            entry = dict(sha256=checksum, records=rows)
            receipts[key] = entry
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            stats['rejectedReceipts'] += 1
            reasons['invalid-envelope'] += 1
    by_id, conflicts, seen = {}, set(), set()
    for key, entry in receipts.items():
        for original in entry['records']:
            row = dict(original, receipt=key, receiptSha256=entry['sha256'])
            identity = row['candidateId']
            if identity in by_id:
                prior_row = by_id[identity]
                if any(prior_row[field] != row[field] for field in ('claim', 'url', 'sourceSha256')):
                    conflicts.add(identity)
                else:
                    stats['duplicateRows'] += 1
                continue
            by_id[identity] = row
    records = []
    for identity, row in by_id.items():
        if identity in conflicts:
            continue
        fingerprints = policy.fingerprints(row['question'], row['claim'])
        if fingerprints & seen:
            stats['duplicateRows'] += 1
            continue
        seen.update(fingerprints)
        records.append(row)
    stats.update(conflictingRows=len(conflicts), indexedRows=len(records), rejectionCounts=dict(reasons))
    db = dict(version=VERSION, workspace=str(workspace.absolute()), receipts=receipts,
              records=records, cacheSha256=digest(receipts))
    if db != old:
        _write_cache(index_path, db)
    return db, stats


def _tokens(text):
    words = [word for word in re.findall(r'[a-z0-9_.-]{2,}', text.lower())
             if word not in FUNCTION_WORDS]
    for word in re.findall(r'[가-힣]+', text):
        words.extend([word, *(word[i:i + 2] for i in range(len(word) - 1))])
    return words


def search(db, text, k=5):
    rows = db.get('records', [])
    if not rows:
        return []
    docs = [_tokens(row['topic'] + ' ' + row['question'] + ' ' + row['claim']) for row in rows]
    average = sum(map(len, docs)) / len(docs)
    df = Counter(word for tokens in docs for word in set(tokens))
    query, scored = set(_tokens(text)), []
    for row, tokens in zip(rows, docs):
        counts, score = Counter(tokens), 0.0
        for word in query & counts.keys():
            frequency = counts[word]
            score += math.log(1 + (len(docs) - df[word] + .5) / (df[word] + .5)) * frequency * 2.5 / (frequency + 1.5 * (.25 + .75 * len(tokens) / average))
        if score > 0:
            scored.append(dict(row, score=round(score, 6), evidenceKind='reviewed-public-research'))
    return sorted(scored, key=lambda row: (-row['score'], row['candidateId']))[:max(0, min(k, 50))]
