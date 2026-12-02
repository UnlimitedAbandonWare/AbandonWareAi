"""Identify nonliteral Python credential labels for the checkpoint scanner.

Used by codex_work_checkpoint.py; no CLI, I/O, or credential-value exemption.
Only label byte offsets are returned, so neighbouring values remain scanned.
"""
import ast
import io
import re
import tokenize


def _quota_record_shape(tree: ast.Module, source_path: str) -> str | None:
    if source_path != "scripts/codex_lane_quota.py":
        return None
    shape = ast.dump(ast.parse("""{"tokenId": "lq-" + uuid.uuid4().hex[:12],
             "resource": args.resource, "lane": args.lane,
             "owner": args.owner or "", "taskId": args.task or "",
             "buildHostId": args.build_host_id or "",
             "pid": args.pid if isinstance(args.pid, int) else 0,
             "state": "live", "acquiredAtUtc": now.isoformat(),
             "heartbeatAtUtc": now.isoformat(),
             "expiresAtUtc": (now + timedelta(minutes=ttl)).isoformat()}""", mode="eval").body)
    imports = [alias for statement in tree.body if isinstance(statement, ast.Import)
               for alias in statement.names if alias.name == "uuid" and alias.asname is None]
    parents = {child: item for item in ast.walk(tree) for child in ast.iter_child_nodes(item)}
    references = [item for item in ast.walk(tree) if isinstance(item, ast.Name) and item.id == "uuid"]
    calls = [(parents.get(item), parents.get(parents.get(item))) for item in references]
    bindings = [item for item in ast.walk(tree)
                if any(getattr(item, field, None) == "uuid" for field in ("id", "arg", "name", "asname"))]
    # Indirect imports and reflective aliases cannot establish UUID provenance.
    reflective_names = {
        "globals", "locals", "vars", "exec", "eval", "__import__", "__builtins__",
        "getattr", "setattr", "delattr", "__setattr__", "__delattr__", "import_module", "reload"}
    dynamic_bindings = any(
        isinstance(item, ast.Name) and item.id in reflective_names
        or isinstance(item, ast.Attribute) and item.attr in reflective_names | {"modules", "__dict__"}
        or isinstance(item, ast.ImportFrom)
        and any(alias.name in reflective_names | {"modules", "uuid4", "*"} for alias in item.names)
        or isinstance(item, ast.Attribute) and item.attr == "uuid4"
        and (not isinstance(item.value, ast.Name) or item.value.id != "uuid")
        for item in ast.walk(tree))
    if (len(imports) != 1 or not references or dynamic_bindings
            or any(not isinstance(item.ctx, ast.Load) for item in references)
            or any(not isinstance(attr, ast.Attribute) or attr.attr != "uuid4"
                   or not isinstance(call, ast.Call) or call.func is not attr
                   or call.args or call.keywords for attr, call in calls)
            or any(item is not imports[0] and item not in references for item in bindings)
            or any(isinstance(item, (ast.Global, ast.Nonlocal)) and "uuid" in item.names
                   for item in ast.walk(tree))):
        return None
    return shape


def _comment_labels(text: str, source_path: str) -> list[tuple[int, int, str]]:
    empty_comparison = re.compile(
        r"\b(password|passwd|pwd|clientSecret|apiKey|token)\s*==\s*(?:\"\"|'')(?=$|[\s),;])",
        re.I)
    source_lines = text.splitlines()
    try:
        comments = [item for item in tokenize.generate_tokens(io.StringIO(text).readline)
                    if item.type == tokenize.COMMENT]
    except (tokenize.TokenError, IndentationError):
        return []
    expressions = [empty_comparison]
    if source_path == "scripts/codex_work_checkpoint.py":
        # Exact public deny-pattern example, restricted to a real comment token.
        expressions.append(re.compile(r"/Bearer \|sk-\|(token)=/i\.test\(x\)(?=\)|\s|$)"))
    labels = []
    for item in comments:
        for expression in expressions:
            for match in expression.finditer(item.string):
                column = item.start[1] + match.start(1)
                byte_column = len(source_lines[item.start[0] - 1][:column].encode("utf-8"))
                labels.append((item.start[0], byte_column, match.group(1)))
    return labels


def declaration_labels(tree: ast.Module, text: str, source_path: str) -> list[tuple[int, int, str]]:
    """Return label-only spans for validated Python expressions and comments."""
    quota_shape = _quota_record_shape(tree, source_path)
    quota_lookup = ast.dump(ast.parse(
        '(state.get("tokens") or {}).get(args.token)', mode="eval").body)
    result_lookup = ast.dump(ast.parse('res["token"]["tokenId"]', mode="eval").body)
    labels = _comment_labels(text, source_path)
    for node in ast.walk(tree):
        if (isinstance(node, ast.Compare) and len(node.ops) == 1
                and isinstance(node.ops[0], ast.Eq)
                and isinstance(node.comparators[0], ast.Constant)
                and node.comparators[0].value == ""
                and isinstance(node.left, (ast.Name, ast.Attribute))):
            name = node.left.id if isinstance(node.left, ast.Name) else node.left.attr
            if name.casefold() in {"password", "passwd", "pwd", "clientsecret", "apikey", "token"}:
                labels.append((node.left.end_lineno,
                               node.left.end_col_offset - len(name.encode("utf-8")), name))
        elif (source_path == "scripts/codex_lane_quota.py" and isinstance(node, ast.Assign)
              and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
              and node.targets[0].id == "token"
              and (ast.dump(node.value) == quota_lookup
                   or quota_shape is not None and ast.dump(node.value) == quota_shape)):
            target = node.targets[0]
            labels.append((target.lineno, target.col_offset, target.id))
        elif (source_path == "scripts/test_codex_lane_quota.py" and isinstance(node, ast.Assign)
              and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
              and node.targets[0].id == "token" and ast.dump(node.value) == result_lookup):
            target = node.targets[0]
            labels.append((target.lineno, target.col_offset, target.id))
    return labels
