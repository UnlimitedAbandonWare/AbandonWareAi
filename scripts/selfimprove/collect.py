"""Incremental structured tool-result collector; never exports conversation/log text."""
from datetime import timedelta
import json
from pathlib import Path
import re
import shlex
import time
from .classify import classify
from .common import (archive_corrupt_artifact, digest, events, inspect_json_artifact,
                     read_json, utc, write_json, write_text)

MAX_LINE = 8*1024*1024
SCRIPT = re.compile(r"(?:scripts[\\/][\w.\\/-]+\.(?:py|ps1)|[\w.-]+\.(?:bat|cmd))", re.I)
PYTHON_FLAGS = {"-B", "-u", "-I", "-E", "-s", "-S", "-O", "-OO", "-q"}


def invoked_command(argv):
    """Keep only a program and its positional script, never search later prose."""
    if not isinstance(argv,list) or not argv:
        return "shell"
    def unquote(value):
        value = str(value)
        return value[1:-1] if len(value)>1 and value[0]==value[-1] and value[0] in "\"'" else value
    program = unquote(argv[0]).replace("\\","/").rsplit("/",1)[-1].lower()
    allowed = {"python","python.exe","python3","powershell.exe","pwsh.exe","cmd.exe","java.exe","node.exe"}
    if program not in allowed:
        return "shell"
    if program.startswith("python"):
        index = 1
        while index<len(argv) and argv[index] in PYTHON_FLAGS:
            index += 1
        script = unquote(argv[index]) if index<len(argv) else ""
        if SCRIPT.fullmatch(script) and ".." not in Path(script.replace("\\","/")).parts:
            return program+" "+script.replace("\\","/")
    elif program in ("powershell.exe","pwsh.exe"):
        index = next((i for i,v in enumerate(argv[1:7],1) if str(v).lower()=="-command"),None)
        if index is not None and index+1<len(argv):
            lexer = shlex.shlex(str(argv[index+1])[:65536],posix=False)
            lexer.whitespace_split = True
            lexer.commenters = ""
            tokens = []
            try:
                for _ in range(10):
                    token = lexer.get_token()
                    if not token:
                        break
                    tokens.append(token)
            except ValueError:
                return program
            if tokens and tokens[0]=="&":
                tokens = tokens[1:]
            inner = invoked_command(tokens) if tokens and unquote(tokens[0]).lower() in ("python","python.exe","python3") else ""
            if " " in inner:
                return program+" -> "+inner
    return program


def extract(rec, source, line):
    payload = rec.get("payload", {})
    kind = payload.get("type")
    code, command, elapsed = None, "tool", 0
    if rec.get("type") == "event_msg" and kind == "item_completed":
        item = payload.get("item", {})
        if item.get("type") != "CommandExecution":
            return None  # response_item tool outputs are the canonical MCP source
        code = item.get("exit_code")
        if type(code) is not int or code == 0:
            return None
        text = str(item.get("stderr", ""))+"\n"+str(item.get("stdout", ""))
        argv = item.get("command",[])
        # Only the invocation position is exportable. Later arguments can
        # contain private prose which happens to look like a script path.
        command = invoked_command(argv)
        elapsed = int(float(item.get("duration",{}).get("secs",0))*1000)
    elif rec.get("type") == "response_item" and kind in ("function_call_output", "custom_tool_call_output"):
        raw = payload.get("output", "")
        if isinstance(raw, str):
            try:
                data = json.loads(raw)
            except ValueError:
                data = None
        else:
            data = raw
        if isinstance(data, dict):
            code = data.get("exit_code", data.get("exitCode"))
            failed = data.get("isError") is True or (type(code) is int and code != 0)
            text = json.dumps(data, ensure_ascii=False)
        else:
            text = str(raw)
            match = re.search(r"(?:Process exited with code|exit_code[\"']?\s*:)\s*(-?\d+)", text)
            code = int(match.group(1)) if match else None
            failed = text.startswith(("Script failed", "Error:", "Error executing tool")) or (code is not None and code != 0)
        if not failed:
            return None
    else:
        return None
    try:
        stamp = utc(rec["timestamp"]).isoformat()
    except (KeyError,ValueError,TypeError):
        return None
    type_id = classify(text)
    # Controlled signature instead of regex-only redaction: errors can contain
    # private queries, source excerpts, headers, or entire previous messages.
    return {"id":digest(f"{source}:{line}:{stamp}".encode()),"ts":stamp,
            "session":digest(source.encode())[:16],"source_file":source,"line":line,
            "command":command,"exit_code":code,"error_text":type_id,
            "type_id":type_id,"phase":"tool","elapsed_ms":elapsed}


