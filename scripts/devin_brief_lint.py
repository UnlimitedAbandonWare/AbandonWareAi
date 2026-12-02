#!/usr/bin/env python3
"""Lint a Devin PASTE brief for SWE-2 task fit. Stdlib only. Does not edit the brief."""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
from pathlib import Path

SCHEMA = "devin-brief-lint.v1"
UNBOUNDED = ("알아서 전부", "전체 개선", "다 고쳐", "전부 고쳐", "알아서 개선")
# PASTE_<AGENT>_* 파일명 접두사로 브리프 종류를 판정한다 (add-only: grok-takeover-kit).
BRIEF_PREFIX_KINDS = (
    ("PASTE_GROK", "grok"),
    ("PASTE_DEVIN", "devin"),
    ("PASTE_CODEX", "codex"),
)
PATH_RE = re.compile(
    r"(?i)([\w./\\-]+\.(?:py|ps1|md|java|js|yml|yaml|json|bat)\b"
    r"|(?:scripts|main|frontend|\.windsurf|\.agents|\.grok)[/\\])"
)
STEP_RE = re.compile(r"(?m)^[ \t]*(?:#{1,3}[ \t]*)?(G|D|WP)(\d{1,2})\b")
# lease 충돌에 HOLD만 적고 lease-wait 대기 명령이 없으면 WARN (차단 아님).
LEASE_HOLD_RE = re.compile(
    r"(lease|리스|잠금)[^\n]{0,80}(?<![0-9A-Za-z_])HOLD(?![0-9A-Za-z_])|"
    r"(?<![0-9A-Za-z_])HOLD(?![0-9A-Za-z_])[^\n]{0,80}(lease|리스|잠금)",
    re.I)
LEASE_WAIT_RE = re.compile(r"lease[-_ ]?wait", re.I)
# PASTE_GROK_* 브리프 전용 추가 검사 (add-only; DEVIN/CODEX/generic 검사 불변).
ENV_DENY_RE = re.compile(
    r"\.env\b|\.secrets\b|비밀\s*파일|env\s*(읽기|열람|접근)", re.I)
LIVE_CAP_RE = re.compile(
    r"(호출\s*상한|외부\s*모델\s*호출|live\s*call|최대\s*\d+\s*회)", re.I)
PARTIAL3_RE = re.compile(
    r"(?i)partial[^\n]{0,80}(3|세)\s*회|(3|세)\s*회[^\n]{0,80}partial")
TAKEOVER_LINE_RE = re.compile(r"(?i)grok_takeover[^\n]*true|true[^\n]*grok_takeover")
TAKEOVER_NEG_RE = re.compile(r"(?i)금지|hold|유지|않|못|don't|do\s*not|보관")
# VIBE_OPEN 동안 admin 로그인·로그아웃 차단 검사는 Acceptance 완료 조건이
# 아니다 — 브리프의 Acceptance 섹션에 그런 줄이 있으면 WARN (차단 아님).
# 렌즈(MRBD 600x600) 화면 파일 — 수정 허용에 있으면 lens_visual_check 증거 필수 (DEMO1-LENS-VISUAL-VERIFY).
LENS_ALLOW_RE = re.compile(r"(?i)assets[/\\]display[/\\]meta[/\\][\w.-]+\.(js|html|css)|meta[/\\](receiver\.js|index\.html)")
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
# --- add-only: devin20-w10 acceptance-contract warnings ---
# 디스패처 Test-DispatchAdmission(devin_dispatch.ps1:581-617)은 수정 허용 계열
# 마커 줄에서만 write scope 경로를 뽑는다. 비어 있고 read-only 선언도 없으면
# scope_unproven으로 BLOCK한다 — 아래 정규식은 그 추출 규칙을 그대로 따라간다.
SCOPE_MARKER_RE = re.compile(
    r"(?:^|[.。]\s*)(?:[-*]\s*)*"
    r"(수정\s*(?:허용|대상|범위)|허용\s*파일|pinned|allowed\s*files|source\s*files|"
    r"test\s*files|comment\s*files|write\s*scope)\s*[:(]",
    re.I)
