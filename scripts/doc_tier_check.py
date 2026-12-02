#!/usr/bin/env python3
"""doc_tier_check.py - DEMO1-DOC-TIER checker (Grok Bot 2026-10-18).

Flags MRBD-scope claims that contradict T0 facts / code anchors.
SSOT: docs/agents-rules/DEMO1-DOC-TIER.md, registry docs/agents-rules/doc-tier-registry.yaml.
Read-only: never edits files. Exit 1 when any ERROR, else 0.

Usage: python -B scripts/doc_tier_check.py [--root .] [--json out.json] [--max 40]
"""
import argparse, fnmatch, glob, json, os, re, subprocess, sys
from pathlib import Path, PurePosixPath

from rule_revision_review import evaluate_revisions, read_json, anchor_check

try:
    import yaml  # PyYAML
except ImportError:  # pragma: no cover
    yaml = None

SCAN_ROOTS = ["AGENTS.md", "docs", ".agents/skills", ".windsurf/rules", "configs",
              "main/resources/static/assets/display", "tools/device-twin", "docs/research"]
EXTS = {".md", ".txt", ".yaml", ".yml", ".html", ".css", ".js", ".cjs", ".json"}
PRUNE = {"node_modules", ".git", "build", ".gradle", ".venv", "venv", "runs", "var"}
RES = re.compile(r"(?<![\d.])(\d{3,4})\s*(?:px|dp)?\s*[x\u00d7X*]\s*(\d{3,4})(?![\d])")
MRBD_KW = re.compile(r"Meta\s*Ray-?Ban|Ray-?Ban\s*Meta|MRBD|Meta\s*Display|meta-display|\uB80C\uC988|\bHUD\b|\bIAB\b|\uC548\uACBD\s*\uD654\uBA74", re.I)
OTHER_DEV = re.compile(r"Even|\bG[12]\b|\uC774\uBE10|\bR1\b|Fold|\uD3F0|phone|mobile|\uBAA8\uBC14\uC77C|desktop|\uB370\uC2A4\uD06C\uD1B1|"
                       r"Simulator|emul|screenshot|\uC6F9\s*\uCC44\uD305|web-chat|/chat|Chrome|Edge|\uBE0C\uB77C\uC6B0\uC800\s*\uCC3D", re.I)
NON_SCREEN = re.compile(r"icon|\uC544\uC774\uCF58|favicon|thumbnail|\uC378\uB124\uC77C|\.png|manifest|photo|\uC0AC\uC9C4|camera|\uCE74\uBA54\uB77C|image|\uC774\uBBF8\uC9C0|char|\uAE00\uC790|\uCABD|page", re.I)
BAD_MRBD = re.compile(r"600\s*(?:px)?\s*[x\u00d7]\s*300|640\s*[x\u00d7]\s*(?:350|200)|576\s*[x\u00d7]\s*288")


def rel(root, p):
    return os.path.relpath(p, root).replace("\\", "/")


