#!/usr/bin/env python3
"""Codex 세션 "스크립트화 후보" 채굴기 (읽기 전용, 스트리밍).

~/.codex/sessions 의 rollout-*.jsonl 을 한 줄씩 읽어, 같은 턴 안에서 연속으로
손 실행되는 명령 모양(shape) 묶음(2~6-gram)을 세고, 여러 세션에서 반복된 묶음만
점수를 매겨 bat/ps1/py 로 만들 가치가 있는 후보를 뽑는다.

사용:
    python -B scripts/codex_scriptize_mine.py
        [--sessions-dir PATH]   (기본 ~/.codex/sessions)
        [--days N]              (기본 7; 파일명 날짜 창)
        [--max-files N]         (기본 250; 최신순)
        [--max-mb-per-file N]   (기본 0=무제한, 그래도 스트리밍)
        [--cwd-filter STR]      (기본 AbandonWare\\demo-1; 빈 문자열이면 전부 포함)
        [--min-sessions N]      (기본 2)
        [--min-count N]         (기본 3)
        [--out-dir PATH]        (기본 <repo>/var/codex-assist-scriptize)
        [--json-out PATH]       (지정 시 그 경로로; .md 는 같은 이름으로)

절대 저장하지 않는 것: 세션 원문, 명령 출력, 사용자 메시지 본문.
명령은 정규화된 "모양"과 마스킹된 160자 이하 예시 1개만 남긴다.
"""
from __future__ import annotations

import argparse
import bisect
import io
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))
try:  # git_staged_guard 의 비밀 패턴 재사용 (import 실패 시에도 동작)
    from git_staged_guard import PATTERNS as SECRET_PATTERNS
except Exception:  # pragma: no cover
    SECRET_PATTERNS = ()

# --- 파일 선택 ---------------------------------------------------------------
FILENAME_DATE = re.compile(r"rollout-(\d{4})-(\d{2})-(\d{2})T")
UUID_IN_NAME = re.compile(
    r"([0-9a-fA-F]{8})-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def file_date(path: Path):
    m = FILENAME_DATE.search(path.name)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def iter_rollout_files(sessions_dir: Path, days: int, max_files: int):
    today = date.today()
    lo, hi = today - timedelta(days=days - 1), today + timedelta(days=1)
    out = []
    for p in sessions_dir.rglob("rollout-*.jsonl"):
        d = file_date(p)
        if d is not None and lo <= d <= hi:
            out.append(p)
    out.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return out[:max_files]


def session_id8(path: Path) -> str:
    m = UUID_IN_NAME.search(path.stem)
    return m.group(1)[:8] if m else path.stem[:8]


# --- JS 입력에서 exec_command cmd 추출 ----------------------------------------
EXEC_CMD_RE = re.compile(
    r"exec_command\s*\(\s*\{(?:[^{}]|\{[^{}]*\}){0,800}?"
    r"cmd\s*:\s*('(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`)",
    re.DOTALL,
)
EXEC_CALLSITE_RE = re.compile(r"(?<![\w$])(?:tools\.)?exec_command\s*\(")
TOOL_USE_RE = re.compile(r"tools\.([A-Za-z_]\w*)\s*\(")
# cmd 가 문자열 리터럴이 아닌 간접 호출(배열/변수/스프레드 경유)
INDIRECT_EXEC_RE = re.compile(
    r"(?<![\w$])(?:tools\.)?exec_command\s*\(\s*(?:"
    r"\{[^{}]{0,800}?\bcmd\s*[,}]"
    r"|\{[^{}]{0,800}?\bcmd\s*:\s*(?![\"'`])"
    r"|\{\s*\.\.\."
    r"|[\[A-Za-z_$]"
    r")"
)


def js_unescape(lit: str) -> str:
    """JS 문자열 리터럴(따옴표 포함)을 실제 문자열로 푼다."""
    if not lit:
        return ""
    body = lit[1:-1] if lit[0] in "\"'`" and lit[-1] == lit[0] else lit

    def rep(m):
        esc = m.group(1)
        table = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "'": "'", "`": "`", "\\": "\\", "/": "/"}
        if esc in table:
            return table[esc]
        if esc.startswith("u") and len(esc) == 5:
            try:
                return chr(int(esc[1:], 16))
            except ValueError:
                return "\\" + esc
        return esc  # 알 수 없는 이스케이프는 문자 그대로

    return re.sub(r"\\(u[0-9a-fA-F]{4}|.)", rep, body)


# --- JS 구조 파서 보조 (문자열/브래킷 균형) --------------------------------------
def _js_string_end(text: str, i: int) -> int:
    """text[i] 가 ' " ` 이면 닫는 따옴표 다음 인덱스. 이스케이프·${} 처리."""
    q = text[i]
    j = i + 1
    n = len(text)
    while j < n:
        c = text[j]
        if c == "\\":
            j += 2
            continue
        if q == "`" and c == "$" and j + 1 < n and text[j + 1] == "{":
            e = _match_bracket(text, j + 1)
            if e is None:
                return n
            j = e + 1
            continue
        if c == q:
            return j + 1
        j += 1
    return n


def _match_bracket(text: str, i: int):
    """text[i] 가 [ { ( 이면 짝이 되는 닫힘 인덱스. 문자열·주석 건너뜀."""
    close = {"[": "]", "{": "}", "(": ")"}[text[i]]
    open_ch = text[i]
    depth = 0
    j = i
    n = len(text)
    while j < n:
        c = text[j]
        if c in "'\"`":
            j = _js_string_end(text, j)
            continue
        if c == "/" and j + 1 < n:
            if text[j + 1] == "/":
                k = text.find("\n", j + 2)
                j = n if k < 0 else k + 1
                continue
            if text[j + 1] == "*":
                k = text.find("*/", j + 2)
                j = n if k < 0 else k + 2
                continue
        if c == open_ch:
            depth += 1
        elif c == close:
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return None


def _string_spans(text: str):
    """모든 JS 문자열 리터럴의 (start,end) 목록."""
    spans = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] in "'\"`":
            e = _js_string_end(text, i)
            spans.append((i, e))
            i = e
            continue
        i += 1
    return spans


def _skipped_spans(text: str):
    """문자열 + // /* */ 주석 span 목록(정렬됨)."""
    spans = _string_spans(text)
    out = list(spans)
    pos = 0
    n = len(text)
    for s, e in spans:
        for mm in re.finditer(r"//[^\n]*|/\*.*?\*/", text[pos:s], re.DOTALL):
            out.append((pos + mm.start(), pos + mm.end()))
        pos = e
    for mm in re.finditer(r"//[^\n]*|/\*.*?\*/", text[pos:n], re.DOTALL):
        out.append((pos + mm.start(), pos + mm.end()))
    return sorted(out)


def _in_skip(skip, pos: int) -> bool:
    """skip=(starts, spans) 에 pos 가 문자열/주석 내부인지."""
    starts, spans = skip
    i = bisect.bisect_right(starts, pos) - 1
    return i >= 0 and spans[i][0] <= pos < spans[i][1]


def _make_skip(text: str):
    spans = _skipped_spans(text)
    return ([s for s, _e in spans], spans)


def _rev_bracket(text: str, j: int, skip):
    """text[j] 가 ] } ) 이면 대응 여는 브래킷 위치(문자열/주석 건너뜀)."""
    starts, spans = skip
    need = {']': '[', '}': '{', ')': '('}[text[j]]
    depth = 0
    i = j
    while i >= 0:
        k = bisect.bisect_right(starts, i) - 1
        if k >= 0 and spans[k][0] <= i < spans[k][1]:
            i = spans[k][0] - 1
            continue
        c = text[i]
        if c in "]})":
            depth += 1
        elif c in "[{(":
            depth -= 1
            if depth == 0 and c == need:
                return i
        i -= 1
    return None


