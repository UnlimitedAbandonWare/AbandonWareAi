"""Bounded real Neo4j write/read probe; default is a read-only plan.

Uses installed vendor jars and existing port/verification helpers. A new task
home and two leased loopback ports isolate it from the shared graph. Auth is
disabled only in this throwaway fixture instance; no credentials are consumed.
The corpus is retained, never deleted. This does not measure answer quality.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from agent_port_lease import AgentPortLease

SUITE = "com.example.lms.service.rag.graph.IsolatedNeo4jGraphProbeTest"
TEST = "src/test/java/com/example/lms/service/rag/graph/IsolatedNeo4jGraphProbeTest.java"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--suite", default=SUITE)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--build-host", default="")
    parser.add_argument("--timeout", type=int, default=240,
                        help="Owned verification timeout, bounded to 60..1200 seconds")
    parser.add_argument("--neo4j-home", type=Path,
                        default=Path("C:/AbandonWare/neo4j/neo4j-community-5.26.32"))
    args = parser.parse_args()
    if not 60 <= args.timeout <= 1200:
        parser.error("verification_timeout_out_of_bounds")
    suite = args.suite
    if not suite.startswith("com.example.lms.service.rag.") or not all(
            part.isidentifier() for part in suite.split(".")):
        raise ValueError("suite_scope_invalid")
    test = "src/test/java/" + suite.replace(".", "/") + ".java"
    if args.build_host and not all(c.isalnum() or c in "-_" for c in args.build_host):
        raise ValueError("build_host_invalid")
    build = ROOT / "build" / args.build_host if args.build_host else ROOT / "build"
    build_root = os.environ.get("AWX_BUILD_ROOT_DIR")
    if build_root:
        build_root = Path(build_root).resolve()
        if not build_root.is_relative_to(ROOT) or not args.build_host:
            raise ValueError("task_build_root_invalid")
        build = build_root / args.build_host / "root"
    if not args.execute:
        print(json.dumps({"status": "NOT_RUN", "executeRequired": True,
                          "sharedWrites": 0, "paidCalls": 0, "suite": suite}))
        return 0
    vendor = args.neo4j_home.resolve(strict=True)
    if not (vendor / "lib/neo4j-kernel-5.26.32.jar").is_file():
        raise ValueError("installed_vendor_version_mismatch")
    java = shutil.which("java")
    if not java:
        raise ValueError("java_missing")
    session = "q2-graph-" + uuid.uuid4().hex[:12]
    owner = "codex-graphrag-rerank"
    out = ((args.output or ROOT / "data/agent-handoff/codex-graphrag-rerank-20261011/isolated-graph") / session).resolve()
    for parent in (out, *out.parents):
        if parent.exists() and parent.is_symlink():
            raise ValueError("output_reparse_path")
    if not out.resolve().is_relative_to(ROOT / "data/agent-handoff"):
        raise ValueError("output_scope_invalid")
    out.mkdir(parents=True, exist_ok=False)
    home = out / "neo4j-home"
    (home / "conf").mkdir(parents=True)
    for name in ("server-logs.xml", "user-logs.xml"):
        shutil.copyfile(vendor / "conf" / name, home / "conf" / name)
    manager = AgentPortLease(ROOT)
    leases = []
    receipt = {"schemaVersion": "q2.isolated-graph-probe.v1", "session": session,
               "startedAtUtc": datetime.now(timezone.utc).isoformat(),
               "sharedWrites": 0, "graphDeletes": 0, "paidCalls": 0,
               "fixtureAuth": "disabled-loopback-task-instance-only", "status": "NOT_RUN"}
    exit_code = 1
    try:
        for service in ("q2-neo4j-bolt", "q2-neo4j-http"):
            acquired = manager.acquire(owner, session, service=service, ttl_seconds=max(900, args.timeout + 90))
            if not acquired["ok"]:
                raise RuntimeError("port_acquisition_failed")
            leases.append(acquired["lease"])
        bolt, http = [lease["port"] for lease in leases]
        settings = {
            "server.default_listen_address": "127.0.0.1",
            "server.default_advertised_address": "127.0.0.1",
            "server.bolt.listen_address": f"127.0.0.1:{bolt}",
            "server.bolt.advertised_address": f"127.0.0.1:{bolt}",
            "server.http.listen_address": f"127.0.0.1:{http}",
            "server.http.advertised_address": f"127.0.0.1:{http}",
            "server.http.enabled": "true", "server.https.enabled": "false",
            "dbms.security.auth_enabled": "false", "server.memory.pagecache.size": "256m",
            "server.directories.lib": (vendor / "lib").as_posix(),
            "server.directories.licenses": (vendor / "licenses").as_posix(),
        }
        (home / "conf/neo4j.conf").write_text(
            "\n".join(f"{key}={value}" for key, value in settings.items()) + "\n", encoding="utf-8")
        command = [java, "-Xms256m", "-Xmx512m",
                   "--add-opens=java.base/java.nio=ALL-UNNAMED",
                   "--add-opens=java.base/sun.nio.ch=ALL-UNNAMED",
                   "--add-opens=java.base/java.io=ALL-UNNAMED",
                   "-cp", str(vendor / "lib/*"), "org.neo4j.server.CommunityEntryPoint",
                   "--home-dir=" + str(home), "--config-dir=" + str(home / "conf")]
        startup = manager.start(owner, session, leases[1]["leaseId"], command,
                                health_timeout=90, cwd=home)
        receipt["startup"] = startup
        if not startup["ok"]:
            raise RuntimeError("isolated_startup_failed")
        env = os.environ.copy()
        env["Q2_GRAPH_PROBE_URI"] = f"bolt://127.0.0.1:{bolt}"
        env["Q2_GRAPH_PROBE_RECEIPT"] = str(out / "graph.json")
        verification = [sys.executable, "-B", str(ROOT / "scripts/run_verified_command.py"),
                        "--cwd", str(ROOT), "--output", str(out / "verify"),
                        "--xml-dir", str(build / "test-results/test"),
                        "--suite", suite, "--source", test,
                        "--source", "main/java/com/example/lms/service/rag/graph/Neo4jKgChunkWriter.java",
                        "--source", "main/java/com/example/lms/service/rag/kg/Neo4jKnowledgeGraphClient.java",
                        "--source", "main/java/com/example/lms/service/ChatWorkflow.java",
                        "--source", "main/java/com/example/lms/service/rag/HybridRetriever.java",
                        "--source", "main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java",
                        "--source", "main/java/com/example/lms/service/rag/handler/KnowledgeGraphRetrievalHandler.java",
                        "--source", "main/java/com/example/lms/service/rag/fusion/ReciprocalRankFuser.java",
                        "--source", "src/test/java/com/example/lms/service/ChatWorkflowGraphRagOnlyEvidenceTest.java",
                        "--source", "src/test/java/com/example/lms/service/ChatWorkflowFinalVerificationReleaseGateTest.java",
                        "--source", "src/test/java/com/example/lms/service/rag/HybridRetrieverImplicitConsistencyTest.java",
                        "--timeout", str(args.timeout), "--", str(ROOT / "gradlew.bat"), "compileJava", "test", "--rerun",
                        "--tests", suite, "--console=plain", "--no-daemon"]
        if args.build_host:
            verification.extend(["-Pawx.splitBuildOutputs=true", "-Pawx.buildHostId=" + args.build_host])
        with (out / "verification-recorder.log").open("wb") as log:
            checked = subprocess.run(verification, cwd=ROOT, env=env, stdout=log,
                                     stderr=subprocess.STDOUT, timeout=args.timeout + 30, check=False)
        exit_code = checked.returncode
        receipt["verificationExitCode"] = exit_code
        receipt["status"] = "PASS" if exit_code == 0 else "FAIL"
    except Exception as failure:
        receipt["status"] = "FAIL"
        receipt["failureClass"] = type(failure).__name__
    finally:
        receipt["cleanup"] = []
        for lease in reversed(leases):
            try:
                receipt["cleanup"].append(manager.close(owner, session, lease["leaseId"]))
            except Exception as failure:
                receipt["cleanup"].append({"ok": False, "leaseId": lease["leaseId"],
                                           "failureClass": type(failure).__name__})
        if any(not item["ok"] for item in receipt["cleanup"]):
            receipt["status"] = "CLEANUP_PENDING"
            exit_code = 1
        receipt["endedAtUtc"] = datetime.now(timezone.utc).isoformat()
        (out / "run.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": receipt["status"], "exitCode": exit_code,
                          "receipt": str(out / "run.json"), "sharedWrites": 0,
                          "cleanupOk": all(item["ok"] for item in receipt["cleanup"])}))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
