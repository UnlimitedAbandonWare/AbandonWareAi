# -*- coding: utf-8 -*-
"""proctree impl-3 core.

전략: fixture 프로세스/고아 레코드를 정규화해 findings 를 만들고,
부모->자식 간선에 Kahn 위상정렬을 적용해 제거되지 않은 노드를
부모-자식 루프(PID 재사용 포함)로 표시한다. 프로세스명별 잔존
횟수는 leftover/orphan 레코드의 name 빈도로 계산한다.
"""
from __future__ import annotations

import json
from collections import deque
from pathlib import Path

TOOL = "proctree"
IMPL = "impl-3"
STRATEGY = "kahn-topo+residual"

# raw_errors 텍스트 -> error_class 키워드 힌트(보조 신호용)
_RAW_HINTS = (
    ("denied", "permission"), ("access", "permission"), ("winerror 5", "permission"),
    ("zombie", "zombie"), ("orphan", "zombie"), ("not running", "zombie"),
    ("dead", "zombie"), ("still bound", "zombie"),
    ("timeout", "timeout"), ("deadline", "timeout"), ("exceeded", "timeout"),
    ("exception", "crash"), ("unhandled", "crash"), ("null pid", "crash"),
    ("malformed", "schema"), ("schema", "schema"), ("invalid", "schema"),
    ("not tsv", "schema"),
)


def issue(error_class, message, pid=None, port=None, uid=None):
    return {"error_class": error_class, "message": message,
            "pid": pid, "port": port, "uid": uid}


def new_result(case):
    return {
        "tool": TOOL,
        "impl": IMPL,
        "case": case,
        "ok": True,
        "error_class": None,
        "message": "",
        "pid": None,
        "port": None,
        "uid": None,
        "findings": [],
        "errors": [],
        "meta": {"elapsed_ms": 0, "strategy": STRATEGY},
    }


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _row(pid, ppid, name, priority, thread_count, uid, residual=0, in_cycle=False):
    return {"pid": pid, "ppid": ppid, "name": name, "priority": priority,
            "thread_count": thread_count, "uid": uid,
            "residual_count": residual, "in_cycle": in_cycle}


def _classify_proc(rec, errors):
    """레코드 하나를 findings 행으로 정규화. 규칙:
    - dict 가 아니거나 필드 타입이 틀리면 schema
    - pid/name 이 없거나 null 이면 crash (naive 인덱싱 시 raise)
    반환: (row|None, alive|None)"""
    if not isinstance(rec, dict):
        errors.append(issue("schema", f"process record not an object: {type(rec).__name__}"))
        return None, None
    if "pid" not in rec or rec.get("pid") is None:
        errors.append(issue("crash", "process record missing/null pid (naive indexing would raise)"))
        return None, None
    pid = rec.get("pid")
    if not _is_int(pid):
        errors.append(issue("schema", f"pid not an int: {pid!r}", pid=None))
        return None, None
    if "name" not in rec or rec.get("name") is None:
        errors.append(issue("crash", "process record missing/null name", pid=pid))
        return None, None
    name = rec.get("name")
    if not isinstance(name, str):
        errors.append(issue("schema", f"name not a string: {name!r}", pid=pid))
        return None, None
    ppid = rec.get("ppid")
    if ppid is not None and not _is_int(ppid):
        errors.append(issue("schema", f"ppid not an int: {ppid!r}", pid=pid))
        return None, None
    prio = rec.get("priority")
    if prio is not None and not _is_int(prio):
        errors.append(issue("schema", f"priority not an int: {prio!r}", pid=pid))
        return None, None
    tc = rec.get("thread_count")
    if tc is not None and not _is_int(tc):
        errors.append(issue("schema", f"thread_count not an int: {tc!r}", pid=pid))
        return None, None
    uid = rec.get("uid")
    if uid is not None and not isinstance(uid, str):
        errors.append(issue("schema", f"uid not a string: {uid!r}", pid=pid))
        return None, None
    alive = rec.get("alive")
    alive = True if alive is None else bool(alive)
    return _row(pid, ppid if ppid is not None else 0, name,
              prio if prio is not None else 0, tc if tc is not None else 0,
              uid), alive


