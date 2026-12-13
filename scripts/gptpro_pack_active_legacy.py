"""Read-only static evidence for the GPT Pro pack. Java references are lexical."""

import hashlib
import re
import subprocess
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath


_JAVA = "main/java/"
_RESOURCE = "main/resources/"
_PRODUCT = (_JAVA, _RESOURCE, "src/test/", "configs/", "scripts/", "docs/")
_ENTRY = r"@(?:[\w.]+\.)?(?:Controller|RestController|Configuration|Scheduled|EventListener|Aspect|Bean)\b"
_LITERAL = r'"""[\s\S]*?"""|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\''
_LEX = re.compile(r"//[^\r\n]*|/\*[\s\S]*?\*/|" + _LITERAL)
_START = r"(?:^|(?<=[;{}]))\s*(?P<decor>(?:@[\w.]+(?:\s*\((?:[^()]|\([^()]*\))*\))?\s*)*)"
_TYPE = re.compile(_START + r"(?:[\w-]+\s+)*(?:class|interface|enum|record)\s+(\w+)\b([^{};]*)\{")
_METHOD = re.compile(
    _START + r"(?:(?:public|protected|private|static|final|abstract|native|synchronized|default|strictfp)\s+)*"
    r"(?:<[^;{}()]+?>\s+)?(?!(?:return|throw|new|case|yield)\b)"
    r"[\w.]+(?:\s*<[^;{}()]+?>)?(?:\s*\[\s*\])*\s+(\w+)\s*"
    r"\((?:[^();{}]|\([^()]*\))*\)\s*(?:throws\s+[\w.,\s]+)?(?=[{;])"
)
_FEATURE = re.compile(r"@(?:[\w.]+\.)?(ConditionalOnProperty|Profile|Value)\s*\(((?:" + _LITERAL + r"|[^()\"']|\([^()]*\))*)\)")
_STRING = re.compile(r'"((?:\\.|[^"\\])*)"')


def _rel(value):
    path = PurePosixPath(value.replace("\\", "/"))
    if not path.parts or path.is_absolute() or ".." in path.parts or ":" in path.parts[0]:
        return ""
    if any(part.lower() in {".git", ".codex", ".aws", "auth.json"} or
           part.lower().startswith(".env") or "secret" in part.lower() for part in path.parts):
        return ""
    return path.as_posix()


def _read(root, rel):
    if not _rel(rel):
        return None
    try:
        path = (root / rel).resolve()
        if _rel(path.relative_to(root).as_posix()) and path.is_file():
            return path.read_bytes()
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _text(raw):
    return raw.decode("utf-8", errors="replace").removeprefix("\ufeff") if raw is not None else ""


def _line(text, offset):
    return text.count("\n", 0, offset) + 1


def _mask(text, pattern, comments_only=False):
    return pattern.sub(lambda m: m[0] if comments_only and not m[0].startswith("/")
                       else re.sub(r"[^\r\n]", " ", m[0]), text)


def _documents(path, text):
    levels, values = [], {}
    for line, raw in enumerate(text.splitlines(), 1):
        if raw.strip() == "---" or raw.strip() == "#---":
            yield values
            levels, values = [], {}
        elif path.endswith(".properties"):
            match = re.match(r"\s*([^\s=:#\!]+)\s*(?:[=:]\s*|\s+)(.*)", raw)
            if match:
                values[match[1]] = (match[2].strip(), f"{path}:{line}")
        else:
            match = re.match(r"( *)([\w.-]+)\s*:\s*(.*)", raw)
            if not match:
                continue
            indent, key, value = len(match[1]), match[2], match[3]
            while levels and levels[-1][0] >= indent:
                levels.pop()
            full = ".".join([part for _, part in levels] + [key])
            if not value or value.startswith("#"):
                levels.append((indent, key))
            else:
                scalar = re.sub(r'''("[^"]*"|'[^']*')|\s+#.*$''', r"\1", value)
                values[full] = (scalar.strip().strip("\"'"), f"{path}:{line}")
    yield values


