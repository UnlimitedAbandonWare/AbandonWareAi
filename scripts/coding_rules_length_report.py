"""코딩 룰 길이 상한 측정 보고 (읽기 전용, 게이트 아님).

사용: python -B scripts/coding_rules_length_report.py --root . --stack all --top 20 --json
출력: 스택별 파일/메서드 길이 측정 + OVER_TARGET/OVER_HARD 분류. 상한은
docs/agents-rules/coding-rules/COMMON.md §1 표. 종료코드 0=보고 완료, 2=사용법/입력 오류.
"""
from __future__ import annotations

import argparse
import ast
import io
import json
import re
import sys
import tokenize
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = "1.0.0"
TOOL = "coding_rules_length_report"

# COMMON.md §1 표: Java/TS 와 Python 은 다른 상한을 쓴다.
LIMITS = {
    "java": {"fileTarget": 400, "fileHard": 800, "methodTarget": 40, "methodHard": 80,
             "publicTarget": 15, "publicHard": 25},
    "py": {"fileTarget": 600, "fileHard": 1200, "methodTarget": 50, "methodHard": 100},
    "js": {"fileTarget": 400, "fileHard": 800, "methodTarget": 40, "methodHard": 80},
}

# 사본·산출물 디렉터리는 측정에서 제외한다(brief §1: data/scratch/var/backups/build/.venv/node_modules).
EXCLUDE_DIRS = frozenset({
    ".git", ".gradle", ".idea", ".next", ".turbo", ".venv", "venv",
    "__pycache__", "__patch_drop__", "backup", "backups", "bin", "build",
    "coverage", "data", "dist", "node_modules", "obj", "out", "scratch",
    "target", "var",
})

# INDEX.md 경로→스택 매핑. app/, project/ 등 비활성 참조 트리는 넣지 않는다.
STACK_DIRS = {
    "java": (("main/java", (".java",)), ("src/test", (".java",))),
    "py": (("scripts", (".py",)), ("tools", (".py",))),
    "js": (("frontend", (".js", ".mjs")), ("main/resources/static", (".js",))),
}

JAVA_METHOD_RE = re.compile(
    r"^\s*(?:public|private|protected)\s+(?:[\w<>\[\],.?&@]+\s+)+(\w+)\s*"
    r"\([^;{}]*\)\s*(?:throws\s+[\w.,\s]+)?\{")
JAVA_PUBLIC_METHOD_RE = re.compile(
    r"^\s*public\s+(?!.*\b(?:class|interface|enum|record)\b)[\w<>\[\],.?&\s]+\w+\s*\(")
C_COMMENT_RE = re.compile(r"^\s*(?://+|/\*+|\*+)")


@dataclass
class FileMetrics:
    """한 소스 파일의 측정값과 상한 분류."""

    path: str
    lines: int
    commentDensity: float
    status: str = "OK"
    reasons: list = field(default_factory=list)
    publicMethods: int = 0
    maxMethodLines: int = 0
    maxMethodName: str = ""


def iter_source_files(root: Path, stack: str):
    """스택의 활성 소스 루트 아래 대상 파일을 재귀 열거한다(제외 디렉터리 스킵)."""
    for rel, exts in STACK_DIRS[stack]:
        base = root / rel
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix not in exts:
                continue
            if EXCLUDE_DIRS & set(path.relative_to(root).parts):
                continue
            yield path


def _c_comment_lines(lines: list) -> int:
    return sum(1 for line in lines if C_COMMENT_RE.match(line))


def _java_methods(lines: list):
    """중괄호 깊이 근사로 (이름, 시작행, 길이, public 여부) 목록을 뽑는다."""
    methods = []
    i = 0
    while i < len(lines):
        match = JAVA_METHOD_RE.match(lines[i])
        if not match:
            i += 1
            continue
        depth = lines[i].count("{") - lines[i].count("}")
        j = i + 1
        while j < len(lines) and depth > 0:
            depth += lines[j].count("{") - lines[j].count("}")
            j += 1
        methods.append((match.group(1), i + 1, max(j - i, 1),
                        lines[i].lstrip().startswith("public")))
        i = j
    return methods


def _py_functions(tree: ast.AST):
    """ast 로 (이름, 시작행, 길이) 목록을 뽑는다(중첩 함수·메서드 포함)."""
    funcs = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs.append((node.name, node.lineno,
                          (node.end_lineno or node.lineno) - node.lineno + 1))
    return funcs


def _py_docstring_lines(tree: ast.AST) -> int:
    total = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc:
                total += doc.count("\n") + 1
    return total


def _py_comment_lines(source: str) -> int:
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        return sum(1 for tok in tokens if tok.type == tokenize.COMMENT)
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return 0


