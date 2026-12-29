"""demo-1 vibe skill router: resolve one user ask to ONE primary skill (+<=1 optional).

SSOT is .agents/skills-intent-index.yaml (intents, match patterns, forbid families).
When every precision `match` pattern misses, per-intent `soft` cues (paraphrase/
typo words) get one fuzzy pass; a total miss falls back to `fallback.primary_skill`
(default demo1-vibe-max-agency) instead of stopping on null.
Default forbid families (counter-evidence, macsrc-patchdrop, triad) stay off the
default path unless the user text itself matches a family's `unlock` pattern;
a family declaring `veto: soft` keeps its skills with a `veto_relaxed` warning
instead of dropping them — `veto: hard` (macsrc-patchdrop) still removes.
Index `auto_promote` adds difficulty tiering: tier1/2 signals promote the
result to high-performance skills and unlock their gated families; the default
tier0_light emits no extra output fields (baseline contract preserved).

Usage:
    python -B scripts/demo1_vibe_skill_router.py resolve "<user text>"
    python -B scripts/demo1_vibe_skill_router.py resolve --root . --index .agents/skills-intent-index.yaml "<user text>"
    python -B scripts/demo1_vibe_skill_router.py resolve --text-file <utf8 path>   # "-" = stdin
    python -B scripts/demo1_vibe_skill_router.py --list-intents

    --text-file reads the ask as UTF-8 from a file (or stdin for "-"); use it for
    Korean/non-ASCII asks on PS 5.1 where argv may be codepage-mangled.

Output: one JSON object {intent, primary, optional, forbidden_skipped, ...}.
Resolved skill names follow `redirect:` frontmatter on deprecated alias SKILL.md
files; a resolved skill whose `.agents/skills/<name>/SKILL.md` is missing yields
an error JSON with close-name suggestions. Exit 0 on resolve (including
fallback no-match), 2 on index/usage/missing-skill errors.
"""
from __future__ import annotations

import argparse
import copy
import difflib
import hashlib
import json
from pathlib import Path
import re
import sys

