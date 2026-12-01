#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""task_doctor - read-only classifier for scheduled-task failures.

Reads Get-ScheduledTask / Get-ScheduledTaskInfo through an injectable
PowerShell helper, Test-Path's each Action's executable and -File script,
and classifies the last result:

  LAUNCHER_MISSING  action exe or script path does not exist
  SEMANTIC_EXIT     launcher OK, recurring, script chose exit 1
  ONESHOT_STALE     failed once on a spent/one-shot trigger (no next run)
  ALREADY_RUNNING   scheduler refused a restart (0x800710E0)
  REAL_FAILURE      any other non-zero result
  OK                success / running / not-yet-run / terminated / disabled

Diagnosis only: never registers, changes, starts, or deletes a task.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

NOISE = re.compile(r"(?i)^(microsoft|google|adobe|onedrive|nvidia|msi|vigem|edge|optimize|user_feed)")

OK_TASK_RESULTS = {0, 267009, 267011, 267014, 267010}  # success, running, not-yet-run, terminated, disabled
ALREADY_RUNNING_CODES = {0x800710E0, 0x800710DF}      # operator/admin refused (instance active)

RESULT_TABLE = {
    0: ("OK", "성공"),
    1: ("SEMANTIC_EXIT", "스크립트 자체 exit 1 (의도된 FAIL 판정 가능)"),
    267009: ("OK", "0x41301 현재 실행 중"),
    267010: ("OK", "0x41302 사용 안 함"),
    267011: ("OK", "0x41303 아직 실행된 적 없음"),
    267014: ("OK", "0x41306 사용자/시스템이 종료"),
    0x800710E0: ("ALREADY_RUNNING", "재시작 거부 — 이미 실행 중"),
    0x80070002: ("REAL_FAILURE", "파일을 찾을 수 없음 (스케줄러 수준)"),
    0x800710DF: ("ALREADY_RUNNING", "인스턴스가 이미 존재"),
}

FIX = {
    "LAUNCHER_MISSING": "런처 재설치 또는 작업 Action 경로 재등록 (해당 install 스크립트부터 확인)",
    "SEMANTIC_EXIT": "스크립트 내부 FAIL 판정 로그를 확인해 조건 해소",
    "ONESHOT_STALE": "일회성 트리거 소진 — 필요하면 재등록, 아니면 무시 대상으로 표시",
    "ALREADY_RUNNING": "실행 중 인스턴스 종료 대기 또는 MultipleInstances 정책 조정",
    "REAL_FAILURE": "마지막 실행 로그·인자 확인 후 원인 수정, 수동 재실행으로 재확인",
    "OK": "조치 불필요",
}

OWNER_RULES = [
    (re.compile(r"(?i)^GrokBot-Rationale"), "rat (rationale-hub)"),
    (re.compile(r"(?i)^GrokBot"), "grok-bot"),
    (re.compile(r"(?i)^AWX_"), "awx control tower"),
    (re.compile(r"(?i)^awx"), "awx dispatcher"),
    (re.compile(r"(?i)devin"), "devin-dispatch"),
    (re.compile(r"(?i)codex|memhub"), "grokbot-tools"),
    (re.compile(r"(?i)aidealwatcher|tlsgateway"), "aidealwatcher"),
]


def run_ps(script: str, timeout: int = 60) -> str:
    if os.name != "nt":
        return ""
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", script], capture_output=True, timeout=timeout)
    return r.stdout.decode("utf-8", "replace")


