# -*- coding: utf-8 -*-
"""pc_audit 감사기 — 1회 실행형(타이머 트리거). 상주 루프 없음.

collect.ps1 스냅샷 -> configs/pc_audit/rules.json 모순 규칙 평가 ->
var/pc-audit/latest.json + digest-YYYYMMDD.md + AUTO_WATCH 호환 한 줄.
urgent만 data/agent-queue/BROADCAST.md에 1줄(동일 id 24h 중복 억제).
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pca_common as pc  # noqa: E402

SCHEMA = "awx.pc-audit.latest.v1"
LEASED_PORT_STATES = {"acquired", "active", "leased", "running", "started", "verified", "health"}


def _probe_status(snap, name):
    p = (snap.get("probes") or {}).get(name) or {}
    return p.get("status")


def _pid_of(snap, port):
    for l in snap.get("listeners") or []:
        if l.get("port") == port:
            return l.get("pid")
    return None


# ---------- 모순 규칙 체크 함수 (snap, prev, params, ctx) -> evidence|None ----------

def chk_main_down(snap, prev, params, ctx):
    st = _probe_status(snap, "main18180")
    if st == 200:
        return None
    ev = {"status": st, "err": ((snap.get("probes") or {}).get("main18180") or {}).get("err")}
    prev_p = ((prev or {}).get("probes") or {}).get("main18180")
    if isinstance(prev_p, dict) and prev_p.get("status") != 200:
        # OPT-20261101: confirmed (2 consecutive ticks down) -> rule severity (urgent)
        ev["consecutive"] = True
    else:
        # OPT-20261101: single-tick blip -> info only (no BROADCAST)
        ev["_severity"] = params.get("firstFailSeverity", "info")
    return ev


def chk_main_pid_changed(snap, prev, params, ctx):
    cur, old = _pid_of(snap, 18180), _pid_of(prev or {}, 18180)
    if cur and old and cur != old:
        return {"prevPid": old, "curPid": cur}
    return None


def chk_guest_demo_on(snap, prev, params, ctx):
    hits = [k for k in ("guestNovaLocal", "guestNovaLocalConfig", "guestNovaPublic", "guestNovaPublicConfig")
            if _probe_status(snap, k) == 200]
    return {"probes": hits} if hits else None


def chk_live_test_stale(snap, prev, params, ctx):
    lt = snap.get("liveTest") or {}
    data = lt.get("data") if lt.get("exists") else None
    if not isinstance(data, dict):
        return None
    for key in ("untilKst", "until", "expiresAt", "expiresAtUtc", "endKst"):
        dt = pc.parse_kst_loose(str(data.get(key) or ""))
        if dt and dt < pc.now_kst():
            return {"field": key, "value": data.get(key), "owner": data.get("owner") or data.get("taskId")}
    return None


def chk_port_listen_no_lease(snap, prev, params, ctx):
    pl = snap.get("portLeases") or {}
    if not pl.get("ok"):
        return None  # 판정 불가 — lease 스크립트 실패는 별도 신호 없이 건너뜀
    leased = {l.get("port") for l in (pl.get("leases") or []) if str(l.get("state")) in LEASED_PORT_STATES}
    lo, hi = params.get("range", [18190, 18199])
    bad = [l for l in (snap.get("listeners") or [])
           if lo <= (l.get("port") or 0) <= hi and l.get("port") not in leased]
    return {"ports": [b.get("port") for b in bad]} if bad else None


def chk_status_ledger_mismatch(snap, prev, params, ctx):
    """journal in_progress인데 STATUS가 closed면 warn(진행 중인데 완료 표기).
    journal closed인데 STATUS가 open이면 stale 문서 — info로만."""
    warn_bad, info_bad = [], []
    for rec in snap.get("ledgerScan") or []:
        js, sv = rec.get("journalStatus"), rec.get("statusVerdict")
        if js == "in_progress" and sv == "closed":
            warn_bad.append({"task": rec.get("task"), "journal": js, "statusFile": sv})
        elif js not in (None, "in_progress") and sv == "open":
            info_bad.append({"task": rec.get("task"), "journal": js, "statusFile": sv})
    if warn_bad:
        return {"tasks": warn_bad[:10]}
    if info_bad:
        return {"tasks": info_bad[:10], "_severity": "info"}
    return None


def chk_dual_write(snap, prev, params, ctx):
    """같은 파일이 이전 실행 이후 다시 쓰여 내용이 바뀐 경우(churn)."""
    prev_map = {w.get("path"): w.get("sha256") for w in ((prev or {}).get("recentWrites") or []) if w.get("sha256")}
    churn = [w.get("path") for w in (snap.get("recentWrites") or [])
             if w.get("sha256") and w.get("path") in prev_map and prev_map[w.get("path")] != w.get("sha256")]
    return {"files": churn[:10]} if churn else None


def chk_hold_3x(snap, prev, params, ctx):
    hist = (ctx or {}).get("history") or {}
    n = params.get("count", 2)  # 이전 연속 횟수 >= 2 → 이번이 3회째
    ids = [i["id"] for i in ctx.get("preIssues", []) if (hist.get(i["id"]) or {}).get("count", 0) >= n]
    return {"issueIds": ids} if ids else None


def chk_ollama_down(snap, prev, params, ctx):
    if _probe_status(snap, "ollamaTags") is None:
        return {"err": ((snap.get("probes") or {}).get("ollamaTags") or {}).get("err")}
    return None


def chk_disk_low(snap, prev, params, ctx):
    free = ((snap.get("disk") or {}).get("freeGB"))
    if free is not None and free < params.get("warnGB", 30):
        return {"freeGB": free, "warnGB": params.get("warnGB", 30)}
    return None


def chk_disk_critical(snap, prev, params, ctx):
    free = ((snap.get("disk") or {}).get("freeGB"))
    if free is not None and free < params.get("urgentGB", 10):
        return {"freeGB": free, "urgentGB": params.get("urgentGB", 10)}
    return None


def chk_nudge_dead(snap, prev, params, ctx):
    if (snap.get("mouseNudge") or {}).get("units", 0) == 0:
        return {}
    return None


def chk_grok_absent(snap, prev, params, ctx):
    if (snap.get("grokBot") or {}).get("total", 0) == 0:
        return {}
    return None


def chk_audit_overrun(snap, prev, params, ctx):
    if (ctx or {}).get("elapsedMs", 0) > params.get("maxMs", 60000):
        return {"elapsedMs": ctx.get("elapsedMs")}
    return None


def chk_lease_expired_locks(snap, prev, params, ctx):
    exp = [l.get("topic") for l in (snap.get("editLeases") or []) if l.get("status") == "expired"]
    return {"topics": exp} if exp else None


def chk_session_stale(snap, prev, params, ctx):
    """ledger STATUS 없음 + journal 마지막 이벤트 N시간(기본 3) 경과 + 활성 lease 없음 → STALE.
    pca_common.session_stale 공유 기준 사용(relay status STALE 열과 동일)."""
    hours = float((params or {}).get("hours", 3))
    live_topics = {str(l.get("topic") or "").lower()
                   for l in (snap.get("editLeases") or [])
                   if str(l.get("status")).lower() not in ("expired", "released", "ended")}
    bad = []
    for rec in snap.get("ledgerScan") or []:
        task = str(rec.get("task") or "")
        last = pc.parse_kst_loose(str(rec.get("journalMtime") or ""))
        live = pc.task_has_live_lease(task, live_topics)
        r = pc.session_stale(has_status=bool(rec.get("statusVerdict")),
                             last_event=last, has_live_lease=live, hours=hours)
        if r["stale"]:
            bad.append({"task": task, "journalAgeHours": r["journalAgeHours"]})
    return {"tasks": bad[:10]} if bad else None


def chk_debug_growth(snap, prev, params, ctx):
    cur = (snap.get("varDebug") or {}).get("bytes") or 0
    old = ((prev or {}).get("varDebug") or {}).get("bytes")
    if old and cur - old > params.get("growthBytes", 20 * 1024 * 1024):
        return {"curBytes": cur, "prevBytes": old}
    return None


CHECKS = {
    "main_down": chk_main_down,
    "main_pid_changed": chk_main_pid_changed,
    "guest_demo_on": chk_guest_demo_on,
    "live_test_stale": chk_live_test_stale,
    "port_listen_no_lease": chk_port_listen_no_lease,
    "status_ledger_mismatch": chk_status_ledger_mismatch,
    "dual_write": chk_dual_write,
    "hold_3x": chk_hold_3x,
    "ollama_down": chk_ollama_down,
    "disk_low": chk_disk_low,
    "disk_critical": chk_disk_critical,
    "nudge_dead": chk_nudge_dead,
    "grok_absent": chk_grok_absent,
    "audit_overrun": chk_audit_overrun,
    "lease_expired_locks": chk_lease_expired_locks,
    "session_stale": chk_session_stale,
    "debug_growth": chk_debug_growth,
}


def evaluate_rules(snap, prev, rules_cfg, history):
    """규칙 평가 → issues 리스트. hold_3x는 다른 이슈 평가 후 마지막에."""
    issues = []
    hold_params = None
    for rule in rules_cfg.get("rules", []):
        fn = CHECKS.get(rule.get("check"))
        if not fn:
            continue
        if rule["check"] == "hold_3x":
            hold_params = rule
            continue
        ev = fn(snap, prev, rule.get("params") or {}, {})
        if ev is None:
            continue
        sev = ev.pop("_severity", None) or rule.get("severity", "info")
        issues.append({"id": rule["id"], "severity": sev, "desc": rule.get("desc", ""), "evidence": ev})
    if hold_params:
        ctx = {"history": history, "preIssues": issues}
        ev = CHECKS["hold_3x"](snap, prev, hold_params.get("params") or {}, ctx)
        if ev is not None:
            issues.append({"id": hold_params["id"], "severity": hold_params.get("severity", "warn"),
                           "desc": hold_params.get("desc", ""), "evidence": ev})
    return issues


def update_history(history, issues):
    """연속 출현 카운터 — 이번에 나온 id만 +1, 나머지는 리셋."""
    cur = {i["id"] for i in issues}
    for key in list(history.keys()):
        if key not in cur:
            del history[key]
    for iid in cur:
        ent = history.get(iid) or {"count": 0}
        ent["count"] = ent.get("count", 0) + 1
        ent["last"] = pc.iso()
        history[iid] = ent
    return history


def run_collect(root, out_dir, timeout=70):
    """collect.ps1 실행 → 스냅샷 dict. 실패 시 collectError만 담긴 스냅샷."""
    collect = os.path.join(root, "scripts", "pc_audit", "collect.ps1")
    out_json = os.path.join(out_dir, "collect-last.json")
    # The periodic snapshot leaves the repository-wide camera backup search to manual runs.
    cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
           "-File", collect, "-Root", root, "-Out", out_json, "-SkipWatchcamBackupInventory"]
    try:
        subprocess.run(cmd, timeout=timeout, capture_output=True, text=True)
    except (subprocess.TimeoutExpired, OSError) as e:
        return {"schema": "awx.pc-audit.collect.v1", "collectError": str(e)[:200],
                "ts": pc.iso(), "probes": {}, "listeners": [], "processes": []}
    snap = pc.read_json(out_json)
    if not isinstance(snap, dict):
        return {"schema": "awx.pc-audit.collect.v1", "collectError": "empty/invalid collect json",
                "ts": pc.iso(), "probes": {}, "listeners": [], "processes": []}
    return snap


def build_autowatch_line(snap, issues, task_name):
    """AUTO_WATCH 호환 한 줄(기존 compact 형식)."""
    st = _probe_status(snap, "main18180") or "ERR"
    pid = _pid_of(snap, 18180) or "-"
    gl = _probe_status(snap, "guestNovaLocal") or "ERR"
    gp = _probe_status(snap, "guestNovaPublic") or "ERR"
    lt = "yes" if (snap.get("liveTest") or {}).get("exists") else "no"
    p9 = sorted(l["port"] for l in (snap.get("listeners") or []) if 18190 <= l.get("port", 0) <= 18199)
    grok = snap.get("grokBot") or {}
    gtxt = ("pid=%s conns=%s" % (grok.get("mainPids", ["?"])[0] if grok.get("mainPids") else "?", grok.get("conns", 0))) \
        if grok.get("total", 0) > 0 else "absent"
    ntxt = "alive" if (snap.get("mouseNudge") or {}).get("units", 0) > 0 else "dead"
    leases = len(snap.get("editLeases") or [])
    itxt = ",".join(i["id"] for i in issues if i["severity"] != "info") or "none-new"
    return ("- %s KST | 18180=%s pid=%s | guest-demo=%s/%s | live-test=%s | 1819x=%s | grok=%s | nudge=%s | leases=%d | issues=%s | auto(sched:%s)"
            % (pc.now_kst().strftime("%H:%M"), st, pid, gl, gp, lt, ",".join(map(str, p9)) or "0",
               gtxt, ntxt, leases, itxt, task_name))


def resolve_autowatch_md(cfg):
    pat = cfg.get("autowatchMdGlob") or r"C:\Users\nninn\Downloads\AUTO_WATCH_*.md"
    files = [f for f in glob.glob(pat) if os.path.isfile(f)]
    if files:
        return max(files, key=os.path.getmtime)
    return pc.now_kst().strftime(pat.replace("*", "%Y%m%d"))


def regen_digest(out_dir, runs_path, digest_path, datestr):
    runs = []
    if os.path.exists(runs_path):
        with open(runs_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        runs.append(json.loads(line))
                    except ValueError:
                        pass
    lines = ["# pc_audit digest %s" % datestr, "",
             "| 시각 | 18180 | live-test | 이슈 |", "|---|---|---|---|"]
    for r in runs:
        lines.append("| %s | %s | %s | %s |" % (
            r.get("time", "?"), r.get("main", "?"), r.get("liveTest", "?"),
            ", ".join("%s(%s)" % (i["id"], i["severity"]) for i in r.get("issues", [])) or "none"))
    counts = {}
    for r in runs:
        for i in r.get("issues", []):
            counts[i["id"]] = counts.get(i["id"], 0) + 1
    lines += ["", "## 이슈 집계"] + (["- %s: %d회" % (k, v) for k, v in sorted(counts.items())] or ["- 없음"])
    urg = [i for r in runs for i in r.get("issues", []) if i["severity"] == "urgent"]
    lines += ["", "## urgent"] + (["- %s %s" % (r.get("time"), i["id"]) for r in runs for i in r.get("issues", []) if i["severity"] == "urgent"] or ["- 없음"])
    pc.write_text(digest_path, "\n".join(lines) + "\n")
    return len(runs), len(urg)


def broadcast_urgent(root, out_dir, issues):
    dedup_path = os.path.join(out_dir, "broadcast-dedup.json")
    dedup = pc.read_json(dedup_path, {}) or {}
    bpath = os.path.join(root, "data", "agent-queue", "BROADCAST.md")
    sent = 0
    now = pc.now_kst()
    for i in issues:
        if i["severity"] != "urgent":
            continue
        last = pc.parse_kst_loose(str(dedup.get(i["id"], "")))
        if last and (now - last).total_seconds() < 24 * 3600:
            continue
        line = "\n## %s KST [pc_audit] URGENT %s: %s\n" % (
            now.strftime("%Y-%m-%d %H:%M"), i["id"], i.get("desc", ""))
        try:
            pc.append_text(bpath, line)
            dedup[i["id"]] = pc.iso(now)
            sent += 1
        except OSError:
            pass
    pc.write_json(dedup_path, dedup)
    return sent


def run_audit(root, digest_only=False):
    out_dir = os.path.join(root, "var", "pc-audit")
    os.makedirs(out_dir, exist_ok=True)
    rules_cfg = pc.read_json(os.path.join(root, "configs", "pc_audit", "rules.json"), {}) or {}
    prev_latest = pc.read_json(os.path.join(out_dir, "latest.json"), {}) or {}
    prev_snap = prev_latest.get("collect") or {}
    history_path = os.path.join(out_dir, "issues-history.json")
    history = pc.read_json(history_path, {}) or {}

    datestr = pc.now_kst().strftime("%Y%m%d")
    runs_path = os.path.join(out_dir, "runs-%s.jsonl" % datestr)
    digest_path = os.path.join(out_dir, "digest-%s.md" % datestr)

    if digest_only:
        n, u = regen_digest(out_dir, runs_path, digest_path, datestr)
        return {"digestOnly": True, "runs": n, "urgent": u, "digest": digest_path}

    t0 = time.monotonic()
    snap = run_collect(root, out_dir, timeout=int(rules_cfg.get("collectTimeoutSec", 70)))
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    ctx = {"elapsedMs": elapsed_ms}
    issues = evaluate_rules(snap, prev_snap, rules_cfg, history)
    if elapsed_ms > int((rules_cfg.get("runBudgetMs") or 60000)):
        issues.append({"id": "audit_overrun", "severity": "warn",
                       "desc": "감사 실행이 60s 예산 초과", "evidence": {"elapsedMs": elapsed_ms}})
    history = update_history(history, issues)
    pc.write_json(history_path, history)

    counts = {"info": 0, "warn": 0, "urgent": 0}
    for i in issues:
        counts[i["severity"]] = counts.get(i["severity"], 0) + 1
    task_name = rules_cfg.get("taskName", "DEMO1PcAudit")
    line = build_autowatch_line(snap, issues, task_name)
    aw_path = resolve_autowatch_md(rules_cfg)
    try:
        pc.append_text(aw_path, line + "\n")
    except OSError:
        aw_path = None

    latest = {
        "schema": SCHEMA, "ts": pc.iso(), "elapsedMs": elapsed_ms,
        "issues": issues, "counts": counts,
        "autowatchLine": line, "autowatchMd": aw_path,
        "collect": snap,
    }
    pc.write_json(os.path.join(out_dir, "latest.json"), latest)

    run_rec = {"time": pc.now_kst().strftime("%H:%M"), "main": _probe_status(snap, "main18180") or "ERR",
               "liveTest": "yes" if (snap.get("liveTest") or {}).get("exists") else "no",
               "issues": issues, "elapsedMs": elapsed_ms}
    try:
        pc.append_text(runs_path, json.dumps(run_rec, ensure_ascii=False) + "\n")
    except OSError:
        pass
    regen_digest(out_dir, runs_path, digest_path, datestr)
    sent = broadcast_urgent(root, out_dir, issues)
    return {"latest": os.path.join(out_dir, "latest.json"), "digest": digest_path,
            "issues": len(issues), "counts": counts, "broadcastSent": sent,
            "autowatchMd": aw_path, "elapsedMs": elapsed_ms}


def main(argv=None):
    ap = argparse.ArgumentParser(description="pc_audit 1회 감사 (타이머 트리거)")
    ap.add_argument("--root", default=".")
    ap.add_argument("--digest-only", action="store_true")
    ap.add_argument("--no-mutex", action="store_true", help="테스트용: 단일 인스턴스 가드 생략")
    ap.add_argument("--collect-json", default=None, help="테스트용: collect.ps1 대신 이 JSON 스냅샷 사용")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)

    mtx = pc.Mutex(pc.MUTEX_AUDIT)
    if not args.no_mutex:
        if not mtx.acquire():
            print("MUTEX_SKIP another DEMO1PcAudit instance is running")
            return pc.MUTEX_EXIT
    try:
        if args.collect_json:
            # 테스트 주입 경로 — collect 생략
            out_dir = os.path.join(root, "var", "pc-audit")
            os.makedirs(out_dir, exist_ok=True)
            rules_cfg = pc.read_json(os.path.join(root, "configs", "pc_audit", "rules.json"), {}) or {}
            prev_snap = (pc.read_json(os.path.join(out_dir, "latest.json"), {}) or {}).get("collect") or {}
            history_path = os.path.join(out_dir, "issues-history.json")
            history = pc.read_json(history_path, {}) or {}
            snap = pc.read_json(args.collect_json, {}) or {}
            issues = evaluate_rules(snap, prev_snap, rules_cfg, history)
            pc.write_json(history_path, update_history(history, issues))
            line = build_autowatch_line(snap, issues, rules_cfg.get("taskName", "DEMO1PcAudit"))
            latest = {"schema": SCHEMA, "ts": pc.iso(), "elapsedMs": 0, "issues": issues,
                      "counts": {s: sum(1 for i in issues if i["severity"] == s) for s in ("info", "warn", "urgent")},
                      "autowatchLine": line, "autowatchMd": None, "collect": snap}
            pc.write_json(os.path.join(out_dir, "latest.json"), latest)
            print(json.dumps({"latest": os.path.join(out_dir, "latest.json"), "issues": len(issues)},
                             ensure_ascii=False))
            return 0
        result = run_audit(root, digest_only=args.digest_only)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    finally:
        mtx.release()


if __name__ == "__main__":
    sys.exit(main())
