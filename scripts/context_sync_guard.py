#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""context_sync_guard.py — 그록봇/dot 컨텍스트 누실(amnesia/bloat) 방지 통합 가드 (stdlib only).

기존 도구를 재구현 없이 orchestration 한다:
  scripts/memsync.py                    tick/journal/digest (subprocess + 내부 함수 import)
  scripts/codex_context_status.py       토큰 예산 80% 경고/초과 판정 (subprocess, JSON 계약)
  tools/codex-context/resume_card.py    1장짜리 앵커 카드 (subprocess, stdout 계약)

Commands
  guard   [--agent auto|grok|dot] [--session T] [--input J|--session-file F|--latest]
          [--budget-tokens N] [--max-kb N] [--keep-lines N] [--task T] [--skip-context]
          한 방에: (1) context watch -> (2) memsync tick -> (3) RESUME 앵커 갱신 -> (4) INBOX/OUTBOX trim
  status  [--input J|--session-file F|--latest] [--skip-context]   현재 상태 JSON
  anchor  [--agent X] [--task T]   RESUME_ANCHOR.md 재생성만
  restore [--agent X] [--task T] [--stale-min N]  앵커 없거나 오래됐으면 재생성 후 내용 출력 (압축 후 복원 진입점)
  trim    [--max-kb N] [--keep-lines N]  비대 INBOX/OUTBOX 아카이브+트림만
  tick    [--agent X] [--session T]  memsync tick 위임 실행만

출력물 (repo=data/agent-handoff/shared-memory/)
  RESUME_ANCHOR.md        <=40 lines / <=3KB 1페이지 앵커 (자동 생성)
  archive/<name>.<ts>     trim 시 원본 전체 보관
  guard-heartbeat.json    guard 마지막 실행 요약

