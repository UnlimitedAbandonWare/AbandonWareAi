"""test_orchestra_route.py — lane boundary, roundtrip cap, error-code guard.

Run: python -B scripts/test_orchestra_route.py   (exit 0 = all pass)
--no-classifiers keeps it offline; boundary inputs are crafted fixtures.
"""
import json
from datetime import datetime, timezone
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import orchestra_route as routing

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
SIG = ROOT / "scripts" / "orchestra_signal.py"
ROUTE = ROOT / "scripts" / "orchestra_route.py"
RULES = ROOT / "scripts" / "fixtures" / "orchestra" / "route-rules.json"

STORE = None
FAILS = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL {name} {detail}")


def sig_new(**kw):
    args = [sys.executable, "-B", str(SIG), "--store", str(STORE), "new"]
    for k, v in kw.items():
        if v is None:
            continue
        key = "--" + k.replace("_", "-")
        if isinstance(v, list):
            args += [key] + v
        else:
            args += [key, str(v)]
    proc = subprocess.run(args, cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)["signal"]


def route(sid, extra=None):
    args = [sys.executable, "-B", str(ROUTE), "--store", str(STORE),
            "--rules", str(RULES), "--signal", sid, "--no-classifiers"]
    args += extra or []
    proc = subprocess.run(args, cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


def link(parent, child):
    proc = subprocess.run(
        [sys.executable, "-B", str(SIG), "--store", str(STORE), "link",
         "--parent", parent, "--child", child],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert proc.returncode == 0, proc.stdout + proc.stderr


def main():
    global STORE
    STORE = Path(tempfile.mkdtemp(prefix="orch-route-test-"))
    try:
        # A malformed adaptive packet must not silently dispatch the legacy lane.
        adaptive_path = STORE / "inbox" / "codex" / "adaptive.json"
        adaptive_path.parent.mkdir(parents=True, exist_ok=True)
        adaptive = {"schemaVersion": "awx.orchestra-signal.v1", "id": "adaptive",
                    "from": "codex", "kind": "devin-signal", "summary": "bounded method selection",
                    "files": ["scripts/orchestra_route.py"], "status": "new",
                    "methodPolicy": {"schemaVersion": -1}}
        adaptive_path.write_text(json.dumps(adaptive), encoding="utf-8")
        before = adaptive_path.read_bytes()
        r = route(str(adaptive_path), ["--apply"])
        check("invalid adaptive packet holds", r["lane"] == "ASK_USER", r["lane"])
        check("held adaptive packet not applied", r["applied"] is False)
        check("held adaptive signal unchanged", adaptive_path.read_bytes() == before)

        # Current task and source preimages are checked before accepting a policy result.
        source = STORE / "scripts" / "fixture.py"
        source.parent.mkdir(exist_ok=True)
        source.write_text("value = 1\n", encoding="utf-8")
        scoped = {"id": "scoped", "taskId": "task-a", "scopeId": "scope-a",
                  "summary": "same goal", "files": ["scripts/fixture.py"],
                  "methodSourceHashes": {"scripts/fixture.py": hashlib.sha256(source.read_bytes()).hexdigest()},
                  "methodPolicy": {"taskId": "task-a", "scopeId": "scope-a"}}
        answer = {"action": "KEEP", "lane": "devin", "reasonCodes": ["fixture"],
                  "evidenceKind": "synthetic"}
        with patch.dict(sys.modules, {"agent_method_policy": SimpleNamespace(evaluate=lambda *a, **kw: answer)}):
            d = routing.method_policy_route(STORE, "signals", scoped)
            check("bound policy reaches ordinary lane", d["lane"] == "DEVIN" and d["routable"])
            bound_hash = routing.method_request_sha256(scoped)
            scoped["summary"] = "different goal"
            check("changed goal changes evidence binding", routing.method_request_sha256(scoped) != bound_hash)
            scoped["methodPolicy"]["taskId"] = "other-task"
            check("foreign task cannot route", not routing.method_policy_route(STORE, "signals", scoped)["routable"])
            scoped["methodPolicy"]["taskId"] = "task-a"
            answer["action"] = "STOP"
            check("completed task cannot dispatch", not routing.method_policy_route(STORE, "signals", scoped)["routable"])
            answer["action"] = "KEEP"
            source.write_text("value = 2\n", encoding="utf-8")
            check("changed source cannot route", not routing.method_policy_route(STORE, "signals", scoped)["routable"])
            scoped["methodSourceHashes"]["scripts/fixture.py"] = hashlib.sha256(source.read_bytes()).hexdigest()
            peer = STORE / "signals" / "inbox" / "devin" / "peer.json"
            peer.parent.mkdir(parents=True)
            peer.write_text(json.dumps({"id": "peer", "status": "in-progress", "files": scoped["files"]}), encoding="utf-8")
            d = routing.method_policy_route(STORE, "signals", scoped)
            check("concurrent peer prevents route", not d["routable"] and d["methodPolicy"]["reasonCodes"] == ["live_target_overlap"])

        # Exercise the real policy through the existing signal-route entry point.
        from test_agent_method_policy import schema_example
        packet = schema_example()
        packet["evidence"]["kind"] = "synthetic"
        integrated = {"id": "integrated", "taskId": "task-1", "scopeId": "scope-1",
                      "summary": "bounded method comparison", "files": [],
                      "methodSourceHashes": {}, "methodPolicy": packet}
        current_sha = routing.method_request_sha256(integrated)
        for binding in (packet, packet["progress"], packet["evidence"]):
            binding["requestSha256"] = current_sha
        d = routing.method_policy_route(STORE, "signals", integrated)
        check("real policy keeps synthetic suggestion advisory", d["methodPolicy"]["action"] == "KEEP" and d["lane"] == "CODEX_DIRECT")
        packet["progress"]["acceptance"][0].update(status="PASS", evidenceRefs=["fixture-check"])
        d = routing.method_policy_route(STORE, "signals", integrated)
        check("real policy stops at 3 of 180 minutes", d["methodPolicy"]["action"] == "STOP" and not d["routable"])
        integrated["summary"] = "foreign replacement request"
        d = routing.method_policy_route(STORE, "signals", integrated)
        check("real policy rejects changed request", d["methodPolicy"]["action"] == "HOLD")

        # DEVIN: tooling scope only
        s = sig_new(**{"from": "grokbot", "kind": "devin-signal",
                       "summary": "make a board tool",
                       "files": ["scripts/orchestra_board.py"]})
        r = route(s["id"])
        check("tooling->DEVIN", r["lane"] == "DEVIN", r["lane"])
        check("ordinary DEVIN keeps tooling scope", r["requiredInputs"] == {
            "allowed": "new tooling/docs only", "forbidden": "product source"})

        # CODEX_DIRECT: one product file, no high-bar markers
        s = sig_new(**{"from": "grokbot", "kind": "codex-brief",
                       "summary": "fix typo in receiver label",
                       "files": ["main/java/com/example/lms/web/X.java"]})
        r = route(s["id"])
        check("narrow product->CODEX_DIRECT", r["lane"] == "CODEX_DIRECT", r["lane"])
        check("tower=dot on CODEX_DIRECT", r["tower"] == "dot", r.get("tower"))

        # GPTPRO_THEN_CODEX: 3 product files (broad-surface) + external-info marker
        s = sig_new(**{"from": "gptpro", "kind": "gptpro-brief",
                       "summary": "settings defaults 정리 — 최신 문서 기준 버전 확인 포함",
                       "files": ["main/java/a/A.java", "main/java/b/B.java",
                                 "main/resources/application.properties"]})
        r = route(s["id"])
        check("highbar->GPTPRO_THEN_CODEX", r["lane"] == "GPTPRO_THEN_CODEX", r["lane"])
        check("highbar hits>=2", len(r["highBar"]) >= 2, r["highBar"])
        check("gptpro-brief nextAgent=codex", r["nextAgent"] == "codex", r["nextAgent"])

        # Fresh research goes to Devin and returns source-safe web evidence.
        s = sig_new(**{"from": "grokbot", "kind": "research-question",
                       "summary": "which embedding model is cheapest now"})
        r = route(s["id"], ["--apply"])
        check("research->DEVIN", r["lane"] == "DEVIN" and r["nextAgent"] == "devin")
        check("research DEVIN is read-only and returns web evidence",
              r["requiredInputs"] == {"access": "read-only",
                                      "allowed": "public sources and source-safe evidence only",
                                      "returnAs": "web-evidence signal via orchestra_signal.py new"})
        stored, _ = routing.load_signal(ROOT, str(STORE), s["id"])
        check("research apply stores DEVIN", r["applied"] and stored["lane"] == "DEVIN")

        # Exercise both idea branches with and without Grok.
        rules = routing.load_json(RULES)
        for label, fields in (
            ("vague", {"summary": "아이디어: 해볼까"}),
            ("default", {"summary": "Compare available approaches for the proposed feature "
                                    "with a synthetic prototype",
                         "files": ["notes/example.txt"]}),
        ):
            s = sig_new(**{"from": "user", "kind": "idea", **fields})
            # The availability branch must remain testable after the scheduled cutoff.
            r = routing.decide(ROOT, STORE, s, rules, now=datetime(2026, 12, 12, tzinfo=timezone.utc))
            r["nextAgent"] = routing.next_agent(r["lane"], s, rules)
            check(f"{label} idea->GROKBOT_AMPLIFY",
                  r["lane"] == "GROKBOT_AMPLIFY" and r["nextAgent"] == "grokbot")
            live = route(s["id"])
            disabled, _ = routing._grok_cli_auto_disabled(ROOT)
            if disabled:
                check(f"{label} disabled->read-only DEVIN",
                      live["lane"] == "DEVIN" and live["nextAgent"] == "devin"
                      and live["requiredInputs"] == {"access": "read-only"})
            else:
                check(f"{label} enabled->GROKBOT_AMPLIFY",
                      live["lane"] == "GROKBOT_AMPLIFY" and live["nextAgent"] == "grokbot")
            r = route(s["id"], ["--grokbot-absent"])
            check(f"{label} absent->read-only DEVIN",
                  r["lane"] == "DEVIN" and r["nextAgent"] == "devin"
                  and r["requiredInputs"] == {"access": "read-only"})

        for lane, kind in (("AGY_RESEARCH", "research-question"),
                           ("AGY_AS_GROKBOT", "idea")):
            s = sig_new(**{"from": "user", "kind": kind, "summary": "legacy fixture",
                           "lane": lane})
            stored, _ = routing.load_signal(ROOT, str(STORE), s["id"])
            check(f"stored {lane} remains readable", stored["lane"] == lane)

        # Roundtrip >2 -> ASK_USER (user->grokbot->devin->codex = 3 hops)
        a = sig_new(**{"from": "user", "kind": "idea", "summary": "rt stem seed",
                       "files": ["scripts/rt.py"]})
        b = sig_new(**{"from": "grokbot", "kind": "amplified",
                       "summary": "rt hop1", "files": ["scripts/rt.py"]})
        link(a["id"], b["id"])
        c = sig_new(**{"from": "devin", "kind": "devin-signal",
                       "summary": "rt hop2", "files": ["scripts/rt.py"]})
        link(b["id"], c["id"])
        d = sig_new(**{"from": "codex", "kind": "patch-report",
                       "summary": "rt hop3 report", "files": ["scripts/rt.py"]})
        link(c["id"], d["id"])
        r = route(d["id"])
        check("roundtrip>2->ASK_USER", r["lane"] == "ASK_USER", r["lane"])
        check("roundtrips counted", r["roundtrips"] == 3, r["roundtrips"])

        # 401/403/429 -> question signal, no retry
        for code, lane in (("401", "ASK_USER"), ("403", "ASK_USER"), ("429", "DEVIN")):
            s = sig_new(**{"from": "codex", "kind": "patch-report",
                           "summary": f"provider call returned HTTP {code} on sync"})
            r = route(s["id"])
            check(f"{code}->{lane}", r["lane"] == lane, r["lane"])
            check(f"{code} derived question",
                  r["derivedSignal"] and r["derivedSignal"]["kind"] == "question")
            check(f"{code} no retry",
                  r["detectedError"]["retrySignalCreated"] is False)

        # irreversible -> ASK_USER
        s = sig_new(**{"from": "devin", "kind": "devin-signal",
                       "summary": "데이터셋 삭제 후 재색인"})
        check("irreversible->ASK_USER", route(s["id"])["lane"] == "ASK_USER")

        # overlap warning: live signal sharing files
        s1 = sig_new(**{"from": "devin", "kind": "devin-signal",
                        "summary": "overlap a", "files": ["scripts/shared.py"]})
        run_args = [sys.executable, "-B", str(SIG), "--store", str(STORE),
                    "move", "--id", s1["id"], "--to", "outbox/devin",
                    "--status", "in-progress"]
        subprocess.run(run_args, cwd=ROOT, capture_output=True)
        s2 = sig_new(**{"from": "codex", "kind": "codex-brief",
                        "summary": "overlap b", "files": ["scripts/shared.py"]})
        r = route(s2["id"])
        check("signal overlap warned",
              any(w["type"] == "signal-overlap" for w in r["overlapWarnings"]),
              r["overlapWarnings"])

        r = route(s2["id"], ["--apply"])
        check("active overlap blocks write route and apply",
              r["dispatchAllowed"] is False and r["applied"] is False
              and r["nextAgent"] is None and "live_target_overlap" in r["reasons"])
        research = sig_new(**{"from": "codex", "kind": "research-question",
                              "summary": "inspect the shared scope only",
                              "files": ["scripts/shared.py"]})
        r = route(research["id"])
        check("overlap still allows read-only research",
              r["dispatchAllowed"] is True and
              r["requiredInputs"].get("access") == "read-only")
        run_args[-1] = "done"
        subprocess.run(run_args, cwd=ROOT, capture_output=True, check=True)
        r = route(s2["id"], ["--apply"])
        check("completed predecessor allows apply",
              r["dispatchAllowed"] is True and r["applied"] is True)

        print(f"\n{len(FAILS)} failures")
        return 1 if FAILS else 0
    finally:
        shutil.rmtree(STORE, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
