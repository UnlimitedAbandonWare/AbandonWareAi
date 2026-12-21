#!/usr/bin/env python3
"""uaw_dynamic_skill_bridge.py — UAW 다이나믹 스킬 브릿지.

코덱스 세션 로그(~/.codex/sessions rollout *.jsonl)를 관측해 스킬별 사용 빈도,
토큰 소모, 마찰 지표를 집계하고 UAW.txt 수식으로 동적 스킬 랭킹을 산출한다.

  1) 관측: 최근 rollout 파일 바이트 스캔(저비용, JSON 부분 파싱).
  2) EWMA (UAW §89, §2064, alpha=0.20) + 볼츠만 소프트맥스 어닐링 (UAW §3388).
  3) 안티프래자일 서킷 브레이커: 연속 마찰 세션 감지 시 Dawn Bypass 강등.
  4) JB/CB 실패 패턴 패널티 (codex-mode): 점프백(재시도 루프)·서킷브레이크
     (하드 중단성) signature를 고유한 호출과 결과 쌍에 귀인해 EWMA 후 감점.
  5) MoE Strategy Selector (codex-mode): health/usage/friction/offload
     게이팅으로 스킬별 전략 선정 + Devin 위임·루프축약 오프로드 가중.
  6) 무결성 캐시: data/agent-handoff/uaw_skill_cache.json, TTL 300s.

fail-soft 계약: 예외/결측이면 중립 균등 가중치로 강등 —
호출자(dot_tool_pick.py, grokbot_skill_catalog.py)는 절대 죽지 않는다.

Usage:
  python -B scripts/uaw_dynamic_skill_bridge.py                 # JSON 리포트
  python -B scripts/uaw_dynamic_skill_bridge.py --rank a,b,c    # 지정 스킬 랭킹
  python -B scripts/uaw_dynamic_skill_bridge.py --refresh       # 캐시 재집계
  python -B scripts/uaw_dynamic_skill_bridge.py --codex-mode --top 5
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

SCHEMA = "awx.uaw-skill-bridge.v3"
ATTRIBUTION_RULES_VERSION = 2
SCRIPTS = Path(__file__).resolve().parent
DEFAULT_ROOT = SCRIPTS.parent

# --- UAW 튜너블 (공장 기본값) -------------------------------------------------
ALPHA = 0.20              # EWMA 계수 (UAW §89, §2064)
TAU0 = 1.0                # 초기 탐색 온도
TAU_MIN = 0.05            # 어닐링 하한 (수렴 후에도 소량 탐색 유지)
ANNEAL = 0.95             # 관측 1회당 tau 감쇠율
CIRCUIT_CONSECUTIVE = 2   # 연속 N개 세션 마찰/거절 시 서킷 OPEN
CACHE_TTL_S = 300         # 무결성 캐시 유효 시간(초)
MAX_SESSIONS = 60         # 관측 상한 (속도 보호)
OBSERVE_DAYS = 7          # 관측 창(일)
MAX_ROLLOUT_TAIL_BYTES = 2 * 1024 * 1024  # 초대형 rollout 파일 꼬리 스캔 상한
RETIRED_SKILLS = frozenset({"jev-tool-router"})

# --- codex-mode 튜너블 --------------------------------------------------------
JB_PENALTY = 1.2          # 점프백(재시도 루프) 실패 패널티 계수
CB_PENALTY = 1.6          # 서킷브레이크(하드 중단) 실패 패널티 계수
OFFLOAD_GAIN = 0.9        # 오프로드 가중 계수 (Devin 위임/루프 축약)
MOE_GATE_TAU = 0.5        # MoE 전문가 게이팅 온도
MOE_OFFLOAD_BIAS = 0.8    # codex-mode offload 전문가 게이트 바이어스
MOE_EXPERTS = ("health", "usage", "friction", "offload")
OFFLOAD_HINTS = ("devin", "dispatch", "offload", "delegate", "subagent",
                 "fanout", "orchestrat", "pipeline", "batch", "oneshot")

# 마찰 signature — codex_skill_performance_monitor.py 와 동일 계열 + lease/거절
FRICTION_PATTERNS = {
    "applypatch_expected_lines": rb"Failed to find expected lines",
    "applypatch_invalid_hunk": rb"invalid hunk",
    "source_lease_drift": rb"source-lease-drift",
    "goal_conflict": rb"cannot create a new goal because this thread "
                     rb"has an unfinished goal",
}
# JB(점프백): 재시도/우회 루프 signature; CB(서킷브레이크): 하드 중단성 signature
JB_PATTERNS = (
    rb"retry", rb"reattempt", rb"try again", rb"fallback to",
    rb"invalid hunk", rb"Failed to find expected lines")
CB_PATTERNS = (
    rb"circuit open", rb"CIRCUIT_OPEN", rb"timed out", rb"timeout",
    rb"rate limit", rb"quota exceeded", rb"token limit")
REFUSED_WORD_RE = re.compile(
    rb"refus(?:ed|al)[- ]?as[- ][a-z0-9-]+|refused[- ][a-z0-9-]{2,60}")
LEASE_CONFLICT_RE = re.compile(rb"\blease[- ]conflict\b")
PROCESS_EXIT_RE = re.compile(rb"(?m)^Process exited with code (-?\d+)\s*$")
FAILURE_PREFIX_RE = re.compile(
    rb"^(?:invalid hunk\b|Failed to find expected lines\b|source-lease-drift\b|"
    rb"lease[- ]conflict\b|apply_patch verification failed:|Error:)", re.I)
CALL_TYPES = {"function_call": "function_call_output",
              "custom_tool_call": "custom_tool_call_output"}
FILENAME_DATE = re.compile(r"rollout-(\d{4})-(\d{2})-(\d{2})T")
_SKILL_TOKEN_RE = re.compile(rb"[A-Za-z0-9_-]+")
# 스킬명 출처는 SKILL.md 디스커버리(_discover_skill_names). 경로·디렉터리
# 토큰 오인을 막기 위해 bare-prefix 정규식 폴백은 두지 않는다(D03).
# UAW_SKILL_ROOTS(os.pathsep 구분)로 오프라인 테스트 시 스캔 루트를 강제한다.
SKILL_ROOTS_ENV = "UAW_SKILL_ROOTS"
_PATTERN_GROUPS = (("jb", JB_PATTERNS), ("cb", CB_PATTERNS))


def _sessions_dir() -> Path:
    """관측 대상 세션 디렉터리. UAW_SESSIONS_DIR 로 테스트 격리 가능."""
    env = os.environ.get("UAW_SESSIONS_DIR")
    return Path(env) if env else Path.home() / ".codex" / "sessions"


def _cache_path(root: Path | None = None) -> Path:
    env = os.environ.get("UAW_SKILL_CACHE")
    if env:
        return Path(env)
    base = root or DEFAULT_ROOT
    return base / "data" / "agent-handoff" / "uaw_skill_cache.json"


def _file_in_window(path: Path, days: int, today=None) -> bool:
    m = FILENAME_DATE.search(path.name)
    if not m:
        return False
    try:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return False
    today = today or date.today()
    return today - timedelta(days=days - 1) <= d <= today + timedelta(days=1)


def _skill_scan_dirs(root=None) -> list:
    """SKILL.md 탐색 루트 목록. UAW_SKILL_ROOTS 설정 시 env 경로만 사용.

    각 루트는 스킬 디렉터리들의 컨테이너다(스킬 = SKILL.md 를 품은 하위
    디렉터리). 기본값: repo .agents/skills, .agents/plugins/*/skills,
    .grok/skills, ~/.codex/skills, ~/.agents/skills.
    """
    env = os.environ.get(SKILL_ROOTS_ENV)
    if env:
        return [Path(p) for p in env.split(os.pathsep) if p.strip()]
    base = Path(root).resolve() if root else DEFAULT_ROOT
    home = Path.home()
    dirs = [base / ".agents" / "skills",
            base / ".grok" / "skills",
            home / ".codex" / "skills",
            home / ".agents" / "skills"]
    plugins = base / ".agents" / "plugins"
    try:
        dirs.extend(sorted(p for p in plugins.glob("*/skills")
                           if p.is_dir()))
    except OSError:
        pass
    return dirs


