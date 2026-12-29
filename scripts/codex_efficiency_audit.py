#!/usr/bin/env python3
"""codex_efficiency_audit.py — bounded Codex session efficiency audit.

codex_session_friction / codex_session_read_stats / uaw_dynamic_skill_bridge
세 스크립트를 in-process 호출로 재사용해 rollout *.jsonl 창(파일명 날짜,
최신 --max-files 개) 안에서만 집계한다. 원시 세션 프롬프트는 소비하지 않고
tool-call 레코드·마찰 지표의 집계치만 보고한다(샘플 수집 0, redaction 유지).

  - topRepeatedScripts : 반복 호출된 PowerShell/Bash/Python 스크립트
  - failureClusters    : tool family·스크립트별 실패 클러스터(rg/git/…)
  - tokenWaste         : AGENTS.md/SKILL.md 재읽기·truncated stdout 토큰 낭비
  - experienceReuseSignals : turn-start 문서 회상·Failed-Approach 회상 후보의 집계
  - uawFailurePattern  : UAW CFVM JB/CB 9-타일 라벨 + 스킬 마찰 EWMA
  - offloadCandidates / offloadRoi : Devin 오프로드 후보와 ROI 추정
  - mcpToolNames/waitBreakdown  : MCP 도구명 카운터 + wait batch/serial 분해

main()/build_report() 는 선택된 rollout 파일을 파일당 1회의 스트리밍 패스로
읽어 네 집계(friction·read_stats·uaw·tool_wait)를 동시에 산출한다.
collect_multi_pass() 가 레거시 4-패스 경로를 그대로 보존해 동등성 검증에 쓴다.

Usage:
    python -B scripts/codex_efficiency_audit.py
        [--sessions-dir PATH]  (default ~/.codex/sessions)
        [--days N]             (default 3)
        [--max-files N]        (default 24; 1-100)
        [--top N]              (default 10; 1-50)
        [--repo-root PATH]     (missing-script 존재 확인용)
        [--json] [--md] [--out PATH] [--pretty]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError): pass

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_session_friction as friction      # noqa: E402
import codex_session_read_stats as read_stats  # noqa: E402
import uaw_dynamic_skill_bridge as uaw         # noqa: E402

SCHEMA = "awx.codex-efficiency-audit.v1"
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SESSIONS = Path.home() / ".codex" / "sessions"
DEFAULT_TAIL_KIB = 1024
EST_BYTES_PER_TOKEN = 4  # read_stats out_bytes 와 같은 바이트→토큰 근사 계열
REUSE_DOC_TARGET_LIMIT = 1024  # per sampled session


def _bucket(value):
    """CfvmJbCbCalculator.bucket 과 동일 임계값 (>=0.66 high, >=0.33 mid)."""
    v = max(0.0, min(1.0, float(value)))
    return "high" if v >= 0.66 else ("mid" if v >= 0.33 else "low")


def _fresh_accumulator():
    """friction.scan_file/classify_record 가 요구하는 집계 버킷(main() 과 동일 키)."""
    return {
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "desktopProjection": friction._desktop_projection_counts(),
        "bytes_scanned": 0, "compactions": 0, "wait_calls": 0, "js_calls": 0,
        "poll_calls": 0, "doc_read_calls": 0, "task_started": 0, "task_complete": 0,
        "mcp_calls_by_family": Counter(),
        "spawn_agent": {"total": 0, "by_type": Counter()},
        "truncated_output": {"count": 0, "token_counts": []},
        "truncated_length": {"count": 0, "bytes_sum": 0}, "counters": Counter(),
        "reasons": Counter(), "refused_tokens": Counter(), "token_usage_shapes": Counter(),
        "mcp_failures": {"by_tool": Counter(), "samples": defaultdict(list)},
        "secret_samples": [], "sessions": {}, "errors": [],
        "script_calls": {"commands": 0, "failed": 0, "repeat_runs": 0,
                         "repeat_extra_calls": 0, "interactive_waits": 0,
                         "encoding_errors": 0, "interactive_samples": [],
                         "long_runs": [], "by_script": defaultdict(friction._new_script_row)},
        "tool_summary": defaultdict(friction._new_script_row),
        "spring_cycle": friction.spring_cycle_rows(),
        "spring_cycle_kpi_state": {name: {"retryCalls": 0, "retrySuccesses": 0}
                                   for name in friction.SPRING_CYCLE_CATEGORIES},
        "spring_cycle_observations": {},
    }


def _normalize_project_cwd(path_like):
    raw = str(path_like or "").strip()
    if not raw:
        return ""
    if (len(raw) >= 2 and raw[1] == ":") or "\\" in raw:
        import ntpath
        normed = ntpath.normpath(raw.replace("/", "\\")).replace("\\", "/")
    else:
        import posixpath
        normed = posixpath.normpath(raw)
    return normed.rstrip("/").lower()


def _session_header_cwd(path, max_lines=16):
    """Read ONLY session_meta.payload.cwd from rollout header without trusting turn_context or scanning bodies."""
    try:
        with open(path, "rb") as fh:
            for _ in range(max_lines):
                raw = fh.readline(65536)
                if not raw:
                    break
                if not raw.strip().startswith(b"{"):
                    continue
                try:
                    rec = json.loads(raw.decode("utf-8", errors="replace"))
                except ValueError:
                    continue
                if not isinstance(rec, dict) or rec.get("type") != "session_meta":
                    continue
                payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
                cwd = payload.get("cwd")
                if isinstance(cwd, str) and cwd.strip():
                    return cwd.strip()
    except OSError:
        return None
    return None


def _matches_project_cwd(path, project_cwd_norm):
    if not project_cwd_norm:
        return True
    cwd = _session_header_cwd(path)
    if not cwd:
        return False
    cwd_norm = _normalize_project_cwd(cwd)
    return cwd_norm == project_cwd_norm or cwd_norm.startswith(project_cwd_norm + "/")


def select_files(sessions_dir, days, max_files, project_cwd=None):
    """파일명 날짜 창 안 *.jsonl 을 최신 mtime 순 --max-files 개로 자른다."""
    root = Path(sessions_dir)
    if not root.is_dir():
        return [], 0
    try:
        files = [p for p in root.rglob("*.jsonl") if p.is_file()]
    except OSError:
        return [], 0
    matched = [p for p in files if friction.file_in_window(p, days)]

    def _mtime(p):
        try:
            return p.stat().st_mtime_ns
        except OSError:
            return 0

    matched.sort(key=_mtime, reverse=True)
    if project_cwd:
        proj_norm = _normalize_project_cwd(project_cwd)
        matched = [p for p in matched if _matches_project_cwd(p, proj_norm)]
    return matched[:max_files], len(matched)


def scan_friction(files):
    """선택 파일만 friction.scan_file 로 스캔한다(samples_max=0)."""
    out = _fresh_accumulator()
    for path in files:
        out["sessions"][path.name] = friction.scan_file(path, out, 0)
    return out


def _tool_wait_state():
    """tool_wait_report 와 단일 패스 수집기가 공유하는 집계 상태."""
    return {"names": Counter(), "fams": Counter(), "waits": Counter(),
            "cells": set(), "repolls": 0,
            "scratch": {"counters": Counter()}}


def _tool_wait_record(rec, path_name, st):
    """디코드된 레코드 한 건의 wait/MCP 집계(원본 tool_wait_report 본문)."""
    payload = rec.get("payload") if isinstance(rec, dict) else None
    if not isinstance(payload, dict):
        return
    rtype, ptype = rec.get("type"), payload.get("type")
    if rtype == "response_item" and ptype == "function_call":
        name = payload.get("name")
        if name not in friction.POLL_CALL_NAMES:
            return
        st["waits"][name] += 1
        if name == "wait":
            args = payload.get("arguments") or payload.get("input")
            if isinstance(args, str):
                args = friction.decode_record(args, st["scratch"],
                                              warn=False)
            cell = ((args.get("cell_id") or "?")
                    if isinstance(args, dict) else "?")
            key = (path_name, cell)
            st["repolls"] += int(key in st["cells"])
            st["cells"].add(key)
    elif rtype == "event_msg" and ptype == "item_completed":
        item = payload.get("item")
        if isinstance(item, dict) and item.get("type") == "McpToolCall":
            server = str(item.get("server") or "?")
            tool = str(item.get("tool") or "?")
            st["names"]["%s.%s" % (server, tool)] += 1
            st["fams"][friction.mcp_server_family(server)] += 1
            if tool in ("devin_sub_wait", "devin_sub_wait_batch"):
                st["waits"][tool] += 1


def _tool_wait_feed(line, path_name, st):
    """원본 tool_wait_report 의 라인 단위 진입점(바이트 프리필터+디코드)."""
    if not line.strip() or not (b"McpToolCall" in line
                                or b'"function_call"' in line):
        return
    rec = friction.decode_record(line, st["scratch"], warn=False)
    _tool_wait_record(rec, path_name, st)


def _tool_wait_result(st):
    names, fams, waits = st["names"], st["fams"], st["waits"]
    # Legacy aliases keep the original contract: serial meant only function
    # wait(), while batch collected every other polling/backoff primitive.
    legacy_serial_row = {"calls": waits.get("wait", 0),
                         "distinctCells": len(st["cells"]),
                         "repollCalls": st["repolls"]}
    legacy_batch = {k: waits[k] for k in sorted(waits) if k != "wait"}
    legacy_batch_row = {"calls": sum(legacy_batch.values()), "byName": legacy_batch}

    serial_names = ("wait", "wait_agent", "devin_sub_wait")
    batch_names = ("devin_sub_wait_batch",)
    backoff_names = ("sleep",)
    serial = {k: waits[k] for k in serial_names if waits.get(k)}
    batch = {k: waits[k] for k in batch_names if waits.get(k)}
    backoff = {k: waits[k] for k in backoff_names if waits.get(k)}
    serial_row = {"calls": sum(serial.values()), "byName": serial,
                  "distinctCells": len(st["cells"]), "repollCalls": st["repolls"]}
    batch_row = {"calls": sum(batch.values()), "byName": batch}
    backoff_row = {"calls": sum(backoff.values()), "byName": backoff}
    return {"mcpToolFamilies": dict(sorted(fams.items())),
            "mcpToolNames": dict(names.most_common()),
            "waitBreakdown": {"totalCalls": sum(waits.values()),
                              "batch": dict(legacy_batch_row),
                              "serial": dict(legacy_serial_row),
                              "batchWait": dict(batch_row),
                              "serialWait": dict(serial_row),
                              "localBackoff": backoff_row,
                              "basis": "legacy serial=wait,batch=non-wait; "
                                       "serialWait=wait+wait_agent+devin_sub_wait; "
                                       "batchWait=devin_sub_wait_batch; localBackoff=sleep"}}


def _tail_window(fh, tail_kib):
    if not tail_kib:
        return None, False
    end = fh.seek(0, os.SEEK_END)
    start = max(0, end - tail_kib * 1024)
    uaw._seek_complete_line(fh, start, end)
    return end, bool(start)


def _window_lines(fh, end):
    if end is None:
        yield from fh
        return
    remaining = end - fh.tell()
    while remaining > 0:
        line = fh.readline(remaining)
        if not line:
            break
        remaining -= len(line)
        yield line


def tool_wait_report(files, tail_kib=DEFAULT_TAIL_KIB):
    """friction 2차 스캔: MCP server.tool/family + wait batch/serial·(file,cell) 재폴링."""
    st = _tool_wait_state()
    for path in files:
        try:
            fh = open(path, "rb")
        except OSError:
            continue
        with fh:
            end, _ = _tail_window(fh, tail_kib)
            for line in _window_lines(fh, end):
                _tool_wait_feed(line, path.name, st)
    return _tool_wait_result(st)


def _script_row(name, row):
    entry = {"script": name.replace("\\", "/"), "calls": row["calls"],
             "failed": row["failed"], "sessions": len(row["sessions"]),
             "repeatRuns": row["repeat_runs"],
             "repeatExtraCalls": row["repeat_extra_calls"],
             "wallSeconds": round(row["wall_seconds"], 1),
             "maxWallSeconds": round(row["max_wall_seconds"], 1)}
    if row["failure_classes"]:
        entry["failureClasses"] = dict(row["failure_classes"])
    if row.get("missing_on_disk"):
        entry["missingOnDisk"] = True
    return entry


def top_repeated_scripts(out, top):
    """호출 수 내림차순 스크립트 반복 호출 상위 top."""
    rows = sorted(out["script_calls"]["by_script"].items(),
                  key=lambda kv: (-kv[1]["calls"], kv[0]))
    return [_script_row(n, r) for n, r in rows[:top]]


def failure_clusters(out, top):
    """tool family + 스크립트 두 축의 실패 클러스터(실패 수 내림차순)."""
    clusters = []
    for fam, row in out["tool_summary"].items():
        if row["failed"]:
            clusters.append({"kind": "tool-family", "cluster": fam,
                             "calls": row["calls"], "failed": row["failed"],
                             "failureClasses": dict(row["failure_classes"]),
                             "wallSeconds": round(row["wall_seconds"], 1)})
    for name, row in out["script_calls"]["by_script"].items():
        if row["failed"]:
            clusters.append({"kind": "script",
                             "cluster": name.replace("\\", "/"),
                             "calls": row["calls"], "failed": row["failed"],
                             "failureClasses": dict(row["failure_classes"]),
                             "exitCodes": dict(row["exit_codes"])})
    clusters.sort(key=lambda c: (-c["failed"], c["cluster"]))
    return clusters[:top]


def read_doc_stats(sessions_dir, days, max_files):
    """codex_session_read_stats.scan 으로 문서 언급·출력 바이트를 얻는다."""
    try:
        return read_stats.scan([str(sessions_dir)], days,
                               max_files=max_files)
    except Exception as exc:  # fail-soft: 문서 지표만 비우고 진행
        friction._nmb_warn("read_doc_stats", exc)
        return None


def token_waste(out, amp, stats):
    """문서 재읽기 바이트 + truncated stdout 토큰의 낭비 근사치."""
    trunc = out["truncated_output"]
    trunc_tokens = sum(trunc.get("token_counts") or [])
    reread_bytes = int((amp or {}).get("doc_reread_bytes") or 0)
    waste = {"agentsMdReads": 0, "skillMdReads": 0, "docMentionsOutBytes": 0,
             "inputTokens": 0, "outputTokens": 0}
    if stats:
        s = stats.get("summary") or {}
        t = stats.get("totals") or {}
        waste.update({"agentsMdReads": s.get("agents_md_reads", 0),
                      "skillMdReads": s.get("skill_md_reads", 0),
                      "docMentionsOutBytes": (s.get("agents_md_out_bytes", 0)
                                              + s.get("skill_md_out_bytes", 0)),
                      "inputTokens": t.get("input_tokens", 0),
                      "outputTokens": t.get("output_tokens", 0)})
    waste.update({"docRereadBytes": reread_bytes,
                  "truncatedOutputEvents": trunc.get("count", 0),
                  "truncatedOutputTokens": trunc_tokens,
                  "estWastedTokens": int(trunc_tokens
                                         + reread_bytes / EST_BYTES_PER_TOKEN)})
    return waste


def _uaw_skill_report(agg, top):
    """uaw.aggregate 결과 -> skillFriction 리포트(uaw_skill_friction 후반부)."""
    stats = agg.get("skills") or {}
    ranked = sorted(stats.items(),
                    key=lambda kv: (-kv[1].get("frictionEwma", 0.0),
                                    -kv[1].get("uses", 0), kv[0]))
    xs = [v.get("frictionEwma", 0.0) for _, v in ranked[:top]]
    ps = uaw.boltzmann(xs, uaw.temperature(agg.get("totalUses", 0))) if xs else []
    rows = [{"skill": n, "frictionEwma": v.get("frictionEwma", 0.0),
             "healthEwma": v.get("healthEwma", 0.5),
             "uses": v.get("uses", 0),
             "mentions": v.get("uses", 0),
             "linkedResults": v.get("linkedResults", 0),
             "linkedFailures": v.get("linkedFailures", 0),
             "unpairedCalls": v.get("unpairedCalls", 0),
             "consecutiveFailures": v.get("consecutiveFailures", 0),
             "circuitOpen": bool(v.get("circuitOpen")),
             "boltzmannP": round(p, 6)}
            for (n, v), p in zip(ranked[:top], ps)]
    return {"observedSessions": agg.get("observedSessions", 0),
            "totalUses": agg.get("totalUses", 0),
            "namesSource": agg.get("namesSource"),
            "skills": rows,
            "rawSignatures": agg.get("rawSignatures") or {},
            "coverage": agg.get("coverage") or {},
            "errors": agg.get("errors") or []}


def uaw_skill_friction(sessions_dir, days, max_files, top):
    """uaw_dynamic_skill_bridge 관측·집계(캐시 기록 없음) 스킬 마찰 상위 top."""
    try:
        obs = uaw.observe_sessions(sessions_dir=str(sessions_dir), days=days,
                                   max_sessions=max_files)
        agg = uaw.aggregate(obs)
    except Exception as exc:
        friction._nmb_warn("uaw_skill_friction", exc)
        return {"degraded": "observe-failed", "skills": [],
                "namesSource": "observe-failed"}
    return _uaw_skill_report(agg, top)


def uaw_failure_pattern(out, sessions_dir, days, max_files, top,
                        skill_friction=None):
    """CFVM JB/CB 9-타일 라벨 — planned=commands, executed=성공, failed=실패."""
    sc = out["script_calls"]
    planned = sc["commands"]
    executed = planned - sc["failed"]
    jb = round(executed / planned, 4) if planned else 0.0
    cb = round(sc["failed"] / planned, 4) if planned else 0.0
    return {"jb": jb, "cb": cb, "planned": planned,
            "executed": executed, "failed": sc["failed"],
            "pattern": "jb_%s_cb_%s" % (_bucket(jb), _bucket(cb)),
            "tileBasis": "CfvmJbCbCalculator jb=executed/planned cb=failed/planned",
            "skillFriction": (skill_friction if skill_friction is not None
                              else uaw_skill_friction(sessions_dir, days,
                                                      max_files, top))}


def offload_sections(out, amp, top):
    """반복·실패·장기실행 스크립트 -> Devin 오프로드 후보와 ROI 근사."""
    sc = out["script_calls"]
    total_tokens = sum(s.get("tokens", 0) for s in out["sessions"].values())
    commands = sc["commands"]
    sessions_with_tokens = sum(
        1 for s in out["sessions"].values()
        if s.get("token_snapshot_observed"))
    # 토큰 스냅샷이 하나도 없으면 per-call 추정은 성립하지 않는다 — 0으로
    # 나누지 않고 estTokensPerCall 을 None 으로 표기해 "미측정"을 구분한다.
    est_per_call = (total_tokens / commands
                    if commands and sessions_with_tokens else 0.0)
    candidates = []
    rows = sorted(sc["by_script"].items(),
                  key=lambda kv: (-(kv[1]["repeat_extra_calls"] * 2.0
                                    + kv[1]["failed"] * 1.5
                                    + kv[1]["wall_seconds"] / 60.0),
                                  kv[0]))
    for name, row in rows:
        reasons = []
        if row["repeat_extra_calls"]:
            reasons.append("repeated-invocation")
        if row["failed"]:
            reasons.append("failure-prone")
        if row["max_wall_seconds"] >= 300:
            reasons.append("long-running")
        if not reasons:
            continue
        candidates.append({"target": name.replace("\\", "/"),
                           "reasons": reasons, "calls": row["calls"],
                           "failed": row["failed"],
                           "repeatExtraCalls": row["repeat_extra_calls"],
                           "wallSeconds": round(row["wall_seconds"], 1),
                           "estTokensSaved": int((row["repeat_extra_calls"]
                                                  + row["failed"])
                                                 * est_per_call)})
        if len(candidates) >= top:
            break
    delegation = friction.delegation_metrics(out)
    delegate = delegation["actionCalls"]
    success = ((amp or {}).get("detail") or {}).get("success") or {}
    roi = {"delegationCalls": delegate, "localCommands": commands,
           "delegationRatioObserved": (amp or {}).get("delegation_ratio"),
           "delegationSharePct": (round(100.0 * delegate
                                        / (delegate + commands), 2)
                                  if (delegate + commands) else None),
           "repeatExtraCalls": sc["repeat_extra_calls"],
           "delegationActionCalls": delegation["actionCalls"],
           "delegationCoordinationCalls": delegation["coordinationCalls"],
           "estTokensPerCall": (round(est_per_call, 1)
                                if sessions_with_tokens else None),
           "sessionsWithTokens": sessions_with_tokens,
           "estRepeatTokensSaveable": int(sc["repeat_extra_calls"]
                                        * est_per_call),
           "commandSuccessRate": success.get("commandSuccessRate")}
    return candidates, roi


def _norm_key(path):
    """union dedup 키 — expand_sessions 와 같은 realpath+normcase 기준."""
    return os.path.normcase(os.path.realpath(os.fspath(path)))


def _ms(seconds):
    return round(seconds * 1000, 1)


def _read_stats_selected(sessions_dir, days, max_files, project_files=None):
    """read_stats.scan(...) 의 파일 선택만 재현(내용은 읽지 않는다).

    -> (selected_paths, since, eligible_count, selected_count).
    """
    since = time.time() - days * 86400
    until = float("inf")
    paths = (read_stats.expand_sessions([str(sessions_dir)]) if project_files is None
             else map(str, project_files))
    candidates = sorted(((read_stats.session_ts(path, "name"), path)
                         for path in paths),
                        reverse=True)
    eligible = [(ts, path) for ts, path in candidates if since <= ts <= until]
    selected = eligible[:max_files]
    return ([path for _, path in selected], since,
            len(eligible), len(selected))


def _uaw_selected(sessions_dir, days, max_sessions, project_files=None):
    ctx = uaw._observation_context(sessions_dir, days)
    if project_files is not None:
        obs, selected = uaw._select_rollouts(ctx, max_sessions=10_000)
        selected = [(mt, p) for mt, p in selected if p in project_files]
        return obs, selected
    return uaw._select_rollouts(ctx, max_sessions)


def _friction_session(path_name):
    """friction.scan_file 이 만드는 per-file session dict 와 동일 초기값."""
    return {"tokens": 0, "compactions": 0, "wait_calls": 0, "spawn_agent": 0,
            "exec_calls": 0, "exec_failed": 0, "run_len": 0,
            "doc_read_calls": 0, "mcp_calls": 0,
            "task_started": 0, "task_complete": 0,
            "last_call": None, "last_row": None, "_file": path_name}


class _ExperienceReuse:
    """Count recall opportunities from observed command completions in each session."""

    def __init__(self):
        self.counts = dict.fromkeys((
            "repeatedDocReads", "repeatedSkillReads", "repeatFailureStreaks",
            "repeatFailureExtraAttempts", "untrackedDocReads",
        ), 0)
        self.doc_bytes = 0
        self.failure_bytes = 0
        self.start_session()

    def start_session(self):
        self.seen_docs = set()
        self.last_failure = None
        self.in_failure_streak = False

    def observe(self, payload, failed):
        item = payload["item"]
        command = item.get("command")
        if isinstance(command, str):
            command = [command]
        if failed and command and payload.get("turn_id"):
            self._observe_failure(payload["turn_id"], command, item)
            return
        self.last_failure = None
        self.in_failure_streak = False
        if command and item.get("status") == "completed" and item.get("exit_code") in (None, 0):
            self._observe_doc_read(command, item)

    def _observe_doc_read(self, command, item):
        targets = friction._doc_targets(str(command[-1]))
        if not targets:
            return
        output = item.get("stdout") or item.get("aggregated_output") or ""
        bytes_per_target = len(str(output).encode("utf-8", "replace")) // len(targets)
        for target in sorted(targets):
            if target in self.seen_docs:
                key = "repeatedSkillReads" if target.rsplit("/", 1)[-1] == "skill.md" else "repeatedDocReads"
                self.counts[key] += 1
                self.doc_bytes += bytes_per_target
            elif len(self.seen_docs) < REUSE_DOC_TARGET_LIMIT:
                self.seen_docs.add(target)
            else:
                self.counts["untrackedDocReads"] += 1

    def _observe_failure(self, turn, command, item):
        # Fingerprints are confined to this sampled session and never reported.
        signature = hashlib.sha256(json.dumps(command).encode()).digest()
        key = (turn, signature, item.get("exit_code"))
        if key == self.last_failure:
            if not self.in_failure_streak:
                self.counts["repeatFailureStreaks"] += 1
                self.in_failure_streak = True
            self.counts["repeatFailureExtraAttempts"] += 1
            output = item.get("aggregated_output")
            parts = (output,) if output else (item.get("stdout"), item.get("stderr"))
            self.failure_bytes += sum(len(str(part).encode("utf-8", "replace")) for part in parts if part)
        else:
            self.last_failure = key
            self.in_failure_streak = False

    def result(self):
        # Tool-output bytes are a proxy. This excludes input and any recall cost.
        doc_tokens = self.doc_bytes // EST_BYTES_PER_TOKEN
        failure_tokens = self.failure_bytes // EST_BYTES_PER_TOKEN
        return {**self.counts, "estDocReadTokensSaved": doc_tokens,
                "estRepeatFailureTokensSaved": failure_tokens,
                "estTokensSaved": doc_tokens + failure_tokens}


def _collect_script_ref(refs_counter, rec, session):
    payload = rec.get("payload") if isinstance(rec, dict) else None
    if rec.get("type") != "event_msg" or not isinstance(payload, dict) or payload.get("type") != "item_completed":
        return
    item = payload.get("item")
    if not isinstance(item, dict) or item.get("type") != "CommandExecution":
        return
    cmd_list = item.get("command") or []
    if not isinstance(cmd_list, list):
        cmd_list = [cmd_list] if isinstance(cmd_list, str) else []
    refs = friction._script_refs_in_text(friction._command_names_text(cmd_list))
    if refs:
        cwd = item.get("cwd") or payload.get("cwd") or session.get("_cwd")
        cwd = cwd if isinstance(cwd, str) else None
        refs_counter.update((name, path, cwd) for name, path in set(refs))


class _SinglePassCollector:
    """rollout JSONL 을 파일당 1회 스트리밍으로 읽어 네 소비자
    (friction/tool_wait/read_stats/uaw)의 원시 집계를 동시에 모은다.

    각 소비자의 파일 선택·라인 처리·집계 의미는 원본 함수들과 동일하게
    재현한다 — 파일 내용 읽기(오픈+라인 순회)만 1회로 합친다.
    """

    def __init__(self, sessions_dir, days, max_files, files, top, tail_kib,
                 project_cwd=None):
        self.sessions_dir = Path(sessions_dir)
        self.days = days
        self.max_files = max_files
        self.files = list(files)
        self.top = top
        self.project_cwd = _normalize_project_cwd(project_cwd) if project_cwd else None
        self.out = _fresh_accumulator()
        self.tw = _tool_wait_state()
        self.reuse = _ExperienceReuse()
        self.rs_tot = {"sessions": 0, "calls": 0, "out_bytes": 0,
                       "input_tokens": 0, "output_tokens": 0,
                       "skipped_files": []}
        self.rs_per_file = defaultdict(
            lambda: {"reads": 0, "out_bytes": 0, "max_out": 0})
        self.rs_coverage = dict.fromkeys(
            ("tail_cut_sessions", "invalid_records",
             "calls_without_unique_output", "unpaired_outputs",
             "sessions_with_token_snapshot"), 0)
        self.rs_skipped = []
        self.rs_since = 0.0
        self.rs_eligible = 0
        self.rs_selected_n = 0
        self.rs_paths = []
        self.rs_dead = False
        self.uaw_obs = None
        self.uaw_skill_re = None
        self.uaw_token_map = None
        self.uaw_selected = []
        self.uaw_alive = True
        self.entries = []
        self.by_key = {}
        self.audit_entries = []
        self.script_refs = Counter()
        self.lines_scanned = 0
        self.coverage = {"tail_kib": tail_kib, "clipped_files": 0, "observed_files": 0}
        self.opened = 0
        self.open_errors = 0
        self.read_errors = 0

    def run(self):
        t0 = time.perf_counter()
        self._select()
        self.coverage["selected_files"] = len(self.entries)
        t_select = time.perf_counter()
        self._scan_union()
        t_scan = time.perf_counter()
        ctx = self._assemble()
        ctx["coverage"] = self.coverage
        t_done = time.perf_counter()
        ctx["bench"] = {
            "engine": "single-pass",
            "filesOpened": self.opened,
            "fileOpenAttempts": self.opened + self.open_errors,
            "fileOpenErrors": self.open_errors,
            "fileReadErrors": self.read_errors,
            "linesScanned": self.lines_scanned,
            "filesSelected": {"audit": len(self.files),
                              "readStats": self.rs_selected_n,
                              "uaw": len(self.uaw_selected)},
            "elapsedMs": {"selectMs": _ms(t_select - t0),
                          "scanMs": _ms(t_scan - t_select),
                          "assembleMs": _ms(t_done - t_scan),
                          "totalMs": _ms(t_done - t0)}}
        return ctx

    def _select(self):
        # In project mode select_files already checked the headers and capped
        # the sample. Secondary date orderings must not pull in other sessions.
        project_files = set(map(Path, self.files)) if self.project_cwd else None
        # read_stats selection — read_doc_stats 의 try/except -> None 의미 유지
        try:
            (self.rs_paths, self.rs_since, self.rs_eligible,
             self.rs_selected_n) = _read_stats_selected(
                self.sessions_dir, self.days, self.max_files,
                project_files=project_files)
        except Exception as exc:
            friction._nmb_warn("read_doc_stats", exc)
            self.rs_dead = True
            self.rs_paths = []
        self.rs_coverage.update(
            eligible_sessions=self.rs_eligible,
            selected_sessions=self.rs_selected_n)
        # uaw selection+discovery — uaw_skill_friction 의 try/except -> degraded
        try:
            self.uaw_obs, self.uaw_selected = _uaw_selected(
                self.sessions_dir, self.days, self.max_files,
                project_files=project_files)
            self.uaw_skill_re, self.uaw_token_map = uaw._rollout_scan_plan(
                self.uaw_obs["skillNames"])
        except Exception as exc:
            friction._nmb_warn("uaw_skill_friction", exc)
            self.uaw_alive = False
            self.uaw_selected = []
        # union: audit(files) 순서 우선, 그 뒤 rs-only, uaw-only 순으로 추가
        def entry(path):
            key = _norm_key(path)
            e = self.by_key.get(key)
            if e is None:
                e = {"key": key, "open": path, "roles": set(), "audit": None,
                     "rs_index": None, "session": None, "rs_calls": None,
                     "rs_outs": None, "rs_last_tok": None, "uaw_m": None}
                self.by_key[key] = e
                self.entries.append(e)
            return e

        for p in self.files:
            e = entry(p)
            e["roles"].update(("friction", "tool_wait"))
            e["audit"] = p
            self.audit_entries.append(e)
        for i, p in enumerate(self.rs_paths):
            e = entry(p)
            e["roles"].add("read_stats")
            e["rs_index"] = i
        for _, p in self.uaw_selected:
            entry(p)["roles"].add("uaw")

    def _scan_union(self):
        for e in self.entries:
            self._scan_file(e)

    def _scan_file(self, e):
        roles = e["roles"]
        if "friction" in roles:
            e["session"] = _friction_session(e["audit"].name)
            e["projection"] = friction._desktop_projection_counts()
            self.reuse.start_session()
        uaw_evidence = None
        if "uaw" in roles and self.uaw_alive:
            uaw_evidence = uaw._RolloutEvidence(
                self.uaw_obs["skillNames"], self.uaw_skill_re, self.uaw_token_map)
        if "read_stats" in roles and not self.rs_dead:
            e["rs_calls"] = []
            e["rs_outs"] = defaultdict(list)
            e["rs_last_tok"] = None
        try:
            fh = open(e["open"], "rb")
        except OSError as exc:
            self.open_errors += 1
            if "friction" in roles:
                self.out["errors"].append("%s: %s" % (e["audit"].name, type(exc).__name__))
            if "read_stats" in roles and not self.rs_dead:
                self.rs_skipped.append(
                    (e["rs_index"], {"error": type(exc).__name__}))
            if "uaw" in roles:
                e["uaw_m"] = {"error": True}
            return
        self.opened += 1
        if "friction" in roles:
            self.out["opened_files"] = self.out.get("opened_files", 0) + 1
        try:
            with fh:
                self._read_window(fh, e, uaw_evidence)
        except OSError as exc:
            self.read_errors += 1
            if "friction" in roles:
                self.out["errors"].append("%s: %s" % (e["audit"].name, type(exc).__name__))
            if "read_stats" in roles and not self.rs_dead:
                self.rs_skipped.append(
                    (e["rs_index"], {"error": type(exc).__name__}))
                e["rs_calls"] = None
            if "uaw" in roles:
                e["uaw_m"] = {"error": True}
            return
        if uaw_evidence is not None:
            e["uaw_m"] = uaw_evidence.finish()
        if "friction" in roles:
            friction._close_repeat_run(e["session"], self.out)
            friction.merge_counts(self.out["desktopProjection"], e["projection"])
        if ("read_stats" in roles and not self.rs_dead
                and e["rs_calls"] is not None):
            self._rs_finish_file(e)

    def _read_window(self, fh, entry, evidence):
        end, clipped = _tail_window(fh, self.coverage["tail_kib"])
        uaw_cutoff = 0
        if evidence is not None:
            if end is None:
                end = fh.seek(0, os.SEEK_END)
                fh.seek(0)
            uaw_cutoff = max(0, end - uaw.MAX_ROLLOUT_TAIL_BYTES)
            evidence.metrics["truncated"] = clipped or bool(uaw_cutoff)
        position = fh.tell()
        for line in _window_lines(fh, end):
            self.lines_scanned += 1
            self._feed_line(line, entry, evidence if position >= uaw_cutoff else None)
            position += len(line)
        self.coverage["observed_files"] += 1
        self.coverage["clipped_files"] += clipped
        if clipped and "read_stats" in entry["roles"]:
            self.rs_coverage["tail_cut_sessions"] += 1

    def _feed_line(self, line, e, uaw_evidence):
        roles = e["roles"]
        if not line.strip():
            if uaw_evidence is not None:
                uaw_evidence.feed(line, None)
            return
        need_json = ("friction" in roles or "tool_wait" in roles
                     or ("read_stats" in roles and not self.rs_dead)
                     or (uaw_evidence is not None
                         and (b"response_item" in line or b"token_count" in line)))
        parsed = None
        jexc = None
        if need_json:
            try:
                parsed = json.loads(line)
            except ValueError as exc:
                jexc = exc
        if uaw_evidence is not None:
            uaw_evidence.feed(line, parsed)
        is_dict = isinstance(parsed, dict)
        if "friction" in roles:
            self.out["bytes_scanned"] += len(line)
            if jexc is not None:
                self.out.setdefault("counters", Counter())[
                    "invalid_records"] += 1
                friction._nmb_warn("classify_line", jexc)
                rec = {}
            elif not is_dict:
                self.out.setdefault("counters", Counter())[
                    "invalid_records"] += 1
                rec = {}
            else:
                rec = parsed
            session = e["session"]
            if is_dict and e.get("projection") is not None:
                friction._observe_desktop_projection(rec, e["projection"])
            if is_dict:
                _collect_script_ref(self.script_refs, rec, session)
            calls_before, failed_before = session["exec_calls"], session["exec_failed"]
            friction.classify_record(rec, self.out, session)
            payload = rec.get("payload")
            if session["exec_calls"] > calls_before:
                self.reuse.observe(payload, session["exec_failed"] > failed_before)
            if (rec.get("type") == "response_item"
                    and isinstance(payload, dict)
                    and payload.get("type") in ("function_call_output",
                                                "custom_tool_call_output")):
                self._friction_output_block(payload, session)
        if ("tool_wait" in roles
                and (b"McpToolCall" in line or b'"function_call"' in line)):
            _tool_wait_record(parsed if is_dict else {}, e["audit"].name,
                              self.tw)
        if ("read_stats" in roles and not self.rs_dead
                and e["rs_calls"] is not None):
            try:
                self._rs_feed_line(e, parsed, jexc, is_dict)
            except OSError:
                raise
            except Exception as exc:
                self._kill_rs(exc)

    def _friction_output_block(self, payload, session):
        """scan_file 의 function_call_output 봉투 정규식 블록과 동일."""
        out = self.out
        output = payload.get("output", "")
        oline = (output if isinstance(output, str)
                 else json.dumps(output, ensure_ascii=False)).encode(
                     "utf-8", errors="replace")
        if b'"reason"' in oline or b'firstBlockingRule' in oline:
            for m in friction.REASON_RE.finditer(oline):
                reason = m.group(1).decode("utf-8", "replace")
                out["reasons"][reason if reason in friction.REPORT_REASON_CODES
                              else "other_reason"] += 1
        if b'refus' in oline:
            for m in friction.REFUSED_WORD_RE.finditer(oline):
                out["refused_tokens"][m.group(0).decode("utf-8", "replace")[:80]] += 1
        samples_max = 0
        for key, pat in friction.SIMPLE_COUNTERS.items():
            if pat in oline:
                cnt = oline.count(pat)
                out["counters"][key] += cnt
                session.setdefault(key, 0)
                session[key] += cnt
                if (key.startswith("secret_pattern")
                        and len(out["secret_samples"]) < samples_max):
                    out["secret_samples"].append(
                        {"session": session.get("_file", "")}
                        | friction.masked_hold_sample(oline))
        for m in friction.TRUNC_TOKEN_RE.finditer(oline):
            out["truncated_output"]["count"] += 1
            n = int(m.group(1))
            out["truncated_output"]["token_counts"].append(n)
            session.setdefault("trunc_warn", 0)
            session["trunc_warn"] += 1
        for m in friction.TRUNC_LEN_RE.finditer(oline):
            out["truncated_length"]["count"] += 1
            out["truncated_length"]["bytes_sum"] += int(m.group(1))

    def _kill_rs(self, exc):
        if not self.rs_dead:
            self.rs_dead = True
            friction._nmb_warn("read_doc_stats", exc)

    def _rs_feed_line(self, e, parsed, jexc, is_dict):
        """read_stats.scan 의 per-line 추출과 동일(payload-or-record 폴백 포함)."""
        if jexc is not None:
            self.rs_coverage["invalid_records"] += 1
            return
        r = parsed
        p = r.get("payload", r) if is_dict else None
        if not isinstance(p, dict):
            self.rs_coverage["invalid_records"] += 1
            return
        t = p.get("type")
        if r.get("type") == "event_msg" and t == "token_count":
            info = p.get("info")
            if isinstance(info, dict):
                usage = info.get("total_token_usage")
                if isinstance(usage, dict) and all(
                        type(usage.get(key)) is int and usage[key] >= 0
                        for key in ("input_tokens", "output_tokens")):
                    e["rs_last_tok"] = usage
        elif t in ("custom_tool_call", "function_call"):
            inp = p.get("input") or p.get("arguments") or ""
            cid = p.get("call_id") or p.get("id")
            e["rs_calls"].append(
                (cid if isinstance(cid, str) else None,
                 str(p.get("name") or ""), str(inp)))
        elif t in ("custom_tool_call_output", "function_call_output"):
            cid = p.get("call_id")
            e["rs_outs"][cid if isinstance(cid, str) and cid else None].append(
                len(str(p.get("output", "")).encode("utf-8", errors="replace")))

    def _rs_finish_file(self, e):
        """read_stats.scan 의 per-file 후처리(페어링·per_file 집계)와 동일."""
        calls, outs, last_tok = (e["rs_calls"], e["rs_outs"],
                                 e["rs_last_tok"])
        tot, per_file, cov = self.rs_tot, self.rs_per_file, self.rs_coverage
        tot["sessions"] += 1
        tot["calls"] += len(calls)
        if last_tok:
            cov["sessions_with_token_snapshot"] += 1
            tot["input_tokens"] += last_tok["input_tokens"]
            tot["output_tokens"] += last_tok["output_tokens"]
        call_ids = Counter(cid for cid, _, _ in calls if cid)
        paired = {cid for cid, sizes in outs.items()
                  if call_ids[cid] == 1 and len(sizes) == 1}
        cov["calls_without_unique_output"] += len(calls) - len(paired)
        cov["unpaired_outputs"] += sum(
            len(sizes) for cid, sizes in outs.items() if cid not in paired)
        for cid, name, inp in calls:
            ob = outs[cid][0] if cid in paired else 0
            tot["out_bytes"] += ob
            found = (read_stats.files_in(inp)
                     if ".md" in inp.lower() else ())
            for f, count in Counter(found).items():
                s = per_file[f]
                s["reads"] += count
                s["out_bytes"] += ob
                s["max_out"] = max(s["max_out"], ob)

    def _rs_result(self):
        """read_stats.scan(...) 반환 dict 와 동일 형태로 조립."""
        if self.rs_dead:
            return None
        per_file = self.rs_per_file
        summary = {
            "agents_md_reads": sum(s["reads"] for f, s in per_file.items()
                                   if f.endswith("AGENTS.md")),
            "skill_md_reads": sum(
                s["reads"] for f, s in per_file.items()
                if f.endswith("/SKILL.md") or f in ("SKILL.md", "abs:SKILL.md")),
            "skill_md_reads_repo": sum(
                s["reads"] for f, s in per_file.items()
                if (f.endswith("/SKILL.md") or f == "SKILL.md")
                and not f.startswith("abs:")),
            "agents_md_out_bytes": sum(
                s["out_bytes"] for f, s in per_file.items()
                if f.endswith("AGENTS.md")),
            "skill_md_out_bytes": sum(
                s["out_bytes"] for f, s in per_file.items()
                if f.endswith("/SKILL.md") or f in ("SKILL.md", "abs:SKILL.md")),
        }
        for _, skipped in sorted(self.rs_skipped):
            self.rs_tot["skipped_files"].append(skipped)
        return {"mode": "calls", "date_source": "name",
                "window": {"since_utc": read_stats.window_time(self.rs_since),
                           "until_utc": read_stats.window_time(None),
                           "max_files": self.max_files,
                           "tail_bytes_per_file": None},
                "units": {"reads": "document path mention proxy",
                          "out_bytes": "paired tool-output UTF-8 byte proxy; shared across mentioned paths",
                          "totals.calls": "all observed tool calls, including calls with no matched paths",
                          "totals.out_bytes": "UTF-8 bytes of uniquely paired outputs across all observed tool calls",
                          "tokens": "sum of latest cumulative snapshots observed per session file"},
                "coverage": self.rs_coverage, "totals": self.rs_tot,
                "summary": summary,
                "files": dict(sorted(per_file.items(),
                                     key=lambda kv: -kv[1]["reads"]))}

    def _uaw_report(self):
        """수집한 per-file uaw 지표 -> observe_sessions 동등 obs -> skillFriction."""
        if not self.uaw_alive:
            return {"degraded": "observe-failed", "skills": [],
                    "namesSource": "observe-failed"}
        try:
            obs = dict(self.uaw_obs) if self.uaw_obs else {
                "sessionsDir": str(self.sessions_dir), "files": 0,
                "sessions": [], "errors": [], "namesSource": None,
                "skillNames": []}
            sessions = []
            errors = list(obs.get("errors") or [])
            for mtime, p in self.uaw_selected:
                e = self.by_key.get(_norm_key(p))
                m = e["uaw_m"] if e is not None else None
                if m is None:
                    continue
                if m.get("error"):
                    errors.append(p.name)
                    continue
                mm = dict(m)
                mm["name"] = p.name
                mm["mtime"] = mtime
                sessions.append(mm)
            obs["sessions"] = sessions
            obs["errors"] = errors
            return _uaw_skill_report(uaw.aggregate(obs), self.top)
        except Exception as exc:
            friction._nmb_warn("uaw_skill_friction", exc)
            return {"degraded": "observe-failed", "skills": [],
                    "namesSource": "observe-failed"}

    def _assemble(self):
        # friction sessions — 원본 scan_friction 과 동일하게 files 순서로 할당
        for e in self.audit_entries:
            self.out["sessions"][e["audit"].name] = e["session"]
        try:
            stats = self._rs_result()
        except Exception as exc:
            self._kill_rs(exc)
            stats = None
        return {"out": self.out, "stats": stats,
                "uaw": self._uaw_report(),
                "wait": _tool_wait_result(self.tw), "reuse": self.reuse.result(),
                "script_refs": self.script_refs}


def collect_single_pass(sessions_dir, days, max_files, files=None, top=10,
                        tail_kib=DEFAULT_TAIL_KIB, project_cwd=None):
    """rollout JSONL 을 파일당 1회 읽어 네 집계를 동시에 산출한 ctx 반환.

    ctx keys: out(friction accumulator+sessions), stats(read_stats.scan 동등
    dict 또는 None), uaw(skillFriction dict), wait(tool_wait_report 동등 dict),
    bench(스캔 프로파일 메타데이터).
    """
    sessions_dir = Path(sessions_dir)
    if files is None:
        files, _ = select_files(sessions_dir, days, max_files, project_cwd=project_cwd)
    elif project_cwd:
        # Explicit input lists have not necessarily been scoped by select_files.
        scope = _normalize_project_cwd(project_cwd)
        selected = []
        for path in map(Path, files):
            if len(selected) >= max_files:
                break
            if path.is_file() and _matches_project_cwd(path, scope):
                selected.append(path)
        files = selected
    return _SinglePassCollector(sessions_dir, days, max_files,
                                files, top, tail_kib,
                                project_cwd=project_cwd).run()


def collect_multi_pass(sessions_dir, days, max_files, files=None, top=10):
    """레거시 4-패스 수집 — 단일 패스와의 수치 동등성 검증·벤치 대조용."""
    sessions_dir = Path(sessions_dir)
    if files is None:
        files, _ = select_files(sessions_dir, days, max_files)
    t0 = time.perf_counter()
    out = scan_friction(files)
    t1 = time.perf_counter()
    stats = read_doc_stats(sessions_dir, days, max_files)
    t2 = time.perf_counter()
    uaw_report = uaw_skill_friction(sessions_dir, days, max_files, top)
    t3 = time.perf_counter()
    wait = tool_wait_report(files, tail_kib=0)
    t4 = time.perf_counter()
    try:
        _, _, _, rs_n = _read_stats_selected(sessions_dir, days, max_files)
        _, uaw_sel = _uaw_selected(sessions_dir, days, max_files)
        opened = 2 * len(files) + rs_n + len(uaw_sel)
    except Exception:
        opened = None
    bench = {"engine": "multi-pass", "passes": 4, "filesOpened": opened,
             "elapsedMs": {"frictionMs": _ms(t1 - t0),
                           "readStatsMs": _ms(t2 - t1),
                           "uawMs": _ms(t3 - t2),
                           "toolWaitMs": _ms(t4 - t3),
                           "totalMs": _ms(t4 - t0)}}
    return {"out": out, "stats": stats, "uaw": uaw_report, "wait": wait,
            "bench": bench}


def build_report(sessions_dir, days, max_files, top, repo_root=None,
                 tail_kib=DEFAULT_TAIL_KIB, project_cwd=None):
    started = time.perf_counter()
    sessions_dir = Path(sessions_dir)
    source_id = hashlib.sha256(os.fsencode(sessions_dir.resolve())).hexdigest()[:16]
    proj_norm = _normalize_project_cwd(project_cwd) if project_cwd else None
    report = {"schemaVersion": SCHEMA,
              "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
              "sessionsDir": f"sha256:{source_id}",
              "window": {"days": days, "maxFiles": max_files},
              "scopeIsolation": {
                  "enabled": bool(proj_norm),
                  "mode": "header_session_meta_cwd" if proj_norm else "disabled",
                  "projectHash": (
                      f"sha256:{hashlib.sha256(proj_norm.encode('utf-8')).hexdigest()[:16]}"
                      if proj_norm else None
                  ),
              },
              "errors": []}
    files, matched = select_files(sessions_dir, days, max_files, project_cwd=proj_norm)
    report["window"]["filesMatched"] = matched
    report["window"]["filesSelected"] = len(files)
    if not sessions_dir.is_dir():
        report["errors"].append("sessions-dir-missing")
    ctx = _SinglePassCollector(sessions_dir, days, max_files, files, top, tail_kib,
                               project_cwd=proj_norm).run()
    report["coverage"] = {**ctx["coverage"], "eligible_audit_files": matched}
    out = ctx["out"]
    if ctx.get("script_refs"):
        out["script_calls"]["_script_refs"] = ctx["script_refs"]
    missing = friction.missing_script_report(out, Path(repo_root or REPO_ROOT))
    amp = friction.sol_amplification(out)
    sc = out["script_calls"]
    total_tokens = sum(s.get("tokens", 0)
                       for s in out["sessions"].values())
    report["totals"] = {"commands": sc["commands"], "failed": sc["failed"],
                        "repeatRuns": sc["repeat_runs"],
                        "repeatExtraCalls": sc["repeat_extra_calls"],
                        "interactiveWaits": sc["interactive_waits"],
                        "encodingErrors": sc["encoding_errors"],
                        "compactions": out["compactions"],
                        "waitCalls": out["wait_calls"],
                        "sessionTokens": total_tokens,
                        "sessionsWithTokens": sum(
                            1 for s in out["sessions"].values()
                            if s.get("token_snapshot_observed"))}
    report["topRepeatedScripts"] = top_repeated_scripts(out, top)
    report["failureClusters"] = failure_clusters(out, top)
    report["tokenWaste"] = token_waste(out, amp, ctx["stats"])
    report["experienceReuseSignals"] = ctx["reuse"]
    report["uawFailurePattern"] = uaw_failure_pattern(
        out, sessions_dir, days, max_files, top,
        skill_friction=ctx["uaw"])
    report["offloadCandidates"], report["offloadRoi"] = offload_sections(
        out, amp, top)
    spring_cycle = out.get("spring_cycle") or friction.spring_cycle_rows()
    report["springDevCycle"] = spring_cycle
    report["springDevCycleKpis"] = friction.spring_dev_cycle_kpis(
        spring_cycle, out.get("spring_cycle_kpi_state", {}))
    report["springDevCycleObservations"] = out.get("spring_cycle_observations", {})
    report["desktopProjection"] = out["desktopProjection"]
    report["pathScopes"] = sc.get("pathScopes", {})
    report["missingScripts"] = missing
    report.update(ctx["wait"])
    report["solAmplification"] = {k: amp.get(k) for k in (
        "sessionsMeasured", "delegation_ratio", "truncated_tokens_pct",
        "doc_reread_bytes", "startup_lag_sec", "task_success_rate", "detail")}
    report["errors"].extend(out["errors"][:10])
    report["scanProfile"] = ctx["bench"]
    report["elapsedMs"] = round((time.perf_counter() - started) * 1000, 1)
    return report


def render_md(report):
    lines = ["# Codex Efficiency Audit", "",
             "- generatedAtUtc: %s" % report["generatedAtUtc"],
             "- sessionsDir: %s" % report["sessionsDir"],
             "- window: %s" % json.dumps(report["window"]),
             "", "## totals", "```json",
             json.dumps(report["totals"], ensure_ascii=False, indent=1),
             "```", "", "## topRepeatedScripts",
             "| script | calls | failed | repeatExtra | wall_s |",
             "|---|---|---|---|---|"]
    for r in report["topRepeatedScripts"]:
        lines.append("| %s | %d | %d | %d | %.1f |" % (
            r["script"], r["calls"], r["failed"], r["repeatExtraCalls"],
            r["wallSeconds"]))
    lines += ["", "## failureClusters",
              "| cluster | kind | calls | failed | classes |",
              "|---|---|---|---|---|"]
    for c in report["failureClusters"]:
        lines.append("| %s | %s | %d | %d | %s |" % (
            c["cluster"], c["kind"], c["calls"], c["failed"],
            json.dumps(c["failureClasses"], ensure_ascii=False)))
    for key in ("tokenWaste", "uawFailurePattern", "offloadRoi",
                "waitBreakdown", "mcpToolFamilies", "mcpToolNames"):
        lines += ["", "## " + key, "```json",
                  json.dumps(report[key], ensure_ascii=False, indent=1),
                  "```"]
    if "experienceReuseSignals" in report:
        lines += ["", "## experienceReuseSignals",
                  "", "Recall opportunities from sampled command completions. Token estimates use four output bytes per token.",
                  "", "```json", json.dumps(report["experienceReuseSignals"], indent=1), "```"]
    lines += ["", "## offloadCandidates",
              "| target | reasons | calls | failed | repeatExtra | estSaved |",
              "|---|---|---|---|---|---|"]
    for c in report["offloadCandidates"]:
        lines.append("| %s | %s | %d | %d | %d | %d |" % (
            c["target"], ",".join(c["reasons"]), c["calls"], c["failed"],
            c["repeatExtraCalls"], c["estTokensSaved"]))
    if report.get("errors"):
        lines += ["", "## errors", "```json",
                  json.dumps(report["errors"], ensure_ascii=False), "```"]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sessions-dir", default=str(DEFAULT_SESSIONS))
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--max-files", type=int, default=24)
    ap.add_argument("--tail-kib", type=int, default=DEFAULT_TAIL_KIB,
                    help="per-file scan window in KiB (0 scans the whole file)")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--repo-root", default=str(REPO_ROOT))
    ap.add_argument("--project-cwd", default=None,
                    help="Keep only sessions whose header session_meta.cwd matches this directory across all collectors.")
    ap.add_argument("--isolate-repo-root", action="store_true",
                    help="Isolate all collectors to --repo-root via header session_meta.cwd filtering.")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--md", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--pretty", action="store_true")
    args = ap.parse_args(argv)
    if not 1 <= args.days <= 3650:
        ap.error("--days must be 1-3650")
    if not 1 <= args.max_files <= 100:
        ap.error("--max-files must be 1-100")
    if not 1 <= args.top <= 50:
        ap.error("--top must be 1-50")
    if args.tail_kib < 0:
        ap.error("--tail-kib must be non-negative")
    effective_cwd = args.project_cwd or (args.repo_root if args.isolate_repo_root else None)
    report = build_report(args.sessions_dir, args.days, args.max_files,
                          args.top, args.repo_root, args.tail_kib,
                          project_cwd=effective_cwd)
    if args.md:
        text = render_md(report)
    else:
        text = json.dumps(report, ensure_ascii=False,
                          indent=2 if args.pretty else None, default=str)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text if text.endswith("\n") else text + "\n",
                            encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