def _top_level_spans(text: str):
    """리터럴 본문을 top-level 콤마로 나눠 (start,end) 목록 반환."""
    spans = []
    stack = []
    pairs = {')': '(', ']': '[', '}': '{'}
    start = 0
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in "'\"`":
            i = _js_string_end(text, i)
            continue
        if c == "/" and i + 1 < n:
            if text[i + 1] == "/":
                k = text.find("\n", i + 2)
                i = n if k < 0 else k + 1
                continue
            if text[i + 1] == "*":
                k = text.find("*/", i + 2)
                i = n if k < 0 else k + 2
                continue
        if c in "[{(":
            stack.append(c)
        elif c in ")]}":
            if stack and stack[-1] == pairs[c]:
                stack.pop()
        elif c == "," and not stack:
            spans.append((start, i))
            start = i + 1
        i += 1
    last = text[start:]
    if last.strip():
        lead = len(last) - len(last.lstrip())
        trail = len(last) - len(last.rstrip())
        spans.append((start + lead, start + len(last) - trail))
    return spans


def _as_js_string(s: str):
    """s 전체가 JS 문자열 리터럴이면 디코딩 값, 아니면 None."""
    t = s.strip()
    if t and t[0] in "'\"`" and _js_string_end(t, 0) == len(t):
        return js_unescape(t)
    return None


