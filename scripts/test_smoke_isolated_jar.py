import importlib.util
import json
import socket
from pathlib import Path
import threading
import unittest
import urllib.request
import urllib.error

spec = importlib.util.spec_from_file_location("smoke", Path(__file__).with_name("smoke_isolated_jar.py"))
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


class StreamFailureEvidenceTest(unittest.TestCase):
    def test_stream_error_keeps_only_known_public_codes(self):
        self.assertEqual("chat_oauth_required", smoke.stream_error_code("error", {"data": "chat_oauth_required"}))
        self.assertEqual("backend_timeout", smoke.stream_error_code("message", {"type": "error", "data": "backend_timeout"}))
        self.assertEqual("unclassified_stream_error", smoke.stream_error_code("error", {"data": "upstream raw details"}))
        self.assertIsNone(smoke.stream_error_code("final", {"data": "backend_timeout"}))
        final = {"data": "Public message [chat_oauth_required]"}
        self.assertIsNone(smoke.stream_error_code("final", final))
        self.assertEqual("chat_oauth_required", smoke.stream_error_code("final", final, after_error=True))

    def test_a_closed_stream_can_leave_the_generation_milestone_unobserved(self):
        milestone, ended = threading.Event(), threading.Event()
        ended.set()
        self.assertFalse(smoke.wait_for_stream_milestone(milestone, ended, 30))
        milestone.set()
        self.assertTrue(smoke.wait_for_stream_milestone(milestone, ended, 0))


class LoopbackJarFixtureTest(unittest.TestCase):
    def setUp(self):
        self.fixture = smoke.Fixture()

    def tearDown(self):
        self.fixture.close()
        self.assertFalse(self.fixture.thread.is_alive())

    def request(self, path, model=None):
        data = None if model is None else json.dumps({"model": model, "messages": []}).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(self.fixture.origin+path, data=data), timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as failure:
            return failure.code, None

    def test_failure_mode_requires_different_model_for_fallback_success(self):
        self.fixture.mode = "failure"
        self.assertEqual(404, self.request("/v1/chat/completions", "fixture-primary")[0])
        self.assertEqual(200, self.request("/v1/chat/completions", "fixture-fallback")[0])
        self.assertNotEqual(self.fixture.rows[0]["modelHash"], self.fixture.rows[1]["modelHash"])

    def test_zero_is_an_actual_empty_returned_array(self):
        self.fixture.mode = "zero"
        status, body = self.request("/res/v1/web/search?q=synthetic")
        self.assertEqual(200, status)
        self.assertEqual([], body["web"]["results"])
        self.assertEqual(0, self.fixture.rows[0]["returnedItemsCount"])

    def test_held_response_is_controlled_by_receipt_and_release(self):
        self.fixture.mode = "hold"
        ended = threading.Event()
        def call():
            self.request("/api/chat", "fixture-primary")
            ended.set()
        caller = threading.Thread(target=call)
        caller.start()
        self.assertTrue(self.fixture.received.wait(5))
        self.assertFalse(ended.is_set())
        self.fixture.release.set()
        self.assertTrue(ended.wait(5))
        caller.join(5)

    def test_metadata_or_unknown_endpoint_is_not_counted_as_generation(self):
        self.assertEqual(404, self.request("/v1/models")[0])
        self.assertEqual("unsupported_endpoint", self.fixture.rows[0]["kind"])