def _discover_skill_names(root=None) -> dict:
    """설치 스킬명을 SKILL.md 위치에서 발견한다 (fail-soft).

    반환 {"names": [...], "namesSource": str, "roots": [str, ...]}.
    namesSource: "env:UAW_SKILL_ROOTS" | "discovered" | "none".
    """
    env_override = bool(os.environ.get(SKILL_ROOTS_ENV))
    names, used = set(), []
    skill_doc = os.path.normcase("SKILL.md")
    for d in _skill_scan_dirs(root):
        populated = False
        # Reuse DirEntry metadata within this scan, without caching the skill tree.
        pending = [os.fspath(d)]
        while pending:
            directory = pending.pop()
            try:
                with os.scandir(directory) as entries:
                    for entry in entries:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                pending.append(entry.path)
                            elif (directory != os.fspath(d)
                                  and os.path.normcase(entry.name) == skill_doc
                                  and entry.is_file()):
                                populated = True
                                nm = os.path.basename(directory)
                                if not nm.startswith(".") and (env_override or nm not in RETIRED_SKILLS):
                                    names.add(nm)
                        except OSError:
                            continue  # A sibling may still contain a valid skill.
            except OSError:
                continue
        if populated:
            used.append(d.as_posix())
    if env_override:
        source = "env:%s" % SKILL_ROOTS_ENV
    else:
        source = "discovered" if names else "none"
    return {"names": sorted(names), "namesSource": source, "roots": used}


