#!/usr/bin/env python3
"""Compare two local context reconstruction recipes against one committed SHA."""

import argparse
import ast
import json
import math
import time
from pathlib import Path

import git_shared_context as context


SOURCE = "scripts/git_shared_context.py"
SYMBOL = "remote_head"


def blob(root, sha, path):
    return context.git(root, "show", f"{sha}:{path}").decode("utf-8-sig")


def target_span(source):
    return next(node for node in ast.parse(source).body
                if isinstance(node, ast.FunctionDef) and node.name == SYMBOL)


def metric(inputs, skill, elapsed, git_calls, same_answer):
    chars = sum(len(value) for value in inputs)
    return {
        "preparedCharacters": chars,
        "preparedUtf8Bytes": sum(len(value.encode("utf-8")) for value in inputs),
        "estimatedContextTokensCharsDiv4": math.ceil(chars / 4),
        "estimatedSkillTokensCharsDiv4": math.ceil(len(skill) / 4),
        "materializedInputs": len(inputs), "sourceFilesRead": 1,
        "restoreLocalMs": round(elapsed * 1000, 2), "gitBlobCalls": git_calls,
        "sameSymbolAst": same_answer, "webActualTokens": None, "webActualCost": None,
        "webActualToolCalls": None, "modelCallsInThisRecipe": 0,
    }


def measure(root, branch, snapshot):
    started = time.monotonic()
    bundle = json.loads(snapshot.read_bytes())
    meta = context.load_checkpoint(
        *(bundle[key].encode() for key in ("CHECKPOINT.json", "SOURCE_MAP.json",
                                          "DELTA.json", "LATEST.md")),
        branch, "local", bundle.get("INDEX.md", "").encode(),
    )
    checkpoint_load = time.monotonic() - started
    sha = meta["sourceSha"]
    started = time.monotonic()
    reference = blob(root, sha, "UAW.txt")
    rules = blob(root, sha, "AGENTS.md")
    skill_catalog = blob(root, sha, ".agents/skills/INDEX.md")
    full = blob(root, sha, SOURCE)
    expected = target_span(full)
    legacy = metric((reference, rules, skill_catalog, full), skill_catalog,
                    time.monotonic() - started, 4, True)

    started = time.monotonic()
    entry = bundle.get("INDEX.md") or blob(root, sha, ".ai-context/INDEX.md")
    index = context.read_mapping("SOURCE_MAP.json", bundle["SOURCE_MAP.json"].encode(),
                                 lambda name: bundle[name].encode(), path=SOURCE)
    source = blob(root, sha, SOURCE)
    selected = target_span(source)
    start = next(line for line, name in index[SOURCE]["symbols"] if name == SYMBOL)
    excerpt = "\n".join(source.splitlines()[start - 1:selected.end_lineno])
    exact = start == expected.lineno and ast.dump(target_span(excerpt)) == ast.dump(expected)
    incremental = metric((entry, bundle["LATEST.md"], excerpt), "",
                         time.monotonic() - started + checkpoint_load,
                         1 if bundle.get("INDEX.md") else 2, exact)
    return {"sourceSha": sha, "branch": branch, "exercise": f"Locate and read {SYMBOL}",
            "legacyContextProxy": legacy, "shaScopedContextProxy": incremental,
            "localGeneration": {key: meta[key] for key in
                                ("generationMs", "sourceFilesRead", "changedPathsInScope")},
            "notes": "Local read/prepare clocks. No ChatGPT web calls or tokenizer used."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--branch", default=context.VALIDATION_BRANCH)
    args = parser.parse_args()
    result = measure(args.root, args.branch, args.snapshot)
    print(json.dumps(result, indent=2))
    return 0 if result["shaScopedContextProxy"]["sameSymbolAst"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
