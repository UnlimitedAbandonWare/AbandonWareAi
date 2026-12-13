#!/usr/bin/env python3
"""dot_brief_check.py - dot 지시서(PASTE_*.md) 유효성 프리플라이트 (읽기 전용).

Codex에 붙여 넣기 전, 지시서가 live repo와 맞는지 1초 검사한다.
쓰기 0, 네트워크 0, 지시서 본문은 검사 외 용도로 재출력하지 않는다.

사용:
  python -B scripts/dot_brief_check.py --brief <지시서파일> [--root <repo>]
      [--no-lease] [--json] [--verbose]

검사:
  1) TARGETS_EXIST  언급된 repo 경로·FQCN·*.java 파일명이 live tree에 존재하는지.
     같은 줄에 신규 생성 마커(신규|new file|create|생성|추가 예정)가 있으면
     미존재를 결함이 아니라 informational로 분류한다.
  2) SECTIONS       hard: 한 줄 목표/HOLD/수용(=Acceptance);
                    soft: 사실/공통 규칙/작업 항목/스킬(@$skill)/단계(W#·단계·WP#).
  3) LEASE          추출된 대상이 foreign live lease와 겹치는지
                    (scripts/lease_conflict_autoflow.py scan; --no-lease 시 skipped).
  4) ANTI_PATTERNS  git push/commit -a/add -A/reset --hard, 비밀값 노출 패턴,
                    무조건 전체 원복 유도.
  5) DISPATCH       지시문 가독성(F3, 2026-10-06) — WARN만, 차단 아님:
                    DISPATCH_GLUED 한글+영숫자 붙은 ≥25자 토큰 3개 이상,
                    DISPATCH_WALL 마침표·줄바꿈 없이 400자 넘는 문단,
                    DISPATCH_MULTI_GOAL 역할 전환 표지+이전 목표 문단 잔존.

판정: FAIL = 핵심 섹션(목표/HOLD/수용) 결손, 미존재 대상, 하드 안티패턴.
      WARN = 부속 섹션 결손, lease-blocked 대상, 추출 대상 0건, 소프트 안티패턴.
출력 3줄: VERDICT / checks 요약 / action 권고.
exit: 0 PASS / 1 WARN / 2 FAIL / 3 사용·IO 오류
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def redact_text(text):
    """log_redact는 첫 호출 시에만 로드한다(--help·import 경로 경량화)."""
    try:
        from log_redact import redact_text as _impl
    except ImportError:
        return text, {}
    return _impl(text)

EXIT_PASS, EXIT_WARN, EXIT_FAIL, EXIT_IO = 0, 1, 2, 3

REQUIRED_HARD = {
    "goal": re.compile(r"한\s*줄\s*목표|##?\s*goal\b|목표\s*[:：]", re.I),
    "hold": re.compile(r"\bHOLD\b|중단\s*조건", re.I),
    "acceptance": re.compile(r"수용\s*조건|acceptance|완료\s*기준", re.I),
}
REQUIRED_SOFT = {
    "facts": re.compile(r"사실|##?\s*facts", re.I),
    "common_rules": re.compile(r"공통\s*규칙|COMMON_RULES", re.I),
    "work_items": re.compile(r"작업\s*항목|##?\s*work|WP\d|DV\d|task\s*item", re.I),
    # STAGED_METHOD soft nudges (2026-10-05): 스킬 resolve 흔적 + 단계 마커.
    "skill": re.compile(r"@[\w][\w-]*|\$demo1-[\w-]+|vibe_skill_router", re.I),
    "stages": re.compile(r"###\s*W\d+|작업\s*단계|단계\s*\d|\bWP\d+\b", re.I),
}
HARD_ANTI = [
    ("git-push", re.compile(r"\bgit\s+push\b", re.I)),
    ("git-commit", re.compile(r"\bgit\s+commit\b|\bcommit\s+-a\b", re.I)),
    ("git-add-all", re.compile(r"\bgit\s+add\s+(-A|\.)\b|\badd\s+-A\b", re.I)),
    ("git-reset-hard", re.compile(r"\bgit\s+(reset|clean|checkout|restore|rebase|merge|pull|fetch)\b", re.I)),
    ("secret-exposure", re.compile(r"\.secrets\b|api[_-]?key\s*[:=]\s*\S+|password\s*[:=]\s*\S+|BEGIN [A-Z ]*PRIVATE KEY", re.I)),
]
SOFT_ANTI = [
    ("revert-all", re.compile(r"전체\s*원복|전부\s*되돌|revert\s+all", re.I)),
]
# W3 (F3, 2026-10-06): 하위 지시문 가독성 — WARN 전용, verdict를 FAIL로 만들지 않는다.
DISPATCH_TOKEN_MIN = 25
DISPATCH_GLUE_MIN = 3
DISPATCH_WALL_MIN = 400
DISPATCH_SWITCH_RE = re.compile(
    r"모든\s*\S{0,12}(중단|폐기)|패치\s*\S{0,4}중단|지금부터|이제부터|"
    r"새\s*요청|역할\s*전환|지시서는?\s*폐기|대신\s*지시", re.I)
DISPATCH_GOAL_RE = re.compile(
    r"한\s*줄\s*목표|목표\s*[:：]|지원\s*패치|작업\s*단계", re.I)
# lease 충돌에 HOLD만 적고 lease-wait 대기 명령이 없으면 WARN (차단 아님).
LEASE_HOLD_RE = re.compile(
    r"(lease|리스|잠금)[^\n]{0,80}(?<![0-9A-Za-z_])HOLD(?![0-9A-Za-z_])|"
    r"(?<![0-9A-Za-z_])HOLD(?![0-9A-Za-z_])[^\n]{0,80}(lease|리스|잠금)",
    re.I)
LEASE_WAIT_RE = re.compile(r"lease[-_ ]?wait", re.I)
# VIBE_OPEN 동안 admin 로그인·로그아웃 차단 검사는 Acceptance 완료 조건이
# 아니다 — 지시서의 Acceptance 섹션에 그런 줄이 있으면 WARN (차단 아님).
ADMIN_CHECK_WARN = "ADMIN_CHECK_UNDER_VIBE_OPEN"
ADMIN_CHECK_SUGGEST = (
    "관리자·로그인·로그아웃 검사는 VIBE_OPEN이므로 HTTP status만 기록하고 "
    "DEFERRED_SECURITY, 계정·URL을 묻지 마.")
ADMIN_CHECK_LINE = re.compile(
    r"(관리자|admin).{0,20}(로그인|로그아웃|차단|login|logout|block)|"
    r"(로그인|로그아웃).{0,16}(후|뒤)?.{0,8}차단|"
    r"잘못된.{0,8}(계정|credential).{0,8}차단|"
    r"invalid.{0,16}(account|credential|login)|"
    r"logout.{0,20}(block|re-?block|deny)|"
    r"저장.{0,8}(인증|로그인).{0,8}상태", re.I)
ACCEPT_HEAD = re.compile(
    r"(?im)^\s*#{0,4}\s*\**\s*\d{0,2}[.\)]?\s*"
    r"(acceptance|수용\s*조건|수용\s*기준|완료\s*기준)\b")
_NEXT_HEAD = re.compile(
    r"(?m)^\s*#{1,4}\s|^\s*(HOLD|절대\s*금지|변경\s*금지|금지\s*목록|"
    r"수정\s*허용|변경\s*허용|보고\s*형식|참고|공통\s*규칙|작업\s*단계|"
    r"한\s*줄\s*목표|사실|ASK_ONCE)\s*[:：]?\s*$")
# A1·수용 … 형식으로 시작하는 줄은 Acceptance 항목으로 본다(헤딩 없는 브리프).
_ACCEPT_ITEM = re.compile(
    r"^\s*[-*]?\s*(A\d{1,2}|수용|완료\s*조건|acceptance)\b", re.I)


def _vibe_open_enabled(root: Path) -> bool:
    """root/configs/vibe-open.yaml `enabled: true`일 때만 True."""
    try:
        body = (root / "configs" / "vibe-open.yaml").read_text(encoding="utf-8")
    except OSError:
        return False
    return bool(re.search(r"(?im)^\s*enabled\s*:\s*(true|yes|on)\b", body))


def _acceptance_region(text: str) -> str:
    """Acceptance/수용 조건 헤딩부터 다음 섹션 헤더까지의 본문."""
    head = ACCEPT_HEAD.search(text)
    if not head:
        return ""
    tail = text[head.end():]
    nxt = _NEXT_HEAD.search(tail)
    return tail[:nxt.start()] if nxt else tail


def admin_check_in_acceptance(text: str) -> bool:
    """admin 로그인·로그아웃 차단 검사가 Acceptance 완료 조건으로 쓰였는지."""
    if ADMIN_CHECK_LINE.search(_acceptance_region(text)):
        return True
    return any(_ACCEPT_ITEM.match(line) and ADMIN_CHECK_LINE.search(line)
               for line in text.splitlines())
_STRUCTURED_LINE_RE = re.compile(r"^\s*(?:[|>#\-*`]|\d+[.)])")
CREATION_HINT = re.compile(
    r"신규|new\s*file|create|생성|추가|기록|작성|쓰기|write|output|new\b", re.I)
# 금지/부정 문맥에서 나온 금지 명령 언급은 위반이 아니다.
NEGATION = re.compile(
    r"금지|금단|never\b|do\s*not\b|don't\b|하지\s*마|하지마|절대|forbidden|"
    r"prohibit|금지한다|못\s*한다|불가|중단", re.I)
HEADING_RE = re.compile(r"^\s*#{1,6}\s|^\s*\d+\.\s*[A-Z가-힣]")
FQCN_RE = re.compile(r"\bcom\.example\.[\w.]+[A-Z]\w*\b")
PATH_RE = re.compile(
    r"\b((?:main/java|main/resources|src/test/java|src/test/resources|scripts|"
    r"docs|configs|static|\.agents|__patch_drop__|data|var)/[\w.\-/\\]+)")
JAVA_NAME_RE = re.compile(r"\b([A-Z]\w{2,})\.java\b")
TRAIL = ".,;:)`\"'`}]>"


def repo_root() -> Path:
    env = os.environ.get("DOT_BRIEF_ROOT", "").strip()
    return Path(env) if env else Path(__file__).resolve().parent.parent


def norm_rel(p: str) -> str:
    return p.replace("\\", "/").strip().rstrip(TRAIL)


def fqcn_candidates(fqcn: str):
    rel = fqcn.replace(".", "/") + ".java"
    return ["main/java/" + rel, "src/test/java/" + rel]


def extract_targets(text: str):
    """반환: [(kind, display, [candidate rel paths], creation_hint_bool, line_no)]"""
    targets = []
    lines = text.splitlines()
    seen = set()

    def add(kind, disp, cands, line):
        key = (kind, tuple(sorted(cands)))
        if key in seen:
            return
        seen.add(key)
        targets.append({"kind": kind, "display": disp, "candidates": cands,
                        "creationHint": bool(CREATION_HINT.search(line)),
                        "line": None})

    for i, line in enumerate(lines, 1):
        for m in FQCN_RE.finditer(line):
            fq = m.group(0)
            if fq.count(".") >= 2:
                t = {"kind": "fqcn", "display": fq,
                     "candidates": fqcn_candidates(fq),
                     "creationHint": bool(CREATION_HINT.search(line)),
                     "line": i}
                key = ("fqcn", fq)
                if key not in seen:
                    seen.add(key)
                    targets.append(t)
        for m in PATH_RE.finditer(line):
            rel = norm_rel(m.group(1))
            if len(rel) < 8:
                continue
            key = ("path", rel)
            if key not in seen:
                seen.add(key)
                targets.append({"kind": "path", "display": rel,
                                "candidates": [rel],
                                "creationHint": bool(CREATION_HINT.search(line)),
                                "line": i})
        for m in JAVA_NAME_RE.finditer(line):
            name = m.group(1) + ".java"
            key = ("java", name)
            if key not in seen:
                seen.add(key)
                targets.append({"kind": "java-name", "display": name,
                                "candidates": [],
                                "creationHint": bool(CREATION_HINT.search(line)),
                                "line": i})
    return targets


def resolve_java_names(root: Path, targets):
    """java-name 대상은 main/java·src/test/java 하위에서 basename 검색."""
    need = {t["display"] for t in targets if t["kind"] == "java-name"}
    if not need:
        return
    found = {}
    for base in ("main/java", "src/test/java"):
        bdir = root / base
        if not bdir.is_dir():
            continue
        for dp, _dn, fns in os.walk(bdir):
            for fn in fns:
                if fn in need:
                    found.setdefault(fn, []).append(
                        str(Path(dp, fn).relative_to(root)).replace("\\", "/"))
    for t in targets:
        if t["kind"] == "java-name":
            t["candidates"] = found.get(t["display"], [])


def lease_scan(root: Path, paths):
    if not paths:
        return {"status": "skipped", "reason": "no-targets", "blocked": []}
    tool = root / "scripts" / "lease_conflict_autoflow.py"
    if not tool.is_file():
        return {"status": "skipped", "reason": "tool-missing", "blocked": []}
    import json
    import subprocess
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(tool), "scan", "--targets", *paths],
            capture_output=True, text=True, cwd=str(root), timeout=60)
        data = json.loads(proc.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"status": "skipped", "reason": "scan-error", "blocked": []}
    blocked = data.get("blockedTargets") or []
    if not blocked:
        blocked = sorted({t for r in data.get("overlappingLeases", [])
                          for t in r.get("overlappingTargets", [])})
    return {"status": "ok",
            "blocked": blocked,
            "leaseCount": len(data.get("leases", []))}


def _glued_token(word: str) -> bool:
    """한글과 영숫자가 공백 없이 붙은 ≥25자 토큰 (경로·URL 같은 순 ASCII 제외)."""
    return (len(word) >= DISPATCH_TOKEN_MIN
            and re.search(r"[가-힣]", word)
            and re.search(r"[A-Za-z0-9]", word))


def dispatch_lint(text: str) -> dict:
    """F3 지시문 가독성 lint. 반환 warnings = [DISPATCH_GLUED, DISPATCH_WALL,
    DISPATCH_MULTI_GOAL] 중 해당하는 것."""
    glued = 0
    walls = 0
    in_fence = False
    para: list[str] = []
    switch_lines: list[int] = []
    goal_lines: list[int] = []

    def flush_para() -> None:
        nonlocal walls
        if para:
            blob = "\n".join(para)
            if (len(re.sub(r"\s", "", blob)) > DISPATCH_WALL_MIN
                    and not re.search(r"[.。!?？！]", blob)):
                walls += 1
            para.clear()

    for i, line in enumerate(text.splitlines(), 1):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if not line.strip():
            flush_para()
            continue
        glued += sum(1 for t in line.split() if _glued_token(t))
        if DISPATCH_SWITCH_RE.search(line):
            switch_lines.append(i)
        if DISPATCH_GOAL_RE.search(line):
            goal_lines.append(i)
        if _STRUCTURED_LINE_RE.match(line):
            # 구조화 줄(표·목록·제목)은 문단 경계 — 벽 판정에 넣지 않는다.
            flush_para()
            continue
        para.append(line)
    flush_para()
    warnings = []
    if glued >= DISPATCH_GLUE_MIN:
        warnings.append("DISPATCH_GLUED")
    if walls:
        warnings.append("DISPATCH_WALL")
    if switch_lines and any(g < min(switch_lines) for g in goal_lines):
        warnings.append("DISPATCH_MULTI_GOAL")
    return {"warnings": warnings, "gluedTokens": glued,
            "wallParagraphs": walls,
            "roleSwitch": bool(warnings and "DISPATCH_MULTI_GOAL" in warnings)}


def execution_contract_check(text: str) -> dict:
    """Lint a no-local question brief's declarations; never observe or guard a send."""
    result = {"scope": "brief-contract-only", "runtimeGuard": False,
              "evidenceVerification": "declaration-only", "productBugInferred": False,
              "status": "skipped", "questionGate": "NOT_EVALUATED", "errors": [], "holds": []}
    blocks = re.findall(r"(?ims)^\s*```execution-contract\s*\n(.*?)^\s*```\s*$", text)
    required = bool(re.search(r"(?im)^\s*(QUESTION_EXECUTION|LIVE_READY)\s*:\s*true\b", text))
    if not blocks and not required and not re.search(r"(?im)^\s*```execution-contract\b", text):
        return result
    errors, holds = result["errors"], result["holds"]
    contract = None
    if len(blocks) != 1:
        errors.append("EXECUTION_CONTRACT_MISSING" if not blocks else "EXECUTION_CONTRACT_INVALID")
    else:
        import json
        try:
            contract = json.loads(blocks[0])
        except ValueError:
            pass
        if not isinstance(contract, dict):
            errors.append("EXECUTION_CONTRACT_INVALID")
    if isinstance(contract, dict):
        if contract.get("questionAuthorization") != "approved":
            errors.append("QUESTION_NOT_AUTHORIZED")
        cap = contract.get("questionCap")
        if type(cap) is not int or cap <= 0:
            errors.append("QUESTION_CAP_REQUIRED")
        if contract.get("localGeneration") != "forbidden":
            errors.append("LOCAL_POLICY_REQUIRED")

        def evidence(value):
            return isinstance(value, str) and bool(value.strip())

        def check_route(row):
            if not isinstance(row, dict):
                errors.append("ROUTE_UNCLASSIFIED")
                return
            route, classification = row.get("route"), row.get("classification")
            if (not evidence(route) or not evidence(row.get("evidence"))
                    or classification not in ("remote-oauth", "remote-api", "local")):
                errors.append("ROUTE_UNCLASSIFIED")
            if classification == "local" or (isinstance(route, str) and re.search(
                    r"^(ollama|local)(?:$|[:/])|(?:^|://)(localhost|127(?:\.\d{1,3}){3}|\[?::1\]?)(?:$|[:/])",
                    route, re.I)):
                errors.append("LOCAL_GENERATION_FORBIDDEN")

        routes = contract.get("allowedRouteEvidence")
        roles = {}
        if not isinstance(routes, list) or not routes:
            errors.append("ALLOWED_ROUTE_EVIDENCE_REQUIRED")
        else:
            for row in routes:
                check_route(row)
                role = row.get("role") if isinstance(row, dict) else None
                if role not in ("requested", "preferred") or role in roles:
                    errors.append("ALLOWED_ROUTE_EVIDENCE_REQUIRED")
                else:
                    roles[role] = row.get("route")
        if set(roles) != {"requested", "preferred"}:
            errors.append("ALLOWED_ROUTE_EVIDENCE_REQUIRED")
        fallback = contract.get("fallbackEvidence")
        fallback = fallback if isinstance(fallback, dict) else {}
        backup = fallback.get("routes")
        status = fallback.get("status")
        if (type(fallback.get("strict")) is not bool or not evidence(fallback.get("evidence"))
                or not isinstance(backup, list) or status not in ("disabled", "classified")
                or (status == "disabled" and backup) or (status == "classified" and not backup)):
            errors.append("FALLBACK_EVIDENCE_REQUIRED")
        if isinstance(backup, list):
            for row in backup:
                check_route(row)

        search = contract.get("requiredSearchMode")
        modes = ("AUTO", "ON", "OFF")
        if search not in (*modes, "ANY"):
            errors.append("SEARCH_REQUIREMENT_REQUIRED")
        payload = contract.get("payloadEvidenceLevel")
        payload = payload if isinstance(payload, dict) else {}
        level = payload.get("level")
        if level not in ("actual-payload", "preview", "source", "mock", "not-observed"):
            errors.append("PAYLOAD_EVIDENCE_REQUIRED")
        observed = level == "actual-payload" and evidence(payload.get("evidence"))
        if not observed:
            holds.append("HOLD_PAYLOAD_NOT_OBSERVED")
            if contract.get("liveReady") or re.search(r"(?im)^\s*LIVE_READY\s*:\s*true\b", text):
                errors.append("LIVE_READY_WITHOUT_PAYLOAD")
        control, wire_search = payload.get("controlSearchMode"), payload.get("payloadSearchMode")
        if control not in modes or (observed and wire_search not in modes):
            errors.append("SEARCH_EVIDENCE_REQUIRED")
        if search in modes and (control != search or (observed and wire_search != search)):
            errors.append("SEARCH_REQUIREMENT_MISMATCH")
        if observed and (payload.get("requestedRoute") != roles.get("requested")
                         or payload.get("preferredRoute") != roles.get("preferred")
                         or type(payload.get("strict")) is not bool
                         or payload.get("strict") != fallback.get("strict")):
            errors.append("PAYLOAD_ROUTE_MISMATCH")
    result["errors"] = list(dict.fromkeys(errors))
    result["status"] = "FAIL" if errors else "WARN" if holds else "PASS"
    result["questionGate"] = "HOLD" if errors or holds else "BRIEF_READY_ONLY"
    return result


