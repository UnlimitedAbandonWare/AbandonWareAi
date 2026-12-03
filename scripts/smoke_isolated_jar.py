"""Bounded packaged-JAR smoke using owned H2 memory, temp files and loopback HTTP fixtures.

Preserves application authentication. No inherited provider credentials or JVM options.
Fixture receipt proves only this local server received an HTTP request.
"""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import errno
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
from scripts.build_freshness_probe import read_jar_identity, read_live_build_id

# Only the explicitly selected historical F3 profile uses these independent pins.
# Self-consistency does not approve a manifest; candidate metadata selects no policy.
APPROVAL_PROFILES = ("self-consistency", "f3-20261025-r2")
FUNCTIONAL_CASES = ("normal", "zero", "failure", "ambiguous", "hold")
STREAM_ERROR_CODES = frozenset({
    "model_unavailable", "provider_not_configured", "provider_unauthorized", "protocol_unsupported",
    "rate_limited", "quota_exceeded", "backend_timeout", "backend_unavailable", "local_model_store_unavailable",
    "local_capacity_exceeded", "gpu_device_lost", "model_circuit_open", "model_request_invalid",
    "request_cancelled", "paid_model_override_required", "model_auto_blocked_stale", "chat_oauth_required",
    "chat_oauth_only_transport_rejected", "stream_failed", "answer_persistence_failed", "run_active",
})
FIXTURE_ROUTE_CREDENTIAL_ENV = "AWX_VERIFICATION_ROUTED_API_KEY"
APPROVED_SOURCE_ROOT = Path(__file__).resolve().parents[1]
APPROVED_SOURCE_BUILD_MANIFEST_SHA256 = "73cdb2816b711f9754a865aa8004b6af1ec7a2e03f6cd34a93489e6b4c2f9214"


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def stream_error_code(event, payload, after_error=False):
    event_type = payload.get("type") if isinstance(payload, dict) else None
    code = payload.get("data") if isinstance(payload, dict) else payload
    if after_error and (event == "final" or event_type == "final") and isinstance(code, str):
        suffix = re.search(r" \[([a-z_]+)\]$", code)
        return suffix[1] if suffix and suffix[1] in STREAM_ERROR_CODES else None
    if event != "error" and event_type != "error":
        return None
    return code if isinstance(code, str) and code in STREAM_ERROR_CODES else "unclassified_stream_error"


def wait_for_stream_milestone(milestone, ended, timeout):
    deadline = time.monotonic() + timeout
    while not milestone.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0 or ended.wait(min(remaining, 0.1)):
            return milestone.is_set()
    return True


def read_proof(log_path):
    fields = {"requestHash", "executionHash", "runHash", "logicalCallOrdinal", "attemptSequence",
              "eventSequence", "event", "boundary", "observedAtEpochMs", "afterCancel", "dropped",
              "providerReceiptObserved", "sequence", "role", "outcome", "failureClass", "terminalClass"}
    result = {"lifecycle": [], "attempts": [], "retrieval": [], "transportCancellation": []}
    try:
        lines = Path(log_path).read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return result
    for line in lines:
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
        primary = [r for r in attempts if r.get("role") == "primary" and r.get("outcome") == "failed"
                   and r.get("failureClass") == "model_missing"]
        fallback = [r for r in attempts if r.get("role") == "fallback" and r.get("outcome") == "success"]
        ordered = any(int(p.get("sequence", 0)) < int(f.get("sequence", 0)) for p in primary for f in fallback)
        failed = [r for r in models if r.get("status") == 404]
        succeeded = [r for r in models if r.get("status") == 200]
        receipt_ordered = any(p["ordinal"] < f["ordinal"] and p["modelHash"] != f["modelHash"] for p in failed for f in succeeded)
        if not ordered or not receipt_ordered or not case.get("fixtureAnswerObserved"):
            errors.append("primary_failure_to_fallback_success_missing")
    elif case["mode"] == "ambiguous":
        failed_primary = len(attempts) == 1 and attempts[0].get("role") == "primary" and (
            attempts[0].get("outcome") == "failed" and attempts[0].get("failureClass") == "health_down")
        if [r.get("status") for r in models] != [503] or not failed_primary or case.get("fixtureAnswerObserved"):
            errors.append("ambiguous_provider_no_replay_unproven")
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
                    status, body = 404, {"error": {"message": "fixture primary model not found",
                                                  "type": "model_not_found", "code": "model_not_found"}}
                elif owner.mode == "ambiguous" and "primary" in model:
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
        try:
            self.thread.start()
        except BaseException:
            self.server.server_close()
            raise

    def close(self):
        self.release.set()
        try:
            self.server.shutdown()
        finally:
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
        env[FIXTURE_ROUTE_CREDENTIAL_ENV] = secrets.token_urlsafe(24)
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