def _profile(expression, profiles):
    def evaluate(term):
        return any(all((part.lstrip("!") in [*profiles, "1"]) != part.startswith("!")
                       for part in branch.split("&")) for branch in term.split("|"))

    expression = re.sub(r"\s+", "", expression)
    while (inner := re.search(r"\(([^()]*)\)", expression)) is not None:
        expression = expression[:inner.start()] + str(int(evaluate(inner[1]))) + expression[inner.end():]
    return bool(expression) and evaluate(expression)


def _defaults(root, snapshots):
    paths = {p.relative_to(root).as_posix() for p in (root / _RESOURCE).glob("application*")}
    paths.update(p for p in snapshots if p.startswith(_RESOURCE))
    files = defaultdict(list)
    for path in sorted(paths, key=lambda p: (Path(p).suffix == ".properties", p)):
        match = re.fullmatch(r"main/resources/application(?:-([\w-]+))?\.(?:yaml|yml|properties)", path)
        if match and _rel(path):
            text = snapshots[path] if path in snapshots else _text(_read(root, path))
            files[match[1]].extend(_documents(path, text))
    gate = "spring.config.activate.on-profile"
    values = {key: entry for doc in files[None] if gate not in doc and "spring.profiles" not in doc
              for key, entry in doc.items()}
    active = _resolve("spring.profiles.active", "", values)[0]
    baseline = active or _resolve("spring.profiles.default", "default", values)[0] or "default"
    profiles = [p.strip(" \"'[]") for p in baseline.split(",") if p.strip()]
    for name in [None, *profiles]:
        for doc in files[name]:
            condition = doc.get(gate, doc.get("spring.profiles"))
            if not condition or any(_profile(p, profiles) for p in condition[0].split(",")):
                values.update(doc)
    return values, profiles


def _resolve(key, fallback, values, seen=()):
    if key in seen:
        return None, []
    value, source = values.get(key, (fallback, None))
    sources = [source] if source else []
    match = re.fullmatch(r"\$\{([^}:]+)(?::(.*))?\}", value or "")
    if match:
        value, nested = _resolve(match[1], match[2], values, (*seen, key))
        sources.extend(nested)
    elif value is not None and ("${" in value or value.startswith("#{")):
        value = None
    return value, sources


def _feature(kind, args, values, profiles):
    quoted = _STRING.findall(args)
    if kind == "Profile":
        profile_keys = ("spring.profiles.active", "spring.profiles.default")
        sources = [values[key][1] for key in profile_keys if key in values]
        return quoted, sources, "ACTIVE_BY_DEFAULT" if any(_profile(p, profiles) for p in quoted) else "CONDITIONAL_GATED"
    if kind == "Value":
        match = re.fullmatch(r"\$\{([^}:]+)(?::(.*))?\}", quoted[0]) if quoted else None
        if not match:
            literal = quoted and "${" not in quoted[0] and "#{" not in quoted[0]
            return [], [], _status(quoted[0].lower() != "false") if literal else "CONDITIONAL_GATED"
        value, sources = _resolve(match[1], match[2], values)
        status = "CONDITIONAL_GATED" if value is None else _status(value.lower() != "false")
        return [match[1]], sources, status
    options = dict(re.findall(r'(\w+)\s*=\s*(\{[^}]*\}|"(?:\\.|[^"\\])*"|\w+)', args))
    prefix = options.get("prefix", "").strip('"').rstrip(".")
    names = _STRING.findall(options.get("name", options.get("value", args if not options else "")))
    keys = [f"{prefix}.{name}" if prefix else name for name in names]
    expected = options.get("havingValue", '""').strip('"').lower()
    missing = options.get("matchIfMissing") == "true"
    results, sources = [], []
    for key in keys:
        value, locations = _resolve(key, None, values)
        sources.extend(locations)
        if value is None:
            results.append(None if key in values else missing)
        else:
            results.append(value.lower() == expected if expected else value.lower() != "false")
    status = _status(False) if False in results else _status(True) if results and all(results) else "CONDITIONAL_GATED"
    return keys, sorted(set(sources)), status


def _status(enabled):
    return "ACTIVE_BY_DEFAULT" if enabled else "DISABLED_BY_DEFAULT"