for _s in (sys.stdin, sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        pass

SCHEMA = "awx.vibe-skill-router.v1"
DEFAULT_INDEX = ".agents/skills-intent-index.yaml"
SKILLS_DIR = ".agents/skills"
_PROJECTION_CACHE = {}

_ENV_NAME = re.compile(r"(?<![A-Za-z0-9_])[A-Z][A-Z0-9]*_[A-Z0-9_]+(?![A-Za-z0-9_])", re.I)
_ENV_SUBJECT = re.compile(r"환경\s*변수|\b(?:environment|env)\s*(?:variable|var)s?\b", re.I)
_EXPLICIT_ENV_NAME = re.compile(
    rf"(?:{_ENV_SUBJECT.pattern})(?:\s+(?:named|called))?\s+[\x60\"']?([A-Za-z][A-Za-z0-9_]{{0,80}})(?![A-Za-z0-9_])",
    re.I,
)
_COORDINATED_ENV_NAMES = re.compile(
    r"(?<![A-Za-z0-9_])[A-Z][A-Z0-9_]*[\x60\"']?\s*(?:와|과|및|,|\band\b|\bor\b)"
    r"\s*[\x60\"']?[A-Z][A-Z0-9_]*(?![A-Za-z0-9_])"
)
_CREDENTIAL_NAME = re.compile(r"_(?:KEY(?:_FREE|_SECONDARY)?|SECRET|TOKEN)$", re.I)
_PRIVATE_VALUE = re.compile(
    r"(?i)(?:\bbearer\s+(?!token\b|authentication\b)[A-Za-z0-9._~+/=-]{8,}|"
    r"\bsk-[a-z0-9_-]{16,}|\bgh[pousr]_[a-z0-9]{20,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?<![\w-])[\w-]*(?:api[ _-]?key|password|secret|token)[\x60\"']?\s*[:=]\s*\S+|"
    r"(?-i:\b[A-Z][A-Z0-9_]*_KEY)[\x60\"']?\s*[:=]\s*\S+|"
    r"\b(?:my|the)\s+(?:api\s*key|access\s*token|client\s*secret)\s+is\s+"
    r"(?!(?:required|missing|invalid|optional|set|absent|present|configured|stored)\b)\S+|"
    r"(?:API\s*키|클라이언트\s*시크릿|토큰)\s*(?:값\s*)?(?:은|는|[:=])\s*"
    r"[\x60\"']?[A-Za-z0-9._~+/=-]{8,})"
)
_KEY_VALUE_WORDS = re.compile(
    r"\b[A-Z][A-Z0-9_]*_(?:KEY(?:_FREE|_SECONDARY)?|SECRET|TOKEN)[\x60\"']?"
    r"(?:\s+[\x60\"']\S|"
    r"\s+(?:to|is|with\s+value)\s+"
    r"(?!(?:the\s+)?(?:Windows|environment|(?:current\s+)?user\s+(?:scope|environment)|"
    r"local\s+(?:scope|environment)|system\s+(?:scope|environment))\b)\S+)",
    re.I,
)
_KEY_LABEL = r"(?:\bapi[ _-]?key\b|\bkey\b|API\s*키|키)"
_OPAQUE_KEY_VALUE = r"[`\"']?[A-Za-z0-9][A-Za-z0-9._~+/=-]{15,}(?![A-Za-z0-9._~+/=-])"
_NATURAL_KEY_VALUE = re.compile(
    rf"{_KEY_LABEL}(?:\s*값)?\s*(?:은|는|[:=]|\bis\b|\bwith\b)?\s*{_OPAQUE_KEY_VALUE}", re.I,
)
_BARE_KEY_PAIR = re.compile(rf"\b[A-Z][A-Z0-9_]*_(?:API_KEY(?:_FREE|_SECONDARY)?|SECRET|TOKEN)[`\"']?"
                            rf"[ \t]+{_OPAQUE_KEY_VALUE}")
_ALIASED_KEY_VALUE = re.compile(
    rf"(?im)(?:^|[;,])[ \t]*([a-z][a-z0-9-]{{0,30}})[ \t]*[:=][ \t]*{_OPAQUE_KEY_VALUE}",
)
_KEY_USE = re.compile(
    r"(?:^|[.!?,]\s+|\bplease\s+)\s*(?:please\s+)?(?:use|connect|integrate|verify|validate|test)\b|"
    r"(?:연동|검증|사용)\s*(?:해|하세|하라|부탁)|(?:써|붙여)\s*(?:줘|주세요)", re.I,
)
_KEY_ROTATION = re.compile(
    r"(?:^|[.!?,]\s+|\bplease\s+)\s*(?:please\s+)?(?:replace|rotate)\b|"
    r"(?:교체|갱신)\s*(?:해|하세|하라|부탁)|바꿔\s*(?:줘|주세요)", re.I,
)
_KEY_CONTEXT_EXCLUSION = re.compile(
    r"(?im)^\s*(?:#{1,6}\s|>|```)|\b(?:how (?:to|do|can|should)|examples?|samples?|"
    r"(?:do not|don't|never)\s+(?:need to\s+)?(?:use|connect|integrate|verify|validate|test|replace|rotate|call|probe|send)|"
    r"masking|redaction|test (?:fixtures?|cases?))\b|"
    r"예시|샘플|연동\s*방법|(?:연동|사용|검증|교체)\s*하지\s*(?:마|말|않)"
)
_ENV_WRITE = re.compile(
    r"\b(?:register|add|set|replace|update|change|save)\b|"
    r"(?:등록|추가|설정|교체|변경|저장)\s*(?:해|해\s*주|부탁|요청|하세|하라)|"
    r"(?:넣어|바꿔)\s*(?:줘|주세요|달라)", re.I
)
_OTHER_SCOPE = re.compile(
    r"(?im)^\s*#{1,6}\s|\?|(?:^|[\s/\\])\.env\b|"
    r"\b(?:machine|system-wide|production|deploy|implement|refactor|pipeline|workflow|"
    r"source code|api call|powershell script|config(?:uration)?|guide|tutorial|how to)\b|"
    r"\b(?:environment|env)\s*(?:variables|vars)\b|"
    r"(?:\b(?:and|then)\s+|[.!;]\s+)(?:also\s+|please\s+)?(?:build|fix|test|patch|edit|modify|remove|"
    r"restart|install|run|deploy|design|improve)\b|"
    r"\b[\w.-]+\.(?:py|ps1|java|tsx?|js|json|ya?ml|md|toml|properties|bat)\b|"
    r"시스템\s*(?:전체|전역|환경\s*변수)|머신\s*범위|운영\s*서버|배포|구현|연동|소스|"
    r"(?:하고|한\s*뒤|그\s*다음)\s*(?:빌드|테스트|수정|패치|재시작|설치|삭제|실행)|"
    r"가드레일|라우팅|등록\s*(?:방법|절차)|(?:하지|하지는)\s*(?:마|말|않)|"
    r"\b(?:do not|don't|never)\s+(?:register|add|set|replace|update|change|save)\b"
)


def _provider_credential_name(text: str, labeled_provider: str = "") -> str:
    """Resolve a single configured API key without returning text from the prompt."""
    path = Path(__file__).resolve().parents[1] / "config/project-resources.json"
    try:
        catalog = json.loads(path.read_text(encoding="utf-8-sig"))
        if catalog["schemaVersion"] != "awx.project-resources.v1":
            return ""
        providers = catalog["providers"]
        names = {name for entries in providers.values() for name in entries
                 if re.fullmatch(r"[A-Z][A-Z0-9_]{1,67}_API_KEY(?:_FREE|_SECONDARY)?", name)}
        explicit = {match.upper() for match in _ENV_NAME.findall(text) if _CREDENTIAL_NAME.search(match)}
        aliases = [provider for provider in providers
                   if re.search(rf"(?<![A-Za-z0-9_]){re.escape(provider)}(?![A-Za-z0-9_])", text, re.I)]
        if len(aliases) > 1 or len(explicit) > 1:
            return ""
        if explicit:
            return next(iter(explicit & names), "") if not aliases or explicit <= set(providers[aliases[0]]) else ""
        if len(aliases) == 1 and (labeled_provider == aliases[0] or re.search(_KEY_LABEL, text, re.I)):
            primary = [name for name in providers[aliases[0]] if name in names and name.endswith("_API_KEY")]
            if len(primary) == 1:
                return primary[0]
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        pass
    return ""


def credential_intake(text: str) -> str:
    """Classify in memory and return only an action and an allowlisted name."""
    text = text.lstrip("\ufeff")  # Some Windows stdin writers prepend a UTF-8 BOM.
    labeled = _ALIASED_KEY_VALUE.search(text)
    labeled_provider = labeled.group(1).lower() if labeled else ""
    private = bool(_PRIVATE_VALUE.search(text) or _KEY_VALUE_WORDS.search(text)
                   or _NATURAL_KEY_VALUE.search(text) or _BARE_KEY_PAIR.search(text))
    if labeled_provider and _provider_credential_name(labeled_provider, labeled_provider):
        private = True
    rotation = _KEY_ROTATION.search(text)
    if (len(text) <= 1000 and not _KEY_CONTEXT_EXCLUSION.search(text)
            and (rotation or _KEY_USE.search(text))):
        name = _provider_credential_name(text, labeled_provider)
        if name:
            action = "provider-key-rotate" if rotation else "provider-key-use"
            return f"{action}:{name}"
    if private:
        return "private-input"
    if (not _ENV_WRITE.search(text) or _OTHER_SCOPE.search(text)
            or _COORDINATED_ENV_NAMES.search(text)):
        return ""
    names = {match.upper() for match in _ENV_NAME.findall(text)}
    if not names:
        names = {name.upper() for name in _EXPLICIT_ENV_NAME.findall(text)
                 if name.lower() not in {"in", "is", "as", "to", "and", "with", "for"}}
    if len(names) != 1 or not (_ENV_SUBJECT.search(text) or _CREDENTIAL_NAME.search(next(iter(names)))):
        return ""
    return "local-env-quick"


def local_environment_intake(text: str) -> str:
    """Preserve the three-way intake contract used by the managed adapter."""
    result = credential_intake(text)
    return "private-input" if result.startswith("provider-key-") else result


def credential_intake_context(text: str) -> str:
    action, _, name = credential_intake(text).partition(":")
    if action == "provider-key-use":
        return (f"PROVIDER_KEY_USE: {name}. Run scripts/use_project_keys.ps1 -Runtime -CheckName {name}. "
                "If present, resume within the user's conditions and authorized verification. For a new value use local masked input. "
                "Keep prompt and value out of tools, handoff and delegation. See DEMO1-LOCAL-QUICK-TASKS.md.")
    if action == "provider-key-rotate":
        return (f"PROVIDER_KEY_ROTATE: {name}. Use local masked input (-Replace for an existing user entry), "
                "then resume the authorized integration after the replacement receipt. Keep prompt and value out of "
                "tools, handoff and delegation. See DEMO1-LOCAL-QUICK-TASKS.md.")
    if action == "private-input":
        return ("PRIVATE_INPUT: Keep prompt and value out of tools, files, logs and delegation. "
                "Resolve provider and authorization before acting. Use the existing local masked input for an authorized write.")
    if action == "local-env-quick":
        return ("LOCAL_ENV_QUICK: Handle the Windows User-scope registration in this session. For a credential use "
                "scripts/set-local-provider-key.ps1 -Name <NAME> -Open (-Replace only if requested). Report actual status.")
    return ""


def projection_json(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def project_routes(root, page=0, max_bytes=8000):
    """Read-only, paginated view of the typed SSOT; never an authority cache.

    Every call reads current input bytes. Only parsing/rendering is reusable.
    The complete route body stays at source and is loaded on demand by callers.
    """
    root = Path(root).resolve()
    if type(page) is not int or page < 0 or not 2000 <= max_bytes <= 8000:
        raise ValueError("invalid-projection-page-or-budget")
    inputs, snapshots = [], {}
    def fresh_bytes(path):
        key = path
        if key not in snapshots:
            try:
                # [WHY 2026-10-25] pairedArtifact may pin a directory
                # ('scripts/relay/' on demo1-relay-collector); its snapshot is
                # the immediate (name, kind, size) listing so add/remove/resize
                # invalidates the cached projection like a file rewrite does.
                if path.is_dir():
                    data = projection_json(sorted(
                        (p.name, "d" if p.is_dir() else "f",
                         0 if p.is_dir() else p.stat().st_size)
                        for p in path.iterdir())).encode("utf-8")
                else:
                    data = path.read_bytes()
                stat = path.stat()
                snapshots[key] = (data, (stat.st_dev, stat.st_ino))
            except FileNotFoundError:
                snapshots[key] = (None, None)
        return snapshots[key]
    def checked_path(relative):
        relative = relative.partition("#")[0]
        # [WHY 2026-10-25] a single trailing '/' marks a directory
        # pairedArtifact ('scripts/relay/'); normalize it away so the segment
        # validator does not read it as an empty segment. '//' still fails.
        if relative.endswith("/"):
            relative = relative[:-1]
        path = Path(relative)
        if (path.is_absolute() or ":" in relative or "\\" in relative
                or any(part.casefold() in ("", ".", "..", ".secrets") for part in relative.split("/"))
                or path.name.casefold().startswith(".env") or path.name.casefold() in ("auth.json", "models_cache.json")):
            raise ValueError("invalid-route-path")
        path = root / path
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            raise ValueError("route-path-outside-root")
        if (any(part.casefold() == '.secrets' for part in resolved.relative_to(root).parts)
                or resolved.name.casefold().startswith('.env')
                or resolved.name.casefold() in ('auth.json', 'models_cache.json')):
            raise ValueError('invalid-route-path')
        return path
    def read(relative):
        path = checked_path(relative)
        data, stamp = fresh_bytes(path)
        inputs.append((relative, hashlib.sha256(data).hexdigest() if data is not None else None, stamp))
        fragment = relative.partition("#")[2]
        if data is not None and fragment:
            if path.suffix == ".json":
                def names(value):
                    if isinstance(value, dict):
                        return any(value.get(key) == fragment for key in ("id", "name", "canonicalId")) or any(names(v) for v in value.values())
                    return isinstance(value, list) and any(names(v) for v in value)
                present = names(json.loads(data))
            else:
                present = bool(re.search(r"(?m)^\s*-?\s*id:\s*['\"]?" + re.escape(fragment) + r"['\"]?\s*$", data.decode("utf-8-sig")))
            if not present:
                raise ValueError("route-fragment-missing")
        return data
    raw = read(".agents/skills/INDEX.md")
    if raw is None or len(raw) > 512 * 1024:
        raise ValueError("typed-index-missing-or-oversize")
    # Include the applicable instruction hierarchy and actual tool code bytes;
    # same-size rewrites and recreate operations cannot reuse an old view.
    for directory in list(reversed(root.parents)) + [root, root / ".agents", root / SKILLS_DIR]:
        for name in ("AGENTS.md", "AGENTS.override.md"):
            path = directory / name
            data, stamp = fresh_bytes(path)
            inputs.append((str(path), hashlib.sha256(data).hexdigest() if data is not None else None, stamp))
    inputs.append(("tool", hashlib.sha256(fresh_bytes(Path(__file__))[0]).hexdigest()))
    missing = []
    layout_key = ("layout", str(root), root.stat().st_dev, root.stat().st_ino,
                  projection_json(inputs), max_bytes)
    if layout_key in _PROJECTION_CACHE:
        pages = copy.deepcopy(_PROJECTION_CACHE[layout_key])
        # Parsing can be cached; current path resolution/protection cannot.
        for cached_page in pages:
            for row in cached_page["routes"]:
                for field in ("source", "pairedArtifact"):
                    if row.get(field):
                        checked_path(row[field])
    else:
        # Only scalar projection fields are read; nested routing contracts stay at
        # the typed source. This accepts its folded trigger without a new YAML dependency.
        text = raw.decode("utf-8-sig")
        starts = list(re.finditer(r"(?m)^  - [A-Za-z_]+:\s*([^\n]+)", text))
        rows, identities = [], set()
        digest_placeholder = "0" * 64
        for number, match in enumerate(starts):
            block = text[match.start():starts[number + 1].start() if number + 1 < len(starts) else len(text)]
            kind = re.search(r"(?m)^\s*-?\s*kind:\s*([^\n]+)", block)
            if not kind:
                raise ValueError("route-kind-missing")
            fields = {"kind": _scalar(kind.group(1))}
            for key in ("canonicalId", "source", "pairedArtifact", "status"):
                field = re.search(r"(?m)^\s+" + key + r":\s*([^\n]+)", block)
                if field:
                    parse = _projection_path_scalar if key in ("source", "pairedArtifact") else _scalar
                    fields[key] = parse(field.group(1))
            identity = (fields["kind"], fields.get("canonicalId"))
            if not all(isinstance(value, str) and value for value in identity) or not fields.get("source"):
                raise ValueError("route-identity-or-source-missing")
            if identity in identities:
                raise ValueError("duplicate-route-identity")
            identities.add(identity)
            trigger = re.search(r"(?m)^\s+trigger:\s*(.*)$", block)
            if trigger:
                value = trigger.group(1).strip()
                if value in (">-", ">", "|-", "|"):
                    value = " ".join(line.strip() for line in block[trigger.end():].splitlines()
                                     if line.strip() and not line.strip().startswith("```"))
                fields["trigger"] = str(_scalar(value) or "")[:80]
            for key in ("source", "pairedArtifact"):
                relative = fields.get(key)
                if relative:
                    checked_path(relative)
                    fields["sha256" if key == "source" else "pairedSha256"] = digest_placeholder
            rows.append(fields)
        if not rows:
            raise ValueError("typed-index-no-routes")
        base = {"schemaVersion": "awx.skill-projection.v1", "totalRoutes": len(rows),
                "page": 0, "nextPage": None, "cache": "miss", "fingerprint": digest_placeholder,
                "missingPaths": [], "missingPathsScope": "page", "routes": []}
        pages = [copy.deepcopy(base)]
        base_bytes = len(projection_json(base)) + 32
        page_bytes = base_bytes
        digest_savings = len(projection_json(digest_placeholder)) - len(projection_json(None))
        for row in rows:
            row_bytes = len(projection_json(row)) + 1
            # Budget a missingPaths entry and its comma after replacing the
            # digest with null. Use the worst case without reading off-page files.
            for field in ("source", "pairedArtifact"):
                if relative := row.get(field):
                    row_bytes += max(0, len(projection_json(relative)) + 1 - digest_savings)
            if base_bytes + row_bytes > max_bytes:
                raise ValueError("projection-row-or-missing-list-oversize")
            if page_bytes + row_bytes > max_bytes:
                pages[-1]["nextPage"] = len(pages)
                pages.append({**copy.deepcopy(base), "page": len(pages)})
                page_bytes = base_bytes
            pages[-1]["routes"].append(row)
            page_bytes += row_bytes
        if len(_PROJECTION_CACHE) >= 16:
            _PROJECTION_CACHE.clear()
        _PROJECTION_CACHE[layout_key] = copy.deepcopy(pages)
    if page >= len(pages):
        raise ValueError("projection-page-out-of-range")
    # Read/hash only this page's bodies; pagination does not eagerly load every
    # skill or script. Missing-path metadata is explicitly page-scoped.
    for fields in pages[page]["routes"]:
        for field in ("source", "pairedArtifact"):
            if fields.get(field):
                data = read(fields[field])
                fields["sha256" if field == "source" else "pairedSha256"] = inputs[-1][1]
                if data is None:
                    missing.append(fields[field])
                directory = checked_path(fields[field]).parent
                while directory != root:
                    for name in ("AGENTS.md", "AGENTS.override.md"):
                        read((directory / name).relative_to(root).as_posix())
                    directory = directory.parent
        source = fields["source"]
        if source.startswith(SKILLS_DIR + "/") and source.endswith("/SKILL.md"):
            current, seen = source.split("/")[2], set()
            for _ in range(4):
                if current in seen:
                    raise ValueError("route-alias-cycle")
                seen.add(current)
                content = read(SKILLS_DIR + "/" + current + "/SKILL.md")
                target = _frontmatter_redirect(root, current, content=content) if content is not None else None
                if not target:
                    break
                if not re.fullmatch(r"[A-Za-z0-9_.-]+", target):
                    raise ValueError("invalid-route-alias")
                if read(SKILLS_DIR + "/" + target + "/SKILL.md") is None:
                    raise ValueError("route-alias-target-missing")
                directory = root / SKILLS_DIR / target
                while directory != root:
                    for name in ('AGENTS.md', 'AGENTS.override.md'):
                        read((directory / name).relative_to(root).as_posix())
                    directory = directory.parent
                current = target
            else:
                raise ValueError("route-alias-depth")
    fingerprint = hashlib.sha256(projection_json(inputs).encode()).hexdigest()
    pages[page]["fingerprint"] = fingerprint
    pages[page]["missingPaths"] = sorted(set(missing))
    if len(projection_json(pages[page]).encode("utf-8")) > max_bytes:
        raise ValueError("projection-missing-list-oversize")
    key = (str(root), root.stat().st_dev, root.stat().st_ino, fingerprint, max_bytes, page)
    hit = key in _PROJECTION_CACHE
    result = copy.deepcopy(_PROJECTION_CACHE.get(key, pages[page]))
    result["cache"] = "hit" if hit else "miss"
    if len(_PROJECTION_CACHE) >= 16:
        _PROJECTION_CACHE.clear()
    _PROJECTION_CACHE[key] = copy.deepcopy(result)
    return result


# --- minimal YAML-subset loader (fallback when PyYAML is absent) -------------
# Supports exactly the index schema: comments, `key: scalar`, `key:` + nested
# block, `- item` scalar lists, `- key: value` maps inside lists, `[a, b]`
# inline lists, null/~, and quoted scalars. Anything else raises ValueError.

def _scalar(text):
    text = text.strip()
    if text in ("", "null", "~", "Null", "NULL"):
        return None
    if text in ("true", "True", "TRUE", "false", "False", "FALSE"):
        return text in ("true", "True", "TRUE")
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        # [WHY 2026-10-25] inner.split(",") also cut commas inside quoted scalars
        # ('a,b'), corrupting values. The lookahead splits only on a comma whose
        # remainder holds balanced '...'/"..." state, so quoted commas stay data.
        parts = re.split(r""",(?=(?:[^'"]|'[^']*'|"(?:[^"\\]|\\.)*")*$)""", inner)
        return [_scalar(part) for part in parts]
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return text


def _projection_path_scalar(text):
    """Parse a path scalar while preserving hash fragments inside quotes."""
    value = text.strip()
    if value.startswith(("'", '"')):
        quoted = re.fullmatch(r"""('(?:[^']|'')*'|"(?:[^"\\]|\\.)*")(?:[ \t]+#.*)?""", value)
        if quoted is None:
            raise ValueError("invalid-route-path")
        value = quoted.group(1)
    else:
        value = re.split(r"[ \t]+#", value, maxsplit=1)[0]
    return _scalar(value)


def _strip_comment(line):
    if line.lstrip().startswith("#"):
        return ""
    pos = line.find(" #")
    return line[:pos] if pos >= 0 else line


def _mini_yaml(text):
    lines = []
    for raw in text.splitlines():
        line = _strip_comment(raw.rstrip("\n")).rstrip()
        if line.strip():
            lines.append((len(line) - len(line.lstrip()), line.lstrip()))
    pos = 0

    def parse_block(indent):
        nonlocal pos
        is_list = lines[pos][1].startswith("- ") or lines[pos][1] == "-"
        container = [] if is_list else {}
        while pos < len(lines):
            ind, content = lines[pos]
            if ind < indent:
                break
            if ind > indent:
                raise ValueError(f"bad indent near: {content}")
            if is_list:
                if not (content.startswith("- ") or content == "-"):
                    break
                item_text = content[1:].strip()
                pos += 1
                if re.match(r"^[^\s:]+:(\s|$)", item_text):
                    key, _, val = item_text.partition(":")
                    item = {key.strip(): _scalar(val)}
                    if pos < len(lines) and lines[pos][0] > indent:
                        sub = parse_block(lines[pos][0])
                        if isinstance(sub, dict):
                            item.update(sub)
                    container.append(item)
                else:
                    container.append(_scalar(item_text))
            else:
                if content.startswith("- "):
                    break
                key, sep, val = content.partition(":")
                if not sep:
                    raise ValueError(f"expected key: line: {content}")
                key = key.strip()
                pos += 1
                if val.strip():
                    container[key] = _scalar(val)
                elif pos < len(lines) and lines[pos][0] > indent:
                    container[key] = parse_block(lines[pos][0])
                else:
                    container[key] = None
        return container

    result = parse_block(lines[0][0]) if lines else {}
    if not isinstance(result, dict):
        raise ValueError("index root must be a map")
    return result


def load_index(root, index_rel):
    path = Path(root) / index_rel
    raw = path.read_bytes()
    if len(raw) > 512 * 1024:
        raise ValueError("index-oversize")
    return parse_index(raw.decode("utf-8-sig"))


def parse_index(text):
    try:
        import yaml  # PyYAML fast path when present
        data = yaml.safe_load(text)
    except ImportError:
        data = _mini_yaml(text)
    except yaml.YAMLError as error:
        raise ValueError("index-invalid-yaml") from error
    if not isinstance(data, dict):
        raise ValueError("index-not-a-map")
    return data


# --- matching ---------------------------------------------------------------

def _norm(text):
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


_SD_SKILL_PREFIX = re.compile(
    r"(?:\$demo1-skydive-(?:intake|develop)|"
    r"\[\$(?P<link>demo1-skydive-(?:intake|develop))\]\((?P<path>[^)\r\n]+)\))\s+"
)
_SD_STOP = re.compile(
    r"(?:^|[.!?…;\n|,])\s*"
    r"(?:(?:아니(?:요)?|일단|우선|이제|지금은|여기서|여기까지(?:\s*하고)?|이쯤에서|잠시|잠깐)\s+)*"
    r"(?:잠깐(?:만)?|그만(?:\s*해)?|멈춰(?:\s*봐)?|멈춤(?=\s*(?:$|[,.!?…;\n]))|중단(?:\s*해)?|기다려|"
    r"끝까지\s*(?:들어\s*봐|들으라고|들어(?=\s*(?:$|[,.!?…;\n]|줘|주세요|주십시오)))|"
    r"(?:더\s*)?(?:진행|계속|실행)하지\s*(?:마(?:라|세요)?|말아)|"
    r"(?:please\s+)?(?:stop|wait|hold on))"
    r"(?:\s*(?:줘|주세요|주십시오|요))?"
    r"(?!\s+(?:(?:기다리|멈추|그만하|중단하)(?:라는|라고|도록)|(?:해\s+)?달라(?:는|고)))"
    r"(?=$|[\s,.!?…;])",
    re.I,
)
_SD_DATA = re.compile(
    r"(?:[>\[|]|\x60{3}|~{3}|\d{4}-\d{2}-\d{2}\s|"
    r"(?:예문|예시|인용)(?:\s*[:：]|(?:로|처럼)\s)|"
    r"(?:로그|화면|출력)(?:\s+(?:내용|기록))?\s*[:：]|"
    r"(?:example|log|transcript|output|user|assistant|system)\s*[:：])",
    re.I,
)
_SD_QUOTE = re.compile(r'\x60{3}[\s\S]*?\x60{3}|\x60([^\n\x60]+)\x60|'
                       r'"[^"\n]*"|“[^”\n]*”|(?<!\w)\'[^\'\n]*\'|‘[^’\n]*’')
_REFERENCE_LABEL = re.compile(
    r"(?:화면(?:[ \t]+(?:내용|출력))?|로그(?:[ \t]+(?:내용|기록))?|인용(?:문)?|"
    r"screen(?:[ \t]+(?:capture|output))?|log(?:[ \t]+(?:entry|output))?|quote|transcript)[ \t]*[:：]",
    re.I,
)
_SD_DEVELOP_LIMIT = re.compile(
    r"(?:문안|초안|지시서|프롬프트)\s*(?:만|[을를]?\s*(?:써|작성|만들))|"
    r"(?:조회|원인)\s*만|(?:수정|변경|구현|고치)\s*(?:하)?지\s*(?:마|말|않)|"
    r"\b(?:only\s+(?:a\s+)?(?:draft|example)|(?:draft|example)\s+only|"
    r"read[- ]only|do not|don't|never)\b",
    re.I,
)
_SD_KOREAN_ACTION = re.compile(
    r"(.+?)\s+(?:(?:개발|수정|변경|구현|개선|적용|확인|검증|조사|점검|테스트|디버깅|리팩터링|분석|정리)\s*해|"
    r"고쳐|바꿔|살펴봐|추가해|삭제해|이어\s*(?:가|서\s*해))(?:\s*(?:줘|주세요|주십시오))?[.!?]*"
)
_SD_ENGLISH_ACTION = re.compile(
    r"(?:please\s+)?(?:fix|edit|modify|implement|debug|check|verify|test|refactor)\s+(.+)",
    re.I,
)
_SD_VAGUE_TARGET = re.compile(
    r"(?:(?:이|그|저|아까\s*하던|지금|이전)\s+)?"
    r"(?:코드|파일|버그|오류|기능|작업|대상|개발|테스트|문제|이거|저거|그거)[을를은는]?[.!?]*|"
    r"(?:this|that|it|the\s+(?:code|file|bug|issue))[\s.!?]*",
    re.I,
)


def _skydive_development_request(body):
    body = body.strip().removeprefix("|").lstrip()
    if _SD_DATA.match(body) or _REFERENCE_LABEL.match(body):
        return False
    # A quoted file path can name a target, but a quoted instruction cannot.
    def quoted_target(quote):
        path = quote[1]
        return path if path and re.fullmatch(r"[\w./\\-]+\.\w+", path) else " "

    direct = _SD_QUOTE.sub(quoted_target, body)
    if _SD_STOP.search(direct) or _SD_DEVELOP_LIMIT.search(direct):
        return False
    # The opening request must carry the intent. Later constraints still apply.
    request = re.split(r"(?<=[.!?])[^\S\n]+|\n", direct, maxsplit=1)[0].strip()
    action = _SD_KOREAN_ACTION.fullmatch(request) or _SD_ENGLISH_ACTION.fullmatch(request)
    target = action[1].strip() if action else ""
    # Removing a quoted instruction can leave a Korean particle as the only target.
    if not action or target in {"을", "를", "만", "대로", "이걸", "그걸"}:
        return False
    verb = request[action.end(1):].strip()
    if verb.startswith("확인") and re.search(r"(?:진행\s*(?:상황|상태)|작업\s*상태)(?:만|[을를])?$", target):
        return False
    if verb.startswith("적용"):
        # The object must stand on its own, not refer back to supplied instructions.
        if re.search(r"(?:대로|지시(?:사항)?|명령|내용|요청|인용문|예시)(?:만|[을를])?$", target):
            return False
        if re.search(r"적용\s*하지\s*(?:마|말|않)", direct):
            return False
    if re.search(r"정리\s*해", verb):
        if not re.search(r"(?:소스|코드|모듈|스크립트|클래스|함수|패키지|\.\w+\b)", target):
            return False
    return bool(re.search(r"\w", target) and not _SD_VAGUE_TARGET.fullmatch(target))


def is_reference_only(user_text):
    """Recognize a supplied screen, log, or quotation with no outside request."""
    text = (user_text or "").strip()
    label = _REFERENCE_LABEL.match(text)
    if label:
        text = text[label.end():].strip()
    quote = _SD_QUOTE.match(text)
    if quote:
        return quote.end() == len(text)
    if text.startswith(">"):
        return all(line.lstrip().startswith(">") for line in text.splitlines() if line.strip())
    return bool(label and len(text.splitlines()) <= 1)


_TOOLS_TARGET = re.compile(
    r"개발\s*(?:도구|툴)|(?:이|선택한|지정한)\s*폴더(?:의)?\s*도구|mcp\s*서버\s*(?:도구|파일)|"
    r"(?:powershell|python|파워셸|파워쉘|파이썬|mcp)\s*"
    r"(?:[·/와과+\s]*(?:powershell|python|파워셸|파워쉘|파이썬))*\s*(?:관련\s*)?"
    r"(?:스크립트|파일|도구|툴|폴더|scripts?)|\.(?:ps1|psm1|psd1|pyw?)\b", re.I)
_TOOLS_ACTION = re.compile(r"정리|분류|색인|목록|보관|복원|되돌려|옮겨")
_TOOLS_EXPLICIT = "$organize-windows-dev-tools"


def windows_tools_recommendation(index, user_text, root):
    """Recommend reading a skill only. No command or file authority here."""
    raw = user_text.strip()
    explicit = raw.startswith(_TOOLS_EXPLICIT) or raw.startswith("[" + _TOOLS_EXPLICIT + "](")
    if not explicit and not (_TOOLS_TARGET.search(raw) and _TOOLS_ACTION.search(raw)):
        return None
    if re.search(r"빌드\s*캐시|프로세스\s*(?:종료|정리)|지시서\s*정리", raw):
        return None
    result = dict(schemaVersion=SCHEMA, primary=None, optional=None, intent=None,
                  via="windows-dev-tools", executionStatus="NOT_RUN", score=0,
                  forbidden_skipped=list(index.get("default_forbid_families") or []),
                  unlocked_families=[], readOnly=True)
    direct = _SD_QUOTE.sub(" ", raw)
    # A preservation constraint can accompany a positive filing request.
    direct = re.sub(r"(?:삭제|덮어쓰기)\s*(?:없이|금지|하지\s*(?:마세요|마|말고|않고))", " ", direct)
    if (_SD_STOP.search(direct) or _SD_DEVELOP_LIMIT.search(direct)
            or re.search(r"문안|초안|지시서|인용|예시|적힌|화면|프롬프트|"
                         r"(?<!복원 )(?<!되돌리는 )방법|설명해|상태\s*(?:조회|확인)|진행\s*상황|"
                         r"어디까지|했어|했나요|정리\s*안\s*해|하지\s*않|안\s*(?:정리|옮겨)|"
                         r"그만|잠깐|멈춰|중단|하지\s*(?:마|말|않)|말아|삭제|지워|"
                         r"해\s*달라|해\s*줘라|적어\s*줘|작성해", direct)
            or not _TOOLS_ACTION.search(direct)
            or not (explicit or _TOOLS_TARGET.search(direct))):
        return {**result, "reason": "no-direct-organization-request"}
    for entry in index.get("intents") or []:
        if isinstance(entry, dict) and entry.get("intent") == "windows-dev-tools":
            result.update(intent=entry["intent"], primary=entry["primary_skill"], score=1)
            return _finalize_skill_plan(root, result, index.get("families") or {})
    return {**result, "reason": "windows-dev-tools-unavailable"}


def skydive_recommendation(index, user_text, root):
    """Resolve direct Skydive requests and hold evidence-only input."""
    text = (user_text or "").lstrip()
    prefix = _SD_SKILL_PREFIX.match(text)
    if prefix:
        skill = prefix["link"]
        if not skill or Path(prefix["path"].strip("<>")) == Path(root).resolve() / SKILLS_DIR / skill / "SKILL.md":
            text = text[prefix.end():]
    marker = re.search(r"\[SD[가-힣]+\]", text)
    if not marker and not is_reference_only(text):
        return None
    result = {
        "schemaVersion": SCHEMA, "intent": None, "primary": None,
        "optional": None, "score": 0, "via": "skydive-entry",
        "forbidden_skipped": list(index.get("default_forbid_families") or []),
        "unlocked_families": [], "executionStatus": "NOT_RUN",
    }
    if not marker:
        return {**result, "reason": "skydive-reference-only"}
    if marker.start() != 0:
        return {**result, "reason": "skydive-direct-marker-required"}
    if Path(root).resolve() != Path(__file__).resolve().parents[1]:
        return {**result, "reason": "skydive-project-required"}
    for entry in index.get("intents") or []:
        if not isinstance(entry, dict) or entry.get("skydive_tag") != marker[0]:
            continue
        body = text[marker.end():].strip()
        if entry.get("readOnly"):
            operation, separator, payload = body.partition("|")
            matches = (separator and payload.strip()
                       and _norm(operation) in (entry.get("operations") or [])
                       and not _SD_STOP.search(_SD_QUOTE.sub(" ", payload.lstrip())))
        else:
            matches = _skydive_development_request(body)
        if not matches:
            return {**result, "reason": "skydive-direct-intent-required"}
        result.update(intent=entry["intent"], primary=entry["primary_skill"], score=1)
        if entry.get("readOnly"):
            result.update(access="read-only", readOnly=True)
        return _finalize_skill_plan(root, result, index.get("families") or {})
    reason = ("skydive-tag-not-indexed" if marker[0] in ("[SD개발]", "[SD접수]")
              else "skydive-unsupported-tag")
    return {**result, "reason": reason}


_BROWSER_DENIED = re.compile(
    r"브라우저(?:는|를|도)?\s*(?:(?:열|띄우|실행하|사용하|검증하)지\s*(?:마|말|않)|없이|제외|금지)")


def _recommendation_text(user_text, index):
    """Score affirmative clauses only; never rewrite the caller's request.

    This is a conservative recommendation view, not execution/approval logic.
    Unclear exclusions/alternatives and incidental quotes supply no evidence.
    """
    parts = re.split(
        r"(?<=[.!?])\s+|[;\n]+|\bbut\s+(?:do\s+)?|"
        r"(?<=말고)\s*|(?<=아니라)\s*|(?<=하고)\s+|"
        r",\s*(?=(?:use|choose|select|do\s+not|don't|not)\b|(?:가상\s*)?브라우저)|"
        r"\s+(?=(?:and\s+)?(?:do\s+not|don't|never|without|instead\s+of)\b)",
        _BROWSER_DENIED.sub(" ", user_text or ""), flags=re.I)
    affirmative = []
    for part in parts:
        # A quote is a mention unless an affirmative command explicitly uses it.
        def quote(match):
            prefix, suffix = part[:match.start()], part[match.end():]
            selected = re.search(r"\b(?:use|using|choose|select|invoke|run|call)\s*$", prefix, re.I)
            selected = selected or re.match(r"\s*(?:을|를)?\s*(?:사용|선택|실행|호출)", suffix)
            return match.group() if selected else " "
        part = re.sub(r'"[^"\n]*"|(?<!\w)\'[^\'\n]*\'|`[^`\n]*`', quote, part)
        # Goal-switch origin & non-propagation stripping: score the destination/target
        # rather than the superseded origin ("switch from X to Y") or excluded leak source
        # ("X 제약이 Y에 전파되지 않게" / "X 기능을 보존하되 Y").
        part = re.sub(
            r"\b(?:switch(?:ing)?|transition(?:ing)?|move|moving|pivot(?:ing)?|shift(?:ing)?)"
            r"\s+(?:away\s+)?from\s+.+?\s+to\s+",
            " ", part, flags=re.I)
        part = re.sub(
            r"\b(?:prevent|stop|keep|avoid)\s+.+?\s+(?:constraints?|limits?|rules?|policies|guidelines?)"
            r"\s+from\s+(?:propagating|leaking|bleeding|spreading)\s+(?:into|to)\s+",
            " ", part, flags=re.I)
        part = re.sub(
            r"(?:^|[\s,])[^\n,.!?;]+?(?:에서|로부터)\s+"
            r"(?=.+?(?:으로|로)\s*(?:전환|스위칭|변경|이동|넘어가|바꿔))",
            " ", part)
        part = re.sub(r"[^\n,.!?;]+?\s*(?:보존|유지)하되\s*,?\s*", " ", part)
        part = re.sub(
            r"[^\n,.!?;]*?(?:제약|지침|규칙|한계|설정)(?:과\s*개발\s*지침)?(?:이|가)\s+"
            r"([^\n,.!?;]+?)(?:에|으로|로)\s*(?:불필요하게\s*)?(?:전파|누수|영향|오염)[^\n,.!?;]*?(?:않게|않도록)\s*",
            r"\1 ", part)
        if re.search(
                r"\b(?:do\s+not|don't|never|avoid|exclude|without)\b|"
                r"^\s*(?:not\b|instead\s+of)|\b(?:forbidden|prohibited)\b|"
                r"지\s*(?:마|말)|(?:분석|실행|사용)(?:은|는|을|를)?\s*하지\s*않|말고|아니라|금지|제외", part, re.I):
            # Preserve existing literal behavior requests expressed negatively
            # by the index itself; excluded tool names do not meet this test.
            for entry in index.get("intents") or []:
                if not isinstance(entry, dict):
                    continue
                for pattern in entry.get("match") or []:
                    if (isinstance(pattern, str) and not pattern.startswith("re:") and pattern.lower() in part.lower()
                            and re.search(r"\b(?:not|never|avoid)\b|지(?:\s*(?:마|말)|$)", pattern, re.I)):
                        affirmative.append(pattern)
            continue
        if (re.search(r"\?.*\bor\b|\bor\b.*\?", part, re.I)
                or re.search(r"\b(?:maybe|perhaps|not sure|undecided)\b.*\bor\b", part, re.I)
                or re.search(r"(?:또는|혹은).*(?:모르|미정|결정하지|불명확)", part)
                or re.search(r"(?:쓸지|할지).*(?:모르|미정)", part)
                or re.fullmatch(r"\s*[\w.-]+\s*\?\s*", part)
                or (re.search(r"\bis\s+not\b", part, re.I)
                    and not re.search(r"\bnot\s+(?:working|configured|available|reachable|responding|running)\b", part, re.I))):
            continue
        affirmative.append(part)
    return " ".join(affirmative)


def _match_count(patterns, text):
    count = 0
    for pat in patterns or []:
        if not isinstance(pat, str):
            continue
        if pat.startswith("re:"):
            try:
                if re.search(pat[3:], text, re.IGNORECASE):
                    count += 1
            except re.error:
                continue
        elif pat.lower() in text:
            count += 1
    return count


# --- skill folder / alias redirect resolution -------------------------------

def _frontmatter_redirect(root, skill_name, *, content=None):
    """`redirect:` target declared in a skill's SKILL.md frontmatter, or None."""
    path = Path(root) / SKILLS_DIR / skill_name / "SKILL.md"
    try:
        head = (path.read_bytes() if content is None else content)[:8192].decode("utf-8-sig", errors="replace")
    except OSError:
        return None
    lines = head.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = re.match(r"^redirect\s*:\s*(\S+)", line)
        if match:
            return match.group(1).strip().strip("\"'")
    return None


def _follow_redirects(root, name, redirects, *, read_redirect=None):
    """Return the final alias destination and record every traversed hop."""
    read_redirect = read_redirect or (lambda skill: _frontmatter_redirect(root, skill))
    seen = {name}
    current = name
    for _ in range(4):
        if not skill_name_valid(current):
            return current
        target = read_redirect(current)
        if not target:
            return current
        if target in seen:
            raise ValueError("route-alias-cycle")
        if not skill_name_valid(target):
            raise ValueError("invalid-route-alias")
        redirects[current] = target
        seen.add(target)
        current = target
    raise ValueError("route-alias-depth")


def skill_name_valid(name):
    return isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name) is not None


def _skill_exists(root, name):
    return skill_name_valid(name) and (Path(root) / SKILLS_DIR / name / "SKILL.md").is_file()


def _family_veto_skills(families, forbidden):
    hard, soft = set(), set()
    for name in forbidden:
        family = families.get(name) or {}
        tier = soft if family.get("veto") == "soft" else hard
        tier.update(family.get("skills") or [])
    return hard, soft - hard


def _section_present(root, owner, content, section):
    if not isinstance(section, str):
        return False
    ref, _, heading = section.rpartition("#")
    if not skill_name_valid(heading):
        return False
    if ref:
        if not re.fullmatch(r"references/[a-z0-9_-]+\.md", ref) or ref.encode() not in content:
            return False
        folder = Path(root) / SKILLS_DIR / owner
        path = folder / ref
        try:
            if not path.resolve().is_relative_to(folder.resolve()):
                return False
            content = path.read_bytes()
        except OSError:
            return False
    elif "#" in section:
        return False
    lines = content.decode("utf-8-sig", errors="replace").splitlines()
    starts = [i for i, line in enumerate(lines) if line.rstrip() == f"### {heading}"]
    if len(starts) != 1:
        return False
    first = next((s.strip() for s in lines[starts[0] + 1:] if s.strip()), "")
    return bool(first) and not first.startswith(("#", "<!--"))


def _finalize_skill_plan(root, result, families, *, section=None):
    redirects = {}
    missing = set()
    bodies = {}

    def redirect(skill):
        if skill not in bodies:
            try:
                bodies[skill] = (Path(root) / SKILLS_DIR / skill / "SKILL.md").read_bytes()
            except OSError:
                bodies[skill] = b""
        return _frontmatter_redirect(root, skill, content=bodies[skill])

    def follow(name):
        if name is None:
            return None
        final = _follow_redirects(root, name, redirects, read_redirect=redirect)
        if not _skill_exists(root, final):
            missing.add(final)
        return final

    try:
        for slot in ("primary", "optional"):
            result[slot] = follow(result[slot])
        if "guards" in result:
            result["guards"] = list(dict.fromkeys(follow(guard) for guard in result["guards"]))
    except ValueError as exc:
        return {"schemaVersion": SCHEMA, "status": "error", "reason": str(exc),
                "primary": None, "optional": None, "guards": []}
    if missing:
        return _missing_skill_error(root, result, missing)
    hard, soft = _family_veto_skills(families, result.get("forbidden_skipped", []))
    for slot in ("primary", "optional"):
        skill = result[slot]
        if skill in hard:
            vetoed = result.setdefault("vetoed", [])
            if skill not in vetoed:
                vetoed.append(skill)
            result[slot] = None
        elif skill in soft:
            relaxed = result.setdefault("veto_relaxed", [])
            if skill not in relaxed:
                relaxed.append(skill)
    if "guards" in result:
        result["guards"] = [guard for guard in result["guards"] if guard != result["primary"]]
    if result["optional"] == result["primary"] or result["optional"] in result.get("guards", []):
        result["optional"] = None
    if section is not None and result["primary"]:
        # A consolidated workflow must be present exactly once in the final owner's body.
        if not _section_present(root, result["primary"], bodies[result["primary"]], section):
            return {"schemaVersion": SCHEMA, "status": "error", "reason": "invalid-skill-section",
                    "primary": None, "optional": None, "guards": []}
        result["skillSection"] = section
    candidates = [s for s in (result["primary"], *result.get("guards", []), result["optional"]) if s]
    if len(candidates) > 3:
        result["skillLoadout"] = candidates[:3]
        result["loadoutDropped"] = [*result.get("loadoutDropped", []), *candidates[3:]]
    if redirects or "redirects" in result:
        result["redirects"] = redirects
    return result


def _missing_skill_error(root, result, missing):
    try:
        known = sorted(p.name for p in (Path(root) / SKILLS_DIR).iterdir() if p.is_dir())
    except OSError:
        known = []
    for key in ("autoPromotedFrom", "redirects"):
        result.pop(key, None)
    result.update({
        "primary": None,
        "optional": None,
        "guards": [],
        "status": "error",
        "reason": "skill-folder-missing",
        "missing": sorted(missing),
        "suggestions": {
            name: difflib.get_close_matches(name, known, n=3, cutoff=0.3)
            for name in sorted(missing)
        },
    })
    return result


# --- difficulty auto-promote (index `auto_promote` block) ---------------------
# tier0_light = 기본(출력 계약 불변) < tier1_tactical < tier2_strategic.
# 승격된 티어의 primary/optional_skill과 unlock_families는 인덱스에서 읽는다.

_SUBSYSTEM_BOUNDARY = r"(?<![a-z0-9]){}(?![a-z0-9])"


def _subsystem_name_hits(names, text):
    """Count distinct canonical subsystem names mentioned (extremez/overdrive/
    cfvm/moe). `extreme-z` and `extremez` canonicalize to one hit."""
    canon = set()
    for name in names or []:
        if not isinstance(name, str) or not name:
            continue
        norm = re.sub(r"[^a-z0-9]", "", name.lower())
        if norm and re.search(_SUBSYSTEM_BOUNDARY.format(re.escape(name.lower())), text):
            canon.add(norm)
    return len(canon)


def _auto_promote(index, text):
    """Return (tier, matched_signals, tier_cfg). tier2 is evaluated before
    tier1 so strategic signals always win; tier0_light means no promotion."""
    promote = index.get("auto_promote") or {}
    names = promote.get("subsystem_names") or []
    multi = _subsystem_name_hits(names, text) >= 2
    for tier in ("tier2_strategic", "tier1_tactical"):
        cfg = promote.get(tier) or {}
        hits = []
        for pat in cfg.get("signals") or []:
            if pat == "multi_subsystem":
                if multi:
                    hits.append(pat)
            elif _match_count([pat], text):
                hits.append(pat)
        if hits:
            return tier, hits, cfg
    return "tier0_light", [], {}


def _invariant_guards(index):
    """승격 시 항상 함께 적용되는 불변 가드 스킬 목록(index `invariant_guards`)."""
    return list((index.get("auto_promote") or {}).get("invariant_guards") or [])


def _positive_weight(entry, positive_stats):
    """Bounded optional positive-evidence weight used only as an exact-score tie-breaker."""
    def number(value):
        try:
            return float(value or 0.0)
        except (TypeError, ValueError):
            return 0.0
    def value_weight(value):
        if isinstance(value, dict):
            direct = number(value.get("positiveBoost") or value.get("positive_boost") or value.get("boost"))
            if direct:
                return direct
            return 3.0 * number(value.get("firstPassVerifiedWins") or value.get("verifiedWins"))
        return number(value)
    names = [entry.get("intent"), entry.get("primary_skill"), entry.get("optional_skill")]
    names.extend(f"skill:{name}" for name in (entry.get("primary_skill"), entry.get("optional_skill")) if name)
    weight = value_weight({"positiveBoost": entry.get("positiveBoost"), "verifiedWins": entry.get("verifiedWins")})
    if isinstance(positive_stats, dict):
        sources = [positive_stats]
        for key in ("intents", "skills", "arms"):
            if isinstance(positive_stats.get(key), dict):
                sources.append(positive_stats[key])
        for source in sources:
            for name in names:
                if name in source:
                    weight = max(weight, value_weight(source.get(name)))
    return min(10.0, max(0.0, weight))


def resolve(index, user_text, root=".", positive_stats=None, *, include_section=False):
    skydive = skydive_recommendation(index, user_text, root)
    if skydive is not None:
        return skydive
    tools = windows_tools_recommendation(index, user_text or "", root)
    if tools is not None:
        return tools
    text = _norm(_recommendation_text(user_text, index))
    named = re.match(r"^\s*\$([a-z0-9][a-z0-9_-]*)(?=\s|$)", user_text or "")
    # An excluded name can itself be an index keyword. Strip mentions before
    # scoring so a denial or an undecided choice cannot win by either path.
    if named and re.match(
            r"\s*[,.:;!?-]?\s*(?:(?:do\s+not|don't|never|avoid|without|or|instead\s+of)\b|"
            r"대신|또는|혹은|말고|아니라|제외|금지)", user_text[named.end():], re.I):
        text = re.sub(r"\$[a-z0-9][a-z0-9_-]*", " ", text).strip()
        named = None
    browser_denied = _BROWSER_DENIED.search(user_text or "")
    families = index.get("families") or {}
    defaults = index.get("default_forbid_families") or []
    tier, tier_hits, tier_cfg = _auto_promote(index, text)
    tier_unlocks = set(tier_cfg.get("unlock_families") or [])

    unlocked = sorted(
        name for name, fam in families.items()
        if _match_count((fam or {}).get("unlock"), text) > 0
    )
    unlocked = sorted(set(unlocked) | tier_unlocks)

    intents = index.get("intents") or []
    scored = []
    for entry in intents:
        if not isinstance(entry, dict):
            continue
        if browser_denied and entry.get("primary_skill") == "demo1-browser-quality":
            continue
        score = _match_count(entry.get("match"), text)
        if score:
            scored.append((score, entry))
    # Group-scoped deterministic precedence arbitration (e.g. vibe-korean-arbiter:
    # stop > readonly-status > directive-only > delegate-execute > resume).
    # Intents without `precedence_group` are untouched.
    group_max: dict[str, int] = {}
    for _, entry in scored:
        grp = entry.get("precedence_group")
        if grp:
            try:
                rank = int(entry.get("precedence_rank") or 0)
            except (TypeError, ValueError):
                rank = 0
            if grp not in group_max or rank > group_max[grp]:
                group_max[grp] = rank
    if group_max:
        scored = [
            (s, e) for s, e in scored
            if not e.get("precedence_group")
            or int(e.get("precedence_rank") or 0) == group_max[e["precedence_group"]]
        ]
    # Top-level overrides: explicit stop/halt wins over everything; readonly-status wins over non-stop intents (e.g. handoff-reply).
    stop_hits = [(s, e) for s, e in scored if e.get("intent") == "vibe-stop-halt"]
    readonly_hits = [(s, e) for s, e in scored if e.get("intent") == "vibe-readonly-status"]
    if stop_hits:
        scored = stop_hits
    elif readonly_hits:
        scored = readonly_hits
    elif tier == "tier0_light":
        # Only a leading affirmative invocation can nominate a skill. Keep normal
        # family vetoes, alias checks and the stop/read-only precedence above.
        if named and text.startswith(named.group().strip()) and _skill_exists(root, named[1]):
            if not (browser_denied and named[1] in ("demo1-browser-quality", "virtual-chat-user")):
                scored = [(1, {"intent": "explicit-skill", "primary_skill": named[1]})]
    # `explicit: true` intents name a gated family/flow in the user's own words;
    # any scored explicit intent outranks generic intents regardless of score
    # (e.g. "PatchDrop" must not lose to source-write's `patch` substring).
    pool = [pair for pair in scored if pair[1].get("explicit")] or scored
    positive_weights = {id(entry): _positive_weight(entry, positive_stats) for _, entry in pool}
    best_pair = max(pool, key=lambda pair: (pair[0], positive_weights.get(id(pair[1]), 0.0))) if pool else None
    best = best_pair[1] if best_pair else None
    positive_weight = positive_weights.get(id(best), 0.0) if best else 0.0
    positive_tie = bool(best_pair and positive_weight > 0 and sum(1 for score_, _entry in pool if score_ == best_pair[0]) > 1)
    score = max((s for s, _ in scored), default=0)
    soft_score = 0

    if best is None:
        # Soft/fuzzy pass: low-precision `soft` cues (paraphrase/typo words)
        # rescue an ask that missed every `match` pattern. Only fires on a
        # total precision miss — it never reorders a scored result.
        soft_scored = []
        for entry in intents:
            if not isinstance(entry, dict):
                continue
            hits = _match_count(entry.get("soft"), text)
            if hits:
                soft_scored.append((hits, entry))
        soft_pool = [pair for pair in soft_scored if pair[1].get("explicit")] or soft_scored
        if soft_pool:
            soft_score, best = max(soft_pool, key=lambda pair: pair[0])

    if best is None:
        fallback = index.get("fallback") or {}
        signals = fallback.get("development_signals")
        use_fallback = signals is None or _match_count(signals, text) > 0
        primary = fallback.get("primary_skill") if use_fallback else None
        optional = fallback.get("optional_skill") if use_fallback else None
        result = {
            "schemaVersion": SCHEMA,
            "intent": None,
            "primary": primary,
            "optional": optional,
            "forbidden_skipped": sorted(set(defaults) - set(unlocked)),
            "unlocked_families": unlocked,
            "score": 0,
            "via": "fallback" if use_fallback else "none",
            "notes": fallback.get("notes") if use_fallback else None,
        }
        if tier != "tier0_light":
            result["autoPromotedFrom"] = {
                "intent": None, "primary": primary, "optional": optional}
            result["primary"] = tier_cfg.get("primary_skill") or primary
            result["optional"] = tier_cfg.get("optional_skill") or optional
            result["tier"] = tier
            result["tierSignals"] = tier_hits
            guards = _invariant_guards(index)
            if guards:
                result["guards"] = guards
        return _finalize_skill_plan(root, result, families)

    forbidden = (set(defaults) | set(best.get("forbid_families") or [])) - set(unlocked)
    # `veto: hard` (default) drops the family's skills; `veto: soft` keeps them
    # and only reports `veto_relaxed` — advisory/deliberation skills may stay
    # routed, destructive pipelines (macsrc-patchdrop) stay hard.
    hard_skills, soft_skills = _family_veto_skills(families, forbidden)
    primary, optional = best.get("primary_skill"), best.get("optional_skill")
    if (best.get("browser_check") and not browser_denied
            and ("브라우저" in text or all(word in text for word in ("채팅", "오류", "취소")))):
        optional = best["browser_check"]
    vetoed, veto_relaxed = [], []
    if primary in hard_skills:
        vetoed.append(primary)
        primary = None
    elif primary in soft_skills:
        veto_relaxed.append(primary)
    if optional in hard_skills:
        vetoed.append(optional)
        optional = None
    elif optional in soft_skills:
        veto_relaxed.append(optional)

    # Difficulty promotion: tier2 overrides primary+optional with the tier's
    # configured high-performance skills (already unlocked above so the veto
    # pass cannot strip them); tier1 keeps the resolved primary and only fills
    # an empty optional slot. The pre-promotion routing is preserved for audit.
    promoted_from = None
    if tier != "tier0_light":
        promoted_from = {
            "intent": best.get("intent"),
            "primary": primary,
            "optional": optional,
        }
        if tier_cfg.get("primary_skill"):
            primary = tier_cfg["primary_skill"]
        if optional is None or tier_cfg.get("optional_skill"):
            optional = tier_cfg.get("optional_skill") or optional

    result = {
        "schemaVersion": SCHEMA,
        "intent": best.get("intent"),
        "primary": primary,
        "optional": optional,
        "forbidden_skipped": sorted(forbidden),
        "unlocked_families": unlocked,
        "score": score,
        "soft": soft_score > 0,
        "softScore": soft_score,
        "vetoed": vetoed,
        "veto_relaxed": veto_relaxed,
        "redirects": {},
        "notes": best.get("notes"),
    }
    for key in ("access", "executionStatus", "readOnly", "evidenceRequirements"):
        if key in best:
            result[key] = best[key]
    if positive_tie:
        result["positiveTieBreak"] = {"weight": positive_weight, "cap": 10.0, "scope": "exact-score-tie-only"}
    if tier != "tier0_light":
        result["tier"] = tier
        result["tierSignals"] = tier_hits
        result["autoPromotedFrom"] = promoted_from
        guards = _invariant_guards(index)
        if guards:
            result["guards"] = guards
    section = best.get("skill_section") if include_section and primary == best.get("primary_skill") else None
    return _finalize_skill_plan(root, result, families, section=section)


def _list_intents(index):
    return {
        "schemaVersion": SCHEMA,
        "default_forbid_families": index.get("default_forbid_families") or [],
        "families": sorted((index.get("families") or {}).keys()),
        "intents": [
            {
                "intent": entry.get("intent"),
                "primary": entry.get("primary_skill"),
                "optional": entry.get("optional_skill"),
                "explicit": bool(entry.get("explicit")),
            }
            for entry in (index.get("intents") or [])
            if isinstance(entry, dict)
        ],
        "fallback": index.get("fallback") or {},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", default="resolve", choices=("resolve", "catalog", "local-env-intake"))
    parser.add_argument("text", nargs="?", default="", help="User ask to resolve")
    parser.add_argument("--root", default=".")
    parser.add_argument("--index", default=DEFAULT_INDEX)
    parser.add_argument("--page", type=int, default=0, help="catalog: zero-based page, at most 8000 UTF-8 bytes")
    parser.add_argument("--list-intents", action="store_true",
                        help="Print the intent table as JSON and exit")
    parser.add_argument("--intake-context", action="store_true", help="Emit safe guidance for local-env-intake")
    parser.add_argument("--text-file", default=None,
                        help="Read the ask from a UTF-8 file ('-' = stdin); "
                             "takes precedence over positional text")
    args = parser.parse_args()
    if args.action == "local-env-intake":
        classify = credential_intake_context if args.intake_context else local_environment_intake
        text = sys.stdin.read()
        if args.intake_context and not text:
            return 2
        print(classify(text))
        return 0
    try:
        if args.action == "catalog":
            print(projection_json(project_routes(args.root, args.page)))
            return 0
        index = load_index(args.root, args.index)
        if args.list_intents:
            result = _list_intents(index)
        else:
            text = args.text
            if args.text_file is not None:
                if args.text_file == "-":
                    text = sys.stdin.read()
                else:
                    text = Path(args.text_file).read_text(encoding="utf-8")
            result = resolve(index, text, args.root)
    except (OSError, ValueError, KeyError, TypeError) as error:
        result = {"schemaVersion": SCHEMA, "status": "error",
                  "reason": str(error) or "index-load-failed"}
        print(json.dumps(result, ensure_ascii=True))
        return 2
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result.get("status") != "error" else 2


if __name__ == "__main__":
    sys.exit(main())