Env: CSG_REPO 우선, 없으면 MEMSYNC_REPO/memsync 기본. MEMSYNC_* 는 자식 프로세스에 그대로 상속.
Exit: 0 ok / 2 usage·io / 3 restore 대상 없음 / 4 context over-budget(>=100%)
"""
import argparse, json, os, subprocess, sys, time

VERSION = "1.0.0"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import memsync  # noqa: E402  (P/load_state/Journal/unacked/fmt/pack_headlines 재사용)

SCHEMA = "awx.context-sync-guard.v1"
ANCHOR_NAME = "RESUME_ANCHOR.md"
MAX_LINES, MAX_BYTES = 40, 3072          # resume_card 계약과 동일한 1페이지 상한
WARN_PCT = 80.0                           # 토큰 예산 80% 경고선
TRIM_NAMES = ("outbox", "inbox", "for_grok")  # memsync.P 속성명; journal.jsonl(SSOT)은 절대 안 건드림


def _py():
    return sys.executable.replace("pythonw.exe", "python.exe")


def _tools():
    return {
        "memsync": os.path.join(HERE, "memsync.py"),
        "ctx": os.path.join(HERE, "codex_context_status.py"),
        "card": os.path.normpath(os.path.join(HERE, os.pardir, "tools", "codex-context", "resume_card.py")),
    }


def run_py(script, args, timeout=90):
    r = subprocess.run([_py(), "-B", script] + list(args), capture_output=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


def _paths():
    if os.environ.get("CSG_REPO") and not os.environ.get("MEMSYNC_REPO"):
        os.environ["MEMSYNC_REPO"] = os.environ["CSG_REPO"]
    return memsync.P()


def anchor_path(p):
    return os.path.join(p.dir, ANCHOR_NAME)


def _last_json(stdout_text):
    for line in reversed(stdout_text.strip().splitlines()):
        s = line.strip()
        if s.startswith("{"):
            try:
                return json.loads(s)
            except ValueError:
                continue
    return None


# ---------------------------------------------------------------- 1) context watch
def ctx_measure(args):
    """codex_context_status status 위임 -> {recommendedAction, budgetUsedPct, contextWarn, ...}."""
    tool = _tools()["ctx"]
    if not os.path.exists(tool):
        return {"run": "skipped", "reason": "codex_context_status-missing"}
    if getattr(args, "input", None):
        sel = ["--input", args.input]
    elif getattr(args, "session_file", None):
        sel = ["--session", args.session_file]
    else:
        sel = ["--latest"]
    budget = int(getattr(args, "budget_tokens", 0) or 0) or 180000
    try:
        rc, out, err = run_py(tool, ["status", "--concise", "--budget-tokens", str(budget)] + sel)
    except Exception as ex:
        return {"run": "error", "reason": "spawn-failed:%r" % ex}
    data = _last_json(out)
    if not isinstance(data, dict):
        return {"run": "error", "reason": "unparsed", "rc": rc, "stderr": err[-200:]}
    pct = data.get("budgetUsedPct")
    data["run"] = "done" if data.get("status") == "ok" else "error"
    data["rc"] = rc
    data["contextWarn"] = bool(data.get("recommendedAction") in ("compress", "stop")
                               or (pct is not None and pct >= WARN_PCT))
    if data["contextWarn"]:
        data["warnMessage"] = "context >=%g%% of budget: persist anchor, prefer RESUME_ANCHOR.md resume" % WARN_PCT
    return data


# ---------------------------------------------------------------- 2) memsync tick + journal 영속화
def tick_phase(agent, session=None):
    a = ["tick", "--agent", agent]
    if session:
        a += ["--session", session]
    try:
        rc, out, err = run_py(_tools()["memsync"], a)
    except Exception as ex:
        return {"run": "error", "reason": "spawn-failed:%r" % ex}
    hb = _last_json(out) or {}
    res = {"run": "done" if rc == 0 else "error", "rc": rc, "heartbeat": hb}
    if rc:
        res["stderr"] = err[-200:]
    return res


def journal_stats(p):
    try:
        n = sum(1 for l in open(p.journal, "rb") if l.strip())
    except OSError:
        n = 0
    return {"journalExists": os.path.exists(p.journal), "journalEntries": n,
            "journalBytes": os.path.getsize(p.journal) if os.path.exists(p.journal) else 0}


# ---------------------------------------------------------------- 3) 1페이지 앵커
def run_card(root, task=None):
    """resume_card.py 위임: --task 면 카드, 아니면 --battery-pack. 실패/부재 시 '' 반환(치명 아님)."""
    tool = _tools()["card"]
    if not os.path.exists(tool):
        return ""
    a = ["--root", root] + (["--task", task] if task else ["--battery-pack"])
    try:
        rc, out, _ = run_py(tool, a, timeout=60)
    except Exception:
        return ""
    return out if rc == 0 and out.strip() else ""


def _enforce_page(text):
    """<=MAX_LINES / <=MAX_BYTES로 꼬리부터 절단. 절단 표시 한 줄 남김."""
    lines = text.rstrip("\n").splitlines()
    while lines and (len(lines) > MAX_LINES or len(("\n".join(lines) + "\n").encode("utf-8")) > MAX_BYTES):
        lines.pop()
    if lines and not lines[-1].startswith("…"):
        lines[-1] = "…(truncated to %d-line page)" % MAX_LINES if len(text.splitlines()) > len(lines) else lines[-1]
    return "\n".join(lines).rstrip() + "\n"


def build_anchor(p, agent, ctx=None, card_text="", task=None):
    L = ["# RESUME_ANCHOR — 컨텍스트 압축 후 이 1페이지로 복원 (context_sync_guard 자동 생성)", "",
         "> 생성 %s | guard v%s | agent=%s | SSOT journal은 절대 트림 안 함" % (memsync.ts(), VERSION, agent),
         "> 읽은 뒤: `python -B scripts/memsync.py tick --agent %s` 로 ACK(맞장구) 동기화" % agent]
    st = memsync.load_state(p)
    j = memsync.Journal(p)
    d = st.get("agents", {})
    L += ["", "## 세션/저널 상태",
          "- entries=%d | grok=%s | dot=%s | grokSess=%s" % (
              len(j.entries), d.get("grok", {}).get("ts", "-"), d.get("dot", {}).get("ts", "-"),
              st.get("grok", {}).get("session", "-"))]
    if ctx and ctx.get("estimatedTokens") is not None:
        L.append("- context: ~%s tokens (%s%% of %s) action=%s" % (
            ctx.get("estimatedTokens"), ctx.get("budgetUsedPct"), ctx.get("budgetTokens"),
            ctx.get("recommendedAction")))
    if task:
        L.append("- task: %s" % task)
    pend = memsync.unacked(st, j, agent)
    L += ["", "## %s 미열람 항목 (최신 8)" % memsync.other(agent)]
    L += [memsync.fmt(e, 160) for e in reversed(pend[-8:])] or ["- (없음 — 모두 읽음)"]
    L += ["", "## 최근 저널 (ACK 무관, 최신 8)"]
    L += [memsync.fmt(e, 160) for e in reversed([e for e in j.entries if e["kind"] != "ACK"][-8:])] or ["- (없음)"]
    L += ["", "## T1 기억 (DOT_MEMORY_PACK 헤드라인)"]
    L += memsync.pack_headlines(p, 8) or ["- (없음)"]
    if card_text:
        L += ["", "## resume_card 앵커 (tools/codex-context)"]
        L += [l for l in card_text.splitlines() if l.strip()][:12]
    return _enforce_page("\n".join(L))


def write_anchor(p, agent, root, task=None, ctx=None):
    card = run_card(root, task)
    text = build_anchor(p, agent, ctx=ctx, card_text=card, task=task)
    path = anchor_path(p)
    memsync.wr_atomic(path, text)
    return {"run": "done", "path": path, "lines": len(text.splitlines()),
            "bytes": len(text.encode("utf-8")), "cardIntegrated": bool(card)}


# ---------------------------------------------------------------- 4) 비대 INBOX/OUTBOX trim
def trim_phase(p, max_kb, keep_lines):
    arch = os.path.join(p.dir, "archive")
    out = []
    for name in TRIM_NAMES:
        f = getattr(p, name)
        base = os.path.basename(f)
        try:
            size = os.path.getsize(f)
        except OSError:
            out.append({"file": base, "run": "skipped", "reason": "missing"})
            continue
        if size <= max_kb * 1024:
            out.append({"file": base, "run": "skipped", "reason": "under-cap", "bytes": size})
            continue
        text = memsync.rd(f)
        os.makedirs(arch, exist_ok=True)
        dst = os.path.join(arch, "%s.%s" % (base, memsync.now().strftime("%Y%m%d-%H%M%S")))
        memsync.wr_atomic(dst, text)  # 원본 전체 보관 후 트림 (복원 가능)
        kept = "\n".join(text.splitlines()[-keep_lines:]) + "\n"
        marker = "# (context_sync_guard trim %s — 원본: shared-memory/archive/%s)\n\n" % (
            memsync.ts(), os.path.basename(dst))
        memsync.wr_atomic(f, marker + kept)  # memsync tail_new는 파일 축소 시 offset 자동 복구
        out.append({"file": base, "run": "done", "beforeBytes": size,
                    "afterBytes": len((marker + kept).encode("utf-8")),
                    "archivedTo": os.path.relpath(dst, p.h)})
    return out


def file_sizes(p):
    r = {}
    for name in TRIM_NAMES:
        f = getattr(p, name)
        try:
            r[os.path.basename(f)] = os.path.getsize(f)
        except OSError:
            r[os.path.basename(f)] = None
    return r


# ---------------------------------------------------------------- commands
def cmd_guard(a):
    p = _paths()
    rep = {"schemaVersion": SCHEMA, "version": VERSION, "ts": memsync.ts(),
           "agent": a.agent, "phases": {}}
    ctx = None
    if not a.skip_context:
        ctx = ctx_measure(a)
        rep["phases"]["context"] = ctx
    else:
        rep["phases"]["context"] = {"run": "skipped", "reason": "--skip-context"}
    rep["phases"]["tick"] = tick_phase(a.agent, a.session)
    rep["phases"]["journal"] = journal_stats(p)
    rep["phases"]["anchor"] = write_anchor(p, a.agent, p.repo, task=a.task, ctx=ctx)
    rep["phases"]["trim"] = {"run": "done", "files": trim_phase(p, a.max_kb, a.keep_lines)}
    rep["contextWarn"] = bool((ctx or {}).get("contextWarn"))
    rep["overBudget"] = bool((ctx or {}).get("overBudget"))
    memsync.wr_atomic(os.path.join(p.dir, "guard-heartbeat.json"),
                      json.dumps(rep, ensure_ascii=False, indent=1) + "\n")
    sys.stdout.write(json.dumps(rep, ensure_ascii=False) + "\n")
    bad = [k for k, v in rep["phases"].items() if isinstance(v, dict) and v.get("run") == "error"]
    return 4 if rep["overBudget"] else (2 if bad else 0)


def cmd_status(a):
    p = _paths()
    hb = memsync.jload(p.heartbeat, {})
    ap = anchor_path(p)
    rep = {"schemaVersion": SCHEMA, "version": VERSION, "ts": memsync.ts(),
           "memsyncHeartbeat": hb, "files": file_sizes(p),
           "anchor": {"path": ap, "exists": os.path.exists(ap),
                      "ageSec": int(time.time() - os.path.getmtime(ap)) if os.path.exists(ap) else None},
           **journal_stats(p)}
    if not a.skip_context:
        rep["context"] = ctx_measure(a)
    sys.stdout.write(json.dumps(rep, ensure_ascii=False) + "\n")
    return 4 if rep.get("context", {}).get("overBudget") else 0


def cmd_anchor(a):
    p = _paths()
    rep = write_anchor(p, a.agent, p.repo, task=a.task, ctx=None)
    sys.stdout.write(json.dumps(rep, ensure_ascii=False) + "\n")
    return 0


def cmd_restore(a):
    p = _paths()
    # journal이 아직 없으면 먼저 auto tick으로 소스를 병합한다(ACK 없이 읽기 전용 병합).
    if not os.path.exists(p.journal):
        r = tick_phase("auto")
        if r.get("run") != "done":
            sys.stderr.write("restore: memsync merge failed rc=%s\n" % r.get("rc"))
            return 2
    ap = anchor_path(p)
    stale = True
    if os.path.exists(ap):
        stale = (time.time() - os.path.getmtime(ap)) > a.stale_min * 60
    if stale:
        rep = write_anchor(p, a.agent, p.repo, task=a.task, ctx=None)
        if rep.get("run") != "done":
            sys.stderr.write("restore: anchor rebuild failed\n")
            return 2
    if not os.path.exists(ap):
        sys.stderr.write("restore: no anchor\n")
        return 3
    sys.stdout.write(memsync.rd(ap))
    return 0


def cmd_trim(a):
    p = _paths()
    rep = {"run": "done", "files": trim_phase(p, a.max_kb, a.keep_lines)}
    sys.stdout.write(json.dumps(rep, ensure_ascii=False) + "\n")
    return 0


def cmd_tick(a):
    rep = tick_phase(a.agent, a.session)
    sys.stdout.write(json.dumps(rep, ensure_ascii=False) + "\n")
    return 0 if rep.get("run") == "done" else 2


def main(argv=None):
    if hasattr(sys.stdout, 'reconfigure'):
        try:
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="context_sync_guard", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def budget_sel(x):
        g = x.add_mutually_exclusive_group()
        g.add_argument("--input"); g.add_argument("--session-file"); g.add_argument("--latest", action="store_true")
        x.add_argument("--budget-tokens", type=int, default=0)
        x.add_argument("--skip-context", action="store_true")

    a = sub.add_parser("guard")
    budget_sel(a)
    a.add_argument("--agent", default="auto", choices=["auto", "grok", "dot"])
    a.add_argument("--session"); a.add_argument("--task")
    a.add_argument("--max-kb", type=int, default=512); a.add_argument("--keep-lines", type=int, default=400)

    a = sub.add_parser("status"); budget_sel(a)

    a = sub.add_parser("anchor"); a.add_argument("--agent", default="dot", choices=["auto", "grok", "dot"])
    a.add_argument("--task")

    a = sub.add_parser("restore"); a.add_argument("--agent", default="dot", choices=["auto", "grok", "dot"])
    a.add_argument("--task"); a.add_argument("--stale-min", type=float, default=30.0)

    a = sub.add_parser("trim")
    a.add_argument("--max-kb", type=int, default=512); a.add_argument("--keep-lines", type=int, default=400)

    a = sub.add_parser("tick"); a.add_argument("--agent", default="auto", choices=["auto", "grok", "dot"])
    a.add_argument("--session")

    ns = ap.parse_args(argv)
    return {"guard": cmd_guard, "status": cmd_status, "anchor": cmd_anchor,
            "restore": cmd_restore, "trim": cmd_trim, "tick": cmd_tick}[ns.cmd](ns)


if __name__ == "__main__":
    sys.exit(main())