def _skill_name_re(names):
    """스킬명 alternation regex — 토큰 경계 lookaround, 긴 이름 우선 매칭.

    경계 [A-Za-z0-9_-] 바깥에서만 매칭해 "pdf" 가 "pdfx"/"mypdf"/경로 세그먼트
    일부로 오인되지 않게 한다. 이름이 없으면 None (mention 스캔 생략).
    """
    alts = sorted({n for n in (names or [])
                   if isinstance(n, str) and n},
                  key=lambda n: (-len(n), n))
    if not alts:
        return None
    body = b"|".join(re.escape(n.encode("utf-8")) for n in alts)
    return re.compile(rb"(?<![A-Za-z0-9_-])(?:" + body + rb")(?![A-Za-z0-9_-])")


def boltzmann(xs, tau: float) -> list[float]:
    """수치 안정 볼츠만 소프트맥스. P_i = exp((x_i-max)/tau)/sum. 합계=1.0."""
    xs = list(xs)
    if not xs:
        return []
    tau = max(float(tau), 1e-6)
    mx = max(xs)
    exps = [math.exp((x - mx) / tau) for x in xs]
    total = sum(exps)
    if total <= 0 or not math.isfinite(total):
        return [1.0 / len(xs)] * len(xs)
    return [e / total for e in exps]


def ewma_series(metrics, alpha: float = ALPHA, init: float = 0.0) -> float:
    """시간순 metric 리스트에 EWMA 적용해 최종값 반환 (init = 중립 사전값)."""
    e = init
    for m in metrics:
        e = alpha * m + (1.0 - alpha) * e
    return e


def temperature(total_observations: int) -> float:
    """관측 누적에 따른 어닐링: 증거가 쌓일수록 탐색↓(수렴), 최소 tau 유지."""
    n = max(0, int(total_observations))
    return max(TAU_MIN, TAU0 * (ANNEAL ** min(n, 400)))


def _count_signatures(data, counts, raw=None):
    for key, pattern in FRICTION_PATTERNS.items():
        if pattern in data:
            count = data.count(pattern)
            counts["friction"] += count
            if raw is not None:
                raw[key] += count
    if b"lease" in data:
        count = len(LEASE_CONFLICT_RE.findall(data))
        counts["friction"] += count
        if raw is not None and count:
            raw["lease_conflict"] += count
    for key, patterns in _PATTERN_GROUPS:
        for pattern in patterns:
            if pattern in data:
                counts[key] += data.count(pattern)
    if b"refus" in data:
        counts["refused"] += len(REFUSED_WORD_RE.findall(data))


def _skill_target(payload, names):
    name = payload.get("name")
    args = payload.get("arguments", payload.get("input"))
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.lstrip().startswith("{") else None
        except ValueError:
            args = None
    targets = {name} if isinstance(name, str) and name in names else set()
    if isinstance(args, dict):
        targets.update(value for key in ("skill", "skill_name")
                       if isinstance(value := args.get(key), str) and value)
    if len(targets) == 1:
        target = targets.pop()
        if target in names:
            return target
    return None


def _tool_outcome(payload):
    output = payload.get("output")
    status = payload.get("status")
    code = payload.get("exit_code")
    if isinstance(output, dict):
        status = output.get("status", status)
        code = output.get("exit_code", code)
        message = output.get("message", output.get("error", ""))
    else:
        message = output
    data = message.encode("utf-8", errors="replace") if isinstance(message, str) else b""
    if status in ("failed", "error") or payload.get("is_error") is True:
        failed = True
    elif type(code) is int:
        failed = code != 0
    elif status in ("completed", "success", "ok"):
        failed = False
    else:
        exit_match = PROCESS_EXIT_RE.search(data)
        if exit_match:
            failed = int(exit_match.group(1)) != 0
        elif FAILURE_PREFIX_RE.match(data.lstrip()):
            failed = True
        else:
            return None
    counts = Counter()
    if failed:
        _count_signatures(data, counts)
        counts["friction"] = max(1, counts["friction"] + counts["refused"])
    return counts


def _session_token_snapshot(payload):
    info = payload.get("info")
    usage = info.get("total_token_usage") if isinstance(info, dict) else None
    total = usage.get("total_tokens") if isinstance(usage, dict) else None
    return total if type(total) is int and total >= 0 else None


