"""Evidence-bound cards and owner queue; no arbitrary source rewrite or Git action."""
import json
import re
from .classify import catalog
from .common import digest, read_json, write_json, write_text

REPAIRS = {
    "ENC_WINDOWS_OUTPUT": ("scripts/run_verified_command.py", "explicit UTF-8 child/wrapper output", "scripts/test_run_verified_command.py"),
    "ENC_PS51_PIPE": ("scripts/run_verified_command.py", "use argv and UTF-8 files instead of PS5.1 text pipes", "scripts/test_run_verified_command.py"),
    "WRAPPER_RELPATH_EXIT1": ("scripts/run_verified_command.py", "preserve child exit and validate relative path containment", "scripts/test_run_verified_command.py"),
    "LEASE_WAIT_HOLD": ("scripts/lease_conflict_autoflow.py", "evaluate only target overlap; preserve foreign live owner", "scripts/test_lease_conflict_autoflow.py"),
    "READY_FOCUS_SHADOW": ("scripts/model_default_probe.py", "separate focus/profile readiness from main chat health", "scripts/test_model_default_probe_focus.py"),
    "GLM_CONTEXT_FAIL": ("scripts/glm_route_preflight.py", "require plaintext delivery marker; no opaque PASS", "scripts/test_glm_route_preflight.py"),
    "SKILL_BUDGET_OVERFLOW": ("scripts/codex_context_budget.py", "measure omitted skills and reported context estimate", "scripts/test_codex_context_budget.py"),
    "SSE_CAPTURE_FAIL": ("scripts/chat_rag_golden_browser.js", "collect the completed SSE body and correlate request id", None),
}


def _queue_note(body, owner, candidate_ids):
    binding = {"schema": "awx.selfimprove-queue.v1", "owner": owner,
        "candidateIds": sorted(candidate_ids), "bodySha256": digest(body.encode("utf-8"))}
    return body + "Feedback binding: " + json.dumps(binding, sort_keys=True, separators=(",", ":")) + "\n"


def _legacy_note(kind, data):
    """Pre-binding queue files are self-authored only when the whole body still
    matches the emitted template; anything else stays foreign-or-manually-modified."""
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        return False
    return re.fullmatch(
        r"# " + re.escape(kind) + r"\n\nPENDING_CAUSAL_REPRODUCTION; "
        r"source apply not authorized by this card\.\n"
        r"Observed=\d+; source=[^\n]*\n"
        r"Candidate owner: [^\n]+; next: [^\n]+\n?", text) is not None