class RuntimeEvidenceValidatorTest(unittest.TestCase):
    def hold(self):
        case = dict(mode="hold", requestHash="hash:request", runHash="hash:run", httpStatus=200,
                    stopHttpStatus=200, streamEndedBeforeFixtureRelease=True)
        rows = [dict(kind="model", harnessCaseRequestHash="hash:request")]
        lifecycle = [dict(requestHash="hash:request", event="http_client_started", afterCancel="false"),
                     dict(requestHash="hash:request", event="cancel_accepted", runHash="hash:run")]
        return case, rows, dict(lifecycle=lifecycle, attempts=[])

    def test_stream_closure_without_matching_cancel_is_incomplete(self):
        case, rows, proof = self.hold()
        proof['lifecycle'].pop()
        self.assertFalse(smoke.validate_case(case, rows, proof))

    def test_post_cancel_start_fails_but_late_completion_is_distinguished(self):
        case, rows, proof = self.hold()
        proof['lifecycle'].append(dict(requestHash=case['requestHash'], event='http_client_completed', afterCancel='true'))
        self.assertTrue(smoke.validate_case(case, rows, proof))
        self.assertEqual(1, case['lateCompletions'])
        self.assertEqual('not_observed', case['serverProcessingStopped'])
        proof['lifecycle'].append(dict(requestHash=case['requestHash'], event='http_client_started', afterCancel='true'))
        self.assertFalse(smoke.validate_case(case, rows, proof))

    def test_wrong_request_or_dropped_events_cannot_pass(self):
        case, rows, proof = self.hold()
        proof['lifecycle'][1]['requestHash'] = 'hash:other'
        self.assertFalse(smoke.validate_case(case, rows, proof))
        case, rows, proof = self.hold()
        proof['lifecycle'][0]['dropped'] = '1'
        self.assertFalse(smoke.validate_case(case, rows, proof))

    def test_fallback_requires_role_order_and_different_received_model(self):
        case = dict(mode='failure', requestHash='hash:request', httpStatus=200, fixtureAnswerObserved=True)
        rows = [dict(kind='model', harnessCaseRequestHash='hash:request', status=status, modelHash=model, ordinal=n)
                for n, status, model in [(1,404,'primary'),(2,200,'fallback')]]
        proof = dict(lifecycle=[dict(requestHash='hash:request',event='http_client_started')], attempts=[])
        self.assertFalse(smoke.validate_case(case, rows, proof))
        proof['attempts'] = [dict(requestHash='hash:request',role=role,outcome=outcome,sequence=str(n),
                                  failureClass=failure)
                             for n,role,outcome,failure in [(1,'primary','failed','model_missing'),
                                                           (2,'fallback','success','none')]]
        self.assertTrue(smoke.validate_case(case, rows, proof))
        proof['attempts'][1]['sequence'] = '0'
        self.assertFalse(smoke.validate_case(case, rows, proof))

    def test_ambiguous_provider_response_has_one_failed_attempt_and_no_fallback(self):
        case = dict(mode='ambiguous', requestHash='hash:request', httpStatus=200)
        rows = [dict(kind='model', harnessCaseRequestHash='hash:request', status=503)]
        proof = dict(lifecycle=[dict(requestHash='hash:request',event='http_client_started')],
                     attempts=[dict(requestHash='hash:request',role='primary',outcome='failed',
                                    failureClass='health_down')])
        self.assertTrue(smoke.validate_case(case, rows, proof))
        rows.append(dict(kind='model', harnessCaseRequestHash='hash:request', status=503))
        self.assertFalse(smoke.validate_case(case, rows, proof))
        rows.pop()
        proof['attempts'].append(dict(requestHash='hash:request',role='fallback',outcome='success'))
        self.assertFalse(smoke.validate_case(case, rows, proof))

    def test_provider_zero_without_same_request_final_zero_cannot_pass(self):
        case = dict(mode='zero', requestHash='hash:request', httpStatus=200)
        rows = [dict(kind='search', harnessCaseRequestHash='hash:request', returnedItemsCount=0)]
        proof = dict(lifecycle=[dict(requestHash='hash:request',event='http_client_started')], attempts=[])
        self.assertFalse(smoke.validate_case(case, rows, proof))
        proof['retrieval'] = [dict(requestHash='hash:other', data=dict(stage='RETRIEVAL',failureClass='ZERO_RESULT'))]
        self.assertFalse(smoke.validate_case(case, rows, proof))
        proof['retrieval'] = [dict(requestHash='hash:request', data=data) for data in
            [dict(stage='RETRIEVAL',failureClass='ZERO_RESULT'),dict(webCount=0,ragCount=0)]]
        self.assertTrue(smoke.validate_case(case, rows, proof))


