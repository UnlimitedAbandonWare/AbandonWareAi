#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hub_server - local FastAPI dashboard for the rationale hub (127.0.0.1:18310, auto-refresh).

Routes: /  /agents  /api/latest  /api/history  /api/records  /api/tasks  /api/issues  /api/baseline  /api/analysis  /healthz
Read-only: it serves files produced by collect.py / rat_core.py.  A background thread samples scheduled-task health
every 5 minutes and rebuilds the hourly snapshot when the newest one is older than 65 minutes.
"""
from __future__ import annotations

import html
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rat_core as core  # noqa: E402
import collect  # noqa: E402

from fastapi import FastAPI, Query  # noqa: E402
from fastapi.responses import HTMLResponse, JSONResponse  # noqa: E402

app = FastAPI(title="rationale-hub", docs_url=None, redoc_url=None)
STARTED = time.time()
STATE = {"last_sample": None, "last_collect": None, "errors": 0, "last_error": ""}


def _latest() -> dict:
    p = core.STORE / "latest.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _loop() -> None:
    while True:
        try:
            STATE["last_sample"] = collect.record_task_samples()
            lp = core.STORE / "latest.json"
            age = time.time() - lp.stat().st_mtime if lp.exists() else 1e9
            if age > 65 * 60:
                collect.write_snapshot()
                STATE["last_collect"] = core.iso()
        except Exception as e:  # noqa: BLE001
            STATE["errors"] += 1
            STATE["last_error"] = f"{type(e).__name__}: {e}"[:200]
        time.sleep(300)


@app.on_event("startup")
def _start() -> None:
    threading.Thread(target=_loop, daemon=True, name="rat-sampler").start()


@app.get("/healthz")
def healthz():
    return {"ok": True, "uptime_s": int(time.time() - STARTED), "store": str(core.STORE), **STATE}


@app.get("/api/latest")
def api_latest():
    return JSONResponse(_latest())


@app.get("/api/history")
def api_history(n: int = Query(48, ge=1, le=2000)):
    return core.read_jsonl(core.STORE / "metrics.jsonl", n)


@app.get("/api/records")
def api_records(n: int = Query(50, ge=1, le=1000), kind: str | None = None):
    recs = core.load_records(n, kind)
    return [{k: r.get(k) for k in ("id", "ts", "kind", "agent", "why", "why_source", "inferred", "backup_path", "commit", "files")} for r in reversed(recs)]


@app.get("/api/tasks")
def api_tasks(window_h: int = Query(168, ge=1, le=720)):
    return collect.task_health_summary(window_h)


@app.get("/api/issues")
def api_issues():
    return {**core.issue_counts(), "gh": core.gh_authenticated()[1]}


@app.get("/api/baseline")
def api_baseline():
    p = core.STORE / "baseline.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


@app.get("/api/analysis")
def api_analysis():
    d = core.STORE / "analysis"
    out: dict = {}
    if d.is_dir():
        for p in sorted(d.glob("*.json")):
            try:
                out[p.stem] = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
    return JSONResponse(out)


def _kv(d: dict) -> str:
    return "".join(f"<tr><td>{html.escape(str(k))}</td><td>{html.escape(json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v))}</td></tr>" for k, v in d.items())


def _spark_svg(values, width: int = 180, height: int = 34, stroke: str = "#7cc4ff") -> str:
    vals = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if len(vals) < 2:
        return "<small>데이터 없음</small>"
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1.0
    step = width / (len(vals) - 1)
    pts = " ".join(f"{i * step:.1f},{(height - 3) - (v - lo) / span * (height - 6):.1f}" for i, v in enumerate(vals))
    return (f"<svg width='{width}' height='{height}' viewBox='0 0 {width} {height}'>"
            f"<polyline fill='none' stroke='{stroke}' stroke-width='1.5' points='{pts}'/></svg>")


def _trend_html(hist: list) -> str:
    cards = []
    for key, label in (("devin_failed_24h", "Devin 실패 24h"), ("why_missing_pct_24h", "이유 누락 % 24h"), ("free_ram_gb", "여유 RAM GB")):
        vals = [h.get(key) for h in hist]
        cur = next((v for v in reversed(vals) if isinstance(v, (int, float)) and not isinstance(v, bool)), None)
        cards.append(f"<div class='card' style='min-width:210px'>{html.escape(label)}<b>{html.escape(str(cur)) if cur is not None else '-'}</b>{_spark_svg(vals)}</div>")
    return "<h2>추세 (metrics.jsonl 최근 48점)</h2><div class='cards'>" + "".join(cards) + "</div>"


_PAGE_CSS = ("body{font:14px system-ui,'Malgun Gothic',sans-serif;margin:16px;background:#101418;color:#dde3ea}"
             "h1{font-size:20px} h2{font-size:15px;margin-top:22px;border-bottom:1px solid #2b3540;padding-bottom:4px}"
             ".cards{display:flex;flex-wrap:wrap;gap:10px} .card{background:#1a222b;border-radius:8px;padding:10px 14px;min-width:150px}"
             ".card b{font-size:22px;display:block} table{border-collapse:collapse;width:100%;margin-top:6px}"
             "td,th{border-bottom:1px solid #26303a;padding:3px 6px;text-align:left;vertical-align:top;font-size:12.5px}"
             "tr.bad td{background:#3a1c1c} tr.warn td{background:#35301a} a{color:#7cc4ff} small{color:#8a97a5}")


def _num(v) -> str:
    return html.escape(str(v))


@app.get("/agents", response_class=HTMLResponse)
def agents():
    s = _latest()
    g, d, c = s.get("git") or {}, s.get("devin") or {}, s.get("codex") or {}
    by_agent = g.get("by_agent_24h") or {}
    rows_a = "".join(
        f"<tr><td>{html.escape(str(a))}</td><td>{_num(n)}</td></tr>"
        for a, n in sorted(by_agent.items(), key=lambda kv: -(kv[1] if isinstance(kv[1], (int, float)) else 0))
    ) or "<tr><td colspan='2'>데이터 없음</td></tr>"
    by_owner = d.get("by_owner_24h") or {}
    rows_o = "".join(
        f"<tr><td>{html.escape(str(o))}</td><td>{_num(v.get('runs', 0))}</td><td>{_num(v.get('timeout', 0))}</td><td>{_num(v.get('failed', 0))}</td></tr>"
        for o, v in sorted(by_owner.items(), key=lambda kv: -(kv[1].get("runs", 0) if isinstance(kv[1], dict) and isinstance(kv[1].get("runs", 0), (int, float)) else 0))
    ) or "<tr><td colspan='4'>데이터 없음</td></tr>"
    models = c.get("models") or {}
    rows_m = "".join(
        f"<tr><td>{html.escape(str(m))}</td><td>{_num(n)}</td></tr>"
        for m, n in sorted(models.items(), key=lambda kv: -(kv[1] if isinstance(kv[1], (int, float)) else 0))
    ) or "<tr><td colspan='2'>데이터 없음</td></tr>"
    page = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta http-equiv="refresh" content="30">
<title>rationale-hub · agents</title><style>{_PAGE_CSS}</style></head><body>
<h1>에이전트별 보기 <small>스냅샷 {html.escape(str(s.get('ts') or '-'))} · 30초마다 자동 새로고침 · <a href="/">홈</a> <a href="/api/analysis">analysis json</a></small></h1>
<h2>커밋 (최근 24h, Agent 트레일러)</h2><table><tr><th>에이전트</th><th>커밋</th></tr>{rows_a}</table>
<h2>Devin run (최근 24h, owner)</h2><table><tr><th>owner</th><th>run</th><th>timeout</th><th>실패</th></tr>{rows_o}</table>
<h2>Codex run (최근 24h, 모델)</h2><small>전체 {_num(c.get('runs_24h', 0))} run · 실패 {_num(c.get('failed_24h', 0))} · 평균 {_num(c.get('avg_minutes_24h') or '-')}분</small>
<table><tr><th>모델</th><th>run</th></tr>{rows_m}</table>
</body></html>"""
    return HTMLResponse(page)