class _RolloutEvidence:
    def __init__(self, names, skill_re, skill_token_map=None):
        self.names = frozenset(names)
        self.skill_re = skill_re
        self.skill_token_map = skill_token_map
        self.metrics = {"mentions": Counter(), "friction": 0, "refused": 0,
                        "tokens": None, "jb": 0, "cb": 0, "truncated": False,
                        "linesScanned": 0, "rawSignatures": Counter()}
        self.calls = {}
        self.results = {}

    def feed(self, line, record):
        m = self.metrics
        m["linesScanned"] += 1
        self._mentions(line, m["mentions"])
        _count_signatures(line, m, m["rawSignatures"])
        if not isinstance(record, dict) or not isinstance(payload := record.get("payload"), dict):
            return
        kind = payload.get("type")
        if record.get("type") == "event_msg" and kind == "token_count":
            snapshot = _session_token_snapshot(payload)
            if snapshot is not None:
                m["tokens"] = snapshot
        elif record.get("type") == "response_item" and isinstance(kind, str):
            self._pair(kind, payload)

    def _mentions(self, line, mentions):
        if self.skill_token_map:
            for token in _SKILL_TOKEN_RE.findall(line):
                name = self.skill_token_map.get(token)
                if name is not None:
                    mentions[name] += 1
        if self.skill_re is not None:
            for match in self.skill_re.finditer(line):
                mentions[match.group(0).decode("utf-8", "replace")] += 1

    def _pair(self, kind, payload):
        call_id = payload.get("call_id")
        if not isinstance(call_id, str) or not call_id:
            return
        if kind in CALL_TYPES:
            target = _skill_target(payload, self.names)
            self.calls[call_id] = (None if call_id in self.calls or call_id in self.results
                                   else (target, CALL_TYPES[kind]))
        elif kind in CALL_TYPES.values():
            call = self.calls.get(call_id)
            # An unambiguous result can still lack a known outcome.
            self.results[call_id] = (None if call_id in self.results or not call
                                     or call[0] is None or call[1] != kind
                                     else (_tool_outcome(payload),))

    def finish(self):
        outcomes = {}
        for call_id, result in self.results.items():
            call = self.calls.get(call_id)
            if call is None or result is None:
                continue
            target = call[0]
            outcome = outcomes.setdefault(target, Counter())
            outcome["linkedResults"] += 1
            counts, = result
            if counts is None:
                continue
            outcome.update(counts)
            outcome["lastFailed"] = bool(counts["friction"])
            if outcome["lastFailed"]:
                outcome["linkedFailures"] += 1
            else:
                outcome["successes"] += 1
        for call_id, call in self.calls.items():
            if call is not None and call[0] is not None and call_id not in self.results:
                outcomes.setdefault(call[0], Counter())["unpairedCalls"] += 1
        self.metrics["linkedOutcomes"] = outcomes
        return self.metrics


def _seek_complete_line(stream, start, end):
    if start == 0:
        stream.seek(0)
    else:
        stream.seek(start - 1)
        if stream.read(1) != b"\n":
            stream.readline(end - start)


def _scan_rollout(path: Path, names, skill_re, skill_token_map=None) -> dict:
    evidence = _RolloutEvidence(names, skill_re, skill_token_map)
    try:
        with open(path, "rb") as stream:
            end = stream.seek(0, os.SEEK_END)
            start = max(0, end - MAX_ROLLOUT_TAIL_BYTES)
            evidence.metrics["truncated"] = bool(start)
            _seek_complete_line(stream, start, end)
            remaining = end - stream.tell()
            while remaining > 0 and (line := stream.readline(remaining)):
                remaining -= len(line)
                record = None
                if b"response_item" in line or b"token_count" in line:
                    try:
                        record = json.loads(line)
                    except ValueError:
                        pass
                evidence.feed(line, record)
    except OSError:
        evidence.metrics["error"] = True
    return evidence.finish()


def _candidate_names(skill_names):
    env_override = bool(os.environ.get(SKILL_ROOTS_ENV))
    return sorted({n for n in (skill_names or [])
                   if isinstance(n, str) and n and (env_override or n not in RETIRED_SKILLS)})


def _observation_context(sessions_dir=None, days=OBSERVE_DAYS, skill_names=None, today=None):
    sdir = Path(sessions_dir) if sessions_dir is not None else _sessions_dir()
    return {"sessionsDir": sdir.resolve().as_posix(), "days": days,
            "referenceDate": (today or date.today()).isoformat(),
            "candidates": None if skill_names is None else _candidate_names(skill_names),
            "attributionRulesVersion": ATTRIBUTION_RULES_VERSION}