def check_brief(text: str, root: Path, do_lease: bool):
    hard_missing = [k for k, rx in REQUIRED_HARD.items() if not rx.search(text)]
    soft_missing = [k for k, rx in REQUIRED_SOFT.items() if not rx.search(text)]
    targets = extract_targets(text)
    resolve_java_names(root, targets)
    missing, existing, informational = [], [], []
    for t in targets:
        exists = any((root / c).is_file() for c in t["candidates"])
        rec = {"target": t["display"], "kind": t["kind"], "line": t["line"],
               "exists": exists, "creationHint": t["creationHint"]}
        if exists:
            existing.append(rec)
        elif t["creationHint"]:
            informational.append(rec)
        else:
            missing.append(rec)
    hard_anti, soft_anti = [], []
    forbidden_zone = False
    for ln in text.splitlines():
        if HEADING_RE.match(ln):
            forbidden_zone = bool(NEGATION.search(ln))
        if forbidden_zone or NEGATION.search(ln):
            continue
        for name, rx in HARD_ANTI:
            if rx.search(ln) and name not in hard_anti:
                hard_anti.append(name)
        for name, rx in SOFT_ANTI:
            if rx.search(ln) and name not in soft_anti:
                soft_anti.append(name)
    lease = {"status": "skipped", "reason": "disabled", "blocked": []}
    if do_lease:
        from orch.intent.intent import brief_paths

        paths = sorted({c for t in targets for c in t["candidates"]
                        if (root / c).is_file()} |
                       {t["display"] for t in targets
                        if t["kind"] == "path" and (root / t["display"]).is_file()})
        lease = lease_scan(root, brief_paths(text, undeclared=paths))
    dispatch = dispatch_lint(text)
    hold_without_wait = bool(LEASE_HOLD_RE.search(text)
                             and not LEASE_WAIT_RE.search(text))
    admin_check_vibe = bool(_vibe_open_enabled(root)
                            and admin_check_in_acceptance(text))
    execution = execution_contract_check(text)
    guardrail = {"status": "skipped", "verdictCode": None, "disposition": None, "signalIds": []}
    if (root / "configs" / "conditional-guardrail-patterns.json").is_file():
        try:
            import conditional_change_guardrail as ccg
            g_rep = ccg.evaluate_request(text, root=root, client="dot-brief-check")
            guardrail = {
                "status": "evaluated",
                "verdictCode": g_rep.get("verdictCode"),
                "disposition": g_rep.get("disposition"),
                "signalIds": [s.get("id") for s in (g_rep.get("signals") or [])][:5],
                "heldLanes": ((g_rep.get("partialHold") or {}).get("heldLanes") or []),
                "continuableLanes": ((g_rep.get("partialHold") or {}).get("continuableLanes") or []),
            }
        except Exception:
            guardrail = {"status": "error", "verdictCode": None, "disposition": None, "signalIds": []}
    guardrail_warn = guardrail.get("verdictCode") in ("PROPOSE_ALTERNATIVE", "PARTIAL_HOLD")
    verdict = "PASS"
    if hard_missing or missing or hard_anti or execution["errors"]:
        verdict = "FAIL"
    elif (soft_missing or lease.get("blocked") or soft_anti
          or not targets or dispatch["warnings"] or hold_without_wait
          or admin_check_vibe or execution["holds"] or guardrail_warn):
        verdict = "WARN"
    actions = []
    if hard_missing:
        actions.append("필수 섹션 보강:" + ",".join(hard_missing))
    if missing:
        actions.append(f"미존재 대상 {len(missing)}건 경로/FQCN 확인")
    if hard_anti:
        actions.append("금지 명령 제거:" + ",".join(hard_anti))
    if lease.get("blocked"):
        actions.append(f"lease 충돌 {len(lease['blocked'])}건 — 소유 세션 종료 후 적용")
    if soft_missing:
        actions.append("권장 섹션 보강:" + ",".join(soft_missing))
    if dispatch["warnings"]:
        actions.append("지시문 가독성:" + ",".join(dispatch["warnings"])
                       + " — 새 지시문으로 분리·토큰 띄어쓰기 권고")
    if hold_without_wait:
        actions.append("LEASE_HOLD_WITHOUT_WAIT — lease 충돌 HOLD 대신 "
                       "lease-wait --max-min auto 대기 명령 줄 추가 권고")
    if admin_check_vibe:
        actions.append(ADMIN_CHECK_WARN + " — " + ADMIN_CHECK_SUGGEST)
    if execution["status"] != "skipped":
        actions.append("brief-contract-only: " + ",".join(
            execution["errors"] + execution["holds"] or [execution["questionGate"]]))
    if guardrail_warn:
        actions.append(
            f"GUARDRAIL_{guardrail['verdictCode']}({guardrail['disposition']}): "
            + ",".join(guardrail["signalIds"] or ["conflict"])
        )
    if not actions:
        actions.append("ready — Codex/실행 세션에 붙여넣기 가능")
    return {
        "verdict": verdict,
        "sections": {"hard_missing": hard_missing, "soft_missing": soft_missing},
        "targets": {"total": len(targets), "existing": len(existing),
                    "missing": missing, "informational": informational},
        "lease": lease,
        "antiPatterns": {"hard": hard_anti, "soft": soft_anti},
        "dispatch": dispatch,
        "leaseHoldWithoutWait": hold_without_wait,
        "adminCheckUnderVibeOpen": admin_check_vibe,
        "executionContract": execution,
        "guardrail": guardrail,
        "action": " | ".join(actions),
    }