@app.get("/", response_class=HTMLResponse)
def index():
    s = _latest()
    if not s:
        return HTMLResponse("<meta http-equiv='refresh' content='10'><h1>rationale-hub</h1><p>아직 스냅샷이 없습니다. 곧 생성됩니다.</p>")
    recs = api_records(25)
    tasks = collect.task_health_summary()
    base = api_baseline()
    rows_t = "".join(
        f"<tr class='{'bad' if (t['fail_pct'] or 0) >= 50 else 'warn' if (t['fail_pct'] or 0) > 0 else ''}'><td>{html.escape(t['name'])}</td><td>{t['state']}</td>"
        f"<td>{t['failed_runs_seen']}/{t['distinct_runs_seen']}</td><td>{t['fail_pct']}</td><td>{html.escape(str(t['last_run'])[:19])}</td>"
        f"<td>{t['last_result']}</td><td>{html.escape(str(t['last_ok'])[:19])}</td></tr>" for t in tasks)
    rows_r = "".join(
        f"<tr><td>{html.escape(r['id'])}</td><td>{html.escape(str(r['ts'])[:19])}</td><td>{r['kind']}</td><td>{html.escape(str(r['agent']))}</td>"
        f"<td>{html.escape(str(r['why'] or '')[:160])}</td><td>{r['why_source']}{' (추정)' if r['inferred'] else ''}</td></tr>" for r in recs)
    hist = core.read_jsonl(core.STORE / "metrics.jsonl", 48)
    rows_h = "".join(
        f"<tr><td>{h['ts'][5:16]}</td><td>{h.get('commits_1h')}</td><td>{h.get('why_missing_pct_24h')}</td><td>{h.get('backups_24h')}</td>"
        f"<td>{h.get('devin_runs_24h')}</td><td>{h.get('devin_failed_24h')}</td><td>{h.get('devin_avg_min')}</td><td>{h.get('codex_runs_24h')}</td><td>{h.get('free_ram_gb')}</td></tr>"
        for h in reversed(hist[-24:]))
    g, b, d, c = s["git"], s["backups"], s["devin"], s["codex"]
    page = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta http-equiv="refresh" content="30">
