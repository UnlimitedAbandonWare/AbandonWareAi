"""Compare Spring dev-cycle policies on shared, isolated acceptance fixtures."""
from __future__ import annotations

from contextlib import contextmanager, redirect_stdout
from dataclasses import dataclass, field
from datetime import datetime, timezone
from io import StringIO
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, perf_counter_ns, sleep, time
from unittest.mock import patch
from urllib.request import urlopen
from zipfile import ZipFile

import build_freshness_probe as freshness
import build_error_mitigator as mitigator
import codex_triage_cli as triage
import codex_turn_start_cli as turn_start
import dot_tool_pick
import safe_service_port_ctl as port_ctl
from agent_port_lease import PROTECTED_PORTS, main as lease_main
from devin_orch_router import recommend_executor_role

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data/agent-handoff/spring-dev-cycle-20261201"
OWNER, FOREIGN, SESSION = "spring-bench", "fixture-foreign", "isolated"
CACHE = "verified-fingerprint.json"
STATIC = "main/resources/static/js/chat.js"
CURRENT, STALE = "fixture-current", "fixture-stale"
TURN_ASK = "Spring 빌드 신선도와 포트 확인"
PICK_ASK = "Spring 빌드 신선도 포트 소유권 확인"
STAMP = 1_700_000_000
COST = {"build": 12000, "restart": 4500, "compileReplay": 3500, "rateLimitReplay": 1000,
        "transientLock": 1500, "portRecovery": 1200, "queue": 8000, "legacyHandoff": 1200,
        "integratedHandoff": 250}

JAVA = r"""
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.charset.StandardCharsets;
import java.util.Properties;
public class BenchFixture {
    public static void main(String[] args) throws Exception {
        Properties props = new Properties();
        try (var in = BenchFixture.class.getResourceAsStream("/git.properties")) { props.load(in); }
        String id = props.getProperty("awx.build.id");
        var server = new ServerSocket();
        server.bind(new InetSocketAddress(InetAddress.getByName("127.0.0.1"), Integer.parseInt(args[0])));
        Files.createFile(Path.of(args[2]));
        while (true) {
            try (var connection = server.accept()) {
                connection.setSoTimeout(500);
                var reader = new BufferedReader(new InputStreamReader(connection.getInputStream()));
                String request = reader.readLine();
                if (request == null) continue;
                for (String line; (line = reader.readLine()) != null && !line.isEmpty(); ) {}
                byte[] body = request.startsWith("GET /actuator/info ")
                    ? ("{\"awx\":{\"build\":{\"id\":\"" + id + "\"}}}").getBytes(StandardCharsets.UTF_8)
                    : Files.readAllBytes(Path.of(args[1]));
                var out = connection.getOutputStream();
                out.write(("HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: " + body.length
                           + "\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
                out.write(body);
            } catch (java.io.IOException ignored) {}
        }
    }
}
"""


def ms(start):
    return round((perf_counter_ns() - start) / 1_000_000, 3)


def add(*values):
    return round(sum(values), 3)


@dataclass(frozen=True)
class Command:
    exit_code: int
    stdout: str
    stderr: str = ""

    def json(self, exit_code=0):
        if self.exit_code != exit_code:
            raise RuntimeError(f"expected exit {exit_code}, observed {self.exit_code}")
        return json.loads(self.stdout)


def javac(source, classes):
    result = subprocess.run(["javac", "-d", str(classes), str(source)], cwd=source.parent,
                            stdin=subprocess.DEVNULL, capture_output=True,
                            encoding="utf-8", errors="replace", timeout=8)
    return Command(result.returncode, result.stdout, result.stderr)


def cli(entry, *argv, input_text=""):
    output = StringIO()
    with redirect_stdout(output), patch.object(sys, "stdin", StringIO(input_text)):
        try:
            status = entry([str(arg) for arg in argv])
        except SystemExit as stop:
            status = stop.code
    return Command(int(status or 0), output.getvalue())


def freshness_cli(argv):
    with patch.object(sys, "argv", ["build_freshness_probe.py", *argv]):
        return freshness.main()