def _select_rollouts(context, max_sessions, root=None):
    sdir = Path(context["sessionsDir"])
    names = context["candidates"]
    if names is None:
        discovered = _discover_skill_names(root)
        names, names_source = discovered["names"], discovered["namesSource"]
    else:
        names_source = "explicit"
    obs = {"sessionsDir": str(sdir), "files": 0, "sessions": [], "errors": [],
           "namesSource": names_source, "skillNames": names, "context": context}
    if not sdir.is_dir():
        obs["errors"].append("sessions-dir-missing")
        return obs, []
    today = date.fromisoformat(context["referenceDate"])
    staged = []
    try:
        for path in sdir.rglob("*.jsonl"):
            if not _file_in_window(path, context["days"], today) or not path.is_file():
                continue
            try:
                staged.append((path.stat().st_mtime, path))
            except OSError:
                obs["errors"].append(path.name)
    except OSError:
        obs["errors"].append("sessions-scan-failed")
        return obs, []
    staged.sort(key=lambda item: (item[0], item[1]))
    obs["files"] = len(staged)
    return obs, staged[-max_sessions:] if max_sessions > 0 else []


def _rollout_scan_plan(names):
    if names and all(re.fullmatch(r"[A-Za-z0-9_-]+", name) for name in names):
        return None, {name.encode("utf-8"): name for name in names}
    return _skill_name_re(names), None


def observe_sessions(sessions_dir=None, days: int = OBSERVE_DAYS,
                     max_sessions: int = MAX_SESSIONS, skill_names=None,
                     *, root=None, today=None) -> dict:
    """최근 세션을 오래된→최신 순으로 스캔해 스킬별 관측치를 집계한다.

    skill_names 미지정 시 _discover_skill_names() 의 실제 설치 스킬명만
    매칭한다 — 저장소 디렉터리/경로 토큰이 스킬로 오인되지 않는다(D03).
    이름이 하나도 없으면 mention 스캔을 생략하고 나머지 지표만 집계한다.
    """
    context = _observation_context(sessions_dir, days, skill_names, today)
    out, staged = _select_rollouts(context, max_sessions, root)
    names = out["skillNames"]
    skill_re, skill_token_map = _rollout_scan_plan(names)
    for mtime, path in staged:
        m = _scan_rollout(path, names, skill_re, skill_token_map)
        if m.get("error"):
            out["errors"].append(path.name)
            continue
        m["name"] = path.name
        m["mtime"] = mtime
        out["sessions"].append(m)
    return out


def aggregate(obs: dict, skill_names=None) -> dict:
    """Aggregate mentions separately from linked skill outcomes and session tokens."""
    sessions = obs.get("sessions") or []
    names = _candidate_names(skill_names)
    if names:
        names_source = "explicit"
    else:
        found = set()
        for s in sessions:
            found.update((s.get("mentions") or {}).keys())
            found.update((s.get("linkedOutcomes") or {}).keys())
        names = sorted(found)
        names_source = obs.get("namesSource") or (
            "mentions" if names else "none")
    stats = {n: {"uses": 0, "linkedResults": 0, "linkedFailures": 0,
                 "unpairedCalls": 0, "frictionEwma": 0.0, "healthEwma": 0.0,
                 "jbEwma": 0.0, "cbEwma": 0.0, "consecutiveFailures": 0,
                 "sessionsPresent": 0} for n in names}
    series = {k: {n: [] for n in names} for k in ("fric", "health", "jb", "cb")}
    for s in sessions:  # 오래된→최신
        mentions = s.get("mentions") or Counter()
        linked = s.get("linkedOutcomes") or {}
        for n in names:
            cnt = mentions.get(n, 0)
            stats[n]["uses"] += cnt
            stats[n]["sessionsPresent"] += bool(cnt or n in linked)
            if n not in linked:
                continue
            outcome = linked[n]
            for key in ("linkedResults", "linkedFailures", "unpairedCalls"):
                stats[n][key] += outcome.get(key, 0)
            if "lastFailed" not in outcome:
                continue
            fs = outcome.get("friction", 0)
            series["fric"][n].append(fs)
            series["health"][n].append(1.0 / (1.0 + fs))
            series["jb"][n].append(outcome.get("jb", 0))
            series["cb"][n].append(outcome.get("cb", 0))
            if outcome.get("successes"):
                stats[n]["consecutiveFailures"] = 0
            if outcome.get("lastFailed"):
                stats[n]["consecutiveFailures"] += 1
    for n in names:
        st = stats[n]
        st["frictionEwma"] = round(ewma_series(series["fric"][n]), 6)
        # 건전도 0.5 중립 사전값 — 미관측 스킬이 0으로 찌그러지지 않는다.
        st["healthEwma"] = round(ewma_series(series["health"][n], init=0.5), 6)
        st["jbEwma"] = round(ewma_series(series["jb"][n]), 6)
        st["cbEwma"] = round(ewma_series(series["cb"][n]), 6)
        st["circuitOpen"] = st["consecutiveFailures"] >= CIRCUIT_CONSECUTIVE
    snapshots = [s["tokens"] for s in sessions if s.get("tokens") is not None]
    raw_signatures = Counter()
    for session in sessions:
        raw_signatures.update(session.get("rawSignatures") or {})
    return {"skills": stats, "observedSessions": len(sessions),
            "totalUses": sum(s["uses"] for s in stats.values()),
            "files": obs.get("files", 0), "errors": obs.get("errors") or [],
            "namesSource": names_source, "context": obs.get("context"),
            "rawSignatures": dict(raw_signatures),
            "coverage": {"truncatedSessions": sum(bool(s.get("truncated")) for s in sessions),
                         "linesScanned": sum(s.get("linesScanned", 0) for s in sessions),
                         "sessionsWithTokenSnapshot": len(snapshots),
                         "sessionTokenTotal": sum(snapshots) if snapshots else None}}


