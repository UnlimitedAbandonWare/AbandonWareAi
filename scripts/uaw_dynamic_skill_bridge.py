#!/usr/bin/env python3
"""uaw_dynamic_skill_bridge.py — UAW 다이나믹 스킬 브릿지.

코덱스 세션 로그(~/.codex/sessions rollout *.jsonl)를 관측해 스킬별 사용 빈도,
토큰 소모, 마찰 지표를 집계하고 UAW.txt 수식으로 동적 스킬 랭킹을 산출한다.

  1) 관측: 최근 rollout 파일 바이트 스캔(저비용, JSON 부분 파싱).
  2) EWMA (UAW §89, §2064, alpha=0.20) + 볼츠만 소프트맥스 어닐링 (UAW §3388).
  3) 안티프래자일 서킷 브레이커: 연속 마찰 세션 감지 시 Dawn Bypass 강등.
  4) JB/CB 실패 패턴 패널티 (codex-mode): 점프백(재시도 루프)·서킷브레이크
     (하드 중단성) signature를 mention 비율로 귀인해 EWMA 후 감점.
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
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

SCHEMA = "awx.uaw-skill-bridge.v3"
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
    "lease_conflict": rb"lease[- ]conflict",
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
TOTAL_TOKENS_RE = re.compile(rb'"total_tokens"\s*:\s*(\d+)')
FILENAME_DATE = re.compile(r"rollout-(\d{4})-(\d{2})-(\d{2})T")
_SKILL_TOKEN_RE = re.compile(rb"[A-Za-z0-9_-]+")
# 스킬명 출처는 SKILL.md 디스커버리(_discover_skill_names). 경로·디렉터리
# 토큰 오인을 막기 위해 bare-prefix 정규식 폴백은 두지 않는다(D03).
# UAW_SKILL_ROOTS(os.pathsep 구분)로 오프라인 테스트 시 스캔 루트를 강제한다.
SKILL_ROOTS_ENV = "UAW_SKILL_ROOTS"
_PATTERN_GROUPS = (("friction", FRICTION_PATTERNS.values()),
                  ("jb", JB_PATTERNS), ("cb", CB_PATTERNS))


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
    from datetime import date, timedelta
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
    for d in _skill_scan_dirs(root):
        try:
            if not d.is_dir():
                continue
            hits = [h for h in d.rglob("SKILL.md")
                    if h.is_file() and h.parent != d]
        except OSError:
            continue
        if not hits:
            continue
        used.append(d.as_posix())
        for h in hits:
            nm = h.parent.name
            if nm and not nm.startswith(".") and (env_override or nm not in RETIRED_SKILLS):
                names.add(nm)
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


def _scan_rollout(path: Path, skill_re, skill_token_map: dict[bytes, str] | None = None) -> dict:
    """rollout 1개 -> {mentions, friction, refused, tokens, jb, cb}."""
    m = {"mentions": Counter(), "friction": 0, "refused": 0,
         "tokens": 0, "jb": 0, "cb": 0}
    try:
        stream = open(path, "rb")
    except OSError:
        m["error"] = True
        return m
    with stream:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        if size > MAX_ROLLOUT_TAIL_BYTES:
            stream.seek(size - MAX_ROLLOUT_TAIL_BYTES)
            stream.readline()  # drop partial leading line
        else:
            stream.seek(0)
        data = stream.read()
        if data:
            if skill_token_map is not None:
                for tok in _SKILL_TOKEN_RE.findall(data):
                    nm = skill_token_map.get(tok)
                    if nm is not None:
                        m["mentions"][nm] += 1
            elif skill_re is not None:
                for mt in skill_re.finditer(data):
                    m["mentions"][mt.group(0).decode("utf-8", "replace")] += 1
        for key, pats in _PATTERN_GROUPS:
            for pat in pats:
                cnt = data.count(pat)
                if cnt:
                    m[key] += cnt
        if b"refus" in data:
            m["refused"] += sum(1 for _ in REFUSED_WORD_RE.finditer(data))
        if b"total_tokens" in data:
            for mt in TOTAL_TOKENS_RE.finditer(data):
                m["tokens"] += int(mt.group(1))
    return m


def observe_sessions(sessions_dir=None, days: int = OBSERVE_DAYS,
                     max_sessions: int = MAX_SESSIONS,
                     skill_names=None) -> dict:
    """최근 세션을 오래된→최신 순으로 스캔해 스킬별 관측치를 집계한다.

    skill_names 미지정 시 _discover_skill_names() 의 실제 설치 스킬명만
    매칭한다 — 저장소 디렉터리/경로 토큰이 스킬로 오인되지 않는다(D03).
    이름이 하나도 없으면 mention 스캔을 생략하고 나머지 지표만 집계한다.
    """
    sdir = Path(sessions_dir) if sessions_dir else _sessions_dir()
    env_override = bool(os.environ.get(SKILL_ROOTS_ENV))
    names = sorted({n for n in (skill_names or [])
                    if isinstance(n, str) and n and (env_override or n not in RETIRED_SKILLS)})
    if names:
        names_source = "explicit"
    else:
        disc = _discover_skill_names()
        names, names_source = disc["names"], disc["namesSource"]
    skill_re = _skill_name_re(names)
    skill_token_map = (
        {n.encode("utf-8"): n for n in names}
        if names and all(re.fullmatch(r"[A-Za-z0-9_-]+", n) for n in names)
        else None
    )
    out = {"sessionsDir": str(sdir), "files": 0, "sessions": [], "errors": [],
           "namesSource": names_source, "skillNames": names}
    if not sdir.is_dir():
        out["errors"].append("sessions-dir-missing")
        return out
    try:
        files = [p for p in sdir.rglob("*.jsonl") if p.is_file()]
    except OSError:
        out["errors"].append("sessions-scan-failed")
        return out
    staged: list[tuple[float, Path]] = []
    for p in files:
        if not _file_in_window(p, days):
            continue
        try:
            staged.append((p.stat().st_mtime, p))
        except OSError:
            continue
    staged.sort(key=lambda item: item[0])  # 오래된→최신 (EWMA 시간축)
    out["files"] = len(staged)
    for _, path in staged[-max_sessions:]:
        m = _scan_rollout(path, skill_re, skill_token_map)
        if m.get("error"):
            out["errors"].append(path.name)
            continue
        m["name"] = path.name
        m["mtime"] = path.stat().st_mtime
        out["sessions"].append(m)
    return out


def aggregate(obs: dict, skill_names=None) -> dict:
    """관측치 -> 스킬별 EWMA 마찰·건전도·jb/cb·연속실패·토큰 집계.

    실패 배분: 세션의 friction/jb/cb 총량을 mention 비율로 배분한다.
    """
    sessions = obs.get("sessions") or []
    env_override = bool(os.environ.get(SKILL_ROOTS_ENV))
    names = sorted({n for n in (skill_names or [])
                    if isinstance(n, str) and n and (env_override or n not in RETIRED_SKILLS)})
    if names:
        names_source = "explicit"
    else:
        found = set()
        for s in sessions:
            found.update((s.get("mentions") or {}).keys())
        names = sorted(found)
        names_source = obs.get("namesSource") or (
            "mentions" if names else "none")
    stats = {n: {"uses": 0, "tokens": 0, "frictionEwma": 0.0, "healthEwma": 0.0,
                 "jbEwma": 0.0, "cbEwma": 0.0, "consecutiveFailures": 0,
                 "sessionsPresent": 0} for n in names}
    series = {k: {n: [] for n in names} for k in ("fric", "health", "jb", "cb")}
    flags = {n: [] for n in names}
    for s in sessions:  # 오래된→최신
        mentions = s.get("mentions") or Counter()
        total_mentions = sum(mentions.get(n, 0) for n in names)
        all_mentions = sum(mentions.values()) or 1
        fric, refused = float(s.get("friction", 0)), float(s.get("refused", 0))
        jb, cb = float(s.get("jb", 0)), float(s.get("cb", 0))
        toks = int(s.get("tokens", 0))
        for n in names:
            cnt = mentions.get(n, 0)
            if not cnt:
                continue
            share = cnt / max(all_mentions, 1)
            fs = (fric + refused) * share
            stats[n]["uses"] += cnt
            stats[n]["sessionsPresent"] += 1
            series["fric"][n].append(fs)
            series["health"][n].append(1.0 / (1.0 + fs))
            series["jb"][n].append(jb * share)
            series["cb"][n].append(cb * share)
            flags[n].append(fs >= 1.0 or (refused > 0 and fs > 0))
            if total_mentions:
                stats[n]["tokens"] += int(toks * (cnt / total_mentions))
    for n in names:
        st = stats[n]
        st["frictionEwma"] = round(ewma_series(series["fric"][n]), 6)
        # 건전도 0.5 중립 사전값 — 미관측 스킬이 0으로 찌그러지지 않는다.
        st["healthEwma"] = round(ewma_series(series["health"][n], init=0.5), 6)
        st["jbEwma"] = round(ewma_series(series["jb"][n]), 6)
        st["cbEwma"] = round(ewma_series(series["cb"][n]), 6)
        consec = 0  # 최신 세션부터 거슬러 마찰 세션 연속 카운트
        for flag in reversed(flags[n]):
            if flag:
                consec += 1
            else:
                break
        st["consecutiveFailures"] = consec
        st["circuitOpen"] = consec >= CIRCUIT_CONSECUTIVE
    return {"skills": stats, "observedSessions": len(sessions),
            "totalUses": sum(s["uses"] for s in stats.values()),
            "files": obs.get("files", 0), "errors": obs.get("errors") or [],
            "namesSource": names_source}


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


def load_fresh_cache(root=None) -> dict | None:
    """Read one cache snapshot for callers that cannot scan sessions."""
    cache = _load_cache(root)
    return cache if _cache_fresh(cache) else None


def _write_cache(root, agg: dict) -> dict | None:
    payload = {"schema": SCHEMA,
               "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
               "generatedEpoch": time.time(),
               "sessionsDir": _sessions_dir().as_posix(),
               "observedSessions": agg.get("observedSessions", 0),
               "files": agg.get("files", 0), "totalUses": agg.get("totalUses", 0),
               "namesSource": agg.get("namesSource"),
               "skills": agg.get("skills") or {},
               "errors": agg.get("errors") or []}
    tmp = None
    try:
        cp = _cache_path(root)
        cp.parent.mkdir(parents=True, exist_ok=True)
        tmp = cp.with_name(f"{cp.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False) + "\n",
                       encoding="utf-8")
        os.replace(tmp, cp)
        return payload
    except OSError:
        return None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _offload_score(name, stat: dict) -> float:
    """codex-mode 오프로드 점수(0..1): Devin 위임·루프축약 이름 힌트 + 토큰 효율."""
    low = (name or "").lower()
    hint = 1.0 if any(h in low for h in OFFLOAD_HINTS) else 0.0
    uses = int(stat.get("uses", 0) or 0)
    tpu = (float(stat.get("tokens", 0)) / uses) if uses else None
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
         "uses": int(stat.get("uses", 0)),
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
        if isinstance(precomputed, dict):
            return precomputed
        cache = None if refresh else _load_cache(root)
        if not _cache_fresh(cache):
            obs = observe_sessions(sessions_dir=sessions_dir, days=days,
                                   skill_names=names)
            agg = aggregate(obs, skill_names=names)
            cache = _write_cache(root, agg) or {
                "skills": agg.get("skills") or {},
                "totalUses": agg.get("totalUses", 0),
                "observedSessions": agg.get("observedSessions", 0)}
        return cache if isinstance(cache, dict) else {}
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
    env_override = bool(os.environ.get(SKILL_ROOTS_ENV))
    names = sorted({n for n in (skill_names or [])
                    if isinstance(n, str) and n and (env_override or n not in RETIRED_SKILLS)})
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
           "scores": scores, "rankedSkills": ranked}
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
        obs = observe_sessions(sessions_dir=args.sessions_dir, days=args.days)
        agg = aggregate(obs)
        cache = _write_cache(root, agg)
        out = rank_skills(list((agg.get("skills") or {}).keys()),
                          root=root, refresh=False,
                          sessions_dir=args.sessions_dir,
                          codex_mode=args.codex_mode, top=args.top,
                          days=args.days, precomputed=agg)
        out["cacheWritten"] = bool(cache)
        out["observedSessions"] = agg.get("observedSessions", 0)
    out["elapsedMs"] = round((time.perf_counter() - t0) * 1000, 3)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
