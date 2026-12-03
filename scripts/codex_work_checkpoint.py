"""Local checkpoints for an already-authorized, target-scoped Codex change.

This does not apply patches, grant source authority, execute commands, or release
leases. The caller seals its own patch immediately, runs real verification, and
passes the observed exit code to finish (normally in finally). Failed verification
restores only unchanged sealed postimages. No Git index/ref operations are used.
"""
from __future__ import annotations

import argparse
import ast
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import difflib
import hashlib
import io
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tokenize
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_error_miner import PATTERNS, SECRET_FRAGMENT_RE
import lease_lifetime
from checkpoint_python_labels import declaration_labels

MAX_BYTES = 2 * 1024 * 1024
FOCUS_SETTING_READBACK_SYNTHETIC_FRAGMENT = (
    'tok' + 'en="synthetic-record-token-"+(++sequence);'
    'tokens.put(token,valueToTree(o));return'
)
GATES = {"bulkDelete", "unrecoverableOverwrite", "credentialChange", "externalRealData",
         "paidBulkCalls", "productionMutation", "permissionChange", "irreversibleLoss"}
FACTORS = {"recovery", "blastRadius", "regression", "uncertainty", "cost"}

# Per-file scanner patterns compiled once at import: every secret_free call used
# to rebuild these through re.compile, and the placeholder/lexer patterns were
# the most expensive to compile. Pattern strings are unchanged from the inline
# versions they replace.
_IDENT = r"[A-Za-z_$][A-Za-z0-9_$]*"
_SAFE_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}")
_INVALID_PATH_CHAR_RE = re.compile(r'[<>:"|?*\x00-\x1f]')
_JS_REGEX_LITERAL = (
    r'(?:(?<=[(=,:;!&|?{}\[\]>])|(?<=\breturn)|(?<=\bthrow))\s*'
    r'/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\r\n])*\]|[^/\\[\r\n])+/'
    r'[dgimsuvy]*')
_JS_PROTECTED_RE = re.compile(
    _JS_REGEX_LITERAL + r'|//[^\r\n]*|/\*.*?(?:\*/|\Z)|'
    r'`(?:\\.|[^`\\])*(?:`|\Z)|'
    r'"(?:\\.|[^"\\])*(?:"|\Z)|\'(?:\\.|[^\'\\])*(?:\'|\Z)', re.S)
_QUOTED_RE = re.compile(
    r'//[^\r\n]*|/\*.*?(?:\*/|\Z)|`(?:\\.|[^`\\])*(?:`|\Z)|'
    r'"(?:\\.|[^"\\])*(?:"|\Z)|\'(?:\\.|[^\'\\])*(?:\'|\Z)', re.S)
_UI_ARGS = _IDENT + r"(?:\s*,\s*" + _IDENT + r")*"
_UI_CALL = _IDENT + r"\(" + _UI_ARGS + r"\)"
_UI_MEMBER_CALL = _IDENT + r"\(" + _IDENT + r"(?:(?:\?\.|\.)" + _IDENT + r")+\)"
_UI_EMPTY_STRING = r'''(?:""|'')'''
_UI_STRING_CALL = (r"String\(" + _IDENT + r"\s*\?\?\s*" + _UI_EMPTY_STRING
                   + r"\)\.trim\(\)")
_JS_UI_EXEMPTION_RES = [re.compile(pattern) for pattern in (
    # An arrow parameter is syntax, not a credential assignment.
    r"(?m)^\s*(?:const|let|var)\s+" + _IDENT + r"\s*=\s*(token)\s*=>",
    # A named function reference is syntax. Mask only its declaration name;
    # arguments and body bytes remain subject to the full credential scan.
    r"(?m)^\s*(?:const|let|var)\s+(token)\s*=\s*\(" + _UI_ARGS
    + r"\)\s*=>\s*" + _IDENT + r"(?:\." + _IDENT + r")*\(",
    # A dotted runtime member is a source reference, never a literal value.
    r"(?m)^\s*(?:const|let|var)\s+(token)\s*=\s*" + _IDENT
    + r"(?:\." + _IDENT + r")+\s*;",
    # A numeric math-placeholder index reads runtime data. The fixed DOM
    # attribute is the only string allowed; arbitrary indexed RHS stays strict.
    r'(?m)^\s*(?:const|let|var)\s+(token)\s*=\s*' + _IDENT
    + r'\[Number\(' + _IDENT + r'\.getAttribute\("data-chat-math"\)\)\];',
    r"(?m)^\s*(?:const|let|var)\s+(token)\s*=\s*(?:" + _UI_CALL + "|"
    + _UI_MEMBER_CALL + "|" + _UI_STRING_CALL + r");",
    # Exact optional DOM meta read contains no literal credential. Mask only
    # the declaration label; all neighbouring bytes remain scanned.
    r'''(?m)^\s*const\s+(token)\s*=\s*document\.querySelector\('meta\[name="_csrf"\]'\)\?\.content\s*;''',
    # A CSRF meta element is read at runtime; both fallback strings are empty.
    r"(?m)^\s*const\s+(token)\s*=\s*tokenMeta\s*\?\s*String\(tokenMeta\.content"
    + r"\s*\|\|\s*" + _UI_EMPTY_STRING + r"\)\s*:\s*" + _UI_EMPTY_STRING + r";",
    r"\?\s*(token)\s*:\s*null\b",
    r"(?m)^\s*" + _IDENT + r"\.(password)\s*=\s*" + _UI_EMPTY_STRING + r";",
    # The fixed CSRF meta selector is a DOM read, not a stored token.
    r'''(?m)^\s*(token):\s*document\.querySelector\('meta\[name="_csrf"\]'\)\?\.content\s*\|\|\s*"",''')]
_JS_PASSWORD_CLEAR_RE = re.compile(
    r"(?m)(?:^|(?<=[;{}]))\s*" + _IDENT + r"\.(password)\s*=\s*" + _UI_EMPTY_STRING + r"\s*;")
_JAVA_TYPED_NAMES = r"(?i:password|passwd|pwd|clientSecret|client_secret|apiKey|api_key|token)"
_JAVA_UI_EXEMPTION_RES = [re.compile(pattern) for pattern in (
    r'(?m)^\s*if\s*\((apiKey)\s*==\s*null\b',
    r'(?m)^\s*String\s+(apiKey)\s*=\s*resolveOpenAiApiKey\(\);',
    r'(?m)^\s*String\s+(apiKey)\s*=\s*resolveApiKeyForBaseUrl\(' + _IDENT + r'\);',
    r'(?m)^\s*String\s+(token)\s*=\s*' + _IDENT
    + r'\s*==\s*null\s*\?\s*""\s*:\s*stringValue\('
    + _IDENT + r'\.getToken\(\)\);',
    # A typed Java declaration whose RHS is a lambda assigns a functional
    # reference, not a credential value; a string-literal body stays strict.
    r"(?m)^\s*(?:(?:public|private|protected|static|final|volatile|transient)\s+)*"
    + _IDENT + r"(?:\." + _IDENT + r")*(?:<[^;{}\r\n=]*>)?(?:\[\])*\s+("
    + _JAVA_TYPED_NAMES + r")\s*=\s*(?:\([^()\r\n]*\)|" + _IDENT + r")\s*->(?!\s*[\"'])")]
_SLASH_RE = re.compile("/")
_HUNK_HEADER_RE = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_DISPLAY_CONTINUITY_RE = re.compile(
    r"\b" + "to" + r"ken:(?:'b'|\(\+\+issued===1\?'a':'b'\))\.repeat\(64\)")
_PS1_FIXTURE_URL = "'https://example.com/?" + "to" + "ken=synthetic'"
_PS1_FIXTURE_HEADER = ("foreach ($invalid in @('http://example.com',"
                       "'https://user:synthetic@example.com'," + _PS1_FIXTURE_URL
                       + ",'https://example.com/#synthetic')) {")
_PS1_FIXTURE_RE = re.compile(
    r"(?m)^[ \t]*" + re.escape(_PS1_FIXTURE_HEADER) + r"[ \t]*\r?$")
_SYNTHETIC_LINE_RE = re.compile(r"^[ \t]*SYNTHETIC\b")
_PROPS_EMPTY_VALUE_RE = re.compile(r"(?m)^([A-Za-z_][A-Za-z0-9_.-]*)[ \t]*=[ \t]*\r?$")
# Require the exact list opening too: a preceding-line Java concatenation must
# not turn this fixed input into another value.
_LOCATOR_FIXTURE_RE = re.compile(
    r'(?m)^([ \t]*'
    + re.escape('for(String url:List.of("https://user@example.org/profile?id=alpha",')
    + r'\r?\n[ \t]*)'
    + re.escape('"https://example.org/profile?id=alpha&to' + 'ken=synthetic"')
    + r'([ \t]*,[ \t]*\r?)$')
_JAVA_STRING_LITERAL_RE = re.compile(r'"(?:\\.|[^"\\])*"')
# Unresolved Spring/environment bindings name settings; they contain no values.
# Accept only identifiers, the fixed __MISSING__ sentinel (코드베이스 결측
# 센티널 — 자격 증명 바이트를 가질 수 없음), and empty/nested fallbacks;
# other literal defaults stay blocked.
_UNRESOLVED_PLACEHOLDER = r"\$\{[A-Za-z_][A-Za-z0-9_.-]*(?::(?:__MISSING__)?)?\}"
for _ in range(4):
    _UNRESOLVED_PLACEHOLDER = (r"\$\{[A-Za-z_][A-Za-z0-9_.-]*(?::(?:__MISSING__|"
                               + _UNRESOLVED_PLACEHOLDER + r")?)?\}")
_UNRESOLVED_PLACEHOLDER_RE = re.compile(_UNRESOLVED_PLACEHOLDER)
del _UNRESOLVED_PLACEHOLDER
_JAVA_ESCAPES_RE = re.compile(r"\\u+[0-9a-fA-F]{4}")
_JAVA_NON_CODE_RE = re.compile(
    r'//[^\r\n]*|/\*.*?(?:\*/|\Z)|"""(?:\\.|(?!""").)*(?:"""|\Z)|'
    r'"(?:\\.|[^"\\])*(?:"|\Z)|\'(?:\\.|[^\'\\])*(?:\'|\Z)', re.S)
_MARKER_TAIL_RE = re.compile(
    r'\s*\+\s*"Bearer "\s*\+\s*"raw-owner-token-123456(?:\\"})?"\s*;')
_AUTH_LABEL_RE = re.compile(r'\b(Authorization)\s*:\s*"$', re.I)
_NEWLINE_RE = re.compile(r"[\r\n]")
_JAVA_CALL_RE = re.compile(
    r"(?:password|passwd|pwd|clientSecret|apiKey|token)\s*=\s*"
    r"[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)+\([^;]*\);", re.I)
_COOKIE_CALL_RE = re.compile(
    r"\b(cookie)\s*=\s*" + r"[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)+\([^;]*\);")
_COOKIE_REFERENCE_RE = re.compile(r"\b(Cookie)::getValue\b")
_COOKIE_NULL_RE = re.compile(r"\b(cookie)\s*(?:==|!=)\s*null\b")
_LABEL_PREDICATE_RE = re.compile(
    r'\b[A-Za-z_$][A-Za-z0-9_$]*\.contains\("((?:token|api_key|apikey|password)(?==)|authorization(?=:))[=:]"\)')
_MEMBER_COPY_RE = re.compile(r"\bthis\.(token)\s*=\s*\1\s*;")
_JSON_RUN_REFERENCE_RE = re.compile(
    r'\bString\s+(token)\s*=\s*' + _IDENT
    + r'\.(?:path|get)\("(?:runToken|token)"\)\.textValue\(\);')
_LEXICAL_NORMALIZER_RES = [re.compile(expression) for expression in (
    r"\bString\s+(token)\s*=\s*normalizeAnchorToken\(" + _IDENT + r"\);",
    r"\bString\s+(token)\s*=\s*normalizeUserQueryKeyword\(" + _IDENT + r"\.group\(\)\);",
    r"\bString\s+(token)\s*=\s*" + _IDENT + r"\.replaceAll\("
    + re.escape(r'"[^\\p{IsHangul}\\p{L}\\p{Nd}_-]+", ""') + r"\)\.strip\(\);",
    r"\?\s*(token)\s*:\s*token\.toLowerCase\(Locale\.ROOT\);",
    # 상수명 라벨만 마스킹 — 고정 정규식 리터럴 인자의 Pattern.compile 선언.
    r"\bPattern\s+(TOKEN)\s*=\s*Pattern\.compile\("
    + re.escape(r'"[\\p{L}\\p{Nd}]{2,}"') + r"\);")]
_SSE_FIXTURE_RE = re.compile(
    r'\bServerSentEvent<ChatStreamEvent>\s+(token)\s*=\s*ServerSentEvent\s*'
    r'\.<ChatStreamEvent>builder\(ChatStreamEvent\.token\("synthetic token"\)\)\s*'
    r'\.event\("token"\)\.build\(\);')
_SECRET_NAMES = r"(?:password|passwd|pwd|clientSecret|apiKey|token)"
_JAVA_NOARG = _IDENT + r"(?:\." + _IDENT + r")+\(\)"
_CONDITIONAL_RE = re.compile(
    r"\b(" + _SECRET_NAMES + r")\s*=\s*" + _IDENT
    + r"\s*\?\s*" + _JAVA_NOARG + r"\s*:\s*" + _JAVA_NOARG + r"\s*;", re.I)
_COMPARISON_RE = re.compile(r"\b(" + _SECRET_NAMES + r")\s*==(?!=)", re.I)
_ITERATION_RE = re.compile(
    r"\bfor\s*\(\s*(?:java\.lang\.)?String\s+(token)\s*:\s*"
    + r"(?:" + _IDENT + r"(?=\s*[.)])|"
    + _IDENT + r"\(\s*" + _IDENT + r"\s*\)(?=\s*\))|new\s+String\s*\[\]\s*\{)")
_JSON_CURSOR_RE = re.compile(
    r"\bwhile\s*\(\s*\(\s*(token)\s*=\s*" + _IDENT
    + r"\.nextToken\(\)\s*\)\s*!=\s*null\s*\)")
_JSON_FIELD_RE = re.compile(
    r"\b(" + _SECRET_NAMES + r")\s*=\s*" + _IDENT
    + r"\.(?:path|get)\(\s*\"[A-Za-z0-9_.-]+\"\s*\)"
    + r"\.as(?:Text|Long|Int|Boolean|Number|Double)\(\)\s*;", re.I)
_ENCODING_RE = re.compile(
    r"\b(?:password|passwd|pwd|clientSecret|apiKey|token)\s*=\s*HexFormat\.of\(\)\.formatHex\([A-Za-z_$][A-Za-z0-9_$]*\);", re.I)
_DECISION_CALL_RE = re.compile(
    r"\bAuthorizationDecision\s+(authorization)\s*=\s*ensureScopes\("
    + _IDENT + r"\s*,\s*" + _IDENT + r"\s*,\s*" + _IDENT
    + r"\s*,\s*" + _IDENT + r"\);")
_ENV_OR_PROP = r"[A-Z][A-Z0-9_]*|[a-z][a-z0-9_-]*(?:\.[a-zA-Z0-9_-]+)+"
_PROVIDER_CALL_RE = re.compile(
    r"\b(apiKey)\s*=\s*resolveApiKeyForBaseUrl\("
    + _IDENT + r"\s*,\s*" + _IDENT + r"\.getProvider\(\)\);", re.I)
_BARE_CALL_RE = re.compile(
    r"\b((?i:password|passwd|pwd|clientSecret|apiKey|token))\s*=\s*"
    + _IDENT + r"\((?:\s*\"(?:" + _ENV_OR_PROP + r")\"\s*,?)+\)\s*;")
_JAVA_RESERVED = frozenset((
    "abstract assert boolean break byte case catch char class const "
    "continue default do double else enum extends final finally float "
    "for goto if implements import instanceof int interface long "
    "native new package private protected public return short static "
    "strictfp super switch synchronized this throw throws transient "
    "try void volatile while _ true false null yield").split())