PINNED_PATH_RE = re.compile(
    r"[A-Za-z0-9_:.\\/\-]+\.(?:java|py|ps1|psm1|js|ts|tsx|jsx|html|css|md|json|"
    r"ya?ml|kts?|sql|properties|xml|txt|cs|sh|bat)\b", re.I)
# devin_sub read_result(devin_sub.py:335-350)는 result.json acceptance[].check가
# 기대 문자열과 VERBATIM으로 같아야 PASS로 본다 — 브리프가 그 계약을 명시하지
# 않으면 DONE이어도 acc=UNKNOWN이 된다 (original-brief intake는 기대값이 고정).
VERBATIM_CONTRACT_RE = re.compile(
    r"(?is)(result\.json[^\n]{0,240}(?:verbatim|그대로)|"
    r"(?:verbatim|그대로)[^\n]{0,240}result\.json|"
    r"check[^\n]{0,60}verbatim|verbatim[^\n]{0,60}check)")
# 실행 가능한 검증 명령 — 이게 없으면 acceptance를 기계 검증할 수 없고
# verifies lane도 돌릴 명령이 없다 (최근 200런 verifies 사용 8건뿐).
RUNNABLE_VERIFY_RE = re.compile(
    r"(?im)(?:\bpython[\w.]*\b[ \t]+\S+|\bnode[ \t]+\S+\.(?:c?js|mjs)\b|\bpytest\b|"
    r"\bgradlew(?:\.bat)?\b[ \t]+[\w:.-]+|\bnpm[ \t]+(?:test|run)\b[ \t]*\S*|"
    r"\bnpx[ \t]+\S+|\bpwsh\b[ \t]+\S+|\bpowershell\b[ \t]+-[A-Za-z]|"
    r"\bcurl\b[ \t]+\S+)")
# --- add-only: CT05 fresh-context contract ---
# 이전 Devin 컨텍스트/작업자가 오염됐다고 주장하는 후속 브리프는
# replaces=<run id>와 context budget <=1200자를 담아야 한다.
# 오염 언급이 없는 브리프에는 이 검사를 만들지 않는다(통과 불변).
CONTEXT_POLLUTION_RE = re.compile(
    r"(?i)(?:context|컨텍스트|devin|worker|이전)[^\n]{0,50}(?:pollut|오염)|"
    r"(?:pollut|오염)[^\n]{0,50}(?:context|컨텍스트|devin|worker|이전)")
REPLACES_RE = re.compile(r"(?i)\breplaces\s*=\s*(\S+)")
RUN_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-/:]{2,}")
CONTEXT_BUDGET_RE = re.compile(
    r"(?i)(?:context|컨텍스트)[a-z가-힣_ \t-]{0,20}(?:budget|예산)"
    r"[^\d\n]{0,24}(\d{2,5})")
CONTEXT_BUDGET_MAX = 1200


def _brief_kind(name: str) -> str:
    """파일명 접두사로 브리프 종류 판정: PASTE_GROK_*/PASTE_DEVIN_*/PASTE_CODEX_*."""
    upper = (name or "").upper()
    for prefix, kind in BRIEF_PREFIX_KINDS:
        if upper.startswith(prefix):
            return kind
    return "generic"


def _takeover_flip_line(text: str) -> bool:
    """grok_takeover=true 지시 줄이 있는지 (부정·보관 표현이 같은 줄에 있으면 제외)."""
    for line in text.splitlines():
        if TAKEOVER_LINE_RE.search(line) and not TAKEOVER_NEG_RE.search(line):
            return True
    return False