class PreleasedPortsTest(unittest.TestCase):
    def test_fixture_uses_the_port_reserved_by_the_caller(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        fixture = smoke.Fixture(port=port)
        try:
            self.assertEqual(port, fixture.server.server_port)
            with urllib.request.urlopen(fixture.origin+'/control/normal', timeout=5) as response:
                self.assertEqual(200, response.status)
        finally:
            fixture.close()
        self.assertFalse(fixture.thread.is_alive())

    def test_invalid_or_unpaired_ports_fail_before_artifacts_or_processes(self):
        for app, fixture in [(18190, 0), (0, 18191), (18190, 18190),
                             (18180, 18191), (18190, 18182), (-1, 18191),
                             (18190, 65536), (True, 18191)]:
            with self.subTest(app=app, fixture=fixture), self.assertRaises(ValueError):
                smoke.smoke('missing-jar', 'must-not-be-created', app_port=app, fixture_port=fixture)



class HealthStaticModeTest(unittest.TestCase):
    def required(self, name):
        method = getattr(smoke, name, None)
        self.assertTrue(callable(method), "health/static-only contract missing: " + name)
        return method

    def test_health_environment_reads_only_named_os_values_and_creates_no_auth(self):
        from unittest.mock import patch
        class NamedOnly(dict):
            def items(self):
                raise AssertionError("do not enumerate private environment values")
            def __getitem__(self, key):
                if key not in ("SYSTEMROOT", "PATH"):
                    raise AssertionError("private environment read")
                return super().__getitem__(key)
        method = self.required("runtime_environment")
        source = NamedOnly(SYSTEMROOT="system", PATH="path", PRIVATE_CREDENTIAL="never-read")
        with patch.object(smoke.os, "environ", source), patch.object(smoke.secrets, "token_urlsafe", side_effect=AssertionError("auth generation forbidden")):
            env, password = method(health_static_only=True)
        self.assertIsNone(password)
        self.assertEqual({"SYSTEMROOT", "PATH", "APP_CONFIG_IMPORT"}, set(env))
        self.assertEqual("system", env["SYSTEMROOT"])
        self.assertNotIn("PRIVATE_CREDENTIAL", env)

    def test_binding_requires_fresh_jar_compiled_entry_and_source(self):
        import tempfile
        import zipfile
        import hashlib
        method = self.required("verify_runtime_binding")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); (root / "compiled").mkdir()
            source = root / "Source.java"; source.write_text("class Source {}", encoding="utf-8")
            compiled = root / "compiled/Source.class"; compiled.write_bytes(b"compiled")
            asset = root / "view.js"; asset.write_bytes(b"view")
            jar = root / "app.jar"
            with zipfile.ZipFile(jar, "w") as archive:
                archive.writestr("BOOT-INF/classes/Source.class", b"compiled")
                archive.writestr("BOOT-INF/classes/static/view.js", b"view")
            digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
            binding = {"root": str(root), "jarSha256": digest(jar),
                "sources": [{"path": "Source.java", "sha256": digest(source)}],
                "classes": [{"path": "compiled/Source.class", "entry": "BOOT-INF/classes/Source.class", "sha256": digest(compiled)}],
                "assets": [{"path": "view.js", "url": "/view.js", "entry": "BOOT-INF/classes/static/view.js", "sha256": digest(asset)}]}
            manifest = {"schema": "demo1.rag-llm.integrated-source-build.v2",
                "sourceFiles": [{"path": "Source.java", "currentSha256": digest(source), "expectedCandidateSha256": digest(source)}],
                "freshProductClasses": {"Source.class": digest(compiled)},
                "newAssets": [{"path": "view.js", "currentSha256": digest(asset), "expectedCandidateSha256": digest(asset)}]}
            manifest_file = root / "SOURCE-BUILD-MANIFEST.json"
            manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
            binding["sourceBuildManifest"] = {"path": manifest_file.name, "sha256": digest(manifest_file)}
            file = root / "binding.json"; file.write_text(json.dumps(binding), encoding="utf-8")
            from unittest.mock import patch
            with patch.object(smoke, "APPROVED_SOURCE_BUILD_MANIFEST_SHA256", digest(manifest_file), create=True), \
                 patch.object(smoke, "APPROVED_SOURCE_ROOT", root, create=True):
                proof = method(jar, file)
                self.assertEqual(1, proof["classCount"])
                self.assertEqual(1, proof["assetCount"])
                compiled.write_bytes(b"stale")
                with self.assertRaisesRegex(ValueError, "binding_compiled_mismatch"):
                    method(jar, file)
                compiled.write_bytes(b"compiled"); source.write_text("changed", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "binding_source_mismatch"):
                    method(jar, file)

    def test_static_hash_and_terminal_auth_failure_are_not_retried(self):
        import hashlib
        import io
        method = self.required("verify_static_assets")
        expected = hashlib.sha256(b"current").hexdigest()
        calls = []
        class Response(io.BytesIO):
            status = 200
        def request(path, timeout=5):
            calls.append(path); return Response(b"current")
        proof = method(request, [{"url": "/view.js", "sha256": expected}])
        self.assertEqual(1, len(proof)); self.assertEqual(["/view.js"], calls)
        def stale(path, timeout=5): return Response(b"stale")
        with self.assertRaisesRegex(RuntimeError, "served_asset_hash_mismatch"):
            method(stale, [{"url": "/view.js", "sha256": expected}])
        calls.clear()
        def denied(path, timeout=5):
            calls.append(path); raise urllib.error.HTTPError(path, 401, "denied", {}, None)
        with self.assertRaisesRegex(RuntimeError, "terminal_http_401"):
            method(denied, [{"url": "/view.js", "sha256": expected}])
        self.assertEqual(["/view.js"], calls)

    def _run_health_flow(self, late_fixture=False, mutate_jar=False, real_opener=False, netty_owner=None, netty_bindable=True):
        import io
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch
        self.required("runtime_environment"); self.required("verify_runtime_binding")
        class Probe:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def bind(self, address): pass
            def getsockname(self): return ("127.0.0.1", 18190)
        class Process:
            pid = 999999
            returncode = None
            def poll(self): return self.returncode
            def terminate(self):
                self.returncode = 0
                if mutate_jar: jar.write_bytes(b"changed-after-health")
            def wait(self, timeout=None): return self.returncode
        class Response(io.BytesIO):
            status = 200
        class Fixture:
            def __init__(self, port):
                self.server = SimpleNamespace(server_port=port)
                self.rows = []; self.release = threading.Event()
            def close(self):
                if late_fixture: self.rows.append({"phase": "shutdown"})
        calls = []
        class Client:
            def open(self, request, timeout=None):
                calls.append((request.get_method(), request.full_url))
                if request.get_method() != "GET" or "/login" in request.full_url or "/api/" in request.full_url:
                    raise AssertionError("health-only cannot login or generate")
                return Response(b'{"status":"UP"}' if "actuator/health" in request.full_url else b"view")
        original_opener = smoke.urllib.request.build_opener
        def opener(*handlers):
            if real_opener: original_opener(*handlers)
            return Client()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); jar = root / "app.jar"; jar.write_bytes(b"jar")
            binding = {"jarSha256": __import__("hashlib").sha256(b"jar").hexdigest(), "classCount": 1, "assetCount": 1,
                       "assets": [{"url": "/view.js", "sha256": __import__("hashlib").sha256(b"view").hexdigest()}]}
            binding["executionBinding"] = {"mode": "packaged_jar", "artifactPath": str(jar),
                                           "artifactSha256": binding["jarSha256"]}
            backend = SimpleNamespace(process_identity=lambda pid: {"pid": pid, "createTime": 1}, listen_owner=lambda port: netty_owner if port == 18193 else Process.pid, port_bindable=lambda port: netty_bindable)
            with patch.object(smoke.socket, "socket", return_value=Probe()), patch.object(smoke, "Fixture", Fixture), \
                 patch.object(smoke.subprocess, "Popen", return_value=Process()), patch.object(smoke, "AgentPortLease", return_value=backend), \
                 patch.object(smoke, "verify_runtime_binding", return_value=binding), patch.object(smoke.urllib.request, "build_opener", side_effect=opener), \
                 patch.object(smoke, "identity", side_effect=AssertionError("legacy OS query forbidden")), \
                 patch.object(smoke.secrets, "token_urlsafe", side_effect=AssertionError("auth generation forbidden")):
                report = smoke.smoke(jar, root / "output", app_port=18190, fixture_port=18191,
                    health_static_only=True, binding_file=root / "binding.json", management_port=18192, netty_port=18193)
        return report, calls

    def test_health_flow_never_logs_in_or_generates_and_does_not_certify_main(self):
        report, calls = self._run_health_flow()
        self.assertEqual("passed", report["status"])
        self.assertIsNone(report["protectedUnchanged"])
        self.assertTrue(report["ownedProcessExited"])
        self.assertTrue(all(method == "GET" for method, url in calls))
        self.assertEqual([], report["fixtureRequests"])
        self.assertEqual(2, len(calls))

    def test_shutdown_fixture_or_jar_change_cannot_remain_passed(self):
        for options in ({"late_fixture": True}, {"mutate_jar": True}):
            with self.subTest(options=options):
                report, _ = self._run_health_flow(**options)
                self.assertNotEqual("passed", report["status"])

    def test_health_http_opener_never_discovers_private_proxy_environment(self):
        from unittest.mock import patch
        with patch.object(smoke.urllib.request, "getproxies", side_effect=AssertionError("private proxy discovery forbidden")):
            try:
                report, _ = self._run_health_flow(real_opener=True)
            except AssertionError as failure:
                self.fail(str(failure))
        self.assertEqual("passed", report["status"])

    def test_inactive_netty_port_is_observed_and_foreign_listener_rejected(self):
        report, _ = self._run_health_flow(netty_owner=None)
        self.assertEqual("passed", report["status"])
        self.assertEqual({"port": 18193, "observedOwnerPid": None,
                          "status": "reserved_no_listener_observed"}, report["nettyObservation"])
        for owner in (123456, 999999):
            report, _ = self._run_health_flow(netty_owner=owner)
            self.assertNotEqual("passed", report["status"])
        report, _ = self._run_health_flow(netty_owner=None, netty_bindable=False)
        self.assertNotEqual("passed", report["status"])

    def test_health_mode_requires_four_distinct_preleased_allowed_ports(self):
        try:
            smoke.smoke("missing.jar", "must-not-create", app_port=18190, fixture_port=18191,
                health_static_only=True, binding_file="missing.json", management_port=18190, netty_port=18193)
        except TypeError:
            self.fail("health/static-only entry point missing")
        except ValueError as failure:
            self.assertEqual("health_static_requires_four_distinct_preleased_ports", str(failure))
        else:
            self.fail("overlapping management port was accepted")