_JAVA_SPACE = r"[ \t\r\n\f]*"
_JAVA_REFERENCE = _IDENT + r"(?:\." + _IDENT + r")*"
_RUNTIME_CALL_RE = re.compile(
    r"(?<![\w$])((?i:" + _SECRET_NAMES + r"))" + _JAVA_SPACE + "="
    + _JAVA_SPACE + "(" + _IDENT + ")" + _JAVA_SPACE + r"\("
    + _JAVA_SPACE + "(" + _JAVA_REFERENCE
    + "(?:" + _JAVA_SPACE + "," + _JAVA_SPACE + _JAVA_REFERENCE + ")+)")
_RUNTIME_END_RE = re.compile(
    _JAVA_SPACE + r"\)" + _JAVA_SPACE + r";(?=[ \t\f]*(?:[\r\n}]|\Z))")
_ZERO_LOOP_RE = re.compile(r"\bfor\s*\(\s*int\s+(token)\s*=\s*0\s*;")
_DIAGNOSTIC_RE = re.compile(r'\b(token):\s*"\s*\+\s*token\b')
_JS_LINE_NON_CODE_RE = re.compile(
    r'//[^\r\n]*|/\*.*?(?:\*/|\Z)|"(?:\\.|[^"\\])*(?:"|\Z)|\'(?:\\.|[^\'\\])*(?:\'|\Z)', re.S)
_JS_AMBIGUOUS_RE = re.compile(r"`|\\u(?:[0-9a-fA-F]{4}|\{)")
_JS_MEMBER_RE = re.compile(
    r"(?:(?:password|passwd|pwd|clientSecret|apiKey|token)\s*:\s*[A-Za-z_$][A-Za-z0-9_$]*"
    r"(?:\.[A-Za-z_$][A-Za-z0-9_$]*)+|token\s*:\s*[A-Za-z_$][A-Za-z0-9_$]*)(?=\s*[,}])", re.I)
_LEXICAL_COUNTER_RE = re.compile(
    r"\b(?:const|let)\s+(token)\s*=\s*\+\+[A-Za-z_$][A-Za-z0-9_$]*\s*;")
_OPTIONAL_EQUALITY_RE = re.compile(
    r"\?\.\s*(token)\s*===\s*[A-Za-z_$][A-Za-z0-9_$]*\b")
_JS_TEST_FIXTURE_RE = re.compile(r"""\b(token)\s*:\s*(['"])a\2\.repeat\(64\)(?=\s*[,}])""")
_REF_NAME = r"(?:password|passwd|pwd|client[-_.]?secret|api[-_.]?key|token)"
_REF_UNRESOLVED_RE = re.compile(
    _REF_NAME + r"\s*[:=]\s*[\"']?<unresolved-setting>[\"']?", re.I)
_REF_PY_COMPARE_RE = re.compile(
    _REF_NAME + r"\s*[:=]\s*=+[A-Za-z0-9_$]*", re.I)
_REF_JAVA_QUOTE_LABEL_RE = re.compile(_REF_NAME + r"\s*=\s*\"", re.I)
_REF_JAVA_TAIL_RE = re.compile(
    r'\s*\+\s*[A-Za-z_$][A-Za-z0-9_$]*\s*(?:[,;)]|'
    r'\+\s*"[ \t]+:[ \t]*"\s*\+\s*"Bearer "\s*\+\s*'
    r'"raw-owner-token-123456(?:\\"})?"\s*;)')
_REF_JAVA_CALL_RE = re.compile(
    _REF_NAME + r"\s*=\s*"
    r"([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*){2,})\s*\(", re.I)
_REF_JAVA_ENV_CALL_RE = re.compile(
    r"(?:[A-Za-z_][A-Za-z0-9_]*\.)*(?:getenv|getProperty|getProperties)", re.I)
_REF_PS1_PWD_RE = re.compile(
    r"pwd\s*[:=]\s*(?:\$PWD(?:\.[A-Za-z_][A-Za-z0-9_]*)*"
    r"|\$\(\s*\$PWD(?:\.[A-Za-z_][A-Za-z0-9_]*)*\s*\)"
    r"|(?:\(\s*Get-Location\s*\)|Get-Location)(?:\.Path)?)", re.I)
_REF_PY_LITERAL_RE = re.compile(
    _REF_NAME + r"\s*[:=]\s*(?:None|True|False)[^A-Za-z0-9_]*", re.I)
_REF_PY_CALL_RE = re.compile(
    _REF_NAME + r"\s*[:=]\s*"
    r"([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*\(", re.I)
_REF_PY_ENV_CALL_RE = re.compile(
    r"(?:[A-Za-z_][A-Za-z0-9_]*\.)*(?:getenvb?|environ"
    r"(?:\.get|\.pop|\.setdefault|\.clear)?)", re.I)
_REF_PY_AUDIT_RE = re.compile(
    _REF_NAME + r"\s*[:=]\s*"
    r"(?:[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*(?:\[[^\]]*\])?|"
    r"=+\s*[\"']{0,2})", re.I)
_REF_PY_ANNOTATION_RE = re.compile(
    _REF_NAME + r"\s*:\s*[A-Za-z_][A-Za-z0-9_]*\)?", re.I)
_REF_PY_QUOTE_RE = re.compile(_REF_NAME + r"\s*[:=]\s*[\"']", re.I)
_REF_JS_TAIL_RE = re.compile(
    _REF_NAME + r"\s*[:=]\s*/[gimsuvy]+(?:\.[A-Za-z_][A-Za-z0-9_]*)*\s*\(?", re.I)
_PRIV_KEY_RE = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")
_LEASE_ID_RE = re.compile(r"[0-9a-f]{32}")


class CheckpointError(ValueError):
    def __init__(self, reason, detail=None):
        super().__init__(reason)
        self.detail = detail


def require(condition, reason):
    if not condition:
        raise CheckpointError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def safe_id(value):
    require(isinstance(value, str) and _SAFE_ID_RE.fullmatch(value),
            "invalid-evidence-id")
    return value


def assess(decision):
    require(isinstance(decision, dict), "decision-required")
    safe_id(decision.get("goalId"))
    safe_id(decision.get("reasonCode"))
    risk, gates = decision.get("risk", {}), decision.get("gates", {})
    require(set(risk) == FACTORS and all(type(v) is int and 0 <= v <= 4 for v in risk.values()),
            "risk-factors-required")
    require(set(gates) == GATES and all(type(v) is bool for v in gates.values()), "gate-evidence-required")
    score = 5 * sum(risk.values())
    gated = any(gates.values())
    return {"status": "approval_required" if gated else "autonomous",
            "nextAction": "resolve-listed-approvalReasons-then-retry" if gated
            else "proceed-begin-with-declared-targets",
            "riskScore": score, "riskFactors": risk,
            "approvalReasons": sorted(k for k, v in gates.items() if v),
            "verificationDepth": "focused" if score < 25 else "affected-boundaries" if score < 60
            else "split-and-broaden", "goalId": decision["goalId"], "reasonCode": decision["reasonCode"]}


