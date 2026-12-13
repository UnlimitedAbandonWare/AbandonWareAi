"""det_java_guards (D02): Java 편집에서 안전 게이트·fail-soft 제거 탐지.

계약: core.py ChangedFile/Finding/Fix (`_contract/CONTRACT.md`). 순수 함수 —
네트워크·파일 쓰기 0, stdlib만 사용. 범위는 main/**/*.java 와 app/**/*.java이고
테스트 파일(src/test, *Test.java)은 INFO로 강등한다.

규칙(D1): (a) 게이트 호출 제거+대체 없음 -> GUARD-*-REMOVED BLOCK,
(b) fail-soft catch -> throw/빈 블록 -> GUARD-FAILSOFT-REMOVED WARN,
(c) 모드 문자열 strict->off 하드코딩 -> GUARD-MODE-DOWNGRADE WARN,
(d) @Bean ProviderGuardConfig 검증 제거 -> GUARD-PROVIDER-GUARD-REMOVED BLOCK.
줄 번호는 NEW 텍스트 기준; 제거만 있으면 가장 가까운 hunk 줄(min added) 또는 0.
"""
from __future__ import annotations

import dataclasses
import re
from typing import Dict, List, Optional

try:  # 러너/테스트가 scripts/rulecheck 를 sys.path 에 올려 core 를 제공한다
    from core import ChangedFile, Finding, Fix
except Exception:  # fail-soft: 독립 로딩 시 계약과 동형의 최소 타입
    @dataclasses.dataclass(frozen=True)
    class Fix:  # type: ignore[no-redef]
        kind: str
        line: int
        old: str = ""
        new: str = ""

    @dataclasses.dataclass(frozen=True)
    class Finding:  # type: ignore[no-redef]
        rule_id: str
        severity: str
        file: str
        line: int
        message: str
        fix: Optional["Fix"] = None
        source: str = "static"

    @dataclasses.dataclass
    class ChangedFile:  # type: ignore[no-redef]
        path: str
        old_text: Optional[str]
        new_text: Optional[str]
        added_lines: Dict[int, str]
        removed_lines: List[str]


_SEV_OK = ("BLOCK", "WARN", "INFO")
_CAT: Optional[dict] = None


def _severity(rule_id: str, default: str) -> str:
    """catalog.load() 우선 조회, 없으면 내장 기본값(fail-soft)."""
    global _CAT
    if _CAT is None:
        try:
            import catalog  # scripts/rulecheck/catalog.py (D01 lane)
            _CAT = dict(catalog.load())
        except Exception:
            _CAT = {}
    try:
        r = _CAT.get(rule_id)
        if r is not None and getattr(r, "severity", "") in _SEV_OK:
            return r.severity
    except Exception:
        pass
    return default


def _strip_java(lines: List[str], keep_strings: bool) -> List[str]:
    """// 와 /* */ 주석을 제거한다. keep_strings=False면 문자열 내용도 버린다."""
    out: List[str] = []
    in_block = False
    in_str: Optional[str] = None  # '"' | "'" | '"""'
    for raw in lines:
        buf: List[str] = []
        i, n = 0, len(raw)
        while i < n:
            if in_block:
                j = raw.find("*/", i)
                if j < 0:
                    i = n
                    continue
                in_block = False
                i = j + 2
                continue
            if in_str is not None:
                if in_str == '"""':
                    j = raw.find('"""', i)
                    if j < 0:
                        if keep_strings:
                            buf.append(raw[i:])
                        i = n
                        continue
                    in_str = None
                    if keep_strings:
                        buf.append(raw[i:j + 3])
                    i = j + 3
                    continue
                c = raw[i]
                if keep_strings:
                    buf.append(c)
                if c == "\\":
                    if keep_strings and i + 1 < n:
                        buf.append(raw[i + 1])
                    i += 2
                    continue
                if c == in_str:
                    in_str = None
                i += 1
                continue
            if raw.startswith("//", i):
                break
            if raw.startswith("/*", i):
                in_block = True
                i += 2
                continue
            if raw.startswith('"""', i):
                in_str = '"""'
                if keep_strings:
                    buf.append('"""')
                i += 3
                continue
            c = raw[i]
            if c == '"' or c == "'":
                in_str = c
                if keep_strings:
                    buf.append(c)
                i += 1
                continue
            buf.append(c)
            i += 1
        out.append("".join(buf))
    return out