<title>rationale-hub</title><style>
body{{font:14px system-ui,'Malgun Gothic',sans-serif;margin:16px;background:#101418;color:#dde3ea}}
h1{{font-size:20px}} h2{{font-size:15px;margin-top:22px;border-bottom:1px solid #2b3540;padding-bottom:4px}}
.cards{{display:flex;flex-wrap:wrap;gap:10px}} .card{{background:#1a222b;border-radius:8px;padding:10px 14px;min-width:150px}}
.card b{{font-size:22px;display:block}} table{{border-collapse:collapse;width:100%;margin-top:6px}}
td,th{{border-bottom:1px solid #26303a;padding:3px 6px;text-align:left;vertical-align:top;font-size:12.5px}}
tr.bad td{{background:#3a1c1c}} tr.warn td{{background:#35301a}} a{{color:#7cc4ff}} small{{color:#8a97a5}}
</style></head><body>
<h1>rationale-hub <small>스냅샷 {html.escape(s['ts'])} · 30초마다 자동 새로고침 · <a href="/agents">agents</a> <a href="/api/latest">json</a> <a href="/api/records">records</a> <a href="/api/tasks">tasks</a> <a href="/api/analysis">analysis</a> <a href="/healthz">health</a></small></h1>
<div class="cards">
<div class="card">커밋 1h / 24h<b>{g.get('commits_1h')} / {g.get('commits_24h')}</b></div>
<div class="card">커밋 이유 누락(24h)<b>{g.get('why_missing_pct_24h')}%</b></div>
<div class="card">git note 커버리지<b>{g.get('note_coverage_pct_24h')}%</b></div>
<div class="card">백업 24h / 전체<b>{b['backups_24h']} / {b['backups_total']}</b></div>
<div class="card">백업 이유 누락(전체)<b>{b['why_missing_pct_all']}%</b></div>
<div class="card">Devin run 24h<b>{d['runs_24h']}</b>실패 {d['failed_24h']} · timeout {d['timeout_pct_of_finished_24h']}% · 평균 {d['avg_minutes_24h']}분</div>
<div class="card">Codex run 24h<b>{c['runs_24h']}</b>실패 {c['failed_24h']} · 평균 {c['avg_minutes_24h']}분</div>
<div class="card">라이브<b>{s['live'].get('devin_headless')}D / {s['live'].get('codex_exec')}C</b>여유 RAM {s['live'].get('free_ram_gb')}GB</div>
<div class="card">이슈 큐<b>{s['records']['issues']['pending']}</b>gh: {html.escape(s['gh']['reason'])}</div>
</div>
{_trend_html(hist)}
<h2>시간별 지표(최근 24칸)</h2><table><tr><th>시각</th><th>커밋1h</th><th>이유누락%</th><th>백업24h</th><th>Devin24h</th><th>Devin실패</th><th>평균분</th><th>Codex24h</th><th>RAM</th></tr>{rows_h}</table>
<h2>예약 작업 건강도 (5분 샘플, 최근 7일 관측 run 기준)</h2><table><tr><th>작업</th><th>상태</th><th>실패/관측</th><th>실패%</th><th>마지막 run</th><th>result</th><th>마지막 성공</th></tr>{rows_t}</table>
<h2>최근 WHY 기록</h2><table><tr><th>id</th><th>시각</th><th>종류</th><th>에이전트</th><th>이유</th><th>출처</th></tr>{rows_r}</table>
<h2>백업 이유 출처 / 큐 / 기준선</h2><table>{_kv({'devin': d, 'backup': b, 'queues': s['queues'], 'git': g, 'baseline(before)': base})}</table>
</body></html>"""
    return HTMLResponse(page)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=core.HUB_PORT, log_level="warning")