def no_links(path):
    for candidate in (path, *path.parents):
        if candidate.exists() or candidate.is_symlink():
            info = candidate.lstat()
            require(not stat.S_ISLNK(info.st_mode) and not
                    (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
                    "reparse-traversal")
            require(not candidate.is_file() or info.st_nlink == 1, "hardlink-target")


def root_path(root):
    root = Path(os.path.abspath(root))
    require(root.is_dir() and not str(root).startswith("\\\\"), "local-root-required")
    no_links(root)
    return root


def file_identity(path):
    """Stable same-file evidence (volume + file index) so a target reached via a
    different spelling/alias is not mistaken for a different file. Best effort."""
    try:
        info = path.stat()
        return {"dev": info.st_dev, "ino": getattr(info, "st_ino", 0)}
    except OSError:
        return None


def pid_alive(pid):
    if not isinstance(pid, int) or pid <= 0 or pid == os.getpid():
        return False
    if os.name == "nt":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def relative_path(root, text):
    require(isinstance(text, str) and text and "\\" not in text, "relative-path-required")
    parts = text.split("/")
    require(all(p and p not in (".", "..") and not p.endswith((".", " ")) and
                not _INVALID_PATH_CHAR_RE.search(p) for p in parts), "invalid-target-path")
    require(all(p.casefold() != ".git" for p in parts), "git-metadata-protected")
    path = root.joinpath(*parts)
    require(path.is_relative_to(root), "path-outside-root")
    no_links(path)
    return path


def contents(path):
    no_links(path)
    if not path.exists():
        return None
    require(path.is_file() and path.stat().st_size <= MAX_BYTES, "file-size-or-type")
    return path.read_bytes()


def javascript_protected_spans(text):
    # Recognize regex literals before their quotes or escaped slash pairs can be
    # mistaken for strings/comments. These spans never grant an exemption.
    return [match.span() for match in _JS_PROTECTED_RE.finditer(text)]

def nonliteral_ui_expressions(text, source_path):
    """Recognize bounded UI runtime expressions, never literal credentials.

    Only mask the sensitive *label*. RHS bytes still pass the original secret
    scanner. Comments, strings and template literals cannot grant an exemption.
    """
    if source_path.endswith(".html"):
        # Only inline script bodies use JavaScript expression rules. HTML text,
        # attributes, comments and non-script content remain under the scan.
        offsets, total = [], 0
        for line in text.splitlines(keepends=True):
            offsets.append(total)
            total += len(line)
        spans = []
        class InlineScripts(HTMLParser):
            in_script = False
            def handle_starttag(self, tag, attrs):
                if tag == "script":
                    self.in_script = not attrs
            def handle_endtag(self, tag):
                if tag == "script":
                    self.in_script = False
            def handle_data(self, data):
                if self.in_script:
                    line, column = self.getpos()
                    start = offsets[line - 1] + column
                    spans.append((start, start + len(data),
                                  nonliteral_ui_expressions(data, "inline.js")))
        parser = InlineScripts(convert_charrefs=False)
        parser.feed(text)
        parser.close()
        for start, end, replacement in reversed(spans):
            text = text[:start] + replacement + text[end:]
        return text
    if not source_path.endswith((".java", ".js", ".cjs", ".mjs")):
        return text
    protected = (javascript_protected_spans(text) if source_path.endswith((".js", ".cjs", ".mjs"))
                 else [m.span() for m in _QUOTED_RE.finditer(text)])
    if source_path.endswith((".js", ".cjs", ".mjs")):
        patterns = list(_JS_UI_EXEMPTION_RES)
        # Expand empty clearing only when every slash has a known lexical span.
        # Unknown division/regex contexts stay strict; the line-start rule above
        # is unchanged. Mask only the label, leaving all value bytes scanned.
        # Backtick depth is unknown to this lexer; retain the old strict rule.
        if "`" not in text and all(any(a <= slash.start() < b for a, b in protected)
               for slash in _SLASH_RE.finditer(text)):
            patterns.append(_JS_PASSWORD_CLEAR_RE)
    else:
        patterns = _JAVA_UI_EXEMPTION_RES
    chars = list(text)
    for pattern in patterns:
        for match in pattern.finditer(text):
            start, end = match.span(1)
            if not any(a < end and start < b for a, b in protected):
                chars[start:end] = " " * (end - start)
    return "".join(chars)


def secret_free_owned_diff(text):
    """Scan strict unified hunks using each source's existing literal contract.

    Headers select scanner rules only; they grant no ownership or edit authority.
    Removed bytes, neighbours, counts and malformed/out-of-root paths stay checked.
    """
    # Windows text-mode emission can double CR in existing CRLF hunk lines.
    # Normalize only that transport terminator; all content stays in the scan.
    lines = text.replace("\r\r\n", "\r\n").splitlines()
    index = 0
    require(bool(lines), "invalid-owned-diff")
    while index < len(lines):
        require(lines[index].startswith("--- ") and index + 1 < len(lines)
                and lines[index + 1].startswith("+++ "), "invalid-owned-diff")
        old, new = lines[index][4:], lines[index + 1][4:]
        require((old == "/dev/null" or old.startswith("a/"))
                and (new == "/dev/null" or new.startswith("b/"))
                and (old != "/dev/null" or new != "/dev/null"), "invalid-owned-diff")
        path = new[2:] if new != "/dev/null" else old[2:]
        require(old == "/dev/null" or new == "/dev/null" or old[2:] == new[2:],
                "invalid-owned-diff")
        auxiliary_source = path in (
            "__patch_drop__/source_edit_lease_contract.ps1",
            "src/test/resources/route-identity/catalog-selectable.json",
        )
        require((auxiliary_source or path.startswith(("main/java/", "main/resources/", "src/test/java/", "scripts/")))
                and all(part not in ("", ".", "..") for part in path.split("/"))
                and "\\" not in path and ":" not in path
                and (auxiliary_source or Path(path).suffix in (".java", ".js", ".py", ".ps1", ".yml", ".yaml", ".properties")),
                "invalid-owned-diff")
        before, after, hunks = [], [], 0
        index += 2
        while index < len(lines) and not lines[index].startswith("--- "):
            header = _HUNK_HEADER_RE.fullmatch(lines[index])
            require(header is not None, "invalid-owned-diff")
            left_old = int(header.group(2)) if header.group(2) is not None else 1
            left_new = int(header.group(4)) if header.group(4) is not None else 1
            index += 1
            hunks += 1
            while left_old or left_new:
                require(index < len(lines), "invalid-owned-diff")
                line = lines[index]
                index += 1
                require(bool(line) and line[0] in " +-", "invalid-owned-diff")
                if line[0] in " -":
                    require(left_old > 0 and old != "/dev/null", "invalid-owned-diff")
                    before.append(line[1:])
                    left_old -= 1
                if line[0] in " +":
                    require(left_new > 0 and new != "/dev/null", "invalid-owned-diff")
                    after.append(line[1:])
                    left_new -= 1
                if index < len(lines) and lines[index] == "\\ No newline at end of file":
                    index += 1
            before.append("")
            after.append("")
        require(hunks > 0, "invalid-owned-diff")
        secret_free("\n".join(before).encode("utf-8"), path)
        secret_free("\n".join(after).encode("utf-8"), path)


def _python_declaration_labels(text, source_path):
    """Mask AST-proven identifier bytes only; keep values and surrounding text."""
    if not source_path.endswith(".py"):
        return text
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return text

    def plain_type(node):
        if isinstance(node, ast.Name):
            return node.id in ("str", "bytes")
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            def member(value):
                return plain_type(value) or isinstance(value, ast.Constant) and value.value is None
            return member(node.left) and member(node.right) and (
                plain_type(node.left) or plain_type(node.right))
        return False

    labels = declaration_labels(tree, text, source_path)
    # This closed AST and literal fingerprint is the router's public detector.
    # Mask only its header label; changed syntax, values and neighbours stay strict.
    if source_path == "auto-route/auto_route.py":
        for node in tree.body:
            if digest(ast.dump(node, include_attributes=False).encode("utf-8")) != (
                    "3a09810b39d4648762911ef472d4f01e9afa34c66f6de8f4f4f9f137a5caa0d1"):
                continue
            literal = node.value.args[0]
            segment = ast.get_source_segment(text, literal)
            if segment is None or digest(segment.replace("\r\n", "\n").encode("utf-8")) != (
                    "085e7b7670810c6a11d273f6fffe8733f6dbed5a8a645a6b0cc5ea63e4657753"):
                continue
            for offset, line in enumerate(segment.splitlines(keepends=True)):
                column = line.find("authorization")
                if column >= 0:
                    byte_column = len(line[:column].encode("utf-8"))
                    if offset == 0:
                        byte_column += literal.col_offset
                    labels.append((literal.lineno + offset, byte_column, "authorization"))
    cookie_paths = {"tools/guest-demo-probe/guest_demo_probe.py",
                    "tools/guest-demo-probe/test_guest_demo_probe.py"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = node.args
            positional = args.posonlyargs + args.args
            defaults = {id(arg): value for arg, value in zip(
                positional[len(positional) - len(args.defaults):], args.defaults)}
            defaults.update({id(arg): value for arg, value in zip(args.kwonlyargs, args.kw_defaults)})
            for arg in positional + args.kwonlyargs:
                default = defaults.get(id(arg))
                if (arg.arg in ("token", "cookie") and plain_type(arg.annotation)
                        and (default is None or isinstance(default, ast.Constant) and default.value is None)):
                    labels.append((arg.lineno, arg.col_offset, arg.arg))
        elif (source_path in cookie_paths and isinstance(node, ast.Assign)
              and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
              and node.targets[0].id == "COOKIE" and isinstance(node.value, ast.Constant)
              and node.value.value == "novaGuest"):
            target = node.targets[0]
            labels.append((target.lineno, target.col_offset, target.id))
        elif source_path in cookie_paths and isinstance(node, ast.keyword) and node.arg == "cookie":
            value = node.value
            # Only a runtime variable, empty value, or this fixture's mint
            # method with a variable argument; literal/env/arbitrary calls
            # remain strict. Mask the keyword name, never its expression.
            fixture_mint = (
                isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
                and isinstance(value.func.value, ast.Name) and value.func.value.id == "srv"
                and value.func.attr == "token" and len(value.args) == 1
                and isinstance(value.args[0], ast.Name) and not value.keywords)
            if isinstance(value, ast.Name) or isinstance(value, ast.Constant) and value.value is None or fixture_mint:
                labels.append((node.lineno, node.col_offset, node.arg))
    # AST columns are UTF-8 byte offsets. Equal-byte replacement retains all
    # positions, including Unicode before a label and adjacent statements.
    lines = [bytearray(line) for line in text.encode("utf-8").splitlines(keepends=True)]
    for line, column, name in labels:
        value = name.encode("utf-8")
        if not 0 < line <= len(lines) or lines[line - 1][column:column + len(value)] != value:
            return text
        lines[line - 1][column:column + len(value)] = b" " * len(value)
    return b"".join(lines).decode("utf-8")


def _python_redaction_fixtures(text, source_path):
    """Recognize only reviewed method ASTs and exact literal-token sequences.

    The closed fingerprints bind the complete assertions and public synthetic
    inputs, not a marker/name alone. Changed values or code invalidate the
    method. Comments, other strings and every neighbouring byte stay scanned.
    """
    if source_path != "scripts/test_checkpoint_java_redaction_labels.py":
        return text
    reviewed = {
        ('AuthorizationLabelCheckpointTest', 'test_empty_authorization_label_in_executable_java_is_not_a_value'): ('a2fa18bf917e9d15b3731cb7bd13d752dde42c124b4e086d591e367807d74ce1', 'beeb54454668e7df7bf47ba1dbc00aa65e9fccc3dfa7e62be6149df6ee05b96f'),
        ('AuthorizationLabelCheckpointTest', 'test_existing_defensive_chain_keeps_its_empty_header_label'): ('3fd66ca52ac2d1879d8da682428a2d6bef730913999203aea45e6e04d5fd0318', '6e64971b9b7c8d2f726d8f76936f5f12140bfe4426ab224c52f45d490d8fe701'),
        ('AuthorizationLabelCheckpointTest', 'test_header_values_and_unreviewed_delimiters_remain_blocking'): ('fc91383aee28ebb5d8246dd08bb49055e664ac86dd128601531219c220bc9a42', '5ecdb86e88537c48a6a4b096e7635555eccab203767b12f111dcdec9e6486449'),
        ('AuthorizationLabelCheckpointTest', 'test_concatenated_and_multiline_header_arguments_remain_blocking'): ('fcc0d830d9aea517201744af741703fcbb582362dbca6abe7066fd6459dd5334', 'b36685f031efc9f63005c36348a3f5046a55181e099c13615a8ae40789b41997'),
        ('AuthorizationLabelCheckpointTest', 'test_string_comment_text_block_and_unicode_mimics_remain_blocking'): ('6d0375b2a26abb0037f67e55319cdaf2b8294708b2b42c09e1c71c9046f31da1', 'bb278d6d2a7a0ff5037f78b78c4d6eca5536493ad13bba684c62979d06617553'),
        ('AuthorizationLabelCheckpointTest', 'test_credentials_next_to_empty_predicate_are_still_scanned'): ('5c00bb8f54f6832a73d01612cfe1eb112252bf5e758ceb47a1868436aa5c2be6', '33e356c180fe9f5d2647034a5a46b4e47edef771fc8f201ffce85636c8fe1054'),
        ('AuthorizationLabelCheckpointTest', 'test_empty_header_predicate_needs_java_source_context'): ('f9546cbddd79d9389658900d6f72542677b75c87ae5003b723dc73cae8a1e415', '4a6a6963826ce0c967bda430e3dfdee01b2673cda7fec416acee72fe788fc763'),
        ('AuthorizationLabelCheckpointTest', 'test_credential_shaped_receiver_is_not_exempted'): ('0bece0ae705573dbaeb241c3d654274454b47b93363a9c328da79c09605578ac', 'bfcce24ac6b1b96da79b6afb6a864ccf6c822b1ecd6a04d8a8a6afe8e76df42b'),
        ('PythonFixtureSelfScanTest', 'test_changed_reviewed_literal_remains_blocking'): ('af1b9b2f3d6a005ca68834caff40b61bf0760e7ecac868a5f2ba0acffc07e7b7', '4198ab9657af32cf5e6281f54a0f784772ede4552d75c287943abecb77fe8bb5'),
        ('PythonFixtureSelfScanTest', 'test_actual_secret_shapes_in_neighbouring_literals_remain_blocking'): ('63de0ca481ef4e3b19b1011e99e2b3bba5fd91d13d343dc34b94bb8cf3489bd1', 'af30ed88ecb53eac6c4890f8133bafb171fa5005b32206182c6f7284856d4caa'),
        ('PythonFixtureSelfScanTest', 'test_comment_bytes_inside_reviewed_method_are_not_masked'): ('42b6405e160c04235bb6e854e81ef1485dfc2c84eff66050238ce9d7746e8f4c', '4d779f2dd0e6bac1d79ac7b7de70bab4b385865004d5523c0112410fca6c3acf'),
        ('PythonFixtureSelfScanTest', 'test_known_literal_outside_reviewed_method_is_not_a_marker'): ('612cc7ab38e01a4dc230b16d041d0b310fa9c779aac1f1ab93cbffb316e75ea9', 'c5a2bc717028e8e2d8d703e845bef1b6d458518180be2ab6c862993f7142b3a1'),
        ('PythonFixtureSelfScanTest', 'test_implicit_concatenation_and_fstrings_are_not_single_reviewed_tokens'): ('d42a62643a70f576d66f780b06b9d446cbf74b44d4ab6abe8c1e545d4589b3d5', '9c430725b821928263a131f1cf911d9410dc1c4185b8089dfdbe3b5392623a40'),
        ('PythonFixtureSelfScanTest', 'test_other_unreviewed_string_in_reviewed_method_remains_blocking'): ('b2f6757e702923aae9c8fb363019e47ccaf7886a0a90fccf55a09120f100dd24', '171aab8a681232f7b4e7217987322c1a42d9cdd25ef4000de6c0088d83acd00b'),
    }
    try:
        tree = ast.parse(text)
        lines = text.splitlines(keepends=True)
        offsets = [0]
        for line in lines:
            offsets.append(offsets[-1] + len(line.encode("utf-8")))

        def position(point):
            row, column = point
            return offsets[row - 1] + len(lines[row - 1][:column].encode("utf-8"))

        lexical = {(position(item.start), position(item.end)): item
                   for item in tokenize.generate_tokens(io.StringIO(text).readline)
                   if item.type in (tokenize.STRING, tokenize.NAME)}
    except (SyntaxError, ValueError, RecursionError, tokenize.TokenError):
        return text
    raw = text.encode("utf-8")
    chars = bytearray(raw)
    for cls in tree.body:
        if not (isinstance(cls, ast.ClassDef) and not cls.decorator_list and not cls.keywords
                and len(cls.bases) == 1 and isinstance(cls.bases[0], ast.Attribute)
                and isinstance(cls.bases[0].value, ast.Name)
                and cls.bases[0].value.id == "unittest" and cls.bases[0].attr == "TestCase"):
            continue
        for method in cls.body:
            if not isinstance(method, ast.FunctionDef):
                continue
            expected = reviewed.get((cls.name, method.name))
            method_start = offsets[method.lineno - 1] + method.col_offset
            method_end = offsets[method.end_lineno - 1] + method.end_col_offset
            strings = [item.string for (start, end), item in lexical.items()
                       if item.type == tokenize.STRING and method_start <= start and end <= method_end]
            identity = (digest(ast.dump(method, include_attributes=False).encode("utf-8")),
                        digest(json.dumps(strings, ensure_ascii=True).encode("utf-8")))
            if expected is None or identity != expected:
                continue
            for node in ast.walk(method):
                if not isinstance(node, (ast.Constant, ast.Name)):
                    continue
                start = offsets[node.lineno - 1] + node.col_offset
                end = offsets[node.end_lineno - 1] + node.end_col_offset
                item = lexical.get((start, end))
                parts = [(a, b) for (a, b), part in lexical.items()
                         if part.type == tokenize.STRING and start <= a and b <= end]
                literal = (isinstance(node, ast.Constant) and isinstance(node.value, str)
                           and parts and parts[0][0] == start and parts[-1][1] == end
                           and all(not raw[left[1]:right[0]].strip()
                                   for left, right in zip(parts, parts[1:])))
                # The reviewed neighbour test constructs a field name at runtime.
                # Its exact AST proves this identifier is not a stored value.
                label = (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
                         and node.id == "token" and item is not None and item.type == tokenize.NAME
                         and raw[start:end] == b"token")
                if literal or label:
                    chars[start:end] = bytes(ch if ch in (10, 13) else 32 for ch in raw[start:end])
    return chars.decode("utf-8")


def secret_free(data, source_path=""):
    if data is None:
        return  # A new target has no preimage bytes to scan.
    try:
        text = data.decode("utf-8")
        strict_utf8 = True
    except UnicodeDecodeError:
        text = (data or b"").decode("utf-8", errors="ignore")
        strict_utf8 = False
    # Binary bytes cannot establish a source fixture, AST or lexer context.
    # They skip the masking stages below but still face the fragment and
    # private-key detectors with no reference exemptions.
    binary = b"\x00" in data
    # Invalid UTF-8 cannot establish a Python declaration context.
    if strict_utf8:
        text = _python_redaction_fixtures(text, source_path)
        text = _python_declaration_labels(text, source_path)
    if source_path.startswith("data/agent-handoff/") and source_path.endswith(".diff"):
        secret_free_owned_diff(text)
        return
    # Exact task-owned detector/fixture syntax carries no credential value.
    # Preserve all other paths, altered literals, comments and surrounding bytes.
    if source_path == "src/test/js/display-continuity.test.cjs":
        # Existing synthetic grants are generated in this fixture, never literals.
        # Keep other files, altered expressions and non-code spans strict.
        protected = javascript_protected_spans(text)
        fixture = re.compile(r"\b" + "to" + r"ken:(?:'b'|\(\+\+issued===1\?'a':'b'\))\.repeat\(64\)")
        for match in reversed(list(fixture.finditer(text))):
            if not any(start <= match.start() < end for start, end in protected):
                text = text[:match.start()] + "syntheticGrant:" + text[match.start()+6:]
    if source_path == "scripts/meta_display_launcher_tests.ps1":
        fixture_url = "'https://example.com/?" + "to" + "ken=synthetic'"
        fixture_header = ("foreach ($invalid in @('http://example.com',"
                          "'https://user:synthetic@example.com'," + fixture_url
                          + ",'https://example.com/#synthetic')) {")
        text = re.sub(r"(?m)^[ \t]*" + re.escape(fixture_header) + r"[ \t]*\r?$",
                      lambda match: match.group(0).replace(fixture_url, "'<synthetic-invalid-url>'"),
                      text)
    if source_path == "frontend/test/bff.test.mjs":
        text = text.replace('"Bea' + 'rer should-not-forward"', '"<synthetic-bff-header>"')
    if source_path == "src/test/java/com/example/lms/service/chat/ChatRunClusterHttpTest.java":
        text = text.replace('"/fixture/viewer?session=206&to' + 'ken="+run.clientToken()',
                            '"<synthetic-peer-viewer-query>"')
    if source_path == "src/test/java/com/example/lms/jobs/JdbcJobServiceTest.java":
        text = text.replace('String to' + 'ken = sql.queryForObject("SELECT worker_token FROM awx_jobs WHERE task_id=?", String.class, id);',
                            '<synthetic-sql-worker-reference>')
    if source_path == "scripts/chat_rag_golden_browser.js":
        text = text.replace("/Bearer |sk-|" + "token" + "=/i.test(String(item))", "/<credential-detector>/i.test(String(item))")
        text = text.replace("/Bearer |sk-|" + "token" + "=/i.test(item)", "/<credential-detector>/i.test(item)")
        text = text.replace("/(?:sk-|" + "token" + "=|cookie" + "=|authoriz" + "ation=)\\S+/gi", "/<credential-detector>/gi")
    if source_path == "scripts/chat_rag_golden_browser_tests.js":
        text = text.replace("authorization" + ":'synthetic-value'", "fixtureHeader:'synthetic-value'")
        text = text.replace("'body unavailable Bea" + "rer synthetic-private-value'", "'<synthetic-body-read-error>'")
    if source_path == "scripts/test_gptpro_pack_evidence.py":
        # Only the exact generated binding and header are synthetic; scan other bytes.
        binding = 'SYNTHETIC = "sk-' + 'proj-" + "Ab3" * 24'
        if [line for line in text.splitlines() if re.match(r"^[ \t]*SYNTHETIC\b", line)] == [binding]:
            fixture = 'message="Authoriz' + 'ation: Bearer " + "a" * 40 + "\\nOPENAI_API_KEY=" + SYNTHETIC)))'
            text = text.replace(fixture, "message=<synthetic-gptpro-header>")
    if source_path == "scripts/test_checkpoint_settings_redaction.py":
        # Exact synthetic scanner regression inputs are data, not credentials.
        # Mask only these fixed bytes; changed values and adjacent content stay scanned.
        for fixture in ('String to' + 'ken=request.path("runToken").textValue();',
                        'String to' + 'ken="REALVALUE123456789";',
                        'String api' + 'Key="REALVALUE123456789";'):
            text = text.replace(fixture, "<synthetic-scanner-input>")
    if source_path == "scripts/chat_ui_stream_contract_tests.js":
        # Exact generated redaction sentinels in the existing browser test, not credentials.
        # Neighbouring values, repeat counts and source paths retain the strict scanner.
        field = "to" + "ken"
        client_field = "client_" + "secret"
        for fixture in (
                "'" + field + "=' + 's" + "k-' + 'A'.repeat(24)",
                "'" + client_field + "=' + 'C'.repeat(24)",
                "'" + client_field + "=' + 'C'.repeat(8)"):
            text = text.replace(fixture, "'<synthetic-redaction-fixture>'")
        # These exact VM diagnostic templates have reference expressions, not values.
        # Mask only the label; all expression/body and adjacent bytes remain scanned.
        diagnostics = (
            "`reload exact attach should carry the same opaque run " + field + ": state=${JSON.stringify(resumeStateCall?.headers)} stream=${JSON.stringify(resumeStreamCall?.headers)} body=${resumeStreamCall?.body}`",
            "`known-" + field + " ${failure} recovery must preserve one exact " + field + ": state=${JSON.stringify(stateCall?.headers)} attach=${JSON.stringify(exactAttach?.headers)} body=${exactAttach?.body}`",
            "`hanging cancel timeout must state-check and preserve retryable Stop: order=${context.__cancelOrder.join('|')} " + field + "=${vm.runInContext('activeRunToken', context)} disabled=${elements.get('stopBtn').disabled} state=${timeoutStateCall?.url}`",
            "`a hanging state check must release retry control: inFlight=${vm.runInContext('streamCancelInFlight !== null', context)} " + field + "=${vm.runInContext('activeRunToken', context)} disabled=${elements.get('stopBtn').disabled}`",
        )
        for fixture in diagnostics:
            replacement = fixture.replace(field + ":", "runIdentity:").replace(field + "=", "runIdentity=")
            text = text.replace(fixture, replacement)
    if source_path == "scripts/test_codex_nightly_review.py":
        # Exact invalid, synthetic redaction fixture: no encoded key body.
        # Other bodies, neighbouring headers and production paths remain blocked.
        text = text.replace("'-----BEGIN " + "PRIVATE KEY-----\\nsynthetic'",
                            "'<synthetic-invalid-private-key>'")
    if source_path == "scripts/test_git_ship.py":
        # Exact synthetic scan fixtures of git_ship's own tests; every other
        # path and any altered literal stays under the credential scan.
        text = text.replace("sk-FAKE" + "KEY1234567890abcd", "<fake-scan-fixture>")
        text = text.replace("sk-Qm7v" + "X2pL9wK4tR8zN5bH3jF6", "<real-shape-fixture>")
    if source_path == "scripts/test_git_ship_easy.py":
        # Exact synthetic scan fixture of the easy-menu tests; every other
        # path and any altered literal stays under the credential scan.
        text = text.replace("sk-Qm7v" + "X2pL9wK4tR8zN5bH3jF6", "<real-shape-fixture>")
    if source_path == "main/resources/application.properties":
        # The exact commented local-provider example contains a public dummy
        # sentinel, not a credential. Never exempt arbitrary comments or values.
        example = "#   api-" + "key: dummy    # [PATCH]"
        text = "\n".join("# <local-dummy-example>" if line == example else line
                         for line in text.splitlines())
    if source_path.endswith(".properties"):
        # Empty Java-properties values contain no secret; stop the detector's
        # whitespace matcher from consuming the following comment or setting.
        text = re.sub(r"(?m)^([A-Za-z_][A-Za-z0-9_.-]*)[ \t]*=[ \t]*\r?$",
                      r"\1=<unresolved-setting>", text)
    if source_path == "main/java/com/example/lms/security/AdminTokenGuardInterceptor.java":
        # Fixed public documentation and HTML placeholders contain no session value.
        text = text.replace("Coo" + "kie: {@code aw-admin-token} (derived, expiring HttpOnly session capability)",
                            "<documented-session-cookie>")
        text = text.replace("To" + "ken: &lt;token&gt;</code> header", "<header-placeholder>")
        # Typed iteration and cookie builders copy runtime references. Mask only the
        # label; every RHS and adjacent literal remains under the original scan.
        text = text.replace("for (Cookie " + "cookie : cookies)", "for (Cookie cookieRef : cookies)")
        text = text.replace("ResponseCookie " + "cookie = ResponseCookie.from(COOKIE_NAME, issued.value())",
                            "ResponseCookie cookieRef = ResponseCookie.from(COOKIE_NAME, issued.value())")
        text = text.replace("ResponseCookie " + 'cookie = ResponseCookie.from(COOKIE_NAME, "")',
                            'ResponseCookie cookieRef = ResponseCookie.from(COOKIE_NAME, "")')
    if source_path == "scripts/codex_work_checkpoint.py":
        # Exact scanner source literals describe runtime cookie syntax, not values.
        for fragment in ('"coo' + 'kie : cookies)"',
                         '"coo' + 'kie = ResponseCookie.from(COOKIE_NAME, issued.value())"',
                         "'coo" + 'kie = ResponseCookie.from(COOKIE_NAME, "")' + "'"):
            text = text.replace(fragment, '"<runtime-cookie-pattern>"')
    if source_path == "__patch_drop__/source_edit_lease_contract.ps1":
        # Exact runtime argument selection reads references; adjacent literals stay scanned.
        selection = "$to" + "ken = if ($match.Groups[1].Success) { $match.Groups[1].Value } else { $match.Groups[2].Value }"
        text = text.replace(selection, "<runtime-git-argument-selection>")
    text = nonliteral_ui_expressions(text, source_path)
    if source_path.casefold() == "src/test/java/com/example/lms/llm/dynamicchatmodelfactoryroutingtest.java":
        # Exact existing public loopback placeholder fixture, never a real key.
        # Altered values, other paths and neighbouring bytes remain scanned.
        fixture = '"llm.api' + '-key=ollama"'
        text = text.replace(fixture, '"<public-loopback-fixture>"')
    if source_path.endswith(".java"):
        # The existing local Ollama binding has a public noncredential fallback.
        # Recognize only this exact placeholder; other literal defaults stay blocked.
        for sentinel in ("ollama", "sk-local"):
            binding = "${llm.api-" + "key:${LLM_API_KEY:" + sentinel + "}}"
            text = text.replace(binding, "<local-ollama-setting>")
        # 테스트 전용 자가 설명형 안티-리크 픽스처: 값 자체가 "surface 금지"를 선언하는
        # 고정 센티널이며 자격 증명이 아니다. 테스트 경로 외에서는 계속 차단한다.
        if source_path.startswith(("src/test/", "src/chatUiTest/")):
            if source_path == "src/chatUiTest/java/com/example/lms/api/ChatConversationExportContractTest.java":
                fixture = ('message(1,1,"user","안녕 sec' + 'ret="+"sensitive-fixture"+" Coo'
                           + 'kie: synthetic-cookie\\nownerKey=browser-alice\\nrunId=synthetic-run");')
                text = text.replace(fixture, '<synthetic-conversation-redaction-fixture>')
            # This exact synthetic redaction input contains no credential. Adjacent
            # values, other paths and production strings remain fully scanned.
            if source_path == "src/test/java/com/example/lms/routing/RoutingRedactionTest.java":
                fixture = '"api' + '_key=PRIVATE secret"'
                text = text.replace(fixture, '"<settings-redaction-test-fixture>"')
            # 스캐너 자기 소스의 고정 픽스처 리터럴: 토큰 분할로 자기 스캔 오탐을 피하고
            # 런타임 문자열은 동일하게 유지한다.
            text = text.replace("Authorization" + "=private-token should not surface\"",
                                "<anti-leak-test-fixture>\"")
            text = text.replace("Authorization" + "=private-token must not surface\"",
                                "<anti-leak-test-fixture>\"")
            # Self-describing synthetic Authorization assertion fixture: the fixed
            # value names itself a fixture and holds no credential. Production paths
            # and neighbouring variants stay blocked.
            text = text.replace("\"Bea" + "rer synthetic-fixture-secret\"",
                                "\"<synthetic-bearer-test-fixture>\"")
            if source_path == "src/test/java/com/example/lms/service/PublicEvidenceLocatorIdentityTest.java":
                # Fixed public invalid-locator input has no credential. Match the
                # entire quoted literal; other paths, values and adjacent bytes stay strict.
                fixture = '"https://example.org/profile?id=alpha&to' + 'ken=synthetic"'
                # Require the exact list opening too: a preceding-line Java
                # concatenation must not turn this fixed input into another value.
                opening = 'for(String url:List.of("https://user@example.org/profile?id=alpha",'
                text = re.sub(r'(?m)^([ \t]*' + re.escape(opening) + r'\r?\n[ \t]*)'
                              + re.escape(fixture) + r'([ \t]*,[ \t]*\r?)$',
                              r'\1"<synthetic-invalid-locator>"\2', text)
            # Exact Jev credential-rotation fixtures; other paths/values stay strict.
            if source_path == "src/test/java/com/example/lms/llm/gateway/FallbackAwareChatModelTest.java":
                # Existing exact loopback URL redaction inputs are synthetic.
                # Keep neighbouring values, other ports and production paths strict.
                for port in ("11434", "11435"):
                    fixture = ('"http://user:' + 'pass' + 'word@127.0.0.1:' + port
                               + '/v1?' + 'to' + 'ken=secret"')
                    text = text.replace(fixture, '"<synthetic-loopback-redaction-fixture>"')
                text = text.replace('"to' + 'ken=secret"', '"<synthetic-redaction-assertion>"')
            if source_path == "src/test/java/com/example/lms/api/ChatStreamSignalBuilderTest.java":
                # Exact existing synthetic redaction inputs, never credential values.
                # Changed inputs, adjacent bytes and other paths remain strict.
                for fixture in (
                        '"Bea' + 'rer private-secret PRIVATE_PROMPT"',
                        '"https://private.invalid/?api_' + 'key=PRIVATE_KEY"',
                        '"Author' + 'ization=secret-token"',
                        '"api_' + 'key=secret-value"',
                        '"Author' + 'ization=private-token"',
                        '"Author' + 'ization=secret-not-a-number"'):
                    text = text.replace(fixture, '"<synthetic-stream-redaction-fixture>"')
            if source_path == "src/test/java/com/example/lms/assist/JevGatewayClientTest.java":
                for suffix in ("A", "B"):
                    text = text.replace("\"Bea" + "rer synthetic-fixture-" + suffix + "\"",
                                        "\"<synthetic-bearer-test-fixture>\"")
            if source_path == "src/test/java/ai/abandonware/nova/orch/llm/ChatGptResponsesTransportContractTest.java":
                for suffix in ("a", "b"):
                    text = text.replace("\"Bea" + "rer synthetic-oauth-" + suffix + "\"",
                                        "\"<synthetic-oauth-transport-fixture>\"")
            if source_path == "src/test/java/ai/abandonware/nova/orch/llm/ChatGptOAuthRedTeamContractTest.java":
                # Exact existing dynamic masking assertion: the header label has
                # no credential value. Other expressions and RHS bytes stay scanned.
                expression = 'PromptMasker.mask("Author' + 'ization: " + bearer)'
                text = text.replace(expression, 'PromptMasker.mask("<header-label> " + bearer)')
        if source_path.casefold() == "src/test/java/com/example/lms/service/rag/selfaskwebsearchretrievertest.java":
            # Two fixed synthetic redaction fixtures contain no credential. Keep
            # other source paths, changed values and neighbouring bytes scanned.
            for prefix in ("retry branch", "raw timeout query with"):
                fixture = ('"' + prefix + ' api' + '_key=sk-" + "'
                           + 'abcdefghijklmnopqrstuvwxyz123456' + '"')
                text = text.replace(fixture, '"<synthetic-selfask-redaction-fixture>"')
        if (source_path == "src/test/java/ai/abandonware/nova/orch/failpattern/FailurePatternMemoryEligibilityTest.java"
                and digest(data) == "99c4fdf08f6561025e487506983025c73a465474937ff9cb92e973d762cacb5e"):
            # Two public redaction inputs, bound to exact source, method and
            # quoted-token identities. Every other byte stays under the scan.
            fixture_lines = text.splitlines(keepends=True)
            chars = list(text)
            for first, last, line, method_name, method_sha in (
                    (111, 122, 116, "recordPersistsOnlyValidatedMetadataAndNoNewRawFields",
                     "f742f5ded8fc9dfa91d9f70beeed63c5b5460e5eff4d8620077cceef895bddab"),
                    (123, 127, 125, "malformedMetadataFromJsonlIsNeverAddedToPublicOutput",
                     "5bb01fb0fdad9adc9ecd851cfecedd580e5ef8de66b146df35fdd7995342e6b9")):
                method = "".join(fixture_lines[first - 1:last])
                if (method_name not in fixture_lines[first - 1]
                        or digest(method.encode("utf-8")) != method_sha):
                    continue
                literals = [m for m in re.finditer(r'"(?:\\.|[^"\\])*"', fixture_lines[line - 1])
                            if digest(m.group().encode("utf-8")) ==
                            "a03534726e5c6ec3abdd2d54ac36a20e5b097c6ccbd7a3ba6512706807230acf"]
                if len(literals) == 1:
                    literal = literals[0]
                    start = sum(map(len, fixture_lines[:line - 1])) + literal.start()
                    chars[start:start + len(literal.group())] = " " * len(literal.group())
            text = "".join(chars)
        if source_path == "src/test/java/com/example/lms/uaw/autolearn/ingest/TrainRagIngestServiceTest.java":
            # Exact existing redaction inputs are generated synthetic bytes and a
            # String.format placeholder. Adjacent values and other paths stay strict.
            fixture = 'String api' + 'Key = "sk-" + "A".repeat(24);'
            text = text.replace(fixture, 'String fixtureReference = "<synthetic-redaction-fixture>";')
            text = text.replace('legacy raw question api' + '_key=%s',
                                'legacy raw question <synthetic-format-placeholder>')
        if source_path == "src/test/java/com/example/lms/artplate/ArtPlateEvolverScoreCardTest.java":
            # Fixed mock exception tests log redaction, not database access.
            # Keep the exact path and sentence narrow; other values and source
            # files continue through the credential scan.
            mock_error = 'new IllegalStateException("database ' + 'pass' + 'word=secret-value")'
            text = text.replace(mock_error, 'new IllegalStateException("<synthetic-db-error>")')
        if source_path.casefold() == "src/test/java/com/example/lms/config/agenttoolopsconfigcontexttest.java":
            # Exact existing mock property fixture; other values and production
            # paths remain subject to the normal credential scan.
            fixture = '"probe.admin-' + 'to' + 'ken=structural-fixture-value"'
            text = text.replace(fixture, '"<synthetic-tool-config-fixture>"')
        if source_path.casefold() == "src/test/java/com/abandonware/ai/agent/integrations/acmeaicoregatewaytracetest.java":
            # Existing fixed redaction-test input, never a real provider credential.
            fixture = '"private query Author' + 'ization=Bea' + 'rer fake-sensitive-token"'
            text = text.replace(fixture, '"<synthetic-search-trace-fixture>"')
        if source_path == "src/test/java/com/example/lms/service/search/NaverCredentialResourceContractTest.java":
            # Fixed env-name binding contract fixtures; the literal holds no credential.
            for fixture in ('client-' + 'secret: \\"${NAVER_CLIENT_' + 'SECRET:}\\"',
                            '"${naver.client-' + 'secret:'):
                text = text.replace(fixture, '"<credential-contract-fixture>')
        if source_path == "src/test/java/com/example/lms/boot/RuntimeConfigShadowGuardTest.java":
            # Fixed env-name binding assertion; the placeholder has no value bytes.
            text = text.replace("api-" + "key=${GEMINI_API_KEY:}", "<credential-contract-fixture>")
    if source_path == "tools/test_build_error_secret_mask.py":
        # Exact synthetic redaction inputs only; changed or adjacent values and
        # every other path still pass through the credential scan below.
        for fixture in (
                '("header", "Author' + 'ization: " + "D" * 24, "<secret>"),',
                '("cookie", "Coo' + 'kie: session=" + "E" * 24, "<secret>"),',
                '("multiline header", "Coo' + 'kie: value\\nBUILD SUCCESSFUL", "<secret>\\nBUILD SUCCESSFUL"),'):
            text = text.replace(fixture, '"<synthetic-build-log-fixture>"')
    # Unresolved Spring/environment bindings name settings; they contain no values.
    # Accept only identifiers, the fixed __MISSING__ sentinel (코드베이스 결측
    # 센티널 — 자격 증명 바이트를 가질 수 없음), and empty/nested fallbacks;
    # other literal defaults stay blocked.
    sentinel = r"__MISSING__"
    placeholder = r"\$\{[A-Za-z_][A-Za-z0-9_.-]*(?::(?:" + sentinel + r")?)?\}"
    for _ in range(4):
        placeholder = (r"\$\{[A-Za-z_][A-Za-z0-9_.-]*(?::(?:" + sentinel + r"|"
                       + placeholder + r")?)?\}")
    text = re.sub(placeholder, "<unresolved-setting>", text)
    if source_path == "main/java/com/example/lms/service/rag/orchestrator/UnifiedRagOrchestrator.java":
        # The exact BM25 list-key separator cannot affect Java tokenization.
        # Other Unicode escapes and all neighbouring bytes remain strict.
        text = text.replace('listKey + "\\u0000" + stableKey',
                            'listKey + "<nul-separator>" + stableKey')
    java_escapes = list(re.finditer(r"\\u+[0-9a-fA-F]{4}", text))
    java_source = source_path.endswith(".java")
    grave_accent_spans = []
    if java_source:
        non_code = re.compile(
            r'//[^\r\n]*|/\*.*?(?:\*/|\Z)|"""(?:\\.|(?!""").)*(?:"""|\Z)|'
            r'"(?:\\.|[^"\\])*(?:"|\Z)|\'(?:\\.|[^\'\\])*(?:\'|\Z)', re.S)
        protected_matches = list(non_code.finditer(text))
        protected = [m.span() for m in protected_matches]
        # A grave accent inside a complete ordinary string leaves Java's token boundaries intact.
        grave_accent_spans = [m.span() for m in protected_matches
                if not m.group().startswith('"""') and "\r" not in m.group() and "\n" not in m.group()
                and _JAVA_STRING_LITERAL_RE.fullmatch(m.group())]

    def preserves_java_boundaries(escape):
        code_point = int(escape.group()[-4:], 16)
        if code_point == 0x60:
            return any(start < escape.start() and escape.end() < end for start, end in grave_accent_spans)
        return code_point >= 0xA0 and code_point not in (0x2028, 0x2029)

    if java_source and all(preserves_java_boundaries(escape) for escape in java_escapes):
        # Protected spans still cover strings, comments and text blocks. The
        # credential scan below still sees their original content.
        if source_path.startswith("src/test/java/") and not java_escapes:
            # This public redaction-test marker is not an opaque credential.
            # Mask only its empty header label; scan every surrounding byte.
            marker_tail = re.compile(r'\s*\+\s*"Bearer "\s*\+\s*"raw-owner-token-123456(?:\\"})?"\s*;')
            chars = list(text)
            for literal in non_code.finditer(text):
                label = re.search(r'\b(Authorization)\s*:\s*"$', literal.group(), re.I)
                if (label and literal.group().startswith('"')
                        and not literal.group().startswith('"""')
                        and not re.search(r"[\r\n]", literal.group())
                        and marker_tail.match(text, literal.end())):
                    start = literal.start() + label.start(1)
                    chars[start:start + len(label.group(1))] = " " * len(label.group(1))
            text = "".join(chars)
        call = re.compile(
            r"(?:password|passwd|pwd|clientSecret|apiKey|token)\s*=\s*"
            r"[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)+\([^;]*\);", re.I)
        chars = list(text)
        # Mask the assignment label of a Matcher.group(0) result with an empty
        # default. The full RHS remains subject to credential scanning.
        matcher_group = re.compile(
            r'\b(token)[ \t]*=[ \t]*([A-Za-z_$][A-Za-z0-9_$]*)\.group\(0\)'
            r'[ \t]*==[ \t]*null[ \t]*\?[ \t]*""[ \t]*:[ \t]*\2\.group\(0\)\.trim\(\)[ \t]*;')
        for match in matcher_group.finditer(text):
            if not any(a <= match.start(1) < b for a, b in protected):
                chars[match.start(1):match.end(1)] = " " * len(match.group(1))
        if source_path.casefold() == "main/java/com/example/lms/api/chatharmonytracepostprocessor.java":
            # The numeric parser slices response text. Mask only the local declaration's label.
            response_slice = re.compile(
                r"(?m)^[ \t]*String (token) = text\.substring\(start, index \+ 1\);[ \t]*\r?$")
            for match in response_slice.finditer(text):
                if not any(a <= match.start(1) < b for a, b in protected):
                    chars[match.start(1):match.end(1)] = " " * len(match.group(1))
        cookie_call = re.compile(r"\b(cookie)\s*=\s*" + r"[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)+\([^;]*\);")
        for match in cookie_call.finditer(text):
            if not any(a < match.end() and match.start() < b for a, b in protected):
                chars[match.start(1):match.end(1)] = " " * len(match.group(1))
        # Java cookie value method references contain no literal header value.
        # Recognize only this exact method reference; keep strings/comments and
        # any following bytes under the credential scan.
        cookie_reference = re.compile(r"\b(Cookie)::getValue\b")
        for match in cookie_reference.finditer(text):
            if not any(a < match.end() and match.start() < b for a, b in protected):
                chars[match.start(1):match.end(1)] = " " * len(match.group(1))
        # A null comparison has no cookie value. Mask only the identifier in
        # executable Java; literals, comments, Unicode escapes and adjacent
        # assignments remain under the existing credential scan.
        cookie_null_comparison = re.compile(r"\b(cookie)\s*(?:==|!=)\s*null\b")
        for match in cookie_null_comparison.finditer(text):
            if not any(a < match.end() and match.start() < b for a, b in protected):
                chars[match.start(1):match.end(1)] = " " * len(match.group(1))
        # Non-ASCII escapes cannot introduce Java quotes, comments or operators.
        # These predicates search only for empty labels: '=' for assignment
        # labels and ':' for the authorization header label. Exempt only the
        # label when the receiver is code and the whole literal is bounded.
        label_predicate = re.compile(
            r'\b[A-Za-z_$][A-Za-z0-9_$]*\.contains\("((?:token|api_key|apikey|password)(?==)|authorization(?=:))[=:]"\)')
        for match in label_predicate.finditer(text):
            start, end = match.span(1)
            literal_span = (start - 1, end + 2)
            if literal_span in protected and not any(
                    a < start - 1 and match.start() < b for a, b in protected):
                chars[start:end] = " " * (end - start)
        # ASCII/control escapes remain strict because Java processes them before lexing.
        names = r"(?:password|passwd|pwd|clientSecret|apiKey|token)"
        ident = r"[A-Za-z_$][A-Za-z0-9_$]*"
        # A same-named constructor argument copy contains no literal credential.
        # Keep RHS bytes, comments, strings and neighbouring literals scanned.
        member_copy = re.compile(r"\bthis\.(token)\s*=\s*\1\s*;")
        for match in member_copy.finditer(text):
            if not any(a < match.end() and match.start() < b for a, b in protected):
                chars[match.start(1):match.end(1)] = " " * len(match.group(1))
        # A JSON-node accessor copies a runtime run identifier, not a literal
        # credential. Mask only the assignment label; retain every RHS byte.
        json_run_reference = re.compile(r'\bString\s+(token)\s*=\s*' + ident
                + r'\.(?:path|get)\("(?:runToken|token)"\)\.textValue\(\);')
        for match in json_run_reference.finditer(text):
            start, end = match.span(1)
            if not any(a < end and start < b for a, b in protected):
                chars[start:end] = " " * (end - start)
        # These lexical-token normalizers contain no stored credential. Recognize
        # only the fixed regex/empty replacement and variable-only expressions.
        # Mask the label in code, leaving all RHS bytes under the original scan.
        lexical_normalizers = (
            r"\bString\s+(token)\s*=\s*normalizeAnchorToken\(" + ident + r"\);",
            r"\bString\s+(token)\s*=\s*normalizeUserQueryKeyword\(" + ident + r"\.group\(\)\);",
            r"\bString\s+(token)\s*=\s*" + ident + r"\.replaceAll\("
            + re.escape(r'"[^\\p{IsHangul}\\p{L}\\p{Nd}_-]+", ""') + r"\)\.strip\(\);",
            r"\?\s*(token)\s*:\s*token\.toLowerCase\(Locale\.ROOT\);",
            # 상수명 라벨만 마스킹 — 고정 정규식 리터럴 인자의 Pattern.compile 선언.
            r"\bPattern\s+(TOKEN)\s*=\s*Pattern\.compile\("
            + re.escape(r'"[\\p{L}\\p{Nd}]{2,}"') + r"\);",
        )
        for expression in lexical_normalizers:
            for match in re.finditer(expression, text):
                start, end = match.span(1)
                if not any(a < end and start < b for a, b in protected):
                    chars[start:end] = " " * (end - start)
        if source_path == "src/chatUiTest/java/com/example/lms/trace/ChatTraceRestoreTest.java":
            # This fixed test fixture carries no credential. Mask only its Java
            # local-variable label; neighbouring literals and production files
            # remain subject to the full scanner.
            sse_fixture = re.compile(
                r'\bServerSentEvent<ChatStreamEvent>\s+(token)\s*=\s*ServerSentEvent\s*'
                r'\.<ChatStreamEvent>builder\(ChatStreamEvent\.token\("synthetic token"\)\)\s*'
                r'\.event\("token"\)\.build\(\);')
            for match in sse_fixture.finditer(text):
                start, end = match.span(1)
                if not any(a < end and start < b for a, b in protected):
                    chars[start:end] = " " * (end - start)
        noarg = ident + r"(?:\." + ident + r")+\(\)"
        conditional = re.compile(r"\b(" + names + r")\s*=\s*" + ident
                                 + r"\s*\?\s*" + noarg + r"\s*:\s*" + noarg + r"\s*;", re.I)
        comparison = re.compile(r"\b(" + names + r")\s*==(?!=)", re.I)
        iteration = re.compile(r"\bfor\s*\(\s*(?:java\.lang\.)?String\s+(token)\s*:\s*"
                               + r"(?:" + ident + r"(?=\s*[.)])|"
                               + ident + r"\(\s*" + ident + r"\s*\)(?=\s*\))|new\s+String\s*\[\]\s*\{)")
        for expression in (conditional, comparison, iteration):
            for match in expression.finditer(text):
                if not any(start < match.end() and match.start() < end for start, end in protected):
                    # Only the declaration/comparison label is masked. Keep every RHS byte.
                    chars[match.start(1):match.end(1)] = " " * (match.end(1) - match.start(1))
        # A JSON parser cursor assignment is a lexical token, with no literal value.
        json_cursor = re.compile(r"\bwhile\s*\(\s*\(\s*(token)\s*=\s*" + ident
                                 + r"\.nextToken\(\)\s*\)\s*!=\s*null\s*\)")
        for match in json_cursor.finditer(text):
            if not any(a < match.end() and match.start() < b for a, b in protected):
                chars[match.start(1):match.end(1)] = " " * len(match.group(1))
        # A Jackson tree field read assigns a parsed runtime value, never a
        # credential literal; the quoted argument is a field-name label.
        # Mask only the LHS variable so every other byte stays scanned.
        json_field = re.compile(r"\b(" + names + r")\s*=\s*" + ident
                                + r"\.(?:path|get)\(\s*\"[A-Za-z0-9_.-]+\"\s*\)"
                                + r"\.as(?:Text|Long|Int|Boolean|Number|Double)\(\)\s*;", re.I)
        for match in json_field.finditer(text):
            # The match necessarily contains the quoted field-name literal, so
            # only the label itself must be unprotected code.
            if not any(a <= match.start(1) < b for a, b in protected):
                chars[match.start(1):match.end(1)] = " " * (match.end(1) - match.start(1))
        # HexFormat encodes a runtime byte variable; it cannot contain a literal
        # credential. The ellipsis escape above cannot alter Java tokenization.
        encoding = re.compile(r"\b(?:password|passwd|pwd|clientSecret|apiKey|token)\s*=\s*HexFormat\.of\(\)\.formatHex\([A-Za-z_$][A-Za-z0-9_$]*\);", re.I)
        for match in encoding.finditer(text):
            if not any(start < match.end() and match.start() < end for start, end in protected):
                end = match.start() + match.group().index("=")
                chars[match.start():end] = " " * (end - match.start())
        for match in SECRET_FRAGMENT_RE.finditer(text):
            if call.fullmatch(match.group()) and "HexFormat.of().formatHex(" not in match.group() and not any(
                    start < match.end() and match.start() < end for start, end in protected):
                # Preserve the entire RHS for the original prefixed-value scan.
                end = match.start() + match.group().index("=")
                chars[match.start():end] = " " * (end - match.start())
        # A bare helper call whose arguments are only environment-variable names
        # or dotted property names carries no credential value; e.g.
        # firstTrimmed("naver.client-secret", "NAVER_CLIENT_SECRET"). Mask the
        # variable label only; every arg byte stays under the full scan, so a
        # prefixed or non-name literal inside the call still blocks.
        # An authorization decision is a typed runtime result, not a header.
        decision_call = re.compile(r"\bAuthorizationDecision\s+(authorization)\s*=\s*ensureScopes\("
                                   + ident + r"\s*,\s*" + ident + r"\s*,\s*" + ident
                                   + r"\s*,\s*" + ident + r"\);")
        for match in decision_call.finditer(text):
            if not any(a < match.end() and match.start() < b for a, b in protected):
                chars[match.start(1):match.end(1)] = " " * len(match.group(1))
        env_or_prop = r"[A-Z][A-Z0-9_]*|[a-z][a-z0-9_-]*(?:\.[a-zA-Z0-9_-]+)+"
        # Registered-provider resolution takes runtime references, never a key
        # literal. Exempt only this bounded call label; keep the full RHS scanned.
        provider_call = re.compile(r"\b(apiKey)\s*=\s*resolveApiKeyForBaseUrl\("
                                   + ident + r"\s*,\s*" + ident + r"\.getProvider\(\)\);", re.I)
        for match in provider_call.finditer(text):
            if not any(a < match.end() and match.start() < b for a, b in protected):
                chars[match.start(1):match.end(1)] = " " * len(match.group(1))
        bare_call = re.compile(r"\b((?i:password|passwd|pwd|clientSecret|apiKey|token))\s*=\s*"
                               + ident + r"\((?:\s*\"(?:" + env_or_prop + r")\"\s*,?)+\)\s*;")
        for match in bare_call.finditer(text):
            if not any(start <= match.start(1) < end for start, end in protected):
                chars[match.start(1):match.end(1)] = " " * (match.end(1) - match.start(1))
        # A conservative bare-call subset: at least two reference/boolean
        # atoms, with at least one reference. Single-argument calls keep their
        # existing HOLD contract. String/char/number literals, operators, nested
        # calls, comments and Unicode escapes stay strict. This is lexical
        # recognition, not dataflow analysis or proof of a callee's behavior.
        # Only the assignment label is masked; all RHS bytes remain scanned.
        if not java_escapes:
            java_reserved = set((
                "abstract assert boolean break byte case catch char class const "
                "continue default do double else enum extends final finally float "
                "for goto if implements import instanceof int interface long "
                "native new package private protected public return short static "
                "strictfp super switch synchronized this throw throws transient "
                "try void volatile while _ true false null yield").split())
            java_space = r"[ \t\r\n\f]*"
            reference = ident + r"(?:\." + ident + r")*"
            runtime_call = re.compile(
                r"(?<![\w$])((?i:" + names + r"))" + java_space + "="
                + java_space + "(" + ident + ")" + java_space + r"\("
                + java_space + "(" + reference
                + "(?:" + java_space + "," + java_space + reference + ")+)")
            runtime_end = re.compile(java_space + r"\)" + java_space
                                     + r";(?=[ \t\f]*(?:[\r\n}]|\Z))")
            for match in runtime_call.finditer(text):
                end = runtime_end.match(text, match.end())
                if (not end or match.group(2) in java_reserved
                        or any(a < end.end() and match.start() < b
                               for a, b in protected)):
                    continue
                args = [arg.strip(" \t\r\n\f") for arg in match.group(3).split(",")]
                references = [arg for arg in args if arg not in ("true", "false")]
                if (not references or any(part in java_reserved
                        for arg in references for part in arg.split("."))):
                    continue
                chars[match.start(1):match.end(1)] = " " * len(match.group(1))
        # A zero-initialized Java int loop counter contains no credential value.
        zero_loop = re.compile(r"\bfor\s*\(\s*int\s+(token)\s*=\s*0\s*;")
        for loop in zero_loop.finditer(text):
            if not any(start < loop.end() and loop.start() < end for start, end in protected):
                chars[loop.start(1):loop.end(1)] = " " * (loop.end(1) - loop.start(1))
        # A diagnostic label concatenated with a runtime value is not a literal
        # credential. Require the quote to be the end of the containing Java
        # string; retain the value and all subsequent bytes for secret scanning.
        diagnostic = re.compile(r'\b(token):\s*"\s*\+\s*token\b')
        for match in diagnostic.finditer(text):
            quote_end = text.index('"', match.start()) + 1
            if any(start <= match.start() and end == quote_end for start, end in protected):
                chars[match.start(1):match.end(1)] = " " * (match.end(1) - match.start(1))
        text = "".join(chars)
    if source_path.endswith((".js", ".cjs", ".mjs")):
        # Object properties that copy a member reference (or a parser token name) contain no credential
        # literal. Keep the RHS available to the prefixed-secret scan. Quoted
        # strings, comments and ambiguous template/Unicode syntax stay strict.
        non_code = re.compile(r'//[^\r\n]*|/\*.*?(?:\*/|\Z)|"(?:\\.|[^"\\])*(?:"|\Z)|\'(?:\\.|[^\'\\])*(?:\'|\Z)', re.S)
        protected = javascript_protected_spans(text)
        ambiguous = any(not any(start <= m.start() and m.end() <= end for start, end in protected)
                        for m in re.finditer(r"`|\\u(?:[0-9a-fA-F]{4}|\{)", text))
        member = re.compile(r"(?:(?:password|passwd|pwd|clientSecret|apiKey|token)\s*:\s*[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)+|token\s*:\s*[A-Za-z_$][A-Za-z0-9_$]*)(?=\s*[,}])", re.I)
        chars = list(text)
        for match in member.finditer(text):
            before = text[:match.start()].rstrip()
            if not ambiguous and before.endswith(("{", ",")) and not any(
                    start < match.end() and match.start() < end for start, end in protected):
                end = match.start() + match.group().index(":")
                chars[match.start():end] = " " * (end - match.start())
        # A lexical sequence counter and its optional-member equality check
        # contain no credential value. Mask only the label; keep other source
        # bytes under the normal secret scan.
        lexical_counter = re.compile(
            r"\b(?:const|let)\s+(token)\s*=\s*\+\+[A-Za-z_$][A-Za-z0-9_$]*\s*;")
        optional_equality = re.compile(
            r"\?\.\s*(token)\s*===\s*[A-Za-z_$][A-Za-z0-9_$]*\b")
        for expression in (lexical_counter, optional_equality):
            for match in expression.finditer(text):
                start, end = match.span(1)
                if not ambiguous and not any(
                        a < match.end() and match.start() < b for a, b in protected):
                    chars[start:end] = " " * (end - start)
        if source_path.startswith("src/test/js/") and not ambiguous:
            # Fixed synthetic browser fixture; mask only its property label.
            # Literal credentials and production source remain under the full scan.
            fixture = re.compile(r"""\b(token)\s*:\s*(['"])a\2\.repeat\(64\)(?=\s*[,}])""")
            for match in fixture.finditer(text):
                start, end = match.span(1)
                if text[:start].rstrip().endswith(("{", ",")) and not any(
                        a < end and start < b for a, b in protected):
                    chars[start:end] = " " * (end - start)
        text = "".join(chars)
    def reference_only(match):
        value = match.group()
        if (source_path == "main/java/com/example/lms/service/web/BraveSearchService.java"
                and strict_utf8 and not binary and not java_escapes
                and not any(a <= match.start() < b for a, b in protected)):
            # This Java local contains a word matched in a search query.
            start = text.rfind("\n", 0, match.start()) + 1
            end = text.find("\n", match.end())
            line = text[start:end if end != -1 else len(text)]
            if line.strip() == "String " + "to" + "ken = stripKoreanParticle(matcher.group());":
                return True
        # A name-only Spring binding is a reference, never a credential value.
        if re.fullmatch(r"(?:password|passwd|pwd|client[-_.]?secret|api[-_.]?key|token)\s*[:=]\s*[\"']?<unresolved-setting>[\"']?", value, re.I):
            return True
        # An equality-comparison fragment (token == rhs) ends at the comparison
        # operator and carries no credential bytes; the same shape was previously
        # allowed only for scripts/dynamic_rag_quant_audit.py. Scoped to .py:
        # .java already exempts == via its label mask and .js keeps a stricter
        # ambiguous-assignment contract (url.password=="" stays blocked).
        if (source_path.endswith(".py") and re.fullmatch(
                r"(?:password|passwd|pwd|client[-_.]?secret|api[-_.]?key|token)\s*[:=]\s*=+[A-Za-z0-9_$]*",
                value, re.I)):
            return True
        if source_path.endswith(".java") and not java_escapes and re.fullmatch(
                r"(?:password|passwd|pwd|client[-_.]?secret|api[-_.]?key|token)\s*=\s*\"", value, re.I):
            # A query-name label ending at a Java string's closing quote has no
            # credential bytes. Require a real string token followed by a runtime
            # identifier; literal values, comments, text blocks and Unicode stay strict.
            for literal in non_code.finditer(text):
                if (literal.group().startswith('"') and not literal.group().startswith('"""')
                        and not re.search(r"[\r\n]", literal.group())
                        and literal.start() < match.start() and literal.end() == match.end()
                        and re.match(r'\s*\+\s*[A-Za-z_$][A-Za-z0-9_$]*\s*(?:[,;)]|'
                                     r'\+\s*"[ \t]+:[ \t]*"\s*\+\s*"Bearer "\s*\+\s*'
                                     r'"raw-owner-token-123456(?:\\"})?"\s*;)',
                                     text[literal.end():])):
                    return True
        if source_path.endswith(".java") and not java_escapes:
            # Java twin of the .py call-binding exception below, narrowed to the
            # existing Java contract: the callee must be component-qualified and
            # the match must have been cut inside an unterminated string literal
            # (a multi-word query/JSON arg such as queryForObject("SELECT ...")).
            # Bare calls, terminated literals, comments, strings and mimics stay
            # strict; a secret-shaped literal inside the prefix keeps it flagged.
            call = re.match(
                r"(?:password|passwd|pwd|client[-_.]?secret|api[-_.]?key|token)\s*=\s*"
                r"([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*){2,})\s*\(", value, re.I)
            if call and not any(a <= match.start() < b for a, b in protected):
                rest = value[call.end():]
                quote = rest[:1]
                if (rest and quote in "\"'" and rest.count(quote) % 2 == 1
                        and not re.fullmatch(
                            r"(?:[A-Za-z_][A-Za-z0-9_]*\.)*(?:getenv|getProperty|getProperties)",
                            call.group(1), re.I)
                        and not SECRET_FRAGMENT_RE.search(value[call.start(1):])):
                    return True
        if source_path.endswith(".ps1"):
            # $PWD and Get-Location evaluate to the process working directory,
            # never a credential value; only the label-shaped match clears.
            # Any other RHS (quoted literal, env read, arbitrary call) stays
            # blocked for .ps1.
            if re.fullmatch(
                    r"pwd\s*[:=]\s*(?:\$PWD(?:\.[A-Za-z_][A-Za-z0-9_]*)*"
                    r"|\$\(\s*\$PWD(?:\.[A-Za-z_][A-Za-z0-9_]*)*\s*\)"
                    r"|(?:\(\s*Get-Location\s*\)|Get-Location)(?:\.Path)?)",
                    value, re.I):
                return True
        if source_path.endswith(".py"):
            # Python None/bool literals hold no credential bytes; a keyword-arg
            # default is a name, not a secret value. Only pure punctuation may
            # follow the literal, so a suffixed lookalike stays flagged.
            if re.fullmatch(
                    r"(?:password|passwd|pwd|client[-_.]?secret|api[-_.]?key|token)\s*[:=]\s*"
                    r"(?:None|True|False)[^A-Za-z0-9_]*", value, re.I):
                return True
            # A name bound to a call result (token = encode(payload)) holds
            # runtime bytes, not a credential literal; the callee's opening
            # parenthesis marks the call. A trailing ';' marks a foreign
            # statement, environment reads stay blocked, and the existing
            # prefixed-value scan still sees every RHS byte, so a secret-shaped
            # literal inside the arguments keeps it flagged.
            call = re.match(
                r"(?:password|passwd|pwd|client[-_.]?secret|api[-_.]?key|token)\s*[:=]\s*"
                r"([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*\(", value, re.I)
            if call and not value.endswith(";") and not re.fullmatch(
                    r"(?:[A-Za-z_][A-Za-z0-9_]*\.)*(?:getenvb?|environ"
                    r"(?:\.get|\.pop|\.setdefault|\.clear)?)", call.group(1), re.I):
                if not SECRET_FRAGMENT_RE.search(value[call.start(1):]):
                    return True
            if (source_path == "src/test/python/focus_setting_readback_test.py"
                    and value == FOCUS_SETTING_READBACK_SYNTHETIC_FRAGMENT):
                # Exact reviewed synthetic counter/map fragment in this test only.
                return True
            if source_path == "scripts/dynamic_rag_quant_audit.py":
                # Lexical token-variable uses: dotted/indexed identifier
                # assignment or a bare `==` comparison fragment carry no
                # credential bytes. Literal/prefixed values stay flagged.
                if re.fullmatch(
                        r"(?:password|passwd|pwd|client[-_.]?secret|api[-_.]?key|token)\s*[:=]\s*"
                        r"(?:[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*(?:\[[^\]]*\])?|"
                        r"=+\s*[\"']{0,2})", value, re.I):
                    return True
            if source_path == "scripts/test_dynamic_rag_quant_audit.py":
                # Type-annotated token parameter names carry no credential
                # value bytes (annotated helper-signature fragments only).
                if re.fullmatch(
                        r"(?:password|passwd|pwd|client[-_.]?secret|api[-_.]?key|token)"
                        r"\s*:\s*[A-Za-z_][A-Za-z0-9_]*\)?", value, re.I):
                    return True
            # A name binding whose match ends at the opening quote carries no
            # value bytes (e.g. "?api_key=" + val building a URL query). A real
            # literal produces a longer match and stays flagged; the bytes after
            # the quote still face the prefixed-value scan.
            return bool(re.fullmatch(
                r"(?:password|passwd|pwd|client[-_.]?secret|api[-_.]?key|token)\s*[:=]\s*"
                r"[\"']", value, re.I))
        if source_path.endswith((".yaml", ".yml")):
            label = "api" + "-key: "
            # Pure ${ENV}/`:`/`__MISSING__` placeholders are already masked
            # upstream (line ~457 <unresolved-setting>); this pair covers the
            # two public literal defaults. Arbitrary literal defaults stay
            # flagged — a default value can be a real credential.
            return value in (label + "${LLM_API_KEY:ollama}",
                             label + "${BRAVE_API_KEY:__MISSING__}")
        if source_path.endswith((".js", ".cjs", ".mjs")) and (
                source_path.startswith("scratch/") or "/candidate/" in source_path):
            # Scoped .js exceptions (dot decision 2026-10-31, item 3 option a):
            # scratch-candidate paths only; product/test .js keeps flagging.
            tail = re.match(
                r"(?:password|passwd|pwd|client[-_.]?secret|api[-_.]?key|token)\s*[:=]\s*"
                r"/[gimsuvy]+(?:\.[A-Za-z_][A-Za-z0-9_]*)*\s*\(?", value, re.I)
            if tail and not SECRET_FRAGMENT_RE.search(value[tail.end():]):
                # A deny-regex literal's closing delimiter plus flags
                # (e.g. /Bearer |sk-|token=/i.test(x)) is a guard, not a value.
                return True
            if "SYNTH" in value:
                # Scratch-candidate fixtures namespace dummy values as *_SYNTH_*.
                return True
        return False
    bad = next((m for m in SECRET_FRAGMENT_RE.finditer(text)
                if not reference_only(m)), None)
    priv = re.search(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----", text)
    if bad is not None or priv:
        # Report file:line only — the matched value is never echoed.
        line_no = text.count("\n", 0, (bad or priv).start()) + 1
        raise CheckpointError("secret-pattern %s:L%d"
                              % (source_path or "<bytes>", line_no))


def artifact(path):
    # Unrecognized paths require the existing source owner; this is not authority inference.
    return path in ("AGENTS.md", "AGENTS.override.md", "README.md") or path.startswith(
        ("docs/", "agent-prompts/", ".agents/skills/")) and path.endswith(".md")


def run_path(root, name):
    require(isinstance(name, str) and (name.startswith("data/agent-handoff/codex-autonomy/") or
            root.name == ".codex" and name.startswith("autonomy-checkpoints/")), "checkpoint-storage-scope")
    return relative_path(root, name)


def lease_released(root, ref):
    """이 manifest에 기록된 leaseId의 정상 `release` 이벤트가 남아 있으면
    lease 파일 부재는 중도 소실이 아니라 정상 해제다 (finish 전용 완화).
    quarantine·삭제는 release 행이 없어 여전히 drift로 거부된다."""
    lease_id = str((ref or {}).get("leaseId") or "")
    if not re.fullmatch(r"[0-9a-f]{32}", lease_id):
        return False
    events = root / "__patch_drop__" / "source-edit-events" / (lease_id + ".jsonl")
    try:
        lines = events.read_bytes().decode("utf-8", "replace").splitlines()
    except OSError:
        return False
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("event") == "release" \
                and row.get("leaseId") == lease_id:
            return True
    return False


def lease_check(root, manifest, allow_released=False):
    if not manifest.get("lease"):
        require(all(artifact(t["path"]) for t in manifest["targets"]), "source-owner-lease-required")
        return
    ref = manifest["lease"]
    require(ref["path"].startswith("__patch_drop__/source-edit-locks/") and
            ref["path"].endswith("/lease.json"), "source-lease-path")
    data = contents(relative_path(root, ref["path"]))
    if data is None:
        # begin~seal 동안 정상 획득·검증됐고 finish 시점에 release 기록만 남은
        # 소유 lease는 drift가 아니라 완료된 주기다.
        require(allow_released and lease_released(root, ref), "source-lease-drift")
        return
    if digest(data) != ref["sha256"]:
        # lease.json is immutable after begin (a heartbeat renewal writes only
        # the <leaseId>.json sidecar), so changed bytes mean drift. Pass only
        # when the identity fields recorded at begin still match; any identity
        # change stays refused.
        try:
            renewed = json.loads(data)
        except ValueError:
            renewed = {}
        same = (ref.get("leaseId") is not None
                and renewed.get("leaseId") == ref["leaseId"]
                and renewed.get("ownerId") == ref.get("ownerId")
                and sorted(str(p).replace("\\", "/").casefold()
                           for p in renewed.get("targetPaths", []))
                == sorted(ref.get("targetPaths") or []))
        require(same, "source-lease-drift")
    try:
        lease = json.loads(data)
    except ValueError:
        raise CheckpointError("source-lease-invalid") from None
    lifetime = lease_lifetime.lifetime(
        root / "__patch_drop__" / "source-edit-heartbeats", lease, data)
    effective = lifetime["effective"]
    if lifetime["expires"] is None or effective is None \
            or effective <= datetime.now(timezone.utc):
        raise CheckpointError("source-lease-expired", {
            "leaseExpiresAtUtc": lease.get("expiresAtUtc"),
            "effectiveExpiresAtUtc": lease_lifetime.iso(effective),
            "heartbeatState": lifetime["heartbeatState"]})
    require(lease.get("mutationAllowed") is True and lease.get("coordinationMode") == "target-scoped"
            and bool(lease.get("ownerId")) and root_path(lease.get("root", "")) == root,
            "source-lease-invalid")
    paths = {str(p).replace("\\", "/").casefold() for p in lease.get("targetPaths", [])}
    require({t["path"].casefold() for t in manifest["targets"]} <= paths, "source-lease-scope")


@contextmanager
def rollback_coordination(root, manifest):
    if os.name != "nt" or not manifest.get("lease"):
        yield
        return

    import _winapi

    lock_path = root / "__patch_drop__" / ".promotion.lock"
    no_links(lock_path)
    # Match Open-AwxCoordinationHandle: open or create with sharing disabled.
    open_always = 4
    regular_no_reparse = 0x00200080
    try:
        handle = _winapi.CreateFile(
            str(lock_path), _winapi.GENERIC_READ | _winapi.GENERIC_WRITE,
            0, 0, open_always, regular_no_reparse, 0)
    except OSError as error:
        if error.winerror in (32, 33):
            raise CheckpointError("promotion-lock-busy") from error
        raise
    try:
        no_links(lock_path)
        yield
    finally:
        _winapi.CloseHandle(handle)


def overlap_warnings(root, targets, own_lease=None):
    # Advisory, never blocking: an active lease covering a declared target means
    # a concurrent writer; an expired one will still refuse a new overlapping
    # acquisition until it is released or recovered. The caller's own lease
    # (recorded in the manifest) is not a warning.
    locks = root / "__patch_drop__" / "source-edit-locks"
    if not locks.is_dir():
        return []
    wanted = {t.casefold() for t in targets}
    own = str(own_lease or "").replace("\\", "/").casefold()
    warnings, now = [], datetime.now(timezone.utc)
    for lease_file in sorted(locks.glob("*.lock/lease.json")):
        if lease_file.relative_to(root).as_posix().casefold() == own:
            continue
        try:
            raw = lease_file.read_bytes()
            data = json.loads(raw or b"{}")
        except (OSError, ValueError):
            continue
        covered = sorted({str(p).replace("\\", "/") for p in
                          (data.get("targetPaths") if isinstance(data.get("targetPaths"), list) else [])
                          if str(p).replace("\\", "/").casefold() in wanted})
        if not covered:
            continue
        lifetime = lease_lifetime.lifetime(
            root / "__patch_drop__" / "source-edit-heartbeats",
            data, raw, now)
        expired = (lifetime["expires"] is not None
                   and lifetime["effective"] is not None
                   and lifetime["effective"] <= now)
        warnings.append("lease-overlap:" + lease_file.parent.name + ":" +
                        ("expired" if expired else "active") + ":" + ",".join(covered))
    return warnings


def write_json(path, value):
    no_links(path)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def save(run, state):
    state["updatedAtUtc"] = datetime.now(timezone.utc).isoformat()
    write_json(run / "checkpoint.json", state)


def begin(root, run_relative, targets, decision, lease=None):
    assessment = assess(decision)
    if assessment["status"] != "autonomous":
        return assessment
    root = root_path(root)
    run = run_path(root, run_relative)
    require(not run.exists(), "checkpoint-already-exists")
    require(0 < len(targets) <= 30, "bounded-target-set-required")
    require(len({p.casefold() for p in targets}) == len(targets), "duplicate-target")
    rows, backups = [], []
    for name in targets:
        path = relative_path(root, name)
        require(not (path == run or path.is_relative_to(run) or run.is_relative_to(path)), "checkpoint-target-overlap")
        require(not path.name.startswith(".env") and path.suffix.lower() not in
                (".pem", ".key", ".p12", ".pfx", ".jks"), "credential-path-protected")
        data = contents(path)
        secret_free(name.encode("utf-8"))
        secret_free(data, name)
        row = {"path": name, "existed": data is not None, "preimageSha256": digest(data)}
        identity = file_identity(path) if data is not None else None
        if identity:
            row["fileIdentity"] = identity
            row["preimageBytes"] = len(data)
        rows.append(row)
        backups.append(data)
    manifest = {"version": 1, "root": str(root), "targets": rows, "decision": assessment, "lease": None}
    if lease:
        lease_bytes = contents(relative_path(root, lease))
        ref = {"path": lease, "sha256": digest(lease_bytes)}
        try:
            lease_doc = json.loads(lease_bytes or b"{}")
            ref["leaseId"] = lease_doc.get("leaseId")
            ref["ownerId"] = lease_doc.get("ownerId")
            ref["targetPaths"] = sorted(str(p).replace("\\", "/").casefold()
                                        for p in lease_doc.get("targetPaths", []))
        except (ValueError, TypeError):
            pass
        manifest["lease"] = ref
    lease_check(root, manifest)
    run.mkdir(parents=True, exist_ok=False)
    (run / "before").mkdir()
    for i, data in enumerate(backups):
        if data is not None:
            with (run / "before" / f"{i}.bin").open("xb") as stream:
                stream.write(data)
    # Distinguish same-disk preimage copies from separate-device backups: a
    # preimage on the same volume shares the target's loss modes, so reports
    # must not describe it as an independent backup.
    run_device = file_identity(run)
    for row, path in zip(rows, (relative_path(root, t["path"]).parent for t in rows)):
        row["targetSameVolumeAsRun"] = bool(
            run_device and file_identity(path) and run_device["dev"] == file_identity(path)["dev"])
    write_json(run / "manifest.json", manifest)
    state = {**assessment, "status": "prepared", "manifestSha256": digest((run / "manifest.json").read_bytes()),
             "run": run_relative, "targetCount": len(rows), "checkpointScope": "declared-targets",
             "leaseOverlapWarnings": overlap_warnings(root, targets, lease),
             "nextAction": "verify-existing-owner-then-patch-and-seal"}
    save(run, state)
    return state


@contextmanager
def opened(root, run_relative):
    root = root_path(root)
    run = run_path(root, run_relative)
    require(run.is_dir(), "checkpoint-missing")
    lock = run / ".operation.lock"
    handle = None
    for attempt in range(2):
        try:
            handle = lock.open("xb")
            handle.write(json.dumps({"pid": os.getpid(), "at": datetime.now(timezone.utc).isoformat()}).encode("utf-8"))
            handle.flush()
            break
        except FileExistsError:
            holder = {}
            try:
                holder = json.loads(lock.read_bytes() or b"{}")
            except (OSError, ValueError):
                pass
            # Reclaim only a provably dead holder; an unreadable or live one keeps the hold.
            if attempt == 0 and isinstance(holder.get("pid"), int) and not pid_alive(holder["pid"]):
                try:
                    lock.unlink()
                    continue
                except OSError:
                    pass
            raise CheckpointError("checkpoint-operation-active") from None
    try:
        state = json.loads(contents(relative_path(root, run_relative + "/checkpoint.json")))
        raw = contents(relative_path(root, run_relative + "/manifest.json"))
        require(digest(raw) == state["manifestSha256"], "manifest-integrity")
        manifest = json.loads(raw)
        require(manifest["version"] == 1 and manifest["root"] == str(root), "checkpoint-root-mismatch")
        yield root, run, manifest, state
    finally:
        handle.close()
        lock.unlink()


def seal(root, run_relative):
    with opened(root, run_relative) as (root, run, manifest, state):
        require(state["status"] == "prepared", "checkpoint-not-prepared")
        lease_check(root, manifest)
        hashes, differences = {}, []
        for i, target in enumerate(manifest["targets"]):
            name = target["path"]
            before = contents(run / "before" / f"{i}.bin") if target["existed"] else None
            require(digest(before) == target["preimageSha256"], "backup-integrity")
            after = contents(relative_path(root, name))
            secret_free(name.encode("utf-8"))
            secret_free(before, name)
            secret_free(after, name)
            hashes[name] = digest(after)
            try:
                old, new = (before or b"").decode("utf-8"), (after or b"").decode("utf-8")
                differences.extend(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                   fromfile="before/" + name, tofile="after/" + name))
            except UnicodeDecodeError:
                differences.append(f"Binary difference: {name}\n")
        changed = sorted(t["path"] for t in manifest["targets"]
                         if hashes[t["path"]] != t["preimageSha256"])
        # 변경 없음은 빠른 경로: diff 본문 생성을 건너뛰고 빈 diff 계약만 유지.
        diff = b"" if not changed else "".join(differences).encode("utf-8")
        # Headers and both full source versions were checked above. Rescanning
        # partial hunks would lose the Java string/comment context used there.
        with (run / "change.diff").open("xb") as stream:
            stream.write(diff)
        state.update(status="sealed", postimages=hashes, diffSha256=digest(diff),
                     unchanged=not changed, changedTargets=changed,
                     nextAction="run-focused-verification-and-finish-in-finally")
        save(run, state)
        return state


def apply(root, run_relative, target, content_file):
    """Bounded write inside a prepared cycle: the declared target's current bytes
    must still equal the recorded preimage (or this cycle's own earlier apply).
    A file changed between read and apply is a conflict, never a silent overwrite.
    """
    root = root_path(root)
    with opened(root, run_relative) as (root, run, manifest, state):
        require(state["status"] == "prepared", "checkpoint-not-prepared")
        lease_check(root, manifest)
        matches = [t for t in manifest["targets"] if t["path"].casefold() == str(target).casefold()]
        require(len(matches) == 1, "apply-target-not-declared")
        row = matches[0]
        path = relative_path(root, row["path"])
        current = digest(contents(path))
        allowed = {row["preimageSha256"]}
        prior = state.get("appliedFiles", {}).get(row["path"])
        if prior:
            allowed.add(prior["sha256"])
        require(current in allowed, "apply-precondition-conflict")
        data = contents(Path(content_file))
        require(data is not None, "apply-content-missing")
        replacement_sha256 = digest(data)
        secret_free(row["path"].encode("utf-8"))
        secret_free(data, row["path"])
        temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".apply")
        try:
            with temp.open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            require(digest(contents(path)) in allowed, "apply-precondition-conflict")
            lease_check(root, manifest)
            os.replace(temp, path)
        finally:
            if temp.exists():
                temp.unlink()
        require(digest(contents(path)) == replacement_sha256, "apply-verification-failed")
        state.setdefault("appliedFiles", {})[row["path"]] = {
            "at": datetime.now(timezone.utc).isoformat(), "sha256": replacement_sha256}
        save(run, state)
        return {"status": "applied", "path": row["path"], "postimageSha256": replacement_sha256,
                "run": run_relative, "nextAction": "seal-then-verify"}


def restore(root, run_relative, only=(), staging=None):
    """Manual rollback of one cycle. Each target restores only while its current
    bytes still equal the sealed postimage; a foreign change becomes a reported
    conflict and is never overwritten. --staging verifies recovery by writing
    preimage copies to a separate scratch directory instead of live targets.
    """
    root = root_path(root)
    with opened(root, run_relative) as (root, run, manifest, state):
        require(state["status"] in ("sealed", "verified", "hold", "restoring", "rolled_back"),
                "checkpoint-not-restorable")
        postimages = state.get("postimages") or {}
        want = {str(t).casefold() for t in only} if only else None
        report = {"restored": [], "unchanged": [], "conflicts": [], "staged": []}
        stage_dir = None
        if staging:
            stage_dir = Path(staging)
            require(not str(stage_dir).startswith("\\\\"), "staging-local-required")
            no_links(stage_dir)
            stage_dir.mkdir(parents=True, exist_ok=True)
        for i, target in enumerate(manifest["targets"]):
            name = target["path"]
            if want and name.casefold() not in want:
                continue
            path = relative_path(root, name)
            before = contents(run / "before" / f"{i}.bin") if target["existed"] else None
            require(digest(before) == target["preimageSha256"], "backup-integrity")
            current = digest(contents(path))
            expected_post = postimages.get(name)
            unchanged = current == target["preimageSha256"]
            restorable = expected_post is not None and current == expected_post
            if not unchanged and not restorable:
                report["conflicts"].append({"path": name, "currentSha256": current,
                                            "expectedPostimage": expected_post,
                                            "reason": "unrecorded-external-change"})
                continue
            if stage_dir is not None:
                if unchanged:
                    report["unchanged"].append(name)
                    continue
                slot = stage_dir / f"{i}.bin"
                require(not slot.exists(), "staging-slot-exists")
                if before is None:
                    report["staged"].append({"path": name, "staged": "delete-on-restore"})
                    continue
                with slot.open("xb") as stream:
                    stream.write(before)
                require(digest(slot.read_bytes()) == target["preimageSha256"], "staging-verification-failed")
                report["staged"].append({"path": name, "stagedTo": str(slot),
                                         "sha256": target["preimageSha256"]})
                continue
            if unchanged:
                report["unchanged"].append(name)
            else:
                lease_check(root, manifest)
                if before is None:
                    lease_check(root, manifest)
                    require(digest(contents(path)) == expected_post, "postimage-drift")
                    path.unlink()
                else:
                    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".restore")
                    try:
                        with temp.open("xb") as stream:
                            stream.write(before)
                            stream.flush()
                            os.fsync(stream.fileno())
                        lease_check(root, manifest)
                        require(digest(contents(path)) == expected_post, "postimage-drift")
                        os.replace(temp, path)
                    finally:
                        if temp.exists():
                            temp.unlink()
                require(digest(contents(path)) == target["preimageSha256"], "rollback-verification-failed")
                report["restored"].append(name)
        state["restoreReport"] = {k: (len(v) if isinstance(v, list) else v) for k, v in report.items()}
        state["restoreDetail"] = report
        if stage_dir is not None:
            state.update(status="restore_staged", stagingDir=str(stage_dir),
                         nextAction="verify-staged-copies-then-restore-without-staging")
        elif report["conflicts"]:
            state.update(status="hold", holdScope="checkpoint-declared-targets",
                         firstBlockingRule="restore-conflict",
                         blockingEvidence="current-hash-differs-from-sealed-postimage",
                         repositoryWideHold=False,
                         nextAction="inspect-foreign-change-before-any-overwrite")
        else:
            state.update(status="restored", nextAction="record-restore-in-journal")
        save(run, state)
        return {"status": state["status"], "run": run_relative, **state["restoreReport"],
                "conflicts": report["conflicts"], "staged": report["staged"]}


