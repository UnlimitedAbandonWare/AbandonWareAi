"""Fresh final-file transport checks for the installed runner, entirely offline."""
import hashlib
import json

from runner_fixture import RunnerCase

FINAL_FAKE = r'''
import fs from 'node:fs';
if (process.argv.includes('--version')) { console.log('offline fixture'); process.exit(0); }
const p=JSON.parse(fs.readFileSync(0,'utf8'));
const i=process.argv.indexOf('--output-last-message');
const file=i<0 ? null : process.argv[i+1];
const text=p.text || JSON.stringify({verdict:'PASS',subject:'fixture',revision:'r1'});
if (file && p.scenario!=='missing') {
  if (p.scenario==='directory') fs.mkdirSync(file);
  else fs.writeFileSync(file,p.scenario==='empty' ? '' : p.scenario==='invalid' ? '{broken' :
    p.scenario==='mismatch' ? '{"verdict":"FAIL"}' : text+'\n');
}
console.log(JSON.stringify({type:'thread.started',thread_id:'fixture-thread'}));
console.log(JSON.stringify({type:'turn.started'}));
const message=()=>console.log(JSON.stringify({type:'item.completed',item:{type:'agent_message',text}}));
if (!['no-message','after-turn'].includes(p.scenario)) message();
console.log(JSON.stringify({type:p.scenario==='failed' ? 'turn.failed' : 'turn.completed'}));
if (p.scenario==='after-turn') message();
'''


class FinalArtifactTests(RunnerCase):
    def setUp(self):
        super().setUp()
        self.fake.write_text(FINAL_FAKE, encoding='utf-8')

    def final_call(self, **payload):
        return self.invoke(extra=('--schema', '{"type":"object"}'), **payload)

    def test_fresh_final_is_separate_and_bound_to_attempt_and_completed_message(self):
        result, directory, meta = self.final_call()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(meta.get('finalFile'), 'final.json')
        final = directory / meta['finalFile']
        self.assertEqual(meta['args'][meta['args'].index('--output-last-message') + 1], str(final))
        self.assertNotEqual(meta['stdoutFile'], meta['finalFile'])
        self.assertEqual(meta['finalBytes'], len(final.read_bytes()))
        self.assertEqual(meta['finalSha256'], hashlib.sha256(final.read_bytes()).hexdigest())
        self.assertEqual(meta['finalStatus'], 'recorded')
        self.assertEqual(meta['finalJsonStatus'], 'valid')
        self.assertIsNone(meta['finalSchemaValidated'], 'Transport recording cannot prove schema or subject')
        self.assertEqual(meta['attemptId'], directory.name)

    def test_missing_final_never_reuses_a_prior_pass(self):
        _, previous, previous_meta = self.final_call()
        before = self.snapshot(previous)
        result, directory, meta = self.final_call(scenario='missing')
        self.assertEqual(result.returncode, 1, 'Missing final must fail the caller boundary')
        self.assertEqual(meta['exit'], 0, 'Original child exit remains diagnostic evidence')
        self.assertEqual(meta.get('finalStatus'), 'missing')
        self.assertNotEqual(previous, directory)
        self.assertFalse((directory / meta['finalFile']).exists())
        self.assertEqual(before, self.snapshot(previous))

    def test_empty_invalid_or_nonregular_final_is_unconfirmed(self):
        for scenario, status in [('empty','empty'), ('invalid','invalid-json'), ('directory','not-regular-file')]:
            with self.subTest(scenario=scenario):
                result, _, meta = self.final_call(scenario=scenario)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(meta.get('finalStatus'), status)

    def test_final_requires_completed_turn_and_matching_message(self):
        for scenario, status in [('failed','unconfirmed-turn'), ('no-message','missing-final-message'),
                                 ('after-turn','unconfirmed-turn'), ('mismatch','message-mismatch')]:
            with self.subTest(scenario=scenario):
                result, _, meta = self.final_call(scenario=scenario)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(meta.get('finalStatus'), status)

    def test_plain_text_final_keeps_json_and_schema_unproven(self):
        result, directory, meta = self.invoke(text='plain fixture answer')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(meta.get('finalFile'), 'final.txt')
        self.assertEqual((directory / meta['finalFile']).read_text().strip(), 'plain fixture answer')
        self.assertEqual(meta['finalStatus'], 'recorded')
        self.assertEqual(meta['finalJsonStatus'], 'not-requested')
        self.assertIsNone(meta['finalSchemaValidated'])