def load_registry(root, path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if yaml is None:
        raise SystemExit("PyYAML missing: pip install pyyaml")
    return yaml.safe_load(text)


def classify(reg, relpath):
    for d in reg.get("docs", []):
        if fnmatch.fnmatch(relpath, d["pattern"]) or fnmatch.fnmatch(os.path.basename(relpath), d["pattern"]):
            return d
    return {"pattern": "*", "tier": "T2", "device": "any", "facets": "all", "why": "unclassified"}


def read_lines(p):
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()
    except OSError:
        pass
    # Fallback per docs/kb/SESSION-CLI-QUICKSTART.md: check git HEAD if working tree file is missing
    try:
        relpath = os.path.relpath(p, ".").replace("\\", "/")
        if not relpath.startswith("../"):
            res = subprocess.run(
                ["git", "show", f"HEAD:{relpath}"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace"
            )
            if res.returncode == 0:
                return res.stdout.splitlines()
    except Exception:
        pass
    return None


def iter_files(root, extra=()):
    seen = set()
    for r in list(SCAN_ROOTS) + list(extra):
        base = os.path.join(root, r)
        if os.path.isfile(base):
            cand = [base]
        elif os.path.isdir(base):
            cand = []
            for dp, dn, fn in os.walk(base):
                dn[:] = [d for d in dn if d not in PRUNE]
                for f in fn:
                    if ".bak" in f or f.endswith(".min.js"):
                        continue
                    if os.path.splitext(f)[1].lower() in EXTS:
                        cand.append(os.path.join(dp, f))
        else:
            continue
        for p in cand:
            k = os.path.normcase(os.path.abspath(p))
            if k not in seen:
                seen.add(k)
                yield p


class Report:
    def __init__(self):
        self.items = []

    def add(self, sev, rule, where, msg):
        self.items.append({"sev": sev, "rule": rule, "where": where, "msg": msg[:240]})

    def counts(self):
        c = {}
        for i in self.items:
            k = f"{i['sev']}:{i['rule']}"
            c[k] = c.get(k, 0) + 1
        return dict(sorted(c.items()))


def check_anchors(root, reg, rep):
    for fact in reg.get("facts", []):
        for a in fact.get("anchors") or []:
            lines = read_lines(os.path.join(root, a["path"]))
            if lines is None:
                rep.add("ERROR", "T0_ANCHOR_MISSING", a["path"], f"{fact['id']}: file not found")
                continue
            rx = re.compile(a["regex"])
            hit = next((i for i, l in enumerate(lines, 1) if rx.search(l)), None)
            if hit is None:
                rep.add("ERROR", "T0_ANCHOR_DRIFT", a["path"], f"{fact['id']}={fact['value']}: anchor /{a['regex']}/ not found")


def check_geometry(root, reg, rep, extra=()):
    banner = reg.get("banner_prefix", "> DOC-TIER: T3")
    for p in iter_files(root, extra):
        rp = rel(root, p) if os.path.abspath(p).startswith(root) else os.path.abspath(p).replace("\\", "/")
        d = classify(reg, rp)
        tier, dev = d.get("tier"), d.get("device")
        if tier == "T4":
            continue
        lines = read_lines(p)
        if lines is None:
            continue
        if tier == "T3" and not any(l.startswith(banner) for l in lines[:6]):
            rep.add("WARN", "T3_BANNER_MISSING", f"{rp}:1", f"device={dev}: add '{banner} ...' within first 6 lines")
        mrbd_file = dev == "mrbd"
        for i, l in enumerate(lines, 1):
            if not RES.search(l) and not BAD_MRBD.search(l):
                continue
            mrbd_line = mrbd_file or bool(MRBD_KW.search(l))
            if not mrbd_line or tier == "T3":
                continue
            other = bool(OTHER_DEV.search(l))
            if BAD_MRBD.search(l) and not other:
                rep.add("ERROR", "MRBD_GEOMETRY_CONFLICT", f"{rp}:{i}", f"other-device size in MRBD scope (T0 600x600): {l.strip()[:160]}")
                continue
            for m in RES.finditer(l):
                w, h = int(m.group(1)), int(m.group(2))
                if (w, h) == (600, 600) or other:
                    continue
                if (w, h) in {(1920, 1080), (1280, 720)}:
                    continue
                ctx = l[max(0, m.start() - 40): m.end() + 40]
                if NON_SCREEN.search(ctx):  # icon/photo/image sizes are not lens geometry
                    continue
                rep.add("ERROR", "MRBD_GEOMETRY_CONFLICT", f"{rp}:{i}", f"{w}x{h} in MRBD scope without device marker (T0 600x600): {l.strip()[:160]}")


def _find(lines, rx):
    for i, l in enumerate(lines, 1):
        m = rx.search(l)
        if m:
            return i, m
    return None, None


def _bind_after_label(row, label, tail_rx):
    # R5: bind only the first backticked token immediately after the knob name;
    # a parenthetical (e.g. "(1–2 → 3") sitting between label and range is never a claim.
    lm = re.search(rf"(?<![\w]){re.escape(label)}(?![\w])", row)
    return re.match(tail_rx, row[lm.end():]) if lm else None


def check_knobs(root, reg, rep):
    ck = reg.get("code_knobs") or {}
    jp, rp_, ap, kp = (ck.get(k) for k in ("java", "receiver", "app", "knob_doc"))
    J = read_lines(os.path.join(root, jp)) if jp else None
    if not J:
        rep.add("WARN", "KNOB_SOURCE_MISSING", str(jp), "LensDisplayPrefs not readable; knob checks skipped")
        return
    jt = "\n".join(J)
    def const(a, b):
        m = re.search(rf"{a}=(\d[\d_]*),{b}=(\d[\d_]*)", jt)
        return (int(m.group(1).replace("_", "")), int(m.group(2).replace("_", ""))) if m else None
    rng = {"font": const("MIN_FONT", "MAX_FONT"), "transcriptLines": const("MIN_TRANSCRIPT_LINES", "MAX_TRANSCRIPT_LINES"),
           "hintPageLines": const("MIN_HINT_PAGE_LINES", "MAX_HINT_PAGE_LINES"), "hintTargetChars": const("MIN_TARGET_CHARS", "MAX_TARGET_CHARS")}
    dm = re.search(r"defaults\(int hintTargetChars\)\{[^}]*?new LensDisplayPrefs\((\d+),(\d+),(\d+),(\d+),", jt, re.S)
    dflt = tuple(int(x) for x in dm.groups()) if dm else None
    jline = lambda rx: (_find(J, re.compile(rx))[0] or 0)
    jref = f"{jp}:{jline('MIN_TRANSCRIPT_LINES=')}"
    # knob doc mirror (T1)
    K = read_lines(os.path.join(root, kp)) if kp else None
    if K:
        i, m = _find(K, re.compile(r"lens clamp ranges"))
        if i:
            row = K[i - 1]
            for key, label in (("font", "font"), ("transcriptLines", "transcriptLines"), ("hintPageLines", "hintPageLines"), ("hintTargetChars", "hintTargetChars")):
                mm = _bind_after_label(row, label, r"\s*`(\d+)\s*[\u2013\-~]\s*(\d+)`")
                if mm and rng.get(key) and (int(mm.group(1)), int(mm.group(2))) != rng[key]:
                    rep.add("ERROR", "KNOB_DOC_DRIFT", f"{kp}:{i}", f"{label} doc {mm.group(1)}-{mm.group(2)} != code {rng[key][0]}-{rng[key][1]} ({jref})")
        i, m = _find(K, re.compile(r"lens `DISPLAY_DEFAULTS`"))
        if i and dflt:
            row = K[i - 1]
            for label, val in (("transcriptMaxLines", dflt[2]), ("hintPageLines", dflt[3])):
                mm = _bind_after_label(row, label, r"\s*`(\d+)`")
                if mm and int(mm.group(1)) != val:
                    rep.add("ERROR", "KNOB_DOC_DRIFT", f"{kp}:{i}", f"default {label} doc {mm.group(1)} != code {val} ({jp}:{jline('defaults')})")
    # receiver transport clamp vs Java (code-code)
    R = read_lines(os.path.join(root, rp_)) if rp_ else None
    if R:
        i, m = _find(R, re.compile(r"transcriptMaxLines:clamp\(d\.transcriptMaxLines,(\d+),(\d+)"))
        if i and rng["transcriptLines"] and (int(m.group(1)), int(m.group(2))) != rng["transcriptLines"]:
            rep.add("WARN", "KNOB_CODE_DRIFT", f"{rp_}:{i}", f"receiver transcript clamp {m.group(1)}-{m.group(2)} != Java {rng['transcriptLines']}")
        i, m = _find(R, re.compile(r"DISPLAY_DEFAULTS=\{transcriptFontPx:(\d+),hintFontPx:(\d+),transcriptMaxLines:(\d+),hintPageLines:(\d+)"))
        if i and dflt and tuple(int(x) for x in m.groups()) != dflt:
            rep.add("WARN", "KNOB_CODE_DRIFT", f"{rp_}:{i}", f"receiver DISPLAY_DEFAULTS {m.groups()} != Java defaults {dflt}")
        # geometric feasibility of the shared line budget on the 600x600 stage
        bi, bm = _find(R, re.compile(r"LENS_LINE_BUDGET=(\d+)"))
        gi, gm = _find(R, re.compile(r"hintLineBudget\(display,height=(\d+),statusHeight=(\d+),padding=(\d+),gap=(\d+)\)"))
        if bi and gi and rng["font"]:
            h, st, pad, gap = (int(x) for x in gm.groups())
            usable = h - pad - st - 2 * gap
            need = int(bm.group(1)) * rng["font"][1] * 1.25
            # pixel-budgeted transcript (captionLineBudget) caps rows by measured cue px, so the line-count overflow no longer applies
            if need > usable and not any("function captionLineBudget(" in str(l) for l in R):
                rep.add("WARN", "LENS_BUDGET_OVERFLOW", f"{rp_}:{bi}", f"LENS_LINE_BUDGET {bm.group(1)} x {rng['font'][1]}px x1.25 = {need:.0f}px > usable {usable}px of 600x600 stage (line-count, not pixel, caps transcript)")
    # app.js user-facing range text vs Java
    A = read_lines(os.path.join(root, ap)) if ap else None
    if A:
        for key, rx in (("transcriptLines", r"\uC804\uC0AC \uC904 \uC218\uB294 (\d+)~(\d+)\uC904"),
                        ("hintPageLines", r"\uD78C\uD2B8 \uD398\uC774\uC9C0 \uC904 \uC218\uB294 (\d+)~(\d+)\uC904"),
                        ("font", r"\uC804\uC0AC \uAE00\uC790 \uD06C\uAE30\uB294 (\d+)~(\d+)px"),
                        ("hintTargetChars", r"\uD78C\uD2B8 \uBAA9\uD45C \uAE00\uC790\uB294 (\d+)~(\d+)\uC790")):
            i, m = _find(A, re.compile(rx))
            if i and rng.get(key) and (int(m.group(1)), int(m.group(2))) != rng[key]:
                rep.add("ERROR", "KNOB_UI_DRIFT", f"{ap}:{i}", f"{key} UI text {m.group(1)}~{m.group(2)} != Java {rng[key]}")


def _yml_default(node, dotted):
    for k in dotted.split("."):
        if not isinstance(node, dict) or k not in node:
            return None, False
        node = node[k]
    if isinstance(node, str):
        m = re.match(r"^\$\{[^}:]+:(.*)\}$", node.strip())
        return (m.group(1) if m else None), m is not None
    if isinstance(node, bool):
        return str(node).lower(), True
    if isinstance(node, (int, float)):
        return str(node), True
    return None, False


def _deep_merge_yml(dst, src):
    if not isinstance(src, dict):
        return dst
    out = dict(dst) if isinstance(dst, dict) else {}
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge_yml(out[k], v)
        elif k not in out:
            out[k] = v
    return out


def _load_yml_docs(fh):
    """Parse single- or multi-document Spring YAML files into a merged dict."""
    merged = {}
    for doc in yaml.safe_load_all(fh):
        if isinstance(doc, dict):
            merged = _deep_merge_yml(merged, doc)
    return merged or None


def check_yaml_mirror(root, reg, rep):
    # R1: volatile-knobs `current` cell vs the literal/${ENV:default} default in its yml ssot_path.
    ck = reg.get("code_knobs") or {}
    kp = ck.get("knob_doc")
    K = read_lines(os.path.join(root, kp)) if kp else None
    if not K or yaml is None:
        return
    ycache, last_yml = {}, None
    for i, l in enumerate(K, 1):
        if not l.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in l.split("|")]
        if len(cells) < 6 or not cells[1] or cells[1].strip("` ") in ("knob", "---"):
            continue
        raw_names = [t.strip() for t in re.findall(r"`([^`]+)`", cells[1])]
        if not raw_names or not re.fullmatch(r"[A-Za-z_][\w-]*(\.[\w*-]+)+", raw_names[0]):
            continue
        base = raw_names[0].rsplit(".", 1)[0]
        names = [raw_names[0]] + [n if "." in n else f"{base}.{n}"
                                  for n in raw_names[1:] if re.fullmatch(r"[A-Za-z_][\w*-]+", n)]
        ssot = cells[3]
        ym = [t for t in re.findall(r"[\w./\\*-]+\.ya?ml", ssot)]
        if ym:
            yp = ym[0].replace("\\", "/")
            last_yml = yp
        elif "same yml" in ssot.lower() and last_yml:
            yp = last_yml
        else:
            continue
        if re.search(r"runtime|observed", cells[2], re.I):
            continue  # runtime/env-observed cells are not yml-default claims
        pairs = [(n, v.strip()) for n, v in re.findall(r"([A-Za-z_][\w-]*)\s*`([^`]+)`", cells[2])]
        if "*" in names[0]:
            items = [(names[0].replace("*", n), v) for n, v in pairs]
        else:
            toks = [t.strip() for t in re.findall(r"`([^`]+)`", cells[2])]
            items = list(zip(names, toks))
        if "*" in yp:
            # R1 glob: doc `current` must appear among the values of glob-resolved files
            bases = [os.path.join(root, "main/resources", yp)] if not os.path.dirname(yp) else []
            bases.append(os.path.join(root, yp))
            hits = sorted({os.path.normpath(g) for b in bases for g in glob.glob(b)})
            ydocs = []
            for f in hits:
                if f not in ycache:
                    try:
                        with open(f, encoding="utf-8") as fh:
                            ycache[f] = _load_yml_docs(fh)
                    except (OSError, yaml.YAMLError):
                        ycache[f] = None
                if isinstance(ycache.get(f), dict):
                    ydocs.append((rel(root, f), ycache[f]))
            if not ydocs:
                rep.add("WARN", "KNOB_YML_GLOB_MISS", f"{kp}:{i}", f"ssot `{yp}` resolved no yml with the key present")
                continue
            for name, raw in items:
                if not re.fullmatch(r"-?[\d_]+(\.\d+)?|true|false", raw.strip(), re.I):
                    continue
                vals = set()
                for _rf, doc in ydocs:
                    yv, ok = _yml_default(doc, name)
                    if ok and yv is not None:
                        vals.add(str(yv).strip())
                if not vals:
                    rep.add("WARN", "KNOB_YML_GLOB_MISS", f"{kp}:{i}", f"{name}: no {yp} file defines it")
                    continue
                raws = raw.strip().replace("_", "").lower()
                match = any(
                    (v.replace("_", "").lower() == raws) if not re.fullmatch(r"-?\d+(\.\d+)?", raws)
                    else (re.fullmatch(r"-?\d+(\.\d+)?", v.replace("_", "")) and float(v.replace("_", "")) == float(raws))
                    for v in vals)
                if not match:
                    rep.add("WARN", "KNOB_YML_DRIFT", f"{kp}:{i}", f"{name} doc {raw} not among {yp} values {sorted(vals)[:6]}")
            continue
        full = yp if os.path.isfile(os.path.join(root, yp)) else os.path.join("main/resources", os.path.basename(yp))
        if full not in ycache:
            try:
                with open(os.path.join(root, full), encoding="utf-8") as f:
                    ycache[full] = _load_yml_docs(f)
            except (OSError, yaml.YAMLError):
                ycache[full] = None
        doc = ycache[full]
        if not isinstance(doc, dict):
            continue
        pairs = [(n, v.strip()) for n, v in re.findall(r"([A-Za-z_][\w-]*)\s*`([^`]+)`", cells[2])]
        if "*" in names[0]:
            items = [(names[0].replace("*", n), v) for n, v in pairs]
        else:
            toks = [t.strip() for t in re.findall(r"`([^`]+)`", cells[2])]
            items = list(zip(names, toks))
        if re.search(r"runtime|observed", cells[2], re.I):
            continue  # runtime/env-observed cells are not yml-default claims
        sev = "ERROR" if classify(reg, full.replace("\\", "/")).get("tier") == "T0" else "WARN"
        for name, raw in items:
            if not re.fullmatch(r"-?[\d_]+(\.\d+)?", raw):
                continue
            yv, ok = _yml_default(doc, name)
            if not ok or yv is None or not re.fullmatch(r"-?[\d_]+(\.\d+)?", str(yv).strip()):
                continue
            if float(raw.replace("_", "")) != float(str(yv).replace("_", "")):
                rep.add(sev, "KNOB_YML_DRIFT", f"{kp}:{i}",
                        f"{name} doc {raw} != {full} default {yv}")


# R2: settings UI bound fields -> (java source key, bound regex, UI->ms factor, zero-ok, default regex, default group)
UI_FIELDS = [
    ("ld-cap-font", "java", r"MIN_FONT=(\d+),MAX_FONT=(\d+)", 1, False, r"new LensDisplayPrefs\((\d+)", 1),
    ("ld-hint-font", "java", r"MIN_FONT=(\d+),MAX_FONT=(\d+)", 1, False, r"new LensDisplayPrefs\(\d+,(\d+)", 1),
    ("ld-cap-lines", "java", r"MIN_TRANSCRIPT_LINES=(\d+),MAX_TRANSCRIPT_LINES=(\d+)", 1, False, r"new LensDisplayPrefs\(\d+,\d+,(\d+)", 1),
    ("ld-hint-lines", "java", r"MIN_HINT_PAGE_LINES=(\d+),MAX_HINT_PAGE_LINES=(\d+)", 1, False, r"new LensDisplayPrefs\(\d+,\d+,\d+,(\d+)", 1),
    ("ld-cap-ttl", "java", r"MIN_TTL_MS=([\d_]+),MAX_TTL_MS=([\d_]+)", 1000, False, r"new LensDisplayPrefs\(\d+,\d+,\d+,\d+,([\d_]+)", 1),
    ("ld-hint-ttl", "java", r"MIN_TTL_MS=([\d_]+),MAX_TTL_MS=([\d_]+)", 1000, False, r"new LensDisplayPrefs\(\d+,\d+,\d+,\d+,[\d_]+,([\d_]+)", 1),
    ("ld-auto-page", "java", r"MIN_AUTO_PAGE_MS=([\d_]+),MAX_AUTO_PAGE_MS=([\d_]+)", 1000, True, r"new LensDisplayPrefs\(\d+,\d+,\d+,\d+,[\d_]+,[\d_]+,([\d_]+)", 1),
    ("ld-quiet", "java", r"MIN_TRIGGER_QUIET_MS=([\d_]+),MAX_TRIGGER_QUIET_MS=([\d_]+)", 1000, False, r"([\d_]+),[\d_]+,[\d_]+,AutoVoiceTrigger\.defaults\(\)", 1),
    ("ld-cooldown", "java", r"MIN_CUE_COOLDOWN_MS=([\d_]+),MAX_CUE_COOLDOWN_MS=([\d_]+)", 1000, False, r"[\d_]+,([\d_]+),[\d_]+,AutoVoiceTrigger\.defaults\(\)", 1),
    ("ld-force", "java", r"MIN_FORCE_AFTER_MS=([\d_]+),MAX_FORCE_AFTER_MS=([\d_]+)", 1000, False, r"[\d_]+,[\d_]+,([\d_]+),AutoVoiceTrigger\.defaults\(\)", 1),
    ("ld-hint-chars", "java", r"MIN_TARGET_CHARS=(\d+),MAX_TARGET_CHARS=([\d_]+)", 1, False, None, 0),
    ("av-lines", "java", r"pick\(p\.hintLines\(\),hintLines,(\d+),(\d+)", 1, False, r"new AutoVoiceTrigger\(false,true,List\.of\(\),\"ko\",(\d+)", 1),
    ("av-chars", "java", r"hintChars,(\d+),(\d+),\"", 1, False, r"new AutoVoiceTrigger\(false,true,List\.of\(\),\"ko\",\d+,(\d+)", 1),
    ("nf-max-evidence", "nova_java", r"range\(maxEvidence,(\d+),(\d+)\)", 1, False, r"maxEvidence==null\)maxEvidence=(\d+)", 1),
    ("nf-recent-age", "nova_java", r"range\(maxAgeSeconds,(\d+),(\d+)\)", 1, False, r"new RecentContext\(true,(\d+)", 1),
    ("nf-recent-count", "nova_java", r"range\(maxUtterances,(\d+),(\d+)\)", 1, False, r"new RecentContext\(true,\d+,(\d+)", 1),
    ("nf-recent-budget", "nova_java", r"range\(tokenBudget,(\d+),(\d+)\)", 1, False, r"new RecentContext\(true,\d+,\d+,(\d+)", 1),
    ("nf-answer-length", "nova_java", r"range\(answerLengthChars,(\d+),(\d+)\)", 1, False, r"answerLengthChars==null\?(\d+)", 1),
    ("nf-tcorr-timeout", "nova_java", r"Math\.max\((\d+),Math\.min\((\d+),timeoutMs\)\)", 1, False, r"timeoutMs==null\?(\d+)", 1),
    ("nf-quiet", "nova_java", r"range\(utteranceQuietMs,(\d+),(\d+)\)", 1, False, r"new NovaFocusSettings\(false,\"[^\"]*\",(\d+)", 1),
    ("nf-idle", "nova_java", r"range\(followupIdleMs,(\d+),(\d+)\)", 1, False, r"new NovaFocusSettings\(false,\"[^\"]*\",\d+,(\d+)", 1),
    ("nf-listen", "nova_java", r"range\(wakeListenTimeoutMs,(\d+),(\d+)\)", 1, False, r"new NovaFocusSettings\(false,\"[^\"]*\",\d+,\d+,(\d+)", 1),
    ("nf-speed", "nova_java", r"range\(charIntervalMs,(\d+),(\d+)\)", 1, False, r"new Presentation\(true,(\d+)", 1),
    ("nf-lines", "nova_java", r"range\(maxVisibleLines,(\d+),(\d+)\)", 1, False, r"new Presentation\(true,\d+,(\d+)", 1),
    ("nf-hold", "nova_java", r"range\(tailHoldMs,(\d+),(\d+)\)", 1000, False, r"new Presentation\(true,\d+,\d+,true,(\d+)", 1),
    ("nf-fade", "nova_java", r"range\(fadeMs,(\d+),(\d+)\)", 1, False, r"new Presentation\(true,\d+,\d+,true,\d+,(\d+)", 1),
]
LENS_RANGEVAL = re.compile(r"lensRangeVal\('((?:ld|av|nf)-[\w-]+)','[\w]+',(\d+(?:\.\d+)?),(\d+(?:\.\d+)?)\)")
LENS_SECONDS = re.compile(r"lensSeconds\('((?:ld|av|nf)-[\w-]+)'(?:,(true|false))?(?:,(\d+(?:\.\d+)?),(\d+(?:\.\d+)?))?\)")
INPUT_TAG = re.compile(r"<input\b[^>]*>")
ATTR = re.compile(r'([\w-]+)="([^"]*)"')
GEN_CTX = re.compile(r"\uD78C\uD2B8|hint|cue|\uD074|\uCE74\uB4DC|card|\uC0DD\uC131|generate|\uB2F5\uBCC0|answer|prompt|\uD504\uB86C\uD504\uD2B8", re.I)
FORMULA_OK = re.compile(r"maxLines|minLines|hint-target-chars|hintTargetChars|target\s*/\s*70|ceil|\uACF5\uC2DD|formula", re.I)
LINE_RANGE = re.compile(r"(?<![\d.])(\d{1,3})\s*[-\u2013~]\s*(\d{1,3})\s*(?:lines\b|\uC904)")
DISPLAY_KNOB = re.compile(r"\uD398\uC774\uC9C0|page|hintPageLines|transcriptMaxLines|maxVisibleLines|visible\s*lines|\uC804\uC0AC|cap-lines|hint-lines,|\uCD5C\uB300|\uCD5C\uC18C|\uC785\uB825|\uC904\s*\uC218|lines?\s*per|\uBC94\uC704|range", re.I)


def check_ui_bounds(root, reg, rep):
    # R2: settings UI numeric inputs (ld-*/av-*/nf-*) + app.js lens*() revalidation vs Java bounds.
    ck = reg.get("code_knobs") or {}
    src = {}
    for key in ("java", "nova_java"):
        p = ck.get(key)
        src[key] = "\n".join(read_lines(os.path.join(root, p)) or []) if p else ""
    bounds, dflts = {}, {}
    for fid, key, rx, factor, zero_ok, drx, dgrp in UI_FIELDS:
        m = re.search(rx, src.get(key, ""))
        if m:
            bounds[fid] = (int(m.group(1).replace("_", "")), int(m.group(2).replace("_", "")), factor, zero_ok)
        if drx:
            dm = re.search(drx, src.get(key, ""))
            if dm:
                dflts[fid] = int(dm.group(dgrp).replace("_", ""))
    if not bounds:
        return

    def compare(fid, ui_lo, ui_hi, ui_val, where):
        b = bounds.get(fid)
        if not b:
            return
        s_lo, s_hi, factor, zero_ok = b
        lo_ms, hi_ms = ui_lo * factor, ui_hi * factor
        err = warn = False
        if not (ui_lo == 0 and zero_ok):
            eff_lo = lo_ms if ui_lo > 0 else factor
            if eff_lo < s_lo:
                err = True
            elif eff_lo > s_lo:
                warn = True
        if hi_ms > s_hi:
            err = True
        elif hi_ms < s_hi:
            warn = True
        if err:
            rep.add("ERROR", "UI_BOUND_DRIFT", where, f"{fid} UI {ui_lo:g}-{ui_hi:g} vs server {s_lo}-{s_hi}: UI allows out-of-range values")
        elif warn:
            rep.add("WARN", "UI_BOUND_DRIFT", where, f"{fid} UI {ui_lo:g}-{ui_hi:g} vs server {s_lo}-{s_hi}: UI is a narrower subset")
        dv = dflts.get(fid)
        if dv is not None and ui_val is not None and ui_val * factor != dv:
            rep.add("WARN", "UI_DEFAULT_DRIFT", where, f"{fid} UI default {ui_val:g} (x{factor}) != server default {dv}")

    up = ck.get("ui_index")
    H = read_lines(os.path.join(root, up)) if up else None
    if H:
        for i, l in enumerate(H, 1):
            for tm in INPUT_TAG.finditer(l):
                attrs = dict(ATTR.findall(tm.group(0)))
                fid = attrs.get("id", "")
                if not re.match(r"^(ld|av|nf)-", fid) or attrs.get("type") not in ("number", "range"):
                    continue
                try:
                    ui_lo, ui_hi = float(attrs["min"]), float(attrs["max"])
                except (KeyError, ValueError):
                    continue
                ui_val = None
                try:
                    ui_val = float(attrs["value"])
                except (KeyError, ValueError):
                    pass
                compare(fid, ui_lo, ui_hi, ui_val, f"{up}:{i}")
    ap = ck.get("app")
    A = read_lines(os.path.join(root, ap)) if ap else None
    if A:
        for i, l in enumerate(A, 1):
            for m in LENS_RANGEVAL.finditer(l):
                compare(m.group(1), float(m.group(2)), float(m.group(3)), None, f"{ap}:{i}")
            for m in LENS_SECONDS.finditer(l):
                lo = float(m.group(3)) if m.group(3) else 0.0
                hi = float(m.group(4)) if m.group(4) else 100.0
                fid = m.group(1)
                b = bounds.get(fid)
                if b and b[3] and m.group(2) == "true":  # server zero-ok + UI allowOff → treat 0 as off
                    compare(fid, 0.0, hi, None, f"{ap}:{i}")
                else:
                    eff_lo = lo if lo > 0 else 0.0
                    compare(fid, eff_lo, hi, None, f"{ap}:{i}")


def check_hint_lines(root, reg, rep, extra=()):
    # R4: doc claims of a fixed N-M generation line shape vs the dynamic minLines/maxLines formula.
    ck = reg.get("code_knobs") or {}
    cp = ck.get("card_prompt")
    C = read_lines(os.path.join(root, cp)) if cp else None
    if not C or not re.search(r"maxLines=Math\.max\(8,\(int\)Math\.ceil\(target/70", "\n".join(C)):
        return
    for p in iter_files(root, extra):
        if os.path.splitext(p)[1].lower() not in {".md", ".txt", ".html"}:
            continue  # doc claims only — yaml/json prompt literals are config values
        rp = rel(root, p) if os.path.abspath(p).startswith(root) else os.path.abspath(p).replace("\\", "/")
        d = classify(reg, rp)
        if d.get("tier") in ("T3", "T4"):
            continue
        lines = read_lines(p)
        if lines is None:
            continue
        mrbd_file = d.get("device") == "mrbd"
        for i, l in enumerate(lines, 1):
            if not (mrbd_file or MRBD_KW.search(l)):
                continue
            m = LINE_RANGE.search(l)
            if not m or not GEN_CTX.search(l) or FORMULA_OK.search(l) or DISPLAY_KNOB.search(l):
                continue
            rep.add("WARN", "HINT_LINES_FIXED_CLAIM", f"{rp}:{i}",
                    f"fixed {m.group(1)}-{m.group(2)} lines claim vs dynamic minLines/maxLines ({cp}): {l.strip()[:120]}")


def check_range_claims(root, reg, rep, extra=()):
    # R6: T1/T2 doc knob range claims (knob phrase -> N~M + unit within 40 non-digit chars)
    # vs LensDisplayPrefs MIN_/MAX_ constants parsed from the Java SSOT — WARN on mismatch.
    # Lines R4 (HINT_LINES_FIXED_CLAIM) already reported are deduped by path:line.
    ck = reg.get("code_knobs") or {}
    jp = ck.get("java")
    J = read_lines(os.path.join(root, jp)) if jp else None
    specs = []
    if J:
        jt = "\n".join(J)
        for k in reg.get("range_claim_knobs") or []:
            m = re.search(rf"{k['min']}=(\d[\d_]*),{k['max']}=(\d[\d_]*)", jt)
            if not m:
                continue
            code = (float(m.group(1).replace("_", "")), float(m.group(2).replace("_", "")))
            rx = re.compile(
                rf"(?<![\w])(?:{k['phrases']})(?![A-Za-z])[^\d\n]{{0,40}}?"
                rf"(?<![\d.])(\d[\d_]*(?:\.\d+)?)\s*[-\u2013~]\s*(\d[\d_]*(?:\.\d+)?)\s*"
                rf"(?P<u>{k['units']})(?![A-Za-z])", re.I)
            specs.append((k["id"], code, bool(k.get("ms")), bool(k.get("zero_ok")), rx))
    if not specs:
        return
    r4 = {i["where"] for i in rep.items if i["rule"] == "HINT_LINES_FIXED_CLAIM"}
    seen = set()
    for p in iter_files(root, extra):
        if os.path.splitext(p)[1].lower() not in {".md", ".txt", ".html"}:
            continue  # doc claims only
        rp = rel(root, p) if os.path.abspath(p).startswith(root) else os.path.abspath(p).replace("\\", "/")
        d = classify(reg, rp)
        if d.get("tier") not in ("T1", "T2") or d.get("device") not in ("mrbd", "any"):
            continue  # T3/T4 and other-device docs never count
        lines = read_lines(p)
        if lines is None:
            continue
        mrbd_file = d.get("device") == "mrbd"
        for i, l in enumerate(lines, 1):
            if not (mrbd_file or MRBD_KW.search(l)) or FORMULA_OK.search(l):
                continue
            where = f"{rp}:{i}"
            if where in r4:
                continue
            for kid, (cl, ch), ms, zero_ok, rx in specs:
                for m in rx.finditer(l):
                    lo, hi = float(m.group(1).replace("_", "")), float(m.group(2).replace("_", ""))
                    f = 1000.0 if ms and m.group("u").lower() != "ms" else 1.0
                    lo_v, hi_v = lo * f, hi * f
                    if (zero_ok and lo == 0 and hi_v == ch) or (lo_v == cl and hi_v == ch):
                        continue  # doc restates the code range faithfully
                    key = (where, kid, m.group(1), m.group(2))
                    if key in seen:
                        continue
                    seen.add(key)
                    conv = f"={lo_v:g}~{hi_v:g}ms" if ms else ""
                    rep.add("WARN", "DOC_RANGE_CLAIM_DRIFT", where,
                            f"{kid} doc {m.group(1)}~{m.group(2)}{m.group('u')}{conv} != code {cl:g}~{ch:g} ({jp}): {l.strip()[:60]}")


_PF_UNIT = r"(ms|s(?:ec(?:ond)?s?)?|\uCD08)"
PAGE_FLOOR_RX = [
    # "~2 s page floor" / "1s page-interval floor" (number first)
    re.compile(rf"~?\s*(\d+(?:\.\d+)?)\s*{_PF_UNIT}\s*page[-\s]?(?:(?:interval|turn)[-\s]?)?floor", re.I),
    # "page (interval|turn) floor <of|is|at|=|:> N unit" (floor first; ',' never binds the next list item)
    re.compile(rf"\bpage[-\s]?(?:(?:interval|turn)[-\s]?)?floor\s*(?:of|is|at|=|:)?\s*(\d+(?:\.\d+)?)\s*{_PF_UNIT}", re.I),
    # "N\uCD08 \uD398\uC774\uC9C0 (\uC804\uD658|\uAC04\uACA9) \uD558\uD55C|\uCD5C\uC18C" (number first)
    re.compile(rf"(\d+(?:\.\d+)?)\s*{_PF_UNIT}\s*\uD398\uC774\uC9C0\s*(?:(?:\uC804\uD658|\uAC04\uACA9)\s*)*(?:\uD558\uD55C|\uCD5C\uC18C)", re.I),
    # "\uD398\uC774\uC9C0 (\uC804\uD658|\uAC04\uACA9) \uD558\uD55C|\uCD5C\uC18C N\uCD08" (floor first)
    re.compile(rf"\uD398\uC774\uC9C0\s*(?:(?:\uC804\uD658|\uAC04\uACA9)\s*)*(?:\uD558\uD55C|\uCD5C\uC18C)\s*(?:\uC740|\uB294|\uC774|\uAC00|:|=)?\s*(\d+(?:\.\d+)?)\s*{_PF_UNIT}", re.I),
]
LENS_CTX = re.compile(r"Fold|\uD3F4\uB4DC|\uC548\uACBD|\blens\b", re.I)


def check_page_floor(root, reg, rep, extra=()):
    # R7: doc page-floor claims ("N s/ms + page floor" / "\uD398\uC774\uC9C0 \uD558\uD55C|\uCD5C\uC18C") in T1/T2 MRBD-scope
    # docs vs the Java autoPage floor (registry page_floor.java_const, default MIN_AUTO_PAGE_MS).
    # s<->ms aware like R6; claimed 0 = off (exempt); WARN on mismatch.
    cfg = reg.get("page_floor") or {}
    ck = reg.get("code_knobs") or {}
    jp = cfg.get("java") or ck.get("java")
    cname = cfg.get("java_const") or "MIN_AUTO_PAGE_MS"
    J = read_lines(os.path.join(root, jp)) if jp else None
    if not J:
        return
    m = re.search(rf"{re.escape(cname)}=(\d[\d_]*)", "\n".join(J))
    if not m:
        return
    floor_ms = int(m.group(1).replace("_", ""))
    jl = _find(J, re.compile(re.escape(cname)))[0] or 0
    seen = set()
    for p in iter_files(root, extra):
        if os.path.splitext(p)[1].lower() not in {".md", ".txt", ".html"}:
            continue
        rp = rel(root, p) if os.path.abspath(p).startswith(root) else os.path.abspath(p).replace("\\", "/")
        d = classify(reg, rp)
        if d.get("tier") not in ("T1", "T2") or d.get("device") not in ("mrbd", "any"):
            continue
        lines = read_lines(p)
        if lines is None:
            continue
        mrbd_file = d.get("device") == "mrbd"
        for i, l in enumerate(lines, 1):
            if not (mrbd_file or MRBD_KW.search(l) or LENS_CTX.search(l)):
                continue
            for rx in PAGE_FLOOR_RX:
                for mm in rx.finditer(l):
                    val = float(mm.group(1))
                    unit = mm.group(2).lower()
                    cms = val if unit == "ms" else val * 1000
                    if val == 0 or cms == floor_ms:
                        continue
                    key = (rp, i, mm.group(1), unit)
                    if key in seen:
                        continue
                    seen.add(key)
                    rep.add("WARN", "PAGE_FLOOR_CLAIM_DRIFT", f"{rp}:{i}",
                            f"page floor {mm.group(1)}{mm.group(2)} (={cms:g}ms) != code {floor_ms}ms ({jp}:{jl}): {l.strip()[:80]}")


SCROLL_PROOF_DEFAULT = r"scroll[^\n]{0,40}exist|\uC2A4\uD06C\uB864[^\n]{0,12}(?:\uC874\uC7AC|\uC788\uC74C|\uC788\uB2E4)"
NO_SCROLL_RX = re.compile(
    r"\bno[-\s]?scroll(?:ing|[-\s]?input)?\b|cannot\s+scroll|can'?t\s+scroll|"
    r"scroll(?:ing)?\s+is\s+(?:not|unsupported|unavailable|impossible)|"
    r"(?:does|do|did)\s+not\s+(?:support|have|allow|offer)\s+scroll|"
    r"\uC2A4\uD06C\uB864[^\n]{0,10}?(?:\uC5C6\uB2E4|\uC5C6\uC74C|\uBD88\uAC00|\uBBF8\uC9C0\uC6D0|\uC9C0\uC6D0\uD558\uC9C0\s*\uC54A|\uC548\s*\uB428)", re.I)
NO_SCROLL_ALLOW = re.compile(
    r"absolutize|rely\s+on\s+scroll|without\s+scrolling|no\s+need\s+to\s+scroll|"
    r"doesn'?t\s+(?:need|require)\s+scroll|\uC758\uC874\uD558\uC9C0\s*\uC54A|\uC808\uB300\uD654", re.I)


def check_no_scroll_absolute(root, reg, rep, extra=()):
    # R8: absolute "no scroll (input)" claims in MRBD code comments / T2 docs while a T1 rule
    # states scroll exists (registry no_scroll_absolute.t1_proof) -> WARN naming the winning tier.
    cfg = reg.get("no_scroll_absolute") or {}
    proof_rx = re.compile(cfg.get("t1_proof") or SCROLL_PROOF_DEFAULT, re.I)
    winner = None
    for p in iter_files(root, extra):
        rp = rel(root, p) if os.path.abspath(p).startswith(root) else os.path.abspath(p).replace("\\", "/")
        if classify(reg, rp).get("tier") != "T1":
            continue
        lines = read_lines(p)
        if not lines:
            continue
        hit = next((i for i, l in enumerate(lines, 1)
                    if proof_rx.search(l) and "t1_proof" not in l and "no_scroll_absolute" not in l), None)
        if hit:
            winner = f"T1 {rp}:{hit}"
            break
    if not winner:
        return
    doc_exts, code_exts = {".md", ".txt"}, {".js", ".cjs", ".java", ".html", ".css"}
    for p in iter_files(root, extra):
        ext = os.path.splitext(p)[1].lower()
        rp = rel(root, p) if os.path.abspath(p).startswith(root) else os.path.abspath(p).replace("\\", "/")
        d = classify(reg, rp)
        tier = d.get("tier")
        if ext in doc_exts:
            if tier != "T2":
                continue
        elif ext in code_exts:
            if tier in ("T3", "T4"):
                continue
        else:
            continue
        lines = read_lines(p)
        if lines is None:
            continue
        mrbd_file = d.get("device") == "mrbd"
        for i, l in enumerate(lines, 1):
            if not NO_SCROLL_RX.search(l) or NO_SCROLL_ALLOW.search(l):
                continue
            if not (mrbd_file or MRBD_KW.search(l) or LENS_CTX.search(l)):
                continue
            rep.add("WARN", "NO_SCROLL_ABSOLUTE", f"{rp}:{i}",
                    f"absolute no-scroll claim vs {winner} (scroll exists): {l.strip()[:100]}")


CSSVAR = re.compile(r"var\(--(hint-lines|cap-lines|hint-font|cap-font)\s*,\s*(\d+(?:\.\d+)?)")
NUM = r"(\d+(?:\.\d+)?)"
R3_PATTERNS = [  # (token, regex, severity); number must be bound to a display-default token
    ("hint-lines", re.compile(NUM + r"\s*(?:lines?|줄)\s*(?:per|/)\s*page|per\s*page[^\d\n]{0,15}" + NUM +
     r"|페이지\s*당?\s*~?\s*" + NUM + r"\s*줄|" + NUM + r"\s*줄\s*/\s*페이지|~\s*" + NUM + r"\s*/\s*page"), "WARN"),
    ("hint-lines", re.compile(r"1\.25em\s*\*\s*" + NUM), "WARN"),
    ("hint-font", re.compile(r"(?:default|기본)[^\n]{0,20}?(?:font|글자)[^\n]{0,15}?" + NUM + r"\s*px|"
     r"(?:hint|caption|font|글자)[^\n]{0,20}?(?:default|기본)[^\n]{0,15}?" + NUM + r"\s*px"), "WARN"),
]


def check_css_defaults(root, reg, rep, extra=()):
    # R3: doc page-line/font claims vs var(--hint-lines,N)/--cap-lines/--hint-font/--cap-font defaults in meta/index.html.
    ck = reg.get("code_knobs") or {}
    mp = ck.get("meta_index")
    M = read_lines(os.path.join(root, mp)) if mp else None
    if not M:
        return
    defaults = {}
    for l in M:
        for m in CSSVAR.finditer(l):
            defaults.setdefault(m.group(1), m.group(2))
    if not defaults:
        return
    m_abs = os.path.normcase(os.path.abspath(os.path.join(root, mp)))
    for p in iter_files(root, extra):
        if os.path.normcase(os.path.abspath(p)) == m_abs:
            continue
        rp = rel(root, p) if os.path.abspath(p).startswith(root) else os.path.abspath(p).replace("\\", "/")
        d = classify(reg, rp)
        if d.get("tier") in ("T3", "T4"):
            continue
        lines = read_lines(p)
        if lines is None:
            continue
        for i, l in enumerate(lines, 1):
            if d.get("device") != "mrbd" and not MRBD_KW.search(l):
                continue
            for m in CSSVAR.finditer(l):
                dv = defaults.get(m.group(1))
                if dv is not None and m.group(2) != dv:
                    rep.add("ERROR", "CSS_DEFAULT_DRIFT", f"{rp}:{i}",
                            f"doc var(--{m.group(1)}, {m.group(2)}) != {mp} default {dv}")
            if re.search(rf"var\(--hint-lines,\s*{re.escape(defaults.get('hint-lines', ''))}\)", l):
                continue  # correct mirror on the line makes sibling numbers historical notes
            for tok, rx, sev in R3_PATTERNS:
                dv = defaults.get(tok)
                for m in rx.finditer(l):
                    val = next((g for g in m.groups() if g), None)
                    if val is not None and dv is not None and val != dv:
                        rep.add(sev, "CSS_DEFAULT_DRIFT", f"{rp}:{i}",
                                f"{tok} claim {val} != {mp} var(--{tok},{dv}): {l.strip()[:120]}")
                        break


def reanchor_rule_refs(root, data):
    """Re-anchor line-drifted revision pins by exact sha256 content match.

    A pin {source, line, sha256} proves the rule text is unchanged; the line is
    only a locator. When the locator drifts (doc edited above the pinned line),
    find the unique line carrying the registered digest and return a corrected
    copy of the registry plus the drift list. No match or a multi-match leaves
    the original pin (and its HOLD verdict) untouched.
    """
    import hashlib
    rules = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(rules, list):
        return data, []
    drifts = []
    corrected = dict(data)
    corrected["rules"] = [dict(row) for row in rules]
    for index, row in enumerate(corrected["rules"]):
        ref = row.get("ref")
        try:
            anchored = anchor_check(root, ref)
        except (ValueError, TypeError):
            continue
        if anchored:
            continue
        source = ref.get("source") if isinstance(ref, dict) else None
        digest = ref.get("sha256") if isinstance(ref, dict) else None
        if not isinstance(source, str) or not isinstance(digest, str):
            continue
        base = PurePosixPath(source)
        document = (base.parent == PurePosixPath("docs/agents-rules") and base.suffix == ".md"
                    and not base.name.startswith("."))
        allowed = {"AGENTS.md", "docs/PROJECT_STATUS.md", "data/agent-handoff/LIVE_STATE.md",
                   "data/agent-handoff/DOT_MEMORY_PACK.md", "data/agent-handoff/LIVE_STATE_CONFLICTS.md"}
        if source != base.as_posix() or "\\" in source or not (source in allowed or document):
            continue
        path = root.joinpath(*base.parts)
        try:
            if path.resolve(strict=True) != path:
                continue
            raw = path.read_bytes()
        except (OSError, RuntimeError):
            continue
        if len(raw) > 262_144:
            continue
        lines = raw.removeprefix(b"\xef\xbb\xbf").splitlines()
        hits = [i + 1 for i, line in enumerate(lines)
                if hashlib.sha256(line).hexdigest() == digest]
        if len(hits) != 1:
            continue
        corrected["rules"][index]["ref"] = {**ref, "line": hits[0]}
        drifts.append({"id": row.get("id"), "source": source, "from": ref["line"], "to": hits[0]})
    return corrected, drifts


def check_rule_revisions(root, rep):
    root = Path(root).resolve()
    name = "docs/agents-rules/rule-revisions.json"
    registry = root / name
    if not registry.exists() and not registry.is_symlink():
        return
    try:
        if registry.resolve(strict=True) != registry or not registry.is_file():
            raise ValueError("untrusted-registry-path")
        data, drifts = reanchor_rule_refs(root, read_json(registry))
        for d in drifts:
            rep.add("WARN", "RULE_REVISION_ANCHOR_DRIFT", f"{d['source']}:{d['to']}",
                    f"{d['id']} pin line {d['from']} -> {d['to']}; sha256 verified at new line; re-anchor rule-revisions.json")
        report = evaluate_revisions(root, data)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        rep.add("ERROR", "RULE_REVISION_INPUT", name, "Invalid or unavailable revision inventory")
        return
    reported_holds = set()
    for row in report["rules"]:
        ref = row["ref"]
        location = f"{ref['source']}:{ref['line']}"
        if row["status"] == "HOLD":
            reported_holds.add(row["id"])
            rep.add("ERROR", "RULE_REVISION_HOLD", location, row["id"])
        elif row["status"] == "REVIEW_REQUIRED":
            rep.add("WARN", "RULE_REVISION_REVIEW", location, row["id"])
    for edge in report["edges"]:
        if edge["status"] == "HOLD" and edge["to"] not in reported_holds:
            rep.add("ERROR", "RULE_REVISION_LINK_HOLD", name, f"{edge['from']} -> {edge['to']}")


DOC_LINK_FILES = ("AGENTS.md", "GEMINI.md", "docs/agents-rules/AGENTS-INDEX.md")
MD_LINK = re.compile(r"\]\(([^)\s]+)")
BACKTICK = re.compile(r"`([^`\n]+)`")
PATH_TOKEN = re.compile(r"(?:\.agents|\.windsurf|\.codex|\.devin|agent-prompts|app|backups|configs|data|docs|main|scratch|scripts|tools|var)/[^\s`'\"]+")
INDEX_ID = re.compile(r"^\s*-\s+([A-Za-z0-9][A-Za-z0-9_.:-]+):")
SKIP_LINK = re.compile(r"[<>*$%{}]")
NO_DOC_MARK = re.compile(r"제거됨|만료됨|문서 없음|미작성|no longer exists", re.I)


def _link_target_ok(root, base_dir, target):
    target = target.split("#", 1)[0].rstrip(".,;:)/")
    if not target:
        return True  # anchor-only fragment
    return (root / target).exists() or (base_dir / target).exists()


def check_doc_links(root, rep):
    """Flag broken doc links in the entry docs (WARN only — evidence, never a gate)."""
    root = Path(root)
    for name in DOC_LINK_FILES:
        path = root / name
        lines = read_lines(str(path))
        if not lines:
            continue
        base_dir = path.parent
        for i, line in enumerate(lines, 1):
            for m in MD_LINK.finditer(line):
                t = m.group(1).split()[0]
                if re.match(r"[a-z]+:", t) or t.startswith("#") or SKIP_LINK.search(t):
                    continue
                if not _link_target_ok(root, base_dir, t):
                    rep.add("WARN", "DOC_LINK_DEAD", f"{name}:{i}", f"markdown link target missing: {t[:120]}")
            seen = set()
            for m in BACKTICK.finditer(line):
                for t in PATH_TOKEN.findall(m.group(1)):
                    t = t.rstrip(".,;:)")
                    if t in seen or SKIP_LINK.search(t):
                        continue
                    seen.add(t)
                    if not _link_target_ok(root, base_dir, t):
                        rep.add("WARN", "DOC_LINK_DEAD", f"{name}:{i}", f"backticked path missing: {t[:120]}")
            if name.endswith("AGENTS-INDEX.md"):
                if re.match(r"^\s*-\s*\[", line) and not NO_DOC_MARK.search(line):
                    for t in PATH_TOKEN.findall(line):
                        t = t.rstrip(".,;:)")
                        if t in seen or SKIP_LINK.search(t):
                            continue
                        seen.add(t)
                        if not _link_target_ok(root, base_dir, t):
                            rep.add("WARN", "DOC_LINK_DEAD", f"{name}:{i}",
                                    f"index path missing: {t[:120]}")
                im = INDEX_ID.match(line)
                if im and not NO_DOC_MARK.search(line):
                    doc = root / "docs/agents-rules" / (im.group(1) + ".md")
                    if not doc.is_file():
                        alt = next((t.rstrip(".,;:)") for t in PATH_TOKEN.findall(line)
                                    if _link_target_ok(root, base_dir, t.rstrip(".,;:)"))), None)
                        rule = "DOC_LINK_REDIRECT" if alt else "DOC_LINK_DEAD"
                        msg = f"index id {im.group(1)} has no docs/agents-rules/{im.group(1)}.md"
                        if alt:
                            msg += f"; points to {alt}"
                        rep.add("WARN", rule, f"{name}:{i}", msg)


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.dirname(here))
    ap.add_argument("--registry", default=None)
    ap.add_argument("--json", default=None)
    ap.add_argument("--max", type=int, default=40)
    ap.add_argument("--paths", nargs="*", default=[], help="extra files/dirs (e.g. Downloads briefs) scanned as unclassified T2")
    a = ap.parse_args(argv)
    root = os.path.abspath(a.root)
    reg = load_registry(root, a.registry or os.path.join(root, "docs/agents-rules/doc-tier-registry.yaml"))
    rep = Report()
    check_rule_revisions(root, rep)
    check_anchors(root, reg, rep)
    check_geometry(root, reg, rep, [os.path.abspath(x) for x in a.paths])
    check_knobs(root, reg, rep)
    check_yaml_mirror(root, reg, rep)
    check_css_defaults(root, reg, rep, [os.path.abspath(x) for x in a.paths])
    check_ui_bounds(root, reg, rep)
    check_hint_lines(root, reg, rep, [os.path.abspath(x) for x in a.paths])
    check_range_claims(root, reg, rep, [os.path.abspath(x) for x in a.paths])
    check_page_floor(root, reg, rep, [os.path.abspath(x) for x in a.paths])
    check_no_scroll_absolute(root, reg, rep, [os.path.abspath(x) for x in a.paths])
    check_doc_links(root, rep)
    c = rep.counts()
    err = sum(v for k, v in c.items() if k.startswith("ERROR"))
    warn = sum(v for k, v in c.items() if k.startswith("WARN"))
    print(f"doc_tier_check: ERROR={err} WARN={warn} " + " ".join(f"{k}={v}" for k, v in c.items()))
    for it in rep.items[: a.max]:
        print(f"  {it['sev']} {it['rule']} {it['where']} | {it['msg']}")
    if len(rep.items) > a.max:
        print(f"  ... {len(rep.items) - a.max} more (use --json)")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({"counts": c, "error": err, "warn": warn, "items": rep.items}, f, ensure_ascii=False, indent=1)
    return 1 if err else 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main())