def _classify_conn(rec, live_pids, errors, seen):
    """연결 레코드 검사: 타입 이상은 schema, 죽은 pid 의 점유는 zombie."""
    if not isinstance(rec, dict):
        errors.append(issue("schema", f"connection record not an object: {type(rec).__name__}"))
        return
    pid = rec.get("pid")
    port = rec.get("local_port")
    bad = False
    if pid is not None and not _is_int(pid):
        bad = True
    if port is not None and not _is_int(port):
        bad = True
    if bad:
        key = ("schema", pid if _is_int(pid) else None, port if _is_int(port) else None)
        if key not in seen:
            seen.add(key)
            errors.append(issue("schema", "connection field has wrong type "
                                f"(pid={pid!r}, local_port={port!r})",
                                pid=pid if _is_int(pid) else None,
                                port=port if _is_int(port) else None))
        return
    if _is_int(pid) and live_pids is not None and pid not in live_pids:
        key = ("zombie", pid, port)
        if key not in seen:
            seen.add(key)
            errors.append(issue("zombie",
                                f"pid {pid} holds local_port {port} but is not alive",
                                pid=pid, port=port))


def _kahn_cycles(edges, nodes):
    """부모->자식 간선 집합에 Kahn 위상정렬. 제거되지 않은 노드 = 사이클."""
    indeg = {n: 0 for n in nodes}
    adj = {n: set() for n in nodes}
    for parent, child in edges:
        if parent in nodes and child in nodes and child not in adj[parent]:
            adj[parent].add(child)
            indeg[child] += 1
    q = deque(sorted(n for n in nodes if indeg[n] == 0))
    removed = set()
    while q:
        n = q.popleft()
        removed.add(n)
        for m in adj[n]:
            indeg[m] -= 1
            if indeg[m] == 0:
                q.append(m)
    return set(nodes) - removed


def _raw_hint_errors(fixture, errors, seen):
    for rec in fixture.get("raw_errors") or []:
        if not isinstance(rec, dict):
            errors.append(issue("schema", "raw_errors entry not an object"))
            continue
        text = str(rec.get("text") or "").lower()
        pid = rec.get("pid") if _is_int(rec.get("pid")) else None
        port = rec.get("port") if _is_int(rec.get("port")) else None
        for needle, klass in _RAW_HINTS:
            if needle in text:
                key = (klass, pid, port)
                if key not in seen:
                    seen.add(key)
                    errors.append(issue(klass, str(rec.get("text")), pid=pid, port=port))
                break


