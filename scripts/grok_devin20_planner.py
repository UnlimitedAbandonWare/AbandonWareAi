#!/usr/bin/env python3
"""grok_devin20_planner.py - build validated <=20-worker file-disjoint Devin plans.

Codex/Sol hands a worker spec JSON; this tool normalizes it into a
devin_offload_cli-compatible plan ({"tasks": [...]}), proves the edit scopes are
pairwise file-disjoint, and renders PASTE_DEVIN_<date>_<id>_<slug>.txt briefs
carrying the agy_devin STANDARD_SKILL_PRESET header + dispatch_20x_devin anchors.

Spec shape (all fields optional except a goal source):
  {"date": "YYYYMMDD",
   "workers": [{"id": "01", "slug": "chat-split", "title": "...",
                "goal"|"desc"|"description": "...",
                "allowed_paths"|"paths"|"files"|"allow": ["..."],
                "acceptance"|"accept"|"checks": ["..."],
                "access": "edit"|"read-only", "context": "...",
                "ledger": "...", "steps": ["..."]}]}
{'tasks': [...]} or a bare worker list also load. For edit workers the tool
appends data/agent-handoff/devin-<date>-<id>-<slug> to allowed_paths so every
worker owns a disjoint evidence ledger (disable with --no-auto-ledger).

Subcommands:
  plan           spec -> normalized plan JSON on stdout (and --out file);
                 exits 1 on any spec issue or scope overlap, so an emitted
                 plan always passes `devin_offload_cli.py plan-check --plan`.
  render-briefs  spec -> PASTE_DEVIN_*.txt files, one per worker.
  validate       report only: worker cap, id/slug uniqueness, rejected or
                 secret-like paths, acceptance counts, scope overlap.
  self-test      offline invariant checks (no repo writes).

Every subcommand prints one JSON object on stdout. Exit 0 = ok, 1 = failed
checks, 2 = usage. Stdlib only, `python -B` + UTF-8 safe on PowerShell 5.1.
"""
import argparse
import json
import os
import re
import sys
import tempfile
import time

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
FLEET_MAX = 20
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,16}$")
DATE_RE = re.compile(r"^\d{8}$")
BRIEF_NAME_RE = re.compile(
    r"^PASTE_DEVIN_\d{8}_[A-Za-z0-9_-]+_[a-z0-9][a-z0-9-]*\.txt$")

try:
    import devin_offload_cli as offload
except ImportError:
    try:
        from scripts import devin_offload_cli as offload
    except ImportError:
        offload = None

_FALLBACK_PRESET = "@demo1-vibe-max-agency"


def skill_preset():
    """STANDARD_SKILL_PRESET from scripts/agy_devin.py (lazy, literal fallback)."""
    for mod in ("agy_devin", "scripts.agy_devin"):
        try:
            m = __import__(mod, fromlist=["STANDARD_SKILL_PRESET"])
            return str(getattr(m, "STANDARD_SKILL_PRESET", "")) or _FALLBACK_PRESET
        except Exception:
            continue
    return _FALLBACK_PRESET


def _pick(raw, *keys, default=None):
    for k in keys:
        v = raw.get(k)
        if v not in (None, ""):
            return v
    return default


def slugify(text, fallback):
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return s[:60].strip("-") or fallback


def load_spec(path):
    """(meta, workers, err); accepts {'workers':[...]}, {'tasks':[...]} or a list."""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        return {}, None, "spec_unreadable: %s" % exc
    if isinstance(data, list):
        return {"date": ""}, data, None
    if not isinstance(data, dict):
        return {}, None, "spec must be a JSON object or a worker list"
    workers = data.get("workers") or data.get("tasks")
    if not isinstance(workers, list) or not workers:
        return dict(data), None, "spec has no workers"
    return dict(data), workers, None


def _load_workers(args):
    """(meta, workers, err) from inline --task JSON list or a --spec file."""
    tasks = []
    for x in getattr(args, "task", None) or []:
        try:
            tasks.append(json.loads(x))
        except ValueError as exc:
            return {}, None, "invalid --task JSON: %s" % exc
    if tasks:
        return {"date": ""}, tasks, None
    if getattr(args, "spec", None):
        return load_spec(args.spec)
    return {}, None, "no input: pass --spec or --task"


def _resolve_date(args, meta):
    d = str(getattr(args, "date", "") or "") or str(meta.get("date") or "")
    return d if DATE_RE.match(d) else time.strftime("%Y%m%d")


