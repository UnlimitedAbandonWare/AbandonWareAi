#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
demo1-vibe-live-runtime-proof: 4-Tier Live Runtime Verification Gate.
Offsets Vibe Coding illusions (Fake PASS, Stale Build, Unrestarted Server, Hidden Fallbacks).

Tiers:
1. Source Delta Check (SHA-256 + mtime)
2. Build Artifact Freshness (artifact.mtime >= source.mtime)
3. Running Process Freshness (process_start_time > build_time)
4. Live E2E Functional Proof (HTTP 200 + expected substring + 0 forbidden fallbacks)
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request
import urllib.error

# Ensure stdout handles UTF-8 on Windows consoles safely
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def get_file_info(path_str):
    if not path_str or not os.path.exists(path_str):
        return None
    p = os.path.abspath(path_str)
    stat = os.stat(p)
    hasher = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
    return {
        "path": p,
        "mtime": stat.st_mtime,
        "mtime_iso": datetime.datetime.fromtimestamp(stat.st_mtime, datetime.timezone.utc).isoformat(),
        "sha256": hasher.hexdigest(),
        "size": stat.st_size
    }


def find_listening_pid(port):
    try:
        output = subprocess.check_output(
            ["netstat", "-ano"],
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace"
        )
        for line in output.splitlines():
            line_clean = line.strip()
            if f":{port}" in line_clean and "LISTENING" in line_clean:
                parts = line_clean.split()
                if parts and parts[-1].isdigit():
                    return int(parts[-1])
    except Exception as e:
        sys.stderr.write(f"Warning: netstat error: {e}\n")
    return None


def get_process_start_time(pid):
    try:
        cmd = [
            "powershell", "-NoProfile", "-Command",
            f"(Get-Process -Id {pid}).StartTime.ToUniversalTime().ToString('o')"
        ]
        out = subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL).strip()
        if out:
            # Parse ISO 8601 string to timestamp
            # Format example: 2026-11-09T03:35:17.2896677Z
            out_clean = out.rstrip("Z")
            if "." in out_clean:
                dt_part, frac = out_clean.split(".", 1)
                frac = frac[:6]  # Truncate to microseconds
                out_clean = f"{dt_part}.{frac}"
                dt = datetime.datetime.strptime(out_clean, "%Y-%m-%dT%H:%M:%S.%f")
            else:
                dt = datetime.datetime.strptime(out_clean, "%Y-%m-%dT%H:%M:%S")
            dt = dt.replace(tzinfo=datetime.timezone.utc)
            return {
                "pid": pid,
                "startTimeIso": out,
                "timestamp": dt.timestamp()
            }
    except Exception:
        pass
    return None


def check_live_http(url, timeout=5.0, expect_substr=None, forbid_substrs=None, method="GET", body=None):
    forbid_substrs = forbid_substrs or []
    req = urllib.request.Request(url, method=method)
    if body:
        req.data = body.encode("utf-8")
        req.add_header("Content-Type", "application/json")
    
    result = {
        "url": url,
        "ok": False,
        "statusCode": None,
        "reason": None,
        "bodyLength": 0,
        "expectMatched": None,
        "forbiddenFound": []
    }
    
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content = resp.read().decode("utf-8", errors="replace")
            result["statusCode"] = resp.status
            result["bodyLength"] = len(content)
            
            if resp.status != 200:
                result["reason"] = f"HTTP status {resp.status} != 200"
                return result
            
            if expect_substr:
                if expect_substr in content:
                    result["expectMatched"] = True
                else:
                    result["expectMatched"] = False
                    result["reason"] = f"Expected substring '{expect_substr}' not found in response body"
                    return result
            
            for f in forbid_substrs:
                if f and f in content:
                    result["forbiddenFound"].append(f)
            
            if result["forbiddenFound"]:
                result["reason"] = f"Forbidden fallback strings found: {', '.join(result['forbiddenFound'])}"
                return result
            
            result["ok"] = True
            return result
    except urllib.error.HTTPError as e:
        result["statusCode"] = e.code
        result["reason"] = f"HTTP error {e.code}"
        return result
    except Exception as e:
        result["reason"] = f"Connection failed: {str(e)}"
        return result


