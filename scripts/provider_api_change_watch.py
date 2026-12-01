"""Collect source-linked Google and OpenAI API changes from public Markdown."""
import argparse
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from time import time_ns
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import HTTPRedirectHandler, Request, build_opener

from model_deprecation_check import API_SUBJECT, ROOT, confirmed_changes, source_impact
from provider_api_local_references import index_references, local_references


PUBLIC_DOCS = {
    "gemini_deprecations": "https://aistudio.google.com/docs/deprecations",
    "gemini_pricing": "https://aistudio.google.com/docs/pricing",
    "openai_deprecations": "https://developers.openai.com/api/docs/deprecations",
    "openai_pricing": "https://developers.openai.com/api/docs/pricing",
}
LIMIT_DOCS = {
    "gemini_rate_limits": "https://aistudio.google.com/docs/rate-limits",
    "openai_rate_limits": "https://developers.openai.com/api/docs/guides/rate-limits",
}
MAX_BYTES = 4_000_000
DATE_TEXT = r"[A-Za-z]+ \d{1,2}, \d{4}"
GOOGLE_REROUTE = re.compile(
    rf"Effective ({DATE_TEXT}), all API requests to `([^`]+)` will automatically "
    r"route to \[`([^`]+)`\]\([^ )]+\) and be billed at \[[^\]]+\]\([^ )]+\)",
    re.IGNORECASE,
)
GEMINI_FACTS = {
    "Input price": "pricing",
    "Output price": "pricing",
    "Context caching price": "pricing",
    "Grounding with Google Search": "limits",
}
RELEVANT_STATUS = {"deprecated", "read-only", "restricted access", "shut down"}


class CanonicalDocRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urljoin(req.full_url, newurl)
        if target.rstrip("/") != req.full_url.rstrip("/"):
            raise ValueError("unexpected official document redirect")
        return super().redirect_request(req, fp, code, msg, headers, target)


