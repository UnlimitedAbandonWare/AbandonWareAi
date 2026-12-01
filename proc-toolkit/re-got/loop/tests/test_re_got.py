"""Bounded fixture-only contract checks; no live probes or agent calls."""
import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock


LOOP = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("re_got_under_test", LOOP / "re_got.py")
got = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(got)
EXPECTED = {"crash": ("PROMOTE", 3), "zombie": ("PROMOTE", 3), "timeout": ("RETRY", 2),
            "permission": ("ABANDON", 4), "schema": ("RETRY", 2)}
RUN_KEYS = {"run_id", "verdict", "exit", "probes", "rag_hits", "breadcrumb", "next_spec"}


class LoopContractTests(unittest.TestCase):
    def setUp(self):
        # Even test scratch files stay inside the assigned loop lane.
        self.temp = tempfile.TemporaryDirectory(prefix="test-", dir=LOOP)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.modules = self.root / "siblings"
        self.modules.mkdir()
        self.out = self.root / "out"

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def stub(self, relative, source):
        path = self.modules / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(source), encoding="utf-8")
        return path

    def args(self, *extra):
        return got.parser().parse_args(["--run", "unit", "--out", str(self.out), *extra])

    def run_case(self, case, *extra):
        return got.orchestrate(self.args("--case", case, *extra), module_root=self.modules)

    def fixture(self, data):
        return self.write(self.root / "fixture.json", data)

    def run_fixture(self, data, *extra):
        return got.orchestrate(self.args("--fixture", str(self.fixture(data)), *extra), module_root=self.modules)

    def clean_probes(self, kind=None, padding=""):
        for name in got.PROBES:
            self.stub(f"probes/{name}/probe.py", f'''
                import argparse,json
                from pathlib import Path
                def main(argv=None):
                    p=argparse.ArgumentParser()
                    p.add_argument('--fixture'); p.add_argument('--live',action='store_true')
                    p.add_argument('--out'); p.add_argument('--timeout-ms')
                    a=p.parse_args(argv)
                    out=Path(a.out); out.mkdir(parents=True,exist_ok=True)
                    doc={{'probe':{name!r},'ok':True,'error_class':{kind!r},
                         'suspects':[{{'pid':9,'port':80,'name':'synthetic','score':0.6,'reason':'stub'}}],
                         'evidence':[{padding!r}],'meta':{{'elapsed_ms':0,'source':'fixture'}}}}
                    (out/'probe.json').write_text(json.dumps(doc),encoding='utf-8')
                    return 0
            ''')

    def test_five_contract_cases_with_all_siblings_missing(self):
        for case, expected in EXPECTED.items():
            with self.subTest(case=case):
                result = self.run_case(case)
                self.assertEqual((result["verdict"], result["exit"]), expected)
                self.assertEqual(set(result), RUN_KEYS)
                self.assertEqual(set(result["probes"]), set(got.PROBES))
                self.assertIn("missing:got/breakgate/judge.py", result["breadcrumb"]["diagnostics"])
                self.assertEqual(json.loads((self.out / "run.json").read_text(encoding="utf-8")), result)
                self.assertTrue((self.out / "report.md").is_file())

    def test_healthy_fixture_passes_without_expected_labels(self):
        result = self.run_fixture({"processes": [], "connections": [], "expected_verdict": "ABANDON",
                                   "case": "permission", "expected": {"must_error_classes": ["crash"]}})
        self.assertEqual((result["verdict"], result["exit"]), ("PASS", 0))
        self.assertIsNone(result["next_spec"])

    def test_attempt_one_break_gate(self):
        for case, expected in {"schema": ("ABANDON", 4), "timeout": ("PROMOTE", 3)}.items():
            with self.subTest(case=case):
                result = self.run_case(case, "--attempt", "1")
                self.assertEqual((result["verdict"], result["exit"]), expected)

    def test_overlay_shallow_update_expected_merge_and_attempt_precedence(self):
        base = {"expected": {"kept": 1, "replaced": 2}, "load": {"old": 1}}
        overlay = {"expected": {"replaced": 3}, "load": {"new": 2}, "attempt": 1}
        merged = got.merge_fixture(base, overlay)
        self.assertEqual(merged["expected"], {"kept": 1, "replaced": 3})
        self.assertEqual(merged["load"], {"new": 2})
        path = self.write(self.root / "overlay.json", {"hang_ms": 30000, "attempt": 1})
        result = self.run_fixture({}, "--overlay", str(path))
        self.assertEqual((result["verdict"], result["exit"]), ("PROMOTE", 3))
        result = self.run_fixture({}, "--overlay", str(path), "--attempt", "0")
        self.assertEqual((result["verdict"], result["exit"]), ("RETRY", 2))

    def test_case_resolves_both_base_fixture_and_overlay(self):
        fixture_root, overlays = self.root / "fixtures", self.root / "overlays"
        self.write(fixture_root / "timeout.json", {"processes": [], "expected": {"base": 1}})
        self.write(overlays / "timeout.overlay.json", {"hang_ms": 900, "expected": {"overlay": 2}})
        result = got.orchestrate(self.args("--case", "timeout"), module_root=self.modules,
                                 fixture_root=fixture_root, overlay_root=overlays)
        self.assertEqual(result["verdict"], "RETRY")
        saved = json.loads((self.out / "input" / "fixture.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["expected"], {"base": 1, "overlay": 2})
        self.assertEqual(saved["hang_ms"], 900)

    def test_permission_has_priority_and_no_retry_for_http_codes(self):
        for code in (401, 403, 429):
            with self.subTest(code=code):
                result = self.run_fixture({"logs": [f"HTTP {code}", "Unhandled exception"], "hang_ms": 9999})
                self.assertEqual((result["verdict"], result["exit"]), ("ABANDON", 4))
                verdict = json.loads((self.out / "verdict.json").read_text(encoding="utf-8"))
                self.assertEqual(verdict["next"]["executor"], "human")
                self.assertFalse((self.out / "codex" / "spec.json").exists())

    def test_bad_json_and_nonobject_inputs_yield_schema(self):
        for source in ("{", "[]", "null"):
            with self.subTest(source=source):
                path = self.root / "broken.json"
                path.write_text(source, encoding="utf-8")
                result = got.orchestrate(self.args("--fixture", str(path)), module_root=self.modules)
                self.assertEqual((result["verdict"], result["exit"]), ("RETRY", 2))
                self.assertIn("input:schema", result["breadcrumb"]["diagnostics"])

    def test_invalid_input_cannot_be_hidden_by_healthy_sibling_probes(self):
        self.clean_probes()
        path = self.root / "broken.json"
        path.write_text("{", encoding="utf-8")
        result = got.orchestrate(self.args("--fixture", str(path)), module_root=self.modules)
        self.assertEqual((result["verdict"], result["exit"]), ("RETRY", 2))

    def test_private_input_names_are_rejected_before_read(self):
        for name in (".env", ".env.shared", ".secrets/input.json", "auth.json"):
            with self.subTest(name=name):
                with mock.patch.object(Path, "read_text", side_effect=AssertionError("must not read")):
                    with self.assertRaises(PermissionError):
                        got._read_json(self.root / name)

    def test_no_subprocess_or_real_queue_for_all_missing_dry_run(self):
        with mock.patch.object(got.subprocess, "run", side_effect=AssertionError("child forbidden")):
            for case in EXPECTED:
                result = self.run_case(case)
                if result["next_spec"]:
                    self.assertIs(result["next_spec"]["dry_run"], True)
        self.assertFalse((self.out / "fallback" / "queue.md").exists())
        result = json.loads((self.out / "fallback" / "result.json").read_text(encoding="utf-8"))
        self.assertFalse(result["queued"])
        briefs = list((self.out / "fallback" / "outbox").glob("*.txt"))
        self.assertTrue(briefs)
        self.assertIn("verify: SOL 6.1 CLI", briefs[0].read_text(encoding="utf-8"))

    def runner_stub(self, status="dry_run"):
        self.stub("runners/codex/run_codex.py", f'''
            import argparse,json
            from pathlib import Path
            def main(argv=None):
                p=argparse.ArgumentParser(); p.add_argument('--spec',required=True)
                a=p.parse_args(argv); s=json.loads(Path(a.spec).read_text(encoding='utf-8'))
                assert s['dry_run'] is True, 'tests are dry-run only'
                out=Path(s['out_dir']); out.mkdir(parents=True,exist_ok=True)
                (out/'observed-spec.json').write_text(json.dumps(s),encoding='utf-8')
                result={{'id':s['id'],'runner':'codex','status':{status!r},'exit_code':0,
                         'model':'gpt-6.1-sol','effort':'ultra','cmd':[],
                         'elapsed_ms':0,'error_class':None,'last_message_path':None}}
                (out/'result.json').write_text(json.dumps(result),encoding='utf-8')
                return 0
        ''')

    def enqueue_stub(self):
        self.stub("fallback/enqueue.py", '''
            import argparse,json
            from pathlib import Path
            def main(argv=None):
                p=argparse.ArgumentParser()
                for name in ('verdict','graph','run','fanout','cap','queue','outbox'):
                    p.add_argument('--'+name)
                p.add_argument('--dry-run',action='store_true')
                p.add_argument('--assume-no-slot',action='store_true')
                a=p.parse_args(argv)
                assert a.dry_run and a.assume_no_slot
                assert Path(a.queue).parent == Path(a.outbox).parent
                out=Path(a.outbox); out.mkdir(parents=True,exist_ok=True)
                (out/'observed.json').write_text(json.dumps(vars(a)),encoding='utf-8')
                print(json.dumps({'status':'dry_run','queued':False}))
                return 0
        ''')

    def test_imported_runner_gets_dry_run_spec_and_never_spawns_codex_or_devin(self):
        self.runner_stub()
        with mock.patch.object(got.subprocess, "run", side_effect=AssertionError("agent child forbidden")):
            result = self.run_case("crash")
        spec = json.loads((self.out / "codex" / "observed-spec.json").read_text(encoding="utf-8"))
        self.assertEqual(spec, result["next_spec"])
        self.assertTrue(spec["dry_run"])
        self.assertEqual(spec["cap"], 20)

    def test_no_slot_routes_to_fallback_with_private_queue_and_outbox(self):
        self.runner_stub("cap_full")
        self.enqueue_stub()
        with mock.patch.object(got.subprocess, "run", side_effect=AssertionError("agent child forbidden")):
            result = self.run_case("crash")
        self.assertEqual((result["verdict"], result["exit"]), ("PROMOTE", 3))
        self.assertEqual(result["next_spec"]["runner"], "devin")
        args = json.loads((self.out / "fallback" / "outbox" / "observed.json").read_text(encoding="utf-8"))
        self.assertTrue(args["dry_run"])
        self.assertTrue(Path(args["queue"]).is_relative_to(self.out))
        self.assertFalse(Path(args["queue"]).exists())

    def test_abandon_human_calls_fallback_without_runner(self):
        self.enqueue_stub()
        with mock.patch.object(got.subprocess, "run", side_effect=AssertionError("agent child forbidden")):
            result = self.run_case("permission")
        self.assertEqual(result["exit"], 4)
        self.assertTrue((self.out / "fallback" / "outbox" / "observed.json").exists())
        self.assertFalse((self.out / "codex").exists())

    def test_sibling_cli_is_used_when_main_has_no_argv_parameter(self):
        self.stub("rag/fetch.py", '''
            import argparse,json
            from pathlib import Path
            def main():
                p=argparse.ArgumentParser()
                p.add_argument('--query'); p.add_argument('--k'); p.add_argument('--out')
                a=p.parse_args()
                Path(a.out).write_text(json.dumps({'query':a.query,'hits':[
                    {'path':'synthetic','line':1,'snippet':'safe','score':1}]}),encoding='utf-8')
                return 0
            if __name__=='__main__':
                raise SystemExit(main())
        ''')
        child_run = subprocess.run
        seen = []
        def guarded(cmd, **kwargs):
            seen.append(cmd)
            self.assertEqual(Path(cmd[0]).name.lower(), Path(sys.executable).name.lower())
            self.assertFalse(any(Path(part).stem.lower() in ("codex", "devin") for part in cmd))
            return child_run(cmd, **kwargs)
        with mock.patch.object(got.subprocess, "run", side_effect=guarded):
            result = self.run_case("timeout")
        self.assertEqual(len(seen), 1)
        self.assertEqual(result["rag_hits"], 1)

    def test_imported_graph_rag_breadcrumb_judge_follow_order_and_contract_args(self):
        self.clean_probes("zombie")
        self.stub("got/graph/graph.py", '''
            import argparse,json
            from pathlib import Path
            def main(argv=None):
                p=argparse.ArgumentParser()
                p.add_argument('--probes'); p.add_argument('--attempt',type=int); p.add_argument('--out')
                a=p.parse_args(argv)
                assert len(list(Path(a.probes).glob('*/probe.json')))==6
                Path(a.out).write_text(json.dumps({'run_id':'sibling','attempt':a.attempt,
                    'nodes':[],'edges':[],'classes':['zombie']}),encoding='utf-8')
                return 0
        ''')
        self.stub("rag/fetch.py", '''
            import argparse,json
            from pathlib import Path
            def main(argv=None):
                p=argparse.ArgumentParser()
                p.add_argument('--query'); p.add_argument('--k'); p.add_argument('--out')
                a=p.parse_args(argv)
                assert a.k=='5' and 'zombie' in a.query and '9' in a.query and '80' in a.query
                Path(a.out).write_text(json.dumps({'query':a.query,'hits':[
                    {'path':'synthetic','line':1,'snippet':'safe','score':1}]}),encoding='utf-8')
                return 0
        ''')
        self.stub("breadcrumb/compact.py", '''
            import argparse,json
            from pathlib import Path
            def main(argv=None):
                p=argparse.ArgumentParser()
                for name in ('run','context','budget-chars','store-root','out'):
                    p.add_argument('--'+name)
                a=p.parse_args(argv)
                assert a.budget_chars=='60000'
                assert Path(a.store_root).parent == Path(a.context).parent
                assert not (Path(a.context).parent/'verdict.json').exists()
                assert 'synthetic' in Path(a.context).read_text(encoding='utf-8')
                print(json.dumps({'compacted':False,'stub':True}))
                return 0
        ''')
        self.stub("got/breakgate/judge.py", '''
            import argparse,json
            from pathlib import Path
            def main(argv=None):
                p=argparse.ArgumentParser()
                p.add_argument('--graph'); p.add_argument('--out'); p.add_argument('--max-retry')
                a=p.parse_args(argv); assert a.max_retry=='1'
                g=json.loads(Path(a.graph).read_text(encoding='utf-8'))
                assert g['run_id']=='unit' and g['attempt']==0
                Path(a.out).write_text(json.dumps({'verdict':'PROMOTE','score':0.48,
                    'reasons':['synthetic'],'primary_class':'zombie',
                    'next':{'executor':'codex-sol61','why':'synthetic'}}),encoding='utf-8')
                return 3
        ''')
        self.runner_stub()
        with mock.patch.object(got.subprocess, "run", side_effect=AssertionError("no subprocess expected")):
            result = self.run_case("zombie")
        self.assertEqual((result["verdict"], result["exit"]), ("PROMOTE", 3))
        self.assertEqual(result["rag_hits"], 1)
        self.assertTrue(result["breadcrumb"]["stub"])
        self.assertEqual(result["breadcrumb"]["diagnostics"], [])

    def test_import_failure_uses_sibling_cli_without_launching_an_agent(self):
        self.stub("rag/fetch.py", '''
            import argparse,json
            from pathlib import Path
            if __name__ != '__main__':
                raise ImportError('synthetic CLI-only component')
            def main(argv=None):
                p=argparse.ArgumentParser()
                p.add_argument('--query'); p.add_argument('--k'); p.add_argument('--out')
                a=p.parse_args(argv)
                Path(a.out).write_text(json.dumps({'query':a.query,'hits':[
                    {'path':'synthetic','line':1,'snippet':'CLI fallback','score':1}]}),encoding='utf-8')
                return 0
            if __name__=='__main__':
                raise SystemExit(main())
        ''')
        child_run = subprocess.run
        with mock.patch.object(got.subprocess, "run", wraps=child_run) as child:
            result = self.run_case("timeout")
        self.assertEqual(result["rag_hits"], 1)
        self.assertEqual(child.call_count, 1)
        self.assertEqual(child.call_args.args[0][0], sys.executable)

    def test_judge_internal_error_preserves_exit_one(self):
        self.stub("got/breakgate/judge.py", '''
            import argparse,json
            from pathlib import Path
            def main(argv=None):
                p=argparse.ArgumentParser()
                p.add_argument('--graph'); p.add_argument('--out'); p.add_argument('--max-retry')
                a=p.parse_args(argv)
                Path(a.out).write_text(json.dumps({'verdict':None,'error':'internal'}),encoding='utf-8')
                return 1
        ''')
        result = self.run_case("crash")
        self.assertIsNone(result["verdict"])
        self.assertEqual(result["exit"], 1)
        self.assertIsNone(result["next_spec"])

    def test_probe_crash_is_recorded_and_local_fallback_continues(self):
        self.stub("probes/portscan/probe.py", '''
            def main(argv=None):
                raise RuntimeError('private details must not escape')
        ''')
        result = self.run_case("crash")
        self.assertEqual(result["exit"], 3)
        diagnostic = " ".join(result["breadcrumb"]["diagnostics"])
        self.assertIn("RuntimeError", diagnostic)
        self.assertNotIn("private details", diagnostic)

    def test_breadcrumb_threshold_and_raw_context_are_lossless(self):
        for size, expected in ((47999, False), (48000, True)):
            with self.subTest(size=size):
                raw = "가" * size
                result = got._fallback_breadcrumb(raw, "unit", self.out)
                self.assertEqual(result["compacted"], expected)
                self.assertAlmostEqual(result["usage"], size / 60000)
                if expected:
                    path = Path(result["raw_path"])
                    self.assertTrue(path.is_relative_to(self.out))
                    self.assertEqual(path.read_text(encoding="utf-8"), raw)
                    md = (self.out / "breadcrumb" / "breadcrumb.md").read_text(encoding="utf-8")
                    self.assertLessEqual(len(md.splitlines()), 40)

    def test_context_contains_all_probe_graph_rag_json_and_compacts(self):
        self.clean_probes(padding="가" * 9000)
        result = self.run_fixture({})
        expected = "\n".join(path.read_text(encoding="utf-8") for path in
                             [*(self.out / "probes" / name / "probe.json" for name in got.PROBES),
                              self.out / "graph.json", self.out / "rag.json"])
        self.assertEqual((self.out / "context.txt").read_text(encoding="utf-8"), expected)
        self.assertEqual(result["breadcrumb"]["context_chars"], len(expected))
        self.assertEqual(result["breadcrumb"]["budget_chars"], 60000)
        self.assertTrue(result["breadcrumb"]["compacted"])

    def test_fallback_outbox_does_not_overwrite_existing_briefs(self):
        self.run_case("permission")
        self.run_case("permission")
        names = [p.name for p in (self.out / "fallback" / "outbox").glob("*.txt")]
        self.assertEqual(len(names), 2)
        self.assertTrue(any(name.endswith("-2.txt") for name in names))

    def test_fallback_score_is_weighted_and_priority_is_stable(self):
        graph = {"attempt": 0, "classes": ["schema", "zombie", "permission", "crash"],
                 "nodes": [{"kind": "suspect", "score": .8}]}
        verdict = got._fallback_judge(graph)
        self.assertEqual(verdict["primary_class"], "permission")
        self.assertAlmostEqual(verdict["score"], .56)

    def test_cli_argument_contract_rejects_invalid_combinations(self):
        cases = [["--case", "crash", "--live"], ["--live", "--overlay", "no.json"],
                 ["--case", "crash", "--attempt", "-1"], ["--cas", "crash"],
                 ["--case", "unknown"], ["--case", "crash", "--run", "../bad"]]
        for argv in cases:
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    got.main(["--run", "unit", "--out", str(self.out), *argv])
                self.assertEqual(raised.exception.code, 2)
        args = self.args("--case", "crash", "--execute")
        self.assertTrue(args.execute)  # Parsing only; no execution in any test.


if __name__ == "__main__":
    unittest.main()