def _vibe_open_enabled(cfg_path=None):
    """configs/vibe-open.yaml `enabled: true`일 때만 True — 없음/false면 False."""
    cfg = (Path(cfg_path) if cfg_path
           else Path(__file__).resolve().parent.parent / "configs" / "vibe-open.yaml")
    try:
        body = cfg.read_text(encoding="utf-8")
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
def _canonical_target(path: str) -> str:
    """Mirror ConvertTo-AwxCanonicalTargetPath (source_edit_lease_contract.ps1:186-195)."""
    parts = [p for p in path.replace("\\", "/").split("/") if p != "."]
    if not parts:
        return ""
    for part in parts:
        if (not part or part in ("..", ".git") or part.endswith((".", " "))
                or re.match(r"(?i)^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", part)):
            return ""
    return "/".join(parts).lower()


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _pinned_write_paths(text: str) -> set:
    """Mirror Get-PinnedFiles: canonical paths from scope-marker lines only."""
    root = str(_repo_root()).replace("/", "\\").rstrip("\\").lower() + "\\"
    out = set()
    for line in text.splitlines():
        marker = SCOPE_MARKER_RE.search(line)
        if not marker:
            continue
        body = line[marker.start(1):].split("금지")[0]
        for pm in PINNED_PATH_RE.finditer(body):
            raw = pm.group(0)
            if re.match(r"(?i)^[a-z]:", raw) or raw.startswith(("/", "\\")):
                full = os.path.normpath(os.path.abspath(raw)).replace("/", "\\").lower()
                if not full.startswith(root):
                    continue  # write-path-outside-repo: dispatcher throws; lint skips
                raw = full[len(root):]
            canon = _canonical_target(raw)
            if canon:
                out.add(canon)
    return out


def _parse_lease_time(text: str):
    try:
        body = str(text).strip().replace("Z", "+00:00")
        body = re.sub(r"(\.\d{1,6})\d+", r"\1", body)
        return datetime.datetime.fromisoformat(body)
    except ValueError:
        return None


def _lease_rows(locks_dir) -> list:
    """__patch_drop__/source-edit-locks/*.lock rows -> {topic, targets, status}.

    Mirrors Get-AwxSourceEditLeaseSummary: 'corrupt' when lease.json is missing
    or unreadable or yields no targets; else 'active'/'expired' on expiry. The
    dispatcher blocks write briefs on corrupt rows (lease_scope_unproven) and on
    ANY row with overlapping targetPaths (lease_scope_conflict) — expired rows
    still conflict (devin_dispatch.ps1:643-648)."""
    rows = []
    root = Path(locks_dir)
    if not root.is_dir():
        return rows
    try:
        locks = sorted(p for p in root.iterdir()
                       if p.name.lower().endswith(".lock"))
    except OSError:
        return [{"topic": "source-edit-locks", "targets": set(), "status": "corrupt"}]
    now = datetime.datetime.now(datetime.timezone.utc)
    for lock in locks:
        topic = lock.name[:-5]
        targets = set()
        status = "corrupt"
        try:
            if not lock.is_dir():
                rows.append({"topic": topic, "targets": targets, "status": status})
                continue
            doc = json.loads((lock / "lease.json").read_text(encoding="utf-8"))
            for item in doc.get("targetPaths") or []:
                canon = _canonical_target(item) if isinstance(item, str) else ""
                if canon:
                    targets.add(canon)
            digest = doc.get("targetManifestHash")
            if not targets and isinstance(digest, str) and re.fullmatch(r"(?i)[a-f0-9]{64}", digest):
                scope = root.parent / "source-edit-scopes" / (digest.lower() + ".json")
                if scope.is_file():
                    mdoc = json.loads(scope.read_text(encoding="utf-8"))
                    for item in mdoc.get("targets") or []:
                        if isinstance(item, dict) and isinstance(item.get("path"), str):
                            canon = _canonical_target(item["path"])
                            if canon:
                                targets.add(canon)
                    for item in mdoc.get("reservePaths") or []:
                        if isinstance(item, str):
                            canon = _canonical_target(item)
                            if canon:
                                targets.add(canon)
            expiry_text = doc.get("expiresAtUtc") or doc.get("expiresAt") or ""
            expires = _parse_lease_time(str(expiry_text)) if expiry_text else None
            if targets and expires is not None:
                status = "active" if expires > now else "expired"
        except (OSError, ValueError):
            status = "corrupt"
        rows.append({"topic": topic, "targets": targets, "status": status})
    return rows


def _paths_overlap(left: str, right: str) -> bool:
    """Mirror Test-AwxTargetPathOverlap (source_edit_lease_contract.ps1:197-203)."""
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


def _default_locks_dir(lease_dir=None) -> Path:
    if lease_dir:
        return Path(lease_dir)
    return _repo_root() / "__patch_drop__" / "source-edit-locks"


