#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""agy_fanout.py - Antigravity work request -> 2 Devin (swe-2-max) + 1 Codex SOL 6.1 ultra, REALLY started.

Why this exists (2026-11-13, Grok Bot, user pt1u):
  `agy_devin.py launch` called from Antigravity's run_command produced run dirs with only PROMPT/meta
  (no stdout, no runner-summary). Antigravity runs every command inside a Windows job object and the
  tree dies when the command ends, so the detached child.ps1 (Start-Process) was killed seconds after
  launch while agy already printed RUNNING_ACTIVE. Runs started by Task Scheduler (DevinDispatchWatch)
  were fine. This launcher starts each dispatcher through WMI Win32_Process.Create (parent WmiPrvSE,
  outside the caller's job) and only prints STARTED after it saw the processes alive.

Lanes (file-disjoint):
  A  Devin  analysis / report, research-only -> data/agent-handoff/agy-fanout/<id>/devin-a/
  B  Devin  implementation: only files named with --files (else proposal-only) + .../devin-b/
  S  Codex  SOL 6.1 ultra (-Profile cli), sandbox read-only by default: independent design/verify;
            final report = last_message.md in its run dir.
Admission stays with devin_dispatch.ps1 / codex_dispatch.ps1 (caps, RAM/CPU, locks, dedupe).
This tool adds a 6 h request-hash dedupe (ledger.jsonl).

Usage:
  python -B agy_fanout.py launch --text "<request>" [--files a.py,b.js] [--sol-sandbox read-only|workspace-write]
  python -B agy_fanout.py launch --text-file req.txt [--dry-run] [--only A,B,S]
  python -B agy_fanout.py status <job_id>
Exit: 0 all lanes STARTED, 2 some FAILED, 1 none started / error, 4 DEDUPED (same request <6 h).
"""
import argparse, base64, hashlib, json, msvcrt, os, re, subprocess, sys, tempfile, time, uuid
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

KST = timezone(timedelta(hours=9))
HERE = Path(__file__).resolve().parent
TOOLS = Path(r"C:\Users\nninn\grokbot-tools")
REPO = Path(r"C:\AbandonWare\demo-1\demo-1\src")
STATE = REPO / "var" / "agy-fanout"
JOBS = STATE / "jobs"
LEDGER = STATE / "ledger.jsonl"
DEVIN_PS1 = TOOLS / "devin-dispatch" / "devin_dispatch.ps1"
DEVIN_SUB_CLI = TOOLS / "devin-sub" / "devin_sub.py"
DEVIN_SUB_RUNS = TOOLS / "devin-sub" / "runs"
DEVIN_RUNS = TOOLS / "devin-dispatch" / "runs"
CODEX_PS1 = TOOLS / "codex-dispatch" / "codex_dispatch.ps1"
CODEX_RUNS = REPO / "var" / "grokbot-codex-runs"
CONTENTION_RETRIES = 8
CONTENTION_WAIT_SEC = 15
DEDUPE_H = 6
STAGGER_SEC = 10
DENY_RE = re.compile(r"(^|[\\/])(\.env[^\\/]*|auth\.json|agents\.md|gemini\.md|\.git)([\\/]|$)|secret|token|credential|\.pem$|\.key$", re.I)
SKILLS = ("@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency "
          "@demo1-core-request-router @demo1-evidence-debugging @safe-source-edit @compile-verify-smoke")


def now():
    return datetime.now(KST)


def kst(dt=None):
    return (dt or now()).strftime("%Y-%m-%d %H:%M:%S KST")


def decode_output(b):
    # PS 5.1 redirection can be UTF-16; decoding it as UTF-8 first silently
    # accepts ASCII interspersed with NULs. Dispatchers also emit CP949.
    if b.startswith((b"\xff\xfe", b"\xfe\xff")):
        return b.decode("utf-16")
    for enc in ("utf-8-sig", "cp949"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            pass
    return b.decode("utf-8", errors="replace")


def read_text(p):
    return decode_output(Path(p).read_bytes())


# ---------------------------------------------------------------- process helpers
def ps_json(script, timeout=60):
    script = ("$ErrorActionPreference='Stop';"
              "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);" + script)
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    out = decode_output(r.stdout).strip()
    try:
        return json.loads(out) if out and r.returncode == 0 else None
    except ValueError:
        return None


def spawn_outside_job(cmdline, cwd):
    """Win32_Process.Create -> parent WmiPrvSE, not in the caller's job object (survives agy command end)."""
    env = dict(os.environ, AGYF_CMD=cmdline, AGYF_CWD=str(cwd))
    script = ("$ErrorActionPreference='Stop';[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
              "$r=Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
              "-Arguments @{CommandLine=$env:AGYF_CMD; CurrentDirectory=$env:AGYF_CWD};"
              "@{rv=[int]$r.ReturnValue; pid=[int]$r.ProcessId} | ConvertTo-Json -Compress")
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, timeout=60, env=env, stdin=subprocess.DEVNULL)
    try:
        d = json.loads(decode_output(r.stdout).strip())
    except ValueError:
        return None, "wmi_create_unparsed"
    if r.returncode != 0 or not isinstance(d, dict) or d.get("rv") != 0:
        return None, "wmi_create_failed" if not isinstance(d, dict) else "wmi_create_rv_%s" % d.get("rv")
    if not isinstance(d.get("pid"), int) or d["pid"] <= 0:
        return None, "wmi_create_no_pid"
    return d.get("pid"), None


