"""det_secrets (D04): 추가된 줄의 하드코딩 비밀 탐지 — 값은 항상 마스킹.

계약: core.py ChangedFile/Finding (`_contract/CONTRACT.md`). 순수 함수 —
네트워크 0, 파일 쓰기 0, stdlib만(catalog 는 읽기 전용 fail-soft 조회).

패턴 출처(D1):
- scripts/scan_chatgpt_oauth_secrets.py:37-50 JWT/Bearer/rt_/sk-/code=/
  code_verifier 고신뢰 패턴
- scripts/scan_chatgpt_oauth_secrets.py:60-73 SYNTHETIC_MARKERS/ALPHA_RUN/
  looks_synthetic 오탐 판별
- scripts/git_secret_guard.ps1:74-84 프로바이더 키 접두사 + 민감 대입 패턴
- scripts/git_secret_guard.ps1:161-192 Get-PathBlockReason 민감 경로
  (단, application.properties 같이 상시 편집되는 파일의 경로 차단은 제외 —
   본 검사기는 '줄 내용'을 보고 판정한다)

검사 범위는 added_lines 뿐이다(D2). 메시지에는 패턴/키 이름과 길이·sha256
앞 8자만 넣고 값 원문은 절대 넣지 않는다(test_n06 이 강제). env 참조
(${...}, System.getenv, os.environ, process.env), placeholder/synthetic,
테스트·fixture 경로, 식별자/호출 표현 값은 BLOCK 대신 INFO로 강등한다(D3).
"""
from __future__ import annotations

import dataclasses
import hashlib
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

RULE_VALUE = "SECRET-HARDCODED-VALUE"
RULE_PATH = "SECRET-NO-SECRET-FILES"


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


def _sha8(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:8]