def _load_cache(root=None) -> dict | None:
    try:
        text = _cache_path(root).read_text(encoding="utf-8")
        data = json.loads(text)
        if isinstance(data, dict) and data.get("schema") == SCHEMA:
            return data
    except (OSError, ValueError):
        pass
    return None


def _cache_fresh(cache: dict | None) -> bool:
    if not cache:
        return False
    epoch = cache.get("generatedEpoch")
    return isinstance(epoch, (int, float)) and 0 <= (time.time() - epoch) < CACHE_TTL_S


def _cache_matches(cache, context):
    return (isinstance(cache, dict) and cache.get("schema") == SCHEMA
            and _cache_fresh(cache) and cache.get("context") == context
            and isinstance(cache.get("skills"), dict))


def load_fresh_cache(root=None, *, sessions_dir=None, days=OBSERVE_DAYS,
                     skill_names=None, allow_full=False) -> dict | None:
    """Read one context-matched snapshot for callers that cannot scan sessions."""
    cache = _load_cache(root)
    context = _observation_context(sessions_dir, days, skill_names)
    if _cache_matches(cache, context):
        return cache
    if allow_full and _cache_matches(cache, {**context, "candidates": None}):
        return cache
    return None


def _write_cache(root, agg: dict) -> dict | None:
    context = agg.get("context")
    if not isinstance(context, dict):
        return None
    payload = {"schema": SCHEMA,
               "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
               "generatedEpoch": time.time(),
               "sessionsDir": context["sessionsDir"], "context": context,
               "observedSessions": agg.get("observedSessions", 0),
               "files": agg.get("files", 0), "totalUses": agg.get("totalUses", 0),
               "namesSource": agg.get("namesSource"),
               "rawSignatures": agg.get("rawSignatures") or {},
               "coverage": agg.get("coverage") or {},
               "skills": agg.get("skills") or {},
               "errors": agg.get("errors") or []}
    tmp = None
    try:
        cp = _cache_path(root)
        cp.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False,
                                         dir=cp.parent, prefix=f"{cp.name}.", suffix=".tmp") as stream:
            tmp = Path(stream.name)
            json.dump(payload, stream, ensure_ascii=False)
            stream.write("\n")
        os.replace(tmp, cp)
        return payload
    except OSError:
        return None
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _offload_score(name, stat: dict) -> float:
    """codex-mode 오프로드 점수(0..1): Devin 위임·루프축약 이름 힌트 + 토큰 효율."""
    low = (name or "").lower()
    hint = 1.0 if any(h in low for h in OFFLOAD_HINTS) else 0.0
    uses = int(stat.get("uses", 0) or 0)
    tokens = stat.get("tokens")
    tpu = float(tokens) / uses if uses and tokens is not None else None
    eff = (0.5 if tpu is None else
           1.0 - min(1.0, math.log1p(tpu) / math.log1p(1_000_000.0)))
    return round(0.6 * hint + 0.4 * eff, 6)


