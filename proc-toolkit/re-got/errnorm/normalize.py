"""Stateless, offline error normalization for re-got (Python 3.11 stdlib)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys


ERROR_CLASSES = ("permission", "crash", "zombie", "timeout", "schema")

# Specific causes precede generic traceback/unhandled-exception fallbacks.
# Permission always wins, including HTTP 429: callers must never retry it.
RULES = (
    ("permission", (
        r"access(?:\s+is|\s+to\s+the\s+path\s+is)?\s+denied",
        r"permission\s+denied|operation\s+not\s+permitted|insufficient\s+privileges?",
        r"AccessDeniedException|UnauthorizedAccess(?:Exception)?|PermissionError",
        r"\bERROR_ACCESS_DENIED\b|\bE_ACCESSDENIED\b|^\s*(?:401|403|429)\s*$",
        r"\bEACCES\b|\bEPERM\b|\bforbidden\b|\bunauthorized\b",
        r"PSSecurityException|AuthorizationManagerCheckFailed|running\s+scripts\s+is\s+disabled",
        r"\bWinError\s*[:=]?\s*5\b|\bErrno\s*[:=]?\s*(?:1|13)\b",
        r"액세스가\s*거부|접근이?\s*거부|권한이\s*없|권한\s*부족",
        r"\b401\s+Unauthorized\b|\b403\s+Forbidden\b|\b429\s+Too\s+Many\s+Requests\b",
    )),
    ("crash", (
        r"NullPointerException|OutOfMemoryError|StackOverflowError|ConnectionRefusedError",
        r"RuntimeException|IllegalStateException|RuntimeError|ZeroDivisionError|IndexError",
        r"segmentation\s+fault|\bSIGSEGV\b|fatal\s+(?:python\s+)?error|JVM\s+crash",
        r"process\s+(?:has\s+)?terminated\s+unexpectedly|connection\s+refused",
        r"(?:exited|exit(?:ed)?\s+with)\s+(?:with\s+)?(?:exit\s+)?code\s*[:=]?\s*-?[1-9]\d*\b",
        r"\bexit\s+code\s*[:=]?\s*-?[1-9]\d*\b|\bhs_err_pid\d+",
        r"예기치\s*않게\s*종료|치명적(?:인)?\s*오류",
    )),
    ("zombie", (
        r"\bzombie\b|\borphan(?:ed)?\b|\bdefunct\b|\bleftover\b",
        r"\bnot\s+running\b|\bno\s+such\s+process\b|ProcessLookupError",
        r"\bdead\s+(?:pid|process)\b|\bstale\s+(?:pid|process)\b",
        r"\b(?:pid|process)\s+\d+\s+does\s+not\s+exist\b",
        r"address\s+already\s+in\s+use|\bEADDRINUSE\b|\bWinError\s*10048\b",
        r"좀비\s*프로세스|고아\s*프로세스|실행\s*중이\s*아닌\s*프로세스",
    )),
    ("timeout", (
        r"timeout|timed\s*out|time\s*out|deadline\s+(?:was\s+)?exceeded|exceeded\s+(?:the\s+)?deadline",
        r"\bETIMEDOUT\b|\bWinError\s*[:=]?\s*(?:258|1460|10060)\b",
        r"시간이?\s*초과|시간\s*제한.*초과|기한.*초과",
    )),
    ("schema", (
        r"schema|malformed|invalid\s+(?:json|input|argument|record|type|port)|validation\s+error",
        r"JSONDecodeError|ValidationError|TypeError|ValueError|KeyError|AttributeError",
        r"IllegalArgumentException|FileNotFound(?:Error|Exception)|CommandNotFoundException",
        r"\bERROR_(?:FILE|PATH)_NOT_FOUND\b|InvalidDataException|FormatException",
        r"cannot\s+find|could\s+not\s+find|not\s+recognized|no\s+such\s+file",
        r"\bWinError\s*[:=]?\s*(?:2|3)\b|찾을\s*수\s*없|형식.*잘못|유효하지",
    )),
)
_COMPILED_RULES = tuple(
    (klass, re.compile("|".join("(?:" + p + ")" for p in patterns), re.IGNORECASE))
    for klass, patterns in RULES
)
_GENERIC_CRASH = re.compile(r"unhandled\s+exception|uncaught\s+exception|traceback\s*\(", re.IGNORECASE)
_HTTP_STATUS = re.compile(
    r"\b(?:HTTP(?:/\d(?:\.\d)?)?(?:\s+(?:Error|response\s+code))?|HTTPError|"
    r"(?:http[_ -]?)?status(?:[_ -]?code)?)\s*[:=]?\s*([1-5]\d{2})\b", re.IGNORECASE
)
_PID = re.compile(
    r"\b(?:pid|process(?:\s*id)?)\b\s*[:=#]?\s*([+-]?\d+(?:\.\d+)?)\b|"
    r"프로세스\s*(?:ID|아이디)?\s*[:=#]?\s*([+-]?\d+(?:\.\d+)?)\b|"
    r"\bhs_err_pid(\d+)\b", re.IGNORECASE
)
_PORT = re.compile(r"(?:\bport\b|포트)\s*[:=#]?\s*([+-]?\d+(?:\.\d+)?)\b", re.IGNORECASE)
_ENDPOINT = re.compile(
    r"(?:\[[0-9a-f:%.]+\]|localhost|(?:\d{1,3}\.){3}\d{1,3}|https?://[a-z0-9.-]+):(\d+)\b",
    re.IGNORECASE,
)
_UID = re.compile(
    r"\b(?:uid|sid|user[_ ]?id)\b\s*[:=]?\s*(?:\"([^\"]+)\"|'([^']+)'|([\w.@\\-]+))",
    re.IGNORECASE,
)
_SID = re.compile(r"\bS-\d+-\d+(?:-\d+)+\b", re.IGNORECASE)
_REDACTIONS = (
    (re.compile(r"\b(authorization\s*[:=]\s*)(?:Bearer|Basic)\s+[^\s,;]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE), "[REDACTED]"),
    (re.compile(
        r"\b((?:api[_-]?key|access[_-]?token|refresh[_-]?token|owner[_-]?token|client[_-]?secret|"
        r"password|passwd|secret|token)\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)", re.IGNORECASE
    ), r"\1[REDACTED]"),
    (re.compile(r"(https?://)[^\s/@]+:[^\s/@]+@", re.IGNORECASE), r"\1[REDACTED]@"),
)


def _redact(message: str) -> str:
    for pattern, replacement in _REDACTIONS:
        message = pattern.sub(replacement, message)
    return message


def _integer(value: object, maximum: int | None = None) -> tuple[int | None, bool]:
    if value is None:
        return None, True
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
        try:
            value = int(value)
        except ValueError:
            return None, False
    valid = type(value) is int and value >= 0 and (maximum is None or value <= maximum)
    return (value if valid else None), valid


def _extract_number(pattern: re.Pattern, message: str, maximum=None):
    match = pattern.search(message)
    if not match:
        return None, True
    return _integer(next(v for v in match.groups() if v is not None), maximum)


def _status_class(code: int) -> str | None:
    if code in (401, 403, 429):
        return "permission"
    if code in (408, 504):
        return "timeout"
    if 500 <= code <= 599:
        return "crash"
    if 400 <= code <= 499:
        return "schema"
    return None


def _code_classes(record: dict) -> set[str]:
    classes = set()
    for name in ("status_code", "http_status", "status", "code", "errno", "winerror"):
        code, valid = _integer(record.get(name))
        if not valid or code is None:
            continue
        if name in ("status_code", "http_status", "status", "code"):
            klass = _status_class(code)
        else:
            klass = None
        if name in ("code", "winerror"):
            klass = {5: "permission", 2: "schema", 3: "schema", 258: "timeout", 1460: "timeout",
                     10060: "timeout", 10048: "zombie", 10061: "crash"}.get(code, klass)
        if name == "errno":
            klass = {1: "permission", 13: "permission", 2: "schema", 3: "zombie",
                     60: "timeout", 110: "timeout"}.get(code)
        if klass:
            classes.add(klass)
    return classes


def normalize(text_or_dict: str | dict) -> dict:
    """Return exactly error_class, message, pid, port, uid; never mutate input.

    Unknown/malformed input maps to schema. Recognized permission evidence wins
    over all other classes so 401/403/429 cannot become retryable failures.
    PID/port are nonnegative integers (port <=65535), UID is a string or null.
    """
    record = text_or_dict if isinstance(text_or_dict, dict) else {}
    malformed = not isinstance(text_or_dict, (str, dict))
    message = text_or_dict if isinstance(text_or_dict, str) else ""
    if isinstance(text_or_dict, dict):
        for key in ("message", "text", "detail", "error", "exception", "reason"):
            candidate = record.get(key)
            if candidate is not None and not isinstance(candidate, str):
                malformed = True
            if isinstance(candidate, str) and candidate.strip():
                message = candidate
                break
    declared = record.get("error_class")
    if declared is not None and (not isinstance(declared, str) or declared not in ERROR_CLASSES):
        malformed = True
        declared = None
    classes = _code_classes(record)
    if declared:
        classes.add(declared)
    if not message.strip():
        if classes:
            message = "Error classification: " + next(k for k in ERROR_CLASSES if k in classes)
        else:
            malformed = True
            message = "Input must contain a nonempty diagnostic text or message."
    context = message
    for key in ("type", "exception_type"):
        if isinstance(record.get(key), str):
            context += "\n" + record[key]
    for match in _HTTP_STATUS.finditer(context):
        klass = _status_class(int(match.group(1)))
        if klass:
            classes.add(klass)
    for klass, pattern in _COMPILED_RULES:
        if pattern.search(context):
            classes.add(klass)

    pid, pid_valid = _extract_number(_PID, message)
    port, port_valid = _extract_number(_PORT, message, 65535)
    if port is None and port_valid:
        port, port_valid = _extract_number(_ENDPOINT, message, 65535)
    match = _UID.search(message) or _SID.search(message)
    uid = next((v for v in match.groups() if v is not None), match.group(0)) if match else None
    identifiers = {"pid": pid, "port": port, "uid": uid}
    malformed = malformed or not pid_valid or not port_valid
    for key in ("pid", "port", "uid"):
        value = record.get(key)
        if value is None:
            continue
        if key == "uid":
            valid = (isinstance(value, str) and bool(value.strip())) or (type(value) is int and value >= 0)
            identifiers[key] = str(value).strip() if valid else None
        else:
            identifiers[key], valid = _integer(value, 65535 if key == "port" else None)
        malformed = malformed or not valid
    if "permission" in classes:
        klass = "permission"
    elif malformed:
        klass = "schema"
    else:
        klass = next((k for k in ERROR_CLASSES if k in classes), None)
        if klass is None:
            klass = "crash" if _GENERIC_CRASH.search(context) else "schema"
    return {"error_class": klass, "message": _redact(message), **identifiers}


def _check_path(path: Path) -> None:
    # Check both spellings so a symlink cannot redirect to a credential file.
    for candidate in (path, path.resolve()):
        if any(part.lower().startswith(".env") or part.lower() in (".secrets", "auth.json")
               for part in candidate.parts):
            raise ValueError("credential paths are not accepted")


def _load_input(path: Path):
    _check_path(path)
    raw = path.read_bytes()
    try:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16")
        else:
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("cp949")
    except UnicodeError:
        return {"error_class": "schema", "message": "Invalid input text encoding."}
    if path.suffix.lower() != ".json":
        return text
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return {"error_class": "schema", "message": "Invalid JSON input."}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--in", dest="input_path", type=Path, required=True, help="JSON or text input file")
    parser.add_argument("--out", dest="output_path", type=Path, required=True, help="normalized JSON output file")
    args = parser.parse_args(argv)
    try:
        _check_path(args.output_path)
        result = normalize(_load_input(args.input_path))
    except (OSError, ValueError, RuntimeError) as exc:
        print("errnorm: cannot read input or use requested path (" + type(exc).__name__ + ").", file=sys.stderr)
        return 1
    try:
        args.output_path.parent.mkdir(parents=True, exist_ok=True)
        args.output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError, UnicodeError) as exc:
        print("errnorm: cannot write output (" + type(exc).__name__ + ").", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