def procs(names=("devin.exe", "codex.exe")):
    flt = " or ".join("Name='%s'" % n for n in names)
    d = ps_json("Get-CimInstance Win32_Process -Filter \"%s\" | Select-Object ProcessId,ParentProcessId,Name,CommandLine,"
                "@{n='Created';e={$_.CreationDate.ToString('o')}} | ConvertTo-Json -Compress -Depth 2" % flt)
    if d is None:
        return []
    return d if isinstance(d, list) else [d]


def alive(pid):
    if not pid:
        return False
    d = ps_json("if (Get-Process -Id %d -ErrorAction SilentlyContinue) { 'true' } else { 'false' }" % int(pid))
    return d is True


def fsize(p):
    try:
        return Path(p).stat().st_size
    except Exception:
        return -1


# ---------------------------------------------------------------- briefs
def lane_dir(jid, lane):
    return "data/agent-handoff/agy-fanout/%s/%s" % (jid, lane)


def devin_brief(jid, lane, request, files):
    out = lane_dir(jid, "devin-" + lane.lower())
    research = (lane == "A") or not files
    scope = ["%s/result.md" % out, "%s/result.json" % out] + ([] if research else list(files))
    first = re.sub(r"\s+", " ", request.strip())[:150]
    L = [SKILLS, "[ANTI-STOP] 끝까지 멈추지 말고 지시된 범위를 수행하고 검증하세요.", "",
         "# PASTE_DEVIN_agyfan-%s-%s" % (jid, lane),
         "- 상태: DIRECT (agy_fanout 즉시 실행, 큐 아님)",
         "owner: agy",
         "출처: Antigravity 작업 요청 fan-out | job %s | lane %s/3 | %s" % (jid, lane, kst()),
         "- Project Root: %s" % REPO, "Set-Location %s" % REPO,
         "외부 API: 0회 (실호출 0)", "EFFORT: max (swe-2-max)",
         "ledger: %s\\" % out.replace("/", "\\"), "",
         "## 0. 한 줄 목표",
         ("[분석/보고 레인] " if lane == "A" else "[구현 레인] ") + first, "",
         "- 수정 허용: " + ", ".join(scope),
         "- read-only: 위 허용 경로 외 모든 파일 (file-disjoint: 같은 job 의 다른 레인과 경로 겹침 없음)", "",
         "## 사용자 요청 원문", request.strip(), "",
         "## 레인 분담",
         "- A(Devin): 원인/현황 분석과 보고 (읽기 전용) -> %s/" % lane_dir(jid, "devin-a"),
         "- B(Devin): 구현 (허용 파일만) -> %s/" % lane_dir(jid, "devin-b"),
         "- S(Codex SOL 6.1): 독립 설계/검증 (읽기 전용) -> var\\grokbot-codex-runs\\<run>\\last_message.md",
         "다른 레인 범위는 건드리지 말 것.", "", "## 작업 단계"]
    if research:
        if lane == "A":
            L.append("D1: 요청 범위를 읽기 전용으로 조사 (file:line 근거, 현재 상태, 원인/위험). 파일 수정 금지.")
        else:
            L.append("D1: 구현 대상 파일이 요청에 명시되지 않아 PROPOSAL-ONLY. 수정할 파일과 정확한 변경안(diff 형태)을 설계. 파일 수정 금지.")
        L.append("D2: %s/result.md 에 (a) 결론 (b) 근거 file:line (c) 다음 단계 제안(파일+변경 요지), result.json 에 {status, evidence[], proposed_files[]} 기록." % out)
    else:
        L.append("D1: 허용 파일의 문제 원인을 확인하고 최소 단위로 수정 (수정 전 원본을 backups\\agyfan-%s\\ 에 보존, 새 의존성 금지)." % jid)
        L.append("D2: 포커스 검증 (해당 테스트/컴파일, RED -> GREEN). 전체 :test 금지.")
        L.append("D3: %s/result.md + result.json 에 변경 요약과 증거(명령+exit code) 기록." % out)
    L += ["D4: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 단일 라인 보고 후 종료 (STATUS: DONE|PARTIAL|HOLD|FAILED).", "",
          "## 수용 조건 (Acceptance)",
          "- A1: 허용 경로 안에서만 변경", "- A2: 미실행 항목은 NOT_RUN 으로 기록. Exit 0 은 DONE 이 아니다.",
          "- A3: result.md / result.json 이 위 폴더에 존재", "",
          "## 절대 금지",
          "- git push/commit/add -A/reset/stash 금지. .env/.secrets/토큰 열람·출력 금지. 외부 유료 API 실호출 금지. 401/403/429 재시도 금지.",
          "- 프로세스 kill/서버 재시작 금지. 같은 오류 2회 반복 시 방향 전환 후 ESCALATE 기록.", "",
          "[ANTI-STOP] 작업을 완료하고 보고서를 작성한 뒤 종료하세요."]
    return "\n".join(L) + "\n"


