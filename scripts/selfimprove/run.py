"""Rule-first failure loop: one UTF-8 JSON line plus human summary; 0 PASS/1 FAIL/2 WARN."""
import argparse
import json
from pathlib import Path
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from selfimprove.classify import assist_unknown, catalog
from selfimprove.collect import collect
from selfimprove.common import bounded, events, output_lock, read_json, write_json
from selfimprove.measure import measure
from selfimprove.prescribe import prescribe
from selfimprove.verdict import verdict


def main(argv=None):
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,"reconfigure"):
            stream.reconfigure(encoding="utf-8",errors="strict")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=("all","collect","classify","prescribe","verdict","measure","end-hook"))
    parser.add_argument("--root",default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument("--sessions-dir",default=str(Path.home()/".codex/sessions"))
    parser.add_argument("--feedback-file", help="Explicit local receipt and journal linkage index; advisory projection only")
    parser.add_argument("--days",type=int)
    parser.add_argument("--max-seconds",type=float)
    parser.add_argument("--hook-stop",action="store_true",help="Codex Stop protocol; preserve analysis verdict in hook.json without requesting continuation")
    args = parser.parse_args(argv)
    if args.feedback_file and args.hook_stop:
        parser.error("feedback completion requires ordinary CLI output; hook transport is not completion")
    root = Path(args.root).resolve()
    result = {}
    started = time.monotonic()
    labels = {"classify":"분류","collect":"수집","prescribe":"처방","verdict":"판정","measure":"측정","all":"전체 실행","end-hook":"종료 수집"}
    try:
        output = bounded(root,"var/selfimprove")
        with output_lock(output):
            config = read_json(bounded(root,"configs/selfimprove.yaml"),{})
            days = args.days if args.days is not None else config.get("days",7)
            seconds = args.max_seconds if args.max_seconds is not None else config.get("max_seconds",45)
            if not 1 <= days <= 90 or not 0 < seconds <= 300:
                raise ValueError("invalid-budget")
            if (type(config.get('llm_enabled',False)) is not bool or config.get("auto_source_apply",False)
                    or not 1 <= config.get("top",5) <= 50 or not 3 <= config.get("revert_after_sessions",3) <= 100):
                raise ValueError("unsupported-policy-or-budget")
            output = bounded(root,"var/selfimprove")
            if args.command in ("all","collect","end-hook"):
                sessions = Path(args.sessions_dir).resolve()
                if not sessions.is_dir():
                    raise ValueError("sessions-dir-missing")
                result["collect"] = collect(root,sessions,output,days=days,max_seconds=min(seconds,3) if args.command=="end-hook" else seconds)
            rows = events(output)
            feedback_input = None
            if args.feedback_file:
                if args.command not in ("all", "prescribe"):
                    raise ValueError("feedback-requires-prescribe")
                from selfimprove.feedback import load_input
                feedback_input = load_input(root, args.feedback_file)
            if args.command in ('all','classify','prescribe','measure'):
                result['llm'] = assist_unknown(rows,output,enabled=config.get('llm_enabled',False),
                    budget=config.get('llm_budget',500),propose=args.command in ('all','classify'))
                rows = result['llm']['rows']
                cursor = read_json(output/'cursor.json',{})
                if cursor.get('classification_projection',cursor.get('schema',0))!=result['llm']['projection']:
                    cursor['classification_projection'] = result['llm']['projection']
                    write_json(output/'cursor.json',cursor)
            if args.command in ("all","classify"):
                result["classify"] = catalog(rows,output,llm_calls=result.get('llm',{}).get('llm_calls',0))
            if args.command in ("all","prescribe"):
                result["prescribe"] = prescribe(root,rows,output,top=config.get("top",5),
                    llm_calls=result.get('llm',{}).get('llm_calls',0), feedback=feedback_input)
            if args.command in ("all","verdict","end-hook"):
                budget = max(.05,6-(time.monotonic()-started)) if args.command=="end-hook" else seconds
                result["verdict"] = verdict(root,output,days=days,max_seconds=budget)
            if args.command in ("all","measure"):
                result["measure"] = measure(rows,output,after_sessions=config.get("revert_after_sessions",3))
            warn = (not rows or result.get("collect",{}).get("partial") or result.get("collect",{}).get("oversized",0)
                    or result.get("collect",{}).get("unreadable",0) or result.get("collect",{}).get("malformed",0)
                    or result.get("verdict",{}).get("partial") or result.get("verdict",{}).get("unreadable",0)
                    or result.get('llm',{}).get('unavailable'))
            code = 2 if warn else 0
            summary = {"status":"WARN" if warn else "PASS","command":args.command,"exit":code,
                       "events":len(rows),"types":len(result.get("classify",{}).get("types",[])),
                       "sessions_adjudicated":result.get("verdict",{}).get("session_count",0),
                       "contradictions":result.get("verdict",{}).get("contradictions",0),
                       "partial":bool(result.get("collect",{}).get("partial")),
                       "llm_calls":result.get('llm',{}).get('llm_calls',0),
                       "outbound_calls":result.get('llm',{}).get('outbound_calls',0),
                       "llm_reason":result.get('llm',{}).get('reason','not_requested'),"source_edits":0,
                       "llm_output_failure":result.get('llm',{}).get('output_failure'),
                       "artifact":"var/selfimprove"}
            if "prescribe" in result:
                summary["analysisStatus"] = summary["status"]
                publication = result["prescribe"].get("queuePublication")
                if not isinstance(publication, dict):
                    publication = {}
                summary["queuePublication"] = {
                    "status": publication.get("status", "UNKNOWN"),
                    "counts": publication.get("counts", {})}
            if args.feedback_file:
                from selfimprove.feedback import completion_contract
                projection = result.get("prescribe",{}).get("feedback",{})
                summary["analysisStatus"] = summary["status"]
                summary["feedback"] = projection.get("metrics")
                summary["feedbackCompletion"] = completion_contract(projection, analysis_pass=summary["analysisStatus"] == "PASS")
                summary["productCompletion"] = "NOT_PROVEN"
                if not summary["feedbackCompletion"]["canDeclareFeedbackComplete"]:
                    code = 2 if code == 0 else code
                    summary.update(status="WARN" if code == 2 else summary["status"], exit=code, partial=True)
    except BlockingIOError:
        code = 2
        summary = {"status":"WARN","exit":2,"reason":"analysis-busy"}
    except (OSError,ValueError,TypeError,KeyError) as error:
        code = 1
        summary = {"status":"FAIL","exit":code,"reason":"input-or-storage-error","error_class":type(error).__name__}
    if args.hook_stop:
        try:
            write_json(bounded(root,"var/selfimprove/hook.json"),summary)
        except (OSError,ValueError):
            summary = {"status":"FAIL","exit":1,"reason":"hook-artifact-unavailable"}
        message = {} if summary["status"]=="PASS" else {"systemMessage":"Self-improvement analysis "+summary["status"]+"; inspect var/selfimprove/hook.json. This is not a product verdict."}
        print(json.dumps(message,separators=(",",":")))
        return 0  # Hook transport succeeded; analysis exit remains in hook.json.
    print(json.dumps(summary,ensure_ascii=False,separators=(",",":")))
    print(labels[args.command]+": "+summary["status"],file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