class SmokeFailure(RuntimeError):
    def __init__(self, failure_class, reason):
        super().__init__(reason)
        self.failure_class = failure_class


def artifact_identity(jar):
    """Compute SHA-256 and read metadata from the same target JAR snapshot."""
    content = Path(jar).read_bytes()
    return hashlib.sha256(content).hexdigest(), read_jar_identity(io.BytesIO(content)).get("awx.build.id")


def smoke_failure_class(error, fallback):
    if isinstance(error, SmokeFailure):
        return error.failure_class
    if isinstance(error, OSError) and (error.errno == errno.EADDRINUSE or getattr(error, "winerror", None) == 10048):
        return "port_conflict"
    if isinstance(error, ValueError) and re.fullmatch(
        r"binding_jar_(?:.*mismatch|changed_during_verification)|runtime_binding_changed_before_launch", str(error)
    ):
        return "stale_artifact"
    return fallback


def startup_exit_failure(log_path, exit_code):
    try:
        with log_path.open("rb") as stream:
            stream.seek(max(0, stream.seek(0, os.SEEK_END) - 256 * 1024))
            log_tail = stream.read(256 * 1024)
    except OSError:
        log_tail = b""
    if re.search(rb"\bBindException\b|Address already in use|Port \d+ was already in use", log_tail, re.IGNORECASE):
        return SmokeFailure("port_conflict", "application_port_in_use")
    return SmokeFailure("health_fail", "application_exited_before_ready:" + str(exit_code))


