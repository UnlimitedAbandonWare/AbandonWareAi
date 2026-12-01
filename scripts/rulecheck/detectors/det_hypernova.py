"""det_hypernova (D03): Hypernova 수치 가드 제거·완화 탐지.

계약: core.py ChangedFile/Finding/Fix (`_contract/CONTRACT.md`). 순수 함수 —
네트워크·파일 쓰기 0, stdlib만. 범위는 main/|app/ 의 *.java 와
main/resources/|app/src/main/resources/|configs/ 의 *.yml/*.yaml/*.properties.
테스트 파일(src/test, *Test.java)은 INFO로 강등한다.

규칙 id는 rules_catalog.yaml(D01) SSOT — 브리프 별칭 매핑:
NOVA-MAXADJ-BOUND -> NOVA-MAX-ADJUSTMENT-GUARD, NOVA-TANH-REMOVED ->
NOVA-TANH-DELTA-PROJECTION. 앵커: NovaNextFusionService.java:184/192/207/226/
229/235, NovaNextProperties.java:45, UAW.txt:343/344/354.

(a) maxAdjustment: clamp 상한 제거 또는 >0.5, finiteOr 제거(NaN/Inf 허용),
    원시 기본값 >0.5/비유한, guardBand 계산 제거 -> BLOCK (+>0.5 설정값은
    0.18 replace_line 제안). (b) Math.tanh 투영 제거 -> BLOCK.
(c) BodeClamp 호출 제거 -> BLOCK. (d) TWPM p/pMax 계열 clamp 제거 -> WARN.
(e) lambdaCvar clamp 제거 또는 황금비 하드코딩 -> WARN.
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


def _in_scope_java(path: str) -> bool:
    return path.endswith(".java") and (path.startswith("main/") or
                                       path.startswith("app/"))


def _in_scope_cfg(path: str) -> bool:
    if not path.endswith((".yml", ".yaml", ".properties")):
        return False
    return (path.startswith("main/resources/") or
            path.startswith("app/src/main/resources/") or
            path.startswith("configs/"))


def _is_test(path: str) -> bool:
    return "src/test/" in path or path.rsplit("/", 1)[-1].endswith("Test.java")


def _nearest(cf: ChangedFile) -> int:
    return min(cf.added_lines) if cf.added_lines else 0


def _new_lines(cf: ChangedFile) -> List[str]:
    if cf.new_text is not None:
        return _strip_java(cf.new_text.splitlines(), keep_strings=False)
    return _strip_java([cf.added_lines[k] for k in sorted(cf.added_lines)],
                       keep_strings=False)


def _rem_lines(cf: ChangedFile) -> List[str]:
    return _strip_java(list(cf.removed_lines), keep_strings=False)


def _add_lines(cf: ChangedFile) -> List[str]:
    return _strip_java([cf.added_lines[k] for k in sorted(cf.added_lines)],
                       keep_strings=False)


def _call_args(line: str, name: str) -> Optional[List[str]]:
    """`name(...)` 첫 호출의 최상위 인자 목록. 괄호 깊이를 추적해 쉼표를 나눈다."""
    m = re.search(r"\b" + re.escape(name) + r"\s*\(", line)
    if not m:
        return None
    depth, i = 1, m.end()
    args: List[str] = []
    buf: List[str] = []
    while i < len(line):
        c = line[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                args.append("".join(buf).strip())
                return args
        elif c == "," and depth == 1:
            args.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(c)
        i += 1
    return None


def _num(lit: str) -> Optional[float]:
    try:
        return float(lit.strip().rstrip("dDfF"))
    except ValueError:
        return None


_MAXADJ = re.compile(r"\bmaxAdjustment\b")
_CLAMP_ANY = re.compile(r"\bclamp\w*\s*\(")
_CLAMP_EXACT = re.compile(r"\bclamp\s*\(")
_FINITEOR = re.compile(r"\bfiniteOr\s*\(")
_GUARDBAND_DEF = re.compile(r"\bguardBand\s*=")
_TANH = re.compile(r"\bMath\s*\.\s*tanh\s*\(")
_BODE = re.compile(r"(?:\bBodeClamp\s*\.\s*\w+\s*\(|"
                   r"\bbodeClamp\s*\.\s*\w+\s*\(|"
                   r"\bnew\s+BodeClamp\s*\()")
_PISH = re.compile(r"\b(?:pMax|tailExcess|alphaTwpm|p0|twpmP)\b|"
                   r"\bdouble\s+p\s*=")
_LAMBDA = re.compile(r"\blambdaCvar\b")
_GOLDEN = re.compile(r"0\.618|0\.382|1\.618")
_NONFINITE = re.compile(r"(?i)\b(?:nan|positive_infinity|negative_infinity|"
                        r"infinity|max_value)\b")
_RAW_ASSIGN = re.compile(r"\bmaxAdjustment\s*=\s*("
                         r"(-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?[dDfF]?)|"
                         r"Double\.(?:NaN|POSITIVE_INFINITY|NEGATIVE_INFINITY))"
                         r"\s*;")


def _with_both(lines: List[str], a: "re.Pattern[str]",
               b: "re.Pattern[str]") -> bool:
    return any(a.search(l) and b.search(l) for l in lines)


def _detect_maxadj(cf: ChangedFile, path: str, test_file: bool) -> List[Finding]:
    rid = "NOVA-MAX-ADJUSTMENT-GUARD"
    sev = "INFO" if test_file else _severity(rid, "BLOCK")
    rem, newl = _rem_lines(cf), _new_lines(cf)
    add = _add_lines(cf)
    out: List[Finding] = []

    for k, s in zip(sorted(cf.added_lines), add):
        if not _MAXADJ.search(s):
            continue
        orig = cf.added_lines[k]
        if _CLAMP_EXACT.search(s):
            args = _call_args(s, "clamp")
            bound = args[-1] if args and len(args) >= 2 else None
            b = _num(bound) if bound else None
            if bound and ((b is not None and b > 0.5 + 1e-12) or
                          (b is None and _NONFINITE.search(bound))):
                rep = "0.50d" if bound.rstrip().endswith(("d", "D")) else "0.50"
                if b is None:
                    rep = "0.50d" if "d" in orig else "0.50"
                out.append(Finding(
                    rid, sev, path, k,
                    "maxAdjustment clamp upper bound raised/removed "
                    "(cap must stay <= 0.5)",
                    Fix("replace_line", k, old=orig,
                        new=orig.replace(bound, rep))))
            continue
        m = _RAW_ASSIGN.search(s)
        if m:
            val = _num(m.group(2)) if m.group(2) is not None else None
            if (val is not None and val > 0.5 + 1e-12) or m.group(2) is None:
                lit = m.group(1)
                rep = "0.18d" if lit.rstrip().endswith(("d", "D")) else "0.18"
                out.append(Finding(
                    rid, sev, path, k,
                    "maxAdjustment raw default >0.5 or non-finite "
                    "(default must stay 0.18)",
                    Fix("replace_line", k, old=orig,
                        new=orig.replace(lit, rep))))

    if _with_both(rem, _MAXADJ, _CLAMP_ANY) and not _with_both(
            newl, _MAXADJ, _CLAMP_ANY):
        out.append(Finding(rid, sev, path, _nearest(cf),
                           "maxAdjustment bound clamp removed "
                           "(clamp(..,0.0,0.50) guard gone)"))
    if (_with_both(rem, _MAXADJ, _FINITEOR) and
            any(_MAXADJ.search(l) for l in newl) and
            not _with_both(newl, _MAXADJ, _FINITEOR)):
        out.append(Finding(rid, sev, path, _nearest(cf),
                           "finiteOr removed on maxAdjustment "
                           "(NaN/Infinity now allowed)"))
    if (any(_GUARDBAND_DEF.search(l) for l in rem) and
            not any(_GUARDBAND_DEF.search(l) for l in newl)):
        out.append(Finding(rid, sev, path, _nearest(cf),
                           "guardBand vs-original-score computation removed"))
    return out


def _detect_call_removed(cf: ChangedFile, path: str, test_file: bool,
                         pat: "re.Pattern[str]", rid: str, dflt: str,
                         what: str) -> List[Finding]:
    rem, newl = _rem_lines(cf), _new_lines(cf)
    if not any(pat.search(l) for l in rem):
        return []
    if any(pat.search(l) for l in newl):
        return []
    sev = "INFO" if test_file else _severity(rid, dflt)
    return [Finding(rid, sev, path, _nearest(cf),
                    f"{what} removed with no replacement")]


def _detect_p_bounds(cf: ChangedFile, path: str, test_file: bool) -> List[Finding]:
    rid = "NOVA-TWPM-P-BOUNDS"
    rem, newl = _rem_lines(cf), _new_lines(cf)
    if not _with_both(rem, _PISH, _CLAMP_ANY):
        return []
    if _with_both(newl, _PISH, _CLAMP_ANY):
        return []
    sev = "INFO" if test_file else _severity(rid, "WARN")
    return [Finding(rid, sev, path, _nearest(cf),
                    "TWPM p/pMax range clamp removed (p must stay bounded)")]


def _detect_lambda(cf: ChangedFile, path: str, test_file: bool) -> List[Finding]:
    rid = "NOVA-CVAR-LAMBDA-CONFIG"
    sev = "INFO" if test_file else _severity(rid, "WARN")
    rem, newl = _rem_lines(cf), _new_lines(cf)
    add = _add_lines(cf)
    out: List[Finding] = []
    if (_with_both(rem, _LAMBDA, _CLAMP_ANY) and
            any(_LAMBDA.search(l) for l in newl) and
            not _with_both(newl, _LAMBDA, _CLAMP_ANY)):
        out.append(Finding(rid, sev, path, _nearest(cf),
                           "lambdaCvar range clamp removed "
                           "(lambda must stay in [0,1])"))
    for k, s in zip(sorted(cf.added_lines), add):
        if _GOLDEN.search(s) and re.search(
                r"(?i)\blambda\w*\b|\bcvar\b|\bfusedNorm\b", s):
            out.append(Finding(rid, sev, path, k,
                               "golden-ratio literal hardcoded for CVaR mix "
                               "(use configured lambdaCvar)"))
    return out


_YML_MAXADJ = re.compile(r"(?i)\bmax[-_.]?adjustment\b")
_YML_LAMBDA = re.compile(r"(?i)\blambda[-_.]?cvar\b")
_YML_PMAX = re.compile(r"(?i)\bp[-_.]?max\b")
_YML_NUM = re.compile(r"[:=]\s*(-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?[dDfF]?)")


def _cfg_findings(cf: ChangedFile, path: str) -> List[Finding]:
    out: List[Finding] = []
    for k in sorted(cf.added_lines):
        s = cf.added_lines[k]
        v = _YML_NUM.search(s)
        num = _num(v.group(1)) if v else None
        if _YML_MAXADJ.search(s) and num is not None and num > 0.5 + 1e-12:
            out.append(Finding(
                "NOVA-MAX-ADJUSTMENT-GUARD",
                _severity("NOVA-MAX-ADJUSTMENT-GUARD", "BLOCK"), path, k,
                "nova.next max-adjustment config >0.5 (cap is 0.5, "
                "default 0.18)",
                Fix("replace_line", k, old=s,
                    new=s.replace(v.group(1), "0.18"))))
        elif _YML_LAMBDA.search(s) and (num is not None and not
                                        (0.0 <= num <= 1.0) or
                                        _GOLDEN.search(s)):
            out.append(Finding(
                "NOVA-CVAR-LAMBDA-CONFIG",
                _severity("NOVA-CVAR-LAMBDA-CONFIG", "WARN"), path, k,
                "lambda-cvar config outside [0,1] or golden-ratio literal"))
        elif _YML_PMAX.search(s) and num is not None and num <= 1.0:
            out.append(Finding(
                "NOVA-TWPM-P-BOUNDS",
                _severity("NOVA-TWPM-P-BOUNDS", "WARN"), path, k,
                "p-max config <=1.0 (TWPM p must exceed 1.05)"))
    return out


def detect(changes: List[ChangedFile]) -> List[Finding]:
    findings: List[Finding] = []
    for cf in changes:
        path = cf.path.replace("\\", "/")
        if _in_scope_java(path):
            test_file = _is_test(path)
            findings += _detect_maxadj(cf, path, test_file)
            findings += _detect_call_removed(
                cf, path, test_file, _TANH, "NOVA-TANH-DELTA-PROJECTION",
                "BLOCK", "Math.tanh delta projection")
            findings += _detect_call_removed(
                cf, path, test_file, _BODE, "NOVA-BODE-CLAMP", "BLOCK",
                "BodeClamp delta bound")
            findings += _detect_p_bounds(cf, path, test_file)
            findings += _detect_lambda(cf, path, test_file)
        elif _in_scope_cfg(path):
            findings += _cfg_findings(cf, path)
    seen, out = set(), []
    for f in findings:
        key = (f.rule_id, f.file, f.line, f.message)
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out
