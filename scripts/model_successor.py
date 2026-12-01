"""Resolve evidence-gated OpenAI role defaults for new sessions."""

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import tomllib

if __package__:
    from .swe21_vibe_eval_bench import INPUT_SCHEMA, compare
else:
    from swe21_vibe_eval_bench import INPUT_SCHEMA, compare

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "gpt-6.2-sol"
SCHEMA = "awx.model-successor.v1"
ROLES = {"codex": "CODEX_CHATGPT_PLAN", "oauth": "CHATGPT_OAUTH_PLAN"}
CHECKS = ("reasoning", "coding", "regression", "tools", "recovery", "collaboration")
COUNTS = ("elapsedMs", "inputTokens", "outputTokens", "toolCalls",
          "calls", "credits", "errors", "toolSuccesses")
ROLLBACK = {"model_not_found", "model_mismatch", "protocol_mismatch", "verification_failed"}
MAX_BYTES = 2 * 1024 * 1024
OAUTH_CLASSES = (
    "com/example/lms/llm/ChatGptOAuthRegistration.class",
    "com/example/lms/llm/OpenAiEndpointCompatibility.class",
    "ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.class",
)


def unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate_key")
        result[key] = value
    return result


def read_object(path):
    try:
        if path.is_symlink():
            return {}
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) <= MAX_BYTES:
            value = json.loads(raw, object_pairs_hook=unique_object)
            if isinstance(value, dict):
                return value
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def slug(value):
    return isinstance(value, str) and re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,95}", value) is not None


def hex_value(value, size):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{%d}" % size, value) is not None


def fresh(value, now, days):
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return now - timedelta(days=days) <= stamp <= now + timedelta(minutes=5)
    except (AttributeError, TypeError, ValueError):
        return False


def discover(catalog, active, now):
    """Use the provider's explicit upgrade relationship. Order and names are immaterial."""
    if not fresh(catalog.get("fetched_at"), now, 7) or not isinstance(catalog.get("models"), list):
        return None
    rows = {}
    for row in catalog["models"]:
        if not isinstance(row, dict) or not slug(row.get("slug")):
            continue
        model = row["slug"]
        if model in rows:
            return None
        rows[model] = row
    upgrade = rows.get(active, {}).get("upgrade")
    candidate = upgrade.get("model") if isinstance(upgrade, dict) else None
    if not slug(candidate) or candidate == active:
        return None
    row = rows.get(candidate, {})
    if row.get("visibility") != "list" or row.get("available_access_programs"):
        return None
    next_upgrade = row.get("upgrade")
    if isinstance(next_upgrade, dict) and next_upgrade.get("model") == active:
        return None
    return candidate


def listed(catalog, model, now):
    rows = catalog.get("models")
    if not isinstance(rows, list) or not fresh(catalog.get("fetched_at"), now, 7):
        return False
    matches = [row for row in rows if isinstance(row, dict) and row.get("slug") == model]
    return (len(matches) == 1 and matches[0].get("visibility") == "list"
            and not matches[0].get("available_access_programs"))


def contract_hash(root, role):
    paths = {
        "codex": ("scripts/model_successor.py", "scripts/agy_codex_sol.py"),
        "oauth": (
            "main/java/com/example/lms/llm/ChatGptOAuthRegistration.java",
            "main/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.java",
            "main/java/com/example/lms/llm/OpenAiEndpointCompatibility.java",
        ),
    }
    try:
        values = [(name, hashlib.sha256((root / name).read_bytes()).hexdigest()) for name in paths[role]]
        return digest(values)
    except OSError:
        return None


def oauth_runtime_hash(root):
    try:
        hashes = [hashlib.sha256((root / "build/classes/java/main" / path).read_bytes()).hexdigest()
                  for path in OAUTH_CLASSES]
        return hashlib.sha256("".join(hashes).encode("ascii")).hexdigest()
    except OSError:
        return None


