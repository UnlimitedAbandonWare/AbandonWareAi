"""Targeted tests for model_default_probe --focus (no network, no DB, no writes outside tmp).
Run: python -B scripts\test_model_default_probe_focus.py -v   (targeted only)"""
import json, os, pathlib, sys, tempfile, time, types, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import model_default_probe as s

CAT = [{'id': 'llmrouter.openai-economy', 'selectable': False, 'reason': 'route_not_allowlisted'},
       {'id': 'chatgpt-oauth:gpt-5.6-luna', 'selectable': True},
       {'id': 'llmrouter.gemini-cue', 'selectable': True}]
EVENTS = [{'tsMs': 1791535241467, 'data': {'stage': 'focus_terminal', 'outcome': 'error', 'reasonCode': 'provider_not_configured',
           'ownerHash': 'hash:33d5f21b86f3', 'exceptionClass': 'ModelSelectionException', 'latencyMs': 22,
           'answerModel': {'focus.selection.fallbackReason': 'provider_not_configured'}}},
          {'tsMs': 1791535241000, 'data': {'stage': 'focus_model_attempt'}}]
def prof(model, mode='FIXED'):
    sj = json.dumps({'answerSelection': {'mode': mode, 'modelId': model, 'routing': {'executionTarget': 'API_ONLY',
                     'fallbackAllowed': False, 'effectiveFallbackAllowed': False}}, 'reasoningPreset': 'STANDARD',
                     # WHY(2026-10-25): staged-blob 시크릿 스캔(conditional_local_git openai-sk,
                     #   sk-[A-Za-z0-9]{20,})이 리터럴 자격증명 바이트를 못 보게 카나리를 연결로
                     #   구성 — test_log_redact.py 관례, 런타임 값은 동일.
                     'apiKey': 'sk-' + 'THISSHOULDNEVERPRINT123456'})
    return lambda: (0, json.dumps({'ok': True, 'via': 'live-http', 'columns': ['OWNER_HASH', 'SETTINGS_VERSION', 'SETTINGS_JSON'],
                                   'rows': [['33d5f21b86f3', 6, sj], ['c05091bcd646', 3, '{}']]}))
def http(url):
    if url.endswith('/api/chat/models'): return CAT
    if 'debug/events' in url: return EVENTS
    raise OSError('unexpected ' + url)
A = types.SimpleNamespace(base='http://x', owner_hash='', paths=[], static_prefix='main/resources/static/')

class Resolve(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = pathlib.Path(self.tmp.name)
        js = self.root / s.PRESET_JS; js.parent.mkdir(parents=True)
        js.write_text("const order=[/openai-economy/i,/luna/i];\n", encoding='utf-8')
        os.utime(js, (time.time() - 7200, time.time() - 7200))
        self.log = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(time.time() - 3600)) + ' [DEV-RELOAD] Spring restart -> start_rag_stack'
    def tearDown(self): self.tmp.cleanup()

    def test_live_failure_tuple_is_model_not_selectable(self):
        out, code = s.resolve(A, self.root, http=http, profile_runner=prof('llmrouter.openai-economy'), log_text=self.log)
        self.assertEqual(out['verdicts'][0], 'MODEL_NOT_SELECTABLE'); self.assertEqual(code, 1)
        self.assertIn('DEFAULT_SHADOWED_BY_PROFILE', out['verdicts']); self.assertIn('PRESET_WRITER_RISK', out['verdicts'])
        self.assertEqual(out['ownerHash'], '33d5f21b86f3')  # auto-picked from latest focus_terminal
        self.assertEqual(out['recentFocusTerminals'][0]['reasonCode'], 'provider_not_configured')
        self.assertNotIn('sk-THIS', json.dumps(out))     # settings_json reduced, no secrets

    def test_selectable_fixed_is_info_only(self):
        (self.root / s.PRESET_JS).write_text("const order=[/luna/i,/openai-economy/i];\n", encoding='utf-8')
        os.utime(self.root / s.PRESET_JS, (time.time() - 7200, time.time() - 7200))
        out, code = s.resolve(A, self.root, http=http, profile_runner=prof('chatgpt-oauth:gpt-5.6-luna'), log_text=self.log)
        self.assertEqual(out['verdicts'], ['DEFAULT_SHADOWED_BY_PROFILE']); self.assertEqual(code, 0)

    def test_new_preset_line_selectable_first_is_clean(self):
        js = self.root / s.PRESET_JS
        js.write_text("presetModel([/^chatgpt-oauth:gpt-5\\.6-luna$/i,/^chatgpt-oauth:.*luna/i])\n", encoding='utf-8')
        os.utime(js, (time.time() - 7200, time.time() - 7200))
        out, code = s.resolve(A, self.root, http=http, profile_runner=prof('chatgpt-oauth:gpt-5.6-luna'), log_text=self.log)
        self.assertEqual(len(out['presetWriter']['lists']), 1); self.assertNotIn('PRESET_WRITER_RISK', out['verdicts'])

    def test_source_newer_than_restart_is_stale_runtime(self):
        yml = self.root / 'main/resources/application-meta-display.yml'; yml.write_text('x: 1', encoding='utf-8')
        out, code = s.resolve(A, self.root, http=http, profile_runner=prof('chatgpt-oauth:gpt-5.6-luna'), log_text=self.log)
        self.assertIn('STALE_RUNTIME', out['verdicts']); self.assertEqual(code, 1)

    def test_profile_unread_and_server_down(self):
        out, code = s.resolve(A, self.root, http=http, profile_runner=lambda: (1, 'not json'), log_text=self.log)
        self.assertIn('PROFILE_UNREAD', out['verdicts'])
        def down(url): raise OSError('refused')
        out, code = s.resolve(A, self.root, http=down, profile_runner=prof('x'), log_text='')
        self.assertEqual((out['verdicts'], code), (['SERVER_UNREACHABLE'], 2))

    def test_old_probe_functions_intact(self):
        self.assertTrue(callable(s.static_chain) and callable(s.server_probe))

    def test_catalog_check_helper(self):
        rows, bad = s.check_models(['llmrouter.openai-economy'], s.catalog_index(CAT))
        self.assertEqual((rows[0]['selectable'], bad), (False, 1))

if __name__ == '__main__': unittest.main()