# ---- 고신뢰 패턴 (값 자체가 비밀 모양) ----
_HIGH = (
    ("openai-api-key", re.compile(
        r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{20,}(?![A-Za-z0-9_-])")),
    ("google-ai-key", re.compile(
        r"(?<![A-Za-z0-9_-])AIza[0-9A-Za-z_-]{20,}(?![A-Za-z0-9_-])")),
    ("groq-api-key", re.compile(
        r"(?<![A-Za-z0-9_-])gsk_[A-Za-z0-9_-]{20,}(?![A-Za-z0-9_-])")),
    ("pinecone-api-key", re.compile(
        r"(?<![A-Za-z0-9_-])pcsk_[A-Za-z0-9_-]{20,}(?![A-Za-z0-9_-])")),
    ("supabase-api-key", re.compile(
        r"(?<![A-Za-z0-9_-])sb_(?:secret|publishable)_[A-Za-z0-9_-]{10,}"
        r"(?![A-Za-z0-9_-])")),
    ("supabase-access-token", re.compile(
        r"(?<![A-Za-z0-9_-])sbp_[A-Za-z0-9_-]{10,}(?![A-Za-z0-9_-])")),
    ("github-token", re.compile(
        r"(?<![A-Za-z0-9_-])(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}"
        r"(?![A-Za-z0-9_-])")),
    ("aws-access-key", re.compile(
        r"(?<![A-Za-z0-9_-])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9_-])")),
    ("slack-token", re.compile(
        r"(?<![A-Za-z0-9_-])xox[baprs]-[A-Za-z0-9-]{10,}(?![A-Za-z0-9_-])")),
    ("chatgpt-refresh-token", re.compile(
        r"(?<![A-Za-z0-9_-])rt_[A-Za-z0-9_-]{16,}")),
    ("jwt-access-token", re.compile(
        r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}")),
    ("bearer-token", re.compile(
        r"(?i)bearer\s+[A-Za-z0-9._~+/\-]{20,}={0,3}")),
    ("authorization-code", re.compile(
        r"[?&]code=[A-Za-z0-9._~+/\-]{24,}")),
    ("pkce-code-verifier", re.compile(
        r"(?i)code_verifier[\"'\s:=]+[A-Za-z0-9._~+/\-]{20,}")),
    ("private-key", re.compile(
        r"-----BEGIN (?:RSA |EC |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY"
        r"(?: BLOCK)?-----")),
    ("url-credential", re.compile(
        r"(?i)\b[a-z][a-z0-9+.-]{1,15}://[^/\s:@]{1,64}:[^/\s:@]{3,}@")),
)

# OAuth 에러 코드 단어는 code= 유출로 세지 않는다(scan 스크립트 이식).
_CODE_WORDLIST = re.compile(
    r"(?i)^(access_denied|invalid_grant|login_required|consent_required|"
    r"oauth_callback_error|[a-z_]*_error)$")

# ---- 민감 대입 키 (git_secret_guard.ps1:84 이식 + 흔한 별칭 확장) ----
_AKEY = (
    r"api[-_]?key|apikey|client[-_]?secret|service[-_]?role(?:[-_]?key)?|"
    r"owner[-_]?token|subscription[-_]?token|access[-_]?key|secret[-_]?key|"
    r"private[-_]?key|session[-_]?key|signing[-_]?key|encryption[-_]?key|"
    r"auth[-_]?token|access[-_]?token|refresh[-_]?token|id[-_]?token|"
    r"authorization|bearer|password|passwd|pwd|secret|token")
_ASSIGN = re.compile(
    r"(?i)(?<![$A-Za-z0-9_-])(" + _AKEY + r")\b\s*[:=]\s*(['\"]?)"
    r"([A-Za-z0-9_./+=:\-]{8,})")
# 리터럴이 아니라 env 참조를 가리키는 대입은 별도 패턴으로 INFO 처리한다.
_ASSIGN_ENV = re.compile(
    r"(?i)(?<![$A-Za-z0-9_-])(" + _AKEY + r")\b\s*[:=]\s*['\"]?\s*\$\{")

# ---- 오탐 판별 ----
_ENV_REF = re.compile(
    r"(?i)(\$\{|getenv|environ|process\.env|env\(|env\[|%\w+%|"
    r"secretmanager|vault[:.]|__missing__|missing)")
_SYNTHETIC_WORDS = (
    "synthetic", "mock", "fixture", "dummy", "example", "sample",
    "placeholder", "notreal", "fake", "changeme", "change-me", "change_me",
    "test", "todo", "xxxxx", "your-", "your_", "insert", "replace",
    "none", "null", "sk-local", "ollama")
_ALPHA_RUN = re.compile(
    r"abcdef|bcdefg|cdefgh|defghi|efghij|fghijk|ghijkl|hijklm|ijklmn|jklmno|"
    r"klmnop|lmnopq|mnopqr|nopqrs|opqrst|pqrstu|qrstuv|rstuvw|stuvwx|tuvwxy|"
    r"uvwxyz", re.IGNORECASE)
_DOTTED = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)+$")


def _is_env(val: str) -> bool:
    return bool(_ENV_REF.search(val))


def _is_placeholder(val: str) -> bool:
    low = val.lower()
    if any(w in low for w in _SYNTHETIC_WORDS):
        return True
    body = re.sub(r"[^a-z0-9]", "", low)
    if not body:
        return True
    return bool(_ALPHA_RUN.search(body)) or len(set(body)) <= 3


# ---- 경로 판별 ----
_FIXTURE_SEG = re.compile(
    r"(?i)(^|/)(tests?|testing|fixtures?|fixturedata|testdata|test-data|"
    r"__fixtures__|e2e|mocks?|samples?|examples?)(/|$)")
_FIXTURE_LEAF = re.compile(r"(?i)(test_|_test\.|\.test\.|tests\.|test\.|"
                           r"fixture|mock|sample|example|conftest)")


def _is_fixture_path(path: str) -> bool:
    p = path.replace("\\", "/").lower()
    leaf = p.rsplit("/", 1)[-1]
    if _FIXTURE_SEG.search(p) or "src/test/" in p:
        return True
    if leaf.startswith(("test_", "conftest")):
        return True
    if leaf.endswith(("test.java", "tests.java", ".test.js", ".test.ts",
                      ".spec.js", ".spec.ts", "_test.py", "_test.go")):
        return True
    return bool(_FIXTURE_LEAF.search(leaf))


def _is_template(path: str) -> bool:
    p = path.replace("\\", "/").lower()
    leaf = p.rsplit("/", 1)[-1]
    if re.match(r"^\.env(\..*)?\.(example|sample|template)$", leaf):
        return True
    if re.match(r"^\.env\.(example|sample|template)$", leaf):
        return True
    return bool(re.search(
        r"(^|/)[^/]*(example|sample|template)[^/]*\."
        r"(ya?ml|properties|json|env|txt|md)$", p))


def _path_block_reason(path: str) -> str:
    """git_secret_guard.ps1:161-192 Get-PathBlockReason 이식(축소판)."""
    p = path.replace("\\", "/").lower()
    leaf = p.rsplit("/", 1)[-1]
    if re.search(r"(^|/)(\.secrets|config/secrets)(/|$)", p):
        return "project-secrets-area"
    if re.search(r"(^|/)shared\.env($|\.)", p):
        return "shared-env-file"
    if re.search(r"(^|/)\.env($|\.)", p) and not _is_template(p):
        return "env-file"
    if re.match(r"^(apikey|api-key).*\.(txt|ps1|env|json|ya?ml|properties)$",
                leaf):
        return "api-key-file"
    if leaf in ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"):
        return "ssh-private-key"
    if leaf.endswith((".pem", ".key", ".p12", ".pfx", ".jks", ".keystore",
                      ".der")):
        return "credential-file-extension"
    res = r"(main/resources|src/main/resources|app/src/main/resources)/"
    if (re.search(res + r"application-(secrets?|local|dev|prod|machine|"
                  r"private)[^/]*\.(ya?ml|properties)$", p)
            and not _is_template(p)):
        return "spring-secret-profile"
    if (re.search(res + r"[^/]*(secret|credential|token|api[-_]?key)[^/]*\."
                  r"(ya?ml|properties|json)$", p)
            and not _is_template(p)):
        return "sensitive-config-name"
    return ""


def _value_severity(val: str, fixture: bool) -> str:
    if fixture:
        return "INFO"
    if _is_env(val) or _is_placeholder(val):
        return "INFO"
    return _severity(RULE_VALUE, "BLOCK")


def _assign_severity(val: str, quote: str, tail: str, fixture: bool) -> str:
    if fixture:
        return "INFO"
    if _is_env(val) or _is_placeholder(val):
        return "INFO"
    if tail.startswith("("):  # 값이 아니라 호출/식별자 표현
        return "INFO"
    if not quote and _DOTTED.match(val):  # a.b.c 속성 참조 (따옴표 없음)
        return "INFO"
    return _severity(RULE_VALUE, "BLOCK")


_LITERAL = r'"[^"\\\r\n]*"'
_JAVA_LITERAL = re.compile(
    r'(?i)(?:\b(?P<key>' + _AKEY + r')\s*=\s*|'
    r'\b(?P<header>setHeader|addHeader)\s*\(\s*"X-RuleBreak-Token"\s*,\s*)'
    r'(?P<value>' + _LITERAL + r'(?:\s*\+\s*' + _LITERAL + r')*)\s*(?=[;,)])')
_JAVA_ENV = re.compile(
    r'^\s*(?P<left>(?:\w+\s+)*(?:' + _AKEY + r'))\s*=\s*System\.getenv\('
    r'\s*"[A-Z_][A-Z_0-9]*"\s*\)\s*;\s*$', re.I)


def _runtime_literals(cf):
    """Keep raw-line detection separate from Java statements spanning changed lines."""
    from bisect import bisect_right
    try:
        from .det_java_guards import _strip_java
    except ImportError:  # file-based discovery by the standalone runner
        from detectors.det_java_guards import _strip_java

    lines = _strip_java((cf.new_text or "").splitlines(), keep_strings=True)
    ends, offset = [], 0
    for line in lines:
        offset += len(line) + 1
        ends.append(offset)
    hits = {}
    for m in _JAVA_LITERAL.finditer("\n".join(lines)):
        first = bisect_right(ends, m.start()) + 1
        last = bisect_right(ends, m.end() - 1) + 1
        ln = next((i for i in range(first, last + 1) if i in cf.added_lines), None)
        if ln is not None:
            val = "".join(part[1:-1] for part in re.findall(_LITERAL, m["value"]))
            kind = "rulebreak-header" if m["header"] else next(
                (pid for pid, pat in _HIGH if pat.fullmatch(val)), None)
            if not val or not kind or val.startswith("$" + "{"):
                continue
            hits.setdefault(ln, []).append((val, kind))
    return hits


def _scan_line(path: str, ln: int, line: str, fixture: bool, previous_env=(), runtime=()) -> List[Finding]:
    out: List[Finding] = []
    seen_hash = set()
    high_spans = []
    for val, kind in runtime:
        h = _sha8(val)
        if h not in seen_hash:
            seen_hash.add(h)
            out.append(Finding(RULE_VALUE, _severity(RULE_VALUE, "BLOCK"), path, ln,
                               f"runtime literal pattern={kind} len={len(val)} sha256={h}"))
    for pid, pat in _HIGH:
        for m in pat.finditer(line):
            val = m.group(0)
            if pid == "authorization-code" and _CODE_WORDLIST.match(
                    val.split("=", 1)[1]):
                continue
            h = _sha8(val)
            if h in seen_hash:
                continue
            seen_hash.add(h)
            high_spans.append(m.span())
            out.append(Finding(
                RULE_VALUE, _value_severity(val, fixture), path, ln,
                "hardcoded secret pattern=" + pid + " len=" + str(len(val))
                + " sha256=" + h))
    env = _JAVA_ENV.fullmatch(line) if previous_env else None
    for m in _ASSIGN.finditer(line):
        # A rename of an existing environment lookup adds no literal. Keep all high-confidence hits.
        if env and env["left"] in previous_env and not m.group(2) and m.group(3) == "System.getenv":
            continue
        key, quote, val = m.group(1), m.group(2), m.group(3)
        vspan = m.span(3)
        # 고신뢰 패턴이 이미 잡은 값과 겹치면 대입 finding 은 생략(중복 방지)
        if any(not (vspan[1] <= s or e <= vspan[0]) for s, e in high_spans):
            continue
        h = _sha8(val)
        if h in seen_hash:
            continue
        seen_hash.add(h)
        sev = _assign_severity(val, quote, line[m.end(3):].lstrip(), fixture)
        out.append(Finding(
            RULE_VALUE, sev, path, ln,
            "sensitive assignment key=" + key + " len=" + str(len(val))
            + " sha256=" + h))
    for m in _ASSIGN_ENV.finditer(line):
        out.append(Finding(
            RULE_VALUE, "INFO", path, ln,
            "secret-like assignment key=" + m.group(1)
            + " references ${ENV} (no literal)"))
    return out


def detect(changes: List[ChangedFile]) -> List[Finding]:
    findings: List[Finding] = []
    for cf in changes:
        try:
            path = cf.path.replace("\\", "/")
            reason = _path_block_reason(path)
            if reason:
                findings.append(Finding(
                    RULE_PATH, _severity(RULE_PATH, "BLOCK"), path, 0,
                    "sensitive secret-file path (" + reason + ")"))
            fixture = _is_fixture_path(path)
            previous_env = {m["left"] for s in cf.removed_lines if (m := _JAVA_ENV.fullmatch(s))} if path.endswith(".java") else set()
            runtime = {}
            if path.startswith("main/java/") and path.endswith(".java") and cf.added_lines:
                runtime = _runtime_literals(cf)
            for ln in sorted(cf.added_lines):
                findings += _scan_line(path, ln, cf.added_lines[ln], fixture, previous_env, runtime.get(ln, ()))
        except Exception:
            continue  # fail-soft: 한 파일 오류가 전체 검사를 죽이지 않는다
    return findings