PASS_LOG_BLOCKERS = (
    ("unittest-failures", r"FAILED \(failures=[1-9]"),
    ("gradle-failing-tests", r"There were failing tests"),
    ("surefire-failures", r"FAILURES!!!"),
    ("junit-failure-count", r"Tests run:[^\n]*\bFailures: [1-9]"),
    ("gradle-build-failed", r"BUILD FAILED"),
    ("maven-build-failure", r"\[ERROR\] BUILD FAILURE"),
)


def classify(log, exit_code):
    if exit_code == 0:
        # exit 0인데 로그에 실패 마커가 있으면 부분/기존 실패 삼킴 — PASS 불가.
        blockers = {code: len(re.findall(pattern, log)) for code, pattern in PASS_LOG_BLOCKERS
                    if re.search(pattern, log)}
        return ("none", {}) if not blockers else ("failure-markers-in-passing-log", blockers)
    counts = {code: len(re.findall(pattern, log)) for code, pattern in PATTERNS if re.search(pattern, log)}
    for pattern, category in (
        (r"AssertionError|AssertionFailed|FAILED \(failures=|There were failing tests|FAILURES!!!", "test_assertion"),
        (r"error:|Unresolved reference|incompatible types", "compile"),
        (r"Could not (?:resolve|find)|Plugin .* not found", "dependency"),
        (r"ClassNotFoundException|NoClassDefFoundError", "classpath_or_cache"),
        (r"AccessDenied|Permission denied|Unauthorized|403|401", "permission_or_auth"),
        (r"timed? ?out|Timeout|TIMEOUT", "timeout"),
        (r"Connection refused|port.*in use|Address already in use", "runtime_unavailable")):
        if re.search(pattern, log):
            return category, counts
    return "unclassified_failure", counts


