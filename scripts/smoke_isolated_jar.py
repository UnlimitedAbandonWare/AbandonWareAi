"""Bounded packaged-JAR smoke using owned H2 memory, temp files and loopback HTTP fixtures.

Preserves application authentication. No inherited provider credentials or JVM options.
Fixture receipt proves only this local server received an HTTP request.
"""
import argparse
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.cookiejar
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
import urllib.parse
import uuid
import zipfile
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.agent_port_lease import AgentPortLease

# Only the explicitly selected historical F3 profile uses these independent pins.
# Self-consistency does not approve a manifest; candidate metadata selects no policy.
APPROVAL_PROFILES = ("self-consistency", "f3-20261025-r2")
APPROVED_SOURCE_ROOT = Path(__file__).resolve().parents[1]
APPROVED_SOURCE_BUILD_MANIFEST_SHA256 = "73cdb2816b711f9754a865aa8004b6af1ec7a2e03f6cd34a93489e6b4c2f9214"


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def read_proof(log_path):
    fields = {"requestHash", "executionHash", "runHash", "logicalCallOrdinal", "attemptSequence",
              "eventSequence", "event", "boundary", "observedAtEpochMs", "afterCancel", "dropped",
              "providerReceiptObserved", "sequence", "role", "outcome", "failureClass", "terminalClass"}
    result = {"lifecycle": [], "attempts": [], "retrieval": [], "transportCancellation": []}
    for line in Path(log_path).read_text(encoding="utf-8", errors="replace").splitlines():
        if "[LLM_TRANSPORT_CANCEL]" in line:
            result["transportCancellation"].append({k: v for k, v in re.findall(r"(\w+)=([^\s,]+)", line)
                if k in {"runHash", "transport", "forwarding", "providerCompletion"}})
        if line.startswith('{'):
            try:
                event = json.loads(line)
                data = event.get('data', {})
                if data.get('stage') == 'RETRIEVAL' or event.get('where') == 'ChatWorkflow.promptBuild':
                    result['retrieval'].append(dict(requestHash=event.get('requestId'),
                        data={k: v for k, v in data.items() if k in {
                            'stage', 'failureClass', 'reasonCode', 'webCount', 'ragCount', 'citableEvidenceCount'}}))
            except (ValueError, TypeError, AttributeError):
                pass
        kind = "lifecycle" if "[LLM_REQUEST_LIFECYCLE]" in line else "attempts" if "[LLM_REQUEST_PROOF]" in line else None
        if kind:
            result[kind].append({k: v for k, v in re.findall(r"(\w+)=([^\s,]+)", line) if k in fields})
    return result


