#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_freshness_probe.py — 빌드 신선도 판정 (읽기 전용).

소스 최신 mtime vs 빌드 산출물(build/libs/*.jar, build/classes) 최신 mtime
vs 18180 리스너 JVM 시작 시각을 비교해 STALE_JAR / STALE_JVM / FRESH 를 출력한다.
네트워크 송신·프로세스 제어·파일 쓰기 없음. mtime/포트/프로세스 조회만 수행.

판정 우선순위:
  NO_ARTIFACT    : jar/classes 산출물이 하나도 없음
  STALE_JAR      : 소스 최신 mtime > 최신 산출물 mtime  → 재빌드 필요
  STALE_JVM      : JVM 시작 시각 < 최신 산출물 mtime    → 재시작 필요
  FRESH          : JVM >= 산출물 >= 소스
  JVM_DOWN       : 포트 리스너 없음(산출물 판정 결과를 artifactVerdict 에 별도 표기)
  INDETERMINATE  : 소스 루트 부재·조회 실패 등

exit code: 0=FRESH, 6=STALE_JAR, 7=STALE_JVM, 8=NO_ARTIFACT, 9=JVM_DOWN, 2=INDETERMINATE
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys

DEFAULT_SRC_ROOTS = ("src/main", "main/java", "main/resources")
SKIP_DIR_NAMES = {".git", "build", "node_modules", ".gradle"}
EXIT_BY_VERDICT = {
    "FRESH": 0,
    "STALE_JAR": 6,
    "STALE_JVM": 7,
    "NO_ARTIFACT": 8,
    "JVM_DOWN": 9,
    "INDETERMINATE": 2,
}


def _iso(ts_epoch):
    if ts_epoch is None:
        return None
    return datetime.datetime.fromtimestamp(
        ts_epoch, datetime.timezone.utc
    ).isoformat()


def newest_mtime(root):
    """루트 아래 최신 파일 mtime과 그 경로를 반환. 없으면 (None, None)."""
    best = None
    best_path = None
    count = 0
    if not os.path.isdir(root):
        return None, None, 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIR_NAMES]
        for name in filenames:
            p = os.path.join(dirpath, name)
            try:
                m = os.path.getmtime(p)
            except OSError:
                continue
            count += 1
            if best is None or m > best:
                best = m
                best_path = p
    return best, best_path, count


def scan_sources(root, src_roots):
    """존재하는 소스 루트들을 스캔해 통합 최신 mtime을 반환."""
    per_root = []
    best = None
    best_path = None
    for rel in src_roots:
        m, p, c = newest_mtime(os.path.join(root, rel))
        per_root.append(
            {"root": rel, "exists": m is not None, "fileCount": c,
             "newestMtimeUtc": _iso(m), "newestFile": p}
        )
        if m is not None and (best is None or m > best):
            best, best_path = m, p
    return best, best_path, per_root


def scan_artifacts(root):
    """build/libs/*.jar 와 build/classes 아래 최신 산출물 mtime."""
    libs = os.path.join(root, "build", "libs")
    jars = []
    if os.path.isdir(libs):
        for name in os.listdir(libs):
            if name.lower().endswith(".jar"):
                p = os.path.join(libs, name)
                try:
                    jars.append({"path": p, "mtimeUtc": _iso(os.path.getmtime(p)),
                                 "mtime": os.path.getmtime(p)})
                except OSError:
                    pass
    classes_dir = os.path.join(root, "build", "classes")
    cm, cp, cc = newest_mtime(classes_dir)
    newest_jar = max(jars, key=lambda j: j["mtime"]) if jars else None
    candidates = []
    if newest_jar is not None:
        candidates.append(newest_jar["mtime"])
    if cm is not None:
        candidates.append(cm)
    best = max(candidates) if candidates else None
    for j in jars:
        j.pop("mtime", None)
    return best, {
        "jars": jars,
        "classesDir": {"exists": cm is not None, "fileCount": cc,
                       "newestMtimeUtc": _iso(cm), "newestFile": cp},
    }


def listening_pids(port):
    """netstat -ano 에서 :port LISTENING PID 집합. 조회만 수행."""
    try:
        out = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True,
            timeout=30,
        ).stdout
    except Exception:
        return []
    pids = []
    suffix = ":%d" % port
    for line in out.splitlines():
        parts = line.split()
        # TCP  <local>  <foreign>  LISTENING  <pid>
        if len(parts) >= 5 and parts[3] == "LISTENING" \
                and parts[1].endswith(suffix):
            try:
                pid = int(parts[4])
            except ValueError:
                continue
            if pid not in pids:
                pids.append(pid)
    return pids


def process_start(pid):
    """CIM CreationDate → (이름, epoch 초). 실패 시 (None, None)."""
    ps = (
        "$p = Get-CimInstance Win32_Process -Filter 'ProcessId=%d';"
        "if ($p) { '{0}|{1}' -f $p.Name,"
        " $p.CreationDate.ToUniversalTime().ToString('o') }" % pid
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()
    except Exception:
        return None, None
    if "|" not in out:
        return None, None
    name, _, ts = out.partition("|")
    m = re.match(
        r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?", ts.strip())
    if not m:
        return name, None
    dt = datetime.datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S")
    frac = m.group(2) or ""
    micros = int(float("0" + frac) * 1_000_000) if frac else 0
    dt = dt.replace(microsecond=micros, tzinfo=datetime.timezone.utc)
    return name, dt.timestamp()


def main():
    ap = argparse.ArgumentParser(description="demo-1 build freshness probe (read-only)")
    ap.add_argument("--root", default=".", help="프로젝트 루트")
    ap.add_argument("--port", type=int, default=18180, help="JVM 리스너 포트")
    ap.add_argument("--src-root", action="append", default=None,
                    help="소스 루트(반복 지정, 기본: src/main main/java main/resources)")
    ap.add_argument("--json", action="store_true", help="JSON만 출력")
    args = ap.parse_args()

    root = os.path.abspath(args.root)
    src_roots = args.src_root or list(DEFAULT_SRC_ROOTS)

    src_best, src_best_path, per_root = scan_sources(root, src_roots)
    art_best, art_info = scan_artifacts(root)
    pids = listening_pids(args.port)

    jvm = {"port": args.port, "listeningPids": pids, "pid": None,
           "processName": None, "startTimeUtc": None, "startEpoch": None}
    for pid in pids:
        name, ts = process_start(pid)
        jvm["pid"], jvm["processName"], jvm["startEpoch"] = pid, name, ts
        jvm["startTimeUtc"] = _iso(ts)
        if name and "java" in name.lower():
            break  # java 계열 우선

    # 판정
    artifact_verdict = None
    verdict = "INDETERMINATE"
    reason = ""
    if src_best is None:
        reason = "no source files found under %s" % ", ".join(src_roots)
    elif art_best is None:
        verdict = "NO_ARTIFACT"
        reason = "no build/libs jar and no build/classes output"
    else:
        artifact_verdict = "STALE_JAR" if src_best > art_best else "FRESH"
        if src_best > art_best:
            verdict = "STALE_JAR"
            reason = "source newest (%s) > artifact newest (%s)" % (
                _iso(src_best), _iso(art_best))
        elif not pids or jvm["startEpoch"] is None:
            verdict = "JVM_DOWN" if not pids else "INDETERMINATE"
            reason = ("no listener on port %d" % args.port) if not pids \
                else "listener found but process start time unavailable"
        elif jvm["startEpoch"] < art_best:
            verdict = "STALE_JVM"
            reason = "jvm start (%s) < artifact newest (%s)" % (
                jvm["startTimeUtc"], _iso(art_best))
        else:
            verdict = "FRESH"
            reason = "jvm >= artifact >= source"

    result = {
        "schema": "awx.build-freshness-probe.v1",
        "probedAtUtc": _iso(datetime.datetime.now(
            datetime.timezone.utc).timestamp()),
        "root": root,
        "verdict": verdict,
        "artifactVerdict": artifact_verdict,
        "reason": reason,
        "source": {"newestMtimeUtc": _iso(src_best),
                   "newestFile": src_best_path, "roots": per_root},
        "artifacts": {"newestMtimeUtc": _iso(art_best), **art_info},
        "jvm": {k: v for k, v in jvm.items() if k != "startEpoch"},
        "exitCode": EXIT_BY_VERDICT[verdict],
    }

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("VERDICT: %s" % verdict)
        print("reason : %s" % reason)
        print("source newest : %s  %s" % (_iso(src_best), src_best_path))
        print("artifact newest: %s" % _iso(art_best))
        print("jvm    : pid=%s name=%s start=%s" % (
            jvm["pid"], jvm["processName"], jvm["startTimeUtc"]))
    sys.exit(EXIT_BY_VERDICT[verdict])


if __name__ == "__main__":
    main()