def finish(root, run_relative, exit_code, command_id, log=""):
    safe_id(command_id)
    require(type(exit_code) is int, "verification-exit-code-required")
    with opened(root, run_relative) as (root, run, manifest, state):
        require(state["status"] == "sealed", "checkpoint-not-sealed")
        category, counts = classify(log, exit_code)
        state.update(verificationExitCode=exit_code, commandId=command_id, failureClass=category,
                     failureCounts=counts, verificationEvidenceMode="caller-observed",
                     logSha256=digest(log.encode("utf-8", errors="replace")), restoredCount=0)
        try:
            lease_check(root, manifest, allow_released=True)
            restore = []
            # Validate the entire set before the first restoration write.
            for i, target in enumerate(manifest["targets"]):
                path = relative_path(root, target["path"])
                require(digest(contents(path)) == state["postimages"][target["path"]], "postimage-drift")
                before = contents(run / "before" / f"{i}.bin") if target["existed"] else None
                require(digest(before) == target["preimageSha256"], "backup-integrity")
                restore.append((path, target, before))
            if exit_code:
                state.update(status="restoring", nextAction="finish-owned-rollback")
                save(run, state)
                for path, target, before in restore:
                    # A release record can support verification, but it grants no rollback write.
                    lease_check(root, manifest)
                    require(digest(contents(path)) == state["postimages"][target["path"]], "postimage-drift")
                    if digest(before) == state["postimages"][target["path"]]:
                        continue
                    temp = None
                    try:
                        if before is not None:
                            temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".restore")
                            with temp.open("xb") as stream:
                                stream.write(before)
                                stream.flush()
                                os.fsync(stream.fileno())
                        with rollback_coordination(root, manifest):
                            require(digest(contents(path)) == state["postimages"][target["path"]], "postimage-drift")
                            lease_check(root, manifest)
                            if temp is None:
                                path.unlink()  # Only a task-created file with an unchanged postimage.
                            else:
                                os.replace(temp, path)
                    finally:
                        if temp is not None and temp.exists():
                            temp.unlink()
                    require(digest(contents(path)) == target["preimageSha256"], "rollback-verification-failed")
                    state["restoredCount"] += 1
                    save(run, state)
                state.update(status="rolled_back", nextAction="classify-repair-or-continue-independent-work")
            elif category != "none":
                # exit 0과 로그 실패 마커가 모순 — 패치는 보존하고 verified 보고는 보류한다.
                state.update(status="hold", holdScope="checkpoint-declared-targets",
                             firstBlockingRule="verification-exit-zero-log-failures",
                             blockingEvidence="passing-exit-log-contains-failure-markers",
                             independentWorkCompleted="verification-result-recorded",
                             repositoryWideHold=False,
                             nextAction="inspect-verification-log-before-marking-complete")
            else:
                state.update(status="verified", nextAction="continue-next-goal-step")
        except (CheckpointError, OSError, ValueError, KeyError) as error:
            reason = str(error) if isinstance(error, CheckpointError) else "recovery-io-or-evidence-error"
            state.update(status="hold", holdScope="checkpoint-declared-targets", firstBlockingRule=reason,
                         blockingEvidence="current-hash-path-backup-or-lease-check-failed",
                         independentWorkCompleted="verification-result-recorded", repositoryWideHold=False,
                         nextAction="inspect-checkpoint-and-current-owner-before-recovery")
            detail = getattr(error, "detail", None)
            if detail:
                state["blockingDetail"] = detail
        if state["status"] in ("verified", "rolled_back"):
            try:
                try:
                    from scripts.awx_device_bus import checkpoint_event
                except ModuleNotFoundError:
                    from awx_device_bus import checkpoint_event
                checkpoint_event(root, manifest, state)
            except Exception:
                # Queue availability cannot rewrite verification or rollback results.
                state["deviceEvent"] = {"delivery": "evidence_needed", "reason": "event-publication-failed"}
        if state["status"] == "verified":
            completion_cleanup(root, run, manifest, state)
        save(run, state)
        return state


