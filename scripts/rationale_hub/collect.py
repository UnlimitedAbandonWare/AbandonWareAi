#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""collect - hourly agent-trace snapshot + 5-minute scheduled-task health sampling.

Outputs under var/rationale-hub/: hourly/<yyyymmdd-HH>.json|.md, latest.json, metrics.jsonl, task_health.jsonl.
Read-only towards the repo and the other agents' files.  Windows-only samplers degrade to empty on other OSes.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rat_core as core  # noqa: E402

TOOLS = Path(os.environ.get("RAT_TOOLS", r"C:\Users\nninn\grokbot-tools"))
DEVIN_RUNS = Path(os.environ.get("RAT_DEVIN_RUNS", str(TOOLS / "devin-dispatch" / "runs")))
CODEX_RUNS = Path(os.environ.get("RAT_CODEX_RUNS", str(core.ROOT / "var" / "grokbot-codex-runs")))
DEVIN_QUEUE = Path(os.environ.get("RAT_DEVIN_QUEUE", str(core.ROOT / "data" / "agent-queue" / "devin.md")))
DISPATCH_CFG = TOOLS / "devin-dispatch" / "dispatch.config.json"
BACKUP_DIRS = [TOOLS, TOOLS / "devin-dispatch", TOOLS / "codex-dispatch", TOOLS / "memhub" / "scripts",
               core.ROOT / "scripts", core.ROOT / "configs"]
# 0 ok, 267009 running, 267010 disabled, 267011 never run, 267014 terminated by user,
# 2147946720 (0x800710E0) = a repeat/logon trigger was refused because MultipleInstances=IgnoreNew and the task is already running (not a failure).
OK_TASK_RESULTS = {0, 267009, 267011, 267014, 267010, 2147946720}
TASK_NOISE = re.compile(r"(?i)^(microsoft|google|adobe|onedrive|nvidia|msi|vigem|edge|optimize|user_feed)")
UTC = timezone.utc


def run_ps(script: str, timeout: int = 60) -> str:
    if os.name != "nt":
        return ""
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
                       capture_output=True, timeout=timeout)
    return r.stdout.decode("utf-8", "replace")


def pct(n: int, d: int) -> float | None:
    return round(100.0 * n / d, 1) if d else None


# ------------------------------------------------------------ git
def _index_lock() -> dict:
    p = core.ROOT / ".git" / "index.lock"
    try:
        st = p.stat()
        return {"present": True, "age_h": round((time.time() - st.st_mtime) / 3600, 1), "size": st.st_size}
    except OSError:
        return {"present": False}


def git_metrics(now: datetime) -> dict:
    out: dict = {}
    try:
        fmt = "%H%x1f%cI%x1f%an%x1f%s%x1f%B%x1e"
        raw = core.git_out("log", "--since=26 hours ago", f"--format={fmt}", "--no-merges", timeout=90)
        commits = []
        for ent in raw.split("\x1e"):
            ent = ent.strip("\n")
            if not ent:
                continue
            p = ent.split("\x1f")
            if len(p) < 5:
                continue
            parsed = core.parse_commit_message(p[4])
            commits.append({"sha": p[0][:12], "ts": p[1], "author": p[2], "subj": p[3], "why": bool(parsed["why"]),
                            "agent": parsed["trailers"].get("Agent") or ""})
        cut1 = now - timedelta(hours=1)
        cut24 = now - timedelta(hours=24)

        def parse_ts(s):
            try:
                return datetime.fromisoformat(s)
            except ValueError:
                return now - timedelta(days=9)

        c1 = [c for c in commits if parse_ts(c["ts"]) >= cut1]
        c24 = [c for c in commits if parse_ts(c["ts"]) >= cut24]
        # note list is "<note-blob> <commit>" pairs
        pairs = [ln.split() for ln in core.git_out("notes", "--ref", core.NOTES_REF, "list").splitlines() if ln.strip()]
        noted_commits = {p[1][:12] for p in pairs if len(p) == 2}
        noted = sum(1 for c in c24 if c["sha"] in noted_commits)
        by_agent: dict = {}
        for c in c24:
            a = c["agent"] or "unattributed"
            by_agent[a] = by_agent.get(a, 0) + 1
        out = {
            "branch": core.git_out("rev-parse", "--abbrev-ref", "HEAD"), "head": core.git_out("rev-parse", "--short=8", "HEAD"),
            "commits_1h": len(c1), "commits_24h": len(c24),
            "with_why_24h": sum(1 for c in c24 if c["why"]), "why_missing_pct_24h": pct(sum(1 for c in c24 if not c["why"]), len(c24)),
            "with_note_24h": noted, "note_coverage_pct_24h": pct(noted, len(c24)), "by_agent_24h": by_agent,
            "notes_total": len(pairs), "index_lock": _index_lock(), "ledger_branch": bool(core.git_out("rev-parse", "--verify", "-q", f"refs/heads/{core.LEDGER_BRANCH}")),
        }
    except Exception as e:  # noqa: BLE001 - metric must never crash the snapshot
        out["error"] = f"{type(e).__name__}: {e}"[:200]
    return out