TASK_PS = (
    "Get-ScheduledTask | ?{ $_.TaskPath -eq '\\' } | %{ $t=$_; $i=$t|Get-ScheduledTaskInfo; "
    "$acts=@($t.Actions | %{ $a=$_; $sp=$null; "
    "if ($a.Arguments -match '-File\\s+\"([^\"]+)\"') { $sp=$Matches[1] } "
    "elseif ($a.Arguments -match '-File\\s+([^\\s\"]+)') { $sp=$Matches[1] }; "
    "$exeOk=$null; "
    "if ($a.Execute) { $ex=[Environment]::ExpandEnvironmentVariables($a.Execute); "
    "$exeOk = $(if ($a.Execute -match '[\\\\/]|%') { [bool](Test-Path $ex) } "
    "else { [bool](Get-Command $a.Execute -ErrorAction SilentlyContinue) }) }; "
    "$spOk = $(if ($sp) { [bool](Test-Path ([Environment]::ExpandEnvironmentVariables($sp))) } else { $null }); "
    "[pscustomobject]@{execute=$a.Execute; arguments=$a.Arguments; script=$sp; exe_exists=$exeOk; script_exists=$spOk} }); "
    "[pscustomobject]@{name=$t.TaskName; state=[string]$t.State; "
    "last=($(if($i.LastRunTime -and $i.LastRunTime.Year -gt 2000){$i.LastRunTime.ToString('o')}else{''})); "
    "result=[int64]$i.LastTaskResult; "
    "next=($(if($i.NextRunTime -and $i.NextRunTime.Year -gt 2000){$i.NextRunTime.ToString('o')}else{''})); "
    "triggers=@($t.Triggers | %{ [string]$_.CimClass.CimClassName }); actions=$acts} } "
    "| ConvertTo-Json -Compress -Depth 5"
)


def result_hex(code) -> str | None:
    if code is None:
        return None
    return f"0x{int(code) & 0xFFFFFFFF:08X}"


def owner_of(name: str) -> str:
    for rx, owner in OWNER_RULES:
        if rx.search(name or ""):
            return owner
    return "user"


def missing_launchers(task: dict) -> list[str]:
    out = []
    for a in task.get("actions") or []:
        if a.get("execute") and a.get("exe_exists") is False:
            out.append(f"exe {a['execute']}")
        if a.get("script") and a.get("script_exists") is False:
            out.append(f"script {a['script']}")
    return out


def classify(task: dict) -> tuple[str, str]:
    miss = missing_launchers(task)
    if miss:
        return "LAUNCHER_MISSING", "경로 없음: " + "; ".join(miss)
    code = int(task.get("result") or 0) & 0xFFFFFFFF
    if code in ALREADY_RUNNING_CODES:
        return "ALREADY_RUNNING", f"result={result_hex(code)} 실행 중 재시작 거부"
    if code in OK_TASK_RESULTS:
        return "OK", RESULT_TABLE.get(code, (None, ""))[1] or f"result={code}"
    if not task.get("next"):
        return "ONESHOT_STALE", "다음 실행 없음 — 소진된 일회성 트리거"
    if code == 1:
        return "SEMANTIC_EXIT", "스크립트가 exit 1로 종료 (스크립트 자체 FAIL 판정 가능)"
    return "REAL_FAILURE", f"result={result_hex(code)}"


def diagnose(task: dict) -> dict:
    cls, reason = classify(task)
    return {"name": task.get("name", ""), "state": task.get("state", ""),
            "last": task.get("last", ""), "result": task.get("result"),
            "result_hex": result_hex(task.get("result")), "next": task.get("next", ""),
            "classification": cls, "reason": reason, "fix": FIX[cls],
            "owner": owner_of(task.get("name", "")),
            "actions": task.get("actions") or [], "triggers": task.get("triggers") or []}


def doctor(ps=run_ps, name_filter: str | None = None) -> list[dict]:
    raw = (ps(TASK_PS, 90) or "").strip()
    try:
        data = json.loads(raw.splitlines()[-1] if raw else "[]")
    except ValueError:
        return []
    if isinstance(data, dict):
        data = [data]
    rows = [diagnose(t) for t in data if t.get("name") and not NOISE.match(t["name"])]
    if name_filter:
        rows = [r for r in rows if name_filter.lower() in r["name"].lower()]
    order = {"REAL_FAILURE": 0, "LAUNCHER_MISSING": 1, "SEMANTIC_EXIT": 2,
             "ONESHOT_STALE": 3, "ALREADY_RUNNING": 4, "OK": 5}
    rows.sort(key=lambda r: (order.get(r["classification"], 9), r["name"]))
    return rows


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(description="read-only scheduled-task failure classifier")
    p.add_argument("--name", help="substring filter on task name")
    p.add_argument("--summary", action="store_true", help="one line per classification count")
    a = p.parse_args(argv)
    rows = doctor(name_filter=a.name)
    if a.summary:
        from collections import Counter
        print(json.dumps(dict(Counter(r["classification"] for r in rows)), ensure_ascii=False))
    else:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