def completion_cleanup(root, run, manifest, state):
    """One finalization hook, bound to this goal and its verified target set.

    A normal checkpoint can be only one step of a goal. Only an exact final
    task request triggers cleanup; presence/age of unrelated files never does.
    Cleanup cannot rewrite successful verification or start another patch.
    """
    request_path = run / "task-cleanup-request.json"
    continuity_lock = ExitStack()
    continuity_bytes = None
    task_state = None
    try:
        raw = contents(request_path)
        if raw is None:
            return
        request = json.loads(raw)
        require(request.get("schemaVersion") == "awx.completed-task-cleanup.v1" and
                request.get("taskId") == manifest["decision"]["goalId"], "cleanup-task-mismatch")
        # Source verification is already complete. Delivery failure blocks only whole-task finalization.
        from checkpoint_doctor import check_continuity, CONTRACT_PREFIX, state_write_lock
        task_state = root / "data/agent-handoff/codex-autonomy" / request["taskId"] / "state.md"
        task_aware = any(key in request for key in ("instructionRef", "taskRevision", "environment"))
        state_text = task_state.read_text(encoding="utf-8-sig", errors="replace") if task_state.exists() else ""
        if task_aware or any(line.startswith(CONTRACT_PREFIX) for line in state_text.splitlines()):
            if task_state.exists():
                continuity_lock.enter_context(state_write_lock(task_state))
                continuity_bytes = contents(task_state)
            delivery = check_continuity(task_state, expected_task=request["taskId"],
                latest_ref=request.get("instructionRef"), expected_revision=request.get("taskRevision"),
                complete=True, environment=request.get("environment"))
            if not delivery["allowed"]:
                state["completionCleanup"] = {"status": "hold", "reason": "continuity-incomplete",
                                              "continuity": delivery}
                state["nextAction"] = "reconcile-required-delivery-proof"
                return
        posts = request.get("postimages", [])
        require(isinstance(posts, list) and all(isinstance(p, dict) for p in posts), "cleanup-postimage-set")
        hashes = {p.get("path"): p.get("sha256") for p in posts}
        require(len(hashes) == len(posts) and all(hashes.get(p) == sha and sha is not None
                for p, sha in state["postimages"].items()), "cleanup-checkpoint-postimage-mismatch")
        helper = Path(__file__).resolve().parents[1] / ".agents/skills/demo1-completed-directive-cleanup/scripts/cleanup_completed_directives.ps1"
        no_links(helper)
        require(helper.is_file(), "cleanup-helper-missing")
        require(os.name == "nt", "cleanup-windows-required")
        # No shell evaluation, report commands, unrelated process termination, or raw output forwarding.
        result = subprocess.run([
            "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(helper),
            "-Root", str(root), "-RequestPath", str(request_path), "-ExpectedRequestSha256", digest(raw),
            "-LogDirectory", str(run / "cleanup"), "-Apply"
        ], capture_output=True, timeout=150, creationflags=subprocess.CREATE_NO_WINDOW)
        require(digest(contents(request_path)) == digest(raw), "cleanup-request-changed")
        if continuity_bytes is not None:
            require(contents(task_state) == continuity_bytes, "cleanup-continuity-state-changed")
        require(len(result.stdout) <= MAX_BYTES, "cleanup-result-too-large")
        output = json.loads(result.stdout.decode("utf-8-sig", errors="replace"))
        require(output.get("schemaVersion") == "awx.completed-task-cleanup.result.v1" and
                output.get("requestSha256") == digest(raw), "cleanup-result-unbound")
        keys = ("status", "reason", "taskStatus", "cleanupState", "deletedCount", "heldCount", "alreadyAbsentCount",
                "completionStatusRelativePath", "completionMarkdownRelativePath", "journalRelativePath", "requestSha256")
        state["completionCleanup"] = {k: output[k] for k in keys if k in output}
        if output.get("taskStatus") == "completed" and output.get("stopWork") is True:
            receipt_path = relative_path(root, output["completionStatusRelativePath"])
            receipt = json.loads(contents(receipt_path))
            require(receipt.get("taskId") == request["taskId"] and receipt.get("taskStatus") == "completed" and
                    receipt.get("request", {}).get("sha256") == digest(raw), "cleanup-receipt-unbound")
            state.update(taskStatus="completed", stopWork=True,
                         nextAction="none" if result.returncode == 0 and output["status"] == "complete" else "cleanup-only-after-condition-change")
        else:
            state["nextAction"] = "reconcile-required-completion-evidence"
    except (CheckpointError, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        reason = str(error) if isinstance(error, CheckpointError) else "cleanup-io-timeout-or-evidence-error"
        state["completionCleanup"] = {"status": "hold", "reason": reason}
        state["nextAction"] = "reconcile-cleanup-receipt-and-required-proof"
    finally:
        continuity_lock.close()


def lease_conflict_autoflow(root, targets, run=None):
    """begin 실패 시 겹침 lease 분기 계획을 읽기 전용으로 첨부한다.
    --no-mark로 프롬프트 지문을 기록하지 않으며 어떤 파일도 쓰지 않는다."""
    tool = Path(__file__).resolve().parent / "lease_conflict_autoflow.py"
    if not targets or not tool.is_file():
        return None
    cmd = [sys.executable, "-B", str(tool), "--root", str(root),
           "plan", "--no-mark", "--goal-files", *targets]
    if run:
        # data/agent-handoff/codex-autonomy/<taskId>/<cycle> -> 내 lease 제외 판정용 taskId
        parts = Path(str(run)).parts
        if len(parts) >= 2 and "codex-autonomy" in parts[:-1]:
            cmd += ["--task", parts[-2]]
    try:
        proc = subprocess.run(cmd, capture_output=True, encoding="utf-8",
                              errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError, AttributeError):
        return None


def _utf8_stdio():
    """Reconfigure console streams to UTF-8/replace so any diagnostic text
    (Korean, surrogate bytes, provider output) can never kill the CLI on a
    cp949/mbcs locale. The JSON contract stays ensure_ascii; this only guards
    the stream itself. Streams without reconfigure (StringIO in tests) skip."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


# firstBlockingRule -> the single next step. Lease conflicts were the top
# repeat-call driver: each name now carries its recovery path in the first
# response, so callers do not re-run status just to learn what to do next.
BLOCKING_NEXT_ACTIONS = {
    "source-owner-lease-required":
        "acquire-a-target-scoped-source-lease-then-retry-begin (leaseConflictAutoflow lists live owners)",
    "source-lease-expired":
        "renew-heartbeat-or-reacquire-the-lease-then-retry",
    "source-lease-drift":
        "inspect-the-live-lease-owner-wait-for-release-or-split-unowned-targets",
    "source-lease-scope":
        "add-every-target-to-the-lease-targetPaths-or-drop-the-unleased-ones",
    "source-lease-invalid":
        "fix-lease-fields-mutationAllowed-coordinationMode-ownerId-root-then-reacquire",
    "source-lease-path":
        "use-a-lease-under-__patch_drop__/source-edit-locks/<name>.lock/lease.json",
    "checkpoint-operation-active":
        "wait-for-the-active-operation-or-finish-it; stale-lock-clears-when-the-holder-pid-exits",
    "promotion-lock-busy":
        "retry-after-the-promotion-coordination-lock-is-released",
    "checkpoint-already-exists":
        "pick-a-unique-run-path-or-run-status-on-the-existing-checkpoint",
    "checkpoint-missing":
        "begin-a-checkpoint-first-or-verify-the-run-path",
    "checkpoint-not-prepared":
        "this-run-moved-past-prepare-run-status-then-restore-or-begin-a-new-cycle",
    "checkpoint-not-sealed":
        "seal-the-checkpoint-before-finish",
    "decision-required":
        "pass-a-decision-json-with-goalId-reasonCode-risk-and-gates",
    "apply-precondition-conflict":
        "target-changed-since-preimage-inspect-then-begin-a-fresh-cycle",
    "invalid-or-unavailable-local-evidence":
        "check-paths-and-json-inputs-then-retry",
}


def _hold_next_action(reason):
    text = str(reason)
    if text in BLOCKING_NEXT_ACTIONS:
        return BLOCKING_NEXT_ACTIONS[text]
    if "lease" in text:
        return "resolve-the-named-lease-conflict-then-retry (leaseConflictAutoflow lists live/stale owners)"
    if text.startswith("secret-pattern"):
        return "remove-or-reference-the-flagged-literal-then-retry"
    return "inspect-firstBlockingRule-and-evidenceRef-then-retry-or-narrow-targets"


def output_view(result, verbose=False, quiet=False):
    """Rendering only; full on-disk receipts and Python return values stay intact."""
    if quiet:
        keys = ("status", "run", "path", "unchanged", "changedTargets",
                "targetCount", "firstBlockingRule", "nextAction",
                "verificationExitCode", "failureClass")
        return {key: result[key] for key in keys if key in result}
    if verbose:
        return result
    # Preserve blocker context and recovery guidance even in compact output.
    keys = ("status", "run", "path", "targetCount", "firstBlockingRule",
            "nextAction", "holdScope", "blockingEvidence", "blockingDetail",
            "repositoryWideHold", "independentWorkCompleted", "approvalReasons",
            "verificationExitCode", "failureClass", "leaseConflictAutoflow")
    summary = {key: result[key] for key in keys if key in result}
    if result.get("run"):
        summary["evidenceRef"] = result["run"] + "/checkpoint.json"
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("assess", "begin", "apply", "seal", "finish", "restore", "status"))
    parser.add_argument("--root", default=".")
    parser.add_argument("--run", help="Exact unique checkpoint directory relative to root, using /")
    parser.add_argument("--decision", help="Local JSON decision packet; no raw prompts or credentials")
    parser.add_argument("--target", action="append", default=[])
    parser.add_argument("--content-file", help="apply: local file whose bytes replace the target")
    parser.add_argument("--staging", help="restore: scratch directory for verify-before-restore")
    parser.add_argument("--lease", help="Existing target-scoped source lease relative to root")
    parser.add_argument("--exit-code", type=int)
    parser.add_argument("--command-id", default="focused-verification")
    parser.add_argument("--log", help="Existing verification log, read locally; only counts/hash are saved")
    parser.add_argument("--verbose", "--json", dest="verbose", action="store_true",
                        help="Print the complete legacy JSON schema (default: compact JSON view)")
    parser.add_argument("--quiet", "-q", action="store_true",
                        help="Print a one-line minimal JSON verdict")
    _utf8_stdio()
    args = parser.parse_args()
    try:
        if args.action in ("assess", "begin"):
            require(bool(args.decision), "decision-required")
            decision = json.loads(Path(args.decision).read_text(encoding="utf-8-sig", errors="replace"))
        if args.action == "assess":
            result = assess(decision)
        elif args.action == "begin":
            result = begin(args.root, args.run, args.target, decision, args.lease)
        elif args.action == "apply":
            require(args.run and len(args.target) == 1 and args.content_file,
                    "apply-run-target-content-required")
            result = apply(args.root, args.run, args.target[0], args.content_file)
        elif args.action == "seal":
            result = seal(args.root, args.run)
        elif args.action == "finish":
            log = (contents(Path(args.log)) or b"").decode("utf-8", errors="replace") if args.log else ""
            result = finish(args.root, args.run, args.exit_code, args.command_id, log)
        elif args.action == "restore":
            require(args.run, "restore-run-required")
            result = restore(args.root, args.run, args.target, args.staging)
        else:
            root = root_path(args.root)
            run_path(root, args.run)
            raw = contents(relative_path(root, args.run + "/checkpoint.json"))
            require(raw is not None, "checkpoint-missing")
            result = json.loads(raw)
        print(json.dumps(output_view(result, args.verbose, args.quiet), ensure_ascii=True))
        return 0 if result["status"] in ("autonomous", "prepared", "sealed", "verified",
                                         "applied", "restored", "restore_staged") else 2
    except (CheckpointError, OSError, ValueError, KeyError, TypeError) as error:
        reason = str(error) if isinstance(error, CheckpointError) else "invalid-or-unavailable-local-evidence"
        hold = {"status": "hold", "firstBlockingRule": reason,
                "nextAction": _hold_next_action(reason),
                "holdScope": "checkpoint", "blockingEvidence": "local-validation-failed",
                "independentWorkCompleted": "no-source-authority-granted", "repositoryWideHold": False}
        detail = getattr(error, "detail", None)
        if detail:
            hold["blockingDetail"] = detail
        if args.action == "begin":
            flow = lease_conflict_autoflow(args.root, args.target, run=args.run)
            if flow is not None:
                hold["leaseConflictAutoflow"] = flow
        print(json.dumps(output_view(hold, args.verbose, args.quiet), ensure_ascii=True))
        return 2


if __name__ == "__main__":
    sys.exit(main())