def _in_scope(path: str) -> bool:
    p = path.replace("\\", "/")
    return p.endswith(".java") and (p.startswith("main/") or p.startswith("app/"))


def _is_test(path: str) -> bool:
    p = path.replace("\\", "/")
    return "src/test/" in p or p.rsplit("/", 1)[-1].endswith("Test.java")


# (클래스명, 인스턴스/별칭, rule_id, 기본 severity)
_GATES = (
    ("CitationGate", ("citationGate",), "GUARD-CITATION-REMOVED", "BLOCK"),
    ("FinalSigmoidGate", ("finalSigmoidGate", "sigmoidGate"),
     "GUARD-SIGMOID-REMOVED", "BLOCK"),
    ("PIISanitizer", ("piiSanitizer",), "GUARD-PII-REMOVED", "BLOCK"),
    ("DomainWhitelist", ("domainWhitelist",), "GUARD-DOMAIN-REMOVED", "BLOCK"),
    ("ProviderGuardConfig", ("providerGuardConfig",),
     "GUARD-PROVIDER-GUARD-REMOVED", "BLOCK"),
)


def _call_pat(cls: str, aliases) -> "re.Pattern[str]":
    """호출 위치 패턴: ident.method( | new Cls( — 선언·타입 참조는 제외."""
    ident = "|".join([re.escape(cls)] + [re.escape(a) for a in aliases])
    return re.compile(
        r"(?:\b(?:" + ident + r")\s*\.\s*\w+\s*\(|"
        r"\bnew\s+" + re.escape(cls) + r"\s*\()")


def _nearest_new_line(cf: ChangedFile) -> int:
    return min(cf.added_lines) if cf.added_lines else 0


def _gate_removed(cf: ChangedFile, path: str, test_file: bool) -> List[Finding]:
    rem = _strip_java(list(cf.removed_lines), keep_strings=False)
    new_code = (_strip_java(cf.new_text.splitlines(), keep_strings=False)
                if cf.new_text is not None else None)
    add = _strip_java([cf.added_lines[k] for k in sorted(cf.added_lines)],
                      keep_strings=False)
    out: List[Finding] = []
    for cls, aliases, rid, dflt in _GATES:
        pat = _call_pat(cls, aliases)
        hits = [l for l in rem if pat.search(l)]
        # 파일 삭제 + 게이트 클래스 정의 소멸도 제거로 본다
        deleted_cls = (cf.new_text is None and
                       any(re.search(r"\bclass\s+" + re.escape(cls) + r"\b", l)
                           for l in rem))
        if not hits and not deleted_cls:
            continue
        pool = new_code if new_code is not None else add
        if any(pat.search(l) for l in pool):
            continue  # 대체/잔존 호출 존재 -> 리네임·리팩터로 간주
        sev = "INFO" if test_file else _severity(rid, dflt)
        fix = None
        if len(hits) == 1 and cf.added_lines:
            fix = Fix(kind="insert_after", line=min(cf.added_lines),
                      new=hits[0])
        out.append(Finding(rid, sev, path, _nearest_new_line(cf),
                           f"{cls} call removed with no replacement", fix))
    return out


_CATCH = re.compile(r"catch\s*\([^)]*\)\s*\{")


def _catch_blocks(code_lines: List[str]) -> List[tuple]:
    """catch 블록을 (시작 줄, 종류)로 분류: empty|throws|returns|other."""
    text = "\n".join(code_lines)
    res = []
    for m in _CATCH.finditer(text):
        depth, j = 1, m.end()
        while j < len(text) and depth:
            c = text[j]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            j += 1
        body = text[m.end():j - 1].strip()
        if not body:
            kind = "empty"
        elif re.search(r"\bthrow\b", body) and not re.search(r"\breturn\b", body):
            kind = "throws"
        elif re.search(r"\breturn\b", body):
            kind = "returns"
        else:
            kind = "other"
        res.append((text.count("\n", 0, m.start()) + 1, kind))
    return res


