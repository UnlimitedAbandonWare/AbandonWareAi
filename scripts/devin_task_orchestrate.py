"""Plan Devin/Grok/Codex source-edit phases from a pasted brief.

JSON only. Playbooks live next to the skill. Does not grant lease or APPLY.
capture/compare persist redacted Fold/wear Debug BAT status for later patches.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4

SCHEMA = "awx.devin-task-orchestrate.v1"
SNAP_SCHEMA = "awx.display-debug-snapshot.v1"
EXTRACT_ALLOW = {
    "cueDecision", "decisionReason", "ragNeeded", "searchNeeded", "ragDocuments",
    "retrievalMs", "hintGenerationMs", "hintGenerated", "selectedProvider",
    "selectedModel", "apiAttempts", "status", "totalLatencyMs", "fallbackReason",
    "hintPath", "evidenceStatus", "noCue", "cue", "ragCue", "other",
}
SAFE_VALUE = re.compile(r"^[A-Za-z0-9_.:/=+\-]{0,80}$")
SECRET_KEY = re.compile(r"token|secret|password|authorization|cookie|apikey|pcm|transcript", re.I)
CAPTURE_CMD = "python -B scripts/devin_task_orchestrate.py capture --role wear --invoke"
MODEL_CATALOG = "configs/api-routing.yaml"
MODEL_SPEC = "docs/API_ROUTING_SPEC.md#openai-complimentary-api"


def default_playbooks_path() -> Path:
    here = Path(__file__).resolve()
    if here.parent.name == "scripts":
        return here.parents[1] / ".agents/skills/demo1-devin-source-orchestrator/playbooks/playbooks.json"
    sibling = here.with_name("playbooks.json")
    if sibling.is_file():
        return sibling
    return here.parents[1] / ".agents/skills/demo1-devin-source-orchestrator/playbooks/playbooks.json"


def repo_root() -> Path:
    here = Path(__file__).resolve()
    if here.parent.name == "scripts":
        return here.parents[1]
    return here.parents[1] if (here.parent / "playbooks.json").is_file() else here.parents[4]


def load_playbooks(path: Path | None = None) -> dict:
    target = path or default_playbooks_path()
    if path is not None and not target.is_file():
        raise FileNotFoundError("playbooks-missing")
    if not target.is_file():
        alt = Path(__file__).resolve().with_name("playbooks.json")
        if alt.is_file():
            target = alt
        else:
            raise FileNotFoundError("playbooks-missing")
    data = json.loads(target.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("schemaVersion") != SCHEMA:
        raise ValueError("playbooks-schema")
    includes = data.get("phasesIncludes")
    if isinstance(includes, list):
        phases = dict(data.get("phases") or {})
        for rel in includes:
            inc = (target.parent / str(rel)).resolve()
            if inc.is_file():
                extra = json.loads(inc.read_text(encoding="utf-8-sig"))
                if isinstance(extra, dict):
                    phases.update(extra)
        data["phases"] = phases
    return data


def normalize(text: str) -> str:
    return " ".join((text or "").casefold().replace("〜", "~").split())


def matched_playbooks(book: dict, brief: str) -> list[dict]:
    hay = normalize(brief)
    hits = []
    for row in book.get("playbooks", []):
        if row.get("fallback"):
            continue
        if any(normalize(signal) and normalize(signal) in hay for signal in row.get("signals", [])):
            hits.append(row)
    hits.sort(key=lambda row: int(row.get("order", 100)))
    suppressed = {item for row in hits for item in row.get("suppress", [])}
    hits = [row for row in hits if row.get("id") not in suppressed]
    if hits:
        return hits
    if any(normalize(signal) in hay for signal in book.get("sourceEditSignals", [])):
        fallback = next((row for row in book["playbooks"] if row.get("fallback")), None)
        if fallback:
            return [fallback]
    return []


def phase_list(book: dict, playbooks: list[dict]) -> list[dict]:
    seen = set()
    ordered = []
    for name in book.get("alwaysFirst", []):
        if name not in seen:
            ordered.append(name)
            seen.add(name)
    capture_ids = set(book.get("alwaysCaptureFor", []))
    wants_capture = any(row.get("id") in capture_ids for row in playbooks)
    if wants_capture:
        before = book.get("captureBefore", "capture-before")
        if before not in seen:
            ordered.append(before)
            seen.add(before)
    for row in playbooks:
        for name in row.get("phases", []):
            if name not in seen:
                ordered.append(name)
                seen.add(name)
    if wants_capture:
        after = book.get("captureAfter", "capture-after")
        if after not in seen:
            ordered.append(after)
            seen.add(after)
    catalog = book.get("phases", {})
    phases = []
    for name in ordered:
        item = catalog.get(name)
        if not item:
            raise KeyError("unknown-phase:" + name)
        phases.append(dict(item))
    return phases


def execution_lane(path: Path) -> str:
    parts = tuple(part.casefold() for part in path.parts)
    if parts[:3] == ("main", "resources", "static"):
        return "spring-static"
    if parts[:1] == ("frontend",):
        return "next-dev"
    if parts[:2] == ("scripts", "rationale_hub") and path.suffix.casefold() == ".py":
        return "python-worker"
    if parts[:1] == ("scripts",):
        if path.suffix.casefold() == ".py":
            return "python-tooling"
        if path.suffix.casefold() in (".js", ".cjs", ".mjs"):
            return "node-tooling"
    if parts[:2] == ("main", "java") or (
            parts[:2] == ("main", "resources") and len(parts) == 3
            and path.suffix.casefold() in (".properties", ".yml", ".yaml")):
        return "spring"
    return "owner-review"


EXECUTION_LANES = {
    "spring": ("java", "coordinator-only", "scripts/chat_patch_verify_cycle.py",
               "Run the focused Gradle gates; compare candidate identity, health and browser evidence."),
    "spring-static": ("browser-js", "dev-static-sync-if-owned", "scripts/dev_reload_watch.ps1",
                      "Confirm an owned served overlay, asset hash and browser behavior."),
    "next-dev": ("node", "hmr-if-dev-server", "frontend/package.json",
                 "Verify the browser on the owned Next dev server; manifests may require a Next restart."),
    "python-worker": ("python", "owner-check-required", "scripts/rationale_hub/run_hub.ps1",
                      "Confirm the active worker owner and isolated restart support; verify worker health."),
    "python-tooling": ("python", "none", "scripts/",
                       "Use a focused or synthetic test; rerun the command without restarting Spring."),
    "node-tooling": ("node", "none", "scripts/",
                     "Run the focused Node fixture and verify the browser if the client contract changed."),
    "owner-review": ("undetermined", "owner-check-required", None,
                     "Trace the current caller and runtime owner before selecting a language or restart."),
}


def complimentary_model_plan(root: Path, task: str, data_class: str,
                             input_tokens: int | None, max_output_tokens: int | None) -> dict:
    # A catalog recommendation cannot attest to organization-wide free balance at dispatch time.
    result = {"spec": MODEL_SPEC, "catalog": MODEL_CATALOG, "candidate": None,
              "reason": "data_not_approved", "dispatchAllowed": False,
              "execution": "existing_approved_route"}
    if data_class not in ("approved-public", "approved-synthetic"):
        return result
    if any(type(n) is not int or n < 1 for n in (input_tokens, max_output_tokens)):
        return {**result, "reason": "token_estimate_missing_or_invalid"}

    try:
        import yaml
    except ImportError:
        return {**result, "reason": "catalog_unavailable"}
    try:
        catalog = yaml.safe_load((root / MODEL_CATALOG).read_text(encoding="utf-8-sig"))["complimentary_openai"]
        ordering = catalog["task_order"].get(task)
        if ordering is None:
            return {**result, "reason": "task_not_catalogued"}
        pct = catalog["internal_target_percent"]
        if type(pct) is not int or not 0 < pct <= 100 or not isinstance(ordering, list):
            raise ValueError("catalog_shape")
        checked_on = date.fromisoformat(str(catalog["checked_on"])).isoformat()
        combined_tokens = input_tokens + max_output_tokens
        for model in ordering:
            candidate = catalog["candidates"][model]
            if candidate["status"] != "documented":
                continue
            group = candidate["group"]
            daily = catalog["daily_group_tokens"][group]
            context, output = candidate["context"], candidate["max_output"]
            if any(type(n) is not int or n < 1 for n in (daily, context, output)):
                raise ValueError("catalog_limits")
            target = daily * pct // 100
            if max_output_tokens <= output and combined_tokens <= min(context, target):
                return {**result, "candidate": model, "group": group, "internalTargetTokens": target,
                        "catalogCheckedOn": checked_on, "reason": "scoped_credit_pilot_required"}
    except (AttributeError, KeyError, OSError, TypeError, ValueError, yaml.YAMLError):
        return {**result, "reason": "catalog_unavailable"}
    return {**result, "reason": "no_candidate_fits"}


def plan(brief: str, book: Path | None = None, *, root: Path | None = None,
         paths=(), model_task: str | None = None, data_class: str = "unknown",
         input_tokens: int | None = None, max_output_tokens: int | None = None) -> dict:
    try:
        import stack_fit_guard
    except ModuleNotFoundError as exc:
        if exc.name != "stack_fit_guard":
            raise
        from scripts import stack_fit_guard

    data = load_playbooks(book)
    hits = matched_playbooks(data, brief)
    phases = phase_list(data, hits)
    root = (root or repo_root()).resolve()
    stack_fit = stack_fit_guard.evaluate(root, text=brief)
    needs_stack_review = stack_fit["verdict"] in ("ADAPT", "DECLINE")
    if needs_stack_review:
        phases.insert(1, {
            "id": "stack-fit", "skill": "demo1-stack-fit-pushback",
            "tools": [], "write": [], "skip": [],
            "stop": "Resolve affected proposals with the existing owner or a scoped approval; continue independent work.",
        })
    scope_status = "declared" if paths else "undeclared"
    try:
        lane_ids = dict.fromkeys(execution_lane(
            stack_fit_guard.safe_path(root / path, root).relative_to(root)) for path in paths)
    except (OSError, ValueError, RuntimeError, stack_fit_guard.InputError):
        lane_ids = {}
        scope_status = "input-path-blocked"
    lanes = []
    for lane_id in lane_ids:
        language, reload, owner, verify = EXECUTION_LANES[lane_id]
        lanes.append({"id": lane_id, "language": language, "reload": reload,
                      "owner": owner, "verify": verify})
    result = {
        "schemaVersion": SCHEMA,
        "matchedPlaybooks": [row["id"] for row in hits],
        "phases": phases,
        "nextPhase": phases[0] if phases else None,
        "forbidden": list(data.get("forbidden", [])),
        "skipUnion": sorted({item for phase in phases for item in phase.get("skip", [])}),
        "reason": "matched" if hits else ("stack-fit" if needs_stack_review else "preflight-only"),
        "stackFit": stack_fit,
        "executionScopeStatus": scope_status,
        "executionLanes": lanes,
        "adoptionChecks": {
            "reuse": "Compare the existing owner and reusable modules before adding a runtime.",
            "comparison": "Use matched inputs to compare behavior, latency including any extra hop, and verification effort.",
            "rollback": "Keep the current path available and prefer it when the candidate fails or regresses.",
        },
    }
    if model_task is not None:
        result["complimentaryModelPlan"] = complimentary_model_plan(
            root, model_task, data_class, input_tokens, max_output_tokens)
    return result


def next_phase(plan_doc: dict, done: list[str]) -> dict:
    done_ids = set(done)
    remaining = [phase for phase in plan_doc.get("phases", []) if phase.get("id") not in done_ids]
    return {
        "schemaVersion": SCHEMA,
        "done": list(done),
        "remaining": [phase["id"] for phase in remaining],
        "nextPhase": remaining[0] if remaining else None,
        "complete": not remaining,
        **{key: plan_doc[key] for key in ("stackFit", "executionScopeStatus", "executionLanes", "adoptionChecks",
                                        "complimentaryModelPlan")
           if key in plan_doc},
    }


def self_test() -> dict:
    data = load_playbooks()
    cap = ["capture-before"]
    after = ["capture-after"]
    cases = [
        ("hint", "과거 대화 참고 범위를 Fold 설정에서 조절하고 늦은 응답이 되살아나지 않게 소스 수정해줘",
         ["hint-input-context"], ["preflight"] + cap + ["trace-hint-path", "select-hint-input",
                                  "stale-response-gate", "verify-hint-context"] + after),
        ("listen", "다른 창으로 가면 1~2분 뒤 백그라운드 수음이 끊깁니다. visibilitychange 를 확인하고 수정해줘",
         ["fold-background-listen"], ["preflight"] + cap + ["trace-listen", "patch-listen", "verify-listen"] + after),
        ("both", "힌트가 과거 주제에 끌려가고 지금부터 새 맥락 버튼이 필요하며 Fold에서 다른 탭이면 수음이 끊깁니다. 소스 수정해줘",
         ["hint-input-context", "fold-background-listen"],
         ["preflight"] + cap + ["trace-hint-path", "select-hint-input", "stale-response-gate",
          "verify-hint-context", "trace-listen", "patch-listen", "verify-listen"] + after),
        ("nova", "기존 전사에서 '노바' 호출어로 집중 대화를 열고, 늦은 응답이 닫힌 activation을 다시 열지 않게 하며, 집중창 표시는 pagehide 없이 overlay로 소스 수정해줘",
         ["nova-focus"], ["preflight"] + cap + ["nova-focus-contract", "nova-focus-implement",
                          "nova-focus-verify"] + after),
        ("typo", "README typo only", [], ["preflight"]),
        ("generic", "이 버그를 최소 수정으로 패치해줘", ["investigate-then-patch"],
         ["preflight", "investigate-then-patch"]),
        ("answer-hold", "answer-hold-20260924 지시서대로 진행",
         ["answer-hold-20260924"],
         ["preflight", "answer-hold-probe", "answer-hold-release", "answer-hold-ui",
          "answer-hold-admin", "answer-hold-verify"]),
        ("debug-only", "폴드로 재현했으니 디버깅 내역을 남겨 주세요",
         ["fold-wear-debug-record"], ["preflight"] + cap + after),
    ]
    failures = []
    for name, brief, expect_books, expect_phases in cases:
        result = plan(brief)
        books = result["matchedPlaybooks"]
        ids = [phase["id"] for phase in result["phases"]]
        if books != expect_books or ids != expect_phases:
            failures.append({"case": name, "books": books, "phases": ids,
                             "expectBooks": expect_books, "expectPhases": expect_phases})
        nxt = next_phase(result, [expect_phases[0]] if expect_phases else [])
        if expect_phases[1:] and nxt.get("nextPhase", {}).get("id") != expect_phases[1]:
            failures.append({"case": name + "-next", "next": nxt.get("nextPhase")})
    if "wipe-stored-transcripts" not in data.get("forbidden", []):
        failures.append({"case": "forbidden-missing"})
    return {"ok": not failures, "cases": len(cases), "failures": failures,
            "phaseCount": len(data.get("phases", {}))}


def clean_value(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and SAFE_VALUE.fullmatch(value):
        return value[:80]
    return None


def clean_map(raw: dict, allow: set[str] | None = None) -> dict:
    out = {}
    if not isinstance(raw, dict):
        return out
    for key, value in raw.items():
        if not isinstance(key, str) or SECRET_KEY.search(key):
            continue
        if allow is not None and key not in allow:
            continue
        cleaned = clean_value(value)
        if cleaned is not None:
            out[key] = cleaned
    return out


def redact_status(raw: dict) -> dict:
    pipeline = []
    for stage in raw.get("pipeline") or []:
        if not isinstance(stage, dict):
            continue
        pipeline.append({
            "stage": clean_value(stage.get("stage")) or "unknown",
            "count": stage.get("count") if isinstance(stage.get("count"), int) else 0,
            "lastAt": clean_value(stage.get("lastAt")) or "",
            "extracted": clean_map(stage.get("extracted") or {}, EXTRACT_ALLOW),
            "counts": clean_map(stage.get("counts") or {}, EXTRACT_ALLOW),
        })
    freshness = raw.get("freshness") or {}
    served = freshness.get("servedAsset") or {}
    runtimes = []
    for row in raw.get("runtimes") or []:
        if not isinstance(row, dict):
            continue
        own = row.get("ownership") or {}
        runtimes.append({
            "processId": row.get("processId") if isinstance(row.get("processId"), int) else None,
            "role": clean_value(row.get("role")),
            "verboseApplied": bool(row.get("verboseApplied")),
            "ownershipOk": bool(own.get("ok")) if isinstance(own, dict) else False,
        })
    return {
        "schemaVersion": SNAP_SCHEMA,
        "sourceSchema": clean_value(raw.get("schemaVersion")),
        "role": clean_value(raw.get("role")),
        "action": clean_value(raw.get("action")),
        "ok": bool(raw.get("ok")),
        "status": clean_value(raw.get("status")),
        "runtimes": runtimes,
        "readiness": clean_map(raw.get("readiness") or {}),
        "freshness": {
            "sourcesNewer": clean_value(freshness.get("sourcesNewer")),
            "newestSource": clean_value(str(freshness.get("newestSource") or "").replace("\\", "/")),
            "servedMatch": clean_value((served or {}).get("match") if isinstance(served, dict) else None),
            "sourceHash": clean_value((served or {}).get("sourceHash") if isinstance(served, dict) else None),
            "servedHash": clean_value((served or {}).get("servedHash") if isinstance(served, dict) else None),
        },
        "pipeline": pipeline,
        "listenNote": "lastAudioReceivedAt/lastTranscriptReceivedAt live on Fold poll/status, not in Debug BAT JSON",
    }


def patch_hints(redacted: dict) -> list[dict]:
    stages = {row["stage"]: row for row in redacted.get("pipeline") or []}
    hints = []
    transcript = stages.get("transcript-input") or {}
    cue = stages.get("cue-gate") or {}
    generate = stages.get("hint-generate") or {}
    delivery = stages.get("display-delivery") or {}
    if int(transcript.get("count") or 0) == 0:
        hints.append({"seam": "fold-background-listen",
                      "why": "transcript-input count 0 — prove mic/ASR/session before hint-input"})
    extracted = cue.get("extracted") or {}
    if int(cue.get("count") or 0) > 0 and int(generate.get("count") or 0) == 0:
        hints.append({"seam": "cue-gate-or-hold",
                      "why": "cue-gate fired but hint-generate count 0 (hold/cooldown/NO_CUE)"})
    if extracted.get("hintPath") and extracted.get("cueDecision") == "NO_CUE":
        hints.append({"seam": "demo1-conversate-hint-context",
                      "why": "NO_CUE with a hintPath — leftover display vs skipped generation"})
    if generate.get("lastAt") and delivery.get("lastAt") and generate.get("lastAt") < delivery.get("lastAt"):
        hints.append({"seam": "stale-response-gate",
                      "why": "display-delivery lastAt after hint-generate — late/old card risk"})
    freshness = redacted.get("freshness") or {}
    if str(freshness.get("sourcesNewer") or "").startswith("true"):
        hints.append({"seam": "stale-jvm",
                      "why": "sources newer than runtime; live Fold is not this tree"})
    if freshness.get("servedMatch") and freshness.get("servedMatch") != "match":
        hints.append({"seam": "frontend-display-debug",
                      "why": "served receiver.js hash mismatch"})
    if not hints:
        hints.append({"seam": "read-snapshot",
                      "why": "no automatic seam; still record this snapshot before patching"})
    return hints


def latest_status_json(root: Path, role: str) -> Path | None:
    folder = root / "var" / "debug"
    if not folder.is_dir():
        return None
    files = [path for path in folder.glob(role + "-*-status.json") if path.is_file()]
    if not files:
        return None
    return max(files, key=lambda path: path.stat().st_mtime)


def invoke_debug(root: Path, role: str) -> dict:
    """Collect only this child process's status JSON, never a shared latest file."""
    env = os.environ.copy()
    env["AWX_RAG_NO_PAUSE"] = "1"
    env["AWX_RAG_JSON"] = "1"
    bat = "Debug-Meta-Display.bat" if role == "wear" else "Debug-RAG.bat"
    receipt = {"invocationId": uuid4().hex, "channel": "stdout",
               "role": role, "action": "status", "producer": bat}
    result = {"exitCode": None, "report": None, "receipt": receipt, "reason": None}
    try:
        proc = subprocess.run(
            ["cmd", "/c", bat, "-Action", "status", "-Json"],
            cwd=str(root), env=env, capture_output=True, timeout=90, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        result["reason"] = "debug-invoke-timeout" if isinstance(exc, subprocess.TimeoutExpired) else "debug-invoke-failed"
        return result
    result["exitCode"] = proc.returncode
    receipt["exitCode"] = proc.returncode
    stdout = proc.stdout or b""
    receipt["stdoutSha256"] = hashlib.sha256(stdout).hexdigest()
    if not stdout.strip():
        result["reason"] = "debug-status-json-missing"
        return result
    try:
        raw = json.loads(stdout.decode("utf-8-sig"))
    except (UnicodeError, ValueError):
        result["reason"] = "debug-status-json-invalid"
        return result
    if (not isinstance(raw, dict) or raw.get("schemaVersion") != "awx.rag_debug.v1"
            or raw.get("role") != role or raw.get("action") != "status"
            or type(raw.get("exitCode")) is not int or raw["exitCode"] != proc.returncode
            or not isinstance(raw.get("status"), str) or type(raw.get("ok")) is not bool):
        result["reason"] = "debug-status-receipt-mismatch"
        return result
    # Status probes use 0=ready, 3=not-running, 4=degraded. A nonzero exit
    # can still carry an observed diagnosis; it cannot certify readiness.
    valid = ((proc.returncode == 0 and raw["status"] == "ready" and raw["ok"])
             or (proc.returncode == 3 and raw["status"] == "not-running" and not raw["ok"])
             or (proc.returncode == 4 and raw["status"].startswith("degraded") and not raw["ok"]))
    if not valid:
        result["reason"] = "debug-status-exit-mismatch"
        return result
    if (any(raw.get(key) is not None and not isinstance(raw[key], list)
            for key in ("pipeline", "runtimes"))
            or (raw.get("freshness") is not None and not isinstance(raw["freshness"], dict))
            or ((raw.get("freshness") or {}).get("servedAsset") is not None
                and not isinstance(raw["freshness"]["servedAsset"], dict))):
        result["reason"] = "debug-status-shape-invalid"
        return result
    result["report"] = raw
    return result


def prune_snaps(folder: Path, keep: int = 20) -> None:
    files = sorted([path for path in folder.glob("*-status.json") if path.is_file()],
                   key=lambda path: path.stat().st_mtime)
    for path in files[:-keep]:
        path.unlink(missing_ok=True)


def capture(root: Path, role: str = "wear", task: str | None = None,
            invoke: bool = False, source: Path | None = None) -> dict:
    """Persist a redacted observation with current/imported provenance."""
    invoked = None
    receipt = None
    raw = None
    src = None
    reason = "debug-status-json-missing"
    observation = "unobserved"
    if invoke and source is None:
        current = invoke_debug(root, role)
        invoked, raw, receipt = current["exitCode"], current["report"], current["receipt"]
        reason = current["reason"]
        if raw is not None:
            observation = "current"
    else:
        src = source or latest_status_json(root, role)
        if src is not None:
            try:
                raw = json.loads(src.read_text(encoding="utf-8-sig"))
                if not isinstance(raw, dict) or not isinstance(raw.get("status"), str):
                    raise ValueError("invalid-status-report")
                observation = "imported"
                reason = None
            except (OSError, UnicodeError, ValueError):
                raw = None
                reason = "debug-source-json-invalid"
    if raw is None:
        packet = {
            "schemaVersion": SNAP_SCHEMA,
            "status": "not-running" if invoked == 3 and reason == "debug-status-json-missing" else "evidence_needed",
            "reason": reason,
            "verifyWith": "Debug-Meta-Display.bat -Action status -Json" if role == "wear"
                          else "Debug-RAG.bat -Action status -Json",
            "invokeExit": invoked,
            "patchHints": [{"seam": "runtime-missing",
                            "why": "no Debug BAT JSON; do not invent Fold audio/hint state"}],
        }
        redacted = packet
    else:
        redacted = redact_status(raw)
        if src is not None:
            redacted["sourceFile"] = str(src.relative_to(root)).replace("\\", "/") if src.is_relative_to(root) else src.name
        redacted["invokeExit"] = invoked
        redacted["patchHints"] = patch_hints(redacted)
    redacted.update(observationState=observation, captureObserved=raw is not None,
                    runtimeReady=observation == "current" and raw.get("status") == "ready",
                    sourceReceipt=receipt)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    shared = root / "data" / "agent-handoff" / "display-debug"
    shared.mkdir(parents=True, exist_ok=True)
    name = f"{stamp}-{role}-status.json"
    dest = shared / name
    dest.write_text(json.dumps(redacted, ensure_ascii=True, indent=2), encoding="utf-8")
    (shared / "latest.json").write_text(dest.read_text(encoding="utf-8"), encoding="utf-8")
    prune_snaps(shared)
    task_path = None
    if task:
        task_dir = root / "data" / "agent-handoff" / "codex-autonomy" / task / "debug-snapshots"
        task_dir.mkdir(parents=True, exist_ok=True)
        task_path = task_dir / name
        task_path.write_text(dest.read_text(encoding="utf-8"), encoding="utf-8")
        (task_dir / "latest.json").write_text(dest.read_text(encoding="utf-8"), encoding="utf-8")
    return {
        "schemaVersion": SNAP_SCHEMA,
        "ok": redacted.get("status") not in ("evidence_needed", "not-running"),
        "path": str(dest.relative_to(root)).replace("\\", "/"),
        "taskPath": None if task_path is None else str(task_path.relative_to(root)).replace("\\", "/"),
        "patchHints": redacted.get("patchHints"),
        "status": redacted.get("status"),
        "invokeExit": invoked,
        "observationState": observation,
        "captureObserved": redacted["captureObserved"],
        "runtimeReady": redacted["runtimeReady"],
        "sourceReceipt": receipt,
        "reason": reason,
    }


def compare(before: dict, after: dict) -> dict:
    def index(doc):
        return {row["stage"]: row for row in doc.get("pipeline") or []}
    left, right = index(before), index(after)
    stages = sorted(set(left) | set(right))
    deltas = []
    for stage in stages:
        a, b = left.get(stage) or {}, right.get(stage) or {}
        if a.get("count") != b.get("count") or a.get("lastAt") != b.get("lastAt"):
            deltas.append({
                "stage": stage,
                "countBefore": a.get("count"),
                "countAfter": b.get("count"),
                "lastAtBefore": a.get("lastAt") or "",
                "lastAtAfter": b.get("lastAt") or "",
                "hintPathBefore": (a.get("extracted") or {}).get("hintPath"),
                "hintPathAfter": (b.get("extracted") or {}).get("hintPath"),
            })
    return {
        "schemaVersion": SNAP_SCHEMA,
        "changedStages": deltas,
        "hintsBefore": before.get("patchHints") or patch_hints(before),
        "hintsAfter": after.get("patchHints") or patch_hints(after),
        "freshnessBefore": before.get("freshness"),
        "freshnessAfter": after.get("freshness"),
    }


def read_brief(args) -> str:
    if args.brief_file:
        return Path(args.brief_file).read_text(encoding="utf-8-sig")
    if args.brief:
        return args.brief
    return sys.stdin.read()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "next", "self-test", "capture", "compare"))
    parser.add_argument("--brief")
    parser.add_argument("--brief-file")
    parser.add_argument("--plan")
    parser.add_argument("--done", action="append", default=[])
    parser.add_argument("--playbooks")
    parser.add_argument("--role", default="wear", choices=("wear", "dev"))
    parser.add_argument("--task")
    parser.add_argument("--invoke", action="store_true")
    parser.add_argument("--source-json")
    parser.add_argument("--before")
    parser.add_argument("--after")
    parser.add_argument("--root")
    parser.add_argument("--path", action="append", default=[], help="declared target path for plan (repeatable)")
    parser.add_argument("--model-task", help="look up an offline complimentary API candidate by task role")
    parser.add_argument("--data-class", default="unknown", help="reviewed provenance for model-task planning")
    parser.add_argument("--input-tokens", type=int, help="estimated input tokens for model-task planning")
    parser.add_argument("--max-output-tokens", type=int, help="output cap including reasoning for model-task planning")
    args = parser.parse_args(argv)
    book = Path(args.playbooks) if args.playbooks else None
    root = Path(args.root).resolve() if args.root else repo_root()
    if args.action == "self-test":
        result = self_test()
        print(json.dumps(result, ensure_ascii=True))
        return 0 if result["ok"] else 1
    if args.action == "plan":
        result = plan(read_brief(args), book, root=root, paths=args.path, model_task=args.model_task,
                      data_class=args.data_class, input_tokens=args.input_tokens,
                      max_output_tokens=args.max_output_tokens)
        print(json.dumps(result, ensure_ascii=True))
        return 0
    if args.action == "capture":
        source = Path(args.source_json) if args.source_json else None
        result = capture(root, role=args.role, task=args.task, invoke=args.invoke, source=source)
        print(json.dumps(result, ensure_ascii=True))
        return 0 if result.get("ok") or result.get("status") == "not-running" else 1
    if args.action == "compare":
        if not args.before or not args.after:
            raise SystemExit("before-and-after-required")
        before = json.loads(Path(args.before).read_text(encoding="utf-8-sig"))
        after = json.loads(Path(args.after).read_text(encoding="utf-8-sig"))
        print(json.dumps(compare(before, after), ensure_ascii=True))
        return 0
    if not args.plan:
        raise SystemExit("plan-json-required")
    doc = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
    done = []
    for item in args.done:
        done.extend(part for part in item.split(",") if part)
    print(json.dumps(next_phase(doc, done), ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