def codex_brief(jid, request, files, sandbox):
    first = re.sub(r"\s+", " ", request.strip())[:150]
    L = ["## Dispatch guards: you ARE the executing SOL lane of an agy fan-out. Do NOT call auto_route/codex_dispatch/codex_loop/Devin. "
         "No git commit/push, no .env/.secrets/auth.json reads. Stop on 401/403/429 (BLOCKED auth, no retry).", "",
         "EFFORT: ultra", "",
         "# PASTE_CODEX_agyfan-%s-S  (SOL 6.1 lane S of 3, %s)" % (jid, kst()),
         "SCOPE: %s/" % lane_dir(jid, "sol"),
         "RESEARCH: " + (", ".join(files) if files else str(REPO).replace("\\", "/")), "",
         "## Goal", "[독립 설계/검증 레인] " + first, "",
         "## 사용자 요청 원문", request.strip(), "",
         "## 레인 분담 (file-disjoint)",
         "- Devin A: 분석/보고 -> %s/  | Devin B: 구현 -> %s/ (+허용 파일)" % (lane_dir(jid, "devin-a"), lane_dir(jid, "devin-b")),
         "- 이 레인(S): sandbox %s. 소스 파일을 수정하지 말고 독립적으로 원인/설계/검증 계획을 세운다." % sandbox, "",
         "## Steps",
         "1. 요청 범위를 읽고 핵심 원인 후보와 근거(file:line)를 찾는다.",
         "2. 가장 작은 안전한 변경안과 검증 명령(포커스 테스트)을 제시한다. 실행한 명령만 PASS/FAIL 로 보고, 나머지는 NOT_RUN.",
         "3. 최종 메시지에 결론, 근거, 변경안, 검증 결과, Devin A/B 결과와 대조할 체크리스트를 30줄 이내로 쓴다.",
         "End with `STATUS: DONE|PARTIAL|BLOCKED - <evidence>`."]
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- launch per lane
def encoded_script(script):
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def write_cmd(job, lane, argv):
    out = job / ("lane-%s.out.txt" % lane)
    ex = job / ("lane-%s.exit.txt" % lane)
    for _p in (out, ex):  # stale exit file from an earlier attempt would be read as this attempt's result
        try:
            _p.unlink()
        except FileNotFoundError:
            pass
    # Cmd sees only ASCII and an encoded PowerShell program. Paths/argv cross
    # the shell boundary as JSON data, so &, %, !, quotes and Unicode in an
    # argument cannot become cmd syntax or environment expansion.
    payload = base64.b64encode(json.dumps({"argv": argv, "out": str(out), "exit": str(ex)},
                                         ensure_ascii=True).encode("utf-8")).decode("ascii")
    script = ("$ErrorActionPreference='Continue';"
              "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
              "$OutputEncoding=[Console]::OutputEncoding;"
              "$env:AWX_AUTO_ROUTE_DEPTH='1';"
              "$d=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('%s'))|ConvertFrom-Json;"
              "$code=1;try{$exe=[string]$d.argv[0];$nativeArgs=@($d.argv|Select-Object -Skip 1);"
              # grokfix-20261113: no pipeline here. A PS pipe stays open while a detached grandchild
              # (codex worker / child.ps1) inherits it, so this wrapper blocked until the model exited
              # and verify() only ever saw finished runs. Start-Process -Redirect* passes file handles.
              r"$nativeArgs=@($nativeArgs|ForEach-Object{if($_ -match '\s'){[string][char]34+$_+[char]34}else{$_}});"
              "$p=Start-Process -FilePath $exe -ArgumentList $nativeArgs -NoNewWindow -PassThru "
              "-RedirectStandardOutput $d.out -RedirectStandardError ($d.out+'.err');"
              "$null=$p.Handle;$p.WaitForExit();$code=$p.ExitCode}catch{$code=1};"
              "[IO.File]::WriteAllText($d.exit,([string]$code),[Text.UTF8Encoding]::new($false));exit $code") % payload
    body = ("@echo off\r\nsetlocal DisableDelayedExpansion\r\n"
            "set \"AWX_AUTO_ROUTE_DEPTH=1\"\r\nset \"ERRORLEVEL=\"\r\n"
            "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand %s\r\n"
            "exit /b %%ERRORLEVEL%%\r\n") % encoded_script(script)
    f = job / ("lane-%s.cmd" % lane)
    f.write_bytes(body.encode("ascii"))
    return f, out, ex


