"""Offline, advisory tool choices. Never use task metadata as executor permissions."""
import json
import re
from datetime import datetime, timezone

if __package__:
    from . import tool_capability_registry as registry
    from .tool_usage_history import usage_index
else:
    import tool_capability_registry as registry
    from tool_usage_history import usage_index

CAPABILITIES = frozenset(cap for spec in registry._SPECS for cap in spec["capabilities"]) | {
    "report_read", "report_format", "run_result", "script_exec", "architecture_judge", "browser_verify",
    "search_docs", "search_web", "read_audit", "code_edit", "search_local",
}
_SAFE_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,99}")
_REF = re.compile(r"(?:sha256:[0-9a-f]{64}|[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_.-]+)*(?:#[a-zA-Z0-9_.-]+)?)")


def copy_metadata(source, task, issues):
    if __package__:
        from .devin_offload_cli import BLOB_SECRET_RE, SECRET_PATH_RE
    else:
        from devin_offload_cli import BLOB_SECRET_RE, SECRET_PATH_RE

    for key, allowed in (("capability", CAPABILITIES), ("client", {"codex", "devin", "sol", "agy", "grok"})):
        if key in source:
            value = source[key]
            if isinstance(value, str) and value in allowed:
                task[key] = value
            else:
                issues.append("invalid " + key)
    if "requestId" in source:
        if isinstance(source["requestId"], str) and _SAFE_ID.fullmatch(source["requestId"]) and not BLOB_SECRET_RE.search(source["requestId"]):
            task["requestId"] = source["requestId"]
        else:
            issues.append("invalid requestId")
    if "evidenceRefs" in source:
        refs = source["evidenceRefs"]
        if isinstance(refs, list) and len(refs) <= 4 and all(
                isinstance(r, str) and len(r) <= 160 and _REF.fullmatch(r)
                and not BLOB_SECRET_RE.search(r) and not SECRET_PATH_RE.search(r.partition("#")[0])
                and not re.search(r"(?:^|/)(?:\.|auth\.json|.*(?:secret|token|credential))", r, re.I)
                for r in refs):
            task["evidenceRefs"] = list(dict.fromkeys(refs))
        else:
            issues.append("invalid evidenceRefs")


def _fresh(document, key="expiresAt"):
    try:
        return datetime.fromisoformat(document[key].replace("Z", "+00:00")) > datetime.now(timezone.utc)
    except (KeyError, ValueError, TypeError, AttributeError):
        return False


def _current(row):
    return isinstance(row, dict) and all(_fresh(row, key) for key in ("expiresAt", "expires_at") if key in row)


class PlanTools:
    """Prepare one immutable view for a plan. Only the caller may supply observations."""
    def __init__(self, observations=None):
        snapshot = observations if isinstance(observations, dict) and _fresh(observations) else {}
        records = snapshot.get("candidates")
        if not isinstance(records, list):
            records = registry.probe_all(live=False)
            snapshot = {}
        self.history = {"preparedUsage": {key: row for key, row in usage_index(snapshot).items() if _current(row)}}
        self.records = {row["id"]: row for row in records
                        if _current(row) and isinstance(row.get("id"), str)
                        and (row.get("probe_status") != "available" or row.get("client") == "devin")}
        self._SPECS = registry._SPECS

    def resolve(self, capability, scope):
        import devin_orch_router as router
        for spec in self._SPECS:
            if capability not in spec["capabilities"]:
                continue
            row = self.records.get(spec["id"])
            if not row or not registry._scope_allows(spec["allowed_scope"], scope):
                continue
            if (router._normalize_candidate(spec["id"])["cost_tier"] != "free"
                    or row.get("cost_tier", "free") != "free" or row.get("client") not in (None, "devin")):
                continue
            yield dict(row, allowed_scope=spec["allowed_scope"], client="devin")

    def attach(self, norms):
        import devin_orch_router as router
        for task in norms:
            cap = router._infer_capability(task)
            client = "devin" if task.get("model") in router.MANAGED_MODEL_FAMILIES else "unconfirmed"
            route = {"requestId": task.get("requestId", task["worker"]), "client": client,
                     "capability": cap, "access": task["access"], "usageStatus": "unobserved",
                     "evidenceRefs": task.get("evidenceRefs", [])}
            if cap in ("code_edit", "read_audit", "architecture_judge"):
                # A second agent is not a tool available to the assigned executor.
                route["suggested"] = "local-edit" if cap == "code_edit" else "read-file"
                if cap == "code_edit" and task["access"] != "edit":
                    route["blockedReason"] = "scope-mismatch"
            elif cap in ("report_read", "report_format", "run_result"):
                route["suggested"] = {"report_read": "read-file", "report_format": "devin_report_gate",
                                      "run_result": "devin_runner.result"}[cap]
                if cap.startswith("report_"):
                    route.update(formatStatus="not-checked", contentStatus="unverified")
                    reports = [r for r in route["evidenceRefs"] if r.lower().endswith("/report.md")]
                    if len(reports) != 1:
                        route["blockedReason"] = "exact-target-required"
                elif not route["evidenceRefs"]:
                    route["blockedReason"] = "exact-target-required"
            else:
                choice = router.resolve_tool_route(dict(task, client=client), registry=self, history=self.history)
                candidate = choice.get("primary") or {}
                if cap == "github":
                    route.update(parentTool="github", parentScope="read-only",
                                 alternativeReason="parent-connection-not-inherited")
                if candidate:
                    route["suggested"] = candidate["id"]
                if candidate.get("probe_status") != "available":
                    route["blockedReason"] = choice["holdReason"] or "availability-unconfirmed"
            if task.get("modelBlocked"):
                route["blockedReason"] = "executor-blocked"
            if client == "unconfirmed":
                route["blockedReason"] = "executor-unconfirmed"
            task["toolRoute"] = route
        return norms


def handoff_context(task, limit):
    context = task.get("context", "")
    route = task.get("toolRoute")
    if not route:
        return context
    note = "\nTool recommendation only (no grant): " + json.dumps(route, separators=(",", ":"))
    if len((context + note).encode("utf-8")) > limit:
        route["blockedReason"] = "context-limit"
        return context
    return context + note