def _features(texts, values, profiles):
    for path, text in texts.items():
        code = _mask(text, _LEX)
        for match in _FEATURE.finditer(_mask(text, _LEX, comments_only=True)):
            if code[match.start()] == "@":
                keys, sources, status = _feature(match[1], match[2], values, profiles)
                yield dict(path=path, line=_line(text, match.start()), annotation=match[1],
                           keys=keys, defaults=sources, status=status)


def _java(text):
    code = _mask(_mask(text, _LEX), re.compile(r"(?m)\b(?:import|package)\s+[^;]+;"))
    braces, stack = {}, []
    for match in re.finditer(r"[{}]", code):
        if match[0] == "{":
            stack.append(match.start())
        elif stack:
            braces[stack.pop()] = match.start()
    types = list(_TYPE.finditer(code))
    starts = [match.start(2) for match in types]

    def owner(offset):
        for index in range(bisect_right(starts, offset) - 1, -1, -1):
            match = types[index]
            if offset <= braces.get(match.end() - 1, len(code)):
                return match
        return None

    methods = list(_METHOD.finditer(code))
    declarations = {match.start(2) for match in types + methods}
    entries = {owner(m.start(2)) for m in methods if re.search(_ENTRY, m["decor"])}
    for match in types:
        if match not in entries and not (re.search(_ENTRY, match["decor"]) or re.search(r"\bDeviceSurfaceAdapter\b", match[3])):
            yield (match[2], match[2], match.start(2), match.start(2), ""), None
    for match in methods:
        parent = owner(match.start(2))
        if not parent or match[2] == parent[2] or code[match.end()] != "{":
            continue
        symbol = f"{parent[2]}#{match[2]}"
        body = code[match.end() + 1:braces.get(match.end(), match.end() + 1)]
        stub = ("LITERAL_FALSE_STUB" if re.fullmatch(r"\s*return\s+false\s*;\s*", body) else
                "STUB_BODY" if re.fullmatch(r"\s*(?:return\s+null|throw\s+new\s+UnsupportedOperationException\s*\([^)]*\))\s*;\s*", body) else "")
        entry = (re.search(_ENTRY, parent["decor"] + " " + match["decor"]) or
                 re.search(r"@Override\b", match["decor"]) or re.search(r"\bDeviceSurfaceAdapter\b", parent[3]))
        yield (match[2], symbol, match.start(2), parent.start(2), stub, bool(entry)), None
    for match in re.finditer(r"(?P<ref>::\s*)?\b(?P<name>[A-Za-z_$][\w$]*)(?P<call>\s*\()?", code):
        if match.start("name") not in declarations:
            parent = owner(match.start("name"))
            yield None, (match["name"], parent.start(2) if parent else -1, bool(match["ref"] or match["call"]))


def _legacy(texts):
    declarations, refs, calls = [], defaultdict(set), defaultdict(set)
    for path, text in texts.items():
        for declaration, reference in _java(text):
            if declaration:
                declarations.append((path, declaration))
            else:
                name, owner, call = reference
                refs[name].add((path, owner))
                if call:
                    calls[name].add((path, owner))
    for path, (name, symbol, offset, owner, stub, *entry) in declarations:
        line = _line(texts[path], offset)
        row = dict(path=path, line=line, symbol=symbol, status=stub or "ZERO_INBOUND_OBSERVED")
        external = (calls if entry else refs)[name] - {(path, owner)}
        if not any(entry) and (stub or not external):
            yield row, None
        if entry:
            yield None, row


def _locations(path, text, pattern):
    return [f"{path}:{_line(text, match.start())}" for match in re.finditer(pattern, text, re.M)]