class ManifestBindingTest(unittest.TestCase):
    """Synthetic ZIPs only: pin the complete F3 delta before any Boot launch."""
    def setUp(self):
        import tempfile
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.entries = {"BOOT-INF/classes/Source.class": b"compiled",
                        "BOOT-INF/classes/Source$Inner.class": b"inner",
                        "BOOT-INF/classes/static/view.js": b"view",
                        "BOOT-INF/classes/static/page.html": b"page"}
        for path, data in {"Source.java": b"class Source {}", "view.js": b"view",
                           "page.html": b"page", "compiled/Source.class": b"compiled",
                           "compiled/Source$Inner.class": b"inner"}.items():
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        self.jar = self.root / "app.jar"
        self.write_jar()
        sources = [{"path": path, "sha256": self.hash_file(path)} for path in ("Source.java", "view.js")]
        assets = [{"path": path, "url": "/" + path, "entry": "BOOT-INF/classes/static/" + path,
                   "sha256": self.hash_file(path)} for path in ("view.js", "page.html")]
        self.manifest = {"schema": "demo1.rag-llm.integrated-source-build.v2",
            "sourceFiles": [{"path": row["path"], "currentSha256": row["sha256"],
                             "expectedCandidateSha256": row["sha256"]} for row in sources],
            "freshProductClasses": {name: self.hash_file("compiled/" + name)
                                    for name in ("Source.class", "Source$Inner.class")},
            "newAssets": [{"path": row["path"], "currentSha256": row["sha256"],
                           "expectedCandidateSha256": row["sha256"]} for row in assets]}
        self.manifest_file = self.root / "SOURCE-BUILD-MANIFEST.json"
        self.manifest_file.write_text(json.dumps(self.manifest), encoding="utf-8")
        self.approved_manifest_sha256 = self.hash_file(self.manifest_file.name)
        self.binding = {"root": str(self.root), "jarSha256": self.hash_file("app.jar"),
            "sourceBuildManifest": {"path": self.manifest_file.name, "sha256": self.hash_file(self.manifest_file.name)},
            "sources": sources, "classes": [{"path": "compiled/" + name,
                "entry": "BOOT-INF/classes/" + name, "sha256": sha}
                for name, sha in self.manifest["freshProductClasses"].items()], "assets": assets}

    def hash_file(self, path):
        import hashlib
        return hashlib.sha256((self.root / path).read_bytes()).hexdigest()

    def write_jar(self, extra=()):
        import zipfile
        import warnings
        with warnings.catch_warnings(), zipfile.ZipFile(self.jar, "w") as archive:
            warnings.simplefilter("ignore", UserWarning)
            for entry, data in [*self.entries.items(), *extra]:
                archive.writestr(entry, data)

    def verify(self):
        import inspect
        from unittest.mock import patch
        binding_file = self.root / "binding.json"
        binding_file.write_text(json.dumps(self.binding), encoding="utf-8")
        # Test-only approval is frozen before mutations and separate from the binding.
        with patch.object(smoke, "APPROVED_SOURCE_BUILD_MANIFEST_SHA256", self.approved_manifest_sha256, create=True), \
             patch.object(smoke, "APPROVED_SOURCE_ROOT", self.root, create=True):
            method = smoke.verify_runtime_binding
            # The R2 baseline has an implicit F3-only API; the new API selects it explicitly.
            profile = {"approval_profile": "f3-20261025-r2"} if "approval_profile" in inspect.signature(method).parameters else {}
            return method(self.jar, binding_file, **profile)

    def test_complete_manifest_bound_delta_passes_and_reports_denominators(self):
        result = self.verify()
        self.assertEqual(self.binding["sourceBuildManifest"]["sha256"], result["sourceBuildManifestSha256"])
        self.assertEqual({"matched": 2, "required": 2}, result["manifestClassCoverage"])

    def test_manifest_reference_is_required(self):
        del self.binding["sourceBuildManifest"]
        with self.assertRaisesRegex(ValueError, "binding_manifest_required"):
            self.verify()

    def test_manifest_is_parsed_from_the_exact_hashed_bytes(self):
        from unittest.mock import patch
        original = Path.read_text
        def read(path, *args, **kwargs):
            if path == self.manifest_file:
                raise AssertionError("manifest must not be reopened after hashing")
            return original(path, *args, **kwargs)
        with patch.object(Path, "read_text", read):
            self.verify()

    def test_all_runtime_modes_require_binding_before_artifacts_or_processes(self):
        from unittest.mock import patch
        output = self.root / "unbound-output"
        with patch.object(smoke, "Fixture", side_effect=AssertionError("fixture must not start")), \
             patch.object(smoke.subprocess, "Popen", side_effect=AssertionError("JVM must not start")):
            with self.assertRaisesRegex(ValueError, "runtime_binding_required"):
                smoke.smoke(self.jar, output)
        self.assertFalse(output.exists())

    def test_normal_runtime_mode_must_validate_supplied_binding(self):
        from unittest.mock import patch
        output = self.root / "bad-binding-output"
        with patch.object(smoke, "verify_runtime_binding", side_effect=ValueError("binding_manifest_required")) as verify, \
             patch.object(smoke, "Fixture", side_effect=AssertionError("fixture must not start")):
            with self.assertRaisesRegex(ValueError, "binding_manifest_required"):
                smoke.smoke(self.jar, output, binding_file=self.root / "binding.json")
        verify.assert_called_once()
        self.assertFalse(output.exists())

    def test_manifest_hash_drift_is_rejected(self):
        self.manifest_file.write_text(json.dumps(self.manifest) + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "binding_manifest_mismatch"):
            self.verify()

    def test_omitted_source_cannot_shrink_the_manifest_denominator(self):
        self.binding["sources"].pop()
        with self.assertRaisesRegex(ValueError, "binding_manifest_source_coverage"):
            self.verify()

    def test_omitted_class_cannot_shrink_the_manifest_denominator(self):
        self.binding["classes"].pop()
        with self.assertRaisesRegex(ValueError, "binding_manifest_class_coverage"):
            self.verify()

    def test_omitted_asset_cannot_shrink_the_manifest_denominator(self):
        self.binding["assets"].pop()
        with self.assertRaisesRegex(ValueError, "binding_manifest_asset_coverage"):
            self.verify()

    def test_duplicate_binding_rows_are_rejected(self):
        for field in ("sources", "classes", "assets"):
            with self.subTest(field=field):
                self.binding[field].append(self.binding[field][0].copy())
                try:
                    with self.assertRaisesRegex(ValueError, "binding_manifest_.*_coverage"):
                        self.verify()
                finally:
                    self.binding[field].pop()

    def test_duplicate_jar_entry_is_rejected_even_with_rehashed_jar(self):
        self.write_jar([("BOOT-INF/classes/Source.class", b"compiled")])
        self.binding["jarSha256"] = self.hash_file("app.jar")
        with self.assertRaisesRegex(ValueError, "binding_jar_duplicate_entry"):
            self.verify()

    def test_undeclared_inner_class_is_rejected(self):
        self.write_jar([("BOOT-INF/classes/Source$Stale.class", b"stale")])
        self.binding["jarSha256"] = self.hash_file("app.jar")
        with self.assertRaisesRegex(ValueError, "binding_manifest_class_coverage"):
            self.verify()

    def test_self_consistent_wrong_class_cannot_override_manifest(self):
        row = self.binding["classes"][0]
        (self.root / row["path"]).write_bytes(b"old-class")
        row["sha256"] = self.hash_file(row["path"])
        self.entries[row["entry"]] = b"old-class"
        self.write_jar()
        self.binding["jarSha256"] = self.hash_file("app.jar")
        with self.assertRaisesRegex(ValueError, "binding_manifest_class_coverage"):
            self.verify()

    def test_self_consistent_wrong_source_cannot_override_manifest(self):
        row = self.binding["sources"][0]
        (self.root / row["path"]).write_bytes(b"class OldSource {}")
        row["sha256"] = self.hash_file(row["path"])
        with self.assertRaisesRegex(ValueError, "binding_manifest_source_coverage"):
            self.verify()

    def test_manifest_candidate_and_current_sha_must_agree(self):
        self.manifest["sourceFiles"][0]["expectedCandidateSha256"] = "0" * 64
        self.manifest_file.write_text(json.dumps(self.manifest), encoding="utf-8")
        self.binding["sourceBuildManifest"]["sha256"] = self.hash_file(self.manifest_file.name)
        # Deliberately approve malformed metadata to exercise the candidate validator.
        self.approved_manifest_sha256 = self.hash_file(self.manifest_file.name)
        with self.assertRaisesRegex(ValueError, "binding_manifest_candidate_mismatch"):
            self.verify()

    def test_joint_manifest_and_binding_scope_shrink_cannot_change_approval(self):
        (self.root / "Other.java").write_bytes(b"class Other {}")
        (self.root / "compiled/Other.class").write_bytes(b"other")
        self.entries["BOOT-INF/classes/Other.class"] = b"other"
        self.write_jar()
        source_sha, class_sha = self.hash_file("Other.java"), self.hash_file("compiled/Other.class")
        self.manifest["sourceFiles"].append({"path": "Other.java", "currentSha256": source_sha, "expectedCandidateSha256": source_sha})
        self.manifest["freshProductClasses"]["Other.class"] = class_sha
        self.binding["sources"].append({"path": "Other.java", "sha256": source_sha})
        self.binding["classes"].append({"path": "compiled/Other.class", "entry": "BOOT-INF/classes/Other.class", "sha256": class_sha})
        self.binding["jarSha256"] = self.hash_file("app.jar")
        self.manifest_file.write_text(json.dumps(self.manifest), encoding="utf-8")
        self.approved_manifest_sha256 = self.hash_file(self.manifest_file.name)
        self.binding["sourceBuildManifest"]["sha256"] = self.approved_manifest_sha256
        self.assertEqual(3, self.verify()["classCount"])
        self.manifest["sourceFiles"].pop()
        self.manifest["freshProductClasses"].pop("Other.class")
        self.manifest["newAssets"].pop()
        for field in ("sources", "classes", "assets"):
            self.binding[field].pop()
        self.manifest_file.write_text(json.dumps(self.manifest), encoding="utf-8")
        self.binding["sourceBuildManifest"]["sha256"] = self.hash_file(self.manifest_file.name)
        with self.assertRaisesRegex(ValueError, "binding_manifest_not_approved"):
            self.verify()

    def test_joint_manifest_and_binding_wrong_class_cannot_change_approval(self):
        self.assertEqual(2, self.verify()["classCount"])
        row = self.binding["classes"][0]
        (self.root / row["path"]).write_bytes(b"reapproved-wrong-class")
        row["sha256"] = self.hash_file(row["path"])
        self.manifest["freshProductClasses"]["Source.class"] = row["sha256"]
        self.entries[row["entry"]] = b"reapproved-wrong-class"
        self.write_jar()
        self.binding["jarSha256"] = self.hash_file("app.jar")
        self.manifest_file.write_text(json.dumps(self.manifest), encoding="utf-8")
        self.binding["sourceBuildManifest"]["sha256"] = self.hash_file(self.manifest_file.name)
        with self.assertRaisesRegex(ValueError, "binding_manifest_not_approved"):
            self.verify()

    def test_jar_path_swap_after_hash_is_rejected(self):
        from unittest.mock import patch
        self.assertEqual(2, self.verify()["classCount"])
        original_read = Path.read_bytes
        swapped = []
        def read(path):
            snapshot = original_read(path)
            if path == self.jar and not swapped:
                swapped.append(True)
                self.entries["META-INF/replaced-after-hash.txt"] = b"replacement"
                self.write_jar()
            return snapshot
        with patch.object(Path, "read_bytes", read):
            with self.assertRaisesRegex(ValueError, "binding_jar_changed_during_verification"):
                self.verify()
        self.assertEqual([True], swapped)

    def test_zip_parser_receives_the_exact_hashed_byte_snapshot(self):
        import hashlib
        import io
        from unittest.mock import patch
        original_zip = smoke.zipfile.ZipFile
        observed = []
        def open_zip(file, *args, **kwargs):
            self.assertIsInstance(file, io.BytesIO)
            observed.append(hashlib.sha256(file.getvalue()).hexdigest())
            return original_zip(file, *args, **kwargs)
        with patch.object(smoke.zipfile, "ZipFile", side_effect=open_zip):
            self.assertEqual(2, self.verify()["classCount"])
        self.assertEqual([self.binding["jarSha256"]], observed)

    def test_asset_cannot_be_remapped_to_an_unserved_alias(self):
        row = self.binding["assets"][0]
        row["url"] = "/alias.js"
        row["entry"] = "BOOT-INF/classes/static/alias.js"
        self.entries[row["entry"]] = b"view"
        self.write_jar()
        self.binding["jarSha256"] = self.hash_file("app.jar")
        with self.assertRaisesRegex(ValueError, "binding_manifest_asset_coverage"):
            self.verify()

    def test_private_binding_paths_are_rejected_before_read(self):
        from unittest.mock import patch
        for relative in ("auth.json", ".env", ".secrets/binding.json"):
            with self.subTest(path=relative), patch.object(Path, "read_bytes", side_effect=AssertionError("private read")):
                with self.assertRaisesRegex(ValueError, "binding_private_path_forbidden"):
                    smoke.verify_runtime_binding(self.jar, self.root / relative)


