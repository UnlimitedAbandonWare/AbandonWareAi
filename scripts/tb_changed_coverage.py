"""Measure executable added/changed lines against a fresh JaCoCo XML report."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET


def changed_lines(diff):
    files, path, line = {}, None, 0
    for text in diff.splitlines():
        if text.startswith("+++ b/"):
            path = text[6:]
            files.setdefault(path, set())
        elif text.startswith("@@"):
            match = re.search(r"\+(\d+)(?:,\d+)? @@", text)
            line = int(match[1]) if match else 0
        elif path and text.startswith("+"):
            files[path].add(line)
            line += 1
        elif path and text.startswith(" "):
            line += 1
    return {p: lines for p, lines in files.items() if lines}


def summarize(lines, coverage):
    if coverage is None:
        return {"status": "NOT_OBSERVED", "changed": len(lines), "percent": None}
    executable = lines & coverage.keys()
    covered = sum(coverage[n] > 0 for n in executable)
    return {"status": "OBSERVED" if executable else "NO_EXECUTABLE_CHANGED_LINES",
            "changed": len(lines), "executableChanged": len(executable), "coveredChanged": covered,
            "uninstrumentedChanged": len(lines - coverage.keys()),
            "percent": round(100 * covered / len(executable), 2) if executable else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--xml", type=Path, required=True)
    ap.add_argument("--paths", nargs="*")
    args = ap.parse_args()
    coverage = {}
    if args.xml.is_file():
        for package in ET.parse(args.xml).getroot().findall("package"):
            for source in package.findall("sourcefile"):
                key = "main/java/" + package.attrib["name"] + "/" + source.attrib["name"]
                coverage[key] = {int(n.attrib["nr"]): int(n.attrib["ci"]) for n in source.findall("line")}
    diff = subprocess.run(["git", "diff", "--no-ext-diff", "--unified=0", "--", *(args.paths or ["main/java"])],
                          capture_output=True, text=True, encoding="utf-8", check=True).stdout
    rows = [{"path": p, **summarize(lines, coverage.get(p))} for p, lines in changed_lines(diff).items()]
    print(json.dumps({"xmlObserved": args.xml.is_file(), "basis": "unstaged working tree versus index",
                      "rows": rows}, ensure_ascii=False))


if __name__ == "__main__":
    main()