def _known(root, texts, methods):
    for row in methods:
        if row["symbol"] in {"OnnxRuntimeService#available", "OnnxRuntimeService#active"}:
            status = row["status"] if row["status"] == "LITERAL_FALSE_STUB" else "OTHER_IMPLEMENTATION"
            yield dict(symbol=row["symbol"], status=status, evidence=[f"{row['path']}:{row['line']}"])
    boot = "scripts/uaw_autolearn_boot.py"
    boot_text = _text(_read(root, boot))
    staged = _locations(boot, boot_text, r"\brequiresProductValidation\b")
    for path, text in texts.items():
        code = _mask(text, _LEX)
        if Path(path).stem == "ContextOrchestrator" and re.search(r"\boverdriveAnchorNarrower\b", code):
            evidence = _locations(path, code, r"\b(?:overdriveAnchorNarrower|maybeApplyOverdriveAnchorNarrowing)\b")
            evidence += [hit for other, source in texts.items() if other.endswith("NovaOrchestrationAutoConfiguration.java")
                         for hit in _locations(other, source, r'@ConditionalOnProperty\(name\s*=\s*"nova\.orch\.enabled"|\bAnchorNarrower\s+anchorNarrower\s*\(')]
            gated = bool(re.search(r"overdriveAnchorNarrower\s*==\s*null|shouldActivatePromptCompression\s*\(", code))
            yield dict(symbol="ContextOrchestrator#overdriveAnchorNarrower", status="CONDITIONAL_GATED" if gated else "FIELD_PRESENT", evidence=evidence)
        if Path(path).stem == "UawAutolearnOrchestrator":
            scheduled = _locations(path, code, r"@(?:[\w.]+\.)?Scheduled\b")
            evidence = scheduled + (staged or _locations(boot, boot_text, r"^def main\("))
            yield dict(symbol="UawAutolearnOrchestrator", status="SCHEDULED_JAVA_AND_BOOT_SCRIPT" if scheduled and boot_text else "PARTIAL_EVIDENCE", evidence=evidence)
    for provider, token in (("Groq", "groq"), ("DuckDuckGo", "duckduckgo|ddg")):
        refs, guards = [], []
        for path, text in texts.items():
            if not re.search(token, text, re.I):
                continue
            source = _mask(text, _LEX, comments_only=True)
            refs.extend(_locations(path, source, rf"(?i)\b(?:{token})\b"))
            guards.extend(_locations(path, source, rf"(?i)\b\w*retired(?:{token})\b|\b(?:{token})\b[^\n]*\b(?:provider_retired|isRetired|blocked)\b"))
        status = "RETIREMENT_GUARD_OBSERVED" if guards else "REFERENCE_ONLY" if refs else "NO_JAVA_REFERENCE"
        yield dict(symbol=provider, status=status, evidence=guards or refs)
    gradle = "build.gradle.kts"
    source = _mask(_text(_read(root, gradle)), _LEX, comments_only=True)
    roots = defaultdict(list)
    for call in re.finditer(r"\b(?:setSrcDirs|srcDirs?)\s*\(((?:[^(){};]|\([^(){};]*\))*)\)", source):
        for argument in _STRING.finditer(call[1]):
            roots[argument[1]].append(f"{gradle}:{_line(source, call.start(1) + argument.start())}")
    for tree in ("app/src/main/java_clean", "project/src/main/java"):
        declared = roots[tree]
        status = "DECLARED_SOURCE" if declared else "INACTIVE_SOURCE_TREE" if (root / tree).is_dir() else "TREE_ABSENT"
        yield dict(symbol=tree, status=status, evidence=declared or roots["main/java"])


def _symbol_line(text, symbol, java):
    code = _mask(text, _LEX, comments_only=True) if java else text
    if java and "#" in symbol:
        owner, member = symbol.split("#", 1)
        member = member.split("(", 1)[0]
        for declaration, _ in _java(code):
            if declaration and declaration[1] == f"{owner}#{member}":
                return _line(text, declaration[2])
        return None
    match = re.search(r"(?<![\w$])" + re.escape(symbol) + r"(?![\w$])" if symbol.isidentifier()
                      else re.escape(symbol), code)
    return _line(text, match.start()) if match else None


def _drift(root, *, read=None):
    """Allow a reviewer to supply a validated document snapshot and guarded source reads."""
    read = read or _read
    section = False
    for line, raw in enumerate(_text(read(root, "UAW.txt")).splitlines(), 1):
        if raw.startswith("[uaw:"):
            section = raw.startswith("[uaw:drift-review]")
        if not section or not raw.startswith("UAW_DRIFT|"):
            continue
        fields = raw.split("|", 5)
        if len(fields) != 6:
            continue
        _, category, path, symbol, expected, focus = fields
        rel = _rel(path)
        live = read(root, rel) if rel else None
        digest = hashlib.sha256(live).hexdigest() if live is not None else None
        location = _symbol_line(_text(live), symbol, rel.endswith(".java")) if live is not None and symbol else None
        status = "MISSING" if location is None else "MATCH" if digest == expected.lower() else "MODIFIED_SINCE_UAW"
        yield dict(line=line, category=category, path=rel or path, symbol=symbol, focus=focus, expectedSha256=expected,
                   liveSha256=digest, symbolLine=location, status=status)