def launch_lane(job, lane, argv, dry_run=False):
    f, out, ex = write_cmd(job, lane, argv)
    # The WMI process does not inherit this Python process's environment.
    # Set the wrapper path in its own encoded program, then expand it once
    # inside quotes in cmd. Literal % characters inside the value are not
    # recursively expanded; delayed expansion is explicitly disabled.
    path_data = base64.b64encode(str(f).encode("utf-8")).decode("ascii")
    trampoline = ("$env:AGYF_WRAPPER=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('%s'));"
                  "& $env:ComSpec /d /v:off /s /c '\"\"%%AGYF_WRAPPER%%\"\"';exit $LASTEXITCODE") % path_data
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-EncodedCommand", encoded_script(trampoline)]
    launched = time.time()
    if dry_run:
        result = subprocess.run(command, cwd=REPO, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=180)
        pid, err = None, None
        if not ex.exists():
            err = "wrapper_no_exit_receipt_%s" % result.returncode
    else:
        pid, err = spawn_outside_job(subprocess.list2cmdline(command), REPO)
    return {"lane": lane, "wrapperPid": pid, "error": err, "out": str(out),
            "exitFile": str(ex), "launchedAt": launched}


def wait_dispatch(info, timeout=180):
    """Wait for the dispatcher (devin_dispatch.ps1 / codex_dispatch.ps1) to return; it exits after handing off."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if fsize(info["exitFile"]) > 0:
            text = read_text(info["exitFile"]).strip()
            if re.fullmatch(r"-?\d+", text):
                info["dispatchExit"] = int(text)
                info["dispatchOut"] = read_text(info["out"]) if fsize(info["out"]) >= 0 else ""
                return True
        time.sleep(2)
    info["dispatchOut"] = read_text(info["out"]) if fsize(info["out"]) > 0 else ""
    return False


def find_devin_run(stem, since):
    hits = []
    for d in DEVIN_RUNS.glob("*_%s_*" % stem):
        if d.is_dir() and d.stat().st_ctime >= since - 5:
            hits.append(d)
    # Ambiguous matches are not resolved by newest timestamp.
    return hits[0] if len(hits) == 1 else None


def parse_dispatch_output(text):
    decoder, found, pos = json.JSONDecoder(), None, 0
    diagnostics = []
    while pos < len(text):
        start = text.find("{", pos)
        if start < 0:
            diagnostics.append(text[pos:])
            break
        try:
            value, length = decoder.raw_decode(text[start:])
        except ValueError:
            diagnostics.append(text[pos:start + 1])
            pos = start + 1
            continue
        diagnostics.append(text[pos:start])
        if isinstance(value, dict) and ("ok" in value or "runDir" in value):
            found = value
        pos = start + length
    return found, "\n".join(diagnostics)


def last_json(text):
    return parse_dispatch_output(text)[0]


def resolve_run(ln):
    root = DEVIN_RUNS if ln["kind"] == "devin" else CODEX_RUNS
    if ln["kind"] == "devin" and ln.get("subRunId"):
        rid = ln["subRunId"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", rid):
            ln["state"], ln["reason"] = "FAILED", "sub_identity_invalid"
            return None
        try:
            row = json.loads(read_text(DEVIN_SUB_RUNS / rid / "sub-run.json"))
            if (not isinstance(row, dict) or row.get("id") != rid or Path(row.get("brief", "")).resolve() != Path(ln["brief"]).resolve()
                    or row.get("sourceBriefSha256") != ln.get("sourceBriefSha256")):
                raise ValueError("binding")
        except (OSError, ValueError, TypeError):
            ln["state"], ln["reason"] = "UNCONFIRMED", "sub_binding_unconfirmed"
            return None
        ln["subState"] = row.get("state")
        if not row.get("runDir"):
            ln["state"], ln["reason"] = row.get("state", "UNCONFIRMED"), row.get("reason", "")
            return None
        ln["runDir"] = row["runDir"]
    if ln.get("runDir"):
        path = Path(ln["runDir"]).resolve()
        if path.parent == root.resolve():
            return path  # Receipt can precede filesystem visibility; retry later.
        ln["state"], ln["reason"] = "FAILED", "run_dir_outside_dispatcher_root"
        return None
    if ln["kind"] == "devin":
        return find_devin_run(ln["stem"], ln["launchedAt"])
    hits = []
    for path in CODEX_RUNS.glob("*-%s-*" % ln["tag"]):
        try:
            meta = json.loads(read_text(path / "meta.json"))
            if (path.stat().st_ctime >= ln["launchedAt"] - 5 and
                    Path(meta.get("brief", "")).resolve() == Path(ln["brief"]).resolve()):
                hits.append(path)
        except (OSError, ValueError):
            continue
    return hits[0] if len(hits) == 1 else None


def matching_process(ln, rd, processes):
    # Both dispatchers put these exact output/input arguments on the model CLI.
    opt = r"--prompt-file" if ln["kind"] == "devin" else r"(?:-o|--output-last-message)"
    expected = rd / ("PROMPT.txt" if ln["kind"] == "devin" else "last_message.md")
    pattern = r'(?:^|\s)' + opt + r'(?:=|\s+)(?:"([^"]+)"|([^\s"]+))(?=\s|$)'
    hits = []
    for proc in processes:
        if (str(proc.get("Name", "")).lower() != ln["kind"] + ".exe" or
                not proc.get("ProcessId") or not proc.get("Created")):
            continue
        args = re.finditer(pattern, proc.get("CommandLine") or "", re.I)
        if any(Path(m.group(1) or m.group(2)).resolve() == expected.resolve() for m in args):
            hits.append(proc)
    return hits[0] if len(hits) == 1 else None


def verify(lanes, verify_sec):
    """Two observations >= 20 s apart: process alive both times (+ codex events.jsonl growing)."""
    deadline = time.monotonic() + verify_sec
    first = {}
    while True:
        ps = procs()
        for ln in lanes:
            if ln.get("state") in ("STARTED", "FAILED"):
                continue
            key = ln["lane"]
            rd = resolve_run(ln)
            hit = matching_process(ln, rd, ps) if rd else None
            ln.pop("pid", None)  # Never reuse a cached PID after a missing match.
            if ln.get("state") == "FAILED" or not rd:
                first.pop(key, None)
                continue
            ln["runDir"] = str(rd)
            if not hit:
                first.pop(key, None)
                if fsize(rd / "exit_code.txt") >= 0:
                    ln["state"], ln["reason"] = "FAILED", "model_exited_before_verification"
                continue
            ln["pid"] = hit["ProcessId"]
            if ln["kind"] == "devin":
                ln["liveLog"] = fsize(rd / "runner-output" / "command.live.log")
                ln["stderr"] = fsize(rd / "stderr.txt")
                ln["stdout"] = fsize(rd / "stdout.txt")  # Not required until exit.
                ready = ln["liveLog"] >= 0 and ln["stderr"] >= 0
            else:
                ln["events"] = fsize(rd / "events.jsonl")
                ready = ln["events"] >= 0
            if not ready:
                first.pop(key, None)
                continue
            identity = (hit["ProcessId"], hit["Created"], hit["CommandLine"])
            stamp = time.monotonic()
            previous = first.get(key)
            if (previous is None or previous[0] != identity or
                    ln.get("events", 0) < previous[2]):
                first[key] = (identity, stamp, ln.get("events", 0))
            elif stamp - previous[1] >= 20 and (ln["kind"] == "devin" or ln["events"] > previous[2]):
                ln["state"] = "STARTED"
                ln["evidence"] = {"pid": hit["ProcessId"], "created": hit["Created"],
                                  "observationGapSec": round(stamp - previous[1], 3),
                                  "eventsBefore": previous[2], "eventsAfter": ln.get("events")}
        if all(l.get("state") in ("STARTED", "FAILED") for l in lanes) or time.monotonic() >= deadline:
            break
        time.sleep(min(5, max(0, deadline - time.monotonic())))
    for ln in lanes:
        if ln.get("state") not in ("STARTED", "FAILED", "PENDING", "DISPATCHING", "UNCONFIRMED", "BLOCKED", "DELIVERY_UNKNOWN"):
            ln["state"] = "FAILED"
            ln["reason"] = "process_evidence_timeout"
    return lanes


def ledger_recent(h):
    if not LEDGER.exists():
        return None
    cut = time.time() - DEDUPE_H * 3600
    hit = None
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except ValueError as exc:
            raise ValueError("ledger_corrupt") from exc
        if not isinstance(r, dict):
            raise ValueError("ledger_corrupt")
        if r.get("hash") == h and r.get("epoch", 0) >= cut and not r.get("dryRun"):
            hit = r
    return hit


@contextmanager
def ledger_lock():
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "ledger.lock").open("a+b") as fh:
        if fh.seek(0, os.SEEK_END) == 0:
            fh.write(b"\0")
            fh.flush()
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)


def append_ledger(record):
    with LEDGER.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def reserve_request(h, jid, epoch):
    with ledger_lock():
        previous = ledger_recent(h)
        if previous:
            return previous
        append_ledger({"job": jid, "hash": h, "at": kst(), "epoch": epoch,
                       "state": "PENDING", "started": 0})
    return None


def auth_failure(code, receipt, output):
    if code in (401, 403, 429):
        return True
    if receipt:
        if receipt.get("reason") in ("auth_failed", "unauthorized", "forbidden", "ratelimit_cooldown", "rate_limited", "BLOCKED_AUTH"):
            return True
        if any(str(receipt.get(key)) in ("401", "403", "429") for key in ("status", "statusCode", "httpStatus")):
            return True
    return bool(re.search(r"(?i)\b(?:HTTP(?:/\d(?:\.\d)?)?|status\s*code|statusCode|httpStatus)"
                          r"[^\r\n\d]{0,48}(?:401|403|429)\b", output))


def dispatch_result(ln, dry_run):
    receipt, diagnostics = parse_dispatch_output(ln.get("dispatchOut") or "")
    code = ln.get("dispatchExit")
    ln["dispatchReason"] = receipt.get("reason") if receipt else None
    reason = ln["dispatchReason"]
    if receipt and receipt.get("subRunId"):
        for key in ("subRunId", "sourceBriefSha256", "subRecord"):
            ln[key] = receipt.get(key)
    # Admission failures can have native exit 0 (notably Devin).
    # Preview JSON echoes the request in briefText; it is not a live error.
    if auth_failure(code, receipt, diagnostics):
        ln["state"], ln["reason"] = "FAILED", "BLOCKED_auth"
    elif code == 0 and receipt and receipt.get("queued") and receipt.get("subRunId"):
        ln["state"], ln["reason"] = "PENDING", receipt.get("reason", "sub_queued")
    elif code == 3 or (receipt and (receipt.get("queued") or reason in ("cap", "pc_codex_cap", "cpu_soft_cap"))):
        ln["state"], ln["reason"] = "FAILED", "queued_cap"
    elif code != 0:
        ln["state"], ln["reason"] = "FAILED", "dispatcher_exit_%s" % code
    elif not receipt or receipt.get("ok") is not True:
        ln["state"], ln["reason"] = "FAILED", "dispatcher_rejected" if receipt else "dispatcher_receipt_missing"
    elif dry_run and receipt.get("dryRun" if ln["kind"] == "devin" else "preview") is not True:
        ln["state"], ln["reason"] = "FAILED", "dry_run_receipt_missing"
    elif dry_run:
        ln["state"], ln["reason"] = "DRYRUN", "dispatcher_preview_accepted"
    elif ln["kind"] == "devin" and receipt.get("started") is not True:
        ln["state"], ln["reason"] = "FAILED", "dispatcher_start_unconfirmed"
    if receipt and receipt.get("ok") is True and receipt.get("runDir"):
        ln["runDir"] = receipt["runDir"]


def cmd_launch(a):
    if os.environ.get("AWX_AGY_WORKER_ORIGIN") == "devin":
        print("BLOCKED reason=nested-antigravity-worker")
        return 2
    request = a.text if a.text else read_text(a.text_file)
    request = request.strip()
    if not request:
        print("FAILED reason=empty_request"); return 1
    files = []
    for item in (a.files or "").split(","):
        item = item.strip().replace("\\", "/")
        if not item:
            continue
        target = (REPO / item).resolve()
        try:
            relative = target.relative_to(REPO.resolve()).as_posix()
        except ValueError:
            print("FAILED reason=file_outside_repo"); return 1
        if DENY_RE.search(relative) or not target.is_file() or target == REPO.resolve():
            print("FAILED reason=file_scope_invalid"); return 1
        files.append(relative)
    files = sorted(set(files))
    only = {part.strip().upper() for part in a.only.split(",")}
    if not only or not only.issubset({"A", "B", "S"}) or a.verify_sec < 20:
        print("FAILED reason=lanes_or_verification_window_invalid"); return 1
    h = hashlib.sha256(json.dumps([request, files, sorted(only), a.sol_sandbox],
                                  ensure_ascii=True).encode("utf-8")).hexdigest()
    epoch = time.time()
    jid = now().strftime("%Y%m%d-%H%M%S") + "-" + h[:6] + "-" + uuid.uuid4().hex[:8]
    if not a.dry_run:
        prev = reserve_request(h, jid, epoch)
        if prev:
            print("DEDUPED reason=request_reserved job=%s" % prev.get("job"))
            return 4
    # Preview scratch is distinct from production jobs/state, and never
    # reserves a request. The staged copy therefore writes only in its lane.
    if a.dry_run:
        with tempfile.TemporaryDirectory(prefix="dry-run-", dir=HERE) as scratch:
            return run_lanes(a, request, files, only, h, jid, Path(scratch), epoch)
    job = JOBS / jid
    job.mkdir(parents=True, exist_ok=False)
    return run_lanes(a, request, files, only, h, jid, job, epoch)


def devin_submit_argv(brief, dry_run=False):
    return [sys.executable, "-B", str(DEVIN_SUB_CLI), "submit-brief", str(brief),
            "--model", "swe-2-max", "--wait-start", "120"] + (["--dry-run"] if dry_run else [])


def run_lanes(a, request, files, only, h, jid, job, epoch):
    (job / "request.txt").write_text(request, encoding="utf-8")
    lanes = []
    if "A" in only or "B" in only:
        for lane in ("A", "B"):
            if lane not in only:
                continue
            stem = "PASTE_DEVIN_agyfan-%s-%s" % (jid, lane)
            bp = job / (stem + ".txt")
            bp.write_text(devin_brief(jid, lane, request, files), encoding="utf-8")
            lanes.append({"lane": lane, "kind": "devin", "brief": str(bp), "stem": stem,
                          "argv": devin_submit_argv(bp, a.dry_run)})
    if "S" in only:
        stem = "PASTE_CODEX_agyfan-%s-S" % jid
        bp = job / (stem + ".txt")
        bp.write_text(codex_brief(jid, request, files, a.sol_sandbox), encoding="utf-8")
        tag = "agyfan-" + jid + "-S"
        lanes.append({"lane": "S", "kind": "codex", "brief": str(bp), "stem": stem, "tag": tag,
                      "argv": ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(CODEX_PS1),
                               "-Brief", str(bp), "-CpuWaitSeconds", "1", "-Profile", "cli", "-Effort", "ultra",
                                "-Sandbox", a.sol_sandbox, "-Tag", tag] + (["-Preview"] if a.dry_run else [])})
    print("[agy_fanout] job=%s lanes=%s fileCount=%d dryRun=%s" % (jid, ",".join(l["lane"] for l in lanes), len(files), a.dry_run), flush=True)
    blocked_auth = False
    for i, ln in enumerate(lanes):
        if blocked_auth:
            ln["state"], ln["reason"] = "FAILED", "BLOCKED_auth"
            continue
        if i and not a.dry_run:
            time.sleep(STAGGER_SEC)
        # grokfix-20261113: another dispatcher run holding the global dispatch lock
        # ({"ok":false,"reason":"dispatch_in_progress"}) is contention, not a verdict: retry.
        _attempt = 0
        while _attempt <= CONTENTION_RETRIES:
            if not a.dry_run and (job / "STOP").exists():
                ln["state"], ln["reason"] = "FAILED", "cancelled_before_dispatch"
                break
            for _k in ("state", "reason", "dispatchExit", "dispatchOut", "dispatchReason"):
                ln.pop(_k, None)
            try:
                info = launch_lane(job, ln["lane"], ln["argv"], dry_run=a.dry_run)
            except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
                ln["state"], ln["reason"] = "FAILED", "launch_%s" % type(exc).__name__
                break
            ln.update({k: v for k, v in info.items()})
            if info["error"]:
                ln["state"] = "FAILED"; ln["reason"] = info["error"]; break
            done = wait_dispatch(ln)
            if not done:
                ln["state"] = "FAILED"; ln["reason"] = "dispatcher did not return in 180s"; break
            dispatch_result(ln, a.dry_run)
            cpu_receipt, _ = parse_dispatch_output(ln.get("dispatchOut") or "")
            if (not a.dry_run and ln.get("reason") != "BLOCKED_auth" and
                    ln.get("dispatchExit") in (0, 3) and cpu_receipt and cpu_receipt.get("ok") is False and
                    cpu_receipt.get("reason") in ("cpu_wait", "cpu_peg", "pc_codex_cpu") and
                    not any(cpu_receipt.get(k) for k in ("pid", "runDir", "started"))):
                ln["state"], ln["reason"] = "CPU_WAIT", "waiting_for_cpu_below_87"
                (job / "status.json").write_text(json.dumps({"job": jid, "hash": h, "state": "CPU_WAIT",
                    "lanes": [{k: l.get(k) for k in ("lane", "kind", "state", "reason", "brief")} for l in lanes]}), encoding="utf-8")
                if (job / "STOP").exists():
                    ln["state"], ln["reason"] = "FAILED", "cancelled_before_dispatch"
                    break
                time.sleep(5)
                continue
            if (ln.get("state") == "FAILED" and _attempt < CONTENTION_RETRIES and not a.dry_run and
                    "dispatch_in_progress" in (ln.get("dispatchOut") or "")):
                print("[agy_fanout] lane %s: dispatch_in_progress (another dispatch holds the lock), retry %d/%d in %ss"
                      % (ln["lane"], _attempt + 1, CONTENTION_RETRIES, CONTENTION_WAIT_SEC))
                time.sleep(CONTENTION_WAIT_SEC)
                _attempt += 1
                continue
            break
        if ln.get("state") == "FAILED" and "dispatch_in_progress" in (ln.get("dispatchOut") or ""):
            ln["reason"] = "dispatch_in_progress_after_%d_retries" % CONTENTION_RETRIES
        blocked_auth = ln.get("reason") == "BLOCKED_auth"
    if blocked_auth:
        for ln in lanes:
            if ln.get("state") is None:
                ln["state"], ln["reason"] = "FAILED", "verification_not_run_after_auth_block"
    elif not a.dry_run:
        pending = [l for l in lanes if l.get("state") is None or l.get("state") == "PENDING"]
        if pending:
            verify(pending, a.verify_sec)
    started = 0
    for ln in lanes:
        st = ln.get("state")
        if st == "STARTED":
            started += 1
            extra = ("liveLog=%s stdout=%s stderr=%s" % (ln.get("liveLog"), ln.get("stdout"), ln.get("stderr"))) if ln["kind"] == "devin" else ("events.jsonl=%s" % ln.get("events"))
            print("STARTED lane=%s kind=%s pid=%s runDir=%s %s" % (ln["lane"], ln["kind"], ln.get("pid"), ln.get("runDir"), extra))
        else:
            print("%s lane=%s kind=%s reason=%s runDir=%s" % (st, ln["lane"], ln["kind"], ln.get("reason"), ln.get("runDir")))
    rec = {"job": jid, "hash": h, "at": kst(), "epoch": epoch, "state": "PENDING" if any(l.get("state") in ("PENDING", "DISPATCHING") for l in lanes) else "FINISHED", "started": started, "total": len(lanes), "dryRun": a.dry_run,
           "lanes": [{k: l.get(k) for k in ("lane", "kind", "state", "reason", "dispatchExit", "dispatchReason", "pid", "runDir", "brief", "evidence", "subRunId", "subRecord", "sourceBriefSha256")} for l in lanes]}
    (job / "status.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    if not a.dry_run:
        with ledger_lock():
            append_ledger({k: rec[k] for k in ("job", "hash", "at", "epoch", "state", "started", "total")})
    if a.dry_run:
        print("SUMMARY job=%s started=0/%d dryRun=True persistentJob=False" % (jid, len(lanes)))
        return 0 if all(l.get("state") == "DRYRUN" for l in lanes) else 1
    print("SUMMARY job=%s started=%d/%d (status: python -B %s status %s)" % (jid, started, len(lanes), Path(__file__), jid))
    return 0 if started == len(lanes) else (2 if started else 1)


def cmd_status(a):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", a.job):
        print("FAILED reason=invalid_job_id"); return 1
    job = JOBS / a.job
    rec = json.loads((job / "status.json").read_text(encoding="utf-8"))
    for ln in rec["lanes"]:
        if ln.get("subRunId"):
            resolved = resolve_run(ln)
            if resolved:
                ln["runDir"] = str(resolved)
            else:
                print("lane=%s devin subRunId=%s state=%s reason=%s" % (
                    ln["lane"], ln["subRunId"], ln.get("state"), ln.get("reason")))
                continue
        rd = ln.get("runDir")
        current = matching_process(ln, Path(rd), procs()) if rd else None
        live = bool(current and current["ProcessId"] == ln.get("pid") and
                    current["Created"] == (ln.get("evidence") or {}).get("created"))
        if ln.get("subRunId"):
            live = bool(current)  # Current observation; STARTED still requires two observations.
        if ln["kind"] == "devin" and rd:
            ex = Path(rd) / "exit_code.txt"
            print("lane=%s devin pid=%s alive=%s stdout=%s liveLog=%s exit=%s verdict=%s" % (
                ln["lane"], ln.get("pid"), live, fsize(Path(rd) / "stdout.txt"), fsize(Path(rd) / "runner-output" / "command.live.log"),
                read_text(ex).strip() if ex.exists() else "-", read_text(Path(rd) / "verdict.txt").strip() if (Path(rd) / "verdict.txt").exists() else "-"))
        elif rd:
            ex = Path(rd) / "exit_code.txt"
            print("lane=%s codex pid=%s alive=%s events=%s last_message=%s exit=%s" % (
                ln["lane"], ln.get("pid"), live, fsize(Path(rd) / "events.jsonl"), fsize(Path(rd) / "last_message.md"),
                read_text(ex).strip() if ex.exists() else "-"))
        else:
            print("lane=%s %s state=%s reason=%s" % (ln["lane"], ln["kind"], ln.get("state"), ln.get("reason")))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="action", required=True)
    l = sub.add_parser("launch")
    g = l.add_mutually_exclusive_group(required=True)
    g.add_argument("--text")
    g.add_argument("--text-file")
    l.add_argument("--files", default="")
    l.add_argument("--only", default="A,B,S", help="subset of lanes, e.g. A,S")
    l.add_argument("--sol-sandbox", default="read-only", choices=("read-only", "workspace-write"))
    l.add_argument("--verify-sec", type=int, default=90)
    l.add_argument("--dry-run", action="store_true")
    s = sub.add_parser("status")
    s.add_argument("job")
    a = p.parse_args(argv)
    try:
        return cmd_launch(a) if a.action == "launch" else cmd_status(a)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        # Request reservations remain fenced on uncertain failures.
        print("FAILED reason=%s" % type(exc).__name__)
        return 1


if __name__ == "__main__":
    sys.exit(main())