def read_documents(fixtures):
    docs = {}
    opener = build_opener(CanonicalDocRedirect())
    sources = {**PUBLIC_DOCS, **LIMIT_DOCS}
    if fixtures is not None and not any((fixtures / f"{name}.md").exists() for name in LIMIT_DOCS):
        sources = PUBLIC_DOCS
    for name, url in sources.items():
        if fixtures is None:
            request = Request(url, headers={"Accept": "text/markdown", "User-Agent": "AWX-provider-doc-watch/1"})
            with opener.open(request, timeout=15) as response:
                if response.status != 200 or response.headers.get_content_type() != "text/markdown":
                    raise ValueError("unexpected official document format")
                raw = response.read(MAX_BYTES + 1)
        else:
            path = (fixtures / f"{name}.md").resolve(strict=True)
            if path.parent != fixtures:
                raise ValueError("fixture resolves outside its directory")
            with path.open("rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("official document exceeded size limit")
        docs[name] = raw.decode("utf-8")
    return docs


def date_iso(value):
    for date_format in ("%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(value.strip("* "), date_format).date().isoformat()
        except ValueError:
            continue
    return None


def fact(doc, kind, subject, metric, value, *, effective=None, replacement=None, anchor=""):
    return {"confirmed": True, "provider": doc.split("_", 1)[0], "kind": kind,
            "source": (PUBLIC_DOCS | LIMIT_DOCS)[doc] + anchor, "subject": subject, "metric": metric,
            "value": value, "effective": effective, "replacement": replacement}


def sections(text, heading):
    return re.split(rf"(?m)^{heading} +", text)[1:]


def gemini_table(text):
    for row in re.split(r"(?m)^\s*---\s*$", text):
        cells = [" ".join(cell.split()) for cell in re.split(r"(?m)^ +\* ", row)[1:]]
        if cells:
            yield cells


def gemini_lifecycle(text):
    doc = "gemini_deprecations"
    reroutes = {}
    for section in sections(text, "##"):
        anchor = re.search(r'{% id="([a-z0-9.-]+)" %}', section.splitlines()[0])
        if not anchor:
            continue
        for effective, subject, replacement in GOOGLE_REROUTE.findall(" ".join(section.split())):
            for kind in ("pricing", "structure"):
                row = fact(doc, kind, subject, "alias reroute", replacement,
                           effective=date_iso(effective), replacement=replacement, anchor="#" + anchor[1])
                reroutes[(subject, kind)] = row
    retirements = {}
    for table in re.findall(r"(?s){% table %}(.*?){% /table %}", text):
        for cells in gemini_table(table):
            if len(cells) != 4:
                continue
            subject = cells[0].strip("`")
            effective = date_iso(cells[2])
            if not effective or not subject.startswith("gemini-") or not API_SUBJECT.fullmatch(subject):
                continue
            if (subject, "structure") not in reroutes:
                replacements = re.findall(r"`([^`]+)`", cells[3])
                replacement = replacements[0] if len(replacements) == 1 else None
                retirements[subject] = fact(doc, "retirement", subject, "shutdown", "scheduled",
                                             effective=effective, replacement=replacement)
    if not retirements or "Shutdown date" not in text:
        raise ValueError("Gemini deprecation table missing")
    return [*retirements.values(), *reroutes.values()]


def gemini_prices(text):
    doc = "gemini_pricing"
    rows = []
    for section in sections(text, "##"):
        anchor = re.search(r'{% id="(gemini-[a-z0-9.-]+)" %}', section.splitlines()[0])
        standard = re.search(r'(?s){% tab title="Standard" %}(.*?){% /tab %}', section)
        table = re.search(r"(?s){% table %}(.*?){% /table %}", standard[1] if standard else section)
        if not anchor or not table or "Free Tier" not in table[1] or "Paid Tier" not in table[1]:
            continue
        for cells in gemini_table(table[1]):
            if len(cells) != 3:
                continue
            label = cells[0].split("{%", 1)[0].strip()
            metric = next((key for key in GEMINI_FACTS if label.startswith(key)), None)
            if metric:
                values = [re.sub(r"{%.*?%}|\[([^\]]+)\]\([^)]+\)", r"\1", value) for value in cells[1:]]
                value = [" ".join(cell.split()) for cell in values]
                rows.append(fact(doc, GEMINI_FACTS[metric], anchor[1], metric, value, anchor="#" + anchor[1]))
    if not rows:
        raise ValueError("Gemini standard pricing table missing")
    return rows


def pipe_rows(text):
    for line in text.splitlines():
        if line.startswith("|") and line.endswith("|"):
            yield [" ".join(cell.split()) for cell in line[1:-1].split("|")]


def usage_limit_table(doc, section, header, subject, metric, anchor, suffix):
    table = re.search(r"(?m)(?:^\|[^\r\n]+\|\r?\n?)+", section)
    rows = pipe_rows(table[0] if table else "")
    if next(rows, None) != header:
        raise ValueError(f"{doc} public limit table missing")
    divider = next(rows, [])
    if len(divider) != len(header) or not all(re.fullmatch(r":?-{2,}:?", cell) for cell in divider):
        raise ValueError(f"{doc} invalid public limit table")
    limits = {}
    for row in rows:
        tier = row[0].strip("* ")
        value = row[-1]
        amount = re.fullmatch(r"\$([0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)" + re.escape(suffix), value)
        if (len(row) != len(header) or not re.fullmatch(r"[A-Za-z0-9 -]+", tier)
                or tier in limits or (value != "N/A" and amount is None)):
            raise ValueError(f"{doc} invalid public limit row")
        limits[tier] = f"${int(amount[1].replace(',', '')):,}" if amount else value
    if "Free" not in limits or len(limits) < 2:
        raise ValueError(f"{doc} incomplete public limit table")
    return fact(doc, "limits", subject, metric, limits, anchor=anchor)


def public_usage_limits(docs):
    if not LIMIT_DOCS.keys() & docs.keys():
        return []
    if not LIMIT_DOCS.keys() <= docs.keys():
        raise ValueError("both public rate-limit documents are required")
    gemini = next((section for section in sections(docs["gemini_rate_limits"], "###")
                   if section.startswith("Spend-based rate limits ")), "")
    openai = next((section for section in sections(docs["openai_rate_limits"], "##")
                   if section.splitlines()[0].strip() == "Usage tiers"), "")
    return [
        usage_limit_table("gemini_rate_limits", gemini, ["Usage tier", "Spend rate limit (per 10 minutes)"],
                          "generativelanguage.googleapis.com", "Published spend limit per 10 minutes",
                          "#spend-rate-limits", ""),
        usage_limit_table("openai_rate_limits", openai, ["Tier", "Qualification", "Usage limits"],
                          "api.openai.com", "Published monthly usage limit", "#usage-tiers", " / month"),
    ]


def openai_lifecycle(text):
    doc = "openai_deprecations"
    records = []
    for section in sections(text, "##"):
        heading = section.splitlines()[0].strip()
        if heading not in {"Upcoming deprecations", "Feature and endpoint deprecations", "Past deprecations"}:
            continue
        structure = heading == "Feature and endpoint deprecations"
        for cells in pipe_rows(section):
            if len(cells) not in (4, 5) or not (effective := date_iso(cells[0])):
                continue
            status = cells[2].lower() if len(cells) == 5 else "shut down"
            if status not in RELEVANT_STATUS:
                continue
            replacements = re.findall(r"`([^`]+)`", cells[-2])
            replacement = replacements[0] if len(replacements) == 1 and API_SUBJECT.fullmatch(replacements[0]) else None
            for subject in re.findall(r"`([^`]+)`", cells[1]):
                if API_SUBJECT.fullmatch(subject) and (subject.startswith("/v") if structure else "-" in subject):
                    records.append(fact(doc, "structure" if structure else "retirement", subject,
                                        "shutdown", status if structure else "scheduled",
                                        effective=effective, replacement=replacement))
    if not records or "Affected model" not in text:
        raise ValueError("OpenAI deprecation table missing")
    return records


def openai_prices(text):
    standard = next((section for section in sections(text, "###")
                     if section.splitlines()[0].strip() == "Standard pricing data"), "")
    rows = []
    columns = []
    for cells in pipe_rows(standard):
        if cells[0] == "Model":
            columns = cells[1:]
        elif columns and len(cells) == len(columns) + 1 and API_SUBJECT.fullmatch(cells[0]):
            amounts = cells[1:]
            if all(re.fullmatch(r"(?:\$[0-9.,]+|[-–—])", amount) for amount in amounts):
                rows.append(fact("openai_pricing", "pricing", cells[0], "standard USD/1M tokens",
                                 dict(zip(columns, amounts))))
    if not rows:
        raise ValueError("OpenAI standard pricing table missing")
    return rows


def normalized_facts(docs):
    return [*gemini_lifecycle(docs["gemini_deprecations"]), *gemini_prices(docs["gemini_pricing"]),
            *openai_lifecycle(docs["openai_deprecations"]), *openai_prices(docs["openai_pricing"]),
            *public_usage_limits(docs)]


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def correlate(root, observations, prior, references):
    changed = {}
    for row in observations:
        key = canonical_json([row[name] for name in ("provider", "kind", "subject", "metric")])
        comparable = {name: row[name] for name in ("value", "effective", "replacement")}
        current = canonical_json(comparable)
        previous, revision = prior.get(key, (None, 0))
        existing = changed.get(key)
        if existing:
            existing_date = existing[1]["effective"]
            new_date = row["effective"]
            if existing_date and new_date and existing_date != new_date:
                if existing_date > new_date:
                    continue
            elif existing[0] != current:
                raise ValueError("ambiguous official observations")
        changed[key] = (current, row, previous, revision + (previous != current))

    candidates = [key for key, (current, row, previous, _) in changed.items()
                  if row["effective"] or (previous is not None and previous != current)]
    candidate_facts = [changed[key][1] for key in candidates]
    impact_fields = ("provider", "kind", "subject", "effective", "replacement")
    indexed = {tuple(row[name] for name in impact_fields): row
               for row in source_impact(root, candidate_facts)}
    for key in candidates:
        current, row, previous, revision = changed[key]
        match = indexed.get(tuple(row[name] for name in impact_fields))
        local = local_references(row, references)
        if match or local:
            if match is None:
                match, = confirmed_changes([row])
            identity = [key, current] if row["effective"] else [key, revision, current]
            alert_id = hashlib.sha256(canonical_json(identity).encode("utf-8")).hexdigest()
            yield {**match, "id": alert_id, "metric": row["metric"], "value": row["value"],
                   "localReferences": local,
                   "previous": json.loads(previous)["value"] if previous is not None else None}
    prior.update({key: (current, revision) for key, (current, _, _, revision) in changed.items()})


def list_alerts(state):
    with closing(sqlite3.connect(state.as_uri() + "?mode=ro", uri=True)) as conn:
        return [json.loads(payload) for payload, in conn.execute("SELECT payload FROM alerts ORDER BY rowid")]


def additional_reference_alerts(conn, alert):
    if not alert["effective"] or not alert["localReferences"]:
        return
    original, = conn.execute("SELECT payload FROM alerts WHERE id = ?", (alert["id"],)).fetchone()
    known_files = {item["file"] for item in json.loads(original).get("localReferences", ())}
    new_files = {}
    for item in alert["localReferences"]:
        if item["file"] not in known_files:
            new_files.setdefault(item["file"], []).append(item)
    for file, references in new_files.items():
        identity = canonical_json([alert["id"], "new-local-reference", file])
        alert_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        yield {**alert, "id": alert_id, "reason": "new-local-reference",
               "locations": [], "localReferences": references}


def insert_alert(conn, alert):
    return conn.execute("INSERT OR IGNORE INTO alerts VALUES (?, ?)",
                        (alert["id"], canonical_json(alert))).rowcount


def compact_value(value):
    encoded = value if isinstance(value, str) else canonical_json(value)
    cleaned = " ".join(encoded.split())
    return cleaned if len(cleaned) <= 120 else cleaned[:117] + "..."


def summary_lines(alerts):
    groups = {}
    for alert in alerts:
        key = tuple(alert[field] for field in ("provider", "subject", "effective", "replacement", "source"))
        groups.setdefault(key, []).append(alert)

    def priority(group):
        _, rows = group
        kinds = {row["kind"] for row in rows}
        return (
            not any(row["locations"] for row in rows),
            not bool(kinds & {"retirement", "structure"}),
            "pricing" not in kinds,
        )

    for (provider, subject, effective, replacement, source), rows in sorted(groups.items(), key=priority)[:12]:
        kinds = "/".join(dict.fromkeys(row["kind"] for row in rows))
        label = f"{provider} {subject} [{kinds}]"
        if effective:
            label += f" effective {effective}"
        if replacement:
            label += f" -> {replacement}"
        details = []
        for row in rows[:3]:
            change = compact_value(row["value"])
            if row["previous"] is not None:
                change = f"{compact_value(row['previous'])} -> {change}"
            details.append(f"{compact_value(row['metric'])}: {change}")
        sections = [label, ", ".join(dict.fromkeys(details))]
        if all(row.get("reason") == "new-local-reference" for row in rows):
            sections.append("New local reference to a known change")
        if len(rows) > 3:
            sections.append(f"{len(rows) - 3} more change records in local outbox")
        for heading, field in (("Code", "locations"), ("Docs/config/memory", "localReferences")):
            locations = dict.fromkeys(
                f"{item['file']}:{item['line']}" if item.get("line") else item["file"]
                for row in rows for item in row[field]
            )
            if locations:
                sections.append(f"{heading} ({len(locations)}): " + ", ".join(list(locations)[:2]))
        sections.extend(dict.fromkeys(row["action"] for row in rows))
        sections.append(source)
        yield " | ".join(sections)
    if len(groups) > 12:
        yield f"{len(groups) - 12} more change groups in local outbox (--list-alerts)."


def record(root, state, observations, *, mode="replay", started_ns=None, references=None):
    if started_ns is None:
        started_ns = time_ns()
    with closing(sqlite3.connect(state, timeout=30)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE IF NOT EXISTS scan (id INTEGER PRIMARY KEY, mode TEXT NOT NULL, started_ns INTEGER NOT NULL)")
        previous_scan = conn.execute("SELECT mode, started_ns FROM scan WHERE id = 1").fetchone()
        if previous_scan is not None:
            previous_mode, previous_start = previous_scan
            if mode != previous_mode:
                raise ValueError("live scans and replays require separate state files")
            if started_ns < previous_start:
                raise ValueError("a newer scan has already updated this state")
        conn.execute("CREATE TABLE IF NOT EXISTS facts (key TEXT PRIMARY KEY, value TEXT NOT NULL, revision INTEGER NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS alerts (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        prior = {key: (value, revision) for key, value, revision in conn.execute("SELECT key, value, revision FROM facts")}
        alerts = []
        for alert in correlate(root, observations, prior, references or {}):
            if insert_alert(conn, alert):
                alerts.append(alert)
            else:
                for related in additional_reference_alerts(conn, alert):
                    if insert_alert(conn, related):
                        alerts.append(related)
        conn.executemany("INSERT OR REPLACE INTO facts VALUES (?, ?, ?)",
                         ((key, value, revision) for key, (value, revision) in prior.items()))
        conn.execute("INSERT OR REPLACE INTO scan VALUES (1, ?, ?)", (mode, started_ns))
        return alerts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, type=Path, help="SQLite path in the workspace var directory")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fixtures", type=Path, help="replay saved official Markdown pages")
    mode.add_argument("--list-alerts", action="store_true", help="read previously recorded local signals")
    parser.add_argument("--summary", action="store_true", help="print a short summary of newly recorded changes")
    args = parser.parse_args(argv)
    if args.list_alerts and args.summary:
        parser.error("--summary requires a scan")
    state = args.state.resolve()
    if not state.is_relative_to(ROOT / "var") or state.suffix != ".sqlite3":
        parser.error("state must be a .sqlite3 file in the workspace var directory")
    try:
        if args.list_alerts:
            if not state.is_file():
                raise ValueError("watch state is missing")
            result = {"status": "ok", "alerts": list_alerts(state)}
        else:
            fixtures = args.fixtures.resolve(strict=True) if args.fixtures else None
            if fixtures is not None and not fixtures.is_relative_to(ROOT):
                raise ValueError("fixture directory must be in the workspace")
            mode = "replay" if fixtures else "live"
            started_ns = time_ns()
            observations = normalized_facts(read_documents(fixtures))
            coverage, references = index_references(ROOT)
            result = {"status": "ok", "mode": mode, "facts": len(observations),
                      "reconciliation": {"coverage": coverage},
                      "alerts": record(ROOT, state, observations, mode=mode, started_ns=started_ns,
                                       references=references)}
    except HTTPError as error:
        blocked = error.code in (401, 403, 429)
        print(canonical_json({"status": "blocked" if blocked else "error", "http": error.code}))
        return 3 if blocked else 2
    except (URLError, OSError, sqlite3.Error, ValueError) as error:
        print(canonical_json({"status": "error", "reason": type(error).__name__,
                              "detail": str(error) if type(error) is ValueError else None}))
        return 2
    if args.summary:
        for line in summary_lines(result["alerts"]):
            print(line)
    else:
        print(canonical_json(result))
    return 0
