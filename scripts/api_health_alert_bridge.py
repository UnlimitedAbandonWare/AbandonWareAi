"""apikit check(0원 L0) 이상 감지 -> memsync/FOR_GROK/GROK_DOT_CHANNEL 이상신호 브릿지.

사용:
  python -B scripts/api_health_alert_bridge.py            # apikit check --json 실행 후 판정
  python -B scripts/api_health_alert_bridge.py --input apikit.json
  python -B scripts/api_health_alert_bridge.py --dry-run  # 파싱+요약만, 기록/전파 없음
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

ROOT = Path(__file__).resolve().parent.parent
KST = timezone(timedelta(hours=9))

FOR_GROK = ROOT / "data" / "agent-handoff" / "FOR_GROK.md"
CHANNEL = Path(os.environ.get("GROK_DOT_CHANNEL",
            r"C:\Users\nninn\Downloads\GROK_DOT_CHANNEL.md"))
STATE_JSON = ROOT / "data" / "agent-handoff" / "api-health" / "api-health-latest-alert.json"
MEMSYNC = ROOT / "scripts" / "memsync.py"

SEVERITY = [
    "KEY_INVALID_OR_EXPIRED", "QUOTA_OR_BALANCE", "PLAN_GATE", "RATE_LIMIT",
    "KEY_MISMATCH", "KEY_MISSING", "NETWORK",
]
_RANK = {c: i for i, c in enumerate(SEVERITY)}
MAX_SUMMARY = 200


def stamp_now():
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")


def run_apikit():
    p = subprocess.run(
        [sys.executable, "-B", "-m", "scripts.apikit", "check", "--json"],
        cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=300)
    return p.stdout, p.returncode


def parse_report(text):
    cleaned = re.sub(r"[\x00-\x08\x0b\x0e-\x1f]", "", text)
    start = cleaned.find("{")
    if start < 0:
        raise ValueError("no JSON object in apikit output")
    return json.loads(cleaned[start:], strict=False)


def extract_anomalies(report):
    rows = report.get("rows") or []
    bad = [r for r in rows if str(r.get("cls") or "").upper() != "OK"]
    bad.sort(key=lambda r: (_RANK.get(str(r.get("cls")), len(SEVERITY)),
                            str(r.get("provider"))))
    return bad


def summarize(anomalies):
    parts = ["%s:%s" % (r.get("provider") or "?",
                        str(r.get("cls") or "UNKNOWN")) for r in anomalies]

    def render(items):
        return "%d bad (%s)" % (len(parts), ", ".join(items))

    if len(render(parts)) <= MAX_SUMMARY:
        return render(parts)
    out = []
    for i, p in enumerate(parts):
        rest = len(parts) - i - 1
        cand = out + [p] + (["+%d more" % rest] if rest else [])
        if len(render(cand)) > MAX_SUMMARY:
            break
        out.append(p)
    remaining = len(parts) - len(out)
    if remaining:
        out.append("+%d more" % remaining)
    return render(out)[:MAX_SUMMARY]


def load_prev_state(path=None):
    path = Path(path) if path else Path(STATE_JSON)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(payload, path=None):
    path = Path(path) if path else Path(STATE_JSON)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    os.replace(str(tmp), str(path))


def append_line(path, line):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(line.rstrip("\n") + "\n")


def emit_memsync(kind, text):
    cmd = [sys.executable, "-B", str(MEMSYNC), "note", "--agent", "devin",
           "--kind", kind, "--text", text]
    try:
        p = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60)
        return {"cmd": " ".join(cmd), "exit": p.returncode}
    except Exception as e:
        return {"cmd": " ".join(cmd), "exit": -1, "error": str(e)[:120]}


def build_state(status, summary, anomalies, memsync_res):
    return {
        "stamp": stamp_now(),
        "status": status,
        "summary": summary,
        "anomaly_count": len(anomalies),
        "anomalies": [
            {"provider": r.get("provider"), "cls": r.get("cls"),
             "code": r.get("code"), "http": r.get("http"),
             "detail": str(r.get("detail") or "")[:120]}
            for r in anomalies],
        "memsync": memsync_res,
    }


def broadcast(status_tag, channel_tag, memsync_kind, memsync_text, summary):
    """반환: 수행한 전파 단계 결과 dict"""
    ts = stamp_now()
    res = {"memsync": emit_memsync(memsync_kind, memsync_text)}
    append_line(FOR_GROK, "[%s] %s | %s: %s" % (ts, status_tag, channel_tag, summary))
    res["for_grok"] = str(FOR_GROK)
    append_line(CHANNEL, "[%s] devin -> all | %s | %s: %s"
                % (ts, status_tag, channel_tag, summary))
    res["channel"] = str(CHANNEL)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description="apikit L0 health -> alert bridge")
    ap.add_argument("--input", help="apikit check --json 결과 파일")
    ap.add_argument("--dry-run", action="store_true",
                    help="파싱/요약만. memsync/파일 기록 없음")
    ap.add_argument("--quiet", action="store_true")
    ns = ap.parse_args(argv)

    if ns.input:
        text = Path(ns.input).read_text(encoding="utf-8", errors="replace")
        apikit_exit = None
    else:
        text, apikit_exit = run_apikit()
    report = parse_report(text)
    anomalies = extract_anomalies(report)
    summary = summarize(anomalies) if anomalies else "ALL OK"

    prev = load_prev_state()
    prev_status = prev.get("status")

    if not ns.quiet:
        tag = "ALERT" if anomalies else ("RECOVERED" if prev_status == "ALERT" else "OK")
        print("[%s] %s (anomalies=%d, prev=%s, apikit_exit=%s)"
              % (tag, summary, len(anomalies), prev_status or "none", apikit_exit))

    if ns.dry_run:
        return 1 if anomalies else 0

    if anomalies:
        mem_text = "⚠️ [API_HEALTH_DOWN] %s" % summary
        res = broadcast("ALERT", "API_HEALTH_FAIL", "ALERT", mem_text, summary)
        state = build_state("ALERT", summary, anomalies, res["memsync"])
        save_state(state)
        if not ns.quiet:
            print("state -> %s" % STATE_JSON)
        return 1

    if prev_status == "ALERT":
        res = broadcast("INFO", "API_HEALTH_RECOVERED", "INFO",
                        "[API_HEALTH_RECOVERED] ALL OK", "ALL OK")
        save_state(build_state("OK", "ALL OK", [], res["memsync"]))
        if not ns.quiet:
            print("recovered; state -> %s" % STATE_JSON)
        return 0

    save_state(build_state("OK", "ALL OK", [], None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