COMMAND_RE = re.compile(
    r"^(Set-Location|python|powershell|git|gradle|\.\\gradlew|npm|pip)\b",
    re.I,
)
SUGGEST = {
    "anti_stop_top": "맨 위에 [ANTI-STOP] 한 줄을 넣고, 읽고 멈추지 말라고 적으세요.",
    "anti_stop_bottom": "맨 끝에도 [ANTI-STOP] 한 줄을 넣으세요.",
    "set_location_first": "첫 명령은 Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src 로 두세요.",
    "one_line_goal": "\"한 줄 목표\" 칸에 이번 작업이 끝나면 뭐가 달라지는지 한 줄로 적으세요.",
    "allow_list": "수정 허용 칸에 고칠 파일 경로를 적으세요.",
    "deny_list": "변경 금지 또는 절대 금지 칸을 두세요.",
    "step_count": "G0, D0, WP0처럼 단계 번호를 10개 이하로 적으세요. 더 많으면 지시서를 나누세요.",
    "acceptance": "Acceptance 표를 넣고, 각 항목의 통과 조건을 적으세요.",
    "not_run": "안 돌린 항목은 NOT_RUN이라고 적고, NOT_RUN이 있으면 완료가 아니라고 적으세요.",
    "external_api_line": "보고 첫 줄을 `외부 API:` 로 시작하라고 적으세요.",
    "ledger": "ledger 경로를 data\\agent-handoff\\ 아래로 적으세요.",
    "unbounded_scope": "\"전체 개선\" 같은 말은 빼고, 고칠 파일 목록이 있는 좁은 목표로 다시 적으세요.",
    "forbid_push": "절대 금지에 push를 적으세요.",
    "forbid_commit": "절대 금지에 commit을 적으세요.",
    "forbid_full_test": "절대 금지에 전체 테스트 스위트를 적으세요.",
    "forbid_secrets": "절대 금지에 비밀값 출력·열람을 적으세요.",
    "forbid_chat_js": "절대 금지에 chat.js를 적으세요. 예외가 필요하면 파일과 줄 수를 한 줄로 한정하세요.",
    "forbid_env_access": "절대 금지에 .env·비밀 파일 열람을 적으세요. env 주입은 PC 측 스크립트가 합니다.",
    "live_call_cap": "공통 규칙에 라이브 호출 상한(외부 모델 호출 최대 N회)을 적으세요.",
    "partial3_exit": "같은 목표 PARTIAL/HOLD 3회 연속이면 종료하고 티켓으로 넘기는 규칙을 적으세요.",
    "lens_visual_evidence": "렌즈(meta/receiver.js·index.html·css) 수정 지시서는 Acceptance에 `node tools\\lens_visual_check\\lens_visual_check.cjs --serve-source` PASS + 600x600 PNG·results.json 경로를 넣고, 없으면 PARTIAL이라고 적으세요 (docs/agents-rules/DEMO1-LENS-VISUAL-VERIFY.md).",
    "fresh_context_replaces": "이전 Devin 컨텍스트 오염을 주장하는 후속 지시서는 대체하는 이전 런을 replaces=<run id>로 적으세요 (예: replaces=devin20-opt-20261125-w10).",
    "fresh_context_budget": "오염 컨텍스트 후속 지시서는 context budget을 1200자 이하로 적으세요 (예: context budget 1200).",
}


def _section_from(text: str, labels: tuple[str, ...]) -> str:
    indexes = [text.find(label) for label in labels if text.find(label) != -1]
    if not indexes:
        return ""
    return text[min(indexes):]


def _has_path(text: str) -> bool:
    return PATH_RE.search(text) is not None


def step_count(text: str) -> int:
    series: dict[str, set[int]] = {"G": set(), "D": set(), "WP": set()}
    for match in STEP_RE.finditer(text):
        series[match.group(1)].add(int(match.group(2)))
    counts = [len(values) for values in series.values() if values]
    return max(counts) if counts else 0


def _check(check_id: str, ok: bool, detail: str) -> dict:
    return {"id": check_id, "ok": bool(ok), "detail": detail}