def _analyze(fixture, timeout_ms):
    doc = new_result(str(fixture.get("case") or ""))
    errors = doc["errors"]
    seen = set()

    # timeout: hang_ms 가 timeout-ms 보다 크면 기다리지 않고 timeout 만 낸다
    hang = fixture.get("hang_ms") or 0
    if _is_int(hang) and hang > timeout_ms:
        errors.append(issue("timeout",
                            f"hang_ms {hang} exceeds timeout-ms {timeout_ms}; not waiting"))

    rows = []          # (row, alive)
    denied = set(fixture.get("access_denied_pids") or [])
    for rec in fixture.get("processes") or []:
        row, alive = _classify_proc(rec, errors)
        if row is not None:
            rows.append((row, alive))

    orphan_rows = []
    for rec in fixture.get("orphans") or []:
        row, alive = _classify_proc(rec, errors)
        if row is not None:
            orphan_rows.append(row)
            rows.append((row, False))  # orphan 은 항상 leftover 취급

    live_pids = {r["pid"] for r, a in rows if a}
    dead_pids = {r["pid"] for r, a in rows if not a}
    all_pids = {r["pid"] for r, _ in rows}

    # 프로세스명별 잔존 횟수 = leftover/orphan 레코드의 name 빈도
    residual_by_name = {}
    for r, a in rows:
        if not a:
            residual_by_name[r["name"]] = residual_by_name.get(r["name"], 0) + 1

    # 부모->자식 간선(양쪽 다 관측된 pid 일 때만) + PID 재사용 힌트 간선
    edges = set()
    for r, _ in rows:
        if r["ppid"] in all_pids:
            edges.add((r["ppid"], r["pid"]))
    for rec in fixture.get("pid_reuse") or fixture.get("reuse") or []:
        if isinstance(rec, dict):
            p, pp = rec.get("pid"), rec.get("ppid", rec.get("previous_ppid"))
            if _is_int(p) and _is_int(pp) and p in all_pids:
                edges.add((pp, p))

    cycle_pids = _kahn_cycles(edges, all_pids)

    for r, _ in rows:
        r["residual_count"] = residual_by_name.get(r["name"], 0)
        r["in_cycle"] = r["pid"] in cycle_pids
    doc["findings"] = sorted((r for r, _ in rows), key=lambda x: (x["pid"], x["name"]))

    # 고아 pid -> zombie (포트 점유 여부와 무관하게 잔존 자체를 보고)
    for r in orphan_rows:
        key = ("zombie", r["pid"], None)
        if key not in seen:
            seen.add(key)
            errors.append(issue("zombie",
                                f"orphan/leftover process {r['pid']} ({r['name']}) not alive",
                                pid=r["pid"], uid=r["uid"]))

    for rec in fixture.get("connections") or []:
        _classify_conn(rec, live_pids, errors, seen)

    for pid in sorted(denied):
        errors.append(issue("permission", f"access denied opening pid {pid}", pid=pid))

    _raw_hint_errors(fixture, errors, seen)

    if errors:
        doc["error_class"] = errors[0]["error_class"]
        doc["message"] = errors[0]["message"]
        doc["pid"] = errors[0]["pid"]
        doc["port"] = errors[0]["port"]
        doc["uid"] = errors[0]["uid"]
    return doc


def run_fixture_mode(args):
    path = Path(args.fixture) if args.fixture else None
    if path is None or not path.is_file():
        doc = new_result(args.case or "")
        doc["errors"].append(issue("schema", f"fixture not found: {args.fixture}"))
        doc["error_class"] = "schema"
        doc["message"] = doc["errors"][0]["message"]
        return doc
    try:
        fixture = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        doc = new_result(args.case or "")
        doc["errors"].append(issue("schema", f"fixture not valid JSON: {exc}"))
        doc["error_class"] = "schema"
        doc["message"] = doc["errors"][0]["message"]
        return doc
    if not isinstance(fixture, dict):
        doc = new_result(args.case or "")
        doc["errors"].append(issue("schema", "fixture root is not an object"))
        doc["error_class"] = "schema"
        doc["message"] = doc["errors"][0]["message"]
        return doc
    doc = _analyze(fixture, args.timeout_ms)
    if args.case:
        doc["case"] = args.case
    return doc


def run_live_mode(args):
    """선택적 라이브 읽기(psutil, 읽기 전용). Acceptance 대상 아님."""
    doc = new_result(args.case or "")
    try:
        import psutil
    except Exception:
        doc["errors"].append(issue("crash", "psutil unavailable in live mode"))
        doc["error_class"] = "crash"
        doc["message"] = doc["errors"][0]["message"]
        return doc
    fixture = {"case": args.case or "", "processes": [], "connections": [],
               "orphans": [], "access_denied_pids": [], "raw_errors": [],
               "hang_ms": 0}
    for p in psutil.process_iter(["pid", "ppid", "name"]):
        try:
            info = p.info
            fixture["processes"].append({
                "pid": info.get("pid"), "ppid": info.get("ppid") or 0,
                "name": info.get("name") or "",
                "priority": 0,
                "thread_count": p.num_threads() if p.is_running() else 0,
                "uid": None, "alive": p.is_running(),
            })
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            fixture["orphans"].append({"pid": p.pid, "ppid": 0,
                                       "name": "zombie", "alive": False})
        except psutil.AccessDenied:
            fixture["access_denied_pids"].append(p.pid)
        except Exception:
            continue
    doc = _analyze(fixture, args.timeout_ms)
    if args.case:
        doc["case"] = args.case
    return doc