class GeneralApprovalProfileTest(unittest.TestCase):
    def setUp(self):
        self.bundle = ManifestBindingTest()
        self.bundle.setUp()
        self.addCleanup(self.bundle.doCleanups)

    def binding_file(self):
        path = self.bundle.root / "binding.json"
        path.write_text(json.dumps(self.bundle.binding), encoding="utf-8")
        return path

    def parse(self, *extra):
        method = getattr(smoke, "parse_args", None)
        self.assertTrue(callable(method), "pure CLI parser required")
        return method(["--jar", "input.jar", "--output", "unused-output", "--binding-file", "binding.json", *extra])

    def test_other_valid_manifest_keeps_general_api_compatibility(self):
        from unittest.mock import patch
        # Match the trusted root while deliberately keeping a different manifest digest.
        self.assertNotEqual(smoke.APPROVED_SOURCE_BUILD_MANIFEST_SHA256, self.bundle.approved_manifest_sha256)
        with patch.object(smoke, "APPROVED_SOURCE_ROOT", self.bundle.root):
            proof = smoke.verify_runtime_binding(self.bundle.jar, self.binding_file())
        self.assertEqual(2, proof["classCount"])
        self.assertEqual(2, proof["assetCount"])
        self.assertEqual("self-consistency", proof["approvalProfile"])
        self.assertEqual("NOT_REQUESTED", proof["manifestApproval"])
        self.assertEqual("candidate_declared_delta_self_consistency_only", proof["bindingScope"])

    def test_candidate_approval_claim_cannot_promote_general_profile(self):
        self.bundle.manifest["approvalProfile"] = "f3-20261025-r2"
        self.bundle.manifest_file.write_text(json.dumps(self.bundle.manifest), encoding="utf-8")
        self.bundle.binding["sourceBuildManifest"]["sha256"] = self.bundle.hash_file(self.bundle.manifest_file.name)
        self.bundle.binding["approvalProfile"] = "f3-20261025-r2"
        self.bundle.binding["manifestApproval"] = "MATCHED_HISTORICAL_SNAPSHOT"
        proof = smoke.verify_runtime_binding(self.bundle.jar, self.binding_file())
        self.assertEqual("self-consistency", proof["approvalProfile"])
        self.assertEqual("NOT_REQUESTED", proof["manifestApproval"])
        self.assertEqual("candidate_declared_self_consistency_only", proof["approvalBasis"])

    def test_explicit_f3_rejects_other_manifest_without_fallback(self):
        import inspect
        from unittest.mock import patch
        method = smoke.verify_runtime_binding
        profile = {"approval_profile": "f3-20261025-r2"} if "approval_profile" in inspect.signature(method).parameters else {}
        with patch.object(smoke, "APPROVED_SOURCE_ROOT", self.bundle.root):
            with self.assertRaisesRegex(ValueError, "binding_manifest_not_approved"):
                method(self.bundle.jar, self.binding_file(), **profile)

    def test_api_rejects_unknown_approval_profile(self):
        with self.assertRaisesRegex(ValueError, "binding_approval_profile_invalid"):
            smoke.verify_runtime_binding(self.bundle.jar, self.binding_file(), approval_profile="candidate-approved")

    def test_cli_defaults_to_general_self_consistency(self):
        self.assertEqual("self-consistency", self.parse().approval_profile)

    def test_cli_explicitly_selects_historical_f3(self):
        self.assertEqual("f3-20261025-r2", self.parse("--approval-profile", "f3-20261025-r2").approval_profile)

    def test_cli_rejects_unknown_approval_profile(self):
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as failure:
            self.parse("--approval-profile", "candidate-approved")
        self.assertEqual(2, failure.exception.code)


if __name__ == "__main__":
    unittest.main()