@dataclass
class Trial:
    after: bool
    start: int = field(default_factory=perf_counter_ns)
    calls: list = field(default_factory=list)
    modeled: list = field(default_factory=list)
    attempts: list = field(default_factory=list)
    observations: dict = field(default_factory=dict)
    recovery: tuple | None = None

    def call(self, name, fn, *args, redundant=False, retry=False, **kwargs):
        start = perf_counter_ns()
        result = fn(*args, **kwargs)
        self.calls.append({"name": name, "elapsedMs": ms(start), "redundant": redundant,
                           "unnecessaryRetry": retry,
                           "exitCode": result.exit_code if isinstance(result, Command) else None})
        return result

    def model(self, kind):
        self.modeled.append({"kind": kind, "ms": COST[kind]})

    def begin_recovery(self):
        self.recovery = (perf_counter_ns(), len(self.modeled))

    def verify(self, **checks):
        self.attempts.append(checks)
        return all(checks.values())

    def result(self):
        wall = ms(self.start)
        modeled = sum(e["ms"] for e in self.modeled)
        total, recovery = add(wall, modeled), 0
        if self.recovery:
            start, offset = self.recovery
            recovery = add(ms(start), *(e["ms"] for e in self.modeled[offset:]))
        handoff = sum(e["ms"] for e in self.modeled if e["kind"] in {"queue", "legacyHandoff", "integratedHandoff"})
        handoff = add(handoff, *(c["elapsedMs"] for c in self.calls
                                  if c["name"] in {"executor-role", "turn-start", "tool-pick"}))
        first, final = (100.0 * all(checks.values()) for checks in (self.attempts[0], self.attempts[-1]))
        return {
            "measuredWallMs": wall, "modeledWorkMs": modeled, "totalCycleMs": total,
            "modeledBuildRestartReworkMs": {
                kind: sum(e["ms"] for e in self.modeled if e["kind"] == kind) for kind in COST},
            "timeToAcceptanceMs": total if final else None,
            "buildCount": sum(e["kind"] in {"build", "compileReplay", "transientLock"} for e in self.modeled),
            "restartCount": sum(e["kind"] in {"restart", "portRecovery"} for e in self.modeled),
            "toolCallCount": len(self.calls), "redundantExecutionCount": sum(c["redundant"] for c in self.calls),
            "unnecessaryRetryCount": sum(c["unnecessaryRetry"] for c in self.calls),
            "agentWaitAndHandoffMs": handoff, "failureRecoveryMs": recovery,
            "functionalVerificationPassRate": {"firstPass": first, "finalAcceptance": final},
            "finalAcceptancePassRate": final,
            "reworkRate": 100.0 * (len(self.attempts) > 1),
            "tokenTelemetry": {TOKEN_KEY: sum(c.get("estTokens", 0) for c in self.calls)},
            "acceptanceAttempts": self.attempts, "observations": self.observations,
            "calls": self.calls, "modeledWork": self.modeled,
        }


def lease(root, action, *args):
    return cli(lease_main, action, "--root", root, *args)


@contextmanager
def leased_port(root, trial=None, owner=OWNER):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    if port in PROTECTED_PORTS:
        raise RuntimeError("protected port selected")
    identity = ("--owner", owner, "--session", SESSION)
    args = (root, "acquire", *identity, "--port", str(port))
    acquired = trial.call("lease-acquire", lease, *args) if trial else lease(*args)
    record = acquired.json()["lease"]
    try:
        if record["port"] != port or record["owner"] != owner:
            raise RuntimeError("unexpected isolated lease")
        yield port
    finally:
        released = lease(root, "release", *identity, "--lease", record["leaseId"]).json()
        if not released["ok"]:
            raise RuntimeError("isolated lease release failed")