def account_context(root, codex_home, role, now):
    if role == "codex":
        # Store metadata only. A replacement or refresh invalidates this binding.
        try:
            path = codex_home / "auth.json"
            if path.is_symlink() or not path.is_file():
                return None, ()
            stat = path.stat()
            return digest([str(path.resolve()), stat.st_ino, stat.st_size, stat.st_mtime_ns]), ()
        except OSError:
            return None, ()
    catalog = read_object(root / "data/agent-handoff/chatgpt-oauth/models.json")
    binding = catalog.get("catalog_account_fingerprint")
    models = catalog.get("models")
    if (catalog.get("schemaVersion") != "awx.chatgpt-oauth-models.v1" or catalog.get("status") != "synced"
            or not hex_value(binding, 12) or not isinstance(models, list)
            or not fresh(catalog.get("catalog_fetched_at"), now, 7)):
        return None, ()
    return binding, tuple(model for model in models if slug(model))


def evidence_result(receipt, role, baseline, candidate, binding, contract, now):
    expected = {"schemaVersion": SCHEMA, "role": role, "baseline": baseline, "candidate": candidate,
                "accountBinding": binding, "contractSha256": contract, "billingSource": ROLES[role]}
    if receipt.get("sourceKind") != "live" or any(receipt.get(key) != value for key, value in expected.items()):
        return "evidence_unbound", None
    if not fresh(receipt.get("observedAtUtc"), now, 7) or not hex_value(receipt.get("suiteSha256"), 64):
        return "evidence_stale", None
    if type(receipt.get("paidCalls")) is not int or receipt["paidCalls"] != 0:
        return "billing_unverified", None
    rows = receipt.get("rows")
    if not isinstance(rows, list) or not 6 <= len(rows) <= 100:
        return "paired_evidence_missing", None
    for row in rows:
        if not isinstance(row, dict) or row.get("arm") not in ("before", "after"):
            return "paired_evidence_invalid", None
        if row.get("httpStatus") in (401, 403, 429):
            return "provider_stop", None
        expected_model = baseline if row["arm"] == "before" else candidate
        if row.get("httpStatus") != 200 or row.get("observedModel") != expected_model or row.get("completed") is not True:
            return "execution_unverified", None
        if row.get("compatibility") != "pass":
            return "compatibility_failed", None
        if (not all(type(row.get(key)) is int and row[key] >= 0 for key in COUNTS)
                or row["calls"] < 1 or row["errors"] > row["calls"]
                or row["toolSuccesses"] > row["toolCalls"]):
            return "measurements_missing", None
        if not all(type(row.get(key)) is int and 75 <= row[key] <= 100 for key in CHECKS):
            return "quality_unverified", None
        if not hex_value(row.get("inputSha256"), 64) or not hex_value(row.get("conditionsSha256"), 64):
            return "conditions_unverified", None
    return compare_quality(rows)


def compare_quality(rows):
    try:
        report = compare({"schemaVersion": INPUT_SCHEMA, "sourceKind": "live", "rows": rows})
    except ValueError:
        return "paired_evidence_invalid", None
    if report["duplicateCases"] or report["unmatchedCases"] or report["matchedCases"] < 3:
        return "paired_evidence_invalid", None
    before = {row["caseId"]: row for row in rows if row["arm"] == "before"}
    after = {row["caseId"]: row for row in rows if row["arm"] == "after"}
    if len({row["inputSha256"] for row in before.values()}) < 3:
        return "paired_evidence_invalid", None
    for case, prior in before.items():
        new = after[case]
        if any(prior[key] != new[key] for key in ("inputSha256", "conditionsSha256")):
            return "conditions_mismatch", None
        if any(new[key] < prior[key] for key in CHECKS) or new["regression"] != 100:
            return "quality_regression", None
        if new["errors"] or new["toolSuccesses"] != new["toolCalls"]:
            return "stability_regression", None
    latency = report["metrics"]["elapsedMs"]
    if latency["afterP95"] > 1.2 * latency["beforeP95"] or (latency["changePct"] or 0) > 20:
        return "latency_regression", None
    totals = {key: {"before": sum(r[key] for r in before.values()), "after": sum(r[key] for r in after.values())}
              for key in (*COUNTS, *CHECKS)}
    if any(totals[key]["after"] > totals[key]["before"] for key in ("credits", "calls")):
        return "usage_regression", None
    if totals["toolSuccesses"]["after"] == 0:
        return "tools_unverified", None
    if not all(totals[key][arm] > 0 for key in ("inputTokens", "outputTokens") for arm in ("before", "after")):
        return "measurements_missing", None
    return "verified", {**report, "totals": totals}


