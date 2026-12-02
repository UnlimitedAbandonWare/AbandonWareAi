"""pex redact - secret masking for process cmdlines and free text (lane 7).

Public API (pex CONTRACT):
  redact_cmdline(argv) -> list[str]  argv length preserved; secret values -> "***"
  redact_text(s) -> str              free-text masking (Bearer, sk-, key=val, URLs)
  cmd_hash(argv) -> str              sha1[:12] of NUL-joined *redacted* argv

Key detection is component-exact after camel/delimiter splitting so
``OPENAI_API_KEY`` / ``--api-key`` / ``accessToken`` match, while ``AUTHOR``,
``--tokenize`` and ``--passwordless`` do not. Negated flags (``--no-auth``)
are left alone. ``-pPASS`` is masked only when argv[0] contains "mysql".

CLI: ``redact.py [--hash] [argv ...]`` prints the redacted argv as JSON (or
the cmd_hash); ``redact.py --text "..."`` prints redacted text.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys

MASK = "***"

# Normalized secret words: lowercase, separators removed. A key matches when a
# camel/delimiter component equals a word or an adjacent pair concatenated
# does (api+key -> apikey). Exact component matching avoids AUTHOR/TOKENIZE.
_SECRET_WORDS = frozenset((
    "token apikey secret secretkey password passwd pwd pass auth oauth oauth2 "
    "authorization authentication bearer jwt credential credentials privatekey "
    "accesskey clientsecret session sessionid sessionkey jsessionid csrftoken "
    "accesstoken refreshtoken idtoken authtoken signingkey encryptionkey "
    "passphrase").split())
_NEGATE = frozenset("no non none disable disabled without skip".split())
_SPLIT = re.compile(r"[^A-Za-z0-9]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")

_ANY_EQ = re.compile(r"^([^\s=]+)(=)(.*)$", re.DOTALL)
_SHORT_P = re.compile(r"^-p\S+$", re.DOTALL)
_URL_CRED = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^\s/@:]*):([^\s/@]+)@")
_BEARER = re.compile(r"\b(Bearer)(\s+)(\S+)", re.IGNORECASE)
_PEM = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?"
                  r"(-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.DOTALL)
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}")
_BLOB = re.compile(r"^[A-Za-z0-9+/=_-]{32,}$", re.DOTALL)
_BLOB_SUB = re.compile(r"[A-Za-z0-9+/=_-]{32,}")
_KV_TEXT = re.compile(
    r"(?P<k>[\"']?--?[A-Za-z][\w.:-]*[\"']?|[\"']?[A-Za-z_][A-Za-z0-9_.-]*[\"']?)"
    r"\s*(?P<sep>[:=])\s*(?P<v>\"[^\"]*\"|'[^']*'|\S+)")
_FLAGVAL_TEXT = re.compile(
    r"(?P<k>--?[A-Za-z][\w.:-]*)[ \t]+(?P<v>\"[^\"]*\"|'[^']*'|\S+)")
_TOKEN_RES = [
    re.compile(r"\bsk-[A-Za-z0-9_-]{6,}"),
    re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{6,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{6,}"),
    re.compile(r"\bxapp-[A-Za-z0-9-]{6,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bnpm_[A-Za-z0-9]{30,}"),
    re.compile(r"\bdop_v1_[0-9a-f]{16,}"),
    re.compile(r"\bshpat_[0-9a-f]{16,}"),
]


def _key_parts(name):
    parts = []
    for chunk in _SPLIT.split(str(name)):
        if chunk:
            parts.extend(p for p in _CAMEL.split(chunk) if p)
    return [p.lower() for p in parts]


def _is_secret_key(name):
    """True when a flag/env key looks secret-carrying (case-insensitive)."""
    parts = _key_parts(str(name).lstrip("-"))
    if not parts or parts[0] in _NEGATE:
        return False
    for i, p in enumerate(parts):
        if p in _SECRET_WORDS:
            return True
        if i + 1 < len(parts) and (p + parts[i + 1]) in _SECRET_WORDS:
            return True
    return False


def _scrub(s):
    s = _URL_CRED.sub(r"\1\2:" + MASK + "@", s)
    s = _PEM.sub(MASK, s)
    s = _BEARER.sub(lambda m: m.group(1) + m.group(2) + MASK, s)
    s = _JWT.sub(MASK, s)
    for pat in _TOKEN_RES:
        s = pat.sub(MASK, s)
    return _BLOB_SUB.sub(MASK, s)


def _value_secret(v):
    if not v:
        return False
    if _BLOB.match(v) or _JWT.search(v) or _BEARER.search(v) or _URL_CRED.search(v):
        return True
    return any(p.search(v) for p in _TOKEN_RES)


def redact_cmdline(argv):
    """Return argv with secret values replaced by MASK; length preserved."""
    if argv is None:
        return []
    try:
        args = list(argv)
    except TypeError:
        args = [argv]
    mysqlish = bool(args) and "mysql" in str(args[0]).lower()
    out = []
    mask_next = False
    for raw in args:
        try:
            s = "" if raw is None else str(raw)
        except Exception:  # noqa: BLE001 - pathological __str__ must not crash
            s = ""
        if mask_next:
            out.append(MASK)
            mask_next = False
            continue
        if "=" in s:
            m = _ANY_EQ.match(s)
            if m and (_is_secret_key(m.group(1)) or _value_secret(m.group(3))):
                out.append(m.group(1) + "=" + MASK)
                continue
            s = _scrub(s)
            out.append(MASK if _BLOB.match(s) else s)
            continue
        if s.startswith("-") and len(s) > 1 and _is_secret_key(s):
            out.append(s)
            mask_next = True
            continue
        if mysqlish and _SHORT_P.match(s):
            out.append("-p" + MASK)
            continue
        if s.lower() == "bearer":
            out.append(s)
            mask_next = True
            continue
        s = _scrub(s)
        out.append(MASK if _BLOB.match(s) else s)
    return out


def _kv_mask(m):
    if m.group("v").lower() != "bearer" and _is_secret_key(m.group("k").strip("\"'")):
        return m.group("k") + m.group("sep") + MASK
    return m.group(0)


def _flagval_mask(m):
    if _is_secret_key(m.group("k")):
        return m.group("k") + " " + MASK
    return m.group(0)


def redact_text(s):
    """Mask Bearer tokens, key=value secrets, URL creds and known token shapes."""
    if s is None:
        return ""
    try:
        s = str(s)
    except Exception:  # noqa: BLE001
        return ""
    s = _PEM.sub(MASK, s)
    s = _URL_CRED.sub(r"\1\2:" + MASK + "@", s)
    s = _KV_TEXT.sub(_kv_mask, s)
    s = _FLAGVAL_TEXT.sub(_flagval_mask, s)
    s = _BEARER.sub(lambda m: m.group(1) + m.group(2) + MASK, s)
    s = _JWT.sub(MASK, s)
    for pat in _TOKEN_RES:
        s = pat.sub(MASK, s)
    return _BLOB_SUB.sub(MASK, s)


def cmd_hash(argv):
    """sha1[:12] of NUL-joined *redacted* argv (stable across secret values)."""
    return hashlib.sha1(
        "\x00".join(redact_cmdline(argv)).encode("utf-8", "replace")
    ).hexdigest()[:12]


def _main(argv=None):
    p = argparse.ArgumentParser(
        prog="redact", description="Mask secrets in argv / text (pex lane 7). "
        "Unknown options are treated as argv elements to redact.")
    p.add_argument("--text", default=None, help="mask this free-text string")
    p.add_argument("--hash", action="store_true", dest="as_hash",
                   help="print cmd_hash of the redacted argv instead of JSON")
    ns, extras = p.parse_known_args(argv)
    if ns.text is not None:
        print(redact_text(ns.text))
    elif ns.as_hash:
        print(cmd_hash(extras))
    else:
        print(json.dumps(redact_cmdline(extras), ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(_main())