# ------------------------------------------------------------ backups
def backup_metrics(now: datetime) -> dict:
    idx_p = core.STORE / "backups_index.json"
    idx = json.loads(idx_p.read_text(encoding="utf-8")) if idx_p.exists() else {}
    cut1, cut24 = now - timedelta(hours=1), now - timedelta(hours=24)
    n_all = n1 = n24 = miss24 = miss_all = 0
    for base in BACKUP_DIRS:
        if not base.exists():
            continue
        try:
            for p in base.iterdir():
                if not p.is_file() or not core.BAK_ANY.search(p.name):
                    continue
                n_all += 1
                has = str(p).lower() in idx and idx[str(p).lower()]["why_source"] != "none"
                if not has:
                    miss_all += 1
                m = datetime.fromtimestamp(p.stat().st_mtime, core.KST)
                if m >= cut24:
                    n24 += 1
                    miss24 += 0 if has else 1
                if m >= cut1:
                    n1 += 1
        except OSError:
            continue
    explicit = sum(1 for v in idx.values() if v["why_source"] == "explicit")
    cfg = sum(1 for v in idx.values() if v["why_source"].startswith("config-note"))
    tag = sum(1 for v in idx.values() if v["why_source"] == "filename-tag")
    return {"backups_total": n_all, "backups_1h": n1, "backups_24h": n24, "indexed": len(idx), "why_explicit": explicit,
            "why_config_note": cfg, "why_tag_only": tag, "why_missing_all": miss_all, "why_missing_pct_all": pct(miss_all, n_all),
            "why_missing_24h": miss24, "why_missing_pct_24h": pct(miss24, n24)}


# ------------------------------------------------------------ runs
def _parse_utc(s: str):
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=UTC)
    except ValueError:
        return None