def stop_child(child):
    if child.poll() is None:
        try:
            child.terminate()
            child.wait(timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)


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
    jar_hash, build_id = artifact_identity(jar)
    if jar_hash != binding["jarSha256"]:
        raise ValueError("runtime_binding_changed_before_launch")
    output.mkdir(parents=True, exist_ok=False)
    run_id = uuid.uuid4().hex
    temp_parent = Path(tempfile.gettempdir()).resolve()
    owned = Path(tempfile.mkdtemp(prefix="awx-jar-verify-", dir=temp_parent)).resolve()
    report = dict(runId=run_id, startedAt=now(), status="starting", jarSha256=jar_hash,
                  artifactSha256=jar_hash, artifactBuildId=build_id, failureClass=None,
                  execution="packaged_jar", evidenceScope="local_http_fixture", serverPort=None,
                  selectedExecutionPath="packaged_jar", executionBinding=dict(binding["executionBinding"], runId=run_id),
                  ownedWorkingDirectory=str(owned), dataSource="jdbc:h2:mem:verification_"+run_id,
                  fixturePort=None, buildBinding=binding, approvalProfile=approval_profile,
                  protectedBefore=None, cases=[])
    if health_static_only:
        report.update(evidenceScope="isolated_health_static_self_owned_only", buildBinding=binding,
                      protectedEvidence="not_requested_not_certified", authCredentialsGenerated=False)
    app = None
    fixture = None
    backend = None
    resources = ExitStack()
    lease_releases = []
    log_path = output / "application.log"

    def release_port(lease_id):
        released = False
        try:
            if app is None or app.poll() is not None:
                released = backend.release("isolated-jar-smoke", run_id, lease_id)["ok"]
        finally:
            lease_releases.append(released)

    def lease_port(service):
        receipt = backend.acquire("isolated-jar-smoke", run_id, service,
                                  extra_protected=(app_port, fixture_port))
        if not receipt["ok"]:
            raise SmokeFailure("port_conflict", "isolated_port_lease_refused")
        lease = receipt["lease"]
        resources.callback(release_port, lease["leaseId"])
        return lease["port"]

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
        (owned / ".verification-owner").write_text(run_id, encoding="ascii")
        if health_static_only or not app_port or build_id:
            backend = AgentPortLease(APPROVED_SOURCE_ROOT)
        port = app_port or lease_port("server")
        if not health_static_only and build_id:
            # The verification profile keeps management on a separate loopback socket.
            management_port = lease_port("management")
        report.update(serverPort=port, managementPort=management_port or None)
        fixture = Fixture(port=fixture_port)
        resources.callback(fixture.close)
        report["fixturePort"] = fixture.server.server_port
        if not health_static_only:
            report["protectedBefore"] = identity(protected_pids)
        client = urllib.request.build_opener(*handlers)
        base = "http://127.0.0.1:"+str(port)
        env, password = runtime_environment(health_static_only)
        profiles = ["local", "local-llm", "verification"] if local_llm_budget else ["local", "verification"]
        command = [java, "-Xms128m", "-Xmx1024m", "-jar", str(jar), "--spring.profiles.active="+",".join(profiles),
            "--spring.config.location=classpath:/", "--verification.run-id="+run_id,
            "--verification.root="+str(owned), "--verification.fixture-port="+str(fixture.server.server_port),
            "--verification.server-port="+str(port)]
        if health_static_only:
            command.extend(["--management.server.port="+str(management_port), "--netty.port="+str(netty_port)])
        else:
            if build_id:
                command.append("--management.server.port="+str(management_port))
            # Verification pins both endpoints to the owned loopback fixture. Use two
            # model IDs at the same synthetic API provider so a typed 404 can legally
            # advance without requiring a real local GPU or a provider-order reversal.
            command.extend(["--llmrouter.models.openai-economy.enabled=false",
                            "--llmrouter.models.gemma.provider=openai",
                            "--llmrouter.models.gemma.credential-env="+FIXTURE_ROUTE_CREDENTIAL_ENV,
                            "--llmrouter.models.light.provider=openai",
                            "--llmrouter.models.light.credential-env="+FIXTURE_ROUTE_CREDENTIAL_ENV])
        report["command"] = {"mode": "java_-jar", "profiles": profiles,
            "argumentCount": len(command), "argumentSha256": digest(json.dumps(command)), "inheritedProviderCredentials": False,
            "workingDirectory": "owned_temporary", "database": "unique_h2_memory", "vectorStore": "memory", "embedding": "none"}
        with log_path.open("wb") as log:
            try:
                app = subprocess.Popen(command, cwd=owned, env=env, stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            except OSError as failure:
                raise SmokeFailure(smoke_failure_class(failure, "compile_fail"), "java_launch_failed") from failure
            resources.callback(stop_child, app)
        report["pid"] = app.pid
        report["process"] = own_process()
        persist()
        deadline = time.monotonic()+180
        while time.monotonic() < deadline:
            if app.poll() is not None:
                raise startup_exit_failure(log_path, app.returncode)
            try:
                with request("/actuator/health" if health_static_only else "/login", timeout=2,
                             port_override=management_port if health_static_only else None) as response:
                    page = response.read().decode("utf-8", "replace")
                    if response.status == 200:
                        break
            except (OSError, urllib.error.URLError):
                threading.Event().wait(0.5)
        else:
            raise SmokeFailure("boot_timeout", "application_startup_timeout")
        current_process = own_process()
        if health_static_only:
            if current_process != report["process"]:
                raise RuntimeError("owned_process_identity_changed")
            ports = {str(p): backend.listen_owner(p) for p in (app_port, management_port)}
            if any(pid != app.pid for pid in ports.values()):
                raise SmokeFailure("port_conflict", "owned_listener_pid_mismatch")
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
        if build_id:
            if not health_static_only and backend.listen_owner(management_port) != app.pid:
                raise SmokeFailure("port_conflict", "owned_management_listener_pid_mismatch")
            live_build_id = read_live_build_id(management_port)
            report["liveBuildId"] = live_build_id
            if live_build_id and live_build_id != build_id:
                raise SmokeFailure("stale_artifact", "live_build_id_mismatch")
        if health_static_only:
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

        for mode in FUNCTIONAL_CASES:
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
                                earlier_code = case.get("streamErrorCode")
                                code = stream_error_code(event, data, after_error=earlier_code == "unclassified_stream_error")
                                if code is not None and earlier_code in (None, "unclassified_stream_error"):
                                    case["streamErrorCode"] = code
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
                if not wait_for_stream_milestone(ready, ended, 30) or not wait_for_stream_milestone(fixture.received, ended, 30):
                    if ended.is_set():
                        raise RuntimeError("stream_ended_before_generation_fixture")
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
        proof = read_proof(log_path)
        for case in report["cases"]:
            validate_case(case, fixture.rows, proof)
        report["status"] = "passed" if len(report["cases"]) == len(FUNCTIONAL_CASES) and all(c["assertionsPassed"] for c in report["cases"]) else "evidence_incomplete"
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
        report["failureClass"] = smoke_failure_class(failure, "health_fail")
        report["reason"] = str(failure) if isinstance(failure, RuntimeError) else "inspect_owned_application_log"
    finally:
        try:
            if fixture is not None:
                fixture.release.set()
        finally:
            try:
                resources.close()
            except Exception as failure:
                report["cleanupFailureType"] = type(failure).__name__
        report["ownedProcessExited"] = app is not None and app.poll() is not None
        if lease_releases:
            report["leasesReleased"] = all(lease_releases)
        report["fixtureRequests"] = fixture.rows if fixture is not None else []
        if app is None or report["ownedProcessExited"]:
            if owned.parent != temp_parent or owned.is_symlink() or (owned / ".verification-owner").read_text(encoding="ascii") != run_id:
                raise RuntimeError("cleanup_ownership_mismatch")
            shutil.rmtree(owned)
        report["ownedTemporaryRootRemoved"] = not owned.exists()
        proof = read_proof(log_path)
        if (not health_static_only and report["failureClass"] is None and len(report["cases"]) == 4
                and all("endedAt" in case for case in report["cases"])):
            passed = [validate_case(case, fixture.rows, proof) for case in report["cases"]]
            report["status"] = "passed" if all(passed) else "evidence_incomplete"
        report["lifecycleProof"] = proof["lifecycle"][-256:]
        report["lifecycleProofDropped"] = max(0, len(proof["lifecycle"])-256)
        try:
            report["jarUnchanged"] = file_sha256(jar) == jar_hash
        except OSError:
            report["jarUnchanged"] = False
        report["protectedAfter"] = None if health_static_only else identity(protected_pids)
        report["protectedUnchanged"] = None if health_static_only else report["protectedBefore"] == report["protectedAfter"]
        report["endedAt"] = now()
        if report["status"] == "passed" and not report["jarUnchanged"]:
            report.update(status="evidence_incomplete", failureClass="stale_artifact", reason="jar_changed_during_smoke")
        if report["status"] == "passed" and (
            "cleanupFailureType" in report or not report["ownedProcessExited"] or not report.get("leasesReleased", True)
            or not report["ownedTemporaryRootRemoved"] or report["protectedUnchanged"] is False
        ):
            report.update(status="evidence_incomplete", reason="smoke_final_postcondition")
        if health_static_only and report["status"] == "passed":
            binding_still_current = True
            try:
                verify_runtime_binding(jar, binding_file, approval_profile=approval_profile)
            except Exception:
                binding_still_current = False
            if fixture.rows or not binding_still_current:
                report.update(status="evidence_incomplete", reason="health_static_final_postcondition")
        if report["failureClass"] is None:
            report["failureClass"] = "ok" if report["status"] == "passed" else "health_fail"
        persist()
    return report


DEBUG_INSTANCES = {
    "meta-display": (25060, "local,meta-display,verification", "/assets/display/meta/index.html"),
    "even-realities": (25070, "local,verification", "/assets/g2-display/index.html"),
}


def debug_instance(instance, jar, output, jar_sha256, java, seconds, base_port=0):
    default_port, profiles, asset = DEBUG_INSTANCES[instance]
    base_port = base_port or default_port
    if not 25000 <= base_port <= 25996 or not 0 <= seconds <= 10800:
        raise ValueError("debug_requires_ports_25000_to_25999_and_duration_0_to_10800")
    jar = Path(jar).resolve(strict=True)
    if jar.suffix.lower() != ".jar" or not re.fullmatch(r"[0-9a-fA-F]{64}", jar_sha256 or ""):
        raise ValueError("debug_requires_expected_jar_sha256")
    if file_sha256(jar) != jar_sha256.lower():
        raise ValueError("debug_jar_hash_mismatch")
    with zipfile.ZipFile(jar) as bundle:
        expected_asset = hashlib.sha256(bundle.read("BOOT-INF/classes/static" + asset)).hexdigest()

    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    run_id = uuid.uuid4().hex
    backend = AgentPortLease(APPROVED_SOURCE_ROOT)
    ports = {"server": base_port, "management": base_port + 1, "netty": base_port + 2, "fixture": base_port + 3}
    report = {"instance": instance, "runId": run_id, "status": "incomplete", "ports": ports, "jarSha256": jar_sha256.lower()}
    leases = []
    fixture = None
    child = None
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoVerificationRedirect())
    try:
        for service, port in ports.items():
            receipt = backend.acquire(instance, run_id, service, port=port, ttl_seconds=seconds + 300)
            if not receipt["ok"]:
                raise RuntimeError(f"debug_port_refused:{service}:{port}")
            leases.append(receipt["lease"]["leaseId"])
        with tempfile.TemporaryDirectory(prefix=f"awx-{instance}-") as directory:
            owned = Path(directory)
            (owned / ".verification-owner").write_text(run_id, encoding="ascii")
            fixture = Fixture(port=ports["fixture"])
            env, _ = runtime_environment(health_static_only=True)
            command = [java, "-Xms128m", "-Xmx1024m", "-jar", str(jar),
                f"--spring.profiles.active={profiles}", "--spring.config.location=classpath:/",
                f"--verification.run-id={run_id}", f"--verification.root={owned}",
                f"--verification.fixture-port={ports['fixture']}", f"--verification.server-port={ports['server']}",
                f"--management.server.port={ports['management']}", f"--netty.port={ports['netty']}",
                "--awx.runtime.no-gpu=true", "--awx.runtime.role=test", "--dev.reload.watch.enabled=false"]
            with (output / "application.log").open("wb") as log:
                child = subprocess.Popen(command, env=env, cwd=owned, stdout=log, stderr=subprocess.STDOUT,
                                         creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            try:
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    if child.poll() is not None:
                        raise RuntimeError(f"debug_application_exit:{child.returncode}")
                    try:
                        with client.open(f"http://127.0.0.1:{ports['management']}/actuator/health", timeout=3) as response:
                            if response.status == 200 and json.load(response).get("status") == "UP":
                                break
                    except urllib.error.HTTPError as error:
                        if error.code in (401, 403, 429):
                            raise RuntimeError(f"debug_terminal_health_http:{error.code}") from None
                    except (TimeoutError, urllib.error.URLError):
                        pass
                    time.sleep(1)
                else:
                    raise RuntimeError("debug_health_timeout")
                for service in ("server", "management"):
                    if backend.listen_owner(ports[service]) != child.pid:
                        raise RuntimeError(f"debug_listener_owner_mismatch:{service}")
                with client.open(f"http://127.0.0.1:{ports['server']}{asset}", timeout=5) as response:
                    if response.status != 200 or hashlib.sha256(response.read()).hexdigest() != expected_asset:
                        raise RuntimeError("debug_served_asset_hash_mismatch")
                report.update(pid=child.pid, status="ready", healthHttp=200, assetSha256=expected_asset)
                print(json.dumps(report), flush=True)
                try:
                    exit_code = child.wait(timeout=seconds)
                except (subprocess.TimeoutExpired, KeyboardInterrupt):
                    report["status"] = "passed"
                else:
                    raise RuntimeError(f"debug_application_exit:{exit_code}")
            finally:
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait(timeout=10)
    except (OSError, RuntimeError, ValueError) as error:
        report.update(status="incomplete", reason=str(error) if isinstance(error, RuntimeError) else type(error).__name__)
    finally:
        if fixture is not None:
            fixture.close()
        report["ownedProcessExited"] = child is not None and child.poll() is not None
        releases = [backend.release(instance, run_id, lease_id)["ok"] for lease_id in reversed(leases)]
        report["leasesReleased"] = all(releases)
        if not report["leasesReleased"]:
            report.update(status="incomplete", reason="debug_lease_release_failed")
        if report["status"] == "passed":
            try:
                report["jarUnchanged"] = file_sha256(jar) == jar_sha256.lower()
            except OSError:
                report["jarUnchanged"] = False
            if not report["jarUnchanged"] or not report["ownedProcessExited"]:
                report.update(status="incomplete", reason="debug_final_postcondition")
        (output / "runtime.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def file_sha256(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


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
    parser.add_argument("--binding-file", help="Source/compiled/JAR/static delta self-consistency; required for smoke mode")
    parser.add_argument("--debug-instance", choices=DEBUG_INSTANCES, help="Open one isolated local debug JVM")
    parser.add_argument("--debug-seconds", type=int, default=300, help="Time to hold an isolated JVM after readiness")
    parser.add_argument("--jar-sha256", help="Expected SHA-256 for isolated debug mode")
    parser.add_argument("--approval-profile", choices=APPROVAL_PROFILES, default="self-consistency",
                        help="Self-consistency is not approval; f3-20261025-r2 checks only that historical snapshot")
    parser.add_argument("--management-port", type=int, default=0)
    parser.add_argument("--netty-port", type=int, default=0)
    args = parser.parse_args(argv)
    if args.debug_instance:
        if not args.jar_sha256 or any((args.binding_file, args.browser_seconds, args.protected_pid,
                                       args.local_llm_budget, args.fixture_port, args.management_port,
                                       args.netty_port, args.health_static_only)):
            parser.error("debug mode requires --jar-sha256 and accepts only --app-port as a port override")
    elif not args.binding_file or args.jar_sha256:
        parser.error("smoke mode requires --binding-file and does not accept --jar-sha256")
    return args


if __name__ == "__main__":
    args = parse_args()
    if args.debug_instance:
        try:
            result = debug_instance(args.debug_instance, args.jar, args.output, args.jar_sha256,
                                    args.java, args.debug_seconds, args.app_port)
        except (ValueError, OSError) as error:
            result = {"status": "incomplete", "reason": str(error) if isinstance(error, ValueError) else type(error).__name__}
        print(json.dumps(result))
        raise SystemExit(0 if result["status"] == "passed" else 1)
    try:
        result = smoke(args.jar, args.output, args.java, args.browser_seconds, args.protected_pid,
                       args.local_llm_budget, args.app_port, args.fixture_port, args.health_static_only, args.binding_file, args.management_port, args.netty_port,
                       approval_profile=args.approval_profile)
    except (ValueError, OSError, zipfile.BadZipFile) as error:
        result = {"status": "incomplete", "reason": "smoke_preflight_failed",
                  "failureClass": smoke_failure_class(error, "compile_fail")}
    print(json.dumps({key: result.get(key) for key in (
        "runId", "status", "reason", "ownedProcessExited", "protectedUnchanged",
        "artifactSha256", "artifactBuildId", "failureClass",
    )}))
    raise SystemExit(0 if result["status"] == "passed" and (args.health_static_only or result["protectedUnchanged"]) else 1)
