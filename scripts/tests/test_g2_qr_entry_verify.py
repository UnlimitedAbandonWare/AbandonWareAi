import json, sys, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'))
TASK=ROOT/'data/agent-handoff/codex-autonomy/g2-question-tests-20261105-20eccaea'
EXPECTED=json.loads((TASK/'QR-ENTRY-EXPECTED.json').read_text(encoding='utf-8'))
NEW_HTML=(TASK/'candidate-static/assets/g2-hub/index.html').read_bytes()
NEW_JS=(TASK/'candidate-static/assets/g2-hub/assets/index-DAHcZcLl.js').read_bytes()
OLD_HTML=(ROOT/'data/agent-handoff/codex-autonomy/g2-question-publication-20261105-b73b1ab4/backups/source-hub/index.html').read_bytes()
ENTRY=EXPECTED['launchUrl'].split('#',1)[0]
class EntryTests(unittest.TestCase):
 def verify(self,html=NEW_HTML,js=NEW_JS,decoded=None,entry_status=200,module_type='text/javascript'):
  from g2_qr_entry_verify import verify_entry
  calls=[]
  def reader(url):
   calls.append(url)
   if url==ENTRY:return entry_status,'text/html; charset=utf-8',html
   if url==EXPECTED['moduleUrl']:return 200,module_type,js
   raise AssertionError('Unexpected URL')
  result=verify_entry(EXPECTED,decoded if decoded is not None else EXPECTED['launchUrl'],reader)
  return result,calls
 def test_exact_candidate_entry_and_bundle_match(self):
  result,calls=self.verify();self.assertEqual(result['status'],'MATCH');self.assertEqual(calls,[ENTRY,EXPECTED['moduleUrl']]);self.assertEqual(result['physicalLens'],'NOT_RUN');self.assertEqual(result['qrDecode'],'NOT_RUN_BY_THIS_TOOL')
 def test_staged_new_js_does_not_make_old_entry_pass(self):
  result,calls=self.verify(html=OLD_HTML);self.assertEqual(result['reason'],'ENTRY_BUNDLE_MISMATCH');self.assertEqual(calls,[ENTRY])
 def test_modified_bundle_is_rejected(self):
  result,_=self.verify(js=NEW_JS+b'\n');self.assertEqual(result['reason'],'BUNDLE_HASH_MISMATCH')
 def test_focus_or_secret_fragment_is_rejected_without_read(self):
  secret='SYNTHETIC_NOT_A_REAL_GRANT';result,calls=self.verify(decoded=ENTRY+'#view='+secret);self.assertEqual(result['reason'],'UNSAFE_LAUNCH_URL');self.assertEqual(calls,[]);self.assertNotIn(secret,json.dumps(result))
 def test_redirect_is_rejected_without_next_read(self):
  result,calls=self.verify(entry_status=302);self.assertEqual(result['reason'],'REDIRECT_REJECTED');self.assertEqual(calls,[ENTRY])
 def test_external_module_is_not_requested(self):
  changed=NEW_HTML.replace(b'./assets/index-DAHcZcLl.js',b'https://synthetic-external.invalid/index-DAHcZcLl.js');self.assertNotEqual(changed,NEW_HTML)
  result,calls=self.verify(html=changed);self.assertEqual(result['reason'],'CROSS_ORIGIN_MODULE');self.assertEqual(calls,[ENTRY])
 def test_two_entry_modules_are_rejected(self):
  changed=NEW_HTML.replace(b'</head>',b'<script type="module" src="./assets/index-extra.js"></script></head>')
  result,_=self.verify(html=changed);self.assertEqual(result['reason'],'MODULE_COUNT_MISMATCH')
 def test_wrong_bundle_mime_is_rejected(self):
  result,_=self.verify(module_type='text/html');self.assertEqual(result['reason'],'BUNDLE_CONTENT_TYPE')
 def test_question_form_is_required(self):
  changed=NEW_HTML.replace(b'id="g2-question-form"',b'id="missing-form"');self.assertNotEqual(changed,NEW_HTML)
  result,_=self.verify(html=changed);self.assertEqual(result['reason'],'QUESTION_UI_MISSING')
 def test_changed_html_bytes_are_rejected(self):
  result,_=self.verify(html=NEW_HTML+b'\n');self.assertEqual(result['reason'],'ENTRY_HASH_MISMATCH')
if __name__=='__main__':unittest.main()