def _fresh_context_run_id(text: str) -> str:
    """replaces=<run id> 마커의 실제 run id. 플레이스홀더·숫자 없는 값은 무효."""
    for match in REPLACES_RE.finditer(text):
        value = match.group(1).rstrip(".,;:)\"'")
        if RUN_ID_RE.fullmatch(value) and re.search(r"\d", value):
            return value
    return ""


def _fresh_context_budget(text: str):
    """브리프가 선언한 context budget 숫자들 중 최댓값 (없으면 None)."""
    nums = [int(m.group(1)) for m in CONTEXT_BUDGET_RE.finditer(text)]
    return max(nums) if nums else None


def lint_text(text: str, vibe_open_path=None, brief_name="", lease_dir=None) -> dict:
    """Return FIT plus missing items. text is the brief body.
    brief_name이 PASTE_GROK_* 접두사면 Grok 전용 추가 검사를 덧붙인다.
    lease_dir은 __patch_drop__/source-edit-locks 위치(기본: repo 루트 기준 자동)."""
    lines = text.splitlines()
    anti_indexes = [index for index, line in enumerate(lines) if "[ANTI-STOP]" in line]
    top_ok = any(index < 12 for index in anti_indexes)
    bottom_ok = len(anti_indexes) >= 2 and any(index >= max(0, len(lines) - 12) for index in anti_indexes)
    goal_at = text.find("한 줄 목표")
    before_goal = text if goal_at < 0 else text[:goal_at]
    commands = []
    for line in before_goal.splitlines():
        stripped = line.strip()
        if COMMAND_RE.match(stripped):
            commands.append(stripped)
    set_ok = bool(commands) and commands[0].lower().startswith("set-location")
    set_detail = commands[0][:160] if commands else "목표 앞에 명령이 없음"

    allow = _section_from(text, ("수정 허용", "변경 허용"))
    deny = _section_from(text, ("절대 금지", "변경 금지", "금지 목록"))
    # Keep the allow-list probe on the allow region only, before the deny header.
    allow_body = allow
    for label in ("절대 금지", "변경 금지", "금지 목록"):
        cut = allow_body.find(label)
        if cut != -1:
            allow_body = allow_body[:cut]
    steps = step_count(text)
    step_ok = 1 <= steps <= 10
    if steps > 10:
        step_detail = "단계 %s개 (10개 초과)" % steps
    elif steps == 0:
        step_detail = "단계 번호 없음"
    else:
        step_detail = "단계 %s개" % steps

    phrase = next((item for item in UNBOUNDED if item in text), "")
    unbounded_ok = not phrase or _has_path(allow_body)
    unbounded_detail = phrase if phrase and not unbounded_ok else ""

    checks = [
        _check("anti_stop_top", top_ok, "앞 12줄" if top_ok else "앞에 없음"),
        _check("anti_stop_bottom", bottom_ok, "끝 12줄" if bottom_ok else "끝에 없음"),
        _check("set_location_first", set_ok, set_detail),
        _check("one_line_goal", "한 줄 목표" in text, "한 줄 목표" if "한 줄 목표" in text else "없음"),
        _check("allow_list", "수정 허용" in text or "변경 허용" in text, "허용 목록" if allow else "없음"),
        _check("deny_list", bool(deny), "금지 목록" if deny else "없음"),
        _check("step_count", step_ok, step_detail),
        _check("acceptance", bool(re.search(r"(?i)acceptance", text)), "Acceptance" if re.search(r"(?i)acceptance", text) else "없음"),
        _check("not_run", "NOT_RUN" in text, "NOT_RUN" if "NOT_RUN" in text else "없음"),
        _check("external_api_line", "외부 API:" in text, "외부 API:" if "외부 API:" in text else "없음"),
        _check("ledger", "ledger:" in text.lower() or "agent-handoff" in text, "ledger" if "agent-handoff" in text or "ledger:" in text.lower() else "없음"),
        _check("unbounded_scope", unbounded_ok, unbounded_detail or "범위 문장 없음"),
        _check("forbid_push", bool(re.search(r"(?i)\bpush\b", deny)), "push" if re.search(r"(?i)\bpush\b", deny) else "금지 목록에 없음"),
        _check("forbid_commit", bool(re.search(r"(?i)\bcommit\b", deny)), "commit" if re.search(r"(?i)\bcommit\b", deny) else "금지 목록에 없음"),
        _check("forbid_full_test", bool(re.search(r"전체 테스트|:test\b|full suite", deny, re.I)), "전체 테스트" if re.search(r"전체 테스트|:test\b|full suite", deny, re.I) else "금지 목록에 없음"),
        _check("forbid_secrets", bool(re.search(r"비밀|secret", deny, re.I)), "비밀" if re.search(r"비밀|secret", deny, re.I) else "금지 목록에 없음"),
        _check("forbid_chat_js", bool(re.search(r"(?i)chat\.js", deny)), "chat.js" if re.search(r"(?i)chat\.js", deny) else "금지 목록에 없음"),
    ]
    # DEMO1-LENS-VISUAL-VERIFY (add-only): 렌즈 파일을 수정 허용에 둔 지시서는 실렌더 증거 단계 필수.
    if LENS_ALLOW_RE.search(allow_body):
        checks.append(_check("lens_visual_evidence", "lens_visual_check" in text,
                             "lens_visual_check" if "lens_visual_check" in text else "렌즈 수정 허용인데 실렌더 증거 단계 없음"))
    kind = _brief_kind(brief_name)
    if kind == "grok":
        checks.extend([
            _check("forbid_env_access",
                   bool(ENV_DENY_RE.search(deny)),
                   ".env/비밀 파일" if ENV_DENY_RE.search(deny) else "금지 목록에 없음"),
            _check("live_call_cap",
                   bool(LIVE_CAP_RE.search(text)),
                   "호출 상한" if LIVE_CAP_RE.search(text) else "없음"),
            _check("partial3_exit",
                   bool(PARTIAL3_RE.search(text)),
                   "PARTIAL 3회 종료" if PARTIAL3_RE.search(text) else "없음"),
        ])
    # CT05 fresh-context contract (add-only): 오염 주장 후속 브리프만 검사.
    if CONTEXT_POLLUTION_RE.search(text):
        run_id = _fresh_context_run_id(text)
        checks.append(_check(
            "fresh_context_replaces", bool(run_id),
            "replaces=%s" % run_id if run_id else "replaces=<run id> 없음"))
        budget = _fresh_context_budget(text)
        budget_ok = budget is not None and budget <= CONTEXT_BUDGET_MAX
        checks.append(_check(
            "fresh_context_budget", budget_ok,
            "context budget 없음" if budget is None
            else "context budget %d%s" % (budget, "" if budget_ok else " (>1200)")))
    for item in checks:
        if item["id"] == "step_count":
            item["count"] = steps
    missing = [item["id"] for item in checks if not item["ok"]]
    suggestions = [SUGGEST[item] for item in missing]
    warnings = []
    if LEASE_HOLD_RE.search(text) and not LEASE_WAIT_RE.search(text):
        warnings.append("LEASE_HOLD_WITHOUT_WAIT")
        suggestions.append(
            "lease 충돌 HOLD 대신 대기 명령을 적으세요: python -B scripts/"
            "codex_auto_unblock.py lease-wait --paths <files> --max-min auto "
            "--enqueue --task <task>")
    if _vibe_open_enabled(vibe_open_path) and admin_check_in_acceptance(text):
        warnings.append(ADMIN_CHECK_WARN)
        suggestions.append(ADMIN_CHECK_SUGGEST)
    if kind == "grok" and _takeover_flip_line(text):
        warnings.append("GROK_TAKEOVER_FLAG_FLIP")
        suggestions.append(
            "grok_takeover 전환은 사용자 HOLD — 브리프가 플래그를 켜라고 지시하면 안 됩니다.")
    # --- add-only: devin20-w10 acceptance-contract warnings ---
    # 200런 감사 근거: data/agent-handoff/devin20-opt-20261125/w10/audit.json
    if re.search(r"(?i)acceptance", text) and not VERBATIM_CONTRACT_RE.search(text):
        warnings.append("RESULT_JSON_VERBATIM_MISSING")
        suggestions.append(
            "Output contract에 명시하세요: result.json acceptance[].check 문자열을 "
            "브리프 Acceptance 항목과 VERBATIM(그대로) 같게 — 어긋나면 acc=UNKNOWN "
            "(devin_sub.py:335-350).")
    accept_region = _acceptance_region(text)
    has_items = bool(accept_region.strip()) or any(
        _ACCEPT_ITEM.match(line) for line in lines)
    if has_items and not RUNNABLE_VERIFY_RE.search(text):
        warnings.append("NO_RUNNABLE_VERIFY_COMMAND")
        suggestions.append(
            "Acceptance에 실행 가능한 검증 명령을 적으세요 (예: "
            "python -B -m unittest <파일> exits 0) — 명령이 없으면 verifies를 "
            "돌릴 수 없고 acc=UNKNOWN에 머뭅니다.")
    pinned = _pinned_write_paths(text)
    if pinned:
        rows = _lease_rows(_default_locks_dir(lease_dir))
        overlap = sorted({"%s(%s)" % (row["topic"], row["status"]) for row in rows
                          if any(_paths_overlap(p, t) for p in pinned
                                 for t in row["targets"])})
        if overlap:
            warnings.append("LEASE_SCOPE_OVERLAP")
            suggestions.append(
                "수정 허용 경로가 기존 소스 편집 리스와 겹칩니다: %s — 디스패처가 "
                "lease_scope_conflict로 BLOCK하므로 lease-wait 후 재제출하거나 "
                "경로를 좁히세요 (devin_dispatch.ps1:643-648)." % ", ".join(overlap[:5]))
        if any(row["status"] == "corrupt" for row in rows):
            warnings.append("LEASE_SCOPE_UNPROVEN")
            suggestions.append(
                "source-edit-locks에 손상된 리스 행이 있어 쓰기 브리프가 "
                "lease_scope_unproven으로 BLOCK됩니다 — 잠금 인벤토리를 먼저 정리하세요 "
                "(devin_dispatch.ps1:645).")
    by_id = {item["id"]: item for item in checks}
    if not by_id["unbounded_scope"]["ok"]:
        fit = "HANDOFF"
    elif not by_id["one_line_goal"]["ok"] and not by_id["allow_list"]["ok"]:
        fit = "HANDOFF"
    elif not missing:
        fit = "GOOD"
    else:
        fit = "SPLIT"
    return {
        "schema": SCHEMA,
        "briefKind": kind,
        "fit": fit,
        "stepCount": steps,
        "missing": missing,
        "suggestions": suggestions,
        "warnings": warnings,
        "checks": checks,
    }