def validate_case(case, receipts, proof):
    """Join actual request hashes; receipt association is explicitly serialized-harness scope."""
    request_hash = case["requestHash"]
    lifecycle = [r for r in proof["lifecycle"] if r.get("requestHash") == request_hash]
    attempts = [r for r in proof["attempts"] if r.get("requestHash") == request_hash]
    case["lifecycle"] = lifecycle[:128]
    case["attemptProof"] = attempts[:128]
    case["lifecycleDropped"] = max([int(r.get("dropped", 0)) for r in lifecycle] + [max(0, len(lifecycle)-128)])
    case["attemptProofDropped"] = max(0, len(attempts)-128)
    rows = [r for r in receipts if r.get("harnessCaseRequestHash") == request_hash]
    models = [r for r in rows if r["kind"] == "model"]
    searches = [r for r in rows if r["kind"] == "search"]
    starts = [r for r in lifecycle if r.get("event") == "http_client_started"]
    errors = []
    if case.get("httpStatus") != 200 or case.get("errorType"):
        errors.append("http_stream_incomplete")
    if not starts or case["lifecycleDropped"] or case["attemptProofDropped"]:
        errors.append("request_lifecycle_missing_or_dropped")
    if case["mode"] == "normal":
        if not models or not case.get("fixtureAnswerObserved"):
            errors.append("normal_fixture_answer_missing")
    elif case["mode"] == "zero":
        if not searches or any(r.get("returnedItemsCount") != 0 for r in searches):
            errors.append("actual_zero_receipt_missing")
        retrieval = [r['data'] for r in proof.get('retrieval', []) if r.get('requestHash') == request_hash]
        case['retrievalProof'] = retrieval[:32]
        if not any(r.get('stage') == 'RETRIEVAL' and r.get('failureClass') == 'ZERO_RESULT' for r in retrieval):
            errors.append('final_retrieval_zero_missing')
        if not any(r.get('webCount') == 0 and r.get('ragCount') == 0 for r in retrieval):
            errors.append('final_prompt_zero_counts_missing')
    elif case["mode"] == "failure":
        primary = [r for r in attempts if r.get("role") == "primary" and r.get("outcome") == "failed"]
        fallback = [r for r in attempts if r.get("role") == "fallback" and r.get("outcome") == "success"]
        ordered = any(int(p.get("sequence", 0)) < int(f.get("sequence", 0)) for p in primary for f in fallback)
        failed = [r for r in models if r.get("status") == 503]
        succeeded = [r for r in models if r.get("status") == 200]
        receipt_ordered = any(p["ordinal"] < f["ordinal"] and p["modelHash"] != f["modelHash"] for p in failed for f in succeeded)
        if not ordered or not receipt_ordered or not case.get("fixtureAnswerObserved"):
            errors.append("primary_failure_to_fallback_success_missing")
    elif case["mode"] == "hold":
        accepted = [r for r in lifecycle if r.get("event") == "cancel_accepted" and r.get("runHash") == case.get("runHash")]
        after_starts = [r for r in lifecycle if r.get("afterCancel") == "true" and r.get("event") in ("application_call_intent", "http_client_started")]
        case["postCancelNewStarts"] = len(after_starts)
        case["lateCompletions"] = sum(r.get("afterCancel") == "true" and r.get("event") == "http_client_completed" for r in lifecycle)
        case["serverProcessingStopped"] = "not_observed"
        case["fixturePeerDisconnectObserved"] = any(r.get("peerDisconnectedObserved", False) for r in models)
        case["transportCancellation"] = [r for r in proof.get("transportCancellation", []) if r.get("runHash") == case.get("runHash")]
        if not accepted or after_starts or not models or case.get("stopHttpStatus") != 200 or not case.get("streamEndedBeforeFixtureRelease"):
            errors.append("accepted_cancel_and_no_new_start_missing")
    case["validationErrors"] = errors
    case["assertionsPassed"] = not errors
    return not errors


def identity(pids):
    if os.name != "nt":
        return []
    ids = ",".join(str(int(pid)) for pid in pids)
    command = "$r=@();foreach($n in @("+ids+")){$p=Get-Process -Id $n -ErrorAction SilentlyContinue;if($p){$ports=@(Get-NetTCPConnection -State Listen -OwningProcess $n -ErrorAction SilentlyContinue|Select-Object -ExpandProperty LocalPort -Unique|Sort-Object);$r+=@{pid=$p.Id;name=$p.ProcessName;startedAt=$p.StartTime.ToUniversalTime().ToString('o');ports=$ports}}};ConvertTo-Json -InputObject @($r) -Depth 4 -Compress"
    result = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


