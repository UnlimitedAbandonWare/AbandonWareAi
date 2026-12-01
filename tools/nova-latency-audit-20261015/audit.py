"""Read-only Focus log audit. Reuse the repository's existing receipt loader.

No network, subprocess, credentials, server control or fabricated timestamps.
Elapsed server offsets and browser durations remain separate clock domains.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.nova_focus_timeline_receipt import load_rows  # existing parser

IDENTITY = ('serverInstanceHash', 'ownerHash', 'sessionHash', 'requestHash', 'epoch')
MODEL_KEYS = ('focus.request.elapsedMs', 'focus.request.attemptCount',
              'focus.memory.tookMs', 'focus.selection.fallbackCount',
              'focus.search.webRequested', 'focus.search.allowed',
              'focus.search.groundingStatus', 'focus.unknown.webRetry')


def number(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


def known_tag(value, expected):
    return value == expected or (isinstance(value, dict) and value.get('present') is True
        and value.get('len') == len(expected)
        and value.get('hash12') == hashlib.sha256(expected.encode()).hexdigest()[:12])


def delta(end, start):
    return end - start if end is not None and start is not None and end >= start else None


def stats(values):
    values = sorted(v for v in values if v is not None)
    def quantile(q):
        if not values:
            return None
        position = (len(values) - 1) * q
        low = math.floor(position)
        high = math.ceil(position)
        return values[low] + (values[high] - values[low]) * (position - low)
    return dict(n=len(values), min=min(values) if values else None,
                p50=quantile(.5), p95=quantile(.95), max=max(values) if values else None)


def analyze(entries, sample_size=12):
    groups, stages, unjoined = defaultdict(list), Counter(), Counter()
    snapshots, capture_metrics, times = 0, 0, []
    for file, line, row in entries:
        if not isinstance(row, dict) or not str(row.get('stage', '')).startswith('focus_'):
            continue
        stages[row['stage']] += 1
        if number(row.get('observedAtMs')) is not None:
            times.append(row['observedAtMs'])
        if row['stage'] == 'focus_snapshot_accepted':
            snapshots += 1
            capture_metrics += isinstance(row.get('clientCaptureMetrics'), dict)
        if row.get('requestHash') is None:
            continue  # session lifecycle events are not request turns
        if any(row.get(k) is None for k in IDENTITY):
            unjoined['missing_identity_or_epoch'] += 1
            continue
        key = tuple(json.dumps(row[k], sort_keys=True) for k in IDENTITY)
        groups[key].append((file, line, row))

    turns = []
    for key, events in groups.items():
        by_stage = defaultdict(list)
        for file, line, row in events:
            by_stage[row['stage']].append(row)
        unavailable = {}
        warnings = ['duplicate_' + stage for stage, rows in by_stage.items()
                    if len(rows) > 1 and stage != 'focus_model_attempt']
        def one(stage):
            rows = by_stage.get(stage, [])
            return rows[0] if len(rows) == 1 else {}
        def elapsed(stage, field='latencyMs'):
            r = one(stage)
            reason = ('not_observed_or_duplicate' if not r else
                      'clock_not_established' if not known_tag(r.get('clockDomain'), 'server_monotonic') else
                      'elapsed_not_observed' if number(r.get(field)) is None else None)
            if reason:
                unavailable[stage] = reason
                return None
            return number(r.get(field))
        terminal, snapshot = one('focus_terminal'), one('focus_snapshot_accepted')
        start, end = elapsed('focus_generation_started'), elapsed('focus_terminal')
        fv = elapsed('focus_first_visible', 'renderLatencyMs')
        done = elapsed('focus_presentation_done', 'renderLatencyMs')
        metrics = snapshot.get('clientCaptureMetrics') or {}
        ready, held = number(metrics.get('cameraReadyMs')), number(metrics.get('cameraHeldMs'))
        capture_clock = known_tag(snapshot.get('clientCaptureClock'), 'browser_monotonic')
        if not capture_clock or ready is None or held is None:
            unavailable['captureMs'] = 'clock_not_established' if metrics and not capture_clock else 'incomplete_or_missing_capture'
        if number(metrics.get('uploadRoundTripMs')) is None:
            unavailable['uploadMs'] = 'not_persisted'
        if start is not None and end is not None and end < start:
            unavailable['generationMs'] = 'negative_or_reset_offset'
        model = terminal.get('answerModel') or {}
        model = {k: model[k] for k in MODEL_KEYS if k in model and type(model[k]) in (int, float, bool, str)}
        attempts = [r for _, _, r in events if r['stage'] == 'focus_model_attempt']
        observed = [r['observedAtMs'] for _, _, r in events if number(r.get('observedAtMs')) is not None]
        turns.append(dict(
            key=hashlib.sha256('|'.join(key).encode()).hexdigest()[:16],
            periodMs=[min(observed), max(observed)] if observed else [None, None],
            refs=[f'{file}:{line}' for file, line, _ in events],
            outcome=terminal.get('outcome'), reasonCode=terminal.get('reasonCode'),
            confirmedToGenerationMs=start, generationMs=delta(end, start),
            confirmedToTerminalMs=end, answerReadyToFirstVisibleReceiptMs=fv,
            answerReadyToPresentationDoneReceiptMs=done,
            firstVisibleToDoneMs=delta(done, fv),
            captureMs=ready + held if capture_clock and ready is not None and held is not None else None,
            uploadMs=number(metrics.get('uploadRoundTripMs')) if capture_clock else None,
            model=model, modelAttemptsObserved=len(attempts),
            modelFailures=dict(Counter(r.get('reasonCode') for r in attempts if r.get('outcome') == 'failed')),
            physicalDevice='NOT_RUN', e2eMs=None, unavailable=unavailable, warnings=warnings))
    turns.sort(key=lambda t: (t['periodMs'][0] is None, t['periodMs'][0] or 0, t['key']))
    sample = [t for t in turns if t['outcome'] == 'success'][-sample_size:]
    fields = ('confirmedToGenerationMs', 'generationMs', 'confirmedToTerminalMs',
              'answerReadyToFirstVisibleReceiptMs', 'answerReadyToPresentationDoneReceiptMs',
              'firstVisibleToDoneMs', 'captureMs', 'uploadMs')
    return dict(schema='nova-latency-audit-20261015.v1',
        periodMs=[min(times), max(times)] if times else [None, None], stageCounts=dict(stages),
        turnCount=len(turns), outcomes=dict(Counter(t['outcome'] for t in turns)),
        unjoinedRows=sum(unjoined.values()), unjoinedReasons=dict(unjoined),
        snapshotRows=snapshots, snapshotRowsWithCaptureMetrics=capture_metrics,
        sample=dict(policy='latest successful turns by server observedAtMs; all outcomes retained separately',
            requested=sample_size, n=len(sample), keys=[t['key'] for t in sample],
            statsMs={f: stats(t[f] for t in sample) for f in fields}),
        allSuccessfulStatsMs={f: stats(t[f] for t in turns if t['outcome'] == 'success') for f in fields},
        quantileMethod='linear interpolation, index=(n-1)*q',
        clockPolicy='no browser/server sum; no wall-clock difference used as elapsed time',
        firstProviderDeltaMs=None, firstUsefulAnswerMs=None, searchMs=None, transcriptFinalizationMs=None,
        physicalDevice='NOT_RUN', turns=turns)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='+', type=Path)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--sample', type=int, default=12)
    args = parser.parse_args()
    if args.sample <= 0:
        parser.error('--sample must be positive')
    entries, inputs = [], []
    for path in args.files:
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        rows = load_rows(path)
        # NDJSON inventory has one nonempty JSON object per line. Reject other
        # shapes here so references never imply wrong physical line numbers.
        lines = path.read_text(encoding='utf-8-sig').splitlines()
        if len(rows) != len(lines) or any(not line.strip().startswith('{') for line in lines):
            parser.error('audit CLI requires one JSON object per physical line')
        after = hashlib.sha256(path.read_bytes()).hexdigest()
        if before != after:
            parser.error('input changed during read; retry a stable snapshot')
        entries.extend((path.as_posix(), i, r) for i, r in enumerate(rows, 1))
        inputs.append(dict(path=path.as_posix(), sha256=after, rows=len(rows), unchangedDuringRead=True))
    result = analyze(entries, args.sample)
    result.update(inputs=inputs, generatedAtUtc=datetime.now(timezone.utc).isoformat())
    text = json.dumps(result, indent=2, ensure_ascii=True) + '\n'
    if args.out:
        if args.out.resolve().parent != Path(__file__).resolve().parent:
            parser.error('--out must stay in the isolated audit directory')
        args.out.write_text(text, encoding='utf-8')
    else:
        print(text, end='')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