def render_console(result: dict, source: str) -> str:
    lines = [
        "FIT %s" % result["fit"],
        "file: %s" % source,
        "steps: %s" % result["stepCount"],
        "missing: %s" % (", ".join(result["missing"]) or "(none)"),
        "warnings: %s" % (", ".join(result.get("warnings") or []) or "(none)"),
    ]
    for suggestion in result["suggestions"]:
        lines.append("suggest: %s" % suggestion)
    return "\n".join(lines)


def lint_path(path: Path, lease_dir=None) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    result = lint_text(text, brief_name=path.name, lease_dir=lease_dir)
    result["source"] = str(path)
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Lint a Devin PASTE brief for SWE-2 fit")
    parser.add_argument("brief", help="Path to the PASTE text file")
    parser.add_argument("--json", dest="json_path", default="")
    parser.add_argument("--md", dest="md_path", default="")
    parser.add_argument("--lease-dir", dest="lease_dir", default="",
                        help="Override __patch_drop__/source-edit-locks location")
    args = parser.parse_args(argv)
    path = Path(args.brief)
    if not path.is_file():
        print("missing file: %s" % path)
        return 1
    result = lint_path(path, lease_dir=args.lease_dir or None)
    print(render_console(result, str(path)))
    if args.json_path:
        out = Path(args.json_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.md_path:
        out = Path(args.md_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        body = ["# Brief lint", "", "- FIT: %s" % result["fit"], "- steps: %s" % result["stepCount"], ""]
        for suggestion in result["suggestions"]:
            body.append("- %s" % suggestion)
        if not result["suggestions"]:
            body.append("- (none)")
        out.write_text("\n".join(body) + "\n", encoding="utf-8")
    return {"GOOD": 0, "SPLIT": 2, "HANDOFF": 3}[result["fit"]]


if __name__ == "__main__":
    sys.exit(main())
