"""Synthetic, offline contracts for the operational failure loop."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

# [WHY 2026-10-25] `python -B -m unittest <path>` from the repo root imports
# [WHY 2026-10-25] this file as a namespace-package member, so the test's own
# [WHY 2026-10-25] directory never lands on sys.path; insert it and the repo
# [WHY 2026-10-25] root from __file__ so the imports below work under every
# [WHY 2026-10-25] documented invocation (04a006d9 wave5 convention).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root
sys.path.insert(0, str(Path(__file__).resolve().parent))      # sibling modules

from selfimprove.collect import collect, extract
from selfimprove.classify import classify, catalog
from selfimprove.prescribe import prescribe
from selfimprove.verdict import adjudicate, verdict
from selfimprove.measure import measure

NOW = datetime(2026, 10, 11, 3, tzinfo=timezone.utc)


def record(text, code=1, ts=NOW):
    return {"timestamp": ts.isoformat(), "type": "event_msg", "payload": {
        "type": "item_completed", "item": {"type": "CommandExecution",
        "command": ["python", "scripts/example.py", "private argument"],
        "exit_code": code, "status": "failed" if code else "completed",
        "stdout": text, "stderr": "", "duration": {"secs": 1}}}}


class LoopTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.out = self.root / "var/selfimprove"
        self.sessions = self.root / "sessions"
        self.sessions.mkdir()

    def event(self, kind="ENC_WINDOWS_OUTPUT", session="s1"):
        return {"id": session + kind, "ts": NOW.isoformat(), "session": session,
                "type_id": kind, "source_file": "sessions/fixture.jsonl", "line": 1,
                "command": "scripts/example.py", "exit_code": 1, "phase": "tool",
                "error_text": kind, "elapsed_ms": 1000}

    def write_session(self, rows, append=False):
        path = self.sessions / "fixture.jsonl"
        with path.open("a" if append else "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")
        return path

    def test_extraction_omits_prompt_and_arguments(self):
        marker = "private-dialogue-example"
        row = record("UnicodeEncodeError: cp949 " + marker)
        row["payload"]["item"]["command"].append(marker)
        event = extract(row, "sessions/a.jsonl", 7)
        self.assertNotIn(marker, json.dumps(event))
        self.assertNotIn("private argument", json.dumps(event))
        self.assertEqual(event["line"], 7)
        self.assertEqual(event["type_id"], "ENC_WINDOWS_OUTPUT")
        self.assertIsNone(extract({"type": "response_item", "payload": {
            "type": "message", "role": "user", "content": marker}}, "s", 1))

    def test_successful_output_mention_is_not_failure(self):
        self.assertIsNone(extract(record("test handles backend_unavailable", 0), "s", 1))

    def test_existing_push_board_projects_stored_verdict_without_writes(self):
        board = Path('C:/Users/nninn/grokbot-tools/codex-push/push_board.py')
        snapshot = self.out/'verdict.json'
        self.out.mkdir(parents=True)
        data = {"session_count":1,"contradictions":1,"partial":False,"unreadable":0,
                "acceptance":{"A1":{"NOT_RUN":1}},"sessions":[{
                "session":"data/agent-handoff/codex-self-improve-20261011",
                "acceptance":{"A1":"NOT_RUN","A2":"FAIL"},"runs":[],"contradictions":["synthetic"]}],
                "private_prose":"private-dialogue-example"}
        snapshot.write_text(json.dumps(data),encoding='utf-8')
        before = {p.relative_to(self.root).as_posix():p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        # [WHY 2026-10-25] the board subprocess must import scripts.* from THIS
        # [WHY 2026-10-25] repo (ambient PYTHONPATH empty -> ModuleNotFoundError
        # [WHY 2026-10-25] exit 1; a foreign value could bind a different tree)
        # [WHY 2026-10-25] and must see an empty session home so a real
        # [WHY 2026-10-25] ~/.codex stall cannot append BROADCAST.md inside the
        # [WHY 2026-10-25] no-write snapshot window.
        env = dict(os.environ, USERPROFILE=str(self.root), HOME=str(self.root))
        env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1]) + os.pathsep + env.get('PYTHONPATH', '')
        p = subprocess.run([sys.executable,'-B',str(board),'--json'],cwd=self.root,
                           env=env,capture_output=True,timeout=10)
        self.assertEqual(p.returncode,0,p.stderr.decode('utf-8'))
        result = json.loads(p.stdout.decode('utf-8'))
        self.assertEqual(result['selfimprove']['status'],'OBSERVED')
        self.assertEqual(result['selfimprove']['contradictions'],1)
        own = next(row for row in result['rows'] if row['brief']=='A self-improve')
        self.assertEqual(own['verdict'],{'A1':'NOT_RUN','A2':'FAIL'})
        self.assertNotIn('private-dialogue',p.stdout.decode('utf-8'))
        self.assertNotIn('per_session',result['selfimprove'])
        self.assertEqual(before,{p.relative_to(self.root).as_posix():p.read_bytes()
                                 for p in self.root.rglob('*') if p.is_file()})
        snapshot.write_text('{',encoding='utf-8')
        p = subprocess.run([sys.executable,'-B',str(board),'--json'],cwd=self.root,
                           env=env,capture_output=True,timeout=10)
        self.assertEqual(json.loads(p.stdout.decode('utf-8'))['selfimprove']['status'],'WARN')

    def test_script_shaped_private_argument_is_not_exported(self):
        row = record("UnicodeEncodeError cp949")
        row["payload"]["item"]["command"].append("private query scripts/private-note.py")
        self.assertNotIn("private-note", json.dumps(extract(row,"s",1)))

    def test_python_flags_preserve_only_invoked_script(self):
        row = record("unknown synthetic failure")
        row["payload"]["item"]["command"] = ["python", "-B", "-u", "scripts/example.py",
                                                   "private query scripts/private-note.py"]
        event = extract(row,"s",1)
        self.assertEqual(event["command"],"python scripts/example.py")
        self.assertNotIn("private-note",json.dumps(event))
        row["payload"]["item"]["command"] = ["python","-c","print('scripts/private-note.py')"]
        self.assertEqual(extract(row,"s",1)["command"],"python")

    def test_shell_command_preserves_invocation_but_not_quoted_prose(self):
        row = record("unknown synthetic failure")
        row["payload"]["item"]["command"] = ["pwsh.exe","-NoProfile","-Command",
            'python -B "scripts/example.py" "private query scripts/private-note.py"']
        event = extract(row,"s",1)
        self.assertEqual(event["command"],"pwsh.exe -> python scripts/example.py")
        self.assertNotIn("private-note",json.dumps(event))
        for text in ['Write-Output "python scripts/private-note.py"',
                     '"python scripts/private-note.py"',
                     "python -c 'scripts/private-note.py'",
                     'python -B scripts/../../private-note.py']:
            row["payload"]["item"]["command"][-1] = text
            self.assertEqual(extract(row,"s",1)["command"],"pwsh.exe")

    def test_native_function_output(self):
        row = {"timestamp": NOW.isoformat(), "type": "response_item", "payload": {
            "type": "custom_tool_call_output", "call_id": "c1", "output":
            "Script failed\nOutput:\nUnicodeEncodeError cp949"}}
        self.assertEqual(extract(row, "s", 1)["type_id"], "ENC_WINDOWS_OUTPUT")

    def llm_rows(self):
        rows = [self.event('UNCLASSIFIED', s) for s in ('s1', 's2')]
        for row in rows:
            row['command'] = 'python scripts/example.py'
            row['error_text'] = 'private-dialogue-example'
        return rows

    def test_enabled_llm_missing_key_fails_soft_without_outbound(self):
        from selfimprove import classify as module
        with patch.dict(os.environ, {}, clear=True), patch('apikit.common.http_request') as http:
            result = module.assist_unknown(self.llm_rows(), self.out, enabled=True)
        self.assertEqual(result['reason'], 'missing_key')
        self.assertEqual(result['llm_calls'], 0)
        http.assert_not_called()

    def test_llm_candidate_is_promoted_only_on_next_run(self):
        from selfimprove import classify as module
        def reply(method, url, headers=None, body=None, timeout=None):
            request = json.loads(body)
            self.assertFalse(request['store'])
            self.assertNotIn('private-dialogue-example', request['input'])
            self.assertNotIn('source_file', request['input'])
            self.assertIn('LLM_[A-Z][A-Z0-9_]{2,27}',json.loads(request['input'])['instruction'])
            signature = json.loads(request['input'])['signatures'][0]['id']
            return {'status':200, 'text':json.dumps({'status':'completed', 'output':[
                {'type':'message','content':[{'type':'output_text','text':json.dumps({
                    'candidates':[{'id':signature,'type_id':'LLM_HELPER_FAILURE'}]})}]}]})}
        env = {'OPENAI_API_KEY':'fixture-'+('a'*32), 'AWX_APIKIT_OPENAI_MODEL':'synthetic-model'}
        with patch.dict(os.environ, env, clear=True), patch('apikit.common.http_request', side_effect=reply) as http:
            first = module.assist_unknown(self.llm_rows(), self.out, enabled=True)
            second = module.assist_unknown(self.llm_rows(), self.out, enabled=True)
        self.assertEqual(first['rows'][0]['type_id'], 'UNCLASSIFIED')
        self.assertEqual(first['llm_calls'], 1)
        self.assertEqual(second['rows'][0]['type_id'], 'LLM_HELPER_FAILURE')
        self.assertEqual(second['rows'][0]['classification_origin'], 'llm_candidate_rule')
        self.assertEqual(second['llm_calls'], 0)
        self.assertEqual(http.call_count, 1)
        self.assertNotIn('private-dialogue-example', (self.out/'llm-state.json').read_text())

    def test_llm_auth_rate_limit_and_invalid_output_are_not_retried(self):
        from selfimprove import classify as module
        for status in (401, 403, 429, 200):
            out = self.out/str(status)
            with patch.dict(os.environ, {'OPENAI_API_KEY':'fixture-'+('a'*32),
                    'AWX_APIKIT_OPENAI_MODEL':'synthetic-model'}, clear=True), patch(
                    'apikit.common.http_request', return_value={'status':status,
                    'text':'private-dialogue-example'}) as http:
                first = module.assist_unknown(self.llm_rows(), out, enabled=True)
                second = module.assist_unknown(self.llm_rows(), out, enabled=True)
            self.assertTrue(first['unavailable'])
            self.assertEqual(second['llm_calls'], 0)
            self.assertEqual(http.call_count, 1)
            self.assertNotIn('private-dialogue-example', (out/'llm-state.json').read_text())

    def test_llm_budget_and_paid_kill_switch_prevent_outbound(self):
        from selfimprove import classify as module
        self.out.mkdir(parents=True)
        (self.out/'llm-state.json').write_text(json.dumps({'attempts':500,
            'attempted':[], 'pending':{}, 'rules':{}}))
        with patch.dict(os.environ, {'OPENAI_API_KEY':'fixture-'+('a'*32)}, clear=True), patch('apikit.common.http_request') as http:
            result = module.assist_unknown(self.llm_rows(), self.out, enabled=True)
        self.assertEqual(result['reason'], 'budget_exhausted')
        http.assert_not_called()
        with patch.dict(os.environ, {'OPENAI_API_KEY':'fixture-'+('a'*32),
                'AWX_AGENT_ALLOW_PAID_MODELS':'0'}, clear=True), patch('apikit.common.http_request') as http:
            result = module.assist_unknown(self.llm_rows(), self.out/'kill', enabled=True)
        self.assertEqual(result['reason'], 'disabled')
        http.assert_not_called()

    def test_llm_disabled_never_reads_or_applies_candidates(self):
        from selfimprove import classify as module
        self.out.mkdir(parents=True)
        (self.out/'llm-state.json').write_text('invalid')
        result = module.assist_unknown(self.llm_rows(), self.out, enabled=False)
        self.assertEqual(result['reason'], 'disabled')
        self.assertEqual(result['rows'][0]['type_id'], 'UNCLASSIFIED')

    def test_llm_model_discovery_bad_json_fails_soft_without_retry(self):
        from selfimprove import classify as module
        with patch.dict(os.environ, {'OPENAI_API_KEY':'fixture-'+('a'*32)}, clear=True), patch(
                'apikit.common.http_request', return_value={'status':200,'text':'invalid'}) as http:
            first = module.assist_unknown(self.llm_rows(), self.out, enabled=True)
            second = module.assist_unknown(self.llm_rows(), self.out, enabled=True)
        self.assertEqual(first['reason'], 'invalid_output')
        self.assertEqual(first['llm_calls'], 0)
        self.assertTrue(second['unavailable'])
        self.assertEqual(http.call_count, 1)

    def test_llm_last_budget_slot_cannot_fund_discovery_and_generation(self):
        from selfimprove import classify as module
        self.out.mkdir(parents=True)
        (self.out/'llm-state.json').write_text(json.dumps({'attempts':499}))
        with patch.dict(os.environ, {'OPENAI_API_KEY':'fixture-'+('a'*32)},clear=True), patch(
                'apikit.common.http_request', return_value={'status':200,
                'text':json.dumps({'data':[{'id':'synthetic-mini'}]})}) as http:
            result = module.assist_unknown(self.llm_rows(),self.out,enabled=True)
        self.assertEqual(http.call_count, 1)
        self.assertEqual(result['llm_calls'], 0)
        self.assertEqual(result['reason'], 'budget_exhausted')

    def test_llm_reject_detail_is_allowlisted_and_durable_without_raw_output(self):
        from selfimprove import classify as module
        bodies = [('not-json', 'response-json'),
            (json.dumps({'status':'incomplete','private':'private-dialogue-example'}),'response-status'),
            (json.dumps({'status':'completed','output':[{'type':'message','content':[
                {'type':'output_text','text':'{"candidates":[]}'}]}]}),'empty-candidates')]
        for index, (body, detail) in enumerate(bodies):
            with patch.dict(os.environ, {'OPENAI_API_KEY':'fixture-'+('a'*32),
                    'AWX_APIKIT_OPENAI_MODEL':'synthetic-model'}, clear=True), patch(
                    'apikit.common.http_request',return_value={'status':200,'text':body}):
                first = module.assist_unknown(self.llm_rows(),self.out/str(index),enabled=True)
                second = module.assist_unknown(self.llm_rows(),self.out/str(index),enabled=True)
            self.assertEqual(first['output_failure'],detail)
            self.assertEqual(second['output_failure'],detail)
            self.assertNotIn('private-dialogue-example',(self.out/str(index)/'llm-state.json').read_text())

    def test_llm_dummy_key_prevents_outbound(self):
        from selfimprove import classify as module
        with patch.dict(os.environ, {'OPENAI_API_KEY':'dummy'},clear=True), patch('apikit.common.http_request') as http:
            result = module.assist_unknown(self.llm_rows(),self.out,enabled=True)
        self.assertEqual(result['reason'], 'missing_key')
        http.assert_not_called()

    def test_invalid_llm_state_cli_is_controlled_single_json(self):
        self.out.mkdir(parents=True)
        (self.root/'configs').mkdir()
        (self.root/'configs/selfimprove.yaml').write_text(json.dumps({'llm_enabled':True}))
        (self.out/'events.jsonl').write_text('\n'.join(json.dumps(r) for r in self.llm_rows())+'\n')
        (self.out/'llm-state.json').write_text(json.dumps({'rules':[]}))
        cli = Path(__file__).parent/'selfimprove/run.py'
        result = subprocess.run([sys.executable,'-B',str(cli),'classify','--root',str(self.root)],
            capture_output=True,timeout=10)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        self.assertEqual(json.loads(result.stdout)['error_class'], 'ValueError')

    def test_llm_rule_projection_cannot_trigger_false_source_effect(self):
        from selfimprove import classify as module
        rows = self.llm_rows()
        self.out.mkdir(parents=True)
        (self.out/'cursor.json').write_text(json.dumps({'schema':7}))
        prescribe(self.root, rows, self.out)
        sig = hashlib.sha256(json.dumps(['python scripts/example.py',1]).encode()).hexdigest()
        (self.out/'llm-state.json').write_text(json.dumps({'rules':{sig:{
            'command':'python scripts/example.py','exit_code':1,'type_id':'LLM_HELPER_FAILURE'}}}))
        later = [{**rows[0], 'id':s, 'session':s,
            'ts':(NOW+timedelta(hours=1)).isoformat()} for s in ('s3','s4','s5')]
        result = module.assist_unknown(rows+later,self.out,enabled=True,propose=False)
        (self.out/'cursor.json').write_text(json.dumps({'schema':7,
            'classification_projection':result['projection']}))
        measured = measure(result['rows'],self.out)
        self.assertEqual(measured['reverted'], [])
        self.assertEqual(measured['metrics'][0]['verdict'], 'BASELINE_INCOMPATIBLE')

    def test_catalog_records_actual_llm_attempt_count(self):
        result = catalog(self.llm_rows(), self.out, llm_calls=1)
        self.assertEqual(result['llm_calls'], 1)

    def test_enabled_llm_cli_missing_key_is_warn_not_unsupported_policy(self):
        self.out.mkdir(parents=True)
        (self.root/'configs').mkdir()
        (self.root/'configs/selfimprove.yaml').write_text(json.dumps({'llm_enabled':True}))
        (self.out/'events.jsonl').write_text('\n'.join(json.dumps(r) for r in self.llm_rows())+'\n')
        env = dict(os.environ)
        env.pop('OPENAI_API_KEY', None)
        cli = Path(__file__).parent/'selfimprove/run.py'
        result = subprocess.run([sys.executable,'-B',str(cli),'classify','--root',str(self.root)],
            env=env,capture_output=True,timeout=10)
        self.assertEqual(result.returncode, 2, result.stderr.decode('utf-8'))
        self.assertEqual(json.loads(result.stdout)['llm_reason'], 'missing_key')

    def test_failed_boundary_beats_successful_sse_description(self):
        self.assertEqual(classify("FileNotFoundError: synthetic missing file\nSSE capture passed"),"IO_PATH_FAIL")

    def test_terminal_exception_beats_quoted_category_names(self):
        self.assertEqual(classify("AssertionError: 'SSE_CAPTURE_FAIL' != 'IO_PATH_FAIL'"),"VERIFICATION_FAIL")
        self.assertEqual(classify("FileNotFoundError: fixture named SSE_CAPTURE_FAIL"),"IO_PATH_FAIL")
        self.assertEqual(classify("UnicodeEncodeError: cannot print LEASE_WAIT_HOLD"),"ENC_WINDOWS_OUTPUT")

    def test_explanatory_metadata_is_not_a_lease_failure(self):
        text = json.dumps({"exit_code":7,"error":"invalid choice",
                           "metadata":{"explanation":"owner-evidence-needed"}})
        self.assertEqual(classify(text),"CLI_CONTRACT_FAIL")

    def test_explicit_reason_beats_explanatory_category_text(self):
        for key in ('firstBlockingRule','reasonCode','reason'):
            text = json.dumps({'exitCode':1,key:'decision-required',
                               'message':'lease hold explanation; SSE capture failed'})
            self.assertEqual(classify(text),'UNCLASSIFIED')
        self.assertEqual(classify(json.dumps({'exitCode':1,
            'reasonCode':'source-lease-scope','message':'SSE capture failed'})),
            'LEASE_WAIT_HOLD')
        text = json.dumps({'exitCode':1,'reason':'mode-specific-naver-webkr',
                          'output':'SSE_CAPTURE_FAIL'})
        self.assertEqual(classify(text),'UNCLASSIFIED')

    def test_nested_success_and_completed_capture_are_not_failure_causes(self):
        text = json.dumps({"exit_code":1,"stderr":"unknown synthetic failure",
                           "stdout":json.dumps({"status":"passed","exitCode":0,
                                               "reasonCode":"owner-evidence-needed"})})
        self.assertEqual(classify(text),"UNCLASSIFIED")
        self.assertEqual(classify("unknown synthetic failure\nSSE capture completed successfully"),"UNCLASSIFIED")
        self.assertEqual(classify("SSE capture failed: missing completed body"),"SSE_CAPTURE_FAIL")

    def test_incremental_and_partial_line(self):
        path = self.write_session([record("UnicodeEncodeError cp949")])
        first = collect(self.root, self.sessions, self.out, now=NOW)
        self.assertEqual(first["events"], 1)
        self.assertEqual(collect(self.root, self.sessions, self.out, now=NOW)["added"], 0)
        pending = json.dumps(record("DEFAULT_SHADOWED_BY_PROFILE"))
        with path.open("a", encoding="utf-8") as f:
            f.write(pending[:30])
        self.assertEqual(collect(self.root, self.sessions, self.out, now=NOW)["added"], 0)
        with path.open("a", encoding="utf-8") as f:
            f.write(pending[30:] + "\n")
        self.assertEqual(collect(self.root, self.sessions, self.out, now=NOW)["events"], 2)

    def test_window_filters_by_event_time_and_rotation(self):
        path = self.write_session([record("UnicodeEncodeError", ts=NOW-timedelta(days=8)),
                                   record("UnicodeEncodeError")])
        self.assertEqual(collect(self.root, self.sessions, self.out, now=NOW)["events"], 1)
        path.write_text(json.dumps(record("DEFAULT_SHADOWED_BY_PROFILE"))+"\n", encoding="utf-8")
        self.assertEqual(collect(self.root, self.sessions, self.out, now=NOW)["added"], 1)

    def test_disappearing_file_warns_and_preserves_other_evidence(self):
        disappearing = self.write_session([record("UnicodeEncodeError")])
        good = self.sessions/"good.jsonl"
        good.write_bytes(disappearing.read_bytes())
        original_open = Path.open
        def racing_open(path, *args, **kwargs):
            if path == disappearing:
                raise FileNotFoundError("synthetic concurrent rotation")
            return original_open(path,*args,**kwargs)
        with patch.object(Path,"open",racing_open):
            result = collect(self.root,self.sessions,self.out,now=NOW)
        self.assertEqual(result["unreadable"],1)
        self.assertEqual(result["events"],1)
        self.assertNotIn("sessions/fixture.jsonl",json.loads((self.out/"cursor.json").read_text())["files"])

    def test_stop_hook_keeps_warning_without_requesting_continuation(self):
        cli = Path(__file__).resolve().parent/"selfimprove/run.py"
        process = subprocess.run([sys.executable,"-B",str(cli),"end-hook","--hook-stop",
                                  "--root",str(self.root),"--sessions-dir",str(self.sessions)],
                                 capture_output=True,timeout=10)
        self.assertEqual(0,process.returncode)
        result = json.loads(process.stdout.decode("utf-8"))
        self.assertEqual(set(result),{"systemMessage"})
        self.assertIn("WARN",result["systemMessage"])
        self.assertEqual(json.loads((self.out/"hook.json").read_text())["exit"],2)
        self.assertNotIn("decision",result)

    def test_concurrent_artifact_writer_is_reported_without_mutation(self):
        from selfimprove.common import output_lock
        cli = Path(__file__).resolve().parent/"selfimprove/run.py"
        with output_lock(self.out):
            process = subprocess.run([sys.executable,"-B",str(cli),"collect",
                                      "--root",str(self.root),"--sessions-dir",str(self.sessions)],
                                     capture_output=True,timeout=10)
        self.assertEqual(2,process.returncode)
        self.assertEqual(json.loads(process.stdout.decode("utf-8"))["reason"],"analysis-busy")
        self.assertFalse((self.out/"cursor.json").exists())

    def test_successful_sessions_are_counted_as_measurement_exposure(self):
        self.write_session([record("OK",0)])
        result = collect(self.root,self.sessions,self.out,now=NOW)
        self.assertEqual(result["events"],0)
        self.assertEqual(result["observed_sessions"],1)

    def test_new_failure_disables_advisory_after_three_sessions(self):
        rows = [self.event(session="s1"),self.event(session="s2")]
        prescribe(self.root,rows,self.out)
        later = [self.event("CLI_CONTRACT_FAIL","s"+str(i)) for i in range(3,6)]
        for row in later:
            row["ts"] = (NOW+timedelta(hours=1)).isoformat()
        result = measure(rows+later,self.out)
        self.assertIn("ENC_WINDOWS_OUTPUT",result["reverted"])
        self.assertEqual(result["causal_effect"],"NOT_PROVEN")

    def test_changed_projection_never_compares_old_baseline_rates(self):
        self.out.mkdir(parents=True)
        (self.out/"cursor.json").write_text(json.dumps({"schema":1}))
        rows = [self.event(session="s1"),self.event(session="s2")]
        prescribe(self.root,rows,self.out)
        (self.out/"cursor.json").write_text(json.dumps({"schema":2}))
        later = [self.event(session="s"+str(i)) for i in range(3,6)]
        for row in later:
            row["ts"] = (NOW+timedelta(hours=1)).isoformat()
        result = measure(rows+later,self.out)
        self.assertEqual(result["metrics"][0]["verdict"],"BASELINE_INCOMPATIBLE")
        self.assertEqual(result["reverted"],[])

    def test_generated_cache_evidence_is_not_a_task_verdict(self):
        path = self.root/"data/agent-handoff/fixture/caches/lib/STATUS.md"
        path.parent.mkdir(parents=True)
        path.write_text("A1 FAIL",encoding="utf-8")
        self.assertEqual(verdict(self.root,self.out,now=NOW)["session_count"],0)

    def test_catalog_counts_real_events_only(self):
        rows = [self.event(), self.event(session="s2")]
        result = catalog(rows, self.out)
        self.assertEqual(result["types"][0]["count"], 2)
        self.assertEqual(result["types"][0]["sessions"], 2)
        self.assertIn("sessions/fixture.jsonl:1", (self.out/"CATALOG.md").read_text())

    def test_classification_precedence_and_unknown(self):
        self.assertEqual(classify("wrapper exit 1 but tests passed"), "WRAPPER_RELPATH_EXIT1")
        self.assertEqual(classify("unrecognized arguments"), "CLI_CONTRACT_FAIL")
        self.assertEqual(classify("opaque unexplained failure"), "UNCLASSIFIED")

    def test_receipt_stale_hash_and_exit_contradiction(self):
        source = self.root / "sample.py"
        source.write_text("old", encoding="utf-8")
        sha = hashlib.sha256(source.read_bytes()).hexdigest()
        receipt = {"status": "passed", "exitCode": 0, "verificationExitCode": 0,
                   "sourceIdentity": [{"path": "sample.py", "sha256": sha}]}
        self.assertEqual(adjudicate(receipt, self.root)["verdict"], "NOT_RUN")
        receipt["exitCode"] = 1
        result = adjudicate(receipt, self.root)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertIn("pass-with-nonzero-exit", result["contradictions"])
        receipt["exitCode"] = 0
        source.write_text("new", encoding="utf-8")
        self.assertEqual(adjudicate(receipt, self.root)["verdict"], "NOT_RUN")

    def test_unbound_claims_and_deferred_are_not_pass(self):
        self.assertEqual(adjudicate({"status":"passed", "exitCode":0}, self.root)["verdict"], "NOT_RUN")
        self.assertEqual(adjudicate({"status":"deferred"}, self.root)["verdict"], "DEFERRED")

    def test_existing_runner_run_json_is_discovered(self):
        path = self.root/"var/verified-command/fixture/run.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"status":"failed","exitCode":1,"verificationExitCode":1,
                                   "totals":{"tests":3,"failures":0,"errors":0,"skipped":0}}),encoding="utf-8")
        result = verdict(self.root,self.out,now=NOW)
        self.assertEqual(result["session_count"],1)
        self.assertGreater(result["contradictions"],0)

    def test_receipt_paths_cannot_escape_root(self):
        row = {"status":"passed", "exitCode":0, "verificationExitCode":0,
               "sourceIdentity":[{"path":"../foreign.py","sha256":"x"}]}
        self.assertEqual(adjudicate(row, self.root)["verdict"], "NOT_RUN")

    def test_verdict_parses_acceptance_without_promoting_claim(self):
        handoff = self.root/"data/agent-handoff/task"
        handoff.mkdir(parents=True)
        (handoff/"STATUS.md").write_text("DONE\nA1 PASS\nA2 DEFERRED\n", encoding="utf-8")
        result = verdict(self.root, self.out, now=NOW)
        self.assertEqual(result["acceptance"]["A1"]["NOT_RUN"], 1)
        self.assertEqual(result["acceptance"]["A2"]["DEFERRED"], 1)

    def test_prescriptions_do_not_mutate_source_and_unknown_is_queued(self):
        rows = [self.event(session="s1"), self.event(session="s2"),
                self.event("UNCLASSIFIED","s3"), self.event("UNCLASSIFIED","s4")]
        result = prescribe(self.root, rows, self.out)
        self.assertEqual(result["repeated_types"], 2)
        self.assertTrue(list((self.out/"prescriptions").glob("*.json")))
        self.assertTrue(list((self.root/"data/agent-queue/selfimprove").glob("*.md")))
        self.assertFalse((self.root/"main").exists())

    def test_measure_waits_three_distinct_sessions_and_disables_only_toggle(self):
        rows = [self.event(session="s1"), self.event(session="s2")]
        prescribe(self.root, rows, self.out)
        result = measure(rows, self.out)
        self.assertEqual(result["reverted"], [])
        # Three later sessions with equal failures per exposed session.
        later = [self.event(session="s"+str(i)) for i in range(3,6)]
        for row in later:
            row["ts"] = (NOW + timedelta(hours=1)).isoformat()
        measure(rows+later, self.out)
        state = json.loads((self.out/"toggles.json").read_text())
        self.assertFalse(state["ENC_WINDOWS_OUTPUT"]["enabled"])
        self.assertEqual(state["ENC_WINDOWS_OUTPUT"]["status"], "REVERTED")
        self.assertTrue((self.out/"toggles.before.json").exists())
        result = prescribe(self.root,rows+later,self.out)
        self.assertFalse(result["top"][0]["enabled"])
        self.assertEqual(result["top"][0]["implementation"],"DISABLED_BY_MEASURE")

    def test_complete_receipt_still_requires_existing_bound_validator(self):
        source = self.root/"sample.py"
        source.write_text("old",encoding="utf-8")
        row = {"status":"passed","exitCode":0,"verificationExitCode":0,
               "sourceIdentity":[{"path":"sample.py","sha256":hashlib.sha256(source.read_bytes()).hexdigest()}],
               "contractBinding":{"phase":"GREEN"}}
        with patch("run_verified_command.validate_bound_receipt",return_value={"ok":False}) as validator:
            self.assertEqual(adjudicate(row,self.root,receipt_dir=self.out)["verdict"],"NOT_RUN")
            validator.assert_called_once()

    def test_cli_help_and_utf8_under_ascii_environment(self):
        cli = Path(__file__).parent / "selfimprove/run.py"
        env = dict(os.environ, PYTHONIOENCODING="ascii")
        result = subprocess.run([sys.executable, "-B", str(cli), "--help"],
                                capture_output=True, env=env)
        self.assertEqual(result.returncode, 0)
        result = subprocess.run([sys.executable, "-B", str(cli), "classify", "--root", str(self.root)],
                                capture_output=True, env=env)
        self.assertEqual(result.returncode, 2)
        json.loads(result.stdout.decode("utf-8").splitlines()[0])
        self.assertIn("분류", result.stderr.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