def normalize_worker(raw, idx, date, auto_ledger=True):
    """Spec worker -> {id, slug, ledger, task, norm, issues, steps}."""
    w = dict(raw) if isinstance(raw, dict) else {}
    wid = str(_pick(w, "id", "worker", default="") or "%02d" % (idx + 1))
    slug = slugify(_pick(w, "slug", "name", default="")
                   or _pick(w, "title", "goal", default="") or wid,
                   "w%02d" % (idx + 1))
    ledger = str(_pick(w, "ledger", default="")
                 or "data/agent-handoff/devin-%s-%s-%s" % (date, wid, slug))
    paths = [str(p) for p in
             (_pick(w, "allowed_paths", "paths", "files", "allow", default=[]) or [])]
    access = "read-only" if str(w.get("access") or "edit").lower().startswith("read") else "edit"
    if access == "edit" and auto_ledger and ledger not in paths:
        paths.append(ledger)
    task = {"title": str(_pick(w, "title", default="") or ""),
            "goal": str(_pick(w, "goal", "desc", "description", default="") or ""),
            "context": str(w.get("context") or ""), "access": access,
            "allowed_paths": paths,
            "acceptance": [str(a) for a in (_pick(
                w, "acceptance", "accept", "checks", default=[]) or [])]}
    for key in ("model", "priority", "difficulty"):
        if w.get(key) not in (None, ""):
            task[key] = w[key]
    issues = []
    if not ID_RE.match(wid):
        issues.append("bad worker id %r (want [A-Za-z0-9_-]{1,16})" % wid)
    if offload is None:
        issues.append("devin_offload_cli_missing")
        norm = task
    else:
        norm, probs = offload.validate_task(task)
        issues += probs
    for key in ("worker", "after", "dependsOn", "depends_on", "on_failure", "existing_run_id"):
        if w.get(key) not in (None, "", []):
            norm[key] = w[key]
    return {"id": wid, "slug": slug, "ledger": ledger, "task": task,
            "norm": norm, "issues": issues,
            "steps": [str(s) for s in (w.get("steps") or []) if str(s).strip()]}


def evaluate(workers, date, auto_ledger=True):
    """Whole-spec evaluation -> (worker dicts, issues, conflicts)."""
    issues, norms, out = [], [], []
    if not workers:
        issues.append("spec has no workers")
        workers = []
    if len(workers) > FLEET_MAX:
        issues.append("fleet cap exceeded: %d workers > %d"
                      % (len(workers), FLEET_MAX))
    seen_ids, seen_slugs = set(), set()
    for i, raw in enumerate(workers):
        wk = normalize_worker(raw, i, date, auto_ledger)
        out.append(wk)
        issues += ["worker[%s] %s" % (wk["id"], x) for x in wk["issues"]]
        for seen, key, val in ((seen_ids, "id", wk["id"]),
                               (seen_slugs, "slug", wk["slug"])):
            if val in seen:
                issues.append("worker[%s] duplicate %s %r" % (wk["id"], key, val))
            seen.add(val)
        norms.append(wk["norm"])
    conflicts = [] if (issues or offload is None) else offload.plan_conflicts(norms)
    return out, issues, conflicts


def _eval_args(args):
    """(wks, issues, conflicts, date, load_err); load_err set when no spec parsed."""
    meta, workers, err = _load_workers(args)
    if err:
        return None, [err], [], "", err
    date = _resolve_date(args, meta)
    wks, issues, conflicts = evaluate(
        workers, date, auto_ledger=not getattr(args, "no_auto_ledger", False))
    return wks, issues, conflicts, date, ""


def _summary(wk):
    n = wk["norm"]
    return {"id": wk["id"], "slug": wk["slug"], "title": n["title"],
            "access": n["access"], "allowed_paths": n["allowed_paths"],
            "acceptanceCount": len(n["acceptance"]), "ledger": wk["ledger"]}


def cmd_validate(args):
    wks, issues, conflicts, date, _ = _eval_args(args)
    out = {"ok": bool(wks) and not issues and not conflicts, "date": date,
           "workerCount": len(wks or []), "issues": issues,
           "conflicts": conflicts,
           "workers": [_summary(w) for w in (wks or [])]}
    return (0 if out["ok"] else 1), out


def cmd_plan(args):
    wks, issues, conflicts, date, load_err = _eval_args(args)
    if wks is None or issues or conflicts:
        return 1, {"ok": False, "date": date, "issues": issues,
                   "conflicts": conflicts,
                   "reason": load_err or "plan_validation_failed"}
    norms = [w["norm"] for w in wks]
    out = {"ok": True, "date": date, "count": len(norms), "tasks": norms,
           "workers": [_summary(w) for w in wks],
           "issues": [], "conflicts": []}
    if getattr(args, "out", None):
        try:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump({"tasks": norms}, f, ensure_ascii=False, indent=2)
            out["written"] = args.out
        except OSError as exc:
            return 1, {"ok": False, "reason": "plan_write_failed:%s" % exc}
    return 0, out


def brief_filename(wk, date):
    return "PASTE_DEVIN_%s_%s_%s.txt" % (date, wk["id"], wk["slug"])