_IDENT_RE = re.compile(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*")
_LIT_RE = r"(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)"


def _const_table(text: str, skip):
    """const/let/var NAME = <문자열 리터럴> → name:(pos, cmdstr)."""
    out = {}
    rx = re.compile(
        r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*" + _LIT_RE + r"(?=\s*;|\s*$|\n)",
        re.DOTALL)
    for mm in rx.finditer(text):
        if _in_skip(skip, mm.start()):
            continue
        out[mm.group(1)] = (mm.start(2), js_unescape(mm.group(2)))
    return out


def _resolve_ident(name: str, consts: dict, obj_consts):
    if name in consts:
        return consts[name]
    if obj_consts and name in obj_consts:
        return obj_consts[name]
    return None


def _cmd_from_props(inner: str, consts: dict, obj_consts, base: int):
    """객체 리터럴 본문(inner, base=절대위치)에서 cmd 프로퍼티 → (pos, cmdstr)|None."""
    for s, e in _top_level_spans(inner):
        raw = inner[s:e]
        prop = raw.strip()
        if not prop or prop.startswith("..."):
            continue
        pstart = base + s + (len(raw) - len(raw.lstrip()))
        m = re.match(r"cmd\s*:\s*" + _LIT_RE, prop)
        if m:
            lit = m.group(1)
            return pstart + prop.find(lit), js_unescape(lit)
        m = re.match(r"cmd\s*:\s*([A-Za-z_$][\w$]*)", prop)
        if m:
            r = _resolve_ident(m.group(1), consts, obj_consts)
            if r:
                return r
            continue
        if re.match(r"cmd\s*$", prop) and "cmd" in consts:
            return consts["cmd"]
    return None


def _obj_table(text: str, consts: dict, skip):
    """const NAME = { ...cmd: lit... } → name:(pos, cmdstr)."""
    out = {}
    for mm in re.finditer(r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*\{", text):
        if _in_skip(skip, mm.start()):
            continue
        e = _match_bracket(text, mm.end() - 1)
        if e is None:
            continue
        r = _cmd_from_props(text[mm.end():e], consts, None, mm.end())
        if r:
            out[mm.group(1)] = r
    return out


def _array_assignments(text: str, name: str, skip):
    """NAME = [ ... ] 할당의 (b='[', e=']') 목록."""
    rx = re.compile(r"(?<![\w$.])(?:const\s+|let\s+|var\s+)?" + re.escape(name) + r"\s*=\s*\[")
    out = []
    for mm in rx.finditer(text):
        if _in_skip(skip, mm.start()):
            continue
        b = mm.end() - 1
        e = _match_bracket(text, b)
        if e is not None:
            out.append((b, e))
    return out


def _cmds_from_elem(el: str, consts: dict, obj_consts, base: int, text: str = ""):
    """배열 원소 하나에서 cmd 후보 (pos, cmdstr) 목록."""
    out = []
    t = el.strip()
    if not t:
        return out
    lead = len(el) - len(el.lstrip())
    if t[0] == "[":
        e = _match_bracket(t, 0)
        if e == len(t) - 1:
            inner = t[1:-1]
            for idx, (s, e2) in enumerate(_top_level_spans(inner)):
                if idx == 0:
                    continue  # 첫 원소는 label 위치
                sub = inner[s:e2]
                v = _as_js_string(sub)
                if v is not None:
                    slead = len(sub) - len(sub.lstrip())
                    out.append((base + lead + 1 + s + slead, v))
                    continue
                ident = sub.strip()
                if re.fullmatch(r"[A-Za-z_$][\w$]*", ident):
                    r = _resolve_ident(ident, consts, obj_consts)
                    if r:
                        out.append(r)
        return out
    if t[0] == "{":
        e = _match_bracket(t, 0)
        if e == len(t) - 1:
            r = _cmd_from_props(t[1:-1], consts, obj_consts, base + lead + 1)
            if r:
                out.append(r)
        return out
    v = _as_js_string(t)
    if v is not None:
        out.append((base + lead, v))
        return out
    if re.fullmatch(r"[A-Za-z_$][\w$]*", t):
        r = _resolve_ident(t, consts, obj_consts)
        if r:
            out.append(r)
    return out


def _iter_exec_calls(text: str, skip):
    """exec_command 호출 사이트 → (call_pos, kind, inner_base, inner)."""
    for mm in EXEC_CALLSITE_RE.finditer(text):
        if _in_skip(skip, mm.start()):
            continue
        i = mm.end()
        while i < len(text) and text[i] in " \t\r\n":
            i += 1
        if i >= len(text):
            continue
        c = text[i]
        if c == "{":
            e = _match_bracket(text, i)
            if e is not None:
                yield mm.start(), "obj", i + 1, text[i + 1:e]
        elif c in "([":
            e = _match_bracket(text, i)
            if e is not None:
                yield mm.start(), "expr", i, text[i:e + 1]
        else:
            j = i
            while j < len(text) and (text[j].isalnum() or text[j] in "_$.["):
                j += 1
            while j < len(text) and text[j] == "]":
                j += 1
            yield mm.start(), "expr", i, text[i:j]


def _cmds_from_call(call_pos, kind, s, inner, consts, obj_consts, covered, in_shadow, text, skip):
    """exec_command 인자 하나에서 간접 cmd 후보 (pos, cmdstr) 목록."""
    out = []
    if kind == "obj":
        has_cmd = False
        spreads = []
        for ps, pe in _top_level_spans(inner):
            raw = inner[ps:pe]
            prop = raw.strip()
            if not prop:
                continue
            pstart = s + ps + (len(raw) - len(raw.lstrip()))
            if prop.startswith("..."):
                spreads.append(prop)
                continue
            lm = re.match(r"cmd\s*:\s*" + _LIT_RE, prop)
            if lm:
                has_cmd = True
                lit = lm.group(1)
                a1 = pstart + prop.find(lit)
                a2 = a1 + len(lit)
                if not any(a1 < ce and cs < a2 for cs, ce in covered):
                    out.append((a1, js_unescape(lit)))
                continue
            im = re.match(r"cmd\s*:\s*([A-Za-z_$][\w$]*)", prop)
            if im:
                has_cmd = True
                if not in_shadow:
                    r = _resolve_ident(im.group(1), consts, obj_consts)
                    if r:
                        out.append(r)
                continue
            if re.match(r"cmd\s*$", prop):
                has_cmd = True
                if not in_shadow and "cmd" in consts:
                    out.append(consts["cmd"])
        if not has_cmd and not in_shadow:
            for sp in spreads:
                nm = sp[3:].strip().split(".")[0].strip()
                r = _resolve_ident(nm, consts, obj_consts)
                if r:
                    out.append(r)
        return out
    t = inner.strip()
    while t.startswith("("):
        e2 = _match_bracket(t, 0)
        if e2 == len(t) - 1:
            t = t[1:-1].strip()
        else:
            break
    if not in_shadow and t.startswith("["):
        e2 = _match_bracket(t, 0)
        if e2 == len(t) - 1:
            out.extend(_cmds_from_elem(t, consts, obj_consts, s, text))
            return out
    if not in_shadow and re.fullmatch(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*", t):
        r = _resolve_ident(t.split(".")[0], consts, obj_consts)
        if r:
            out.append(r)
            return out
        for am in _array_assignments(text, t, skip):
            body = text[am[0] + 1:am[1]]
            for ps, pe in _top_level_spans(body):
                out.extend(_cmds_from_elem(body[ps:pe], consts, obj_consts,
                                            am[0] + 1 + ps, text))
        return out
    m3 = re.fullmatch(r"([A-Za-z_$][\w$]*)\[(\d+)\]", t)
    if m3:
        idx = int(m3.group(2))
        for am in _array_assignments(text, m3.group(1), skip):
            body = text[am[0] + 1:am[1]]
            subs = _top_level_spans(body)
            if idx < len(subs):
                s2, e2 = subs[idx]
                out.extend(_cmds_from_elem(body[s2:e2], consts, obj_consts,
                                            am[0] + 1 + s2, text))
    return out


def _exec_sites(text: str, skip):
    """exec_command 를 실행 인자로 쓰는 사이트 → (zones, array_spans)."""
    zones = []
    arrays = []
    map_rx = re.compile(
        r"(?:([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)\s*)?\.\s*"
        r"(?:map|forEach|flatMap)\s*\(")
    for mm in map_rx.finditer(text):
        if _in_skip(skip, mm.start()):
            continue
        p = mm.end() - 1
        e = _match_bracket(text, p)
        if e is None or "exec_command" not in text[p:e]:
            continue
        zones.append((p, e))
        name = mm.group(1)
        if name:
            for am in _array_assignments(text, name, skip):
                arrays.append((am[0], am[1]))
        else:
            k = mm.start() - 1
            while k >= 0 and text[k] in " \t\n":
                k -= 1
            if k >= 0 and text[k] == "]":
                bs = _rev_bracket(text, k, skip)
                if bs is not None:
                    arrays.append((bs, k))
    for mm in re.finditer(r"\bfor\s*(?:await\s*)?\([^)]*?\bof\s+", text):
        if _in_skip(skip, mm.start()):
            continue
        rest = mm.end()
        nm = re.match(r"(?:Object\.(?:entries|keys|values)\(\s*)?([A-Za-z_$][\w$]*)", text[rest:])
        if nm:
            name = nm.group(1)
            k = text.find("{", rest + nm.end(), rest + nm.end() + 500)
            if k < 0:
                continue
            e = _match_bracket(text, k)
            if e is None or "exec_command" not in text[k:e]:
                continue
            zones.append((k, e))
            for am in _array_assignments(text, name, skip):
                arrays.append((am[0], am[1]))
            continue
        if rest < len(text) and text[rest] == "[":
            arr_b = rest
            arr_e = _match_bracket(text, rest)
            if arr_e is None:
                continue
            k = text.find(")", arr_e, arr_e + 300)
            if k < 0:
                continue
            k2 = text.find("{", k, k + 300)
            if k2 < 0:
                continue
            e2 = _match_bracket(text, k2)
            if e2 is None or "exec_command" not in text[k2:e2]:
                continue
            zones.append((k2, e2))
            arrays.append((arr_b, arr_e))
    return zones, arrays


def extract_cmds_from_input(input_text: str):
    """exec JS 입력에서 모든 exec_command cmd 값을 순서대로 반환.

    리터럴 cmd:"..." 호출 외에 {cmd,}/{cmd:var}/exec_command(x)·배열(map/for-of)·
    const 변수·{...spread} 경유의 간접 호출도 같은 입력 안에서 해석한다.
    """
    text = input_text or ""
    found = []
    covered = []
    for m in EXEC_CMD_RE.finditer(text):
        covered.append(m.span(1))
        found.append((m.start(1), js_unescape(m.group(1))))
    if INDIRECT_EXEC_RE.search(text):
        skip = _make_skip(text)
        consts = _const_table(text, skip)
        obj_consts = _obj_table(text, consts, skip)
        zones, arrays = _exec_sites(text, skip)
        for call_pos, kind, s, inner in _iter_exec_calls(text, skip):
            in_shadow = any(zs <= call_pos < ze for zs, ze in zones)
            found.extend(_cmds_from_call(call_pos, kind, s, inner, consts,
                                         obj_consts, covered, in_shadow, text, skip))
        for b, e in arrays:
            body = text[b + 1:e]
            base = b + 1
            for ps, pe in _top_level_spans(body):
                found.extend(_cmds_from_elem(body[ps:pe], consts, obj_consts,
                                              base + ps, text))
    found.sort(key=lambda t: t[0])
    return [c for _p, c in found]


def split_statements(cmd: str):
    """하나의 cmd 문자열 안의 연속 구문을 분리한다(따옴표 안 ; && 줄바꿈 보호)."""
    parts, cur = [], []
    squote = dquote = False
    i, n = 0, len(cmd)
    while i < n:
        ch = cmd[i]
        if dquote:
            cur.append(ch)
            if ch == '"':
                dquote = False
        elif squote:
            cur.append(ch)
            if ch == "'":
                squote = False
        elif ch == '"':
            dquote = True
            cur.append(ch)
        elif ch == "'":
            squote = True
            cur.append(ch)
        elif ch in "\n" or ch == ";" or (ch == "&" and i + 1 < n and cmd[i + 1] == "&"):
            s = "".join(cur).strip()
            if s:
                parts.append(s)
            cur = []
            if ch == "&":
                i += 1
        else:
            cur.append(ch)
        i += 1
    s = "".join(cur).strip()
    if s:
        parts.append(s)
    return parts


# --- 마스킹 -------------------------------------------------------------------
ENV_SECRET_RE = re.compile(
    r"(\$env:\w*(?:KEY|TOKEN|SECRET|PASSWORD|PWD|CREDENTIAL|API)\w*"
    r"\s*=\s*)(\"[^\"\n]*\"|'[^'\n]*'|\S+)",
    re.IGNORECASE,
)
ASSIGN_SECRET_RE = re.compile(
    r"(?i)\b(api[-_]?key|client[-_]?secret|owner[-_]?token|access[-_]?token|password|authorization)"
    r"(\s*[:=]\s*)(\"[^\"\n]*\"|'[^'\n]*'|\S{8,})"
)
_HOME = os.path.expanduser("~")
_HOME_BASE = os.path.basename(_HOME)


def mask_secrets(text: str) -> str:
    """비밀 값 조각을 지운다. PATTERNS 매치는 앞 4자 + … 로."""
    if not text:
        return ""
    out = ENV_SECRET_RE.sub(r"\1<STR>", text)
    out = ASSIGN_SECRET_RE.sub(lambda m: m.group(1) + m.group(2) + "<STR>", out)
    raw = out.encode("utf-8", "replace")
    for _name, pat in SECRET_PATTERNS:
        def _r(m):
            return m.group(0)[:4] + b"..."
        raw = re.sub(pat, _r, raw)
    out = raw.decode("utf-8", "replace")
    return out


def mask_example(cmd: str, limit: int = 160) -> str:
    """결과에 남길 한 줄 예시: 비밀 마스킹 + env 이름 일반화 + 홈 경로 일반화 + 길이 제한."""
    out = mask_secrets(cmd)
    out = ENV_NAME_RE.sub("$env:<ENV>", out)
    if _HOME_BASE:
        out = re.sub(re.escape(_HOME), "<HOME>", out, flags=re.IGNORECASE)
        out = re.sub(r"[A-Za-z]:[\\/]+Users[\\/]+" + re.escape(_HOME_BASE), "<HOME>", out, flags=re.IGNORECASE)
    out = re.sub(r"\s+", " ", out).strip()
    # 마스킹 후에도 패턴에 걸리면 예시를 버린다(방어).
    raw = out.encode("utf-8", "replace")
    if SECRET_PATTERNS and any(re.search(p, raw) for _n, p in SECRET_PATTERNS):
        return "<withheld:secret-pattern>"
    return out[:limit]


# --- 정규화(명령 모양) ----------------------------------------------------------
DATE_RE = re.compile(r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b|\b\d{8}\b")
UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
HEX_RE = re.compile(r"\b[0-9a-fA-F]{24,64}\b")
NUM_RE = re.compile(r"\b\d+(?:\.\d+)*\b")
ENV_NAME_RE = re.compile(r"\$env:[A-Za-z_]\w*")
WS_RE = re.compile(r"\s+")

# 알려진 스크립트 확장자: 구분자 없는 파일명 토큰은 <NAME>.ext 로.
KNOWN_EXTS = (
    "py", "ps1", "psm1", "bat", "cmd", "js", "mjs", "java", "json", "jsonl",
    "md", "txt", "log", "yml", "yaml", "xml", "properties", "db", "zip", "csv",
)


def _ext_of(token: str) -> str:
    base = token.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    if "." in base:
        ext = base.rsplit(".", 1)[-1].lower()
        if 1 <= len(ext) <= 12 and ext.isalnum():
            return "." + ext
    return ""


def _norm_token(tok: str) -> str:
    if not tok or tok in ("<STR>", "<PATH>", "<N>", "<ID>", "<DATE>", "<NAME>"):
        return tok
    if re.fullmatch(r"<[A-Z]+>(?:\.[A-Za-z0-9]+)?", tok):
        return tok
    if "/" in tok or "\\" in tok or re.match(r"^[A-Za-z]:", tok):
        # 경로 모양 토큰: 따옴표·접두 장식 제거 후 확장자만 보존
        return "<PATH>" + _ext_of(tok)
    if re.fullmatch(r"[\w.+-]*\.[A-Za-z0-9]{1,12}", tok) and tok.rsplit(".", 1)[-1].lower() in KNOWN_EXTS:
        return "<NAME>" + _ext_of(tok)
    return NUM_RE.sub("<N>", tok)


def normalize(cmd: str) -> str:
    """명령 문자열 → 모양. 비밀 값 → <STR>, 경로 → <PATH>.ext, 숫자 → <N>."""
    # 셸 연산자 간격은 플레이스홀더 생성 전에 처리(<PATH> 의 '>' 오인 방지)
    s = re.sub(r"\s*([|>]{1,2})\s*", r" \1 ", cmd)
    s = mask_secrets(s)
    s = ENV_NAME_RE.sub("$env:<ENV>", s)
    # 따옴표 문자열: 내용이 경로 모양이면 <PATH>.ext, 아니면 <STR>
    def qrep(m):
        inner = m.group(0)[1:-1]
        if "/" in inner or "\\" in inner or re.match(r"^[A-Za-z]:", inner):
            return "<PATH>" + _ext_of(inner)
        return "<STR>"
    s = re.sub(r"\"[^\"\n]{0,400}\"|'[^'\n]{0,400}'", qrep, s)
    s = DATE_RE.sub("<DATE>", s)
    s = UUID_RE.sub("<ID>", s)
    s = HEX_RE.sub("<ID>", s)
    toks = [_norm_token(t) for t in WS_RE.split(s.strip()) if t]
    return WS_RE.sub(" ", " ".join(toks)).strip()


# --- 위험 분류 -----------------------------------------------------------------
STATE_CHANGE_RE = re.compile(
    r"\bgit\b[^|;&]*\b(?:add|commit|push|reset|checkout|restore|stash|clean|merge|rebase|cherry-pick|rm|mv)\b"
    r"|\b(?:Remove-Item|Move-Item|Set-Content|Out-File|Add-Content|Rename-Item)\b"
    r"|\bapply_patch\b|\bStop-Process\b|\btaskkill\b|\bgradle\w*\b|\bgradlew\b",
    re.IGNORECASE,
)


def classify_risk(raw_cmds) -> str:
    return "state-change" if any(STATE_CHANGE_RE.search(c) for c in raw_cmds) else "read-only"


# --- 콘솔 팝업 핫스팟 / 프로세스 재사용 -------------------------------------------
AWX_SET_RE = re.compile(r"AWX_RAG_NO_PAUSE\s*=\s*[\"']?1\b")
POPUP_GUARD_RE = re.compile(
    r"AWX_RAG_NO_PAUSE\s*=\s*[\"']?1\b"
    r"|-[wW][a-zA-Z]*\s+[\"']?Hidden\b"
    r"|\bstart\s+(?:\"[^\"]*\"|'[^']*')?\s*/(?:min|b)\b"
    r"|//[bB](?![A-Za-z0-9])"
    r"|\b(?:wscript|cscript|pythonw)(?:\.exe)?\b"
    r"|CreateNoWindow|NoNewWindow|conhost\s+--headless"
    r"|/qn\b|/quiet\b",
    re.IGNORECASE,
)
_CMDPOS = r'(?:^|[;&|{}]\s*)(?:&\s*)?[\"\']?(?:[\w.:\\/-]*[\\/])?'
POPUP_LAUNCH_RES = (
    ("powershell", re.compile(_CMDPOS + r'(?:powershell|pwsh)(?:\.exe)?(?=[\"\'\s]|$)', re.IGNORECASE)),
    ("cmd", re.compile(_CMDPOS + r'cmd(?:\.exe)?(?=[\"\'\s]|$)', re.IGNORECASE)),
    ("start", re.compile(_CMDPOS + r'start(?![\w-])(?=[\"\'\s]|$)', re.IGNORECASE)),
    ("start-process", re.compile(_CMDPOS + r'Start-Process(?![\w-])(?=[\"\'\s]|$)', re.IGNORECASE)),
    ("schtasks", re.compile(_CMDPOS + r'schtasks(?=[^|;&]*?/run\b)', re.IGNORECASE)),
    ("wmic", re.compile(_CMDPOS + r'wmic(?=[^|;&]*?process\s+call\s+create)', re.IGNORECASE)),
    ("mshta", re.compile(_CMDPOS + r'mshta(?:\.exe)?(?=[\"\'\s]|$)', re.IGNORECASE)),
    ("msiexec", re.compile(_CMDPOS + r'msiexec(?:\.exe)?(?=[\"\'\s]|$)', re.IGNORECASE)),
    ("script", re.compile(_CMDPOS + r'[^\s\"\'()]+\.(?:bat|cmd|ps1|psm1|vbs|hta)\b', re.IGNORECASE)),
    ("posix-shell", re.compile(_CMDPOS + r'(?:wsl|bash|sh|zsh)(?:\.exe)?(?=[\"\'\s]|$)', re.IGNORECASE)),
)


def popup_launcher(stmt: str):
    """문장 안의 창-생성 런처 종류 또는 None."""
    for label, rx in POPUP_LAUNCH_RES:
        if rx.search(stmt):
            return label
    return None


REUSE_MCP_RE = re.compile(r"mcp__|\.mcp\b|mcp[-_](?:server|servers|tool|client|host)|\bMCP[A-Z_0-9]*\b")
REUSE_DAEMON_RE = re.compile(
    r"Start-Process|Start-RAG|Start-Spring|bootRun"
    r"|gradlew?\b[^\n]*\b(?:bootRun|run)\b"
    r"|npm\s+(?:run\s+)?(?:dev|start|serve)\b|yarn\s+(?:dev|start|serve)\b|pnpm\s+(?:dev|start|serve)\b"
    r"|node\s+\S*\b(?:serve|server)\b|python\w*\s+-m\s+http\.server|uvicorn|flask\s+run|gunicorn"
    r"|ollama\s+serve|caddy\s+(?:run|start)|docker\s+(?:run|compose\s+up|start)|javaw?\b[^\n]*-jar"
    r"|spring-boot:run|--watch\b|pm2\s+(?:start|serve)",
    re.IGNORECASE,
)
REUSE_PROC_RE = re.compile(
    r"\b(?:python|pythonw|py|node|nodejs|pwsh|powershell|java|javaw|ruby|perl|dotnet|npm|npx|pnpm|yarn"
    r"|gradlew?|mvnw?|cargo|deno|bun|php|lua)\b"
    r"|(?:<PATH>|<NAME>|[\w.\\/-]+)\.(?:py|ps1|bat|cmd|js|mjs|ts|java|sh|sql)\b"
    r"|scripts[\\/]|__patch_drop__[\\/]",
    re.IGNORECASE,
)
READ_LEAD_RE = re.compile(
    r"^\s*(?:&\s*)?(?:Get-Content|Select-String|rg|findstr|type|more|cat|gc|gci|ls|dir|Get-ChildItem"
    r"|Test-Path|Resolve-Path|Split-Path|Get-Item|Measure-Object|Compare-Object|Out-String|Format-Table"
    r"|Select-Object|Where-Object|ForEach-Object|Sort-Object|Group-Object|Get-Date|Get-Location|pwd|cd"
    r"|Set-Location)\b",
    re.IGNORECASE,
)


def classify_reuse(shape: str) -> str:
    """반복 명령 모양의 재사용 방식 추정: mcp > persistent-daemon > in-process > shell."""
    s = shape or ""
    if REUSE_MCP_RE.search(s):
        return "mcp"
    if REUSE_DAEMON_RE.search(s):
        return "persistent-daemon"
    if READ_LEAD_RE.match(s):
        return "shell"
    if REUSE_PROC_RE.search(s):
        return "in-process"
    return "shell"


# --- 한 파일 스캔 ---------------------------------------------------------------
def _rec_ts(rec) -> float:
    ts = rec.get("timestamp")
    if not ts:
        return 0.0
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def _output_text(output) -> str:
    if isinstance(output, str):
        return output
    if isinstance(output, list):
        return "\n".join(x.get("text", "") for x in output if isinstance(x, dict))
    if isinstance(output, dict):
        return output.get("output") or output.get("text") or ""
    return ""


FAIL_RE = re.compile(
    r"script failed|script error|\"exit_code\"\s*:\s*-?[1-9]|exit code[:\s]+-?[1-9]"
    r"|\"status\"\s*:\s*\"failed\"|exception|traceback \(most recent",
    re.IGNORECASE,
)
TRUNC_RE = re.compile(r"truncated output|\[truncated|original_token_count", re.IGNORECASE)


def scan_file(path: Path, cwd_filter: str, max_mb: float, counters: Counter):
    """rollout 한 개를 스트리밍 스캔해 per-file 결과 dict 를 반환."""
    sid = session_id8(path)
    cwd = None
    turns = []           # [[occ_index,...], ...] 턴별 명령 occurrence 인덱스
    cur_seq = []
    occs = []            # {shape, raw, ts, elapsed, out_len, truncated, failed}
    pending = {}         # call_id -> {"occ":[idx...], "ts":t, "kind":...}
    fn_counts = Counter()
    tool_js_counts = Counter()
    last_ts = 0.0
    bytes_read = 0
    max_bytes = int(max_mb * 1024 * 1024) if max_mb else 0

    def flush_turn():
        nonlocal cur_seq
        if cur_seq:
            turns.append(cur_seq)
            cur_seq = []

    def add_occ(raw_cmd, ts):
        occs.append({
            "shape": normalize(raw_cmd), "raw": raw_cmd, "ts": ts,
            "elapsed": None, "out_len": 0, "truncated": False, "failed": False,
            "popup_kind": None, "popup_guarded": True,
        })
        idx = len(occs) - 1
        cur_seq.append(idx)
        return idx

    def add_cmds(cmds, ts):
        """cmd 문자열 목록을 문장 단위 occurrence 로. AWX_RAG_NO_PAUSE 문맥 추적."""
        idxs = []
        for cmd in cmds:
            awx = False
            for stmt in split_statements(cmd):
                idx = add_occ(stmt, ts)
                counters["commands_extracted"] += 1
                kind = popup_launcher(stmt)
                occs[idx]["popup_kind"] = kind
                occs[idx]["popup_guarded"] = bool(awx or POPUP_GUARD_RE.search(stmt))
                if AWX_SET_RE.search(stmt):
                    awx = True
                idxs.append(idx)
        return idxs

    with io.open(path, "rb") as fh:
        for raw_line in fh:
            bytes_read += len(raw_line)
            if max_bytes and bytes_read > max_bytes:
                counters["files_size_limited"] += 1
                break
            counters["lines"] += 1
            line = raw_line.strip()
            if not line:
                continue
            is_ctc_out = b'"custom_tool_call_output"' in line
            is_fc_out = b'"function_call_output"' in line
            is_ctc = not is_ctc_out and b'"custom_tool_call"' in line
            is_fc = not is_fc_out and b'"function_call"' in line
            is_bound = (not is_ctc and not is_fc) and (
                b'"task_started"' in line or (b'"message"' in line and b'"user"' in line)
            )
            is_ctx = b'"session_meta"' in line or b'"turn_context"' in line or b'"world_state"' in line
            if not (is_ctc_out or is_fc_out or is_ctc or is_fc or is_bound or is_ctx):
                if not line.endswith(b"}"):
                    counters["bad_json_lines"] += 1
                continue
            try:
                rec = json.loads(line)
            except Exception:
                counters["bad_json_lines"] += 1
                continue
            ts = _rec_ts(rec)
            if ts:
                last_ts = ts
            p = rec.get("payload")
            if not isinstance(p, dict):
                continue
            rtype = rec.get("type")
            ptype = p.get("type")

            if is_ctx:
                c = p.get("cwd")
                if not c and isinstance(p.get("state"), dict):
                    c = p["state"].get("cwd")
                if c and cwd is None:
                    cwd = str(c)
                continue

            if is_bound:
                if rtype == "event_msg" and ptype == "task_started":
                    flush_turn()
                elif rtype == "response_item" and ptype == "message" and p.get("role") == "user":
                    flush_turn()
                continue

            if is_ctc and rtype == "response_item" and ptype == "custom_tool_call":
                name = p.get("name") or ""
                counters["custom_tool_calls"] += 1
                counters["ctc_name_%s" % name] += 1
                inp = p.get("input")
                if not isinstance(inp, str) or inp.startswith("gAAAA"):
                    counters["encrypted_inputs"] += 1
                    continue
                for tn in TOOL_USE_RE.findall(inp):
                    tool_js_counts[tn] += 1
                if name not in ("exec", "js"):
                    continue
                idxs = add_cmds(extract_cmds_from_input(inp), ts)
                if idxs and p.get("call_id"):
                    pending[p.get("call_id")] = {"occ": idxs, "ts": ts}
                elif not idxs:
                    counters["exec_no_cmd"] += 1
                continue

            if is_fc and rtype == "response_item" and ptype == "function_call":
                name = p.get("name") or ""
                fn_counts[name] += 1
                # function_call 형태의 셸 호출(exec_command/shell_command)도 명령으로 본다
                if name in ("exec_command", "shell_command", "exec"):
                    args = p.get("arguments")
                    cmd = None
                    try:
                        a = json.loads(args) if isinstance(args, str) else (args or {})
                        cmd = a.get("cmd") or a.get("command")
                    except Exception:
                        counters["bad_json_lines"] += 1
                    if isinstance(cmd, str) and cmd.strip():
                        idxs = add_cmds([cmd], ts)
                        if p.get("call_id"):
                            pending[p.get("call_id")] = {"occ": idxs, "ts": ts}
                elif name == "js":
                    # function_call 형태의 JS(code 필드) 안 exec_command 도 명령으로 본다
                    args = p.get("arguments")
                    try:
                        a = json.loads(args) if isinstance(args, str) else (args or {})
                    except Exception:
                        a = {}
                    code = a.get("code") if isinstance(a, dict) else None
                    if isinstance(code, str) and code.strip():
                        idxs = add_cmds(extract_cmds_from_input(code), ts)
                        if idxs and p.get("call_id"):
                            pending[p.get("call_id")] = {"occ": idxs, "ts": ts}
                continue

            if is_ctc_out or is_fc_out:
                counters["tool_outputs"] += 1
                ent = pending.pop(p.get("call_id"), None)
                if ent is None:
                    counters["unpaired_outputs"] += 1
                    continue
                txt = _output_text(p.get("output"))
                low = txt
                failed = bool(FAIL_RE.search(low))
                truncated = bool(TRUNC_RE.search(low))
                el = (ts - ent["ts"]) if ts and ent["ts"] else None
                for i in ent["occ"]:
                    occ = occs[i]
                    occ["elapsed"] = el
                    occ["out_len"] = len(txt)
                    occ["truncated"] = truncated
                    occ["failed"] = failed
                continue

    flush_turn()
    # 짝 없는 호출: 마지막 관측 시각까지를 대략 경과로 본다
    for ent in pending.values():
        el = (last_ts - ent["ts"]) if last_ts and ent["ts"] else None
        for i in ent["occ"]:
            if occs[i]["elapsed"] is None:
                occs[i]["elapsed"] = el
        counters["unpaired_calls"] += 1

    if cwd is None:
        cwd_status = "unknown"
    elif cwd_filter and cwd_filter.lower() not in cwd.replace("/", "\\").lower():
        cwd_status = "excluded"
    else:
        cwd_status = "match"
    return {
        "session": sid, "cwd_status": cwd_status, "cwd_matched": cwd_status != "excluded",
        "turns": turns, "occs": occs, "fn_counts": fn_counts,
        "tool_js_counts": tool_js_counts,
    }


# --- 기존 도구 색인 / 진행 중 목록 ----------------------------------------------
def build_tool_index(root: Path):
    """scripts/*.py, scripts|__patch_drop__/*.ps1, 루트 *.bat 의 이름·docstring 키워드."""
    tool_files = {}   # filename -> display path
    for pat, sub in (("*.py", "scripts"), ("*.ps1", "scripts"), ("*.ps1", "__patch_drop__"), ("*.bat", ".")):
        d = root / sub
        if d.is_dir():
            for f in d.glob(pat):
                tool_files[f.name.lower()] = ("%s/%s" % (sub, f.name)) if sub != "." else f.name
    keywords = defaultdict(set)  # keyword -> {display}
    for fname, disp in tool_files.items():
        stem = fname.rsplit(".", 1)[0]
        for w in re.split(r"[_\-]+", stem):
            if len(w) >= 5 and w.isalpha():
                keywords[w].add(disp)
        fpath = root / disp
        try:
            with io.open(fpath, "r", encoding="utf-8", errors="replace") as fh:
                head = fh.read(3000)
        except OSError:
            continue
        m = re.search(r'"""([^"]{10,600})"""', head) or re.search(r"(?m)^\s*#(.{10,200})", head)
        if m:
            for w in re.findall(r"[a-zA-Z][a-zA-Z-]{4,}", m.group(1).lower()):
                keywords[w].add(disp)
    return tool_files, keywords


SCRIPT_REF_RE = re.compile(r"(?:scripts[\\/]|__patch_drop__[\\/]|^|\s|/)([\w.\-]+\.(?:py|ps1|bat|cmd))\b", re.IGNORECASE)

# F5: Grok Bot 이 이미 넘긴 항목 → "진행 중"
IN_PROGRESS = (
    ("git-ship(Git-Ship.bat/git_ship.py 완료)", re.compile(r"\bgit\b[^|;&]*\b(add|commit|push)\b", re.IGNORECASE)),
    ("git-guard-fast(커밋검사 고속화·설명·사실점검)", re.compile(r"git[_-]?guard|test_brief_fact_check|staged_guard|git-staged", re.IGNORECASE)),
    ("git-lock-harmony(git_optional_lock_scan)", re.compile(r"index\.lock|GIT_OPTIONAL_LOCKS|optional_lock|optional-locks", re.IGNORECASE)),
)


def classify_bundle(member_raws, tool_files, tool_keywords):
    """묶음 판정: 진행 중 > 기존 도구 사용 중 > 기존 도구 있음 안 쓰임 > 새 후보."""
    joined = " ; ".join(member_raws)
    for label, rx in IN_PROGRESS:
        if rx.search(joined):
            return "진행 중", label, []
    used = sorted({tool_files[m.group(1).lower()]
                   for m in SCRIPT_REF_RE.finditer(joined)
                   if m.group(1).lower() in tool_files})
    if used:
        return "기존 도구 사용 중", "", used
    hits = defaultdict(int)
    for w in re.findall(r"[a-zA-Z][a-zA-Z-]{4,}", joined.lower()):
        for disp in tool_keywords.get(w, ()):
            hits[disp] += 1
    if hits:
        best = max(hits.items(), key=lambda kv: kv[1])
        if best[1] >= 2:
            return "기존 도구 있음, 안 쓰임", best[0], []
    return "새 후보", "", []


# --- 집계 ----------------------------------------------------------------------
def aggregate(file_results, min_sessions, min_count):
    """턴 시퀀스에서 2~6-gram 묶음을 세고 점수·판정을 붙인다."""
    bundles = {}   # key tuple -> agg
    single = {}    # shape -> agg (보조 정보)
    for res in file_results:
        sid = res["session"]
        occs = res["occs"]
        for turn in res["turns"]:
            shapes = [occs[i]["shape"] for i in turn]
            for i in turn:
                occ = occs[i]
                sa = single.setdefault(occ["shape"], {
                    "sessions": set(), "count": 0, "elapsed_sum": 0.0, "elapsed_n": 0,
                    "trunc": 0, "fail": 0, "out_len_sum": 0, "risky": False, "example": None,
                })
                sa["sessions"].add(sid)
                sa["count"] += 1
                if occ["elapsed"] is not None:
                    sa["elapsed_sum"] += occ["elapsed"]; sa["elapsed_n"] += 1
                sa["trunc"] += int(occ["truncated"]); sa["fail"] += int(occ["failed"])
                sa["out_len_sum"] += occ["out_len"]
                if STATE_CHANGE_RE.search(occ["raw"]):
                    sa["risky"] = True
                if sa["example"] is None:
                    sa["example"] = mask_example(occ["raw"])
            for pos in range(len(turn)):
                for n in range(2, 7):
                    if pos + n > len(turn):
                        break
                    key = tuple(shapes[pos:pos + n])
                    members = turn[pos:pos + n]
                    agg = bundles.setdefault(key, {
                        "sessions": set(), "count": 0, "member_n": 0,
                        "elapsed_sum": 0.0, "elapsed_n": 0,
                        "trunc": 0, "fail": 0, "out_len_sum": 0,
                        "risky": False, "example": None, "raws": None,
                    })
                    agg["sessions"].add(sid)
                    agg["count"] += 1
                    for i in members:
                        occ = occs[i]
                        agg["member_n"] += 1
                        if occ["elapsed"] is not None:
                            agg["elapsed_sum"] += occ["elapsed"]; agg["elapsed_n"] += 1
                        agg["trunc"] += int(occ["truncated"])
                        agg["fail"] += int(occ["failed"])
                        agg["out_len_sum"] += occ["out_len"]
                        if STATE_CHANGE_RE.search(occ["raw"]):
                            agg["risky"] = True
                    if agg["example"] is None:
                        agg["example"] = mask_example(occs[members[0]]["raw"])
                        agg["raws"] = [occs[i]["raw"] for i in members]

    rows = []
    for key, agg in bundles.items():
        if len(agg["sessions"]) < min_sessions or agg["count"] < min_count:
            continue
        avg_el = (agg["elapsed_sum"] / agg["elapsed_n"]) if agg["elapsed_n"] else None
        member_n = agg["member_n"] or 1
        trunc_r = agg["trunc"] / member_n
        fail_r = agg["fail"] / member_n
        avg_out = agg["out_len_sum"] / member_n
        el_factor = avg_el if (avg_el and avg_el > 0) else 1.0  # 시각 미측정은 1.0 중립
        score = len(agg["sessions"]) * el_factor * (1 + trunc_r) * (1 + fail_r)
        rows.append({
            "shape": list(key), "len": len(key),
            "sessions": sorted(agg["sessions"]), "session_count": len(agg["sessions"]),
            "occurrences": agg["count"],
            "avg_elapsed_s": round(avg_el, 2) if avg_el is not None else None,
            "trunc_ratio": round(trunc_r, 3), "fail_ratio": round(fail_r, 3),
            "avg_out_len_chars": int(avg_out),
            "score": round(score, 2),
            "risk": "state-change" if agg["risky"] else "read-only",
            "example": agg["example"], "_raws": agg["raws"],
        })
    rows.sort(key=lambda r: (-r["score"], -r["session_count"], -r["occurrences"]))

    top_single = []
    for shape, sa in single.items():
        if len(sa["sessions"]) < 2 or sa["count"] < 3:
            continue
        avg_el = (sa["elapsed_sum"] / sa["elapsed_n"]) if sa["elapsed_n"] else None
        top_single.append({
            "shape": shape, "session_count": len(sa["sessions"]), "count": sa["count"],
            "avg_elapsed_s": round(avg_el, 2) if avg_el is not None else None,
            "trunc_ratio": round(sa["trunc"] / sa["count"], 3),
            "fail_ratio": round(sa["fail"] / sa["count"], 3),
            "avg_out_len_chars": int(sa["out_len_sum"] / sa["count"]),
            "risk": "state-change" if sa["risky"] else "read-only",
            "example": sa["example"],
        })
    top_single.sort(key=lambda r: (-r["count"],))

    # --- 프로세스 재사용 후보: 같은 세션에서 같은 모양이 >=3회 반복 ----------------
    reuse_cand = {}
    for res in file_results:
        sid = res["session"]
        per = {}
        for turn in res["turns"]:
            for i in turn:
                occ = res["occs"][i]
                per[occ["shape"]] = per.get(occ["shape"], 0) + 1
        for shape, cnt in per.items():
            if cnt < 3:
                continue
            agg = reuse_cand.setdefault(shape, {
                "sessions": set(), "total": 0, "example": None, "kind": None})
            agg["sessions"].add(sid)
            agg["total"] += cnt
            if agg["example"] is None:
                for turn in res["turns"]:
                    for i in turn:
                        occ = res["occs"][i]
                        if occ["shape"] == shape:
                            agg["example"] = mask_example(occ["raw"])
                            break
                    if agg["example"]:
                        break
            agg["kind"] = classify_reuse(shape)
    process_reuse = [
        {"shape": shape, "session_count": len(agg["sessions"]), "count": agg["total"],
         "reuse": agg["kind"], "example": agg["example"]}
        for shape, agg in reuse_cand.items()
    ]
    process_reuse.sort(key=lambda r: (-r["count"], -r["session_count"], r["shape"]))
    process_reuse = process_reuse[:50]

    # --- 콘솔 팝업 핫스팟: 가드 없는 창-생성 런처 문장 ---------------------------
    hotspots = {}
    for res in file_results:
        for occ in res["occs"]:
            if not occ.get("popup_kind") or occ.get("popup_guarded"):
                continue
            h = hotspots.setdefault(occ["popup_kind"], {
                "count": 0, "sessions": set(), "examples": []})
            h["count"] += 1
            h["sessions"].add(res["session"])
            if len(h["examples"]) < 5 and occ["raw"]:
                h["examples"].append(mask_example(occ["raw"]))
    console_popups = [
        {"kind": k, "count": v["count"], "session_count": len(v["sessions"]),
         "examples": v["examples"]}
        for k, v in sorted(hotspots.items(), key=lambda kv: (-kv[1]["count"], kv[0]))
    ]
    return rows, top_single[:30], process_reuse, console_popups


# --- 출력 ----------------------------------------------------------------------
def render_md(report, top_n=20):
    L = []
    L.append("# codex_scriptize_mine 결과 %s" % report["generated_at"])
    L.append("")
    s = report["summary"]
    L.append("- 스캔 파일 %(files_scanned)s / demo-1 %(files_demo1)s / cwd미상 %(files_unknown_cwd)s / 제외 %(files_excluded_cwd)s" % s)
    L.append("- 명령 추출 %(commands_extracted)s, exec호출 %(custom_tool_calls)s, 깨진줄 %(bad_json_lines)s, 암호화입력 %(encrypted_inputs)s, 경과 %(elapsed_sec)s초" % s)
    L.append("- 점수 = 반복세션수 × 평균경과(미측정 1.0) × (1+잘림률) × (1+실패율)")
    L.append("")
    L.append("## 상위 묶음 (top %d)" % top_n)
    L.append("")
    L.append("| # | 묶음 모양 | 세션 | 횟수 | 평균s | 잘림% | 실패% | 판정 | 위험 | 예시 |")
    L.append("|---|-----------|------|------|-------|-------|-------|------|------|------|")
    for i, r in enumerate(report["bundles"][:top_n], 1):
        shape = " → ".join(r["shape"]).replace("|", "\\|")
        if len(shape) > 130:
            shape = shape[:127] + "…"
        ex = (r["example"] or "").replace("|", "\\|")
        L.append("| %d | %s | %d | %d | %s | %.0f%% | %.0f%% | %s | %s | %s |" % (
            i, shape, r["session_count"], r["occurrences"],
            r["avg_elapsed_s"] if r["avg_elapsed_s"] is not None else "?",
            r["trunc_ratio"] * 100, r["fail_ratio"] * 100,
            r["verdict"], r["risk"], ex))
    L.append("")
    L.append("## 보조: 반복 단일 명령 (묶음 아님)")
    L.append("")
    L.append("| 단일 명령 모양 | 세션 | 횟수 | 평균s | 잘림% | 실패% | 위험 |")
    L.append("|----------------|------|------|-------|-------|-------|------|")
    for r in report.get("top_single", [])[:15]:
        sh = r["shape"].replace("|", "\\|")
        if len(sh) > 110:
            sh = sh[:107] + "…"
        L.append("| %s | %d | %d | %s | %.0f%% | %.0f%% | %s |" % (
            sh, r["session_count"], r["count"],
            r["avg_elapsed_s"] if r["avg_elapsed_s"] is not None else "?",
            r["trunc_ratio"] * 100, r["fail_ratio"] * 100, r["risk"]))
    L.append("")
    L.append("## 프로세스 재사용 후보 (세션 내 동일 명령 >=3회)")
    L.append("")
    L.append("| # | 명령 모양 | 세션 | 횟수 | 재사용 방식 | 예시 |")
    L.append("|---|-----------|------|------|------------|------|")
    for i, r in enumerate(report.get("process_reuse_candidates", [])[:20], 1):
        sh = r["shape"].replace("|", "\\|")
        if len(sh) > 110:
            sh = sh[:107] + "…"
        ex = (r["example"] or "").replace("|", "\\|")
        if len(ex) > 60:
            ex = ex[:57] + "…"
        L.append("| %d | %s | %d | %d | %s | %s |" % (
            i, sh, r["session_count"], r["count"], r["reuse"], ex))
    L.append("")
    L.append("## 콘솔 팝업 핫스팟 (hidden-window/AWX_RAG_NO_PAUSE 가드 없음)")
    L.append("")
    L.append("| 런처 | 문장 수 | 세션 | 예시 |")
    L.append("|--------|---------|------|------|")
    for r in report.get("console_popup_hotspots", [])[:20]:
        ex = " / ".join((e.replace("|", "\\|")[:80] for e in r["examples"][:2]))
        L.append("| %s | %d | %d | %s |" % (r["kind"], r["count"], r["session_count"], ex))
    L.append("")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sessions-dir", default=str(Path.home() / ".codex" / "sessions"))
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--max-files", type=int, default=250)
    ap.add_argument("--max-mb-per-file", type=float, default=0)
    ap.add_argument("--cwd-filter", default="AbandonWare\\demo-1")
    ap.add_argument("--min-sessions", type=int, default=2)
    ap.add_argument("--min-count", type=int, default=3)
    ap.add_argument("--out-dir", default=str(REPO_ROOT / "var" / "codex-assist-scriptize"))
    ap.add_argument("--json-out", default="")
    ap.add_argument("--top", type=int, default=20)
    args = ap.parse_args(argv)

    t0 = datetime.now()
    files = iter_rollout_files(Path(args.sessions_dir), args.days, args.max_files)
    counters = Counter()
    file_results = []
    tool_files, tool_keywords = build_tool_index(REPO_ROOT)
    in_prog_names = [n for n, _r in IN_PROGRESS]

    for i, path in enumerate(files, 1):
        res = scan_file(path, args.cwd_filter, args.max_mb_per_file, counters)
        counters["files_scanned"] += 1
        if res["cwd_status"] == "match":
            counters["files_demo1"] += 1
            file_results.append(res)
        elif res["cwd_status"] == "unknown":
            counters["files_unknown_cwd"] += 1
            file_results.append(res)
        else:
            counters["files_excluded_cwd"] += 1
        for k, v in res["fn_counts"].items():
            counters["fn_%s" % k] += v
        for k, v in res["tool_js_counts"].items():
            counters["jstool_%s" % k] += v
        if i % 50 == 0:
            print("[scan] %d/%d files..." % (i, len(files)), file=sys.stderr)

    rows, top_single, process_reuse, console_popups = aggregate(
        file_results, args.min_sessions, args.min_count)
    for r in rows:
        verdict, detail, used = classify_bundle(r["_raws"] or [], tool_files, tool_keywords)
        r["verdict"] = verdict
        if detail:
            r["verdict_detail"] = detail
        if used:
            r["tools_used"] = used
        r.pop("_raws", None)

    elapsed = (datetime.now() - t0).total_seconds()
    summary = {
        "files_scanned": counters["files_scanned"],
        "files_demo1": counters["files_demo1"],
        "files_unknown_cwd": counters["files_unknown_cwd"],
        "files_excluded_cwd": counters["files_excluded_cwd"],
        "lines": counters["lines"],
        "bad_json_lines": counters["bad_json_lines"],
        "encrypted_inputs": counters["encrypted_inputs"],
        "custom_tool_calls": counters["custom_tool_calls"],
        "exec_no_cmd": counters["exec_no_cmd"],
        "unpaired_calls": counters["unpaired_calls"],
        "unpaired_outputs": counters["unpaired_outputs"],
        "commands_extracted": counters["commands_extracted"],
        "files_size_limited": counters["files_size_limited"],
        "elapsed_sec": round(elapsed, 1),
        "function_call_names": {k[3:]: v for k, v in counters.items() if k.startswith("fn_")},
        "js_tool_names": {k[7:]: v for k, v in counters.items() if k.startswith("jstool_")},
        "custom_tool_names": {k[9:]: v for k, v in counters.items() if k.startswith("ctc_name_")},
        "in_progress_rules": in_prog_names,
    }
    report = {
        "schema": "awx.codex-scriptize-mine.v1",
        "generated_at": t0.strftime("%Y-%m-%d %H:%M"),
        "params": {
            "sessions_dir": args.sessions_dir, "days": args.days,
            "max_files": args.max_files, "max_mb_per_file": args.max_mb_per_file,
            "cwd_filter": args.cwd_filter, "min_sessions": args.min_sessions,
            "min_count": args.min_count,
        },
        "summary": summary,
        "bundles": rows,
        "top_single": top_single,
        "process_reuse_candidates": process_reuse,
        "console_popup_hotspots": console_popups,
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.json_out:
        jpath = Path(args.json_out)
    else:
        jpath = out_dir / ("mine-%s.json" % t0.strftime("%Y%m%d-%H%M"))
    mpath = jpath.with_suffix(".md")
    jpath.parent.mkdir(parents=True, exist_ok=True)
    with io.open(jpath, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)
    with io.open(mpath, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_md(report, args.top))
    print(json.dumps({"ok": True, "json": str(jpath), "md": str(mpath),
                      "bundles": len(rows), "files": summary["files_scanned"],
                      "demo1": summary["files_demo1"], "unknown": summary["files_unknown_cwd"],
                      "cmds": summary["commands_extracted"],
                      "elapsed_sec": summary["elapsed_sec"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