def _moe_gate(name, stat: dict, codex: bool) -> dict:
    """MoE Strategy Selector: 전문가 신뢰도 소프트맥스 게이팅 -> 가중치 dict.

    전문가: health(건전도) usage(사용 모멘텀) friction(마찰 위험)
    offload(오프로드 적합). codex-mode면 offload 전문가 로짓 바이어스.
    """
    logits = {
        "health": float(stat.get("healthEwma", 0.5)),
        "usage": min(1.0, math.log1p(stat.get("uses", 0)) / math.log1p(50.0)),
        "friction": min(1.0, float(stat.get("frictionEwma", 0.0)) / 4.0),
        "offload": _offload_score(name, stat),
    }
    if codex:
        logits["offload"] += MOE_OFFLOAD_BIAS
    ws = boltzmann([logits[k] for k in MOE_EXPERTS], MOE_GATE_TAU)
    gate = {k: round(w, 6) for k, w in zip(MOE_EXPERTS[:-1], ws)}
    gate[MOE_EXPERTS[-1]] = round(  # 잔여 배정 — 게이트 합계 정확히 1.0
        1.0 - sum(gate.values()), 6)
    return gate


def _score_x(stat: dict, name=None, codex: bool = False) -> float:
    """볼츠만 입력 x_i: 건전도+사용량(로그)−마찰−jb/cb 패널티+오프로드−서킷."""
    x = (1.0 * stat.get("healthEwma", 0.5)
         + 0.3 * math.log1p(stat.get("uses", 0))
         - 0.8 * stat.get("frictionEwma", 0.0))
    if codex:
        x += (OFFLOAD_GAIN * _offload_score(name, stat)
              - JB_PENALTY * stat.get("jbEwma", 0.0)
              - CB_PENALTY * stat.get("cbEwma", 0.0))
    if stat.get("circuitOpen"):
        x -= 4.0  # Dawn Bypass: 열린 서킷은 사실상 확률 0으로 강등
    return x


def _score_entry(name, stat: dict, x: float, p: float, codex: bool) -> dict:
    e = {"p": round(p, 6), "x": round(x, 6),
         "circuitOpen": bool(stat.get("circuitOpen")),
         "consecutiveFailures": int(stat.get("consecutiveFailures", 0)),
         "uses": int(stat.get("uses", 0)),
         "mentions": int(stat.get("uses", 0)),
         "linkedResults": int(stat.get("linkedResults", 0)),
         "linkedFailures": int(stat.get("linkedFailures", 0)),
         "unpairedCalls": int(stat.get("unpairedCalls", 0)),
         "frictionEwma": stat.get("frictionEwma", 0.0),
         "jb": stat.get("jbEwma", 0.0), "cb": stat.get("cbEwma", 0.0),
         "offload": _offload_score(name, stat)}
    if codex:
        gate = _moe_gate(name, stat, True)
        e["moe"] = gate
        e["strategy"] = max(gate, key=gate.get)
    return e


def _codex_meta(codex: bool) -> dict | None:
    if not codex:
        return None
    return {"mode": True, "moeExperts": list(MOE_EXPERTS),
            "weights": {"jb": JB_PENALTY, "cb": CB_PENALTY,
                        "offload": OFFLOAD_GAIN}}


def _gather_stats(names, root, refresh, sessions_dir,
                  days: int = OBSERVE_DAYS, precomputed: dict | None = None):
    """캐시 우선 스킬 통계 로드 (fail-soft: 예외 시 빈 dict)."""
    try:
        today = date.today()
        context = _observation_context(sessions_dir, days, names, today)
        if precomputed is not None and not refresh:
            full_context = {**context, "candidates": None}
            return (precomputed if (_cache_matches(precomputed, context)
                                    or _cache_matches(precomputed, full_context)) else {})
        cache = None if refresh else _load_cache(root)
        if _cache_matches(cache, context):
            return cache
        obs = observe_sessions(sessions_dir=sessions_dir, days=days, skill_names=names,
                               root=root, today=today)
        agg = aggregate(obs, skill_names=names)
        return _write_cache(root, agg) or agg
    except Exception:
        return {}


def _no_candidates(codex_mode: bool) -> dict:
    out = {"schema": SCHEMA, "temperature": TAU0, "gear": "safe",
           "circuitStatus": "closed", "openSkills": [],
           "codexMode": bool(codex_mode),
           "scores": {}, "rankedSkills": [], "degraded": "no-candidates"}
    meta = _codex_meta(codex_mode)
    if meta:
        out["codex"] = meta
    return out


