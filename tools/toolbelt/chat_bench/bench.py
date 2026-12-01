"""Bounded loopback benchmark gate; no implicit live model calls."""
import argparse
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def validate_target(url, concurrency, requests):
    target = urlsplit(url)
    if target.scheme != "http" or target.hostname != "127.0.0.1" or target.port != 18180 or target.username or target.password or target.path not in ("", "/") or target.query or target.fragment:
        raise ValueError("only-http-127.0.0.1-18180-allowed")
    if not 1 <= concurrency <= 5 or not 1 <= requests <= 60:
        raise ValueError("load-budget-exceeded")


def assess_cases(cases, requested):
    def percentile(values, percent):
        values = sorted(values)
        if not values:
            return None
        position = (len(values)-1)*percent
        low, high = math.floor(position), math.ceil(position)
        return round(values[low]+(values[high]-values[low])*(position-low), 2)
    good = [r for r in cases if r.get("status") == "OBSERVED" and
            type(r.get("firstBodyMs")) in (int,float) and r["firstBodyMs"] >= 0 and
            r.get("completed") is True and r.get("httpStatus") == 200 and
            (r.get("kind") != "attachment" or r.get("attachmentSentCount",0) > 0)]
    def stats(key, rows=good):
        values=[r[key] for r in rows if type(r.get(key)) in (int,float) and math.isfinite(r[key]) and r[key]>=0]
        return {"count":len(values),"p50":percentile(values,0.5),"p95":percentile(values,0.95)}
    return {"status":"PARTIAL" if len(cases)!=requested else "PASS" if len(good)==requested else "FAIL",
            "requested":requested,"observed":len(cases),"successful":len(good),
            "firstBodyMs":stats("firstBodyMs"),"answerElapsedMs":stats("elapsedMs"),
            "firstBodyMsAllCases":stats("firstBodyMs",cases),"answerElapsedMsAllCases":stats("elapsedMs",cases)}


def select_unsent_cases(cases, requested):
    if len(cases) != requested or sorted(r.get("case") for r in cases) != list(range(1,requested+1)):
        raise ValueError("resume-requires-complete-unique-case-ledger")
    return [r["case"]-1 for r in cases if r.get("status")=="FAIL" and
            r.get("elapsedMs") is None and r.get("httpStatus") is None and
            r.get("firstBodyMs") is None and r.get("requestId") is None and
            "ragRequested" not in r and r.get("chatPosts",0)==0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:18180")
    ap.add_argument("--concurrency", type=int, default=1)
    ap.add_argument("--requests", type=int, default=10)
    ap.add_argument("--run", action="store_true", help="Explicitly authorize live backend/model requests")
    ap.add_argument("--preflight", action="store_true", help="One browser readiness probe, zero chat sends")
    ap.add_argument("--resume-unsent", action="store_true", help="Resume only proven pre-send failures from the local metadata ledger")
    args = ap.parse_args()
    validate_target(args.base, args.concurrency, args.requests)
    marker = ROOT / "var/live-test/active.json"
    if marker.exists():
        print(json.dumps({"status": "NOT_RUN", "reasonCode": "live-test-marker-present"}))
        return 3
    try:
        with socket.create_connection(("127.0.0.1", 18180), timeout=1):
            pass
    except OSError:
        print(json.dumps({"status": "NOT_RUN", "reasonCode": "server-off"}))
        return 3
    if not args.run and not args.preflight:
        print(json.dumps({"status": "NOT_RUN", "reasonCode": "live-model-calls-require-run"}))
        return 3
    from playwright.sync_api import sync_playwright
    sys.path.insert(0,str(HERE.parent))
    from ui_smoke import STREAM_PROBE
    with sync_playwright() as pw:
        os.environ["K6_BROWSER_EXECUTABLE_PATH"]=pw.chromium.executable_path
    os.environ["AWX_AGENT_SPEND_GUARD"]="1"
    os.environ["AWX_AGENT_HOST"]="toolbelt-benchmark"
    artifacts=HERE.parent/"artifacts"
    artifacts.mkdir(exist_ok=True)
    baseline=[]
    indices=None
    if args.resume_unsent:
        if args.preflight:
            raise ValueError("resume-cannot-be-preflight")
        previous=json.loads((artifacts/"k6-summary.json").read_text(encoding="utf-8"))
        baseline=previous["cases"]
        indices=select_unsent_cases(baseline,args.requests)
        if not indices:
            print(json.dumps({"status":"NOT_RUN","reasonCode":"no-proven-unsent-cases"}))
            return 3
        (artifacts/"k6-before-resume.json").write_text(json.dumps(previous,ensure_ascii=False,indent=2),encoding="utf-8")
    if args.preflight:
        args.requests=1
    command = [str(HERE.parent / ".runtime/k6.exe"), "run", "--no-usage-report", "--log-format=json",
               "--env", "TB_BASE=" + args.base, "--env", "TB_REQUESTS=" + str(len(indices) if indices else args.requests),
               "--env", "TB_CONCURRENCY="+str(args.concurrency), "--env", "TB_STREAM_PROBE="+STREAM_PROBE,
               "--env", "TB_PREFLIGHT="+str(int(args.preflight)),
               "--env", "TB_CASE_INDICES="+json.dumps(indices),
               str(HERE / "chat.js")]
    cases=[]
    output_prefix="k6-preflight" if args.preflight else "k6"
    with (artifacts/(output_prefix+"-cases.jsonl")).open("w",encoding="utf-8") as progress:
        process=subprocess.Popen(command,cwd=HERE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding="utf-8",errors="replace")
        deadline=threading.Timer(60 if args.preflight else 1800,process.terminate)
        deadline.daemon=True
        deadline.start()
        try:
            for line in process.stdout:
                try:
                    message=json.loads(line).get("msg","")
                    if not message.startswith("TB_CASE "):
                        continue
                    row=json.loads(message.removeprefix("TB_CASE "))
                except (ValueError,AttributeError):
                    continue
                cases.append(row)
                progress.write(json.dumps(row,ensure_ascii=False)+"\n")
                progress.flush()
                print(json.dumps(row,ensure_ascii=False),flush=True)
            exit_code=process.wait()
        finally:
            deadline.cancel()
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
    if baseline:
        replaced={row["case"]:row for row in cases}
        cases=[replaced.get(row["case"],row) for row in baseline]
    result={**assess_cases(cases,args.requests),"surface":"/chat","k6ExitCode":exit_code,"cases":cases,
            "authStateSaved":False,"traceSaved":False,"metricMeaning":"UI first assistant body/request completion, not HTTP TTFB"}
    if baseline:
        result["resumedUnsentCases"]=len(indices)
        result["replayedSentCases"]=0
    if args.preflight:
        result["status"]="NOT_RUN" if exit_code==0 and len(cases)==1 and cases[0].get("reasonCode")=="browser-ready" else "FAIL"
        result["reasonCode"]="browser-ready-zero-sends" if result["status"]=="NOT_RUN" else "browser-preflight-failed"
    (artifacts/(output_prefix+"-summary.json")).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in result.items() if k!="cases"},ensure_ascii=False))
    return 0 if exit_code==0 and (result["status"]=="PASS" or args.preflight and result["status"]=="NOT_RUN") else 1


if __name__ == "__main__":
    raise SystemExit(main())