class Fixture:
    def __init__(self, port=0):
        self.mode = "normal"
        self.case_request_hash = None
        self.rows = []
        self.lock = threading.Lock()
        self.received = threading.Event()
        self.release = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path.startswith("/control/"):
                    owner.mode = self.path.rsplit("/", 1)[-1]
                    owner.received.clear()
                    owner.release.clear()
                    return self.send_json(200, {"mode": owner.mode})
                self.handle_call({})

            def do_POST(self):
                size = int(self.headers.get("Content-Length", "0"))
                if size > 2_000_000:
                    return self.send_json(413, {})
                try:
                    request = json.loads(self.rfile.read(size))
                except ValueError:
                    return self.send_json(400, {})
                self.handle_call(request)

            def handle_call(self, request):
                model = str(request.get("model", ""))
                path = urllib.parse.urlparse(self.path).path
                is_search = path == "/res/v1/web/search"
                if not is_search and path not in ("/v1/chat/completions", "/api/chat"):
                    with owner.lock:
                        owner.rows.append(dict(kind="unsupported_endpoint", path=path, startedAt=now()))
                    return self.send_json(404, {})
                row = dict(kind="search" if is_search else "model", startedAt=now(),
                           modelHash=digest(model), mode=owner.mode, receiptScope="local_fixture",
                           harnessCaseRequestHash=owner.case_request_hash,
                           correlationScope="serialized_harness_case_not_forwarded_header")
                with owner.lock:
                    row["ordinal"] = len(owner.rows)+1
                    owner.rows.append(row)
                if not is_search and owner.mode == "hold":
                    owner.received.set()
                    owner.release.wait(60)
                if is_search:
                    results = [] if owner.mode == "zero" else [
                        {"title": "Fixture document "+str(n), "description": "Synthetic verification evidence.",
                         "url": owner.origin+"/document/"+str(n)} for n in range(3)]
                    status, body = 200, {"web": {"results": results}}
                    row["returnedItemsCount"] = len(results)
                elif owner.mode == "failure" and "primary" in model:
                    status, body = 503, {"error": {"message": "synthetic unavailable", "type": "fixture"}}
                elif self.path.startswith("/api/chat"):
                    status, body = 200, {"model": model, "message": {"role": "assistant", "content": "Fixture verification answer."}, "done": True, "prompt_eval_count": 3, "eval_count": 3}
                else:
                    status, body = 200, {"id": "fixture-completion", "object": "chat.completion", "created": 1,
                        "model": model, "choices": [{"index": 0, "message": {"role": "assistant", "content": "Fixture verification answer."}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 3, "completion_tokens": 3, "total_tokens": 6}}
                row["status"] = status
                try:
                    self.send_json(status, body)
                    row["responseWrittenAt"] = now()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    row["peerDisconnectedObserved"] = True
                finally:
                    row["finishedAt"] = now()

            def send_json(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.origin = "http://127.0.0.1:"+str(self.server.server_port)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)


def runtime_environment(health_static_only=False):
    # Read named OS values only; never enumerate provider/private environment values.
    allowed = {"SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "COMSPEC", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "JAVA_HOME"}
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env["APP_CONFIG_IMPORT"] = "optional:classpath:application-llm.yaml"
    password = None
    if not health_static_only:
        password = secrets.token_urlsafe(24)
        env.update(LMS_ADMIN_BOOTSTRAP_PASSWORD=password,
                   SECURITY_ADMIN_SECRET=secrets.token_urlsafe(24), SECURITY_REMEMBER_ME_KEY=secrets.token_urlsafe(24))
    return env, password


def verify_runtime_binding(jar, binding_file, *, approval_profile="self-consistency", execution_output=None):
    """Check one byte snapshot; approval is an explicit policy, not later execution."""
    if approval_profile not in APPROVAL_PROFILES:
        raise ValueError("binding_approval_profile_invalid")
    historical_f3 = approval_profile == "f3-20261025-r2"
    binding_file = Path(binding_file).resolve()
    if any(part.lower() in ("auth.json", ".secrets") or part.lower().startswith(".env") for part in binding_file.parts):
        raise ValueError("binding_private_path_forbidden")
    binding_bytes = binding_file.read_bytes()
    binding = json.loads(binding_bytes)
    if binding.get("selectedExecutionPath", "packaged_jar") != "packaged_jar":
        raise ValueError("binding_execution_path_mismatch")
    root = Path(binding["root"]).resolve()
    if historical_f3 and root != APPROVED_SOURCE_ROOT.resolve():
        raise ValueError("binding_root_not_approved")
    def declared_file(relative, extensions):
        relative = Path(relative)
        path = (root / relative).resolve()
        if relative.is_absolute() or not path.is_relative_to(root) or path.suffix not in extensions or any(part.startswith(".") or part.lower() == "auth.json" for part in (*relative.parts, *path.relative_to(root).parts)):
            raise ValueError("binding_path_outside_declared_source")
        return path
    jar = Path(jar).resolve()
    if not jar.is_relative_to(root):
        raise ValueError("binding_jar_mismatch")
    jar_bytes = jar.read_bytes()
    jar_sha256 = hashlib.sha256(jar_bytes).hexdigest()
    if jar_sha256 != binding["jarSha256"]:
        raise ValueError("binding_jar_mismatch")
    if not all(binding.get(key) for key in ("sources", "classes", "assets")):
        raise ValueError("binding_sources_classes_assets_required")
    reference = binding.get("sourceBuildManifest")
    if not isinstance(reference, dict) or not reference.get("path") or not reference.get("sha256"):
        raise ValueError("binding_manifest_required")
    manifest_bytes = declared_file(reference["path"], {".json"}).read_bytes()
    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    if manifest_sha256 != reference["sha256"]:
        raise ValueError("binding_manifest_mismatch")
    if historical_f3 and manifest_sha256 != APPROVED_SOURCE_BUILD_MANIFEST_SHA256:
        raise ValueError("binding_manifest_not_approved")
    manifest = json.loads(manifest_bytes)
    if manifest.get("schema") != "demo1.rag-llm.integrated-source-build.v2":
        raise ValueError("binding_manifest_schema_invalid")
    if manifest.get("selectedExecutionPath", "packaged_jar") != "packaged_jar":
        raise ValueError("binding_execution_path_mismatch")

    def unique_hashes(rows, key, hash_key, reason):
        try:
            values = {row[key]: row[hash_key] for row in rows}
            if not values or len(values) != len(rows) or any(
                    not isinstance(k, str) or not isinstance(v, str) or not re.fullmatch(r"[0-9a-f]{64}", v)
                    for k, v in values.items()):
                raise ValueError(reason)
            return values
        except (KeyError, TypeError):
            raise ValueError(reason) from None

    expected_sources = unique_hashes(manifest.get("sourceFiles", []), "path", "currentSha256", "binding_manifest_source_coverage")
    expected_assets = unique_hashes(manifest.get("newAssets", []), "path", "currentSha256", "binding_manifest_asset_coverage")
    if any(row.get("expectedCandidateSha256") != row["currentSha256"]
           for row in manifest["sourceFiles"] + manifest["newAssets"]):
        raise ValueError("binding_manifest_candidate_mismatch")
    for field, expected in (("sources", expected_sources), ("assets", expected_assets)):
        reason = "binding_manifest_" + ("source" if field == "sources" else "asset") + "_coverage"
        if unique_hashes(binding[field], "path", "sha256", reason) != expected:
            raise ValueError(reason)
    product_classes = manifest.get("freshProductClasses", {})
    if not isinstance(product_classes, dict) or not product_classes:
        raise ValueError("binding_manifest_class_coverage")
    expected_classes = {"BOOT-INF/classes/" + name: sha for name, sha in product_classes.items()}
    if unique_hashes(binding["classes"], "entry", "sha256", "binding_manifest_class_coverage") != expected_classes:
        raise ValueError("binding_manifest_class_coverage")
    for row in binding["sources"]:
        if hashlib.sha256(declared_file(row["path"], {".java", ".js", ".cjs", ".kts"}).read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError("binding_source_mismatch")
    with zipfile.ZipFile(io.BytesIO(jar_bytes)) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError("binding_jar_duplicate_entry")
        families = {entry[:-6].split("$", 1)[0] for entry in expected_classes}
        related_classes = {name for name in names if name.endswith(".class") and
                           name[:-6].split("$", 1)[0] in families}
        if related_classes != set(expected_classes):
            raise ValueError("binding_manifest_class_coverage")
        for row in binding["classes"]:
            if hashlib.sha256(declared_file(row["path"], {".class"}).read_bytes()).hexdigest() != row["sha256"]:
                raise ValueError("binding_compiled_mismatch")
            if not row["entry"].startswith("BOOT-INF/classes/") or ".." in Path(row["entry"]).parts or hashlib.sha256(archive.read(row["entry"])).hexdigest() != row["sha256"]:
                raise ValueError("binding_jar_class_mismatch")
        for row in binding["assets"]:
            source_asset = Path(row["path"]).as_posix().removeprefix("main/resources/static/")
            if row["entry"] != "BOOT-INF/classes/static/" + source_asset:
                raise ValueError("binding_manifest_asset_coverage")
            url = urllib.parse.urlsplit(row["url"])
            if url.scheme or url.netloc or url.query or url.fragment or not url.path.startswith("/") or ".." in Path(url.path).parts or row["entry"] != "BOOT-INF/classes/static" + url.path:
                raise ValueError("binding_static_url_invalid")
            if hashlib.sha256(declared_file(row["path"], {".js", ".css", ".html"}).read_bytes()).hexdigest() != row["sha256"] or hashlib.sha256(archive.read(row["entry"])).hexdigest() != row["sha256"]:
                raise ValueError("binding_jar_asset_mismatch")
    # This observes the path again; it cannot make a later java -jar atomic.
    if hashlib.sha256(jar.read_bytes()).hexdigest() != jar_sha256:
        raise ValueError("binding_jar_changed_during_verification")
    return dict(jarSha256=jar_sha256, jarSnapshotSha256=jar_sha256, jarPathRecheckMatched=True,
                sourceCount=len(binding["sources"]),
                classCount=len(binding["classes"]), assetCount=len(binding["assets"]), assets=binding["assets"],
                sourceBuildManifestSha256=manifest_sha256,
                approvalProfile=approval_profile,
                manifestApproval="MATCHED_HISTORICAL_SNAPSHOT" if historical_f3 else "NOT_REQUESTED",
                approvalBasis="code_pinned_historical_F3_digest_and_root" if historical_f3 else "candidate_declared_self_consistency_only",
                manifestClassCoverage=dict(matched=len(expected_classes), required=len(expected_classes)),
                bindingScope="historical_F3_delta_not_current_product_approval" if historical_f3 else "candidate_declared_delta_self_consistency_only",
                bindingSha256=hashlib.sha256(binding_bytes).hexdigest(),
                selectedExecutionPath="packaged_jar",
                executionBinding=dict(mode="packaged_jar", artifactPath=str(jar), artifactSha256=jar_sha256,
                    sourceBuildManifestSha256=manifest_sha256,
                    inputBindingSha256=hashlib.sha256(binding_bytes).hexdigest(),
                    coverage=dict(sources=len(binding["sources"]), classes=len(binding["classes"]), resources=len(binding["assets"])),
                    outputPath=str(Path(execution_output).resolve() / "runtime.json") if execution_output is not None else None,
                    outputObservation="NOT_OBSERVED_BY_FILE_BINDING"))


def verify_static_assets(request, assets):
    rows = []
    for asset in assets:
        try:
            with request(asset["url"], timeout=5) as response:
                actual = hashlib.sha256(response.read()).hexdigest()
                if response.status != 200 or actual != asset["sha256"]:
                    raise RuntimeError("served_asset_hash_mismatch")
                rows.append(dict(url=asset["url"], httpStatus=response.status, sha256=actual))
        except urllib.error.HTTPError as failure:
            raise RuntimeError("terminal_http_" + str(failure.code)) from None
    return rows


class NoVerificationRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        raise RuntimeError("terminal_http_redirect_" + str(code))


def smoke(jar, output, java="java", browser_seconds=0, protected_pids=(), local_llm_budget=False,
          app_port=0, fixture_port=0, health_static_only=False, binding_file=None, management_port=0, netty_port=0,
          approval_profile="self-consistency"):
    if health_static_only:
        ports = (app_port, fixture_port, management_port, netty_port)
        if len(set(ports)) != 4 or any(type(p) is not int or not 18190 <= p <= 18199 for p in ports):
            raise ValueError("health_static_requires_four_distinct_preleased_ports")
        if protected_pids or not binding_file:
            raise ValueError("health_static_requires_binding_and_self_owned_process_only")
    # The caller acquires both owner/session leases before invoking this runner
    # and releases them only after its owned processes/listeners have closed.
    if type(app_port) is not int or type(fixture_port) is not int:
        raise ValueError("verification_ports_must_be_integers")
    if app_port or fixture_port:
        if (not all(1024 <= p <= 65535 and p not in (18180, 18181, 18182)
                    for p in (app_port, fixture_port)) or app_port == fixture_port):
            raise ValueError("verification_ports_must_be_distinct_paired_unprotected_loopback_ports")
        for p in (app_port, fixture_port):
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", p))
    if not binding_file:
        raise ValueError("runtime_binding_required")
    jar, output = Path(jar).resolve(), Path(output).resolve()
    binding = verify_runtime_binding(jar, binding_file, approval_profile=approval_profile, execution_output=output)
    jar_hash = binding["jarSha256"]
    if hashlib.sha256(jar.read_bytes()).hexdigest() != jar_hash:
        raise ValueError("runtime_binding_changed_before_launch")
    output.mkdir(parents=True, exist_ok=False)
    run_id = uuid.uuid4().hex
    temp_parent = Path(tempfile.gettempdir()).resolve()
    owned = Path(tempfile.mkdtemp(prefix="awx-jar-verify-", dir=temp_parent)).resolve()
    (owned / ".verification-owner").write_text(run_id)
    fixture = Fixture(port=fixture_port)
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", app_port))
        port = reservation.getsockname()[1]
    report = dict(runId=run_id, startedAt=now(), status="starting", jarSha256=jar_hash,
                  execution="packaged_jar", evidenceScope="local_http_fixture", serverPort=port,
                  selectedExecutionPath="packaged_jar", executionBinding=dict(binding["executionBinding"], runId=run_id),
                  ownedWorkingDirectory=str(owned), dataSource="jdbc:h2:mem:verification_"+run_id,
                  fixturePort=fixture.server.server_port, buildBinding=binding, approvalProfile=approval_profile,
                  protectedBefore=None if health_static_only else identity(protected_pids), cases=[])
    if health_static_only:
        report.update(evidenceScope="isolated_health_static_self_owned_only", buildBinding=binding,
                      protectedEvidence="not_requested_not_certified", authCredentialsGenerated=False)
    app = None
    backend = AgentPortLease(Path(__file__).resolve().parents[1]) if health_static_only else None
    def own_process():
        if not health_static_only:
            return identity([app.pid])
        row = backend.process_identity(app.pid)
        if row is None or row.get("createTime") is None:
            raise RuntimeError("owned_process_identity_unproven")
        return [row]

    def persist():
        (output / "runtime.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")

    cookies = http.cookiejar.CookieJar()
    handlers = [urllib.request.HTTPCookieProcessor(cookies)]
    if health_static_only:
        handlers.extend([NoVerificationRedirect(), urllib.request.ProxyHandler({})])
    client = urllib.request.build_opener(*handlers)
    base = "http://127.0.0.1:"+str(port)

    def request(path, body=None, headers=None, timeout=45, port_override=None):
        headers = dict(headers or {})
        if body is not None:
            headers.setdefault("Content-Type", "application/json")
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
        csrf = next((c.value for c in cookies if c.name == "XSRF-TOKEN"), None)
        if csrf:
            headers["X-XSRF-TOKEN"] = csrf
        if port_override is not None and port_override != management_port:
            raise ValueError("request_port_not_owned_management")
        target = base if port_override is None else "http://127.0.0.1:" + str(port_override)
        try:
            return client.open(urllib.request.Request(target+path, data=body, headers=headers), timeout=timeout)
        except urllib.error.HTTPError as failure:
            if health_static_only and failure.code in (401, 403, 429):
                raise RuntimeError("terminal_http_" + str(failure.code)) from None
            raise

    try:
        env, password = runtime_environment(health_static_only)
        profiles = ["local", "local-llm", "verification"] if local_llm_budget else ["local", "verification"]
        command = [java, "-Xms128m", "-Xmx1024m", "-jar", str(jar), "--spring.profiles.active="+",".join(profiles),
            "--spring.config.location=classpath:/", "--verification.run-id="+run_id,
            "--verification.root="+str(owned), "--verification.fixture-port="+str(fixture.server.server_port),
            "--verification.server-port="+str(port)]
        if health_static_only:
            command.extend(["--management.server.port="+str(management_port), "--netty.port="+str(netty_port)])
        report["command"] = {"mode": "java_-jar", "profiles": profiles,
            "argumentCount": len(command), "argumentSha256": digest(json.dumps(command)), "inheritedProviderCredentials": False,
            "workingDirectory": "owned_temporary", "database": "unique_h2_memory", "vectorStore": "memory", "embedding": "none"}
        with (output / "application.log").open("wb") as log:
            app = subprocess.Popen(command, cwd=owned, env=env, stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        report["pid"] = app.pid
        report["process"] = own_process()
        persist()
        deadline = time.monotonic()+180
        while time.monotonic() < deadline:
            if app.poll() is not None:
                raise RuntimeError("application_exited_before_ready:"+str(app.returncode))
            try:
                with request("/actuator/health" if health_static_only else "/login", timeout=2,
                             port_override=management_port if health_static_only else None) as response:
                    page = response.read().decode("utf-8", "replace")
                    if response.status == 200:
                        break
            except (OSError, urllib.error.URLError):
                threading.Event().wait(0.5)
        else:
            raise RuntimeError("application_startup_timeout")
        current_process = own_process()
        if health_static_only:
            if current_process != report["process"]:
                raise RuntimeError("owned_process_identity_changed")
            ports = {str(p): backend.listen_owner(p) for p in (app_port, management_port)}
            if any(pid != app.pid for pid in ports.values()):
                raise RuntimeError("owned_listener_pid_mismatch")
            if json.loads(page).get("status") != "UP":
                raise RuntimeError("isolated_health_not_up")
            report["health"] = dict(httpStatus=200, status="UP")
            report["ownedListeners"] = ports
            # No active Netty server consumes netty.port in the current sourceSets.
            # A reserved port is not service coverage; positive bindability also
            # distinguishes an empty port from an inconclusive listener query.
            netty_owner = backend.listen_owner(netty_port)
            if netty_owner is not None or not backend.port_bindable(netty_port):
                raise RuntimeError("unexpected_or_unproven_netty_listener")
            report["nettyObservation"] = dict(port=netty_port, observedOwnerPid=None,
                status="reserved_no_listener_observed")
            report["servedAssets"] = verify_static_assets(request, binding["assets"])
            if fixture.rows:
                raise RuntimeError("health_static_fixture_request_forbidden")
            # Recheck on-disk sources/classes/JAR after the HTTP read, while ownership is held.
            verify_runtime_binding(jar, binding_file, approval_profile=approval_profile)
            if app.poll() is not None or own_process() != current_process:
                raise RuntimeError("owned_process_identity_changed")
            report["status"] = "passed"
            return report
        report["process"] = current_process
        token = re.search(r'name="_csrf"[^>]*value="([^"]+)"', page)
        fields = {"username": "admin", "password": password}
        if token:
            fields["_csrf"] = token.group(1)
        with request("/login", urllib.parse.urlencode(fields).encode(), {"Content-Type": "application/x-www-form-urlencoded"}) as response:
            report["loginRedirectPath"] = urllib.parse.urlparse(response.url).path
            if "error" in response.url:
                raise RuntimeError("isolated_admin_login_failed")
        password = None
        report["status"] = "running_cases"
        persist()

        for mode in ("normal", "zero", "failure", "hold"):
            fixture.mode = mode
            fixture.received.clear()
            fixture.release.clear()
            case = dict(mode=mode, startedAt=now(), fixtureStartOrdinal=len(fixture.rows)+1, events=[])
            report["cases"].append(case)
            session = {}
            ready = threading.Event()
            ended = threading.Event()
            request_id = uuid.uuid4().hex
            case["requestIdHash"] = digest(request_id)
            case["requestHash"] = "hash:"+digest(request_id)[:12]
            fixture.case_request_hash = case["requestHash"]

            def consume():
                try:
                    body = {"message": "합성 검증 문서 "+mode, "model": "llmrouter.gemma",
                            "useRag": mode == "zero", "useWebSearch": mode == "zero",
                            "searchMode": "FORCE_LIGHT" if mode == "zero" else "OFF"}
                    with request("/api/chat/stream", body, {"X-Request-Id": request_id}, timeout=60) as response:
                        case["httpStatus"] = response.status
                        event = "message"
                        answer_parts = []
                        for raw in response:
                            line = raw.decode("utf-8", "replace").strip()
                            if line.startswith("event:"):
                                event = line[6:].strip()
                            if line.startswith("data:"):
                                value = line[5:].strip()
                                case["events"].append(event)
                                try:
                                    data = json.loads(value)
                                except ValueError:
                                    data = {}
                                if isinstance(data, dict) and (event == "session" or data.get("type") == "session"):
                                    session.update(sessionId=data.get("sessionId"), runToken=data.get("data"))
                                    ready.set()
                                elif isinstance(data, dict) and isinstance(data.get("data"), str):
                                    answer_parts.append(data["data"])
                                if "Fixture verification answer." in value or "Fixture verification answer." in "".join(answer_parts):
                                    case["fixtureAnswerObserved"] = True
                except Exception as failure:
                    case["errorType"] = type(failure).__name__
                finally:
                    ended.set()

            consumer = threading.Thread(target=consume, daemon=True)
            consumer.start()
            if mode == "hold":
                if not ready.wait(30) or not fixture.received.wait(30):
                    raise RuntimeError("in_flight_request_not_observed")
                case["stopRequestedAt"] = now()
                with request("/api/chat/cancel", {"sessionId": session.get("sessionId"), "runToken": session.get("runToken")}) as response:
                    case["stopHttpStatus"] = response.status
                    response.read()
                case["streamEndedBeforeFixtureRelease"] = ended.wait(5)
                case["fixtureCountAfterStop"] = len(fixture.rows)
                fixture.release.set()
            if not ended.wait(65):
                raise RuntimeError("stream_not_terminated")
            consumer.join(5)
            case["endedAt"] = now()
            case["fixtureEndOrdinal"] = len(fixture.rows)
            case["runTokenHash"] = digest(str(session.get("runToken", "")))
            case["runHash"] = "hash:"+case["runTokenHash"][:12]
            persist()
        proof = read_proof(output / "application.log")
        for case in report["cases"]:
            validate_case(case, fixture.rows, proof)
        report["status"] = "passed" if len(report["cases"]) == 4 and all(c["assertionsPassed"] for c in report["cases"]) else "evidence_incomplete"
        if browser_seconds:
            report["browserUntilSeconds"] = browser_seconds
            fixture.mode = "hold"
            fixture.case_request_hash = None
            fixture.release.clear()
            persist()
            deadline = time.monotonic()+min(browser_seconds, 300)
            while time.monotonic() < deadline and not (output / "browser-done").exists():
                if app.poll() is not None:
                    break
                threading.Event().wait(0.5)
    except Exception as failure:
        report["status"] = "incomplete"
        report["failureType"] = type(failure).__name__
        report["reason"] = str(failure) if isinstance(failure, RuntimeError) else "inspect_owned_application_log"
    finally:
        fixture.release.set()
        if app is not None:
            if app.poll() is None:
                app.terminate()
                try:
                    app.wait(15)
                except subprocess.TimeoutExpired:
                    app.kill()
                    app.wait(10)
            report["ownedProcessExited"] = app.poll() is not None
        fixture.close()
        report["fixtureRequests"] = fixture.rows
        proof = read_proof(output / "application.log")
        if not health_static_only and len(report["cases"]) == 4 and all("endedAt" in case for case in report["cases"]):
            passed = [validate_case(case, fixture.rows, proof) for case in report["cases"]]
            report["status"] = "passed" if all(passed) else "evidence_incomplete"
        report["lifecycleProof"] = proof["lifecycle"][-256:]
        report["lifecycleProofDropped"] = max(0, len(proof["lifecycle"])-256)
        report["jarUnchanged"] = hashlib.sha256(jar.read_bytes()).hexdigest() == jar_hash
        report["protectedAfter"] = None if health_static_only else identity(protected_pids)
        report["protectedUnchanged"] = None if health_static_only else report["protectedBefore"] == report["protectedAfter"]
        report["endedAt"] = now()
        if owned.parent != temp_parent or owned.is_symlink() or (owned / ".verification-owner").read_text() != run_id:
            raise RuntimeError("cleanup_ownership_mismatch")
        shutil.rmtree(owned)
        report["ownedTemporaryRootRemoved"] = not owned.exists()
        if health_static_only and report["status"] == "passed":
            binding_still_current = True
            try:
                verify_runtime_binding(jar, binding_file, approval_profile=approval_profile)
            except Exception:
                binding_still_current = False
            if (fixture.rows or not report["jarUnchanged"] or not report.get("ownedProcessExited")
                    or not report["ownedTemporaryRootRemoved"] or not binding_still_current):
                report.update(status="evidence_incomplete", reason="health_static_final_postcondition")
        persist()
    return report


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jar", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--java", default="java")
    parser.add_argument("--browser-seconds", type=int, default=0)
    parser.add_argument("--protected-pid", type=int, action="append", default=[])
    parser.add_argument("--local-llm-budget", action="store_true", help="Activate local request-budget profile before restrictive verification overrides")
    parser.add_argument("--app-port", type=int, default=0, help="Caller-preleased app port; pair with --fixture-port")
    parser.add_argument("--fixture-port", type=int, default=0, help="Caller-preleased fixture port; pair with --app-port")
    parser.add_argument("--health-static-only", action="store_true", help="GET health/static only; no auth credential creation/login/generation")
    parser.add_argument("--binding-file", required=True, help="Source/compiled/JAR/static delta self-consistency; approval policy is separate")
    parser.add_argument("--approval-profile", choices=APPROVAL_PROFILES, default="self-consistency",
                        help="Self-consistency is not approval; f3-20261025-r2 checks only that historical snapshot")
    parser.add_argument("--management-port", type=int, default=0)
    parser.add_argument("--netty-port", type=int, default=0)
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    result = smoke(args.jar, args.output, args.java, args.browser_seconds, args.protected_pid,
                   args.local_llm_budget, args.app_port, args.fixture_port, args.health_static_only, args.binding_file, args.management_port, args.netty_port,
                   approval_profile=args.approval_profile)
    print(json.dumps({key: result.get(key) for key in ("runId", "status", "reason", "ownedProcessExited", "protectedUnchanged")}))
    raise SystemExit(0 if result["status"] == "passed" and (args.health_static_only or result["protectedUnchanged"]) else 1)
