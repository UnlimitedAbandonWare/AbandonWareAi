#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""g2_fast_agent_latency_harness.py — Devin3 input->output latency harness.

Measures the G2 fast-agent budget contract:
  fast/cache path ~0.1s | normal path 1-5s | fallback -> large LLM | TTFT + total.

Two measurement planes:
  mock  : MockG2FastAgent stub (cache memoization / streamed small-model path /
          forced fallback). Works before com.example.lms.g2.fast.G2FastAgent or
          a token-capable /api/chat/sync exist.
  live  : real HTTP probes against a base URL (default http://127.0.0.1:18180):
          GET /api/public/g2/even-agent-connection, GET /chat, and ONE
          unauthenticated POST /api/chat/sync (expected 401/403 — measures the
          ingress floor; no retry per auth rules).

Usage:
  python -B scripts/g2_fast_agent_latency_harness.py [--mode all|mock|live]
      [--runs N] [--base-url URL] [--timeout SEC] [--mock-scale F]
      [--out PATH] [--stdout-json]

Writes docs/grokbot-handoff/g2_fast_agent/latency_results/summary.json by
default. Exit 0 unless the harness itself fails; endpoint errors are recorded
as samples (fail-soft), not process failures.
"""

import argparse
import http.client
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA_VERSION = "awx.g2.latency-harness.v1"
HARNESS_VERSION = "1.0.0"

FAST_MAX_MS = 100.0          # brief: fast/cache path ~0.1s
NORMAL_MIN_MS = 1000.0       # brief: normal path 1-5s
NORMAL_MAX_MS = 5000.0
LOCAL_MAX_MS = 1800.0        # FastPathRouter.Config.defaults() localMaxBudget

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "docs" / "grokbot-handoff" / "g2_fast_agent" / "latency_results" / "summary.json"

G2_FAST_AGENT_SRC = "main/java/com/example/lms/g2/fast/G2FastAgent.java"
G2_FAST_REG_SRC = "main/java/com/example/lms/g2/agent/G2FastAgentRegistration.java"
G2_FAST_SRC_DIR = "main/java/com/example/lms/g2/fast"
G2_FAST_CLASSES_DIR = "build/g2fast/main"
G2_RELEASES_DIR = "run/g2-runtime/releases"
G2_PREFERRED_RELEASE = "daea32da22a50e5ae834"

# G2FastResult.Route -> harness path bucket used for target evaluation.
ROUTE_TO_PATH = {
    "CACHE": "cache",
    "PRECOMPUTED": "cache",
    "LOCAL_MODEL": "local",
    "FALLBACK_LLM": "fallback",
    "DEGRADED": "degraded",
}


def _now():
    return time.perf_counter()


def _ms(dt):
    return round(dt * 1000.0, 3)


@dataclass
class MockProfile:
    """Timing model for the stub agent (milliseconds)."""
    normal_first_token_ms: float = 120.0
    normal_per_token_ms: float = 25.0
    normal_tokens: int = 55
    fast_fail_ms: float = 80.0
    fallback_first_token_ms: float = 400.0
    fallback_per_token_ms: float = 30.0
    fallback_tokens: int = 80
    scale: float = 1.0

    @classmethod
    def realistic(cls, scale=1.0):
        return cls(scale=scale)

    @classmethod
    def instant(cls):
        return cls(0, 0, 8, 0, 0, 0, 8, 0.0)


@dataclass
class MockResult:
    answer: str
    path: str                      # cache | normal | fallback
    first_token_ms: float
    token_count: int
    stages: dict = field(default_factory=dict)
    fallback_used: bool = False


class MockG2FastAgent:
    """Stub for com.example.lms.g2.fast.G2FastAgent.handle(String).

    Semantics: identical inputs after the first are memoized (cache path);
    fresh inputs stream from the simulated small local model (normal path);
    inputs tagged [force-fallback] make the fast stage 'fail' and fall back to
    the simulated large LLM (fallback path). TTFT is measured inside handle().
    """

    def __init__(self, profile=None):
        self.profile = profile or MockProfile.realistic()
        self._memo = {}

    def _sleep(self, ms):
        ms = ms * self.profile.scale
        if ms > 0:
            time.sleep(ms / 1000.0)

    def _stream(self, first_delay_ms, per_token_ms, n_tokens, on_token, t0):
        """Simulated token stream; returns (answer, first_token_ms, n)."""
        parts = []
        first_ms = None
        for i in range(n_tokens):
            self._sleep(first_delay_ms if i == 0 else per_token_ms)
            parts.append("tok%d " % i)
            if first_ms is None:
                first_ms = _ms(_now() - t0)
            if on_token:
                on_token("tok%d " % i)
        return "".join(parts).strip(), (first_ms if first_ms is not None else _ms(_now() - t0)), n_tokens

    def handle(self, user_input, on_token=None):
        t0 = _now()
        if user_input in self._memo:
            answer = self._memo[user_input]
            if on_token:
                on_token(answer)
            dt = _ms(_now() - t0)
            return MockResult(answer=answer, path="cache", first_token_ms=dt,
                              token_count=1, stages={"cache_ms": dt})
        if "[force-fallback]" in user_input:
            self._sleep(self.profile.fast_fail_ms)
            fast_ms = _ms(_now() - t0)
            answer, ft, n = self._stream(
                self.profile.fallback_first_token_ms,
                self.profile.fallback_per_token_ms,
                self.profile.fallback_tokens, on_token, t0)
            total = _ms(_now() - t0)
            return MockResult(answer=answer, path="fallback", first_token_ms=ft,
                              token_count=n, fallback_used=True,
                              stages={"fast_ms": fast_ms, "fallback_ms": round(total - fast_ms, 3)})
        answer, ft, n = self._stream(
            self.profile.normal_first_token_ms,
            self.profile.normal_per_token_ms,
            self.profile.normal_tokens, on_token, t0)
        gen_ms = _ms(_now() - t0)
        self._memo[user_input] = answer
        return MockResult(answer=answer, path="normal", first_token_ms=ft,
                          token_count=n, stages={"generate_ms": gen_ms})


def evaluate_targets(path, total_ms):
    """Map (path, latency) -> {target, verdict}; verdict in
    within|below|above|recorded|informational."""
    if path == "cache":
        v = "within" if total_ms <= FAST_MAX_MS else "above"
        return {"target": "fast<=100ms", "verdict": v}
    if path == "normal":
        if total_ms < NORMAL_MIN_MS:
            v = "below"
        elif total_ms > NORMAL_MAX_MS:
            v = "above"
        else:
            v = "within"
        return {"target": "normal=1000-5000ms", "verdict": v}
    if path == "local":
        v = "within" if total_ms <= LOCAL_MAX_MS else "above"
        return {"target": "local<=1800ms", "verdict": v}
    if path in ("fallback", "degraded"):
        return {"target": path + "=recorded", "verdict": "recorded"}
    return {"target": "informational", "verdict": "informational"}


def measure_call(fn, path_hint=None, group=None, input_label=None):
    """Time one input->output call; returns a sample dict (never raises)."""
    t0 = _now()
    try:
        res = fn()
        total = _ms(_now() - t0)
        if isinstance(res, MockResult):
            path, ft, tok = res.path, res.first_token_ms, res.token_count
            stages, fb = res.stages, res.fallback_used
        else:
            path, ft, tok, stages, fb = path_hint or "call", None, None, {}, False
        ev = evaluate_targets(path, total)
        return {"group": group, "path": path, "status": "ok",
                "first_token_ms": ft, "total_ms": total,
                "token_count": tok, "stages": stages, "fallback_used": fb,
                "target": ev["target"], "verdict": ev["verdict"],
                "input_label": input_label}
    except Exception as exc:
        return {"group": group, "path": path_hint or "call", "status": "error",
                "detail": str(exc), "first_token_ms": None,
                "total_ms": _ms(_now() - t0),
                "target": "informational", "verdict": "informational",
                "input_label": input_label}


def run_mock_suite(runs=3, profile=None, agent=None):
    """Cache + normal + fallback samples. Runs are independent inputs."""
    agent = agent or MockG2FastAgent(profile=profile)
    samples = []
    warm = "status please"
    agent.handle(warm)  # memoize -> subsequent identical calls are cache hits
    for i in range(runs):
        samples.append(measure_call(
            lambda: agent.handle(warm), group="mock_cache",
            input_label="repeat:%s" % warm))
        samples.append(measure_call(
            lambda i=i: agent.handle("fresh question %d about build latency" % i),
            group="mock_normal", input_label="fresh:%d" % i))
        samples.append(measure_call(
            lambda i=i: agent.handle("[force-fallback] deep question %d" % i),
            group="mock_fallback", input_label="fallback:%d" % i))
    return samples


def probe_http(url, method="GET", body=None, headers=None, timeout=10.0,
               group="live", input_label=None):
    """One bounded HTTP measurement. first_token_ms = time-to-first-body-byte
    after send (headers included); total_ms = connect->last byte. Never raises,
    never retries."""
    parsed = urllib.parse.urlparse(url)
    conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    target = parsed.path or "/"
    if parsed.query:
        target += "?" + parsed.query
    t0 = _now()
    try:
        conn = conn_cls(parsed.hostname, port, timeout=timeout)
        connect_ms = _ms(_now() - t0)
        t1 = _now()
        conn.request(method, target, body=body, headers=headers or {})
        resp = conn.getresponse()
        first = resp.read(1)
        first_token_ms = _ms(_now() - t1)
        rest = resp.read()
        total_ms = _ms(_now() - t0)
        status_code = resp.status
        conn.close()
        return {"group": group, "path": "http", "status": "http_%d" % status_code,
                "http_status": status_code, "method": method, "url": url,
                "connect_ms": connect_ms, "first_token_ms": first_token_ms,
                "total_ms": total_ms, "bytes": len(first) + len(rest),
                "target": "informational", "verdict": "informational",
                "input_label": input_label}
    except Exception as exc:
        return {"group": group, "path": "http", "status": "error",
                "method": method, "url": url, "detail": str(exc),
                "first_token_ms": None, "total_ms": _ms(_now() - t0),
                "target": "informational", "verdict": "informational",
                "input_label": input_label}


def run_live_suite(base_url, runs=3, timeout=20.0):
    """Live probes against a real server. Single no-auth /api/chat/sync POST is
    the ingress-floor measurement (expected 401/403, reported once, no retry)."""
    base = base_url.rstrip("/")
    samples = []
    for _ in range(runs):
        samples.append(probe_http(
            base + "/api/public/g2/even-agent-connection", method="GET",
            timeout=timeout, group="live_even_agent_connection",
            input_label="even-agent-connection"))
    for _ in range(runs):
        samples.append(probe_http(
            base + "/chat", method="GET", timeout=timeout,
            group="live_chat_surface", input_label="chat-surface"))
    sync_body = json.dumps({
        "model": "g2-fast-agent",
        "messages": [{"role": "user", "content": "latency harness probe"}],
        "stream": False}).encode("utf-8")
    samples.append(probe_http(
        base + "/api/chat/sync", method="POST", body=sync_body,
        headers={"Content-Type": "application/json"}, timeout=timeout,
        group="live_chat_sync_noauth", input_label="chat-sync-noauth"))
    return samples


def _stats(values):
    if not values:
        return {"count": 0}
    s = sorted(values)
    return {"count": len(s), "min": round(s[0], 3), "max": round(s[-1], 3),
            "mean": round(statistics.fmean(s), 3),
            "p50": round(statistics.median(s), 3),
            "p95": round(s[min(len(s) - 1, int(0.95 * (len(s) - 1)) + (1 if len(s) > 1 else 0))], 3)}


def aggregate(samples):
    groups = {}
    for s in samples:
        g = groups.setdefault(s.get("group") or "ungrouped", {"_tot": [], "_ft": [], "_verd": {}})
        if s.get("total_ms") is not None:
            g["_tot"].append(s["total_ms"])
        if s.get("first_token_ms") is not None:
            g["_ft"].append(s["first_token_ms"])
        v = s.get("verdict", "informational")
        g["_verd"][v] = g["_verd"].get(v, 0) + 1
    out = {}
    for name, g in groups.items():
        out[name] = {"count": sum(g["_verd"].values()),
                     "total_ms": _stats(g["_tot"]),
                     "first_token_ms": _stats(g["_ft"]),
                     "verdicts": g["_verd"]}
    return out


# --------------------------------------------------------------------------
# JVM probe: measures the REAL com.example.lms.g2.fast classes (Devin2 fastpath)
# inside a JVM via the G2FastAgent(FastPathRouter, enabled) test seam — no Spring.
# Emits one JSON line per call; the harness maps Route -> path via ROUTE_TO_PATH.
# --------------------------------------------------------------------------

JVM_PROBE_SOURCE = r"""
import com.example.lms.g2.fast.FastPathCache;
import com.example.lms.g2.fast.FastPathRouter;
import com.example.lms.g2.fast.FallbackLlmClient;
import com.example.lms.g2.fast.G2FastAgent;
import com.example.lms.g2.fast.G2FastResult;
import com.example.lms.g2.fast.LocalModelClient;
import com.example.lms.g2.agent.cli.BackendFailure;
import com.example.lms.g2.agent.cli.G2CliBackend;
import java.time.Duration;
import java.util.List;

public class G2FastLatencyProbe {
    static String esc(String s) {
        return s == null ? "" : s.replace("\\", "\\\\").replace("\"", "\\\"");
    }
    static void emit(String scenario, int run, G2FastResult r, long wallMs, long ttfbMs) {
        System.out.println("{\"scenario\":\"" + scenario + "\",\"run\":" + run
            + ",\"route\":\"" + r.route() + "\",\"elapsedMs\":" + r.elapsedMs()
            + ",\"firstTokenMs\":" + r.firstTokenMs() + ",\"ttfbMs\":" + ttfbMs
            + ",\"wallMs\":" + wallMs + ",\"model\":\"" + esc(r.model())
            + "\",\"reason\":\"" + esc(r.fallbackReason()) + "\",\"ok\":" + r.ok()
            + ",\"chars\":" + r.content().length() + "}");
    }
    public static void main(String[] args) throws Exception {
        int runs = args.length > 0 ? Integer.parseInt(args[0]) : 3;
        String ollamaUrl = args.length > 1 ? args[1] : "http://127.0.0.1:11434";
        String ollamaModel = args.length > 2 ? args[2] : "qwen2.5:0.5b";

        // cache: real FastPathCache seeded entry -> CACHE route
        FastPathCache cache = new FastPathCache(256, Duration.ofMinutes(5));
        cache.put("배터리 상태 알려줘", new FastPathCache.Entry("배터리는 82퍼센트입니다.", "seeded"));
        LocalModelClient ollama = LocalModelClient.ollama(
                ollamaUrl, ollamaModel, Duration.ofMillis(300), Duration.ofMillis(1));
        G2FastAgent agent = new G2FastAgent(new FastPathRouter(cache, ollama,
                FallbackLlmClient.none(), FastPathRouter.Config.defaults()), true);
        for (int i = 0; i < runs; i++) {
            long t0 = System.nanoTime();
            G2FastResult r = agent.handle("배터리 상태 알려줘");
            emit("jvm_cache", i, r, (System.nanoTime() - t0) / 1000000L, -1L);
        }
        // precomputed: deterministic canned intent -> PRECOMPUTED route
        for (int i = 0; i < runs; i++) {
            long t0 = System.nanoTime();
            G2FastResult r = agent.handle("안녕하세요");
            emit("jvm_precomputed", i, r, (System.nanoTime() - t0) / 1000000L, -1L);
        }
        // real local-down failover: real Ollama probe (server expected down) +
        // real FallbackLlmClient.none() -> DEGRADED with true stage costs.
        for (int i = 0; i < runs; i++) {
            LocalModelClient fresh = LocalModelClient.ollama(
                    ollamaUrl, ollamaModel, Duration.ofMillis(300), Duration.ofMillis(1));
            G2FastAgent a2 = new G2FastAgent(new FastPathRouter(cache, fresh,
                    FallbackLlmClient.none(), FastPathRouter.Config.defaults()), true);
            long t0 = System.nanoTime();
            G2FastResult r = a2.handle("독창적인 질문 " + i + " 번입니다");
            emit("jvm_degraded_local_down", i, r, (System.nanoTime() - t0) / 1000000L, -1L);
        }
        // cli entry: answer(Turn, budget) converts DEGRADED -> BackendFailure
        for (int i = 0; i < runs; i++) {
            G2FastAgent a3 = new G2FastAgent(new FastPathRouter(cache,
                    LocalModelClient.disabled("bench"), FallbackLlmClient.none(),
                    FastPathRouter.Config.defaults()), true);
            long t0 = System.nanoTime();
            try {
                a3.answer(new G2CliBackend.Turn("s1", "긴 질문 " + i, List.of(), "", false),
                        Duration.ofSeconds(8));
                emit("jvm_answer_cli", i, G2FastResult.degraded("unthrown", 0L),
                        (System.nanoTime() - t0) / 1000000L, -1L);
            } catch (BackendFailure bf) {
                emit("jvm_answer_cli", i, G2FastResult.degraded(
                        "backend_failure:" + bf.kind(), 0L),
                        (System.nanoTime() - t0) / 1000000L, -1L);
            }
        }
        if (ollama instanceof LocalModelClient.Ollama o) o.close();
    }
}
"""


def _fwd(p):
    """Forward-slash path for javac/java @argfiles (backslash = escape char)."""
    return str(p).replace("\\", "/")


def _release_cp_dirs(root=ROOT):
    """Exploded class dirs (cp000..cpNNN) of the deployed release; preferred
    release hash first, else the last release dir that has any cp* entries."""
    rel_root = Path(root) / G2_RELEASES_DIR
    if not rel_root.is_dir():
        return []
    candidates = sorted(p for p in rel_root.iterdir() if p.is_dir())
    preferred = rel_root / G2_PREFERRED_RELEASE
    ordered = ([preferred] if preferred.is_dir() else []) + \
        [p for p in reversed(candidates) if p != preferred]
    for rel in ordered:
        cps = sorted(rel.glob("cp*"))
        if cps:
            return cps
    return []


def _cp_entries(cp_dirs):
    """Classpath entries: each cp dir itself (exploded classes) plus dir/*
    wildcard (jar files). Java expands dir/* to jars only, so both are needed."""
    out = []
    for d in cp_dirs:
        out.append(_fwd(d))
        out.append(_fwd(d) + "/*")
    return out


def _fast_classes_dir(root=ROOT):
    d = Path(root) / G2_FAST_CLASSES_DIR
    return d if (d / "com" / "example" / "lms" / "g2" / "fast" / "G2FastAgent.class").exists() else None


def _compile_fast_sources(dest, cp_dirs):
    """Fallback when build/g2fast/main is absent: javac the six g2.fast sources
    against the deployed classpath. Returns the output dir or None."""
    src_dir = Path(ROOT) / G2_FAST_SRC_DIR
    sources = sorted(src_dir.glob("*.java")) if src_dir.is_dir() else []
    if not sources or not cp_dirs or not shutil.which("javac"):
        return None
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    cp = ";".join(_cp_entries(cp_dirs))
    argf = dest / "javac.args"
    argf.write_text('-encoding\nUTF-8\n-cp "%s"\n-d "%s"\n-parameters\n%s\n'
                    % (cp, _fwd(dest), "\n".join('"%s"' % _fwd(s) for s in sources)),
                    encoding="utf-8")
    proc = subprocess.run(["javac", "@%s" % argf], capture_output=True,
                          text=True, timeout=180)
    if proc.returncode != 0:
        return None
    return dest


def run_jvm_suite(runs=3, root=ROOT, ollama_url="http://127.0.0.1:11434",
                  ollama_model="qwen2.5:0.5b", timeout=120.0):
    """Measure the real G2FastAgent classes in a JVM. One sample per scenario
    set; returns error samples (never raises) when prerequisites are missing."""
    if not shutil.which("java") or not shutil.which("javac"):
        return [{"group": "jvm", "path": "degraded", "status": "error",
                 "detail": "java/javac not on PATH", "total_ms": None,
                 "first_token_ms": None, "target": "recorded",
                 "verdict": "recorded"}]
    cp_dirs = _release_cp_dirs(root)
    classes = _fast_classes_dir(root)
    tmp = Path(tempfile.mkdtemp(prefix="g2lat-"))
    try:
        if classes is None:
            classes = _compile_fast_sources(tmp / "fast-classes", cp_dirs)
        if classes is None or not cp_dirs:
            return [{"group": "jvm", "path": "degraded", "status": "error",
                     "detail": "fast classes or release classpath missing "
                               "(classes=%s cp=%d)" % (classes, len(cp_dirs)),
                     "total_ms": None, "first_token_ms": None,
                     "target": "recorded", "verdict": "recorded"}]
        cp = ";".join([_fwd(classes)] + _cp_entries(cp_dirs))
        src = tmp / "G2FastLatencyProbe.java"
        src.write_text(JVM_PROBE_SOURCE, encoding="utf-8")
        carg = tmp / "javac-probe.args"
        carg.write_text('-encoding\nUTF-8\n-cp "%s"\n-d "%s"\n"%s"\n'
                        % (cp, _fwd(tmp), _fwd(src)), encoding="utf-8")
        proc = subprocess.run(["javac", "@%s" % carg], capture_output=True,
                              text=True, timeout=180)
        if proc.returncode != 0:
            return [{"group": "jvm", "path": "degraded", "status": "error",
                     "detail": "probe javac failed: %s" % (proc.stderr or "")[:400],
                     "total_ms": None, "first_token_ms": None,
                     "target": "recorded", "verdict": "recorded"}]
        rarg = tmp / "run.args"
        rarg.write_text('-cp "%s;%s"\nG2FastLatencyProbe\n%d\n%s\n%s\n'
                        % (_fwd(tmp), cp, runs, ollama_url, ollama_model),
                        encoding="utf-8")
        proc = subprocess.run(["java", "@%s" % rarg], capture_output=True,
                              text=True, timeout=timeout)
        samples = []
        for line in (proc.stdout or "").splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            route = rec.get("route", "")
            path = ROUTE_TO_PATH.get(route, "degraded")
            total = float(rec.get("elapsedMs") if rec.get("elapsedMs") is not None else rec.get("wallMs") or 0)
            ft = rec.get("firstTokenMs")
            ft = float(ft) if ft is not None and ft >= 0 else None
            ev = evaluate_targets(path, total)
            samples.append({"group": rec.get("scenario", "jvm"), "path": path,
                            "status": "ok" if rec.get("ok") or route else "error",
                            "route": route, "model": rec.get("model"),
                            "fallback_reason": rec.get("reason"),
                            "first_token_ms": ft, "total_ms": total,
                            "wall_ms": rec.get("wallMs"),
                            "target": ev["target"], "verdict": ev["verdict"],
                            "input_label": "jvm:%s#%s" % (rec.get("scenario"), rec.get("run"))})
        if not samples:
            samples.append({"group": "jvm", "path": "degraded", "status": "error",
                            "detail": "probe produced no samples; exit=%s err=%s"
                                      % (proc.returncode, (proc.stderr or "")[:300]),
                            "total_ms": None, "first_token_ms": None,
                            "target": "recorded", "verdict": "recorded"})
        return samples
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _tcp_up(host, port, timeout=1.5):
    import socket
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def detect_environment(root=ROOT):
    root = Path(root)
    return {
        "port18180": "up" if _tcp_up("127.0.0.1", 18180) else "down",
        "ollama11434": "up" if _tcp_up("127.0.0.1", 11434) else "down",
        "g2FastAgentSourcePresent": (root / G2_FAST_AGENT_SRC).exists(),
        "g2FastAgentRegistrationPresent": (root / G2_FAST_REG_SRC).exists(),
        "g2FastClassesPresent": _fast_classes_dir(root) is not None,
        "releaseCpDirCount": len(_release_cp_dirs(root)),
        "javaSourceCount": len(list((root / "main" / "java").rglob("*.java"))) if (root / "main" / "java").exists() else 0,
    }


def build_summary(samples, env, mode, generated_at, harness_args=None):
    notes = []
    if not env.get("g2FastAgentSourcePresent") and not env.get("g2FastAgentRegistrationPresent"):
        notes.append("G2FastAgent/G2FastAgentRegistration source absent in this sparse checkout; mock samples are stub measurements, re-run after wiring lands.")
    elif env.get("g2FastClassesPresent"):
        notes.append("Real g2.fast classes found (build/g2fast/main); jvm_* groups are REAL class measurements via the test-seam constructor.")
    if env.get("port18180") == "up":
        notes.append("127.0.0.1:18180 was reachable; live_* groups are real server measurements (informational, not the fast path).")
    else:
        notes.append("127.0.0.1:18180 unreachable; live groups show transport errors.")
    groups = aggregate(samples)
    evaluated = [s for s in samples if s.get("verdict") in ("within", "below", "above")]
    misses = [s for s in evaluated if s.get("verdict") != "within"]
    overall = "no_evaluated_samples"
    if evaluated:
        overall = "target_misses:%d" % len(misses) if misses else "ok"
    return {
        "schemaVersion": SCHEMA_VERSION,
        "harness": {"script": "scripts/g2_fast_agent_latency_harness.py",
                    "version": HARNESS_VERSION, "mode": mode,
                    "args": harness_args or {}},
        "generatedAt": generated_at,
        "environment": env,
        "targets": {"fast_max_ms": FAST_MAX_MS,
                    "normal_min_ms": NORMAL_MIN_MS,
                    "normal_max_ms": NORMAL_MAX_MS,
                    "fallback": "recorded (large-LLM budget, no fixed bound)"},
        "overall": overall,
        "groups": groups,
        "samples": samples,
        "notes": notes,
    }


def write_summary(payload, out_path):
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    return out_path


def _kst_now():
    return time.strftime("%Y-%m-%dT%H:%M:%S+09:00", time.gmtime(time.time() + 9 * 3600))


def main(argv=None):
    ap = argparse.ArgumentParser(description="G2 fast-agent latency harness (Devin3)")
    ap.add_argument("--mode", choices=["all", "mock", "live", "jvm"], default="all")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--base-url", default="http://127.0.0.1:18180")
    ap.add_argument("--timeout", type=float, default=20.0)
    ap.add_argument("--mock-scale", type=float, default=1.0,
                    help="multiply all mock delays (0 = instant)")
    ap.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    ap.add_argument("--ollama-model", default="qwen2.5:0.5b")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--stdout-json", action="store_true")
    args = ap.parse_args(argv)

    env = detect_environment()
    samples = []
    if args.mode in ("all", "mock"):
        samples += run_mock_suite(
            runs=args.runs, profile=MockProfile.realistic(scale=args.mock_scale))
    if args.mode in ("all", "live"):
        samples += run_live_suite(base_url=args.base_url, runs=args.runs,
                                  timeout=args.timeout)
    if args.mode in ("all", "jvm"):
        samples += run_jvm_suite(runs=args.runs, ollama_url=args.ollama_url,
                                 ollama_model=args.ollama_model)

    payload = build_summary(
        samples=samples, env=env, mode=args.mode, generated_at=_kst_now(),
        harness_args={"runs": args.runs, "base_url": args.base_url,
                      "timeout": args.timeout, "mock_scale": args.mock_scale,
                      "ollama_url": args.ollama_url, "ollama_model": args.ollama_model})
    out = write_summary(payload, args.out)
    if args.stdout_json:
        json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    else:
        print("summary: %s" % out)
        for name, g in payload["groups"].items():
            print("  %-28s n=%d total p50=%s ms verdicts=%s"
                  % (name, g["count"], g["total_ms"].get("p50"), g["verdicts"]))
        print("overall: %s" % payload["overall"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
