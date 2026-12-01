"""Use actual offline runner receipts at the installed judge consumer boundary."""
import json
import shutil
import subprocess
import re
from pathlib import Path

import jsonschema

from runner_fixture import NODE, ROOT, RunnerCase
from test_run_agent_final import FINAL_FAKE

CONSUMER = ROOT / 'tools/agents/cross-check.mjs'
CONTEXT = {'subject': 'synthetic/scope', 'revision': 'a' * 64, 'attemptId': 'synthetic-current-attempt'}


class FinalConsumerTests(RunnerCase):
    def setUp(self):
        super().setUp()
        self.fake.write_text(FINAL_FAKE + '\nprocess.exit(p.exit || 0);\n', encoding='utf-8')

    def consume(self, change=None, scenario=None, expected=None, mutate=None, child_exit=0):
        final = dict(verdict='PASS', claims=[{'text': 'synthetic', 'evidence': 'fixture:1', 'status': 'verified'}],
                     risks=[], next=[], **CONTEXT)
        if change:
            final.update(change)
        result, directory, meta = self.invoke(extra=('--schema', '{"type":"object"}'),
            text=json.dumps(final), scenario=scenario, exit=child_exit)
        copied = self.base / 'consumer'
        copied.mkdir()
        shutil.copytree(directory, copied / 'judge')
        (copied / 'judge.context.json').write_text(json.dumps(expected or CONTEXT), encoding='utf-8')
        (copied / 'verdict.json').write_text(json.dumps({'cli':'codex', 'scope':CONTEXT['subject'],
            'exits':{'judge':result.returncode}}), encoding='utf-8')
        if mutate:
            mutate(copied / 'judge', meta)
        reextract = subprocess.run([NODE, str(CONSUMER), '--reextract', str(copied)],
            cwd=ROOT, capture_output=True, text=True, timeout=10)
        self.assertEqual(reextract.returncode, 0, reextract.stderr)
        verdict = json.loads((copied / 'verdict.json').read_text())['verdict']
        self.assertTrue(copied.resolve().is_relative_to(self.base.resolve()))
        shutil.rmtree(copied)
        return verdict

    def test_current_completed_final_can_be_consumed_without_jsonl_salvage(self):
        verdict = self.consume()
        self.assertEqual(verdict['verdict'], 'NOT_RUN')
        self.assertEqual(verdict['modelVerdict'], 'PASS')
        self.assertEqual(verdict['transportStatus'], 'verified-final')
        self.assertEqual(verdict['reason'], 'mandatory-acceptance-not-verified')

    def test_failed_or_nonzero_turn_cannot_become_final_pass(self):
        for arguments in ({'scenario':'failed'}, {'child_exit':7}):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.consume(**arguments)['verdict'], 'NOT_RUN')

    def test_missing_or_mutated_final_cannot_be_replaced_by_stdout(self):
        def changed_file(directory, meta):
            (directory / meta['finalFile']).write_text('{"verdict":"PASS"}', encoding='utf-8')
        for arguments in ({'scenario':'missing'}, {'scenario':'empty'}, {'mutate':changed_file}):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.consume(**arguments)['verdict'], 'NOT_RUN')

    def test_schema_types_and_enums_are_checked_locally(self):
        for change in ({'claims':{}}, {'risks':[5]}, {'verdict':'UNKNOWN'}, {'claims':[{'text':'x'}]},
                       {'type':'turn.completed'}, {'next':None}):
            with self.subTest(change=change):
                self.assertEqual(self.consume(change=change)['verdict'], 'NOT_RUN')

    def test_wrong_subject_revision_or_attempt_is_rejected(self):
        for field in ('subject','revision','attemptId'):
            with self.subTest(field=field):
                self.assertEqual(self.consume(change={field:'different'})['verdict'], 'NOT_RUN')
        self.assertEqual(self.consume(expected=dict(CONTEXT, attemptId='new-attempt'))['verdict'], 'NOT_RUN')

    def test_missing_context_or_metadata_never_uses_legacy_stdout(self):
        def missing_meta(directory, meta):
            (directory / 'meta.json').unlink()
            (directory / 'stdout.json').write_text('{"verdict":"PASS"}', encoding='utf-8')
        self.assertEqual(self.consume(mutate=missing_meta)['verdict'], 'NOT_RUN')
        self.assertEqual(self.consume(expected={'subject':'synthetic/scope'})['verdict'], 'NOT_RUN')

    def test_malformed_receipt_is_a_controlled_rejection(self):
        def malformed_meta(directory, meta):
            meta['runDir'] = {'invalid':'type'}
            (directory / 'meta.json').write_text(json.dumps(meta), encoding='utf-8')
        self.assertEqual(self.consume(mutate=malformed_meta)['verdict'], 'NOT_RUN')

    def test_model_pass_cannot_mask_unverified_claims(self):
        for status in ('NOT_RUN','evidence_needed','contradicted'):
            with self.subTest(status=status):
                result = self.consume(change={'claims':[{'text':'synthetic','evidence':'fixture:1','status':status}]})
                self.assertEqual(result['verdict'],'NOT_RUN')
                self.assertEqual(result['modelVerdict'],'PASS')
                self.assertEqual(result['reason'],'pass-with-unverified-claims')

    def test_partial_and_fail_model_expressions_are_preserved(self):
        for verdict in ('PARTIAL','FAIL'):
            with self.subTest(verdict=verdict):
                self.assertEqual(self.consume(change={'verdict':verdict})['verdict'],verdict)

    def test_actual_main_builds_matching_schema_and_unique_bound_attempts(self):
        self.fake.write_text(r'''
import fs from 'node:fs';
if (process.argv.includes('--version')) { console.log('offline fixture'); process.exit(0); }
const prompt=fs.readFileSync(0,'utf8');
const match=/Include these exact fields in addition to the judge fields: (.+)/.exec(prompt);
const text=match ? JSON.stringify({verdict:'PASS',claims:[{text:'synthetic',evidence:'fixture:1',status:'verified'}],
  risks:[],next:[],...JSON.parse(match[1])}) : 'synthetic reviewer output';
const i=process.argv.indexOf('--output-last-message');
if(i>=0) fs.writeFileSync(process.argv[i+1],text);
for(const event of [{type:'thread.started',thread_id:'fixture-thread'}, {type:'turn.started'},
  {type:'item.completed',item:{type:'agent_message',text}}, {type:'turn.completed'}]) console.log(JSON.stringify(event));
''', encoding='utf-8')
        run_dirs = []
        for _ in range(2):
            result = subprocess.run([NODE, str(CONSUMER), 'tests/tools/agents/test_cross_check_final.py', '--cli','codex'],
                cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            match = re.search(r'^\[cross-check\] dir=(.+)$',result.stdout,re.M)
            self.assertIsNotNone(match, result.stdout)
            directory = Path(match[1].strip())
            self.assertTrue(directory.resolve().is_relative_to(self.base.resolve()), 'Respect the existing runs-dir override')
            document = json.loads((directory/'verdict.json').read_text())['verdict']
            self.assertEqual(document['verdict'],'NOT_RUN')
            self.assertEqual(document['modelVerdict'],'PASS')
            schema = json.loads((directory/'judge/schema.json').read_text())
            jsonschema.Draft202012Validator.check_schema(schema)
            payload = {k:document[k] for k in ('verdict','claims','risks','next','subject','revision','attemptId')}
            payload['verdict'] = document['modelVerdict']
            jsonschema.validate(payload,schema)
            context = json.loads((directory/'judge.context.json').read_text())
            for key,value in context.items():
                self.assertEqual(payload[key],value)
            run_dirs.append(directory)
        self.assertNotEqual(*run_dirs)