def state_file(root):
    return root / "var/model-successor.json"


def write_state(path, state):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as stream:
            temporary = Path(stream.name)
            json.dump(state, stream, sort_keys=True, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def role_state(state, role, binding, contract):
    entry = state.get(role)
    if (state.get("schemaVersion") == SCHEMA and isinstance(entry, dict)
            and entry.get("accountBinding") == binding and entry.get("contractSha256") == contract
            and slug(entry.get("active")) and slug(entry.get("previous"))
            and (entry["active"] == BASELINE or hex_value(entry.get("generation"), 64))):
        return entry
    return {}


def reconcile(entry, role, catalog, models, evidence, health, binding, contract, now, runtime=None):
    active = entry.get("active", BASELINE)
    if entry.get("generation") and role == "oauth" and active not in models:
        return rollback(entry, "account_model_unavailable")
    if (entry.get("generation") and role == "codex" and fresh(catalog.get("fetched_at"), now, 7)
            and not listed(catalog, active, now)):
        return rollback(entry, "account_model_unavailable")
    if entry.get("generation") and entry["generation"] == health.get("generation"):
        # Only a receipt for this rollout and its exact surface may revoke it.
        if (health.get("schemaVersion") == SCHEMA and health.get("role") == role
                and health.get("accountBinding") == binding and health.get("contractSha256") == contract
                and health.get("requestedModel") == active and fresh(health.get("observedAtUtc"), now, 7)
                and isinstance(health.get("failure"), str) and health["failure"] in ROLLBACK):
            return rollback(entry, health["failure"])
    candidate = discover(catalog, active, now)
    if candidate is None:
        return entry, "no_declared_successor"
    rejects = entry.get("rejected", [])
    if candidate in rejects:
        return entry, "successor_quarantined"
    if role == "oauth" and candidate not in models:
        return entry, "account_model_unavailable"
    if role == "oauth" and (runtime is None or evidence.get("runtimeSha256") != runtime):
        return entry, "runtime_unverified"
    result, report = evidence_result(evidence, role, active, candidate, binding, contract, now)
    if result != "verified":
        return entry, result
    seal = digest([role, active, candidate, binding, contract, evidence["suiteSha256"]])
    history = entry.get("history", [])
    if active != BASELINE:
        keys = ("active", "previous", "generation", "verifiedAtUtc", "comparison", "runtimeSha256")
        history = [{key: entry[key] for key in keys if key in entry}, *history[:7]]
    return {"active": candidate, "previous": active, "generation": seal, "history": history,
            "rejected": rejects, "runtimeSha256": runtime,
            "accountBinding": binding, "contractSha256": contract,
            "verifiedAtUtc": evidence["observedAtUtc"], "comparison": report}, "promoted"


def rollback(entry, reason):
    history = entry.get("history", [])
    fallback = history[0] if history else {"active": BASELINE, "previous": BASELINE, "generation": None}
    rejected = [entry["active"], *entry.get("rejected", [])][:32]
    return {**entry, **fallback, "history": history[1:],
            "rejected": rejected, "rolledBackGeneration": entry["generation"],
            "reason": reason}, "rolled_back"


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def cycle(root, home, now):
    catalog = read_object(home / "models_cache.json")
    path = state_file(root)
    var = path.parent
    var.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(var / "model-successor-lock.sqlite3", timeout=2)) as lock, lock:
        lock.execute("BEGIN IMMEDIATE")
        original = read_object(path)
        state = {**original, "schemaVersion": SCHEMA}
        observations = {}
        for role in ROLES:
            binding, models = account_context(root, home, role, now)
            contract = contract_hash(root, role)
            if binding is None or contract is None:
                observations[role] = "account_or_contract_unverified"
                continue
            entry = role_state(state, role, binding, contract)
            evidence = read_object(var / f"model-successor-{role}-evidence.json")
            health = read_object(var / f"model-successor-{role}-health.json")
            next_entry, observations[role] = reconcile(
                entry, role, catalog, models, evidence, health, binding, contract, now,
                runtime=oauth_runtime_hash(root) if role == "oauth" else None)
            if next_entry != entry:
                state[role] = next_entry
        if state != original and any(role in state for role in ROLES):
            write_state(path, state)
        return observations