def render_brief(wk, date, preset=None):
    """PASTE_DEVIN text: skill preset header + dispatch_20x_devin anchor block."""
    norm = wk["norm"]
    files_line = ", ".join(norm["allowed_paths"]) or "(read-only; no source edits)"
    ledger_win = wk["ledger"].replace("/", "\\")
    steps = [norm["goal"]] + wk["steps"] + [
        "작업 완료 시 stdout에 STATUS: DONE을 출력하고 %s\\result.md|result.json에 "
        "명령·종료코드·file:line 근거를 기록하라." % ledger_win]
    steps_block = "\n".join("%d. %s" % (i + 1, s) for i, s in enumerate(steps))
    accept_block = "\n".join("- %s" % a for a in norm["acceptance"])
    return """%s
# PASTE_DEVIN_%s_%s_%s
- Project Root: %s
외부 API: 0회 (실호출 0)
ledger: %s\\

## 0. 한 줄 목표
%s

## 📌 필수 불변 앵커 (문서 미열람 환각 방지 타점)
- [VERIFY_TRUTH] 현재 경로와 소유자를 확인한다. 사양 후보와 제품 검증 결과를 구분하고, 미실행 확인은 NOT_RUN과 이유를 명시한다.
- [SINGLE_TURN_AUTO] 사용자는 1턴만 발화 후 부재하므로 중간 질문/확인/선택지 카드 제시 절대 금지.
- [GIT_LOCAL_FIRST] git push/pull/fetch/merge/rebase/reset/clean 및 git add -A 전면 금지.
- [SECRETS_NEVER] .env*/.secrets*/auth.json/토큰·비밀값은 열람·출력·로그·커밋 전면 금지.

수정 허용: %s

## 작업 지침
%s

Acceptance:
%s
""" % (preset or skill_preset(), date, wk["id"], wk["slug"], REPO,
       ledger_win, norm["title"], files_line, steps_block, accept_block)


def _write_briefs(wks, date, out_dir, dry_run=False):
    """Render + optionally write PASTE_DEVIN files; returns (rows, err)."""
    rows, preset = [], skill_preset()
    for wk in wks:
        name = brief_filename(wk, date)
        path = os.path.join(out_dir, name)
        rows.append({"id": wk["id"], "slug": wk["slug"], "name": name,
                     "path": path, "content": render_brief(wk, date, preset)})
    if dry_run:
        return rows, None
    try:
        os.makedirs(out_dir, exist_ok=True)
        for r in rows:
            tmp = r["path"] + ".tmp.%d" % os.getpid()
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(r["content"])
            os.replace(tmp, r["path"])
    except OSError as exc:
        return rows, "brief_write_failed:%s" % exc
    return rows, None


def cmd_render_briefs(args):
    wks, issues, conflicts, date, load_err = _eval_args(args)
    if wks is None or issues or conflicts:
        return 1, {"ok": False, "date": date, "issues": issues,
                   "conflicts": conflicts,
                   "reason": load_err or "plan_validation_failed"}
    out_dir = args.out_dir or os.path.join(
        REPO, "data", "agent-handoff", "devin-specs-%s" % date, "briefs")
    rows, err = _write_briefs(wks, date, out_dir, dry_run=args.dry_run)
    if err:
        return 1, {"ok": False, "reason": err}
    return 0, {"ok": True, "date": date, "outDir": out_dir, "count": len(rows),
               "dryRun": bool(args.dry_run),
               "briefs": [{"id": r["id"], "slug": r["slug"], "name": r["name"],
                           "path": r["path"], "bytes": len(r["content"].encode("utf-8"))}
                          for r in rows]}