def devin_run_metrics(now: datetime) -> dict:
    out = {"runs_total": 0, "runs_1h": 0, "runs_24h": 0, "running_now": 0, "exit_codes_24h": {}, "verdicts_24h": {},
           "failed_24h": 0, "timeout_24h": 0, "timeout_pct_of_finished_24h": None, "avg_minutes_24h": None,
           "ok_pct_24h": None, "by_owner_24h": {}}
    if not DEVIN_RUNS.exists():
        return out
    cut1, cut24 = now - timedelta(hours=1), now - timedelta(hours=24)
    durs = []
    try:
        dirs = sorted((p for p in DEVIN_RUNS.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True)
    except OSError:
        return out
    out["runs_total"] = len(dirs)
    for p in dirs:
        m = re.match(r"(\d{8})-(\d{6})_", p.name)
        if not m:
            continue
        st = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=core.KST)
        if st < cut24:
            break
        out["runs_24h"] += 1
        if st >= cut1:
            out["runs_1h"] += 1
        mo = re.match(r"\d{8}-\d{6}_PASTE_DEVIN_([A-Za-z0-9]+)", p.name)
        owner = (mo.group(1).lower() if mo else "other")[:14]
        ow = out["by_owner_24h"].setdefault(owner, {"runs": 0, "timeout": 0, "failed": 0})
        ow["runs"] += 1
        ec = p / "exit_code.txt"
        if ec.exists():
            code = ec.read_text(encoding="utf-8", errors="replace").strip()[:6]
            if code == "124":
                out["timeout_24h"] += 1
                ow["timeout"] += 1
            if code != "0":
                ow["failed"] += 1
            out["exit_codes_24h"][code] = out["exit_codes_24h"].get(code, 0) + 1
            if code not in ("0",):
                out["failed_24h"] += 1
            durs.append((datetime.fromtimestamp(ec.stat().st_mtime, core.KST) - st).total_seconds() / 60.0)
            vt = p / "verdict.txt"
            if vt.exists():
                v = vt.read_text(encoding="utf-8", errors="replace").strip()[:24] or "?"
                out["verdicts_24h"][v] = out["verdicts_24h"].get(v, 0) + 1
        else:
            out["running_now"] += 1 if (now - st) < timedelta(minutes=45) else 0
    done = sum(out["exit_codes_24h"].values())
    out["avg_minutes_24h"] = round(sum(durs) / len(durs), 1) if durs else None
    out["ok_pct_24h"] = pct(done - out["failed_24h"], done)
    out["timeout_pct_of_finished_24h"] = pct(out["timeout_24h"], done)
    top = sorted(out["by_owner_24h"].items(), key=lambda kv: -kv[1]["runs"])[:8]
    out["by_owner_24h"] = dict(top)
    return out


def codex_run_metrics(now: datetime) -> dict:
    out = {"runs_24h": 0, "runs_1h": 0, "finished_24h": 0, "failed_24h": 0, "avg_minutes_24h": None, "in_tokens_24h": 0,
           "out_tokens_24h": 0, "models": {}, "efforts": {}}
    if not CODEX_RUNS.exists():
        return out
    cut1, cut24 = now - timedelta(hours=1), now - timedelta(hours=24)
    durs = []
    for p in sorted((x for x in CODEX_RUNS.iterdir() if x.is_dir() and not x.name.startswith(".")), key=lambda x: x.name, reverse=True):
        m = re.match(r"(\d{8})-(\d{6})", p.name)
        if not m:
            continue
        st = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=core.KST)
        if st < cut24:
            break
        out["runs_24h"] += 1
        out["runs_1h"] += 1 if st >= cut1 else 0
        sj = p / "summary.json"
        mj = p / "meta.json"
        try:
            if sj.exists():
                s = json.loads(sj.read_text(encoding="utf-8-sig"))
                out["finished_24h"] += 1
                if s.get("exit") not in (0, None) or s.get("turnFailed"):
                    out["failed_24h"] += 1
                if s.get("durationMs"):
                    durs.append(s["durationMs"] / 60000.0)
                out["in_tokens_24h"] += int(s.get("inputTokens") or 0)
                out["out_tokens_24h"] += int(s.get("outputTokens") or 0)
                out["models"][s.get("model", "?")] = out["models"].get(s.get("model", "?"), 0) + 1
                out["efforts"][s.get("effort", "?")] = out["efforts"].get(s.get("effort", "?"), 0) + 1
            elif mj.exists():
                mm = json.loads(mj.read_text(encoding="utf-8-sig"))
                mdl = mm.get("model", "?")
                out["models"][mdl] = out["models"].get(mdl, 0) + 1
        except (ValueError, OSError):
            continue
    out["avg_minutes_24h"] = round(sum(durs) / len(durs), 1) if durs else None
    return out