def evaluate_gate(source=None, artifact=None, port=18180, url=None,
                  expect_substr=None, forbid_substrs=None, timeout=5.0):
    forbid_substrs = forbid_substrs or []
    report = {
        "status": "PASS",
        "reasonCode": "LIVE_VERIFIED_GREEN",
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "tier1_source": None,
        "tier2_artifact": None,
        "tier3_process": None,
        "tier4_http": None,
        "message": "All live verification tiers passed."
    }

    # Tier 1: Source
    if source:
        s_info = get_file_info(source)
        if not s_info:
            report["status"] = "FAIL"
            report["reasonCode"] = "SOURCE_FILE_NOT_FOUND"
            report["message"] = f"Source file does not exist: {source}"
            return report
        report["tier1_source"] = s_info

    # Tier 2: Build Artifact
    if artifact:
        a_info = get_file_info(artifact)
        if not a_info:
            report["status"] = "FAIL"
            report["reasonCode"] = "BUILD_ARTIFACT_NOT_FOUND"
            report["message"] = f"Build artifact does not exist: {artifact}"
            return report
        report["tier2_artifact"] = a_info

        if source and report["tier1_source"]:
            # Check if artifact is older than source
            # Allow 1.0 second filesystem slack
            if a_info["mtime"] < (report["tier1_source"]["mtime"] - 1.0):
                report["status"] = "FAIL"
                report["reasonCode"] = "BUILD_STALE_VERSUS_SOURCE"
                report["message"] = (
                    f"Build artifact ({a_info['mtime_iso']}) is older than "
                    f"source file ({report['tier1_source']['mtime_iso']}). Rebuild required."
                )
                return report

    # Tier 3: Process Lifecycle
    if port:
        pid = find_listening_pid(port)
        if not pid:
            report["status"] = "FAIL"
            report["reasonCode"] = "PROCESS_NOT_LISTENING"
            report["message"] = f"No process is listening on port {port}."
            return report

        p_info = get_process_start_time(pid)
        if not p_info:
            report["status"] = "FAIL"
            report["reasonCode"] = "PROCESS_INFO_UNAVAILABLE"
            report["message"] = f"Listening PID {pid} found on port {port}, but could not read process start time."
            return report
        report["tier3_process"] = p_info

        # Determine reference timestamp for code change
        ref_time = None
        ref_label = None
        if artifact and report.get("tier2_artifact"):
            ref_time = report["tier2_artifact"]["mtime"]
            ref_label = "build artifact"
        elif source and report.get("tier1_source"):
            ref_time = report["tier1_source"]["mtime"]
            ref_label = "source file"

        if ref_time is not None:
            # If process started before the code/artifact was modified, restart is needed!
            # Allow 2.0 seconds slack
            if p_info["timestamp"] < (ref_time - 2.0):
                report["status"] = "FAIL"
                report["reasonCode"] = "RUNTIME_PENDING_RESTART"
                report["message"] = (
                    f"Process PID {pid} was started at {p_info['startTimeIso']}, "
                    f"which is older than {ref_label} ({datetime.datetime.fromtimestamp(ref_time, datetime.timezone.utc).isoformat()}). "
                    f"Server restart is required to load new code."
                )
                return report

    # Tier 4: Live HTTP E2E Check
    if url:
        http_res = check_live_http(
            url,
            timeout=timeout,
            expect_substr=expect_substr,
            forbid_substrs=forbid_substrs
        )
        report["tier4_http"] = http_res
        if not http_res["ok"]:
            report["status"] = "FAIL"
            if http_res["forbiddenFound"]:
                report["reasonCode"] = "UNEXPECTED_FALLBACK"
            elif http_res["expectMatched"] is False:
                report["reasonCode"] = "EXPECTED_CONTENT_MISSING"
            else:
                report["reasonCode"] = "HTTP_ENDPOINT_FAILED"
            report["message"] = f"Live HTTP check failed: {http_res['reason']}"
            return report

    return report


def main():
    parser = argparse.ArgumentParser(description="4-Tier Live Runtime Verification Gate for Vibe Coding")
    parser.add_argument("--source", help="Source file that was allegedly modified")
    parser.add_argument("--artifact", help="Compiled artifact or bundle path")
    parser.add_argument("--port", type=int, default=18180, help="Server port (default: 18180)")
    parser.add_argument("--url", default="http://127.0.0.1:18180/chat", help="Live URL to probe (default: http://127.0.0.1:18180/chat)")
    parser.add_argument("--expect", dest="expect_substr", help="Substring required in HTTP response")
    parser.add_argument("--forbid", dest="forbid_substrs", action="append", help="Forbidden substring in HTTP response (repeatable)")
    parser.add_argument("--timeout", type=float, default=5.0, help="HTTP request timeout in seconds")
    parser.add_argument("--json", action="store_true", help="Print structured JSON report")
    args = parser.parse_args()

    # Default forbidden strings that represent silent fallbacks in demo-1
    default_forbids = ["spend_guard", "disabledReason", "model_unavailable", "managed_ollama_not_ready"]
    all_forbids = list(set(default_forbids + (args.forbid_substrs or [])))

    report = evaluate_gate(
        source=args.source,
        artifact=args.artifact,
        port=args.port,
        url=args.url,
        expect_substr=args.expect_substr,
        forbid_substrs=all_forbids,
        timeout=args.timeout
    )

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        status_color = "PASS" if report["status"] == "PASS" else "FAIL"
        print(f"[{status_color}] Reason: {report['reasonCode']}")
        print(f"Message: {report['message']}")
        if report["tier3_process"]:
            print(f"PID: {report['tier3_process']['pid']} (Started: {report['tier3_process']['startTimeIso']})")
        if report["tier4_http"]:
            print(f"HTTP: {report['tier4_http']['statusCode']} (Length: {report['tier4_http']['bodyLength']})")

    sys.exit(0 if report["status"] == "PASS" else 1)


if __name__ == "__main__":
    main()