def _self_test_checks():
    """Offline invariant checks; each returns (name, ok, detail)."""
    rows = [("offload_import", offload is not None, ""),
            ("fleet_max_20", FLEET_MAX == 20, str(FLEET_MAX))]
    preset = skill_preset().strip()
    rows.append(("preset_header",
                 bool(preset) and preset.startswith("@"),
                 "%d tokens" % len(preset.split())))
    date = "20990101"

    def good(i=1, **over):
        w = {"slug": "w%02d-task" % i,
             "goal": "apply a focused scoped fix to the sample target file %d" % i,
             "paths": ["scripts/sample_%d.py" % i],
             "acceptance": ["python -B scripts/check_%d.py -> PASS" % i]}
        w.update(over)
        return w

    if offload is not None:
        wk, iss, conf = evaluate([good(1), good(2)], date)
        rows.append(("eval_clean", not iss and not conf, ";".join(iss)))
        rows.append(("auto_ledger",
                     any(p.startswith("data/agent-handoff/devin-%s-" % date)
                         for p in wk[0]["norm"]["allowed_paths"]), ""))
        _, iss2, _ = evaluate([good(1, paths=[".env"])], date)
        rows.append(("secret_path_rejected",
                     any("secret_like" in x for x in iss2), ";".join(iss2)))
        _, iss3, conf3 = evaluate([good(1), good(2, paths=["scripts/sample_1.py"])], date)
        rows.append(("conflict_detected", not iss3 and bool(conf3), ""))
        _, iss4, _ = evaluate([good(1), good(2, slug=wk[0]["slug"])], date)
        rows.append(("dup_slug_flagged", any("duplicate slug" in x for x in iss4), ""))
        _, iss5, _ = evaluate([good(1, goal="short")], date)
        rows.append(("short_goal_flagged", any("goal too short" in x for x in iss5), ""))
        _, iss6, _ = evaluate([good(i) for i in range(FLEET_MAX + 1)], date)
        rows.append(("fleet_cap_flagged", any("fleet cap" in x for x in iss6), ""))
        text = render_brief(wk[0], date, preset)
        rows.append(("brief_has_preset", text.startswith(preset), ""))
        rows.append(("brief_anchors",
                     "수정 허용:" in text and "Acceptance:" in text
                     and "[SECRETS_NEVER]" in text, ""))
        rows.append(("brief_goal", "focused scoped fix" in text, ""))
        rows.append(("brief_utf8", bool(text.encode("utf-8")), ""))
        rows.append(("brief_name_shape",
                     bool(BRIEF_NAME_RE.match(brief_filename(wk[0], date))),
                     brief_filename(wk[0], date)))
        with tempfile.TemporaryDirectory() as td:
            rows_w, err = _write_briefs(wk, date, td)
            ok = (err is None and
                  all(os.path.isfile(r["path"]) for r in rows_w))
            rows.append(("brief_files_written", ok, err or td))
    parser = build_parser()
    rows.append(("parse_self_test",
                 parser.parse_args(["self-test", "--json"]).cmd == "self-test", ""))
    ns = parser.parse_args(["plan", "--spec", "s.json", "--out", "p.json"])
    rows.append(("parse_plan", ns.cmd == "plan" and ns.out == "p.json", ""))
    ns = parser.parse_args(["render-briefs", "--spec", "s.json", "--dry-run"])
    rows.append(("parse_render", ns.cmd == "render-briefs" and ns.dry_run, ""))
    ns = parser.parse_args(["validate", "--spec", "s.json", "--date", "20260101"])
    rows.append(("parse_validate", ns.cmd == "validate" and ns.date == "20260101", ""))
    return rows


def cmd_self_test(args):
    checks = [{"name": n, "ok": bool(ok), "detail": str(d)}
              for n, ok, d in _self_test_checks()]
    ok = all(c["ok"] for c in checks)
    out = {"ok": ok, "tool": os.path.abspath(__file__),
           "python": sys.version.split()[0], "repo": REPO,
           "fleetMax": FLEET_MAX, "checks": checks}
    return (0 if ok else 1), out


def _add_spec_io(p):
    p.add_argument("--spec",
                   help="worker spec JSON: {'date','workers':[...]} (also {'tasks':[...]}/list)")
    p.add_argument("--task", action="append", default=[],
                   help="inline worker JSON, repeatable")
    p.add_argument("--date", default="",
                   help="YYYYMMDD stamp for briefs/ledgers (default: spec.date or today)")
    p.add_argument("--no-auto-ledger", action="store_true",
                   help="do not append the per-worker evidence ledger to edit paths")


def build_parser():
    ap = argparse.ArgumentParser(
        description="Validated <=20-worker file-disjoint Devin plan + PASTE_DEVIN brief builder")
    sp = ap.add_subparsers(dest="cmd")
    p = sp.add_parser("plan", help="emit devin_offload_cli-compatible tasks JSON")
    _add_spec_io(p)
    p.add_argument("--out", help="also write {'tasks': [...]} plan JSON here")
    r = sp.add_parser("render-briefs", help="write PASTE_DEVIN_<date>_<id>_<slug>.txt files")
    _add_spec_io(r)
    r.add_argument("--out-dir", help="default data/agent-handoff/devin-specs-<date>/briefs")
    r.add_argument("--dry-run", action="store_true", help="render but do not write files")
    v = sp.add_parser("validate", help="spec report: caps, dup ids, secret paths, overlap")
    _add_spec_io(v)
    t = sp.add_parser("self-test", help="offline invariant checks")
    t.add_argument("--json", action="store_true", help="output JSON (default already)")
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    handlers = {"plan": cmd_plan, "render-briefs": cmd_render_briefs,
                "validate": cmd_validate, "self-test": cmd_self_test}
    if args.cmd not in handlers:
        build_parser().print_help()
        return 2
    code, out = handlers[args.cmd](args)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