# ------------------------------------------------------------ per-agent breakdown
_BRANCH_AGENT = re.compile(r"(?i)^(codex|cline|agent|devin|grok|agy|clean|dot)[/_-]")


def _bk(agents: dict, name: str) -> dict:
    return agents.setdefault(name or "unattributed",
                             {"commits_24h": 0, "_why_missing": 0, "backups_24h": 0, "runs_24h": 0, "failed_24h": 0})


def _record_agent(rec_id: str) -> str:
    if not rec_id:
        return ""
    try:
        r = json.loads((core.STORE / "records" / f"{rec_id}.json").read_text(encoding="utf-8"))
        return (r.get("agent") or "").strip()
    except (OSError, ValueError):
        return ""


def agent_metrics(now: datetime) -> dict:
    """{name: {commits_24h, why_missing_pct, backups_24h, runs_24h, failed_24h}} for the last 24h.

    Attribution: commit `Agent:` trailer, else current-branch prefix (codex/, cline/, ...);
    backups via backups_index.json -> record.agent; Devin runs via PASTE_DEVIN_<owner>-*;
    Codex runs via summary.json/meta.json model.
    """
    agents: dict = {}
    cut24 = now - timedelta(hours=24)
    try:  # commits
        raw = core.git_out("log", "--since=26 hours ago", "--format=%cI%x1f%B%x1e", "--no-merges", timeout=90)
        bm = _BRANCH_AGENT.match(core.git_out("rev-parse", "--abbrev-ref", "HEAD") or "")
        branch_agent = bm.group(1).lower() if bm else ""
        for ent in raw.split("\x1e"):
            ent = ent.strip("\n")
            if not ent:
                continue
            p = ent.split("\x1f")
            if len(p) < 2:
                continue
            try:
                if datetime.fromisoformat(p[0]) < cut24:
                    continue
            except ValueError:
                continue
            parsed = core.parse_commit_message(p[1])
            b = _bk(agents, parsed["trailers"].get("Agent") or branch_agent or "unattributed")
            b["commits_24h"] += 1
            b["_why_missing"] += 0 if parsed["why"] else 1
    except Exception:  # noqa: BLE001 - metric must never crash the snapshot
        pass
    try:  # backups -> record agent
        idx_p = core.STORE / "backups_index.json"
        idx = json.loads(idx_p.read_text(encoding="utf-8")) if idx_p.exists() else {}
        for base in BACKUP_DIRS:
            if not base.exists():
                continue
            try:
                for p in base.iterdir():
                    if not p.is_file() or not core.BAK_ANY.search(p.name):
                        continue
                    if datetime.fromtimestamp(p.stat().st_mtime, core.KST) < cut24:
                        continue
                    ent = idx.get(str(p).lower()) or {}
                    _bk(agents, _record_agent(ent.get("id", "")) or "unattributed")["backups_24h"] += 1
            except OSError:
                continue
    except Exception:  # noqa: BLE001
        pass
    try:  # devin dispatch runs -> owner
        if DEVIN_RUNS.exists():
            for p in sorted((x for x in DEVIN_RUNS.iterdir() if x.is_dir()), key=lambda x: x.name, reverse=True):
                m = re.match(r"(\d{8})-(\d{6})_", p.name)
                if not m:
                    continue
                st = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=core.KST)
                if st < cut24:
                    break
                mo = re.match(r"\d{8}-\d{6}_PASTE_DEVIN_([A-Za-z0-9]+)", p.name)
                b = _bk(agents, (mo.group(1).lower() if mo else "devin")[:14])
                b["runs_24h"] += 1
                ec = p / "exit_code.txt"
                if ec.exists() and ec.read_text(encoding="utf-8", errors="replace").strip()[:6] != "0":
                    b["failed_24h"] += 1
    except Exception:  # noqa: BLE001
        pass
    try:  # codex runs -> model name
        if CODEX_RUNS.exists():
            for p in sorted((x for x in CODEX_RUNS.iterdir() if x.is_dir() and not x.name.startswith(".")),
                            key=lambda x: x.name, reverse=True):
                m = re.match(r"(\d{8})-(\d{6})", p.name)
                if not m:
                    continue
                st = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=core.KST)
                if st < cut24:
                    break
                name, failed = "codex", 0
                sj, mj = p / "summary.json", p / "meta.json"
                try:
                    if sj.exists():
                        s = json.loads(sj.read_text(encoding="utf-8-sig"))
                        name = s.get("model") or "codex"
                        failed = 1 if (s.get("exit") not in (0, None) or s.get("turnFailed")) else 0
                    elif mj.exists():
                        name = json.loads(mj.read_text(encoding="utf-8-sig")).get("model") or "codex"
                except (ValueError, OSError):
                    pass
                b = _bk(agents, name)
                b["runs_24h"] += 1
                b["failed_24h"] += failed
    except Exception:  # noqa: BLE001
        pass
    out = {n: {"commits_24h": b["commits_24h"], "why_missing_pct": pct(b["_why_missing"], b["commits_24h"]),
               "backups_24h": b["backups_24h"], "runs_24h": b["runs_24h"], "failed_24h": b["failed_24h"]}
           for n, b in agents.items()}
    return dict(sorted(out.items(), key=lambda kv: (-(kv[1]["commits_24h"] + kv[1]["runs_24h"] + kv[1]["backups_24h"]), kv[0])))


