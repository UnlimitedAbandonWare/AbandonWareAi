"""Read reviewed night-pool practices for existing development entry points."""

import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import stat
import sys

KST = dt.timezone(dt.timedelta(hours=9))
REPO = Path(r"C:\AbandonWare\demo-1\demo-1\src")
POOL = Path(r"D:\auto\auto-reinforce\data\learning-pool")
LIMIT = 64 * 1024
PRACTICES = {
    "focused-verification": ("Run the narrow failing check first and retain its exit status for the paired rerun.",
                             r"\b(?:tests?|testing|checks?|fail(?:ed|ing|ure)?|regressions?)\b|검사|실패|회귀|검증",
                             ("codexFailures", "codexCalls", "codexSessions")),
    "reuse-source-reads": ("Reuse the last unchanged source slice before repeating the same read.",
                           r"\b(?:search|source|reads?|reading)\b|검색|소스|탐색|조회",
                           ("agyRepeatedReads", "agyReads", "agySessions")),
    "bound-delegation": ("Bind each delegated lane to one checks list and retain the original receipt ID.",
                         r"\b(?:devin|sol|delegat(?:e|ion)|agents?|handoff)\b|위임|에이전트|배정|인계",
                         ("codexDelegations", "codexCalls", "codexSessions")),
    "classify-tool-failure": ("Classify tool errors before retrying and verify the exact failing stage.",
                              r"\b(?:retry|errors?|timeouts?)\b|재시도|오류|시간\s*초과",
                              ("agyErrors", "agyCalls", "agySessions")),
}


def _read(path):
    try:
        for entry in (path, *path.parents):
            info = entry.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                return {}
        if not path.is_file():
            return {}
        with path.open("rb") as stream:
            data = stream.read(LIMIT + 1)
        value = json.loads(data.decode("utf-8-sig")) if len(data) <= LIMIT else None
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _kst(value):
    try:
        instant = dt.datetime.fromisoformat(value)
        return instant.astimezone(KST) if instant.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


def _counts(value):
    return (isinstance(value, list) and len(value) == 3
            and all(type(n) is int and 0 <= n <= 1_000_000 for n in value))


def _effect(row, report, pool, now, checked):
    before = row.get("before")
    if not _counts(before) or not (3 <= before[0] <= before[1] and before[1] >= 5 and before[2] >= 2):
        return None
    baselines = report.get("baselines")
    expected = {field: row.get(field) for field in ("commit", "before", "sampledAt")}
    if not isinstance(baselines, dict) or baselines.get(row["rule"]) != expected:
        return None
    after = row.get("after")
    if after == "pending-next-session":
        return "reviewed trial" if now.date() == checked.date() else None
    if not isinstance(after, dict) or after.get("outcome") != "lower":
        return None
    counts = after.get("counts")
    compared = _kst(after.get("checkedAt"))
    sampled = _kst(row.get("sampledAt"))
    if (after.get("commit") != row["commit"]
            or not sampled or not compared or not sampled < checked <= compared <= now
            or sampled.date() >= compared.date() or (sampled.hour, sampled.minute) != (17, 30)
            or (compared.hour, compared.minute) != (17, 30)
            or not _counts(counts) or counts[1:] != before[1:] or counts[0] >= before[0]):
        return None
    receipt = _read(pool / "nightly-reports" / f"comparison-{row['rule']}.json")
    sample = receipt.get("sample")
    if (receipt.get("baseline") != {**expected, "checkedAt": row.get("checkedAt")}
            or receipt.get("comparison") != after or not isinstance(sample, dict)
            or sample.get("commit") != row["commit"]):
        return None
    observations = sample.get("counts")
    if _kst(sample.get("sampledBucket")) != compared or not isinstance(observations, dict):
        return None
    sample_sha = hashlib.sha256(json.dumps(observations, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if sample.get("sha256") != sample_sha or after.get("sampleSha256") != sample_sha:
        return None
    measured = [observations.get(key, 0) for key in PRACTICES[row["rule"]][2]]
    return "observed lower repeat or failure count" if _counts(measured) and measured == counts else None


def recall(root, *, context=None, now=None, pool=POOL):
    """Return at most one fixed advisory string and its local night reference."""
    try:
        if not Path(root).resolve().is_relative_to(REPO.resolve()):
            return None
    except (OSError, RuntimeError):
        return None
    now = (now or dt.datetime.now(KST)).astimezone(KST)
    memory = _read(pool / "engineering-memory.json")
    rows = memory.get("rules")
    if memory.get("schema") != 1 or not isinstance(rows, list) or len(rows) > len(PRACTICES):
        return None
    choices = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("rule"), str):
            continue
        rule = row["rule"]
        practice = PRACTICES.get(rule)
        if (not practice or row.get("practice") != practice[0]
                or row.get("scope") != "development-workflow" or row.get("source") != "owner-session-aggregates"
                or row.get("verification") != "pattern-reviewed"
                or not isinstance(row.get("commit"), str) or not re.fullmatch(r"[a-f0-9]{40,64}", row["commit"])):
            continue
        if context is not None and not re.search(practice[1], context[:2000], re.IGNORECASE):
            continue
        checked = _kst(row.get("checkedAt"))
        if not checked or checked.hour < 6 or not dt.timedelta(0) <= now - checked <= dt.timedelta(days=7):
            continue
        night = (checked.date() - dt.timedelta(days=checked.hour < 23)).isoformat()
        report = _read(pool / "nightly-reports" / f"{night}.json")
        rules = report.get("rules")
        if (report.get("night") != night or report.get("asOf") != row["checkedAt"]
                or type(report.get("verified")) is not int or report["verified"] < 1
                or not isinstance(rules, list) or rule not in rules):
            continue
        effect = _effect(row, report, pool, now, checked)
        if effect:
            choices.append((effect != "reviewed trial", checked, rule, night, effect))
    if choices:
        _, _, rule, night, effect = max(choices)
        return f"Night learning ({night}, {rule}, {effect}) — {PRACTICES[rule][0]}"
    return None


def hook(event, **kwargs):
    if not isinstance(event, dict):
        return {}
    root, prompt = event.get("cwd"), event.get("prompt")
    if not isinstance(root, str) or not isinstance(prompt, str) or not prompt.strip():
        return {}
    advice = recall(root, context=prompt, **kwargs)
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": advice}} if advice else {}


if __name__ == "__main__":
    try:
        incoming = sys.stdin.buffer.read(LIMIT + 1)
        event = json.loads(incoming) if len(incoming) <= LIMIT else None
    except (ValueError, OSError, RecursionError):
        event = None
    print(json.dumps(hook(event)))