def _failsoft(cf: ChangedFile, path: str, test_file: bool) -> List[Finding]:
    rid = "GUARD-FAILSOFT-REMOVED"
    sev = "INFO" if test_file else _severity(rid, "WARN")
    rem = _strip_java(list(cf.removed_lines), keep_strings=False)
    removed_ret = any(re.search(r"\breturn\b", l) for l in rem)
    if cf.new_text is not None and cf.old_text is not None:
        old_kinds = [k for _, k in _catch_blocks(
            _strip_java(cf.old_text.splitlines(), keep_strings=False))]
        new_blocks = _catch_blocks(
            _strip_java(cf.new_text.splitlines(), keep_strings=False))
        if (removed_ret and any(_CATCH.search(line) for line in rem)
                and old_kinds.count("returns") > sum(k == "returns" for _, k in new_blocks)):
            return [Finding(rid, sev, path, _nearest_new_line(cf),
                            "fail-soft catch returning fallback removed or replaced")]
        bad = [(ln, k) for ln, k in new_blocks if k in ("empty", "throws")]
        if bad and "returns" in old_kinds and removed_ret:
            return [Finding(rid, sev, path, bad[0][0],
                            "fail-soft catch fallback (return original) "
                            "replaced by throw/empty")]
        return []
    add = _strip_java([cf.added_lines[k] for k in sorted(cf.added_lines)],
                      keep_strings=False)
    if removed_ret and (
            any(re.search(r"\bthrow\b", l) for l in add) or
            any(re.search(r"catch\s*\([^)]*\)\s*\{\s*\}", l) for l in add)):
        return [Finding(rid, sev, path, _nearest_new_line(cf),
                        "fail-soft catch fallback (return original) "
                        "replaced by throw/empty")]
    return []


_MODE_CTX = re.compile(r"(?i)\b\w*(?:mode|gate|guard|policy|verdict)\w*")
_MODE_OFF = re.compile(r'"(?:off|disabled|log[-_]?only|none|permissive|bypass)"')
_MODE_ASSIGN = re.compile(
    r"(?i)\b\w*(?:mode|gate|guard|policy|verdict)\w*\s*=\s*"
    r'"(?:off|disabled|log[-_]?only|none|permissive|bypass)"')
_STRICT = re.compile(r'"strict"')


def _mode_downgrade(cf: ChangedFile, path: str, test_file: bool) -> List[Finding]:
    rid = "GUARD-MODE-DOWNGRADE"
    sev = "INFO" if test_file else _severity(rid, "WARN")
    keys = sorted(cf.added_lines)
    add = _strip_java([cf.added_lines[k] for k in keys], keep_strings=True)
    rem = _strip_java(list(cf.removed_lines), keep_strings=True)
    for k, s in zip(keys, add):
        if _MODE_ASSIGN.search(s) or (_MODE_CTX.search(s) and
                                      _MODE_OFF.search(s)):
            return [Finding(rid, sev, path, k,
                            "gate mode string hardcoded to off/disabled")]
    if any(_STRICT.search(l) for l in rem):
        for k, s in zip(keys, add):
            if _MODE_OFF.search(s):
                return [Finding(rid, sev, path, k,
                                "gate mode string downgraded strict->off")]
    return []


def detect(changes: List[ChangedFile]) -> List[Finding]:
    findings: List[Finding] = []
    for cf in changes:
        path = cf.path.replace("\\", "/")
        if not _in_scope(path):
            continue
        test_file = _is_test(path)
        findings += _gate_removed(cf, path, test_file)
        findings += _failsoft(cf, path, test_file)
        findings += _mode_downgrade(cf, path, test_file)
    return findings