def prescribe(root, rows, output, top=5, llm_calls=0, feedback=None):
    summary = catalog(rows,output,llm_calls=llm_calls)
    repeated = [item for item in summary["types"] if item["count"] >= 2]
    toggles = read_json(output/"toggles.json",{})
    observations = read_json(output/"observations.json",[])
    baseline_sessions = sorted({s["session"] for s in observations} or {r["session"] for r in rows})
    cutoff = max([s["last"] for s in observations]+[r["ts"] for r in rows],default="")
    denominator = "observed tool-result sessions" if observations else "observed failing sessions only"
    cursor = read_json(output/"cursor.json",{})
    projection = cursor.get('classification_projection',cursor.get("schema",0))
    cards = []
    for index,item in enumerate(repeated):
        kind = item["type_id"]
        enabled = toggles.get(kind,{}).get("enabled",True)
        owner, action, test = REPAIRS.get(kind,(None,"trace original failing command before proposing a source edit",None))
        card = {"type_id":kind,"count":item["count"],"sessions":item["sessions"],
                "original_sources":item["sources"],"owner_candidate":owner,
                "root_cause":"evidence_needed","action":action,"test_candidate":test,
                "implementation":"DISABLED_BY_MEASURE" if not enabled else "ANALYSIS_GUARD" if index < top else "QUEUED",
                "enabled":enabled,"status":"REVERTED" if not enabled else "PENDING_CAUSAL_REPRODUCTION",
                "rollback":"disable this card's advisory toggle",
                "success":"same failure signature decreases per observed session; focused regression exit 0"}
        cards.append(card)
        if kind not in toggles:
            toggles[kind] = {"enabled":True,"status":"BASELINE","baseline_ids":[r["id"] for r in rows],
                             "baseline_sessions":baseline_sessions,"baseline_types":sorted({r["type_id"] for r in rows}),
                             "denominator":denominator,"baseline_projection":projection,
                             "baseline_count":item["count"],"baseline_last":cutoff}
    projection = None
    if feedback is not None:
        from .feedback import project
        projection = project(root, rows, feedback["links"], cards, feedback.get("milestones", []))
        for card in cards:
            if not card["enabled"]:
                continue
            candidates = [c for c in projection["candidates"] if c["type_id"] == card["type_id"]]
            covered = {f["eventId"] for c in candidates for f in c["failures"]}
            untracked = [r["id"] for r in rows if r["type_id"] == card["type_id"] and r["id"] not in covered]
            pending, historical = [], []
            for c in candidates:
                if c["complete"]:
                    continue
                (historical if c.get("historicalComplete") is True else pending).append(c["id"])
            card["feedback"] = {"candidateIds": [c["id"] for c in candidates],
                "pendingCandidateIds": pending, "historicalCandidateIds": historical, "untrackedFailureIds": untracked}
            if candidates and not pending and not untracked:
                card["status"] = "HISTORICAL_FAILURE_CURRENT_UNVERIFIED" if historical else "FEEDBACK_COMPLETE"
                card["implementation"] = "FEEDBACK_ONLY"
    for index, card in enumerate(cards):
        kind, owner, action = card["type_id"], card["owner_candidate"], card["action"]
        queue = root/"data/agent-queue/selfimprove"/(kind+".md")
        pending_text = (f"# {kind}\n\nPENDING_CAUSAL_REPRODUCTION; source apply not authorized by this card.\n"
            f"Observed={card['count']}; source="+", ".join(card["original_sources"])+"\n"
            f"Candidate owner: {owner or 'evidence_needed'}; next: {action}.\n")
        if card["enabled"]:
            existing, owned_note, read_error = None, False, None
            try:
                with queue.open("rb") as stream:
                    existing = stream.read(65537)
                if len(existing) > 65536:
                    read_error = "oversize-queue"
            except FileNotFoundError:
                pass
            except OSError as error:
                read_error = type(error).__name__
            if existing is not None and read_error is None:
                try:
                    body, raw_binding = existing.decode("utf-8").rsplit("Feedback binding: ", 1)
                    binding = json.loads(raw_binding)
                    ids = binding["candidateIds"]
                    owned_note = (isinstance(ids, list) and all(isinstance(i, str) for i in ids) and
                        (not ids if projection is None else set(ids) <= set(card["feedback"]["candidateIds"])) and
                        any(body.startswith(f"# {kind}\n\n" + status + ";") for status in
                            ("PENDING_CAUSAL_REPRODUCTION", "FEEDBACK_COMPLETE", "HISTORICAL_FAILURE_CURRENT_UNVERIFIED")) and
                        existing == _queue_note(body, owner, ids).encode("utf-8"))
                except (ValueError, KeyError, TypeError, UnicodeError):
                    owned_note = _legacy_note(kind, existing)
            next_text = None
            if card["status"] == "PENDING_CAUSAL_REPRODUCTION":
                if index >= top or owner is None or owned_note:
                    next_text = _queue_note(pending_text, owner,
                        card["feedback"]["candidateIds"] if projection is not None else [])
            elif projection is not None and (existing is not None or read_error is not None):
                body = f"# {kind}\n\n{card['status']}; advisory only, product completion NOT_PROVEN.\n"
                next_text = _queue_note(body, owner, card["feedback"]["candidateIds"])
            if next_text is not None:
                card["queue"] = {"status": "CONFLICT", "proposedText": next_text,
                    "expectedSha256": digest(existing) if existing is not None and read_error is None else None,
                    "proposedSha256": digest(next_text.encode("utf-8"))}
                if read_error:
                    card["queue"]["reason"] = read_error
                elif existing is not None and existing != pending_text.encode("utf-8") and not owned_note:
                    card["queue"]["reason"] = "foreign-or-manually-modified-queue"
                else:
                    try:
                        if existing is not None and existing != next_text.encode("utf-8"):
                            history = write_text(output/"queue-history"/(digest(existing)+".md"),
                                existing.decode("utf-8"), expected=None)
                            if history["status"] == "CONFLICT":
                                raise OSError("queue-history-conflict")
                        card["queue"].update(write_text(queue, next_text, expected=existing))
                        if card["queue"]["status"] == "CONFLICT":
                            card["queue"].setdefault("reason", "queue-changed-before-publish")
                    except BlockingIOError:
                        card["queue"]["reason"] = "queue-busy"
                    except OSError as error:
                        card["queue"].update(status="ERROR", reason=type(error).__name__)
        write_json(output/"prescriptions"/(kind+".json"),card)
    write_json(output/"toggles.json",toggles)
    result = {"repeated_types":len(repeated),"top":cards[:top],"queued":sum(i>=top or c["owner_candidate"] is None for i,c in enumerate(cards)),
              "source_edits":0,"llm_calls":0}
    if projection is not None:
        result["queued"] = sum(c["enabled"] and c["status"] == "PENDING_CAUSAL_REPRODUCTION" and
            (i >= top or c["owner_candidate"] is None) for i, c in enumerate(cards))
        result["feedback"] = projection
        write_json(output/"feedback.json", result["feedback"])
    queue_states = [c["queue"]["status"] for c in cards if "queue" in c]
    result["queuePublication"] = {
        "status": "NOT_REQUESTED" if not queue_states else "COMPLETE" if
            all(s in ("WRITTEN", "UNCHANGED") for s in queue_states) else "INCOMPLETE",
        "counts": {s: queue_states.count(s) for s in sorted(set(queue_states))}}
    write_json(output/"prescribe.json",result)
    return result
