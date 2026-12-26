"""test_orchestra_paste.py — 4 templates, forbidden list, cost order, 말로 line,
and proof there is no auto-send code path.

Run: python -B scripts/test_orchestra_paste.py   (exit 0 = all pass)
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from orchestra_paste import render
from orchestra_route import method_request_sha256
from orchestra_signal import signal_id
from test_agent_method_policy import schema_example

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
PASTE = ROOT / "scripts" / "orchestra_paste.py"

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL {name} {detail}")


def check_measurement_handoff(root, sig, agent):
    packet = schema_example()
    packet["evidence"]["kind"] = "synthetic"
    packet["progress"]["informationValue"] = 0.9
    packet["constraints"]["maxMinutes"] = 6
    if agent == "devin":
        packet["candidates"][0]["lane"] = "devin"
        packet["candidates"][1]["lane"] = "codex"
    scoped = dict(sig, kind="verify-finding", files=[], taskId="task-1", scopeId="scope-1",
                  methodSourceHashes={}, methodPolicy=packet)
    for binding in (packet, packet["progress"], packet["evidence"]):
        binding["requestSha256"] = method_request_sha256(scoped)
    path = root / f"{agent}.json"
    out = root / agent
    path.write_text(json.dumps(scoped), encoding="utf-8")
    route = subprocess.run([sys.executable, "-B", str(PASTE.with_name("orchestra_route.py")),
                            "--signal", str(path), "--store", str(root), "--no-classifiers"],
                           cwd=ROOT, capture_output=True, encoding="utf-8", check=True)
    route_result = json.loads(route.stdout)
    check(f"{agent} MEASURE exposes a limited read-only handoff",
          route_result["requiredInputs"] == {"access": "read-only", "measurement": {
              "kind": "assess-within-scope-method", "maxMinutes": 3}})
    command = [sys.executable, "-B", str(PASTE), "--id", str(path), "--agent", agent,
               "--store", str(root), "--outdir", str(out)]
    proc = subprocess.run(command, cwd=ROOT, capture_output=True, encoding="utf-8", check=True)
    result = json.loads(proc.stdout)
    body = Path(result["pasteFile"]).read_text(encoding="utf-8")
    check(f"{agent} MEASURE brief keeps the budget and file scope read-only",
          "최대 3분" in body and "읽기 전용" in body and "scope-1" in body
          and "## 수정 허용" not in body and "## 허용" not in body
          and result["autoSent"] is False)
    before = Path(result["pasteFile"]).read_bytes()
    scoped["summary"] = "different request"
    path.write_text(json.dumps(scoped), encoding="utf-8")
    stale = subprocess.run(command, cwd=ROOT, capture_output=True, encoding="utf-8")
    check(f"{agent} changed request does not produce a fallback brief",
          stale.returncode == 2 and len(list(out.iterdir())) == 1
          and Path(result["pasteFile"]).read_bytes() == before)


def check_agy_paste_identity(tmp, sig):
    outdir = tmp / "agy-identity-out"
    first = tmp / "first.json"
    second = tmp / "second.json"
    broken = tmp / "broken.json"
    first.write_text(json.dumps(sig), encoding="utf-8")
    second.write_text(json.dumps(dict(sig, id="beefcafe0002", files=["main/java/b/B.java"])),
                      encoding="utf-8")
    broken.write_text(json.dumps(dict(sig, id="../bad")), encoding="utf-8")

    def paste(path):
        return subprocess.run(
            [sys.executable, "-B", str(PASTE), "--id", str(path), "--agent", "agy",
             "--outdir", str(outdir)], cwd=ROOT, capture_output=True, encoding="utf-8")

    one = json.loads(paste(first).stdout)
    first_artifact = Path(one["pasteFile"])
    original = first_artifact.read_bytes()
    two = json.loads(paste(second).stdout)
    second_artifact = Path(two["pasteFile"])
    check("agy same-day summary keeps separate signal artifacts", first_artifact != second_artifact)
    check("agy first receipt still points to the first parent",
          first_artifact.read_bytes() == original and b"--parent beefcafe0001" in original)
    check("agy second receipt points to the second parent",
          "--parent beefcafe0002" in second_artifact.read_text(encoding="utf-8"))
    repeat = json.loads(paste(first).stdout)
    check("agy same-signal rerender reuses local pathname",
          repeat["pasteFile"] == one["pasteFile"] and first_artifact.read_bytes() == original)
    invalid = paste(broken)
    check("agy rejects malformed signal ID before writing", invalid.returncode == 2
          and json.loads(invalid.stdout).get("reason") == "invalid-agy-signal-id"
          and len(list(outdir.iterdir())) == 2)
    check("agy identity rendering never sends", all(not item["autoSent"] for item in (one, two, repeat)))


def check_development_handoff(tmp, sig):
    store = tmp / "handoff-store"
    out = tmp / "handoff-out"
    card = tmp / "RESUME.md"
    source = tmp / "fixture.py"
    evidence = tmp / "test-receipt.json"
    source.write_text("assert 2 + 2 == 4\n", encoding="utf-8")
    evidence.write_text('{"status":"PASS","exitCode":0}\n', encoding="utf-8")
    before = (source.read_bytes(), evidence.read_bytes())
    card_text = (
        "Project demo-1; branch fixture; HEAD " + "a" * 40 + "\n"
        "Scope fixture.py; cause: root cause reproduced; dependency: focused test\n"
        "Evidence test-receipt.json PASS; next: python -B fixture.py; acceptance exit 0"
    )
    card.write_text(card_text, encoding="utf-8")

    def create(sender, receiver, parent=None, task="fixture-task-01"):
        args = ["new", "--continuation", "--store", str(store), "--from", sender, "--to", receiver,
                "--from-task", task, "--kind", "verify-finding",
                "--summary", "Development resume", "--files", "fixture.py", "--text-file", str(card)]
        if parent:
            args.extend(["--parent", parent])
        result = subprocess.run([sys.executable, "-B", str(PASTE.with_name("orchestra_signal.py")), *args],
                                cwd=ROOT, capture_output=True, encoding="utf-8", check=True)
        return json.loads(result.stdout)["id"]

    def paste(ref, agent):
        return subprocess.run([sys.executable, "-B", str(PASTE), "--id", str(ref), "--agent", agent,
                               "--store", str(store), "--outdir", str(out), "--continuation"],
                              cwd=ROOT, capture_output=True, encoding="utf-8")

    first = create("codex", "agy")
    check("identical development intake keeps the original ID", create("codex", "agy") == first)
    second = create("agy", "codex", first)
    other = create("agy", "codex", task="fixture-task-02")
    check("same summary and scope for another task create a distinct signal",
          create("agy", "codex") != other)
    card.write_text(card_text + "\nNew verification receipt", encoding="utf-8")
    revised = create("agy", "codex", first)
    check("changed resume evidence creates a fresh signal", revised != second)
    card.write_text(card_text, encoding="utf-8")
    ids = [(first, "agy", "fixture-task-01"), (second, "codex", "fixture-task-01"),
           (other, "codex", "fixture-task-02"), (revised, "codex", "fixture-task-01")]
    artifacts = []
    for sid, receiver, task in ids:
        proc = paste(sid, receiver)
        receipt = json.loads(proc.stdout)
        artifact = Path(receipt["pasteFile"]) if proc.returncode == 0 else None
        body = artifact.read_text(encoding="utf-8") if artifact else ""
        artifacts.append(artifact)
        wants = (task, card_text, f"--parent {sid}", "verify-finding",
                 "demo1-swe21-sol-orchestrator", "lease")
        check(f"{receiver} development brief preserves task and evidence {sid}",
              all(item in body for item in wants) and "agy_web_fuse.py" not in body
              and receipt.get("autoSent") is False)
        check(f"{receiver} development brief carries the exact store {sid}",
              receipt.get("signalStore") == store.as_posix()
              and f"- signalStore: {json.dumps(store.as_posix(), ensure_ascii=False)}" in body)
        info = receipt.get("continuationState", {})
        check("continuation binds task and current signal " + sid,
              info.get("signalId") == sid and info.get("taskId") == task
              and "--check-current" in body and "Skydive" in body)
        if sid == first:
            check("superseded source keeps the receipt but offers no launch",
                  info.get("status") == "superseded" and second in info.get("successorIds", [])
                  and not receipt.get("mallowLine"))
        if sid == other:
            check("independent current task retains the manual action",
                  info.get("current") is True and bool(receipt.get("mallowLine")))
        if sid == second:
            check("competing evidence must not offer a second launch",
                  info.get("status") == "ambiguous" and revised in info.get("siblingIds", [])
                  and not receipt.get("mallowLine"))
            check("return keeps previous signal lineage", f"parentId: {first}" in body
                  and "New verification receipt" not in body)
        if sid == revised:
            check("revised brief carries its new evidence", "New verification receipt" in body)
    check("development brief uses a signal-specific artifact per direction", len(set(artifacts)) == len(ids))
    registered = store / "inbox" / "agy" / f"{first}.json"
    check("registered signal file can still render its continuation",
          paste(registered, "agy").returncode == 0)
    detached_signal = json.loads(registered.read_text(encoding="utf-8"))
    detached_signal["summary"] = "Detached development snapshot"
    detached_signal["id"] = signal_id(detached_signal)
    detached_path = tmp / "detached-snapshot.json"
    detached_path.write_text(json.dumps(detached_signal), encoding="utf-8")
    check("unregistered signal file cannot advertise a continuation store",
          paste(detached_path, "agy").returncode == 2)
    next_test = subprocess.run([sys.executable, "-B", str(source)], capture_output=True)
    check("local receiver check preserves source and previous receipt",
          next_test.returncode == 0 and before == (source.read_bytes(), evidence.read_bytes()))

    card.write_text(card_text + "\nLate verification receipt", encoding="utf-8")
    detached = create("agy", "codex")
    card.write_text(card_text, encoding="utf-8")
    linked = subprocess.run([sys.executable, "-B", str(PASTE.with_name("orchestra_signal.py")), "link",
                             "--store", str(store), "--parent", first, "--child", detached],
                            cwd=ROOT, capture_output=True, encoding="utf-8")
    rendered = paste(detached, "codex")
    check("link preserves the marked child ID and accepts its registered parent",
          linked.returncode == 0 and rendered.returncode == 0
          and json.loads(rendered.stdout)["signalId"] == detached)

    candidate = dict(sig, **{"from": "agy"}, fromTask="fixture-task-01", notes=card_text, continuation=True)
    candidate["id"] = signal_id(candidate)
    invalid = tmp / "invalid-continuation.json"
    for label, fields in (
        ("altered identity", {"summary": "different request"}),
        ("missing resume notes", {"notes": None}),
        ("method-policy bypass", {"methodPolicy": {}}),
        ("secret outside notes", {"openItems": ["Bearer " + "Z" * 20]}),
        ("dropped status", {"status": "dropped"}),
    ):
        invalid.write_text(json.dumps(dict(candidate, **fields)), encoding="utf-8")
        check(f"development handoff rejects {label}", paste(invalid, "codex").returncode == 2)
    check("development handoff rejects same-client direction", paste(first, "codex").returncode == 2)
    def old_record(parent, task):
        row = dict(candidate, parentId=parent, fromTask=task)
        row["id"] = signal_id(row)
        (store / "inbox" / "codex" / f"{row['id']}.json").write_text(
            json.dumps(row), encoding="utf-8")
        return row["id"]

    orphan = old_record("acef0000ab12", "fixture-task-01")
    wrong_parent = old_record(first, "fixture-task-02")
    check("development handoff rejects missing or cross-task parents",
          paste(orphan, "codex").returncode == 2 and paste(wrong_parent, "codex").returncode == 2)
    wrong_lookup = store / "inbox" / "codex" / "ab12acef0000.json"
    wrong_lookup.write_text(json.dumps(candidate), encoding="utf-8")
    check("development handoff rejects a signal saved under the wrong ID",
          paste(wrong_lookup.stem, "codex").returncode == 2)
    check("failed development handoffs write no artifacts", len(list(out.iterdir())) == len(ids) + 1)


def check_native_controller(tmp):
    store, out = tmp / "native-store", tmp / "native-out"

    def run(script, *args):
        return subprocess.run([sys.executable, "-B", str(PASTE.with_name(script)), *args,
                               "--store", str(store)], cwd=ROOT, capture_output=True, encoding="utf-8",
                              errors="replace")

    def register(model, task="paired-native-1", parent=None, scope="scripts/fixtures/orchestra/route-rules.json"):
        return run("orchestra_signal.py", "new", "--continuation", "--from", "codex", "--to", "agy",
                   "--from-task", task, "--kind", "codex-brief", "--summary", "Native work",
                   "--notes", "Verify the local change", "--files", scope,
                   "--native-role", "direct", "--native-mode", "standalone", "--native-model", model,
                   *(["--parent", parent] if parent else []))

    first = register("gemini-4-argon")
    check("register native controller request", first.returncode == 0)
    if first.returncode:
        return
    sid = json.loads(first.stdout)["id"]
    check("native profile duplicates reuse same signal", json.loads(register("gemini-4-argon").stdout)["id"] == sid)
    render_args = ("--id", sid, "--agent", "agy", "--outdir", str(out))
    rendered = run("orchestra_paste.py", *render_args, "--continuation")
    receipt = json.loads(rendered.stdout)
    body = Path(receipt["pasteFile"]).read_text(encoding="utf-8") if rendered.returncode == 0 else ""
    check("native brief is direct and records intent only", rendered.returncode == 0
          and receipt["nativeProfile"]["requestedModel"] == "gemini-4-argon"
          and receipt["observedModel"] is None and receipt["autoSent"] is False
          and "독립 검증" in body and "agy_web_fuse.py" not in body)
    check("native profile cannot render a normal brief", run("orchestra_paste.py", *render_args).returncode == 2)
    routed = run("orchestra_route.py", "--id", sid, "--apply")
    check("native profile cannot dispatch automatically", routed.returncode == 0
          and json.loads(routed.stdout)["dispatchAllowed"] is False
          and json.loads(routed.stdout)["applied"] is False)
    second = register("gemini-4-neon")
    check("native model change creates a different identity", second.returncode == 0
          and json.loads(second.stdout)["id"] != sid)
    check("parallel native ownership for the same task holds", run("orchestra_paste.py", *render_args,
                                                                   "--continuation").returncode == 2)
    task = "native-cross-parent"
    parents = [json.loads(run("orchestra_signal.py", "new", "--from", "agy", "--to", "codex",
                              "--from-task", task, "--summary", f"Incoming branch {index}").stdout)["id"]
               for index in range(2)]
    branch_path = "scripts/fixtures/orchestra/today-replay/route-results.json"
    branches = [json.loads(register("gemini-4-argon", task, parent, branch_path).stdout)["id"] for parent in parents]
    blocked = [run("orchestra_paste.py", "--id", sid, "--agent", "agy", "--continuation", option, *value)
               for sid in branches for option, value in (("--outdir", [str(out)]), ("--check-current", []))]
    check("direct scopes overlapping on distinct parent branches hold in both paths",
          all(row.returncode == 2 and json.loads(row.stdout)["reason"] == "native-continuation-scope-busy"
              for row in blocked))
    stored = store / "inbox" / "agy" / f"{branches[0]}.json"
    malformed = json.loads(stored.read_text(encoding="utf-8"))
    malformed["status"] = {}
    stored.write_text(json.dumps(malformed), encoding="utf-8")
    invalid = run("orchestra_paste.py", "--id", branches[0], "--agent", "agy", "--continuation", "--outdir", str(out))
    check("native malformed signal returns a structured error", invalid.returncode == 2
          and "status-unknown" in json.loads(invalid.stdout)["reason"])


def main():
    tmp = Path(tempfile.mkdtemp(prefix="orch-paste-test-"))
    try:
        store = tmp / "store"
        inbox = store / "inbox" / "codex"
        inbox.mkdir(parents=True)
        sig = {
            "schemaVersion": "awx.orchestra-signal.v1",
            "fromTask": None, "toTask": None, "fromChat": None,
            "lastCheckpoint": None, "ownedChanges": [], "smokeUsed": 0,
            "restartUsed": 0, "openItems": [], "askOnceAnswers": [],
            "findings": [], "atUtc": "2026-10-03T00:00:00+00:00",
            "id": "beefcafe0001", "parentId": None, "from": "grokbot",
            "kind": "codex-brief", "lane": "CODEX_DIRECT", "priority": "P1",
            "evidenceTier": "확인됨", "summary": "test paste signal",
            "notes": "memo body", "files": ["main/java/a/A.java"],
            "budget": {"liveCalls": 0, "restarts": 0},
            "budgetUsed": {"liveCalls": 0, "restarts": 0},
            "status": "routed", "pasteFile": None,
            "atKst": "2026-10-03 09:00 KST", "children": [], "roundtrips": 0,
        }
        (inbox / "beefcafe0001.json").write_text(json.dumps(sig), encoding="utf-8")

        for agent in ("codex", "devin", "gptpro", "agy"):
            outdir = tmp / "out" / agent
            proc = subprocess.run(
                [sys.executable, "-B", str(PASTE), "--store", str(store),
                 "--id", "beefcafe0001", "--agent", agent,
                 "--outdir", str(outdir)],
                cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                errors="replace")
            check(f"{agent} exit0", proc.returncode == 0, proc.stderr[:200])
            res = json.loads(proc.stdout)
            check(f"{agent} file", Path(res["pasteFile"]).is_file())
            check(f"{agent} autoSent false", res["autoSent"] is False)
            check(f"{agent} mallow", res["mallowLine"].startswith("말로: 「"))
            body = Path(res["pasteFile"]).read_text(encoding="utf-8")
            check(f"{agent} forbidden list", "공통 금지" in body and
                  "chat.js" in body and "push" in body)
            check(f"{agent} cost order", "Codex 크레딧" in body and
                  "Ollama" in body)
            check(f"{agent} api-count line", "외부 API:" in body)

        # template specifics
        codex_body = next((tmp / "out" / "codex").glob("PASTE_CODEX_*")).read_text(encoding="utf-8")
        check("codex anti-stop", codex_body.count("[ANTI-STOP]") == 2)
        check("codex acceptance", "Acceptance" in codex_body)
        gpt_body = next((tmp / "out" / "gptpro").glob("PASTE_GPTPRO_*")).read_text(encoding="utf-8")
        check("gptpro 4 fields", all(t in gpt_body for t in
                                     ("요청", "모드", "꼭 지킬 것", "받을 사람")))
        check("gptpro user-only pack", "사용자가 실행" in gpt_body)
        check("gptpro synergy feed pointer", "DOT_AND_GPTPRO_SYNERGY_FEED.ko.md" in gpt_body and "자동반영 안 됨" in gpt_body)
        agy_body = next((tmp / "out" / "agy").glob("PASTE_AGY_*")).read_text(encoding="utf-8")
        check("agy fuse cmd", "agy_web_fuse.py" in agy_body)
        check("agy return format", "web-evidence" in agy_body)
        check_agy_paste_identity(tmp, sig)
        check_development_handoff(tmp, sig)
        cont_files = list((tmp / "handoff-out").glob("PASTE_CODEX_*CONTINUATION*"))
        check("continuation external memory pointer", bool(cont_files) and "CODEX_DESKTOP_MEMORY_HANDOFF.ko.md" in cont_files[0].read_text(encoding="utf-8") and "conditional-recall" in cont_files[0].read_text(encoding="utf-8"))
        check_native_controller(tmp)
        devin_body = next((tmp / "out" / "devin").glob("PASTE_DEVIN_*")).read_text(encoding="utf-8")
        check("devin no-product rule", "제품 소스" in devin_body)
        research = render("devin", dict(sig, lane="DEVIN", kind="research-question"))
        idea = render("devin", dict(sig, lane="DEVIN", kind="idea"))
        check("devin research stays read-only", "읽기 전용" in research and "## 허용" not in research)
        check("devin research returns evidence", "web-evidence" in research and "공개 1차 자료" in research)
        check("devin idea stays read-only", "읽기 전용" in idea and "## 허용" not in idea)
        for agent in ("codex", "devin"):
            check_measurement_handoff(tmp / "out", sig, agent)

        done_sig = dict(sig, id="deadbeef1234", status="done")
        (tmp / "store" / "20261209-120000-done-deadbeef1234.json").write_text(
            json.dumps(done_sig), encoding="utf-8",
        )
        blocked_done = subprocess.run(
            [sys.executable, str(PASTE), "--root", str(ROOT), "--store", str(tmp / "store"),
             "--out", str(tmp / "out"), "--id", "deadbeef1234", "--agent", "codex"],
            capture_output=True, text=True, check=False,
        )
        check("terminal signal rejected for execution paste", blocked_done.returncode != 0)

        # no auto-send code path in the tool itself
        src = PASTE.read_text(encoding="utf-8")
        check("no network/send calls",
              not any(t in src for t in ("requests.", "urllib.request", "smtplib",
                                         "websocket", "socket.", "http.post")))

        print(f"\n{len(FAILS)} failures")
        return 1 if FAILS else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