# ------------------------------------------------------------ queues / live
def queue_metrics() -> dict:
    q = {"devin_md_open": 0, "devin_md_done": 0, "devin_md_skipped": 0, "devin_md_lines": 0}
    if DEVIN_QUEUE.exists():
        for ln in DEVIN_QUEUE.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"\s*- \[(.)\]\s+PASTE_", ln)
            if m:
                q["devin_md_lines"] += 1
                q["devin_md_open" if m.group(1) == " " else "devin_md_done" if m.group(1) == "x" else "devin_md_skipped"] += 1
    try:
        cfg = json.loads(DISPATCH_CFG.read_text(encoding="utf-8-sig"))
        q["devin_cap"] = cfg.get("maxConcurrent")
        q["devin_per_owner_overrides"] = cfg.get("perOwnerMaxOverrides", {})
    except (OSError, ValueError):
        pass
    dl = Path(os.environ.get("RAT_DOWNLOADS", r"C:\Users\nninn\Downloads"))
    states = {"QUEUED": 0, "HOLD": 0, "NO_STATE": 0, "other": 0}
    if dl.exists():
        try:
            for p in dl.glob("PASTE_DEVIN_*.txt"):
                head = p.read_bytes()[:2500].decode("utf-8", "replace")
                m = re.search(r"상태:\s*([A-Za-z_]+)", head)
                s = (m.group(1).upper() if m else "NO_STATE")
                states[s if s in states else "other"] += 1
        except OSError:
            pass
    q["downloads_devin_briefs"] = states
    return q


def live_metrics() -> dict:
    live: dict = {}
    txt = run_ps("$p=Get-CimInstance Win32_Process; $c=@($p|?{$_.Name -match '^codex(\\.exe)?$' -and $_.CommandLine -match '\\sexec\\s'}).Count; "
                 "$d=@($p|?{$_.Name -match 'devin' -and $_.CommandLine -match '(\\s-p\\s|--prompt)'}).Count; "
                 "$o=Get-CimInstance Win32_OperatingSystem; "
                 "@{codex_exec=$c;devin_headless=$d;free_ram_gb=[math]::Round($o.FreePhysicalMemory/1MB,1);total_ram_gb=[math]::Round($o.TotalVisibleMemorySize/1MB,1)}|ConvertTo-Json -Compress")
    try:
        live = json.loads(txt.strip().splitlines()[-1])
    except (ValueError, IndexError):
        live = {}
    return live


