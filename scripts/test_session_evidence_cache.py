"""Regression tests for retained aggregate evidence and exact comparisons."""

import json
import os
import pytest

import agy_desktop_session_patterns as agy
import codex_session_friction as codex
from session_evidence_cache import AnalysisCache, compare_reports


def test_resume_after_interruption_and_refresh_only_changed_files(tmp_path):
    files = [tmp_path / name for name in ('private-first.jsonl', 'private-second.jsonl')]
    for path in files:
        path.write_bytes(b'PRIVATE_CONTENT\n')

    def scan(path):
        return {'bytes': len(path.read_bytes()), 'calls': 1}

    def batch(collect, limit=1024):
        cache = AnalysisCache(tmp_path / 'cache', 'test', 'revision', limit)
        rows = [cache.collect(path, path.stat(), collect) for path in files]
        return rows, cache.report()

    def interrupted(path):
        if path == files[1]:
            raise KeyboardInterrupt
        return scan(path)

    with pytest.raises(KeyboardInterrupt):
        batch(interrupted)
    baseline, resumed = batch(scan)
    assert (resumed['parsedFiles'], resumed['reusedFiles']) == (1, 1)
    assert batch(scan)[0] == baseline
    assert batch(scan)[1]['parsedFiles'] == 0
    assert batch(scan, limit=512)[1]['parsedFiles'] == 2
    files[0].write_bytes(b'PRIVATE_CONTENT\nAPPENDED\n')
    changed, counters = batch(scan)
    assert (counters['parsedFiles'], counters['reusedFiles']) == (1, 1)
    assert changed[0]['bytes'] > baseline[0]['bytes']
    assert changed[1] == baseline[1]
    assert counters['inputSha256'] != resumed['inputSha256']
    for cached in (tmp_path / 'cache').rglob('*.json'):
        assert 'PRIVATE' not in cached.read_text() and 'private-' not in cached.read_text()
        cached.write_text('{')
    assert batch(scan)[1]['parsedFiles'] == 2


def test_same_size_rewrite_with_original_mtime_invalidates_cache(tmp_path):
    path = tmp_path / 'sample.jsonl'
    path.write_bytes(b'0\n')
    stat = path.stat()

    def read(file):
        return {'calls': int(file.read_bytes()), 'bytes': 2}

    def run():
        cache = AnalysisCache(tmp_path / 'cache', 'test', 'revision', 1024)
        return cache.collect(path, path.stat(), read), cache.report()

    assert run()[0]['calls'] == 0
    assert run()[1]['reusedFiles'] == 1
    path.write_bytes(b'1\n')
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    row, report = run()
    assert row['calls'] == 1
    assert report['parsedFiles'] == 1


def test_cold_and_warm_codex_reports_measure_same_parsed_evidence(tmp_path, capsys):
    path = tmp_path / f'rollout-{codex.date.today().isoformat()}T00-00-00-private.jsonl'
    row = {'type': 'event_msg', 'payload': {'type': 'item_completed', 'turn_id': 'PRIVATE_TURN',
        'item': {'id': 'call-1', 'type': 'CommandExecution', 'status': 'completed',
                 'command': ['python', 'scripts/private-name.py'], 'stdout': 'PRIVATE_CONTENT'}}}
    unknown = {'type': 'event_msg', 'payload': {'type': 'item_completed', 'turn_id': 'PRIVATE_TURN',
        'item': {'id': 'call-2', 'type': 'McpToolCall', 'status': 'unknown'}}}
    path.write_text(''.join(json.dumps(record) + '\n' for record in (row, row, unknown)), encoding='utf-8')
    cache_dir = tmp_path / 'cache'
    args = ['--sessions-dir', str(tmp_path), '--tool-summary']
    assert codex.main(args) == 0
    baseline = json.loads(capsys.readouterr().out)
    args += ['--cache-dir', str(cache_dir)]
    assert codex.main(args) == 0
    capsys.readouterr()
    assert codex.main(args) == 0
    warm = json.loads(capsys.readouterr().out)
    assert warm['commands'] == 1
    assert warm['diagnostics']['duplicate_completed_items'] == 1
    assert warm['toolOutcomes'] == {'observed': 2, 'succeeded': 1, 'failed': 0, 'neutral': 0,
                                    'unresolved': 1, 'decided': 1, 'successRate': 1, 'failureRate': 0}
    assert compare_reports(baseline, warm)['status'] == 'matching'
    assert warm['analysisExecution']['reusedFiles'] == 1
    assert warm['analysisExecution']['physicalLogBytesRead'] == 0
    serialized = ''.join(p.read_text() for p in cache_dir.rglob('*.json'))
    assert 'PRIVATE' not in serialized and 'private-name' not in serialized


def test_antigravity_cache_keeps_registered_scope(tmp_path, monkeypatch):
    monkeypatch.setattr(agy.Path, 'home', classmethod(lambda cls: tmp_path))
    marks = tmp_path / 'marks'
    marks.mkdir()
    conversation = '00000000-0000-0000-0000-000000000001'
    path = tmp_path / agy.BRAIN_PATH / conversation / agy.TRANSCRIPT_PATH
    path.parent.mkdir(parents=True)
    rows = [
        {'type': 'USER_INPUT', 'content': 'PRIVATE_CONTENT'},
        {'type': 'PLANNER_RESPONSE', 'source': 'MODEL', 'step_index': 1,
         'tool_calls': [{'name': 'run_command'}, {'name': 'read_file'}]},
        {'type': 'GENERIC', 'source': 'MODEL', 'step_index': 2, 'status': 'RUNNING'},
        {'type': 'GENERIC', 'source': 'MODEL', 'step_index': 3, 'status': 'ERROR'},
    ]
    path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    cached = tmp_path / 'cache'
    assert agy.aggregate(marks, 7, 24, 1024, cache_dir=cached)['read'] == 0
    (marks / f'{conversation}.mark').touch()
    before = agy.aggregate(marks, 7, 24, 1024)
    agy.aggregate(marks, 7, 24, 1024, cache_dir=cached)
    after = agy.aggregate(marks, 7, 24, 1024, cache_dir=cached)
    assert after['user_steps'] == after['analysisExecution']['reusedFiles'] == 1
    assert after['toolOutcomes']['unresolved'] == after['toolOutcomes']['failed'] == 1
    assert after['toolOutcomes']['decided'] == after['toolOutcomes']['failureRate'] == 1
    assert compare_reports(before, after)['status'] == 'matching'
    (marks / f'{conversation}.mark').unlink()
    gone = agy.aggregate(marks, 7, 24, 1024, cache_dir=cached)
    assert gone['user_steps'] == gone['analysisExecution']['reusedFiles'] == 0
    assert compare_reports(before, gone)['status'] == 'incomparable'


