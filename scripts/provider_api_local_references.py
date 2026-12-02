"""Check fixed repository references for a public API change without editing them."""
import re
import stat
from pathlib import Path

from model_deprecation_check import API_SUBJECT, load_registry


REFERENCES = {
    "docs/provider-limits/gemini-limits.md": ("documentation", "gemini"),
    "docs/provider-limits/openai-api-limits.md": ("documentation", "openai"),
    "configs/deprecations.yaml": ("registry", None),
    ".codex/config.toml": ("codex-project-pin", "openai"),
    "data/agent-handoff/DOT_MEMORY_PACK.md": ("shared-memory", None),
    "docs/grokbot-handoff/MEMORY_FACTS.md": ("grokbot-memory", None),
}
MAX_REFERENCE_BYTES = 1_000_000
CODE_SPAN = re.compile(r"`([^`]+)`")
MODEL_PIN = re.compile(r"""\s*(?:model|"model"|'model')\s*=\s*(["'])([^"']+)\1\s*(?:#.*)?""")
TOML_SECTION = re.compile(r"\s*\[")
PUBLIC_API_ID = re.compile(r"(?:gemini-|gpt-|codex-|text-embedding-|o[134](?:-|$)|/v\d)", re.ASCII)
OAUTH_PREFIX = "chatgpt-oauth:"


def safe_reference(root, name):
    path = root
    for part in Path(name).parts:
        path /= part
        info = path.lstat()
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("unsafe-path")
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_REFERENCE_BYTES:
        raise ValueError("unsupported-file")
    return path


def reference_ids(text, role):
    for number, line in enumerate(text.splitlines(), 1):
        if role == "codex-project-pin":
            if TOML_SECTION.match(line):
                break
            match = MODEL_PIN.fullmatch(line)
            values = [match[2]] if match else []
        else:
            values = CODE_SPAN.findall(line)
        for value in values:
            subject = value.removeprefix(OAUTH_PREFIX)
            if PUBLIC_API_ID.match(subject) and API_SUBJECT.fullmatch(subject):
                yield subject, (number, value.startswith(OAUTH_PREFIX))


def registry_entries(path):
    try:
        data = load_registry(path)
    except (OSError, UnicodeError):
        raise
    except Exception as error:
        # PyYAML errors may contain source lines. Return a fixed status instead.
        raise ValueError("invalid-registry") from error
    if not data or any(not isinstance(data.get(key, []), list) for key in ("watch", "deprecations")):
        raise ValueError("invalid-registry")
    for section in ("watch", "deprecations"):
        for row in data.get(section, []):
            if isinstance(row, dict) and isinstance(row.get("id"), str):
                yield row["id"], row


def index_references(root):
    """Return coverage and an internal index. Source text stays out of receipts."""
    coverage, index = [], {}
    for name, (role, provider) in REFERENCES.items():
        item = {"file": name, "role": role, "status": "read"}
        try:
            path = safe_reference(root, name)
            if role == "registry":
                rows = list(registry_entries(path))
            else:
                rows = list(reference_ids(path.read_text(encoding="utf-8-sig"), role))
        except FileNotFoundError:
            item["status"] = "missing"
        except (OSError, UnicodeError):
            item["status"] = "unreadable"
        except ValueError as error:
            item["status"] = str(error) if str(error) in {"unsafe-path", "unsupported-file"} else "invalid-registry"
        else:
            if not rows:
                item["status"] = "no-reference-ids"
            for subject, position in rows:
                index.setdefault(subject, []).append((name, role, provider, position))
        coverage.append(item)
    return coverage, index


def local_references(fact, index):
    matches = []
    for file, role, provider, position in index.get(fact["subject"], ()):
        if role == "registry":
            if fact["kind"] not in {"retirement", "structure"} or position.get("provider") != fact["provider"]:
                continue
            drift = [field for field, local_key in (("effective", "eol"), ("replacement", "replacement"))
                     if fact[field] is not None and str(position.get(local_key, "")) != fact[field]]
            if drift:
                matches.append({"file": file, "role": role, "status": "review", "fields": drift})
        elif provider is None or provider == fact["provider"]:
            line, oauth = position
            if not oauth or fact["kind"] == "retirement":
                matches.append({"file": file, "role": role, "line": line, "status": "review"})
    return matches