def _dirty(root, supplied):
    paths = set(supplied)
    observed = []
    if (root / ".git").exists():
        commands = (["diff", "--name-only", "--no-renames", "-z", "HEAD", "--"],
                    ["ls-files", "-z", "--others", "--exclude-standard", "--"])
        for command in commands:
            try:
                result = subprocess.run(["git", "--no-optional-locks", *command, *_PRODUCT], cwd=root,
                                        capture_output=True, encoding="utf-8", errors="replace", timeout=15, check=False)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if result.returncode == 0:
                paths.update(result.stdout.split("\0"))
                observed.append(command[0])
    groups = {prefix.rstrip("/"): [p for p in sorted({_rel(x) for x in paths}) if p.startswith(prefix)]
              for prefix in _PRODUCT}
    source = "HEAD_AND_SUPPLIED" if len(observed) == 2 else "SUPPLIED_WITH_PARTIAL_GIT" if observed else "SUPPLIED_ONLY"
    return dict(source=source, count=sum(map(len, groups.values())), groups=groups)


def _report(data):
    lines = ["# Active vs legacy", "", f"- createdKst: {data['createdKst']}",
             "- Configuration reflects checked-in defaults. Java reachability is lexical; reflection and overload resolution are outside the scan."]
    for title, key in (("Feature defaults", "features"), ("Legacy and stub candidates", "legacy"),
                       ("Known traps", "knownTraps"), ("UAW drift", "uawDrift")):
        lines.extend(("", f"## {title}"))
        for row in data[key]:
            location = f"{row['path']}:{row['line']}" if "path" in row else ""
            label = row.get("symbol") or f"@{row['annotation']} {' / '.join(row['keys'])}"
            detail = row.get("evidence", row.get("defaults", []))
            if key == "uawDrift":
                target = f"{row['path']}:{row['symbolLine']}" if row["symbolLine"] else row["path"]
                location, detail = f"UAW.txt:{row['line']}", [target]
            lines.append(f"- **{row['status']}** `{label.strip()}` {location} {' '.join(detail)}".rstrip())
        if not data[key]:
            lines.append("- None observed.")
    dirty = data["dirty"]
    lines.extend(("", "## Dirty product files", f"- {dirty['count']} paths ({dirty['source']})"))
    for paths in dirty["groups"].values():
        lines.extend(f"- `{path}`" for path in paths)
    return "\n".join(lines) + "\n"


def build_active_vs_legacy(root: Path, included: list[str], changed: list[str], *,
                           kst_now: str = "", source_texts: dict[str, str] | None = None) -> tuple[str, dict]:
    """Build Markdown and matching structured rows; UAW drift always hashes disk bytes."""
    root = root.resolve()
    snapshots = {_rel(p): t for p, t in sorted((source_texts or {}).items()) if _rel(p)}
    selected = {p for p in map(_rel, included) if p.endswith(".java")}
    product = {p.relative_to(root).as_posix() for p in (root / _JAVA).rglob("*.java")}
    product.update(p for p in snapshots if p.startswith(_JAVA) and p.endswith(".java"))
    texts = {p: snapshots[p] if p in snapshots else _text(_read(root, p)) for p in sorted(selected | product)}
    runtime = {p: texts[p] for p in sorted(product) if not Path(p).stem.endswith(("Test", "Tests"))}
    values, profiles = _defaults(root, snapshots)
    features = list(_features({p: texts[p] for p in sorted(selected)}, values, profiles))
    legacy, methods = [], []
    for row, method in _legacy(runtime):
        if row:
            legacy.append(row)
        if method:
            methods.append(method)
    timestamp = kst_now or datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d %H:%M KST")
    data = dict(createdKst=timestamp, features=features, legacy=legacy, knownTraps=list(_known(root, runtime, methods)),
                uawDrift=list(_drift(root)), dirty=_dirty(root, changed))
    return _report(data), data