def collect(root, sessions, output, days=7, now=None, max_seconds=45):
    now = utc(now)
    since = now-timedelta(days=days)
    recovered_corrupt = []
    for name, is_jsonl in (("cursor.json", False), ("events.jsonl", True),
                           ("observations.json", False), ("collect.json", False)):
        target = output / name
        report = inspect_json_artifact(target, jsonl=is_jsonl)
        if report["status"] == "corrupt":
            recovered_corrupt.append(archive_corrupt_artifact(output, target, report))
    cursor = read_json(output/"cursor.json", {"files":{}})
    rows = {row["id"]:row for row in events(output) if since <= utc(row["ts"]) <= now}
    if cursor.get("schema") != 7:
        cursor = {"schema":7,"files":{},"observations":{}}
        rows = {}  # migrate controlled command projection and exposure evidence
    added, scanned, malformed, oversized, unreadable = 0, 0, 0, 0, 0
    started = time.monotonic()
    partial = False
    for path in sorted(Path(sessions).rglob("*.jsonl")):
        if time.monotonic()-started >= max_seconds:
            partial = True
            break
        try:
            if path.is_symlink() or utc(datetime_from_mtime(path)) < since:
                continue
            source = "sessions/"+path.relative_to(sessions).as_posix()
            old = cursor["files"].get(source, {"offset":0,"line":0})
            with path.open("rb") as stream:
                head = digest(stream.read(4096))
                # A growing short file changes its prefix. Hash exactly the old
                # prefix length to distinguish append from replacement.
                stream.seek(0)
                prior_head = digest(stream.read(old.get("head_bytes",0)))
                if path.stat().st_size < old["offset"] or (old.get("head") and prior_head != old["head"]):
                    old = {"offset":0,"line":0}
                stream.seek(old["offset"])
                number = old["line"]
                offset = old["offset"]
                while True:
                    if time.monotonic()-started >= max_seconds:
                        partial = True
                        break
                    start = stream.tell()
                    raw = stream.readline(MAX_LINE+1)
                    if not raw:
                        break
                    if len(raw) > MAX_LINE:
                        oversized += 1
                        while raw and not raw.endswith(b"\n"):
                            raw = stream.readline(MAX_LINE+1)
                        number += 1
                        offset = stream.tell()
                        continue
                    if not raw.endswith(b"\n"):
                        stream.seek(start)  # in-progress append; retry on next call
                        break
                    number += 1
                    offset = stream.tell()
                    try:
                        rec = json.loads(raw)
                        payload = rec.get("payload",{})
                        item = payload.get("item",{})
                        is_result = ((rec.get("type")=="response_item" and payload.get("type") in ("function_call_output","custom_tool_call_output"))
                                     or (rec.get("type")=="event_msg" and payload.get("type")=="item_completed" and item.get("type")=="CommandExecution"))
                        if is_result and since <= utc(rec.get("timestamp")) <= now:
                            session = digest(source.encode())[:16]
                            stamp = utc(rec["timestamp"]).isoformat()
                            exposure = cursor["observations"].setdefault(session,{"session":session,"first":stamp,"last":stamp,"tool_results":0})
                            exposure["first"] = min(exposure["first"],stamp)
                            exposure["last"] = max(exposure["last"],stamp)
                            exposure["tool_results"] += 1
                        row = extract(rec, source, number)
                        if row and since <= utc(row["ts"]) <= now and row["id"] not in rows:
                            rows[row["id"]] = row
                            added += 1
                    except (ValueError,TypeError,AttributeError):
                        malformed += 1
                stream.seek(0)
                head_bytes = min(4096, offset)
                cursor["files"][source] = {"offset":offset,"line":number,
                                         "head":digest(stream.read(head_bytes)),"head_bytes":head_bytes}
        except OSError:
            unreadable += 1
            continue
        scanned += 1
        if partial:
            break
    ordered = sorted(rows.values(),key=lambda row:(row["ts"],row["id"]))
    write_text(output/"events.jsonl", "".join(json.dumps(row,ensure_ascii=False)+"\n" for row in ordered))
    write_json(output/"cursor.json", cursor)
    observed = [s for s in cursor["observations"].values() if utc(s["last"]) >= since]
    write_json(output/"observations.json", observed)
    result = {"events":len(rows),"added":added,"files":scanned,"partial":partial,
              "malformed":malformed,"oversized":oversized,"unreadable":unreadable,"llm_calls":0,
              "window_start":since.isoformat(),"window_end":now.isoformat(),
              "observed_sessions":len(observed),"elapsed_ms":int((time.monotonic()-started)*1000)}
    if recovered_corrupt:
        result["recoveredCorrupt"] = recovered_corrupt
    write_json(output/"collect.json", result)
    return result


def datetime_from_mtime(path):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
