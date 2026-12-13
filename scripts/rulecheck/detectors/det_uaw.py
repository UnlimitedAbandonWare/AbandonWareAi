"""Advisory in Rulecheck. Run python -B -m scripts.rulecheck.detectors.det_uaw for a worktree audit."""
import json
import os
from pathlib import Path
import re
import sys

from scripts import gptpro_pack_active_legacy as pack
from scripts.rulecheck import catalog

ROOT = Path(__file__).resolve().parents[3]
if __name__ == "__main__":
    # The Rulecheck runner normally supplies this import path.
    sys.path.insert(0, str(ROOT / "scripts/rulecheck"))
from collection import safe_path
CATALOG = "scripts/rulecheck/rules_catalog.yaml"
COMMAND = "python -B -m scripts.rulecheck.detectors.det_uaw"
ANCHOR = re.compile(r"\[uaw:([a-z0-9-]+)\]")
# Meanings follow rule IDs, so moving a citation together with its text is valid.
TERMS = {
    "NOVA-TANH-DELTA-PROJECTION": ("Math.tanh",),
    "NOVA-BODE-CLAMP": ("BodeClamp",),
    "NOVA-MAX-ADJUSTMENT-GUARD": ("maxAdjustment",),
    "NOVA-TWPM-P-BOUNDS": ("TWPM",),
    "NOVA-CVAR-LAMBDA-CONFIG": ("lambdaCvar",),
    "NOVA-WHITENING-FAILSOFT": ("Whitening",),
    "NOVA-DPP-SHINGLE-DIVERSITY": ("DppDiversityReranker",),
    "GUARD-SAFETY-GATES-BOUNDARY": ("PIISanitizer", "CitationGate", "DomainWhitelist", "FinalSigmoidGate"),
    "GUARD-RERANK-FAIL-SOFT": ("재랭커", "기존 문서"),
    "GUARD-MLA-MASKED-META": ("MLA", "마스킹"),
    "GUARD-CITATION-CONFIGURABLE": ("CitationGate",),
    "GUARD-SIGMOID-PUBLIC-POLICY": ("FinalSigmoidGate",),
    "CONF-PROVIDER-GUARD-CONFIG": ("ProviderGuardConfig",),
}
for suffix in ("TOKEN-VALIDATE", "TTL", "CONTEXT-CLEANUP", "LIMITED-LOG", "FIXED-DEFAULT"):
    key = "CONF-RULEBREAK-" + suffix
    TERMS[key] = (key,)


def detect(changes):
    """Only suggest a local check. A staged or remote diff is not a disk snapshot."""
    from core import Finding
    root = Path(os.environ.get("RULECHECK_ROOT") or ROOT).resolve()
    touched = {c.path.replace("\\", "/") for c in changes}
    if not touched:
        return []
    if "UAW.txt" not in touched:
        if safe_path(root, "UAW.txt")[1]:
            return []
        raw = pack._read(root, "UAW.txt")
        if not raw:
            return []
        linked = set(re.findall(r"^UAW_DRIFT\|[^|]+\|([^|\r\n]+)\|", pack._text(raw), re.M))
        if CATALOG not in touched and not touched.intersection(linked):
            return []
    return [Finding("AGENT-UAW-REVIEW", "INFO", "UAW.txt", 0,
                    f"Review affected callers and run the worktree check: {COMMAND}")]


def records(root, lines, issues):
    seen = set()
    section = None
    for n, line in enumerate(lines, 1):
        anchor = ANCHOR.match(line)
        if anchor:
            section = anchor[1]
        if not line.startswith("UAW_DRIFT"):
            continue
        parts = line.split("|")
        if (section != "drift-review" or len(parts) != 6 or parts[0] != "UAW_DRIFT"
                or not all(p.strip() for p in parts) or not re.fullmatch("[a-f0-9]{64}", parts[4])
                or pack._rel(parts[2]) != parts[2] or safe_path(root, parts[2])[0] != parts[2]
                or (parts[2], parts[3]) in seen):
            issues.setdefault("grammar", []).append(n)
            continue
        seen.add((parts[2], parts[3]))
    if not seen:
        issues.setdefault("grammar", []).append(0)
    return seen


def audit(root=ROOT, rules=None, terms=TERMS):
    if safe_path(root, "UAW.txt")[1] or safe_path(root, CATALOG)[1]:
        return {"issues": {"protected": True}}
    snapshot = pack._read(root, "UAW.txt")
    doc = pack._text(snapshot)
    lines, issues = doc.splitlines(), {}
    anchors = [m[1] for line in lines if (m := ANCHOR.match(line))]
    if (len(anchors) != len(set(anchors)) or set(ANCHOR.findall(doc)) - set(anchors)
            or not {"current-source-map", "drift-review"}.issubset(anchors)):
        issues["anchors"] = True
    seen = records(root, lines, issues)
    declared = re.findall(r"현재 검토 범위 (\d+)행", doc)
    if declared != [str(len(seen))]:
        issues["coverage"] = len(seen)
    def guarded_read(base, path):
        if path == "UAW.txt":
            return snapshot
        return None if safe_path(base, path)[1] else pack._read(base, path)

    rows = [] if "grammar" in issues else list(pack._drift(root, read=guarded_read))
    drift = {r["line"]: r["status"] for r in rows if r["status"] != "MATCH"}
    if drift or len(rows) != len(seen):
        issues["drift"] = drift
    if rules is None:
        rules = catalog.load(root / CATALOG)
    refs = {k: r.source_line for k, r in rules.items() if r.source_file == "UAW.txt"}
    bad = set(terms) ^ set(refs)
    for key, n in refs.items():
        if not 1 <= n <= len(lines) or not all(word in lines[n-1] for word in terms.get(key, ())):
            bad.add(key)
    if bad or getattr(rules, "issues", None):
        issues["catalog"] = sorted(bad)
    named = set(re.findall(r"\b\w+Test\b|src/test/js/[\w.-]+\.cjs|scripts/test_\w+\.py", doc))
    suites = {p.stem for p in (root / "src/test/java").rglob("*Test.java")
              if p.stem in named and not safe_path(root, p.relative_to(root).as_posix())[1]}
    missing = sorted(t for t in named if t not in suites and
                     ("/" not in t or safe_path(root, t)[1] or not (root / t).is_file()))
    if missing:
        issues["tests"] = missing
    if "verifiedSupport=null" not in doc:
        issues["contracts"] = ["unjudged graph support"]
    return dict(issues=issues, records=len(seen), matches=sum(r["status"] == "MATCH" for r in rows),
                references=len(refs), namedTests=len(named), sections=len(anchors))


if __name__ == "__main__":
    result = audit()
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    raise SystemExit(int(bool(result["issues"])))
