"""Synthetic, offline contracts for the operational failure loop."""
import hashlib
from contextlib import redirect_stdout
import io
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
from selfimprove.common import output_lock, utc
from selfimprove.prescribe import prescribe
from selfimprove.verdict import adjudicate, verdict
from selfimprove.measure import measure, measure_signals
from selfimprove.run import main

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
        cli = Path(__file__).resolve().parent/"selfimprove/run.py"
        with output_lock(self.out):
            process = subprocess.run([sys.executable,"-B",str(cli),"collect",
                                      "--root",str(self.root),"--sessions-dir",str(self.sessions)],
                                     capture_output=True,timeout=10)
        self.assertEqual(2,process.returncode)
        self.assertEqual(json.loads(process.stdout.decode("utf-8"))["reason"],"analysis-busy")
        self.assertFalse((self.out/"cursor.json").exists())

    def scheduled_report(self, hours, *options):
        stdout = io.StringIO()
        args = ["scheduled-report", "--root", str(self.root),
                "--sessions-dir", str(self.sessions), "--hours", str(hours), *options]
        with redirect_stdout(stdout), patch("selfimprove.run.utc", side_effect=lambda value=None: utc(value or NOW)):
            code = main(args)
        return code, json.loads(stdout.getvalue())

    def test_scheduled_report_bounds_and_redacts_structured_incidents(self):
        start = NOW - timedelta(hours=1)
        older = start - timedelta(seconds=1)
        day_start = NOW - timedelta(hours=24)
        private_marker = "private-dialogue-marker"
        self.write_session([
            record("UnicodeEncodeError " + private_marker, ts=day_start - timedelta(seconds=1)),
            record("UnicodeEncodeError " + private_marker, ts=older),
            record("UnicodeEncodeError " + private_marker, ts=start),
            record("UnicodeEncodeError " + private_marker, ts=NOW),
            record("UnicodeEncodeError " + private_marker, ts=NOW + timedelta(seconds=1)),
            record("AssertionError " + private_marker, ts=NOW),
            record("AssertionError " + private_marker, code=0, ts=NOW),
        ])
        for hours, first, count in ((1, start, 2), (24, older, 3)):
            with self.subTest(hours=hours):
                code, report = self.scheduled_report(hours)
                self.assertEqual(code, 0)
                self.assertEqual(report, {
                    "schemaVersion": "awx.session-report.v1", "status": "PASS", "files": 1,
                    "windowStart": (NOW - timedelta(hours=hours)).isoformat(),
                    "windowEnd": NOW.isoformat(),
                    "incidents": [
                        {"type": "ENC_WINDOWS_OUTPUT", "count": count,
                         "firstAt": first.isoformat(), "lastAt": NOW.isoformat()},
                        {"type": "VERIFICATION_FAIL", "count": 1,
                         "firstAt": NOW.isoformat(), "lastAt": NOW.isoformat()},
                    ],
                })

    def test_scheduled_report_caps_types_and_preserves_analysis_artifacts(self):
        old = NOW - timedelta(hours=2)
        self.write_session([record(message, ts=NOW) for message in (
            "AssertionError", "SSE capture failed", "UnicodeEncodeError", "FileNotFoundError",
            "ConnectionRefusedError", "TimeoutError", "unexpected fixture failure",
        )] + [record("UnicodeEncodeError", ts=old)])
        collect(self.root, self.sessions, self.out, now=NOW)
        (self.out / "queue.json").write_bytes(b"synthetic publication sentinel")
        before = {p.name: p.read_bytes() for p in self.out.iterdir()}
        with patch("selfimprove.run.assist_unknown") as provider, patch("selfimprove.run.prescribe") as publish:
            code, report = self.scheduled_report(1)
        provider.assert_not_called()
        publish.assert_not_called()
        self.assertEqual(code, 0)
        self.assertEqual([row["type"] for row in report["incidents"]], [
            "BACKEND_UNAVAILABLE", "COMMAND_TIMEOUT", "ENC_WINDOWS_OUTPUT", "IO_PATH_FAIL", "SSE_CAPTURE_FAIL",
        ])
        self.assertEqual({p.name: p.read_bytes() for p in self.out.iterdir() if p.name != "analysis.lock"}, before)

    def test_scheduled_report_busy_and_empty_cli(self):
        cli = Path(__file__).resolve().parent / "selfimprove/run.py"
        args = [sys.executable, "-B", str(cli), "scheduled-report", "--root", str(self.root),
                "--sessions-dir", str(self.sessions), "--hours", "1"]
        with output_lock(self.out):
            busy = subprocess.run(args, capture_output=True, timeout=10)
        empty = subprocess.run(args, capture_output=True, timeout=10)
        for process, status, code in ((busy, "WARN", 2), (empty, "PASS", 0)):
            self.assertEqual(process.returncode, code)
            report = json.loads(process.stdout)
            self.assertEqual(set(report), {"schemaVersion", "status", "files", "windowStart", "windowEnd", "incidents"})
            self.assertEqual(report["status"], status)
            self.assertEqual((report["files"], report["incidents"]), (0, []))
        self.assertEqual({p.name for p in self.out.iterdir()}, {"analysis.lock"})

    def test_scheduled_report_warns_on_incomplete_evidence(self):
        self.assertEqual(self.scheduled_report(1, "--max-seconds", "1e-12")[0], 0)
        path = self.write_session([record("UnicodeEncodeError")])
        with path.open("ab") as stream:
            stream.write(b'{"pending-private-record":')
        code, report = self.scheduled_report(1)
        self.assertEqual((code, report["status"], report["files"]), (2, "WARN", 1))
        self.assertEqual(report["incidents"][0]["count"], 1)
        self.assertNotIn("pending-private-record", json.dumps(report))
        with path.open("ab") as stream:
            stream.write(b'\n')
        self.assertEqual(self.scheduled_report(1)[0], 2)  # malformed complete line
        self.assertEqual(self.scheduled_report(1, "--max-seconds", "1e-12")[0], 2)
        self.sessions = self.root / "missing"
        code, report = self.scheduled_report(1)
        self.assertEqual((code, report["status"], report["files"], report["incidents"]), (2, "WARN", 0, []))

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

    def test_provider_http_codes_require_response_context(self):
        for status in (401, 403, 429):
            for text, expected in (
                (f"pytest failed: {status} tests collected", "VERIFICATION_FAIL"),
                (f"failed to process {status} records", "UNCLASSIFIED"),
                (f"HTTP/1.1 {status}", "PROVIDER_AUTH_FAIL"),
                (f"provider failed: HTTP status {status}", "PROVIDER_AUTH_FAIL"),
                (json.dumps({"exitCode": 1, "reasonCode": str(status)}), "PROVIDER_AUTH_FAIL"),
                (json.dumps({"exitCode": 1, "httpStatus": status}), "PROVIDER_AUTH_FAIL"),
                (json.dumps({"isError": True, "http_status": str(status)}), "PROVIDER_AUTH_FAIL"),
                (f"HTTP {status}.5", "UNCLASSIFIED"),
                (f"HTTP request\n{status} records", "UNCLASSIFIED"),
            ):
                with self.subTest(text=text):
                    self.assertEqual(classify(text), expected)
        for payload, expected in (
            ({"isError": True, "reasonCode": "operator_input", "httpStatus": 403,
              "stderr": "HTTP 403"}, "UNCLASSIFIED"),
            ({"isError": True, "httpStatus": 429,
              "stderr": "TimeoutError: waited 429 ms"}, "COMMAND_TIMEOUT"),
            ({"exitCode": 0, "httpStatus": 403}, "UNCLASSIFIED"),
        ):
            with self.subTest(payload=payload):
                self.assertEqual(classify(json.dumps(payload)), expected)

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

    def test_config_validation_rejects_unknown_keys_and_unauthorized_promotion(self):
        cli = Path(__file__).parent / "selfimprove/run.py"
        (self.root / "configs").mkdir(exist_ok=True)
        (self.root / "configs/selfimprove.yaml").write_text(json.dumps({"unknownKey": True}))
        r1 = subprocess.run([sys.executable, "-B", str(cli), "collect", "--root", str(self.root), "--sessions-dir", str(self.sessions)], capture_output=True, text=True)
        self.assertEqual(r1.returncode, 1)
        (self.root / "configs/selfimprove.yaml").write_text(json.dumps({"promotionEnabled": True}))
        r2 = subprocess.run([sys.executable, "-B", str(cli), "collect", "--root", str(self.root), "--sessions-dir", str(self.sessions)], capture_output=True, text=True)
        self.assertEqual(r2.returncode, 1)

    def test_toggle_compaction_archives_compacts_under_64kb_and_measures_compatibly(self):
        from selfimprove.run import compact_toggles
        self.out.mkdir(parents=True, exist_ok=True)
        big_ids = [f"id-{i}" for i in range(600)]
        toggles = {f"KIND_{k}": {"enabled": (k != 0), "status": "REVERTED" if k == 0 else "BASELINE",
                                "baseline_ids": big_ids, "baseline_sessions": ["s1", "s2"],
                                "baseline_count": 3, "baseline_last": NOW.isoformat(), "baseline_projection": 0}
                   for k in range(17)}
        (self.out / "toggles.json").write_text(json.dumps(toggles), encoding="utf-8")
        before_bytes = (self.out / "toggles.json").stat().st_size
        self.assertGreater(before_bytes, 65536)
        res = compact_toggles(self.out)
        self.assertEqual(res["status"], "PASS")
        self.assertTrue(res["restoreVerified"])
        self.assertLess(res["afterBytes"], 65536)
        self.assertEqual(compact_toggles(self.out)["status"], "UNCHANGED")
        compacted = json.loads((self.out / "toggles.json").read_text(encoding="utf-8"))
        self.assertFalse(compacted["KIND_0"]["enabled"])
        m = measure([], self.out)
        self.assertEqual(len(m["metrics"]), 17)

    def test_end_hook_passes_within_budget_and_scheduled_loop_gates_promotion_and_rollback(self):
        from selfimprove.run import run_scheduled_loop
        self.write_session([record("UnicodeEncodeError cp949", ts=utc())])
        cli = Path(__file__).parent / "selfimprove/run.py"
        p = subprocess.run([sys.executable, "-B", str(cli), "end-hook", "--hook-stop",
                            "--root", str(self.root), "--sessions-dir", str(self.sessions), "--session-id", "sess-1"],
                           capture_output=True, timeout=10)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(json.loads(p.stdout.decode("utf-8")), {})
        hook_doc = json.loads((self.out / "hook.json").read_text(encoding="utf-8"))
        self.assertEqual(hook_doc["status"], "PASS")
        self.assertIn("artifactHealth", hook_doc)

        # Scheduled loop keeps candidate advisory when promotionEnabled is False and rolls back on harm
        (self.out / "active_trials.json").write_text(json.dumps({"note.trial": {"txId": "tx-old"}}), encoding="utf-8")
        harm_events = []
        for host in ("codex", "agy"):
            for i in range(6):
                mid = f"m-{host}-{i}"
                harm_events.extend([
                    {"schemaVersion": "awx.selfimprove-signal.v1", "eventId": f"c-{mid}", "signalId": "task_outcome", "arm": "control",
                     "match": {"matchId": mid, "host": host, "taskClass": "orch", "workloadHash": "w", "policyHash": "p"},
                     "metrics": {"admitted": 1, "terminal": 1, "outcome": "PASS", "receiptBacked": True}},
                    {"schemaVersion": "awx.selfimprove-signal.v1", "eventId": f"t-{mid}", "signalId": "task_outcome", "arm": "treatment",
                     "match": {"matchId": mid, "host": host, "taskClass": "orch", "workloadHash": "w", "policyHash": "p"},
                     "metrics": {"admitted": 1, "terminal": 1, "outcome": "FAIL", "receiptBacked": False}},
                ])
        loop_res = run_scheduled_loop(self.root, self.out, {"promotionEnabled": False, "rollbackOnGuardFail": True}, signal_events=harm_events)
        self.assertEqual(loop_res["measureVerdict"], "HARM_DETECTED")
        self.assertTrue(any(a["action"] == "ROLLED_BACK" for a in loop_res["actions"]))
        self.assertEqual(json.loads((self.out / "active_trials.json").read_text(encoding="utf-8")), {})

    def test_scheduled_loop_collect_live_ingests_seven_signals(self):
        cli = Path(__file__).parent / "selfimprove/run.py"
        (self.root / "data/agent-handoff").mkdir(parents=True, exist_ok=True)
        (self.root / "data/agent-handoff/LIVE_STATE.md").write_text("swe-2-1-max", encoding="utf-8")
        live_p = subprocess.run(
            [sys.executable, "-B", str(cli), "scheduled-loop", "--collect-live", "--root", str(self.root)],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(live_p.returncode, 0, live_p.stderr)
        live_doc = json.loads(live_p.stdout)
        self.assertEqual(live_doc["status"], "PASS")
        self.assertEqual(live_doc["scheduledLoop"]["signalsAdded"], 7)

    def test_friction_attribution_is_rule_bound_and_never_exports_raw_prompts(self):
        from selfimprove.signals import RULE_INDUCED_FRICTION_TYPES, attribute_friction_signals, validate
        marker = "private-dialogue-example"
        rows = []
        for index, friction in enumerate(RULE_INDUCED_FRICTION_TYPES):
            rows.append({
                "frictionType": friction,
                "ruleId": "DEMO1-TEST-RULE",
                "ruleRevision": index + 1,
                "ruleTier": "T1",
                "count": index + 2,
                "raw_prompt": marker,
                "api_key": "sk-" + ("a" * 24),
            })
        events = attribute_friction_signals(rows, match={"matchId": "friction-match", "host": "codex"})
        self.assertEqual(len(events), len(RULE_INDUCED_FRICTION_TYPES))
        self.assertEqual([e["attribution"]["frictionType"] for e in events], list(RULE_INDUCED_FRICTION_TYPES))
        self.assertEqual(events[0]["attribution"]["ruleId"], "DEMO1-TEST-RULE")
        self.assertEqual(events[0]["attribution"]["ruleRevision"], 1)
        self.assertEqual(events[0]["attribution"]["ruleTier"], "T1")
        exported = json.dumps(events)
        self.assertNotIn(marker, exported)
        self.assertNotIn("sk-", exported)
        direct = validate({"signalId": "correction_pattern", "metrics": dict(rows[0]),
                           "match": {"matchId": "friction-direct"}})
        self.assertEqual(direct["attribution"]["frictionType"], "duplicate_verify")
        self.assertNotIn(marker, json.dumps(direct))
        with self.assertRaises(ValueError):
            attribute_friction_signals([dict(rows[0], ruleId="private prose " + marker)])
        with self.assertRaises(ValueError):
            attribute_friction_signals([dict(rows[0], frictionType="unknown_friction")])

    def write_trial_fixture(self, name="fluid-knobs.json", text='{"readyBatchLimit":4,"briefProfile":"standard"}\n'):
        rel = "sandbox/selfimprove/" + name
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return rel, path

    def trial_spec(self, target_id, rel, after, *, generation=0, ttl=120):
        return {"targetId": target_id, "kind": "fluid_parameter", "path": rel,
                "afterContent": after, "generation": generation, "ttlSeconds": ttl}

    def test_cas_prepare_denies_fixed_core_non_fluid_and_non_sandbox_paths(self):
        from selfimprove.run import cas_prepare
        rel, path = self.write_trial_fixture()
        before = path.read_bytes()
        fixed = cas_prepare(self.root, self.out, self.trial_spec(
            "fixed_core:hooks", rel, {"readyBatchLimit": 8}), owner="codex-sub", now=NOW)
        self.assertEqual((fixed["status"], fixed["reason"]), ("CONFLICT", "fixed_core_denied"))
        note = cas_prepare(self.root, self.out, self.trial_spec(
            "note.shared", rel, {"readyBatchLimit": 8}), owner="codex-sub", now=NOW)
        self.assertEqual((note["status"], note["reason"]), ("CONFLICT", "zone_not_trial_eligible"))
        outside = dict(self.trial_spec("fluid.batch_and_compact", "var/not-a-trial.json", {"readyBatchLimit": 8}))
        denied = cas_prepare(self.root, self.out, outside, owner="codex-sub", now=NOW)
        self.assertEqual((denied["status"], denied["reason"]), ("CONFLICT", "path_not_allowlisted"))
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse((self.out / "cas_trials").exists())

    def test_cas_prepare_commit_and_deterministic_rollback_verify_hashes_and_generation(self):
        from selfimprove.run import cas_commit, cas_prepare, cas_rollback
        before_text = '{"readyBatchLimit":4,"briefProfile":"standard"}\n'
        rel, path = self.write_trial_fixture(text=before_text)
        after = {"briefProfile": "compact", "contextWeights": {"fixed": 35, "fluid": 45, "exp": 20}, "readyBatchLimit": 8}
        prep = cas_prepare(self.root, self.out, self.trial_spec(
            "fluid.batch_and_compact", rel, after), owner="codex-sub", now=NOW)
        self.assertEqual(prep["status"], "PREPARED")
        self.assertEqual(prep["zone"], "fluid_strategy")
        self.assertEqual(path.read_bytes(), before_text.encode("utf-8"))
        commit = cas_commit(self.root, self.out, prep["txId"], owner="codex-sub", now=NOW + timedelta(seconds=1))
        self.assertEqual(commit["status"], "COMMITTED")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), after)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), prep["afterSha256"])
        generations = json.loads((self.out / "cas_generations.json").read_text(encoding="utf-8"))
        self.assertEqual(generations["fluid.batch_and_compact"], 1)
        rollback = cas_rollback(self.root, self.out, prep["txId"], owner="codex-sub", now=NOW + timedelta(seconds=2))
        self.assertEqual(rollback["status"], "ROLLED_BACK")
        self.assertTrue(rollback["deterministic"])
        self.assertEqual(path.read_bytes(), before_text.encode("utf-8"))
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), prep["beforeSha256"])
        generations = json.loads((self.out / "cas_generations.json").read_text(encoding="utf-8"))
        self.assertEqual(generations["fluid.batch_and_compact"], 2)

    def test_cas_commit_rejects_forged_owner_guard_stale_ttl_and_hash_drift_without_mutation(self):
        from selfimprove.run import cas_commit, cas_prepare, cas_rollback
        cases = (
            ("forge", "fluid.case_forge"),
            ("guard", "fluid.case_guard"),
            ("stale", "fluid.case_stale"),
            ("drift", "fluid.case_drift"),
        )
        for name, target in cases:
            rel, path = self.write_trial_fixture(name + ".json")
            before = path.read_bytes()
            prep = cas_prepare(self.root, self.out, self.trial_spec(
                target, rel, {"readyBatchLimit": 8}, ttl=5), owner="codex-sub", now=NOW)
            self.assertEqual(prep["status"], "PREPARED")
            if name == "forge":
                result = cas_commit(self.root, self.out, prep["txId"], owner="mallory", now=NOW + timedelta(seconds=1))
                self.assertEqual((result["status"], result["reason"]), ("CONFLICT", "forged_owner"))
                forged_rb = cas_rollback(self.root, self.out, prep["txId"], owner="mallory", now=NOW + timedelta(seconds=1))
                self.assertEqual((forged_rb["status"], forged_rb["reason"]), ("CONFLICT", "forged_owner"))
            elif name == "guard":
                result = cas_commit(self.root, self.out, prep["txId"], owner="codex-sub",
                                    guard_breaches=["completion_rate_regression"], now=NOW + timedelta(seconds=1))
                self.assertEqual((result["status"], result["reason"]), ("BLOCKED", "guard_breach"))
            elif name == "stale":
                result = cas_commit(self.root, self.out, prep["txId"], owner="codex-sub", now=NOW + timedelta(seconds=6))
                self.assertEqual((result["status"], result["reason"]), ("EXPIRED", "stale_ttl"))
            else:
                path.write_text('{"readyBatchLimit":6}\n', encoding="utf-8")
                result = cas_commit(self.root, self.out, prep["txId"], owner="codex-sub", now=NOW + timedelta(seconds=1))
                self.assertEqual((result["status"], result["reason"]), ("CONFLICT", "hash_drift"))
                self.assertNotEqual(path.read_bytes(), before)
                continue
            self.assertEqual(path.read_bytes(), before)

    def test_cas_rollback_rejects_postimage_drift_and_generation_drift_without_mutation(self):
        from selfimprove.run import cas_commit, cas_prepare, cas_rollback
        rel, path = self.write_trial_fixture("rollback-drift.json")
        prep = cas_prepare(self.root, self.out, self.trial_spec(
            "fluid.rollback_drift", rel, {"readyBatchLimit": 8}), owner="codex-sub", now=NOW)
        commit = cas_commit(self.root, self.out, prep["txId"], owner="codex-sub", now=NOW + timedelta(seconds=1))
        self.assertEqual(commit["status"], "COMMITTED")
        drifted = b'{"readyBatchLimit":9}\n'
        path.write_bytes(drifted)
        conflict = cas_rollback(self.root, self.out, prep["txId"], owner="codex-sub", now=NOW + timedelta(seconds=2))
        self.assertEqual((conflict["status"], conflict["reason"]), ("CONFLICT", "hash_drift"))
        self.assertEqual(path.read_bytes(), drifted)

        rel2, path2 = self.write_trial_fixture("generation-drift.json")
        first = cas_prepare(self.root, self.out, self.trial_spec(
            "fluid.generation_drift", rel2, {"readyBatchLimit": 8}, generation=0), owner="codex-sub", now=NOW)
        self.assertEqual(cas_commit(self.root, self.out, first["txId"], owner="codex-sub", now=NOW + timedelta(seconds=1))["status"], "COMMITTED")
        second = cas_prepare(self.root, self.out, self.trial_spec(
            "fluid.generation_drift", rel2, {"readyBatchLimit": 10}, generation=1), owner="codex-sub", now=NOW + timedelta(seconds=2))
        self.assertEqual(cas_commit(self.root, self.out, second["txId"], owner="codex-sub", now=NOW + timedelta(seconds=3))["status"], "COMMITTED")
        final_bytes = path2.read_bytes()
        stale_rb = cas_rollback(self.root, self.out, first["txId"], owner="codex-sub", now=NOW + timedelta(seconds=4))
        self.assertEqual((stale_rb["status"], stale_rb["reason"]), ("CONFLICT", "generation_drift"))
        self.assertEqual(path2.read_bytes(), final_bytes)

    def paired_outcome_events(self, control_pass, treatment_pass, prefix):
        rows = []
        for index in range(3):
            mid = f"{prefix}-{index}"
            for arm, passed in (("control", control_pass), ("treatment", treatment_pass)):
                rows.append({"schemaVersion": "awx.selfimprove-signal.v1", "eventId": f"{arm}-{mid}",
                             "signalId": "task_outcome", "arm": arm,
                             "match": {"matchId": mid, "host": "codex", "taskClass": "orch", "workloadHash": "w", "policyHash": "p"},
                             "metrics": {"admitted": 1, "terminal": 1, "outcome": "PASS" if passed else "FAIL", "receiptBacked": passed}})
        return rows

    def test_scheduled_loop_commits_fluid_ab_trial_and_guard_breach_rolls_it_back(self):
        from selfimprove.run import run_scheduled_loop
        proposal = {"targetId": "fluid.batch_and_compact", "kind": "fluid_parameter", "beforeRevision": 1,
                    "proposal": {"briefProfile": "compact", "readyBatchLimit": 8,
                                 "contextWeights": {"fixed": 35, "fluid": 45, "exp": 20}},
                    "evidenceIds": ["e1", "e2", "e3"], "sessionIds": ["s1", "s2"],
                    "controlHash": "ctrl", "canaryHash": "canary", "score": 2.0}
        fixed = dict(proposal, targetId="fixed_core:hooks")
        cfg = {"promotionEnabled": True, "authorizedSinks": ["fluid.batch_and_compact"], "rollbackOnGuardFail": True}
        improved = run_scheduled_loop(self.root, self.out, cfg, signal_events=self.paired_outcome_events(False, True, "imp"),
                                      proposals=[proposal, fixed], min_pairs=3, min_pairs_per_stratum=1)
        self.assertEqual(improved["measureVerdict"], "IMPROVED")
        committed = next(row for row in improved["actions"] if row["action"] == "CAS_COMMITTED")
        self.assertEqual(committed["zone"], "fluid_strategy")
        self.assertTrue(committed["txId"].startswith("cas-"))
        self.assertGreaterEqual(improved["zoneGating"]["fixedCoreDenied"], 1)
        trial_path = self.root / committed["path"]
        self.assertEqual(json.loads(trial_path.read_text(encoding="utf-8"))["readyBatchLimit"], 8)
        active = json.loads((self.out / "active_trials.json").read_text(encoding="utf-8"))
        self.assertEqual(active["fluid.batch_and_compact"]["txId"], committed["txId"])
        baseline_bytes = trial_path.read_bytes()

        # Baseline capture is internal to CAS; rewriting the postimage here proves the rollback is byte deterministic.
        preimage = self.out / "cas_trials" / "preimages" / (committed["txId"] + ".txt")
        self.assertTrue(preimage.is_file())
        (self.out / "signals.jsonl").unlink()
        harmed = run_scheduled_loop(self.root, self.out, cfg, signal_events=self.paired_outcome_events(True, False, "harm"),
                                    proposals=[], min_pairs=3, min_pairs_per_stratum=1)
        self.assertEqual(harmed["measureVerdict"], "HARM_DETECTED")
        rolled = next(row for row in harmed["actions"] if row["action"] == "ROLLED_BACK")
        self.assertEqual(rolled["rollbackStatus"], "ROLLED_BACK")
        self.assertEqual(trial_path.read_bytes(), preimage.read_bytes())
        self.assertNotEqual(trial_path.read_bytes(), baseline_bytes)
        self.assertEqual(json.loads((self.out / "active_trials.json").read_text(encoding="utf-8")), {})

    def bound_outcome_events(self, target_id, trial_id, prefix, *, control_pass, treatment_pass, count=3):
        rows = []
        for index in range(count):
            mid = f"{prefix}-{index}"
            for arm, passed in (("control", control_pass), ("treatment", treatment_pass)):
                rows.append({"schemaVersion": "awx.selfimprove-signal.v1", "eventId": f"{arm}-{mid}",
                             "signalId": "task_outcome", "arm": arm,
                             "match": {"matchId": mid, "host": "codex", "taskClass": "orch", "workloadHash": "w", "policyHash": "p"},
                             "metrics": {"admitted": 1, "terminal": 1, "outcome": "PASS" if passed else "FAIL",
                                          "receiptBacked": passed, "targetId": target_id, "trialId": trial_id}})
        return rows

    def test_measure_signals_trial_target_binding_prevents_cross_trial_false_pairs(self):
        control_only = [e for e in self.bound_outcome_events(
            "fluid.target_a", "trial-a", "cross", control_pass=True, treatment_pass=True, count=1) if e["arm"] == "control"]
        treatment_only = [e for e in self.bound_outcome_events(
            "fluid.target_b", "trial-b", "cross", control_pass=True, treatment_pass=True, count=1) if e["arm"] == "treatment"]
        result = measure_signals(control_only + treatment_only, min_pairs=1, min_pairs_per_stratum=1,
                                 bootstrap_resamples=50)
        self.assertEqual(result["matchedPairs"], 0)
        self.assertEqual(result["unmatchedPairs"], 2)
        self.assertEqual(result["verdict"], "INSUFFICIENT_COVERAGE")

    def test_strict_binding_excludes_prior_trial_on_same_target(self):
        events = self.bound_outcome_events("fluid.target_a", "trial-old", "prior",
                                           control_pass=True, treatment_pass=False, count=1)
        result = measure_signals(events, trial_id="trial-new", target_id="fluid.target_a",
                                 strict_binding=True, min_pairs=1, min_pairs_per_stratum=1,
                                 bootstrap_resamples=50)
        self.assertEqual(result["matchedPairs"], 0)
        self.assertEqual(result["binding"]["foreignEvents"], len(events))
        self.assertEqual(result["verdict"], "INSUFFICIENT_COVERAGE")

    def test_measure_signals_coverage_gate_prevents_small_sample_harm_false_positive(self):
        events = self.bound_outcome_events("fluid.target_a", "trial-a", "small",
                                           control_pass=True, treatment_pass=False, count=1)
        result = measure_signals(events, trial_id="trial-a", target_id="fluid.target_a", strict_binding=True,
                                 min_pairs=2, min_pairs_per_stratum=1, bootstrap_resamples=50)
        self.assertEqual(result["verdict"], "INSUFFICIENT_COVERAGE")
        self.assertNotEqual(result["verdict"], "HARM_DETECTED")
        self.assertFalse(result["coverageThreshold"]["met"])

    def test_harm_rolls_back_only_bound_matching_trial_and_preserves_unrelated_active(self):
        from selfimprove.run import run_scheduled_loop
        target = "fluid.batch_and_compact"
        proposal = {"targetId": target, "kind": "fluid_parameter", "beforeRevision": 1,
                    "proposal": {"briefProfile": "compact", "readyBatchLimit": 8,
                                 "contextWeights": {"fixed": 35, "fluid": 45, "exp": 20}},
                    "evidenceIds": ["e1", "e2", "e3"], "sessionIds": ["s1", "s2"],
                    "controlHash": "ctrl", "canaryHash": "canary", "score": 2.0}
        cfg = {"promotionEnabled": True, "authorizedSinks": [target], "rollbackOnGuardFail": True}
        improved = run_scheduled_loop(self.root, self.out, cfg, signal_events=self.paired_outcome_events(False, True, "iso-imp"),
                                      proposals=[proposal], min_pairs=3, min_pairs_per_stratum=1)
        self.assertEqual(improved["measureVerdict"], "IMPROVED")
        committed = next(row for row in improved["actions"] if row["action"] == "CAS_COMMITTED")
        active = json.loads((self.out / "active_trials.json").read_text(encoding="utf-8"))
        trial_id = active[target]["candidateId"]
        active["fluid.unrelated"] = {"txId": "tx-unrelated", "candidateId": "cand-unrelated"}
        (self.out / "active_trials.json").write_text(json.dumps(active), encoding="utf-8")
        (self.out / "signals.jsonl").unlink()
        harm = self.bound_outcome_events(target, trial_id, "iso-harm", control_pass=True, treatment_pass=False, count=3)
        harmed = run_scheduled_loop(self.root, self.out, cfg, signal_events=harm, proposals=[],
                                    min_pairs=3, min_pairs_per_stratum=1)
        self.assertEqual(harmed["measureVerdict"], "HARM_DETECTED")
        rolled_targets = [a["targetId"] for a in harmed["actions"] if a["action"] == "ROLLED_BACK"]
        self.assertEqual(rolled_targets, [target])
        after = json.loads((self.out / "active_trials.json").read_text(encoding="utf-8"))
        self.assertNotIn(target, after)
        self.assertIn("fluid.unrelated", after)
        self.assertEqual((self.root / committed["path"]).read_bytes(),
                         (self.out / "cas_trials" / "preimages" / (committed["txId"] + ".txt")).read_bytes())

    def test_unbound_harm_with_multiple_active_trials_is_attribution_required_not_mass_rollback(self):
        from selfimprove.run import run_scheduled_loop
        self.out.mkdir(parents=True, exist_ok=True)
        active = {"fluid.one": {"txId": "tx-one"}, "fluid.two": {"txId": "tx-two"}}
        (self.out / "active_trials.json").write_text(json.dumps(active), encoding="utf-8")
        harmed = run_scheduled_loop(self.root, self.out, {"promotionEnabled": False, "rollbackOnGuardFail": True},
                                    signal_events=self.paired_outcome_events(True, False, "unbound-harm"),
                                    proposals=[], min_pairs=3, min_pairs_per_stratum=1)
        self.assertEqual(harmed["measureVerdict"], "HARM_DETECTED")
        self.assertTrue(any(a["action"] == "ROLLBACK_ATTRIBUTION_REQUIRED" for a in harmed["actions"]))
        self.assertFalse(any(a["action"] == "ROLLED_BACK" for a in harmed["actions"]))
        self.assertEqual(json.loads((self.out / "active_trials.json").read_text(encoding="utf-8")), active)

    def test_harmful_active_trial_rolls_back_when_unrelated_sparse_pair_causes_global_insufficient_coverage(self):
        from selfimprove.run import run_scheduled_loop
        target = "fluid.batch_and_compact"
        proposal = {"targetId": target, "kind": "fluid_parameter", "beforeRevision": 1,
                    "proposal": {"briefProfile": "compact", "readyBatchLimit": 8,
                                 "contextWeights": {"fixed": 35, "fluid": 45, "exp": 20}},
                    "evidenceIds": ["e1", "e2", "e3"], "sessionIds": ["s1", "s2"],
                    "controlHash": "ctrl", "canaryHash": "canary", "score": 2.0}
        cfg = {"promotionEnabled": True, "authorizedSinks": [target], "rollbackOnGuardFail": True}
        run_scheduled_loop(self.root, self.out, cfg, signal_events=self.paired_outcome_events(False, True, "cov-imp"),
                           proposals=[proposal], min_pairs=3, min_pairs_per_stratum=1)
        active = json.loads((self.out / "active_trials.json").read_text(encoding="utf-8"))
        trial_id = active[target]["candidateId"]
        (self.out / "signals.jsonl").unlink()
        harm_events = self.bound_outcome_events(target, trial_id, "cov-harm", control_pass=True, treatment_pass=False, count=12)
        sparse_other = self.bound_outcome_events("fluid.other", "trial-other", "sparse-other", control_pass=True, treatment_pass=True, count=1)
        for ev in sparse_other:
            ev["match"]["host"] = "rare-host"
        harmed = run_scheduled_loop(self.root, self.out, cfg, signal_events=harm_events + sparse_other,
                                    proposals=[], min_pairs=12, min_pairs_per_stratum=3)
        self.assertEqual(harmed["measureVerdict"], "INSUFFICIENT_COVERAGE")
        rolled_targets = [a["targetId"] for a in harmed["actions"] if a["action"] == "ROLLED_BACK"]
        self.assertEqual(rolled_targets, [target])
        self.assertEqual(json.loads((self.out / "active_trials.json").read_text(encoding="utf-8")), {})

    def test_legacy_fallback_skips_prior_trial_breach_on_same_target(self):
        from selfimprove.run import run_scheduled_loop
        self.out.mkdir(parents=True, exist_ok=True)
        target = "fluid.batch_and_compact"
        active = {target: {"txId": "tx-current", "candidateId": "cand-current"}}
        (self.out / "active_trials.json").write_text(json.dumps(active), encoding="utf-8")
        prior_breach = self.bound_outcome_events(target, "trial-old", "prior-harm", control_pass=True, treatment_pass=False, count=3)
        harmed = run_scheduled_loop(self.root, self.out, {"promotionEnabled": False, "rollbackOnGuardFail": True},
                                    signal_events=prior_breach, proposals=[], min_pairs=3, min_pairs_per_stratum=1)
        self.assertEqual(harmed["measureVerdict"], "HARM_DETECTED")
        self.assertTrue(any(a["action"] == "ROLLBACK_ATTRIBUTION_REQUIRED" for a in harmed["actions"]))
        self.assertFalse(any(a["action"] == "ROLLED_BACK" for a in harmed["actions"]))
        self.assertEqual(json.loads((self.out / "active_trials.json").read_text(encoding="utf-8")), active)

    def test_harmful_active_trial_rolls_back_when_offsetting_trial_yields_global_no_improvement(self):
        from selfimprove.run import run_scheduled_loop
        target = "fluid.batch_and_compact"
        proposal = {"targetId": target, "kind": "fluid_parameter", "beforeRevision": 1,
                    "proposal": {"briefProfile": "compact", "readyBatchLimit": 8,
                                 "contextWeights": {"fixed": 35, "fluid": 45, "exp": 20}},
                    "evidenceIds": ["e1", "e2", "e3"], "sessionIds": ["s1", "s2"],
                    "controlHash": "ctrl", "canaryHash": "canary", "score": 2.0}
        cfg = {"promotionEnabled": True, "authorizedSinks": [target], "rollbackOnGuardFail": True}
        run_scheduled_loop(self.root, self.out, cfg, signal_events=self.paired_outcome_events(False, True, "off-imp"),
                           proposals=[proposal], min_pairs=3, min_pairs_per_stratum=1)
        active = json.loads((self.out / "active_trials.json").read_text(encoding="utf-8"))
        trial_id = active[target]["candidateId"]
        (self.out / "signals.jsonl").unlink()
        harm_events = self.bound_outcome_events(target, trial_id, "off-harm", control_pass=True, treatment_pass=False, count=12)
        offset_events = self.bound_outcome_events("fluid.other", "trial-offset", "off-pos", control_pass=False, treatment_pass=True, count=12)
        harmed = run_scheduled_loop(self.root, self.out, cfg, signal_events=harm_events + offset_events,
                                    proposals=[], min_pairs=12, min_pairs_per_stratum=3)
        self.assertEqual(harmed["measureVerdict"], "NO_IMPROVEMENT")
        rolled_targets = [a["targetId"] for a in harmed["actions"] if a["action"] == "ROLLED_BACK"]
        self.assertEqual(rolled_targets, [target])
        self.assertEqual(json.loads((self.out / "active_trials.json").read_text(encoding="utf-8")), {})


if __name__ == "__main__":
    unittest.main()