def rank_skills(skill_names, root=None, refresh: bool = False,
                sessions_dir=None, codex_mode: bool = False,
                top: int | None = None, days: int = OBSERVE_DAYS,
                precomputed: dict | None = None) -> dict:
    """요청 스킬 목록에 UAW 동적 가중치를 계산해 랭킹한다 (fail-soft 균등 강등).

    scores 항목: {p, x, circuitOpen, uses, frictionEwma, jb, cb, offload,
    moe?, strategy?}; codex-mode 시 codex 가중치 블록 + moe/strategy 추가.
    rankedSkills 는 p 내림차순이며 top 지정 시 상위 N개만 남긴다.
    """
    names = _candidate_names(skill_names)
    if not names:
        return _no_candidates(codex_mode)
    cache = _gather_stats(names, root, refresh, sessions_dir,
                          days=days, precomputed=precomputed)
    stats = cache.get("skills") or {}
    tau = temperature(cache.get("totalUses", 0))
    xs = [_score_x(stats.get(n) or {}, name=n, codex=codex_mode)
          for n in names]
    try:
        ps = boltzmann(xs, tau)
    except Exception:
        ps = [1.0 / len(names)] * len(names)
    scores = {n: _score_entry(n, stats.get(n) or {}, x, p, codex_mode)
              for n, x, p in zip(names, xs, ps)}
    open_skills = [n for n in names if scores[n]["circuitOpen"]]
    # Dawn Bypass: 열린 서킷은 랭킹 맨 아래로 (대체 스킬 자동 승격)
    ranked = sorted(names, key=lambda n: (scores[n]["circuitOpen"],
                                          -scores[n]["p"], n))
    if isinstance(top, int) and top > 0:
        ranked = ranked[:top]
    if open_skills:
        gear, circuit = "dawn-bypass", "open"
    else:
        gear = "brave" if tau >= 0.7 else ("hypernova" if tau >= 0.3 else "safe")
        circuit = "closed"
    out = {"schema": SCHEMA, "temperature": round(tau, 6), "gear": gear,
           "circuitStatus": circuit, "openSkills": open_skills,
           "codexMode": bool(codex_mode),
           "scores": scores, "rankedSkills": ranked,
           "observedSessions": cache.get("observedSessions", 0),
           "rawSignatures": cache.get("rawSignatures") or {},
           "coverage": cache.get("coverage") or {}}
    meta = _codex_meta(codex_mode)
    if meta:
        out["codex"] = meta
    if isinstance(top, int) and top > 0:
        out["top"] = top
    if not stats or not any(
            (v or {}).get("uses", 0) > 0 or
            (v or {}).get("sessionsPresent", 0) > 0
            for v in stats.values()):
        out["degraded"] = "no-observations"
    return out


def dynamic_field(skill_names, root=None, *, precomputed: dict | None = None) -> dict | None:
    """dot_tool_pick / grokbot_skill_catalog 주입용 uawDynamic 필드."""
    try:
        r = rank_skills(skill_names, root=root, precomputed=precomputed)
        if not r.get("scores"):
            return None
        top = r["rankedSkills"][0] if r["rankedSkills"] else None
        return {"boltzmannScore": (r["scores"].get(top) or {}).get("p", 0.0),
                "temperature": r["temperature"], "gear": r["gear"],
                "circuitStatus": r["circuitStatus"],
                "openSkills": r["openSkills"],
                "rankedSkills": r["rankedSkills"],
                "evidenceSource": "session-mention-proxy",
                "scores": {k: (v or {}).get("p")
                           for k, v in (r.get("scores") or {}).items()}}
    except Exception:
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rank", default=None, help="쉼표 구분 스킬명 랭킹")
    ap.add_argument("--refresh", action="store_true", help="캐시 무시 재집계")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    ap.add_argument("--sessions-dir", default=None)
    ap.add_argument("--days", type=int, default=OBSERVE_DAYS)
    ap.add_argument("--top", type=int, default=None, help="rankedSkills 상위 N개")
    ap.add_argument("--codex-mode", action="store_true",
                    help="MoE + jb/cb 패널티 + 오프로드 가중")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    names = [s.strip() for s in (args.rank or "").split(",") if s.strip()]
    t0 = time.perf_counter()
    if names:
        out = rank_skills(names, root=root, refresh=args.refresh,
                          sessions_dir=args.sessions_dir,
                          codex_mode=args.codex_mode, top=args.top,
                          days=args.days)
    else:
        cache = None if args.refresh else load_fresh_cache(
            root, sessions_dir=args.sessions_dir, days=args.days)
        written = None
        if cache is None:
            obs = observe_sessions(sessions_dir=args.sessions_dir, days=args.days, root=root)
            agg = aggregate(obs)
            written = _write_cache(root, agg)
            cache = written or {**agg, "schema": SCHEMA, "generatedEpoch": time.time()}
        out = rank_skills(list((cache.get("skills") or {}).keys()),
                          root=root, refresh=False,
                          sessions_dir=args.sessions_dir,
                          codex_mode=args.codex_mode, top=args.top,
                          days=args.days, precomputed=cache)
        out["cacheWritten"] = bool(written)
        out["observedSessions"] = cache.get("observedSessions", 0)
    out["elapsedMs"] = round((time.perf_counter() - t0) * 1000, 3)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
