"""Read-only decisions over declared rule revisions and live planning inputs."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html import escape
from pathlib import Path, PurePosixPath
import json
import math
import re

IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9._-]{0,95}")
DIGEST = re.compile(r"[a-f0-9]{64}")
FIELDS = {"id", "key", "scope", "value", "state", "ref", "supersedes"}
STATES = {"current", "historical", "proposal"}
SELECTED_HANDOFFS = {"data/agent-handoff/LIVE_STATE.md", "data/agent-handoff/DOT_MEMORY_PACK.md",
                     "data/agent-handoff/LIVE_STATE_CONFLICTS.md"}
AGENTS = ("devin", "codex")
KST = timezone(timedelta(hours=9))


def read_json(path: Path, limit: int = 262_144):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate-json-key")
        return result

    with Path(path).open("rb") as source:
        raw = source.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("input-too-large")
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)


def is_identifier(value: object) -> bool:
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def anchor_check(root: Path, ref: dict) -> bool:
    if not isinstance(ref, dict) or set(ref) != {"source", "line", "sha256"}:
        raise ValueError("invalid-rule-ref")
    source, number, digest = ref["source"], ref["line"], ref["sha256"]
    if not isinstance(source, str) or type(number) is not int or number < 1:
        raise ValueError("invalid-rule-ref")
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise ValueError("invalid-rule-digest")
    relative = PurePosixPath(source)
    document = (relative.parent == PurePosixPath("docs/agents-rules") and relative.suffix == ".md"
                and not relative.name.startswith("."))
    if source != relative.as_posix() or "\\" in source or not (
        source in {"AGENTS.md", "docs/PROJECT_STATUS.md"} | SELECTED_HANDOFFS or document
    ):
        raise ValueError("rule-source-out-of-scope")
    path = root.joinpath(*relative.parts)
    try:
        if path.resolve(strict=True) != path:
            return False
        with path.open("rb") as handle:
            raw = handle.read(262_145)
    except (OSError, RuntimeError):
        return False
    lines = raw.removeprefix(b"\xef\xbb\xbf").splitlines()
    return len(raw) <= 262_144 and number <= len(lines) and sha256(lines[number - 1]).hexdigest() == digest


def indexed_rules(data: dict) -> dict:
    if not isinstance(data, dict) or set(data) != {"schemaVersion", "rules"} or type(data["schemaVersion"]) is not int or data["schemaVersion"] != 1:
        raise ValueError("invalid-rule-registry")
    if not isinstance(data["rules"], list) or len(data["rules"]) > 500:
        raise ValueError("invalid-rule-list")
    rules = {}
    for row in data["rules"]:
        if not isinstance(row, dict) or set(row) != FIELDS:
            raise ValueError("invalid-rule-fields")
        if not all(is_identifier(row[key]) for key in ("id", "key", "scope")) or row["id"] in rules:
            raise ValueError("duplicate-or-invalid-rule-id")
        if (not isinstance(row["value"], str) or not 0 < len(row["value"]) <= 800
                or not isinstance(row["state"], str) or row["state"] not in STATES):
            raise ValueError("invalid-rule-value")
        edges = row["supersedes"]
        if not isinstance(edges, list) or not all(is_identifier(edge) for edge in edges) or len(set(edges)) != len(edges):
            raise ValueError("invalid-replacement-list")
        rules[row["id"]] = row
    return rules


def scope_key(rule: dict) -> str:
    return rule["scope"] + "/" + rule["key"]


def validate_replacements(rules: dict) -> None:
    visiting = set()
    visited = set()

    def visit(identifier):
        if identifier in visiting:
            raise ValueError("cyclic-replacement")
        if identifier in visited:
            return
        visiting.add(identifier)
        row = rules[identifier]
        for predecessor in row["supersedes"]:
            old = rules.get(predecessor)
            if old is None or scope_key(row) != scope_key(old):
                raise ValueError("unbound-replacement")
            visit(predecessor)
        visiting.remove(identifier)
        visited.add(identifier)

    for identifier in rules:
        visit(identifier)


def evaluate_revisions(root: Path, data: dict) -> dict:
    root = root.resolve()
    rules = indexed_rules(data)
    validate_replacements(rules)
    anchored = {ident: anchor_check(root, row["ref"]) for ident, row in rules.items()}
    groups = defaultdict(list)
    successors = defaultdict(list)
    for ident, row in rules.items():
        if row["state"] == "current":
            groups[scope_key(row)].append(ident)
        if row["state"] != "proposal":
            for old in row["supersedes"]:
                successors[old].append(ident)
    effective = {}
    statuses = {ident: "HOLD" if not valid else "HISTORY_ONLY" for ident, valid in anchored.items()}
    for key, ids in groups.items():
        pending = list(rules[ids[0]]["supersedes"])
        lineage = set()
        eligible = len(ids) == 1 and anchored[ids[0]]
        while pending and eligible:
            old = pending.pop()
            eligible = anchored[old] and rules[old]["state"] == "historical" and len(successors[old]) == 1
            lineage.add(old)
            pending.extend(rules[old]["supersedes"])
        if eligible:
            effective[key] = ids[0]
            statuses.update(dict.fromkeys(lineage, "SUPERSEDED"))
        for ident in ids:
            statuses[ident] = "ACTIVE" if eligible else "HOLD"
    edges = []
    for ident, row in rules.items():
        previous = row["supersedes"]
        if row["state"] == "proposal" and anchored[ident]:
            key = scope_key(row)
            if not previous and key in effective:
                previous = [effective[key]]
            conflicted = key in groups and key not in effective
            if key in effective:
                coherent = previous == [effective[key]]
            else:
                coherent = all(statuses[old] == "HISTORY_ONLY" and len(successors[old]) <= 1 for old in previous)
            ready = not conflicted and coherent
            statuses[ident] = "REVIEW_REQUIRED" if ready else "HOLD"
        for old in previous:
            if statuses[ident] in {"ACTIVE", "SUPERSEDED"} and statuses[old] == "SUPERSEDED":
                status = "SUPERSEDED"
            elif statuses[ident] == "REVIEW_REQUIRED" and anchored[old]:
                status = "REVIEW_REQUIRED"
            elif statuses[ident] == statuses[old] == "HISTORY_ONLY" and len(successors[old]) == 1:
                status = "HISTORY_ONLY"
            else:
                status = "HOLD"
            edges.append({"from": old, "to": ident, "status": status})
    return {"effective": effective, "rules": [{**row, "status": statuses[ident]} for ident, row in rules.items()],
            "edges": edges, "reviewRequired": (any(value in {"HOLD", "REVIEW_REQUIRED"} for value in statuses.values())
                                                or any(edge["status"] == "HOLD" for edge in edges))}


def finite(value: object, minimum=0) -> float:
    if type(value) not in {int, float} or not math.isfinite(value) or value < minimum:
        raise ValueError("invalid-runtime-number")
    return value


def utc_time(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("invalid-time")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("invalid-time")
    return parsed


def cooldown_state(cooldown: dict, now: datetime, max_age: int) -> str:
    try:
        checked = utc_time(cooldown["checkedAtUtc"])
        deadline = cooldown["cooldownUntilUtc"]
        until = utc_time(deadline) if deadline is not None else None
        active = cooldown["active"]
    except (KeyError, TypeError, ValueError):
        return "cooldown-evidence-incomplete"
    if not 0 <= (now - checked).total_seconds() <= max_age * 60:
        return "cooldown-evidence-stale"
    if type(active) is not bool or active != (until is not None and checked < until):
        return "cooldown-evidence-conflicts"
    return "cooldown-active" if until is not None and now < until else ""


def devin_slots(runtime: dict, roster: dict, limit: float, cpu: float) -> int:
    live, config = runtime["live"], runtime["devinConfig"]
    if cpu >= finite(config["cpuPegPercent"]):
        return 0
    min_ram = finite(config["minFreeRamGB"], 0.01)
    free = finite(live["freeRamGB"])
    global_limit = min(finite(config[k]) for k in ("maxConcurrent", "hardCapAbsolute"))
    if cpu >= finite(config["cpuSoftCapPercent"]) or free < finite(config["minFreeRamForSoftCapGB"]):
        global_limit = min(global_limit, finite(config["softCap"]))
    if config["honorPoolTargetCap"] is True:
        global_limit = min(global_limit, finite(config["standingTargetDevin"]))
    return max(0, int(min(limit, global_limit - finite(live["devinHeadlessRuns"]),
                          finite(config["maxStartsPerTick"]), free // min_ram,
                          finite(config["perOwnerMax"]) - finite(roster["active"]["devin"]))))


def codex_slots(runtime: dict, limit: float, cpu: float) -> int:
    gate = runtime["codex"]["gateCodexDispatch"]
    if gate.get("exists") is False or cpu >= finite(gate["cpuPeg"]):
        return 0
    return max(0, int(min(limit, finite(gate["cap"]) - finite(runtime["live"]["codexExecRuns"]))))


def planning_capacity(runtime: dict, cooldown: dict, roster: dict, now: datetime, max_age: int) -> tuple[dict, dict]:
    limits = {agent: finite(roster["limits"][agent]) - finite(roster["active"][agent]) for agent in AGENTS}
    cpu = finite(runtime["live"]["cpuPercent"])
    if cpu > 100:
        raise ValueError("invalid-cpu-percent")
    available = dict.fromkeys(AGENTS, 0)
    holds = {}
    try:
        available["codex"] = codex_slots(runtime, limits["codex"], cpu)
    except (KeyError, TypeError, ValueError):
        holds["codex"] = "runtime-gate-evidence-incomplete"
    reason = cooldown_state(cooldown, now, max_age)
    if reason:
        holds["devin"] = reason
    else:
        try:
            available["devin"] = devin_slots(runtime, roster, limits["devin"], cpu)
        except (KeyError, TypeError, ValueError):
            holds["devin"] = "runtime-gate-evidence-incomplete"
    return available, holds


def plan_roles(runtime: dict, cooldown: dict, roster: dict, now: datetime, max_age: int) -> dict:
    seen = set()
    roles = roster["roles"]
    for role in roles:
        name, eligible = role["id"], role["eligible"]
        if not is_identifier(name) or name in seen or type(role["priority"]) is not int:
            raise ValueError("invalid-role")
        if (not isinstance(eligible, list) or not eligible or any(agent not in AGENTS for agent in eligible)
                or len(set(eligible)) != len(eligible)):
            raise ValueError("invalid-role-eligibility")
        seen.add(name)
    generated = datetime.strptime(runtime["generatedAtKst"], "%Y-%m-%d %H:%M:%S KST").replace(tzinfo=KST)
    fresh = 0 <= (now - generated).total_seconds() <= max_age * 60
    if fresh:
        available, holds = planning_capacity(runtime, cooldown, roster, now, max_age)
    else:
        available, holds = dict.fromkeys(AGENTS, 0), dict.fromkeys(AGENTS, "runtime-snapshot-stale")
    slots = available.copy()
    assignments = {}
    waiting = []
    eligibility = {row["id"]: row["eligible"] for row in roles}
    for role in sorted(roles, key=lambda row: (-row["priority"], len(row["eligible"]), row["id"])):
        selected = next((agent for agent in role["eligible"] if slots[agent] > 0), None)
        if selected is None:
            for identifier in reversed(assignments):
                assigned = assignments[identifier]
                alternate = next((agent for agent in eligibility[identifier] if slots[agent] > 0), None)
                if assigned in role["eligible"] and alternate is not None:
                    assignments[identifier] = alternate
                    slots[alternate] -= 1
                    slots[assigned] += 1
                    selected = assigned
                    break
        if selected is None:
            waiting.append(role["id"])
        else:
            assignments[role["id"]] = selected
            slots[selected] -= 1
    return {"status": "ADVISORY" if fresh else "STALE_INPUT", "available": available,
            "assignments": assignments, "waiting": waiting, "observedAt": generated.isoformat(), "holds": holds}


def review_html(report: dict) -> str:
    rows = []
    labels = {"ACTIVE": "등록된 현행", "SUPERSEDED": "폐기 이력", "HISTORY_ONLY": "역사 기록",
              "REVIEW_REQUIRED": "인간 검수 대기", "HOLD": "보류"}
    status_by_rule = {row["id"]: row["status"] for row in report["rules"]}
    outgoing = defaultdict(list)
    for edge in report["edges"]:
        outgoing[edge["from"]].append(f'{edge["to"]} ({labels[edge["status"]]})')
    for row in report["rules"]:
        ref = row["ref"]
        status = status_by_rule[row["id"]]
        rows.append(f'<tr><td class="{status}">{labels[status]}</td><th scope="row">{escape(row["id"])}</th>'
                    f'<td>{escape(row["value"])}</td><td>{escape(", ".join(outgoing[row["id"]])) or "—"}</td>'
                    f'<td>{escape(ref["source"])}:{ref["line"]}</td></tr>')
    return """<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>지침 대체 이력</title><style>
body{font:16px/1.5 system-ui;background:#f8fafc;color:#172538;margin:2rem auto;padding:0 1rem;max-width:70rem}
.wrap{overflow:auto}table{border-collapse:collapse;background:white;width:100%}
th,td{text-align:left;padding:.6rem;border:1px solid #d4dee6}
.ACTIVE{background:#c9efd9;color:#145c40}.SUPERSEDED{background:#eadcf5;color:#562877}
.REVIEW_REQUIRED{background:#fff0b8;color:#684600}.HOLD{background:#ffd5cb;color:#7a2315}
</style><h1>지침 대체 이력</h1><p>원본과 대체 규칙의 위치 및 검수 상태를 확인할 수 있습니다.</p>
<div class="wrap"><table><thead><tr><th>상태</th><th>규칙 ID</th><th>내용</th><th>대체 규칙 ID</th><th>근거</th></tr></thead><tbody>""" + "".join(rows) + "</tbody></table></div></html>"