# ------------------------------------------------------------ scheduled tasks
def sample_tasks() -> list[dict]:
    ps = ("Get-ScheduledTask | ?{ $_.TaskPath -eq '\\' } | %{ $i=$_|Get-ScheduledTaskInfo; "
          "[pscustomobject]@{name=$_.TaskName;state=[string]$_.State;last=($(if($i.LastRunTime -and $i.LastRunTime.Year -gt 2000){$i.LastRunTime.ToString('o')}else{''}));"
          "result=[int64]$i.LastTaskResult;next=($(if($i.NextRunTime -and $i.NextRunTime.Year -gt 2000){$i.NextRunTime.ToString('o')}else{''}))} } | ConvertTo-Json -Compress")
    try:
        data = json.loads(run_ps(ps, 90).strip() or "[]")
    except ValueError:
        return []
    if isinstance(data, dict):
        data = [data]
    return [d for d in data if not TASK_NOISE.match(d["name"])]


def record_task_samples() -> dict:
    ts = core.iso()
    rows = sample_tasks()
    for r in rows:
        r["sampled"] = ts
        core.append_jsonl(core.STORE / "task_health.jsonl", r)
    return {"sampled": len(rows), "ts": ts}


def task_health_summary(window_h: int = 168) -> list[dict]:
    rows = core.read_jsonl(core.STORE / "task_health.jsonl")
    cut = (core.now_kst() - timedelta(hours=window_h)).isoformat()
    by: dict[str, dict] = {}
    for r in rows:
        if r.get("sampled", "") < cut:
            continue
        t = by.setdefault(r["name"], {"name": r["name"], "runs": {}, "last_ok": "", "last_fail": "", "state": "", "next": ""})
        t["state"], t["next"] = r.get("state", ""), r.get("next", "")
        if r.get("last"):
            t["runs"][r["last"]] = r["result"]
            if r["result"] in OK_TASK_RESULTS:
                t["last_ok"] = max(t["last_ok"], r["last"])
            else:
                t["last_fail"] = max(t["last_fail"], r["last"])
    out = []
    for t in by.values():
        runs = t["runs"]
        fails = sum(1 for v in runs.values() if v not in OK_TASK_RESULTS)
        last_run = max(runs) if runs else ""
        out.append({"name": t["name"], "state": t["state"], "distinct_runs_seen": len(runs), "failed_runs_seen": fails,
                    "fail_pct": pct(fails, len(runs)), "last_run": last_run, "last_result": runs.get(last_run),
                    "last_ok": t["last_ok"], "last_fail": t["last_fail"], "next": t["next"]})
    out.sort(key=lambda x: (-(x["fail_pct"] or 0), x["name"]))
    return out


# ------------------------------------------------------------ snapshot
def snapshot() -> dict:
    now = core.now_kst()
    snap = {"schema": core.SCHEMA + ".hourly", "ts": core.iso(now), "hour": now.strftime("%Y%m%d-%H"),
            "git": git_metrics(now), "backups": backup_metrics(now), "devin": devin_run_metrics(now),
            "codex": codex_run_metrics(now), "queues": queue_metrics(), "live": live_metrics(),
            "records": {"total": len(list((core.STORE / "records").glob("RAT-*.json"))) if (core.STORE / "records").exists() else 0,
                        "unsynced": sum(1 for r in core.load_records() if not r.get("synced")), "issues": core.issue_counts()},
            "tasks": task_health_summary(), "agents": agent_metrics(now)}
    ok, why = core.gh_authenticated()
    snap["gh"] = {"authenticated": ok, "reason": why}
    return snap


