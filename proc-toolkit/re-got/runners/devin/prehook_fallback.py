"""Local contracted prehook used only while the sibling lane is absent."""

import argparse
from pathlib import Path


MARKER = "## re-got prehook"
PREAMBLE = Path(__file__).resolve().parents[4] / "var/codex-opt-20261024/dispatch-preamble/PREAMBLE.txt"
GUARDS = """Stateless execution: one spec in, result.json/result.md and an exit code out; no chat.
Never read .env/.env.shared/.secrets/auth.json; never print secrets.
Never kill, suspend, or re-prioritize any process.
Do not retry 401/403/429; classify them as permission failures.
Exit/result contract: 0 ok/dry_run; 2 child failed/blocked/cap_full; 3 timeout; 1 internal.
[AWX][api-spend] Use the authorized subscription lane; no paid API calls or credential disclosure.
Runner: devin; model swe-2-max; permission-mode accept-edits.
"""


def apply_prehook(brief, runner, preamble_path=PREAMBLE):
    if runner != "devin":
        raise ValueError("local fallback supports runner devin only")
    if brief.startswith(MARKER):
        return brief
    preamble = preamble_path.read_text(encoding="utf-8-sig") if preamble_path.is_file() else ""
    return MARKER + "\n" + GUARDS + "\n" + preamble.rstrip() + "\n\n" + brief


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--in", dest="source", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--runner", choices=["devin"], required=True)
    args = parser.parse_args(argv)
    resolved = args.source.resolve()
    if any(part.lower().startswith(".env") or part.lower() in {".secrets", "auth.json"} for part in resolved.parts):
        parser.error("protected input")
    text = apply_prehook(resolved.read_text(encoding="utf-8-sig"), args.runner)
    args.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
