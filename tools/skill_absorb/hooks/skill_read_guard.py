# -*- coding: utf-8 -*-
"""PreToolUse(Bash): 스킬/브리프/룰 문서의 무제한 읽기(전문 덤프·150행 초과 조각)를 exit 2 로 차단.

출처: skill-read-guard.cjs — 원래는 부분 읽기 차단이 목적이었으나, 실전 24개 세션에서 rg/Select-String/head 까지
      막아 세션당 540KB+ 의 중복 전문 덤프를 강제하는 역효과가 관측됨(2026-11-25 w12 diet).
신정책: 대상 문서는 패턴 검색(rg/grep/findstr/Select-String/sls) 또는 150행 이하 경계 조각 읽기만 허용.
       무제한 전문 덤프(cat/type/Get-Content(-Raw)/gc/python -c read 계열)와 150행 초과 조각은 차단하고
       집계 컨텍스트는 CONTEXT_PACK.md 를 안내한다.
python -c 인라인(2026-11-27 w10): 출력 경계가 명확한 인라인 검사는 허용 — 행 수 집계(sum(1 for _ in f)/
       len(f.readlines())/len(read().splitlines())), 150행 이하 조각(islice(f,N)/islice(f,a,b) 의 b-a<=150,
       readlines()/splitlines()[:N]·[a:b] 의 b-a<=150, 단일 [N]/readline()). 나머지 -c 형태
       (bare .read(), 미슬라이스 readlines()/splitlines(), for/while/exec 루프, 인용 없는 -c 인자)는 모호→차단.
       인용부호 안 ; && || 는 명령 분할에서 제외해 -c 코드 안 세미콜론을 오분할하지 않는다.
대상: SKILL.md, skills/**/references/*.md, .agents/skills/**/*.md, PASTE_*.txt(브리프), AGENTS.md, docs/agents-rules/*.md, .codex/rules/*.md
메타 조회(wc/Measure-Object/Test-Path)는 토큰에 안 걸려 통과. 덤프 명령이 검색·슬라이스 필터로 파이프되면 출력이 경계되므로 통과.
기본 deny(SA_READ_GUARD_MODE=warn|off 로 완화), 우회 SA_READ_GUARD_DISABLE=1
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C

MAX_SLICE = 150
PARTIAL_RE = re.compile(
    r"(^|[\s|;&(`])(head|tail|sed|awk|less|more)([\s|;&)`]|$)"
    r"|-TotalCount\b|-Head\b|-Tail\b|-ReadCount\b|Select-Object\s+(-First|-Skip|-Last)\b|\|\s*select\s+(-first|-skip|-last)\b", re.I)
PY_C = r"\bpython[0-9.]*(?:\s+-[A-Za-z]+)*\s+-c\b"
DUMP_RE = re.compile(
    r"(^|[\s|;&(`])(cat|type|gc|Get-Content)([\s|;&)`]|$)"
    r"|" + PY_C + r"|\bperl\s+-[0-9A-Za-z]*p\b|\bnode\s+-e\b", re.I)
DUMP_SIMPLE_RE = re.compile(
    r"(^|[\s|;&(`])(cat|type|gc|Get-Content)([\s|;&)`]|$)"
    r"|\bperl\s+-[0-9A-Za-z]*p\b|\bnode\s+-e\b", re.I)
PY_C_RE = re.compile(PY_C, re.I)
PY_BARE_READ_RE = re.compile(r"\.read\s*\(\s*\)(?!\s*\.\s*splitlines)", re.I)
PY_META_RE = re.compile(
    r"\bsum\s*\(\s*1\s+for\s+\w+\s+in\b"
    r"|\blen\s*\([^;\n]*?\b(?:readlines|splitlines)\s*\(", re.I)
PY_UNSLICED_RE = re.compile(r"\b(?:readlines|splitlines)\s*\(\s*\)(?!\s*\[)", re.I)
PY_SLICE_RE = re.compile(
    r"\b(?:splitlines|readlines)\s*\(\s*\)\s*\[\s*(\d*)\s*:\s*(\d+)\s*\]"
    r"|\b(?:splitlines|readlines)\s*\(\s*\)\s*\[\s*(\d+)\s*\]"
    r"|\breadline\s*\(\s*\)", re.I)
PY_EMIT_RE = re.compile(
    r"\.read(?:_text|_bytes)?\s*\(|readlines?\s*\(|splitlines\s*\(|\bopen\s*\(|fileinput|codecs\.|pathlib\.|Path\(|sys\.stdin|\bfor\b|\bwhile\b|\bexec\b|\beval\b|\bprint\s*\(", re.I)
PY_UNSAFE_IO_RE = re.compile(
    r"\.read_text\s*\(|\.read_bytes\s*\(|\bfileinput\.|\bcodecs\.open\s*\(|\.read\s*\(\s*[^)\s]", re.I)
BOUND_RE = re.compile(
    r"\b(?:head|tail)\b[^|;&`]*?\s-n\s*\+?(\d+)"
    r"|\b(?:head|tail)\s+-(\d+)"
    r"|-(?:TotalCount|Head|Tail)\s+(\d+)"
    r"|\b(?:Select-Object|select)\b[^|;&`]*?-(?:First|Last)\s+(\d+)"
    r"|\bsed\b[^|;&`]*?-n\s*['\"]?(\d+)\s*,\s*(\d+)\s*p"
    r"|\bawk\b[^|;&`]*?\bNR\s*<\s*=?\s*(\d+)", re.I)
FILTER_PIPE_RE = re.compile(
    r"\|\s*(?:grep|rg|egrep|findstr|Select-String|sls|select|Select-Object|head|tail|sed|awk|wc|Measure-Object|measure)\b", re.I)
BARE_HEADTAIL_RE = re.compile(r"\b(?:head|tail)\b(?=\s+(?![-|/&]))", re.I)
DOC_PATH_RE = re.compile(
    r"[^\s'\"`|;&()<>]*(SKILL\.md"
    r"|[\\/]references[\\/][^\s'\"`|;&()<>]*\.md"
    r"|[\\/]\.agents[\\/]skills[\\/][^\s'\"`|;&()<>]*\.md"
    r"|PASTE_[A-Za-z0-9_\-]+\.txt"
    r"|(?<![\w.\-])AGENTS(?:\.override)?\.md"
    r"|[\\/]agents-rules[\\/][^\s'\"`|;&()<>]*\.md"
    r"|[\\/]\.codex[\\/]rules[\\/][^\s'\"`|;&()<>]*\.md)", re.I)


def _max_slice(command):
    """요청한 조각의 최대 행 수. 경계를 못 찾으면 None."""
    out = []
    for m in BOUND_RE.finditer(command):
        if m.group(5) and m.group(6):
            out.append(int(m.group(6)) - int(m.group(5)) + 1)
        else:
            out.append(max(int(g) for g in m.groups() if g))
    if not out and BARE_HEADTAIL_RE.search(command):
        out.append(10)
    return max(out) if out else None


def _segments(command):
    """;,&&,|| 로 분할하되 인용부호('' "") 안쪽은 나누지 않는다 — python -c "a;b" 오분할 방지."""
    out, buf, q = [], [], None
    i, n = 0, len(command)
    while i < n:
        ch = command[i]
        if q:
            buf.append(ch)
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
            buf.append(ch)
        elif ch == ";":
            out.append("".join(buf)); buf = []
        elif ch in "&|" and i + 1 < n and command[i + 1] == ch:
            out.append("".join(buf)); buf = []; i += 1
        else:
            buf.append(ch)
        i += 1
    out.append("".join(buf))
    return out


def _c_arg(tail):
    """`python -c` 직후 인라인 코드 문자열. 미인용·미종결 인용이면 None(모호→차단)."""
    t = tail.lstrip()
    if not t or t[0] not in "\"'":
        return None
    end = t.find(t[0], 1)
    return None if end < 0 else t[1:end]


def _split_top_args(arg_blob: str) -> list[str]:
    args, cur, depth, q = [], [], 0, None
    for ch in arg_blob:
        if q:
            cur.append(ch)
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
            cur.append(ch)
        elif ch in "([{":
            depth += 1
            cur.append(ch)
        elif ch in ")]}":
            depth = max(0, depth - 1)
            cur.append(ch)
        elif ch == "," and depth == 0:
            args.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if cur or args:
        args.append("".join(cur).strip())
    return args


def _islice_bounds(code: str) -> tuple[list[int], bool]:
    """Extract proven bounds from islice(seq, stop) / islice(seq, start, stop[, step]).
    Returns (bounds, has_unbounded_islice)."""
    bounds: list[int] = []
    idx = 0
    for m in re.finditer(r"\bislice\s*\(", code, re.I):
        if m.start() < idx:
            continue
        depth, i = 1, m.end()
        while i < len(code) and depth > 0:
            if code[i] == "(":
                depth += 1
            elif code[i] == ")":
                depth -= 1
            i += 1
        if depth != 0:
            return ([], True)
        idx = i
        args = _split_top_args(code[m.end(): i - 1])
        if len(args) == 2:
            if not args[1].isdigit():
                return ([], True)
            bounds.append(int(args[1]))
        elif len(args) in (3, 4):
            start_s, stop_s = args[1], args[2]
            if not stop_s.isdigit():
                return ([], True)
            if start_s == "None":
                start_n = 0
            elif start_s.isdigit():
                start_n = int(start_s)
            else:
                return ([], True)
            bounds.append(max(0, int(stop_s) - start_n))
        else:
            return ([], True)
    return (bounds, False)


def _py_slice_bound(code):
    """인라인 코드 조각의 최대 출력 행 수. 경계를 못 찾거나 모호/무제한이면 None."""
    out, bad_islice = _islice_bounds(code)
    if bad_islice:
        return None
    for m in PY_SLICE_RE.finditer(code):
        if m.group(2) is not None:    # [a:b] → b-a
            out.append(int(m.group(2)) - int(m.group(1) or 0))
        else:                           # [N] 단일 인덱스 / readline() → 1행
            out.append(1)
    return max(out) if out else None


_SAFE_META_STRIP_RE = re.compile(
    r"\bsum\s*\(\s*1\s+for\s+\w+\s+in\s+(?:open\s*\([^)]*\)|[^;\n)]+)\s*\)"
    r"|\blen\s*\([^;\n]*?\b(?:readlines|splitlines)\s*\([^)]*\)\s*\)", re.I)


def _stmt_safe(stmt):
    """-c 코드 한 문장의 출력 경계: strict allowlist (메타 집계·150행 이하 증명 조각·비-IO)."""
    if PY_BARE_READ_RE.search(stmt) or PY_UNSAFE_IO_RE.search(stmt):
        return False
    b = _py_slice_bound(stmt)
    if b is not None and b > MAX_SLICE:
        return False
    rest = _SAFE_META_STRIP_RE.sub("", stmt)
    if PY_UNSLICED_RE.search(rest):
        return False
    if b is not None:
        return True
    if PY_META_RE.search(stmt) and not re.search(
        r"\b(?:read_text|read_bytes|open|fileinput|codecs|readlines|splitlines)\b", rest, re.I
    ):
        return True
    if re.search(r"\b(?:read_text|read_bytes|open|fileinput|codecs|readlines|splitlines)\b", rest, re.I):
        return False
    return not PY_EMIT_RE.search(rest)


_SAFE_OPEN_ASSIGN_RE = re.compile(r"^\s*[A-Za-z_]\w*\s*=\s*open\s*\([^;\n]+\)\s*$", re.I)


def _seg_bounded_c(seg):
    """seg 안 모든 python -c 코드가 경계 확인되면 True, 하나라도 모호/초과면 False. -c 없으면 None."""
    hits = list(PY_C_RE.finditer(seg))
    if not hits:
        return None
    for h in hits:
        code = _c_arg(seg[h.end():])
        if code is None:
            return False
        stmts = [s for s in re.split(r"[;\n]", code) if s.strip()]
        if not stmts:
            return False
        has_bound = any((_py_slice_bound(s) is not None and _py_slice_bound(s) <= MAX_SLICE) or PY_META_RE.search(s) for s in stmts)
        for s in stmts:
            if _SAFE_OPEN_ASSIGN_RE.fullmatch(s) and has_bound:
                continue
            if not _stmt_safe(s):
                return False
    return True


def _seg_dump(seg):
    """필터 없이 문서를 무제한 출력하는 구간이면 True. 구간 자체 경계(<=150행)는 면제."""
    if not DUMP_RE.search(seg) or FILTER_PIPE_RE.search(seg):
        return False
    bound = _max_slice(seg)
    if bound is not None and bound <= MAX_SLICE:
        return False
    if DUMP_SIMPLE_RE.search(seg):
        return True
    return _seg_bounded_c(seg) is not True


def _unbounded_dump(command):
    """필터 파이프 없는 전문 덤프 구간이 하나라도 있으면 True."""
    return any(_seg_dump(seg) for seg in _segments(command))


def check(command, cwd=None):
    if not command:
        return None
    command = ";".join(C.rg_pattern_view(seg) for seg in _segments(command))
    m = DOC_PATH_RE.search(command)
    if not m:
        return None
    raw = m.group(0)
    if _unbounded_dump(command):
        return raw.replace("\\", "/")
    bound = _max_slice(command)
    if bound is not None and bound > MAX_SLICE:
        return raw.replace("\\", "/")
    if bound is None and PARTIAL_RE.search(command):
        return raw.replace("\\", "/")
    return None


def main():
    if os.environ.get("SA_READ_GUARD_DISABLE") == "1":
        return
    md = C.mode("read_guard", "deny")
    if md == "off":
        return
    ev = C.read_event()
    if C.tool_name(ev) not in ("Bash", "shell", "exec_command", "local_shell"):
        return
    hit = check(str(C.tool_input(ev).get("command") or ""), ev.get("cwd"))
    if not hit:
        return
    msg = ("[skill-read-guard] 스킬/브리프/룰 문서 무제한 읽기 차단: %s. "
           "대신 1) 패턴 검색 rg|Select-String -Path <path> -Pattern <re> 2) 150행 이하 경계 읽기 "
           "(Get-Content -TotalCount 150 / Select-Object -First 150 / head -n 150 / sed -n 'a,bp'; 다음 조각은 -Skip) "
           "3) 경계 명확한 python -c 인라인(행수 sum(1 for _ in open(f))·150행 이하 조각 readlines()/splitlines()[:N], islice) "
           "4) 집계 브리프는 CONTEXT_PACK.md 우선 사용. 무제한 덤프(cat/Get-Content -Raw/한계 없는 Get-Content/bare .read())와 150행 초과 조각은 금지. "
           "메타 조회(wc/Measure-Object/Test-Path)는 허용." % hit)
    if md == "deny":
        C.emit_deny("[skill-read-guard] Unbounded document read: %s. "
                    "Use rg/Select-String search or a <=150-line bounded slice." % ascii(hit))
    else:
        C.emit_context("PreToolUse", msg)


if __name__ == "__main__":
    C.run_main(main)
