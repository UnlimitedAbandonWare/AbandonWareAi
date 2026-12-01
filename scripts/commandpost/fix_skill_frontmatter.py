# fix_skill_frontmatter.py — cleanup-20261024 brief B.
# Repairs YAML frontmatter of .agents/skills/*/SKILL.md (grammar only; body bytes
# after the second --- are kept byte-identical and asserted via SHA256).
# Usage: python -B scripts/commandpost/fix_skill_frontmatter.py [--apply]
import argparse
import hashlib
import re
import shutil
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / ".agents" / "skills"
BAK_SUFFIX = ".bak-cleanup-20261024"
KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*\s*:")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:16]


def validate_fm(fm_text: str, folder: str):
    try:
        data = yaml.safe_load(fm_text)
    except yaml.YAMLError as e:
        return f"yaml:{str(e).splitlines()[0]}"
    if not isinstance(data, dict):
        return "yaml:not-a-mapping"
    name, desc = data.get("name"), data.get("description")
    if not isinstance(name, str) or not isinstance(desc, str):
        return "missingkey"
    if name != folder:
        return f"name-mismatch:{name!r}"
    return None


def block_scalar(key: str, value: str) -> list:
    return [f"{key}: >-\n", f"  {value}\n"]


def fix_fm_lines(lines: list, folder: str):
    """Return (new_lines, actions) or (None, reason)."""
    lines = [re.sub(r"^\t+", lambda m: "    " * len(m.group(0)), ln) for ln in lines]
    actions = []
    if validate_fm("".join(lines), folder) is None:
        return lines, ["already-ok"]

    # Pass B: comment stray continuation lines (non key:/comment/blank).
    out = []
    for ln in lines:
        s = ln.strip()
        eol = "\n" if ln.endswith("\n") else ""
        if s and not s.startswith("#") and not KEY_RE.match(ln):
            out.append(f"# {s}{eol}")
            actions.append(f"comment:{s[:40]!r}")
        else:
            out.append(ln)
    err = validate_fm("".join(out), folder)
    if err is None:
        return out, actions

    # Pass C: re-quote name/description scalars that still break parsing.
    fixed = []
    for ln in out:
        m = re.match(r"^(name|description)\s*:\s*(.*?)\s*(\r?\n)?$", ln)
        if m and not KEY_RE.match(m.group(2)):
            val = m.group(2)
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
            fixed.extend(block_scalar(m.group(1), val))
            actions.append(f"blockscalar:{m.group(1)}")
        else:
            fixed.append(ln)
    err = validate_fm("".join(fixed), folder)
    if err is None:
        return fixed, actions
    return None, f"unfixable:{err}"


ALREADY_OK = "already-ok"


def process(path: Path, apply: bool):
    folder = path.parent.name
    raw = path.read_bytes()
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    lines = text.splitlines(keepends=True)
    if not lines:
        return "unfixable:empty", []

    if lines[0].strip() != "---":
        # No fence: derive name/description from first lines, prepend fence.
        name = folder
        desc_lines = []
        for i, ln in enumerate(lines[:12]):
            s = ln.strip()
            if i == 0 and s.startswith("#"):
                cand = s.lstrip("#").strip().split()[0] if s.lstrip("#").strip() else ""
                if cand:
                    name = cand
                continue
            if not s:
                if desc_lines:
                    break
                continue
            if s.startswith("#"):
                break
            desc_lines.append(s)
        if name != folder:
            return f"unfixable:nofence-name-mismatch:{name!r}", []
        if not desc_lines:
            return "unfixable:nofence-no-description", []
        desc = " ".join(desc_lines).replace("\r", " ").replace("\n", " ")
        fence = f"---\nname: {name}\ndescription: >-\n  {desc}\n---\n"
        new_raw = fence.encode("utf-8") + raw
        body_before, body_after = raw, new_raw[len(fence.encode("utf-8")):]
        assert sha(body_before) == sha(body_after), f"body sha mismatch {folder}"
        check = new_raw.decode("utf-8-sig").replace("\r\n", "\n")
        m = re.match(r"^---\n(.*?)\n---\n", check, re.S)
        if not m or validate_fm(m.group(1), folder):
            return "unfixable:nofence-verify", []
        if apply:
            shutil.copy2(path, str(path) + BAK_SUFFIX)
            path.write_bytes(new_raw)
        return f"nofence-fix desc={desc[:50]!r}", ["add-fence"]

    # Fenced file: locate second fence line.
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return "unfixable:no-closing-fence", []
    body = "".join(lines[end + 1:]).encode("utf-8")
    fm_lines = lines[1:end]
    new_fm, actions = fix_fm_lines(fm_lines, folder)
    if new_fm is None:
        return actions if isinstance(actions, str) else "unfixable", []
    if actions == [ALREADY_OK] and not has_bom:
        return "ok-skip", []
    eol = "\r\n" if "\r\n" in text else "\n"
    fm_text = "".join(ln if ln.endswith("\n") else ln + "\n" for ln in new_fm)
    fm_text = fm_text.replace("\r\n", "\n").replace("\n", eol)
    head = ("---" + eol + fm_text + "---" + eol).encode("utf-8")
    new_raw = head + body
    if sha(body) != sha(new_raw[len(head):]):
        return "unfixable:body-sha", []
    if apply:
        shutil.copy2(path, str(path) + BAK_SUFFIX)
        path.write_bytes(new_raw)
    note = ("bom" if has_bom else "ok") + f" body={sha(body)}"
    return f"fix {note} :: " + ",".join(actions), actions


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    apply = args.apply
    fixed, skipped, bad = 0, 0, []
    for d in sorted(p for p in SKILLS.iterdir() if p.is_dir()):
        f = d / "SKILL.md"
        if not f.is_file():
            continue
        try:
            result, _ = process(f, apply)
        except Exception as e:  # noqa: BLE001
            result = f"unfixable:exc:{e}"
        tag = result.split(" ", 1)[0] if result else "?"
        if tag == "unfixable" or result.startswith("unfixable"):
            bad.append((d.name, result))
            print(f"UNFIXABLE {d.name} :: {result}")
        elif result.startswith("fix") or result.startswith("nofence"):
            fixed += 1
            print(f"{'APPLY' if apply else 'DRY '} {d.name} :: {result}")
        else:
            skipped += 1
            print(f"SKIP {d.name} :: {result}")
    print(f"summary fixed={fixed} skipped_ok={skipped} unfixable={len(bad)}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