def _classify(metrics: FileMetrics, limits: dict):
    """측정값을 limits 와 비교해 status/reasons 를 채운다."""
    if metrics.lines > limits["fileHard"]:
        metrics.status = "OVER_HARD"
        metrics.reasons.append(f"file_lines {metrics.lines}>{limits['fileHard']}")
    elif metrics.lines > limits["fileTarget"]:
        metrics.status = "OVER_TARGET"
        metrics.reasons.append(f"file_lines {metrics.lines}>{limits['fileTarget']}")
    if metrics.maxMethodLines > limits["methodHard"]:
        metrics.status = "OVER_HARD"
        metrics.reasons.append(
            f"method {metrics.maxMethodName} {metrics.maxMethodLines}>{limits['methodHard']}")
    elif metrics.maxMethodLines > limits["methodTarget"]:
        if metrics.status != "OVER_HARD":
            metrics.status = "OVER_TARGET"
        metrics.reasons.append(
            f"method {metrics.maxMethodName} {metrics.maxMethodLines}>{limits['methodTarget']}")
    public_hard = limits.get("publicHard")
    public_target = limits.get("publicTarget")
    if public_hard and metrics.publicMethods > public_hard:
        metrics.status = "OVER_HARD"
        metrics.reasons.append(f"public_methods {metrics.publicMethods}>{public_hard}")
    elif public_target and metrics.publicMethods > public_target:
        if metrics.status != "OVER_HARD":
            metrics.status = "OVER_TARGET"
        metrics.reasons.append(f"public_methods {metrics.publicMethods}>{public_target}")


def measure_file(root: Path, path: Path, stack: str) -> FileMetrics:
    """파일 하나를 읽어 스택별 지표를 측정한다(읽기 전용)."""
    source = path.read_text(encoding="utf-8", errors="replace")
    lines = source.splitlines()
    metrics = FileMetrics(path=str(path.relative_to(root)).replace("\\", "/"),
                          lines=len(lines), commentDensity=0.0)
    if stack == "java":
        methods = _java_methods(lines)
        metrics.publicMethods = sum(1 for _n, _s, _l, pub in methods if pub)
        if methods:
            name, _start, length, _pub = max(methods, key=lambda m: m[2])
            metrics.maxMethodLines = length
            metrics.maxMethodName = name
        metrics.commentDensity = _c_comment_lines(lines) / metrics.lines if metrics.lines else 0.0
    elif stack == "py":
        try:
            tree = ast.parse(source)
            funcs = _py_functions(tree)
            if funcs:
                name, _start, length = max(funcs, key=lambda f: f[2])
                metrics.maxMethodLines = length
                metrics.maxMethodName = name
            doc_lines = _py_docstring_lines(tree)
        except SyntaxError:
            doc_lines = 0
        comment_lines = _py_comment_lines(source)
        metrics.commentDensity = ((comment_lines + doc_lines) / metrics.lines
                                  if metrics.lines else 0.0)
    else:  # js
        metrics.commentDensity = _c_comment_lines(lines) / metrics.lines if metrics.lines else 0.0
    _classify(metrics, LIMITS[stack])
    return metrics


def build_report(root: Path, stacks: list, top: int) -> dict:
    """스택들을 측정해 보고 dict 를 만든다. top N 은 파일 줄수 내림차순."""
    report = {
        "schemaVersion": SCHEMA_VERSION,
        "tool": TOOL,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "root": str(root),
        "limits": LIMITS,
        "excludeDirs": sorted(EXCLUDE_DIRS),
        "stacks": {},
    }
    for stack in stacks:
        measured = [measure_file(root, path, stack) for path in iter_source_files(root, stack)]
        measured.sort(key=lambda m: m.lines, reverse=True)
        report["stacks"][stack] = {
            "files": len(measured),
            "totalLines": sum(m.lines for m in measured),
            "overHard": sum(1 for m in measured if m.status == "OVER_HARD"),
            "overTarget": sum(1 for m in measured if m.status == "OVER_TARGET"),
            "top": [{k: v for k, v in vars(m).items() if v not in (None, "", [], 0)}
                    for m in measured[:top]],
        }
    return report


def emit_text(report: dict, out) -> None:
    """사람용 짧은 텍스트 요약을 출력한다."""
    for stack, summary in report["stacks"].items():
        out.write(f"[{stack}] files={summary['files']} totalLines={summary['totalLines']} "
                  f"OVER_HARD={summary['overHard']} OVER_TARGET={summary['overTarget']}\n")
        for entry in summary["top"]:
            reasons = "; ".join(entry.get("reasons", [])) or "-"
            out.write(f"  {entry['lines']:>6} {entry['status']:<11} {entry['path']}  {reasons}\n")


def emit_json(report: dict, out_path: Path | None, out) -> None:
    """기계용 JSON(stdout 또는 --out 파일, UTF-8)을 출력한다."""
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
    else:
        out.write(text + "\n")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=".", help="측정 루트 (기본: 현재 디렉터리)")
    parser.add_argument("--stack", choices=["java", "py", "js", "all"], default="all")
    parser.add_argument("--top", type=int, default=10, help="스택별 상위 N개 (기본 10)")
    parser.add_argument("--json", action="store_true", help="JSON 을 stdout 으로 출력")
    parser.add_argument("--out", default=None, help="JSON 을 이 경로에 기록(--json 과 병용 가능)")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"root not found: {root}", file=sys.stderr)
        return 2
    stacks = ["java", "py", "js"] if args.stack == "all" else [args.stack]
    report = build_report(root, stacks, max(args.top, 0))
    if args.json or args.out:
        emit_json(report, Path(args.out) if args.out else None, sys.stdout)
    if not args.json:
        emit_text(report, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