def render_md(s: dict) -> str:
    g, b, d, c, q, lv = s["git"], s["backups"], s["devin"], s["codex"], s["queues"], s["live"]
    L = [f"# 에이전트 흔적 {s['hour']} (KST {s['ts']})", "",
         f"- git `{g.get('branch')}`@{g.get('head')}: 커밋 1h={g.get('commits_1h')} / 24h={g.get('commits_24h')}, index.lock={g.get('index_lock')}, 이유 누락 24h={g.get('why_missing_pct_24h')}%, note 커버리지={g.get('note_coverage_pct_24h')}%",
         f"- 백업: 전체 {b['backups_total']} (1h {b['backups_1h']}, 24h {b['backups_24h']}), 이유 누락 전체={b['why_missing_pct_all']}% / 24h={b['why_missing_pct_24h']}%",
         f"- Devin run 24h={d['runs_24h']} (1h {d['runs_1h']}, 실행중 {d['running_now']}), 실패 {d['failed_24h']} (timeout {d['timeout_24h']} = 종료분의 {d['timeout_pct_of_finished_24h']}%), OK율 {d['ok_pct_24h']}%, 평균 {d['avg_minutes_24h']}분, verdict {d['verdicts_24h']}",
         f"- Codex run 24h={c['runs_24h']} (1h {c['runs_1h']}), 실패 {c['failed_24h']}, 평균 {c['avg_minutes_24h']}분, 모델 {c['models']}",
         f"- 큐: devin.md open={q.get('devin_md_open')}, Downloads 지시서 {q.get('downloads_devin_briefs')}, cap={q.get('devin_cap')}",
         f"- 라이브: codex exec {lv.get('codex_exec')}, devin headless {lv.get('devin_headless')}, 여유 RAM {lv.get('free_ram_gb')}GB",
         f"- gh 인증: {s['gh']['authenticated']} ({s['gh']['reason']}), 이슈 큐 {s['records']['issues']}", ""]
    if s.get("agents"):
        L += ["## 에이전트별 24h", "", "| 에이전트 | 커밋 | 이유누락% | 백업 | runs | 실패 |", "|---|---|---|---|---|---|"]
        for n, a in s["agents"].items():
            L.append(f"| {n} | {a['commits_24h']} | {a['why_missing_pct']} | {a['backups_24h']} | {a['runs_24h']} | {a['failed_24h']} |")
        L.append("")
    L += ["## 예약 작업 실패율(관측 run 기준)"]
    for t in s["tasks"][:40]:
        L.append(f"- {t['name']}: {t['failed_runs_seen']}/{t['distinct_runs_seen']} 실패 ({t['fail_pct']}%), 마지막 run {t['last_run']} result={t['last_result']}, 마지막 성공 {t['last_ok'] or '-'}")
    return "\n".join(L) + "\n"


def write_snapshot(s: dict | None = None) -> dict:
    s = s or snapshot()
    d = core.store_dirs()
    core.atomic_write(d["hourly"] / f"{s['hour']}.json", json.dumps(s, ensure_ascii=False, indent=2))
    core.atomic_write(d["hourly"] / f"{s['hour']}.md", render_md(s))
    core.atomic_write(core.STORE / "latest.json", json.dumps(s, ensure_ascii=False, indent=2))
    core.append_jsonl(core.STORE / "metrics.jsonl", {
        "ts": s["ts"], "commits_1h": s["git"].get("commits_1h"), "commits_24h": s["git"].get("commits_24h"),
        "why_missing_pct_24h": s["git"].get("why_missing_pct_24h"), "backups_24h": s["backups"]["backups_24h"],
        "backup_why_missing_pct_all": s["backups"]["why_missing_pct_all"], "devin_runs_24h": s["devin"]["runs_24h"],
        "devin_failed_24h": s["devin"]["failed_24h"], "devin_timeout_pct": s["devin"]["timeout_pct_of_finished_24h"], "devin_avg_min": s["devin"]["avg_minutes_24h"],
        "codex_runs_24h": s["codex"]["runs_24h"], "codex_failed_24h": s["codex"]["failed_24h"],
        "agents_active": len(s.get("agents") or {}), "free_ram_gb": s["live"].get("free_ram_gb")})
    return s


if __name__ == "__main__":
    print(json.dumps(write_snapshot(), ensure_ascii=False)[:400])