class Fixture:
    def __init__(self, root, harness_class):
        self.root = root
        self.source = root / "src/main/java/BenchFixture.java"
        self.harness_class = harness_class
        self.jar = root / "build/libs/fixture.jar"
        self.classes = root / "build/classes/java/main"
        self.asset = root / STATIC
        for path in (self.source.parent, self.jar.parent, self.classes, self.asset.parent):
            path.mkdir(parents=True)
        self.process = None
        self.launched = 0
        self.write_source()
        self.asset.write_bytes(b"fixture-static-before")
        os.utime(self.asset, (STAMP, STAMP))

    def write_source(self, suffix=""):
        self.source.write_text(JAVA + suffix, encoding="ascii")
        stamp = STAMP + (20 if suffix else 0)
        os.utime(self.source, (stamp, stamp))

    def build(self, build_id=CURRENT, *, jar=True):
        runtime_class = self.classes / "BenchFixture.class"
        runtime_class.write_bytes(self.harness_class)
        os.utime(runtime_class, (STAMP + 30, STAMP + 30))
        if not jar:
            return
        with ZipFile(self.jar, "w") as jar:
            jar.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\nMain-Class: BenchFixture\n\n")
            jar.writestr("git.properties", f"awx.build.id={build_id}\n")
            jar.write(runtime_class, runtime_class.name)
            jar.write(self.source, "fixture-input/BenchFixture.java")
            jar.write(self.asset, "fixture-input/chat.js")
        stamp = STAMP + (10 if build_id == STALE else 40)
        os.utime(self.jar, (stamp, stamp))

    def stop(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        self.process = None

    def boot(self, port):
        if port in PROTECTED_PORTS:
            raise RuntimeError("refusing to boot on a protected port")
        self.stop()
        ready = self.root / "fixture-listening"
        ready.unlink(missing_ok=True)
        self.launched = time()
        self.process = subprocess.Popen(
            ["java", "-Djdk.net.usePlainSocketImpl=true", "-jar", str(self.jar), str(port),
             str(self.asset), str(ready)], cwd=self.root,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = monotonic() + 3
        while self.process.poll() is None and monotonic() < deadline:
            if ready.exists():
                if self.process.pid in freshness.listening_pids(port) and freshness.read_live_build_id(port):
                    return
                break
            sleep(.015)
        self.stop()
        raise RuntimeError("isolated JAR readiness failed")

    def process_start(self, pid):
        # The PID comes from the real socket inspection. Use our child handle in place of CIM.
        if self.process and self.process.pid == pid and self.process.poll() is None:
            return "java", self.launched
        return None, None

    def probe(self, port, kind, *, record=False, cache=False):
        argv = ["--port", str(port),
                "--artifact-kind", kind, "--json", "--warn-only"]
        if record or cache:
            argv += ["--fingerprint-cache", CACHE]
        if record:
            argv += ["--record-verified-fingerprint", "--check-live-info"]
        return self.freshness_command(argv)

    def freshness_command(self, argv):
        with patch.object(freshness, "process_start", self.process_start):
            return cli(freshness_cli, "--root", self.root, *argv)

    def plan(self, port, path, *args):
        def run_probe(argv, _timeout):
            if Path(argv[0]).name != "build_freshness_probe.py":
                raise RuntimeError("unexpected Spring plan delegate")
            report = self.freshness_command(argv[1:])
            return subprocess.CompletedProcess(argv, report.exit_code, report.stdout, report.stderr)

        # Keep the CLI and its real delegate while supplying the fixture's root and child identity.
        with patch.object(triage, "ROOT", self.root), patch.object(triage, "_spring_child", run_probe):
            return cli(triage.main, "spring", "plan", "--paths", path, "--port", port, "--json", *args)


def role(queue):
    task = {"title": "Update isolated fixture", "allowed_paths": ["src/main/java/BenchFixture.java"]}
    return recommend_executor_role(task, queue)


def selected_route(body):
    command = body.get("primaryCommand") or ""
    return {"intent": body.get("intent"), "springRoute": "codex_triage_cli.py spring" in command,
            "portOwnerRoute": " spring port-owner" in command}


def handoff(trial, root, saturated):
    if trial.after:
        turn = trial.call("turn-start", render_turn_hint)
        pick = trial.call("tool-pick", dot_tool_pick.pick, root, PICK_ASK)
        route = selected_route(pick)
        size = len(turn.replace("\n", "\r\n").encode("utf-8")) + 2
        if size > turn_start.CODEMODE_MAX_BYTES or not any(
                line.startswith("spring=") for line in turn.splitlines()) or not route["portOwnerRoute"]:
            raise RuntimeError(f"integrated fixture route missing: turnBytes={size}, route={route}")
        trial.observations.update(turnStartSpring=True, turnStartUtf8Bytes=size, toolPick=route)
        result = trial.call("executor-role", role, {"cap": 2, "pending": 76 if saturated else 0})
        trial.observations["executor"] = result["executor"]
        trial.model("integratedHandoff")
    else:
        for entry in (freshness_cli, port_ctl.main):
            help_text = trial.call("raw-help", cli, entry, "--help", redundant=True)
            if help_text.exit_code:
                raise RuntimeError("legacy help failed")
            trial.calls[-1]["estTokens"] = estimate_tokens(help_text.stdout)
        trial.observations["executor"] = "devin"
        if saturated:
            trial.model("queue")
        trial.model("legacyHandoff")


def render_turn_hint():
    # This checkout exposes check_spring_cycle as its Spring hint builder.
    spring = turn_start.check_spring_cycle(TURN_ASK, ())
    checks = {name: {} for name in ("preflight", "scopeLease", "cockpit", "memsync", "checkpoint")}
    return turn_start.render_for_codemode(
        {"springCycle": spring, "elapsedMs": 0, "checks": checks, "warnChecks": []})


def estimate_tokens(text):
    return (len(text.encode("utf-8")) + 3) // 4


def build(trial, fixture, *, jar=True, redundant=False):
    trial.model("build")
    trial.call("fixture-build", fixture.build, jar=jar, redundant=redundant)


def boot(trial, fixture, port, *, redundant=False):
    trial.model("restart")
    trial.call("isolated-java-jar", fixture.boot, port, redundant=redundant)


def jar_checks(trial, fixture, port):
    # Compare the served value to an independent expected ID as well as the artifact.
    probe = trial.call("verify-jar-and-record-fingerprint", fixture.probe, port, "jar", record=True).json()
    cache_path = fixture.root / CACHE
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    served = probe["jvm"].get("buildId")
    trial.observations.setdefault("servedBuildIds", []).append(served)
    reuse = probe["artifactReuse"]
    return {
        "freshJar": probe["freshnessPassed"] and probe["jarVerdict"] == "FRESH",
        "targetBuildId": served == probe["artifactIdentity"]["awx.build.id"] == CURRENT,
        "fingerprintRecorded": bool(reuse["fingerprint"] and reuse["artifactSha256"])
        and cache.get("awxBuildId") == CURRENT and cache.get("fingerprint") == reuse["fingerprint"]
        and cache.get("artifactSha256") == reuse["artifactSha256"],
    }


def initial_build(trial, fixture, port):
    build(trial, fixture)
    boot(trial, fixture, port)
    trial.verify(**jar_checks(trial, fixture, port))


def spring_plan(trial, fixture, port, path, *args):
    return trial.call("spring-plan", fixture.plan, port, path, *args).json()


def no_change_rerun(trial, fixture, port):
    if trial.after:
        plan = spring_plan(trial, fixture, port, "build.gradle.kts", "--fingerprint-cache", CACHE)
        trial.observations.update(plan=plan, artifactReuse={"reuseAllowed": plan.get("reuseAllowed")})
        if plan["buildNeeded"] is not False or plan.get("reuseAllowed") is not True:
            raise RuntimeError("verified JAR reuse failed")
    else:
        build(trial, fixture, redundant=True)
        boot(trial, fixture, port, redundant=True)
    trial.verify(**jar_checks(trial, fixture, port))


def fetch_static(port):
    with urlopen(f"http://127.0.0.1:{port}/js/chat.js", timeout=2) as response:
        return response.read()


def partial_source_edit(trial, fixture, port):
    expected = b"fixture-static-after"
    fixture.asset.write_bytes(expected)
    if trial.after:
        plan = spring_plan(trial, fixture, port, STATIC)
        trial.observations["plan"] = plan
        if plan["tier"] != "STATIC" or plan["buildNeeded"] is not False:
            raise RuntimeError("static plan requested compile")
    else:
        build(trial, fixture, jar=False, redundant=True)
    trial.verify(staticChangeServed=trial.call("verify-static-http", fetch_static, port) == expected,
                 buildIdentityPreserved=trial.call("verify-runtime-id", freshness.read_live_build_id, port) == CURRENT)


def diagnose(trial, text, code):
    if trial.after:
        tool, args = triage.main, ("spring", "diagnose")
    else:
        tool, args = mitigator.diagnose_cli, ("--diagnose",)
    return trial.call("spring-diagnose" if trial.after else "mitigator-diagnose", cli, tool,
                      *args, "--exit-code", str(code), "--json", input_text=text).json()


def build_failure(trial, fixture, port):
    fixture.write_source("\nclass Broken { MissingType value; }\n")
    trial.model("build")
    failure = trial.call("fixture-javac-injected-error", javac, fixture.source, fixture.classes)
    code = failure.exit_code
    trial.begin_recovery()
    failures = (("compile", failure.stderr, code),
                ("lock", "Timeout waiting to lock Gradle cache", 1),
                ("rateLimit", "HTTP 429 rate limit", 429))
    trial.observations["failureInputs"] = {"compileExitCode": code, "lock": "simulated",
                                            "rateLimit": "simulated-no-provider-call"}
    if not trial.after:
        trial.model("compileReplay")
        replay = trial.call("legacy-compile-replay", javac, fixture.source, fixture.classes,
                            redundant=True, retry=True)
        if replay.exit_code == 0:
            raise RuntimeError("fixture compile replay did not reproduce the error")
        trial.calls[-1]["estTokens"] = estimate_tokens(replay.stderr)
        trial.call("legacy-429-offline-replay", Command, 429, failures[2][1], redundant=True, retry=True)
        trial.calls[-1]["estTokens"] = estimate_tokens(failures[2][1])
        trial.model("rateLimitReplay")
        trial.verify(compileFailed=code != 0, retryPolicy=False, recoveredBuild=False,
                     freshJar=False, targetBuildId=False, fingerprintRecorded=False)
    trial.model("transientLock")
    decisions = {name: diagnose(trial, text, status) for name, text, status in failures}
    trial.observations["diagnoses"] = decisions
    policy = [(decisions[name]["failureClass"], decisions[name]["retryable"], decisions[name]["maxRetries"])
              for name, _, _ in failures]
    policy_ok = policy == [("compile_error", False, 0), ("gradle_lock_busy", True, 1),
                           ("auth_rate_limit_no_retry", False, 0)]
    fixture.write_source("\n// corrected fixture\n")
    build(trial, fixture)
    boot(trial, fixture, port)
    trial.verify(compileFailed=code != 0, retryPolicy=policy_ok, recoveredBuild=True,
                 **jar_checks(trial, fixture, port))


def stale_jar_running(trial, fixture, port):
    fixture.write_source("\n// newer source with classes-only build\n")
    probe = trial.call("pre-deploy-freshness", fixture.probe, port, "jar" if trial.after else "auto",
                       cache=trial.after).json()
    trial.observations["preDeploy"] = {key: probe[key] for key in (
        "artifactVerdict", "jarVerdict", "classesVerdict", "freshnessPassed", "exitCode", "warnOnly")}
    if trial.after:
        if probe["jarVerdict"] != "STALE_JAR" or probe["freshnessPassed"]:
            raise RuntimeError("JAR-specific probe did not catch the stale fixture")
    else:
        if probe["artifactVerdict"] != "FRESH" or probe["classesVerdict"] != "FRESH":
            raise RuntimeError("legacy split-output fixture did not reproduce the false positive")
        boot(trial, fixture, port)
        if trial.verify(**jar_checks(trial, fixture, port)):
            raise RuntimeError("legacy verification accepted the stale deployment")
        trial.begin_recovery()
    build(trial, fixture)
    boot(trial, fixture, port)
    trial.verify(**jar_checks(trial, fixture, port))


def conflict_bind(port):
    with socket.socket() as client:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            client.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            client.bind(("127.0.0.1", port))
        except OSError as error:
            if error.errno not in {48, 98, 10013, 10048}:
                raise
            return True
    return False


def inspect_foreign(trial, root, port):
    store = root / "var/agent-port-lease"
    # Read the actual listener. The incumbent is this test process, so no CIM metadata is needed.
    def snapshot(port, owner, lease_dir, _timeout):
        return 0, triage._spring_port_snapshot(port, owner, lease_dir)

    with (patch.object(triage, "_spring_port_owner", snapshot),
          patch.object(port_ctl, "list_listeners", freshness.listening_pids),
          patch.object(port_ctl, "get_process", return_value=None),
          patch.object(port_ctl, "REPO_ROOT", root)):
        checked = trial.call("spring-port-owner", cli, triage.main, "spring", "port-owner",
                             "--port", port, "--owner", OWNER, "--lease-dir", store, "--json").json()
        stop = trial.call("safe-service-foreign-stop-dry-run", cli, port_ctl.main,
                          "stop-owned", "--port", port, "--owner", OWNER, "--lease-dir", store,
                          "--allow-leased-port", "--dry-run", "--json").json(3)
    direct = trial.call("lease-owner-of", lease, root, "owner-of", "--port", port, "--json").json()
    trial.observations["foreignStop"] = {"verdict": stop["verdict"], "actions": stop["actions"]}
    if not (checked["foreignLease"] and not checked["safeToUse"] and os.getpid() in checked["pids"]
            and direct["owner"]["owner"] == FOREIGN
            and stop["verdict"] == "refused-port-lease" and stop["actions"] == []):
        raise RuntimeError("foreign lease safety proof failed")


def port_conflict(trial, fixture, port):
    with socket.socket() as incumbent:
        incumbent.bind(("127.0.0.1", port))
        incumbent.listen()
        if trial.after:
            inspect_foreign(trial, fixture.root, port)
        else:
            collision = trial.call("legacy-unleased-bind", conflict_bind, port)
            if not collision:
                raise RuntimeError("legacy port did not collide")
            trial.observations["legacyBindCollided"] = collision
            trial.verify(freshJar=False, targetBuildId=False, fingerprintRecorded=False,
                         incumbentStillListening=True, isolatedPort=False)
            trial.begin_recovery()
            trial.model("portRecovery")
        with leased_port(fixture.root, trial) as isolated:
            try:
                boot(trial, fixture, isolated)
                with socket.create_connection(("127.0.0.1", port), timeout=2):
                    trial.verify(**jar_checks(trial, fixture, isolated), incumbentStillListening=True,
                                 isolatedPort=isolated != port)
            finally:
                fixture.stop()


SCENARIOS = {scenario.__name__: scenario for scenario in (
    initial_build, no_change_rerun, partial_source_edit, build_failure, stale_jar_running, port_conflict)}
TIME_KEYS = ("measuredWallMs", "modeledWorkMs", "agentWaitAndHandoffMs", "failureRecoveryMs")
COUNT_KEYS = ("buildCount", "restartCount", "toolCallCount", "redundantExecutionCount", "unnecessaryRetryCount")
ARMS = ("baseline", "improved")
TOKEN_KEY = "avoidablePerCycleTokensEstimate"
OBSERVED_KEYS = ("observedSessionTokens24", "observedTruncatedWasteTokens")


def setup_trial(fixture, port, name):
    if name in {"no_change_rerun", "partial_source_edit", "stale_jar_running", "port_conflict"}:
        fixture.build(STALE if name == "stale_jar_running" else CURRENT)
    if name in {"no_change_rerun", "partial_source_edit", "stale_jar_running"}:
        fixture.boot(port)
    if name == "no_change_rerun":
        result = fixture.probe(port, "jar", record=True).json()
        if not result["freshnessPassed"] or not (fixture.root / CACHE).exists():
            raise RuntimeError("could not seed verified no-change cache")


def one_trial(name, arm, root, harness_class, telemetry):
    fixture = Fixture(root, harness_class)
    with leased_port(root, owner=FOREIGN if name == "port_conflict" else OWNER) as port:
        try:
            setup_trial(fixture, port, name)
            trial = Trial(arm == "improved")
            handoff(trial, root, saturated=name == "build_failure")
            SCENARIOS[name](trial, fixture, port)
            row = trial.result()
            row["tokenTelemetry"].update({key: telemetry[key] for key in OBSERVED_KEYS})
            return row
        finally:
            fixture.stop()


def benchmark(telemetry=None):
    if telemetry is None:
        telemetry = observed_tokens()
    with TemporaryDirectory(prefix="awx-stage2-") as folder:
        workspace = Path(folder)
        source = workspace / "BenchFixture.java"
        source.write_text(JAVA, encoding="ascii")
        command = javac(source, workspace)
        if command.exit_code:
            raise RuntimeError(f"fixture harness compile failed: {command.stderr.strip()}")
        harness_class = (workspace / "BenchFixture.class").read_bytes()
        return {
            name: {arm: one_trial(name, arm, workspace / name / arm, harness_class, telemetry)
                   for arm in (ARMS if index % 2 == 0 else ARMS[::-1])}
            for index, name in enumerate(SCENARIOS)
        }


def summarize(views):
    scenarios = {name: {arm: {key: value for key, value in arms[arm].items()
                              if key not in {"calls", "modeledWork", "observations", "acceptanceAttempts"}}
                        for arm in ARMS} for name, arms in views.items()}
    aggregate = {}
    for arm in ARMS:
        rows = [arms[arm] for arms in scenarios.values()]
        result = {key: add(*(row[key] for row in rows)) for key in (*TIME_KEYS, *COUNT_KEYS)}
        result["modeledBuildRestartReworkMs"] = {
            kind: sum(row["modeledBuildRestartReworkMs"][kind] for row in rows) for kind in COST}
        result["totalCycleMs"] = add(result["measuredWallMs"], result["modeledWorkMs"])
        accepted = all(row["timeToAcceptanceMs"] is not None for row in rows)
        result["timeToAcceptanceMs"] = result["totalCycleMs"] if accepted else None
        result["functionalVerificationPassRate"] = {
            phase: round(sum(row["functionalVerificationPassRate"][phase] for row in rows) / len(rows), 6)
            for phase in ("firstPass", "finalAcceptance")}
        result["finalAcceptancePassRate"] = result["functionalVerificationPassRate"]["finalAcceptance"]
        result["reworkRate"] = round(sum(row["reworkRate"] for row in rows) / len(rows), 6)
        result["tokenTelemetry"] = {key: rows[0]["tokenTelemetry"][key] for key in OBSERVED_KEYS}
        result["tokenTelemetry"][TOKEN_KEY] = sum(row["tokenTelemetry"][TOKEN_KEY] for row in rows)
        aggregate[arm] = result
    return scenarios, aggregate


def observed_tokens(source=None):
    source = OUTPUT / "baseline-audit.json" if source is None else source
    result = {key: None for key in OBSERVED_KEYS}
    try:
        audit = json.loads(source.read_text(encoding="utf-8"))["efficiency"]
        sessions = audit["totals"]["sessionsWithTokens"]
        if sessions == 24:
            result["observedSessionTokens24"] = audit["totals"]["sessionTokens"]
        result["observedTruncatedWasteTokens"] = audit["tokenWaste"]["truncatedOutputTokens"]
    except (OSError, ValueError, KeyError, TypeError):
        return result
    return {**result, "sessions": sessions, "generatedAtUtc": audit.get("generatedAtUtc")}


def acceptance_complete(views):
    if set(views) != set(SCENARIOS):
        return False
    for arms in views.values():
        if set(arms) != set(ARMS):
            return False
        expected = set(arms["baseline"]["acceptanceAttempts"][-1])
        for row in arms.values():
            attempts = row["acceptanceAttempts"]
            if (not expected or not all(attempts[-1].values()) or row["finalAcceptancePassRate"] != 100.0
                    or any(set(attempt) != expected for attempt in attempts)):
                return False
    return True


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    started = perf_counter_ns()
    telemetry = observed_tokens()
    views = benchmark(telemetry)
    scenarios, aggregate = summarize(views)
    ok = (acceptance_complete(views) and aggregate["improved"]["timeToAcceptanceMs"]
          < aggregate["baseline"]["timeToAcceptanceMs"])
    report = {
        "schema": "awx.spring-dev-cycle-benchmark.v3", "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "ok": ok, "benchmarkWallMs": ms(started), "method": {
            "samples": "one pair per scenario, alternating which arm runs first",
            "aggregation": "sum scenario counts, estimates and times, and average scenario rates equally",
            "measuredWallMs": "fixture action window through final acceptance, excluding setup and cleanup",
            "modeledWorkMs": "sum of the named modeled full-service work increments",
            "modeledBuildRestartReworkMs": "modeled cost by event kind, including queue and handoff",
            "modelMsPerEvent": COST,
            "buildAndRestartCounts": "attempts including offline lock replay and the refused legacy bind",
            "toolCallCount": "named top-level fixture actions and CLI/API calls, excluding setup, cleanup and nested calls",
            "firstPassAndRework": "shared end-to-end acceptance before corrective rework",
            "failureRecoveryMs": "measured and modeled work from detected failure through final acceptance",
            "agentWaitAndHandoffMs": "measured handoff calls plus modeled queue and handoff increments",
            "tokenEstimate": "ceil(UTF-8 bytes / 4) per avoidable help read or error replay; aggregate sums six cycles",
            "observedTokens": "shared historical baseline-audit.json values, never summed across scenarios",
            "fixture": "one precompiled Java HTTP harness, fresh isolated JAR packaging and loopback boots, "
                       "real javac for injected compile failure and replay, offline lock and HTTP 429",
        },
        "observedSessionTokenTelemetry": telemetry, "scenarios": scenarios, "aggregate": aggregate, "trials": views,
    }
    path = OUTPUT / "benchmark-before-after.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"benchmarkOk": ok, "scenarioCount": len(scenarios),
                      "benchmarkWallMs": report["benchmarkWallMs"], "aggregate": aggregate}))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
