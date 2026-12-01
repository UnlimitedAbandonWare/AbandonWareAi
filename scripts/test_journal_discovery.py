"""Latest journal selection and real I/O budgets; no live sessions or network."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

# [WHY 2026-10-25] `python -B -m unittest scripts.<name>` from the repo root
# [WHY 2026-10-25] loads this file as a namespace-package member, so scripts/
# [WHY 2026-10-25] never lands on sys.path; insert the script dir and repo root
# [WHY 2026-10-25] from __file__ so sibling and scripts.* imports resolve under
# [WHY 2026-10-25] every documented invocation (04a006d9 wave5 pattern).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import codex_parallel_lib as lib
import codex_work_checkpoint as ck


class JournalDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)

    def write(self,name,updated='2026-10-24T06:00:00Z',status='closed',body=''):
        p=self.root/lib.JOURNAL_BASE/name/'journal.json'
        p.parent.mkdir(parents=True)
        ck.write_json(p,{'schemaVersion':lib.JOURNAL_SCHEMA,'taskId':name,'agent':'fixture',
            'purpose':'synthetic discovery','plannedScope':[],'status':status,'result':None,
            'startedAtUtc':updated,'updatedAtUtc':updated,'endedAtUtc':None,
            'events':[{'at':updated,'kind':'info','text':body}] if body else []})
        return p

    def select(self,limit,active=False,stats=None):
        fn=getattr(lib,'recent_journals',None)
        self.assertTrue(callable(fn),'shared bounded selector must be available to writer owner')
        return list(fn(self.root,limit,active_only=active,diagnostics=stats))

    def test_existing_512_consumer_discovers_latest_task_after_old_names(self):
        for i in range(512):self.write(f'a-old-{i:03d}')
        self.write('z-current',updated='2026-10-24T07:00:00Z',status='in_progress')
        rows=list(lib.iter_journals(self.root))
        self.assertIn('z-current',[x['taskId'] for x in rows])
        self.assertLessEqual(len(rows),512)

    def test_content_recency_wins_over_name_and_reversed_filesystem_mtime(self):
        old=self.write('a-old',updated='2026-10-24T06:00:00Z')
        new=self.write('z-current',updated='2026-10-24T07:00:00Z')
        os.utime(old,(2000000000,2000000000))
        os.utime(new,(1,1))
        rows=self.select(1)
        self.assertEqual(['z-current'],[x['taskId'] for x in rows])

    def test_active_filter_precedes_result_limit(self):
        for i in range(6):self.write(f'a-new-closed-{i}',updated='2027-01-01T00:00:00Z')
        self.write('z-current-active',status='in_progress')
        rows=self.select(1,active=True)
        self.assertEqual(['z-current-active'],[x['taskId'] for x in rows])

    def test_timezone_offsets_are_compared_as_instants(self):
        self.write('a-lexically-later',updated='2026-10-24T08:00:00+02:00')
        self.write('z-actually-later',updated='2026-10-24T06:30:00Z')
        self.assertEqual(['z-actually-later'],[x['taskId'] for x in self.select(1)])

    def test_large_event_bodies_have_bounded_metadata_and_payload_reads(self):
        fn=getattr(lib,'recent_journals',None)
        self.assertTrue(callable(fn))
        for i in range(12):self.write(f'a-closed-{i:02d}',body='background '*12000)
        self.write('z-active',updated='2026-10-24T07:00:00Z',status='in_progress',body='current '*12000)
        opened=Path.open
        io={'metadataBytes':0,'payloadReads':0}
        class Reader:
            def __init__(self,f):self.f=f
            def __enter__(self):self.f.__enter__();return self
            def __exit__(self,*args):return self.f.__exit__(*args)
            def __getattr__(self,name):return getattr(self.f,name)
            def readline(self,*args):
                data=self.f.readline(*args);io['metadataBytes']+=len(data);return data
            def read(self,*args):
                io['payloadReads']+=1;return self.f.read(*args)
        def tracked(path,*args,**kwargs):return Reader(opened(path,*args,**kwargs))
        stats={}
        with patch.object(Path,'open',tracked):rows=list(fn(self.root,2,active_only=True,diagnostics=stats))
        self.assertEqual(['z-active'],[x['taskId'] for x in rows])
        self.assertEqual(1,io['payloadReads'])
        self.assertLess(io['metadataBytes'],13*4096)
        self.assertEqual(13,stats['scanned'])
        self.assertLessEqual(stats['payload_reads'],2)

    def test_denied_metadata_is_not_retried_as_full_payload(self):
        fn=getattr(lib,'recent_journals',None)
        self.assertTrue(callable(fn))
        denied=self.write('z-denied',updated='2027-01-01T00:00:00Z')
        self.write('a-readable')
        opened=Path.open
        reads=[]
        def tracked(path,*args,**kwargs):
            reads.append(path)
            if path==denied:raise PermissionError('synthetic denied read')
            return opened(path,*args,**kwargs)
        stats={}
        with patch.object(Path,'open',tracked):rows=list(fn(self.root,2,diagnostics=stats))
        self.assertEqual(['a-readable'],[x['taskId'] for x in rows])
        self.assertEqual(1,reads.count(denied))
        self.assertGreaterEqual(stats['metadata_errors'],1)

    def test_oversize_metadata_is_explicitly_diagnosed_without_payload_read(self):
        fn=getattr(lib,'recent_journals',None)
        self.assertTrue(callable(fn))
        p=self.write('z-oversize')
        doc=json.loads(p.read_text('utf-8'));doc['purpose']='large metadata '*4000;ck.write_json(p,doc)
        self.write('a-readable')
        stats={}
        rows=list(fn(self.root,2,diagnostics=stats))
        self.assertEqual(['a-readable'],[x['taskId'] for x in rows])
        self.assertGreaterEqual(stats['metadata_errors'],1)
        self.assertEqual(1,stats['payload_reads'])

    def test_events_cannot_spoof_top_level_updated_time(self):
        self.write('a-old',body='"updatedAtUtc": "2099-01-01T00:00:00Z"')
        self.write('z-current',updated='2026-10-24T07:00:00Z')
        self.assertEqual(['z-current'],[x['taskId'] for x in self.select(1)])


if __name__=='__main__':unittest.main()
