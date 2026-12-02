"""Shared secret-fragment contract for the existing build-log readers.

Provider forms and value boundaries follow the miner's pre-extraction rule.
A colon consumes a value on its own line; an equals assignment may continue
onto the next line. This keeps Python guards ordinary while masking split
credential assignments. No configuration or credentials are read on import.
"""
import re

SECRET_FRAGMENT_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(?:"
    r"sk-[A-Za-z0-9_-]{20,}|AIza[A-Za-z0-9_-]{20,}|"
    r"gsk_[A-Za-z0-9_-]{20,}|pcsk_[A-Za-z0-9_-]{20,}|"
    r"sb_(?:secret|publishable)_[A-Za-z0-9_-]{10,}|sbp_[A-Za-z0-9_-]{10,}|"
    r"(?:authorization|cookie)\s*[:=]\s*[^\r\n]+|"
    r"(?:password|passwd|pwd|client[-_.]?secret|api[-_.]?key|token)"
    r"(?:[ \t]*:[ \t]*\S+|[ \t]*=\s*\S+)|"
    r"bearer\s+[A-Za-z0-9._~+/=-]{12,})"
)