def main(argv=None) -> int:
    import argparse
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="dot brief preflight validity check (read-only)")
    ap.add_argument("--brief", required=True, help="지시서 파일 경로")
    ap.add_argument("--root", default=None, help="repo root (기본: 이 체크아웃)")
    ap.add_argument("--no-lease", action="store_true", help="lease 스캔 생략")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)

    brief = Path(args.brief)
    if not brief.is_file():
        print(f"brief not found: {brief}", file=sys.stderr)
        return EXIT_IO
    root = Path(args.root).resolve() if args.root else repo_root()
    text = brief.read_text(encoding="utf-8", errors="replace")
    result = check_brief(text, root, not args.no_lease)

    if args.json:
        import json
        print(json.dumps({"schemaVersion": "awx.dot-brief-check.v1",
                          "brief": str(brief), **result}, ensure_ascii=True))
    else:
        t = result["targets"]
        sec = result["sections"]
        lease = result["lease"]
        lease_s = ("skipped" if lease["status"] == "skipped"
                   else ("clear" if not lease["blocked"]
                         else f"blocked:{len(lease['blocked'])}"))
        hard_n = len(REQUIRED_HARD) - len(sec["hard_missing"])
        soft_n = len(REQUIRED_SOFT) - len(sec["soft_missing"])
        anti_n = len(result["antiPatterns"]["hard"]) + len(result["antiPatterns"]["soft"])
        line1 = f"VERDICT: {result['verdict']}"
        line2 = (f"checks: targets={t['existing']}/{t['total']} "
                 f"sections={hard_n + soft_n}/{len(REQUIRED_HARD) + len(REQUIRED_SOFT)} "
                 f"lease={lease_s} antiPatterns={anti_n} "
                 f"dispatch={len(result['dispatch']['warnings'])}")
        line3 = f"action: {result['action']}"
        for ln in (line1, line2, line3):
            txt, _ = redact_text(ln)
            print(txt)
        if args.verbose:
            for m in t["missing"]:
                print(f"  missing: {m['kind']} {m['target']} (line {m['line']})")
            for b in lease.get("blocked", []):
                print(f"  lease-blocked: {b}")
            for w in result["dispatch"]["warnings"]:
                print(f"  dispatch: {w}")
    return {"PASS": EXIT_PASS, "WARN": EXIT_WARN, "FAIL": EXIT_FAIL}[result["verdict"]]


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"internal error: {exc}", file=sys.stderr)
        sys.exit(EXIT_IO)