def automatic_codex_config(root, home, profile=None):
    """Automatic picks stay on the normal Codex OAuth route and standard service tier."""
    paths = [home / "config.toml", root / ".codex/config.toml"]
    if profile:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", profile):
            return False
        paths.append(home / f"{profile}.config.toml")
    for path in paths:
        if not path.is_file():
            continue
        try:
            with path.open("rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                return False
            cfg = tomllib.loads(raw.decode("utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            return False
        providers = cfg.get("model_providers", {})
        if (not isinstance(providers, dict) or (profile and cfg.get("profiles"))
                or cfg.get("model", BASELINE) != BASELINE
                or cfg.get("model_provider", "openai") != "openai"
                or cfg.get("forced_login_method", "chatgpt") != "chatgpt"
                or providers.get("openai") or cfg.get("chatgpt_base_url")
                or cfg.get("openai_base_url") or cfg.get("model_catalog_json")
                or cfg.get("service_tier", "default") not in ("default", "standard")):
            return False
    return not any(key in os.environ for key in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "CODEX_API_KEY"))


def selected_codex(root=ROOT, home=None, now=None, profile=None):
    home = home or codex_home()
    now = now or datetime.now(timezone.utc)
    state = read_object(state_file(root))
    if "codex" not in state:
        return BASELINE
    if not automatic_codex_config(root, home, profile):
        return BASELINE
    binding, _ = account_context(root, home, "codex", now)
    contract = contract_hash(root, "codex")
    if binding is None or contract is None:
        return BASELINE
    entry = role_state(state, "codex", binding, contract)
    active = entry.get("active", BASELINE)
    catalog = read_object(home / "models_cache.json")
    if fresh(entry.get("verifiedAtUtc"), now, 7) and listed(catalog, active, now):
        return active
    return BASELINE


def launch_codex_default(root=ROOT, profile=None):
    home, now = codex_home(), datetime.now(timezone.utc)
    try:
        state = state_file(root)
        if state.is_file() or discover(read_object(home / "models_cache.json"), BASELINE, now):
            cycle(root, home, now)
        return selected_codex(root, home, now, profile)
    except (OSError, sqlite3.Error, ValueError):
        return BASELINE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("cycle", "select-codex", "launch-codex"))
    parser.add_argument("--profile")
    args = parser.parse_args()
    try:
        if args.command == "cycle":
            print(json.dumps(cycle(ROOT, codex_home(), datetime.now(timezone.utc)), sort_keys=True))
        elif args.command == "launch-codex":
            print(launch_codex_default(profile=args.profile))
        else:
            print(selected_codex(profile=args.profile))
        return 0
    except (OSError, sqlite3.Error, ValueError):
        print('{"status":"successor_state_unavailable"}', file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
