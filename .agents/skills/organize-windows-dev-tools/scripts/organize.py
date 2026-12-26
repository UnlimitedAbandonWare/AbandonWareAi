"""One selected folder. List is pure, archive takes only reviewed preview IDs."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import sys
import uuid

if os.name != "nt":
    raise SystemExit("Windows required")

from inventory import ARCHIVE, COPY, digest, inspect, open_script, plain, review_id
from storage import (boundary, ensure_absent, pin_subdirs, pinned_script, rename_checked,
                     safe_relative, writer)


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def reason(exc):
    if isinstance(exc, FileExistsError):
        return "collision"
    if isinstance(exc, FileNotFoundError):
        return "missing"
    if getattr(exc, "winerror", None) in (32, 33):
        return "locked"
    if isinstance(exc, PermissionError):
        return "access-denied"
    if type(exc) is ValueError and re.fullmatch("[a-z-]+", str(exc)):
        return str(exc)
    return "unverified"


def stage(path, data):
    temp = path.with_name(".organize-" + uuid.uuid4().hex + ".tmp")
    with temp.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    return temp


def write_new(path, data):
    ensure_absent(path)
    # Windows rename refuses an occupied destination. Incomplete stages are
    # never interpreted as valid events, even after an interrupted write.
    os.rename(stage(path, data), path)


def read_small(path, limit=4 * 1024 * 1024):
    if plain(path).st_size > limit:
        raise ValueError("record-too-large")
    with open_script(path) as stream:
        return stream.read(limit + 1)


def render_index(rows):
    def escape(s):
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "&#124;")

    lines = ["# 도구 목록", "", "용도 | 상대 위치 | 환경 | 연결 대상 | 처리",
             "--- | --- | --- | --- | ---"]
    for row in sorted(rows, key=lambda r: (r["category"], r["path"])):
        links = list(row["references"])
        if row.get("original"):
            links.append("원본 후보 " + row["original"])
        state = {"ok": "유지", "review-required": "사본 사용처 확인 필요", "metadata-only": "위치 유지"}.get(
            row["state"], "보류 " + row["state"])
        lines.append(" | ".join(escape(s) for s in (row["category"], row["path"], row["environment"],
                                                    ", ".join(links) or "미확인", state)))
    body = ("\n".join(lines) + "\n").encode()
    return ("<!-- organize-windows-dev-tools v1 " + digest(body) + " -->\n").encode() + body


def index_rows(root, rows):
    new = render_index(rows)
    for i in range(1000):
        path = root / ("도구목록.md" if not i else f"도구목록-{i}.md")
        try:
            write_new(path, new)
            return path.name
        except FileExistsError:
            pass
        try:
            # Only update a complete, unmodified index previously managed by this skill.
            old = read_small(path)
            head, _, body = old.partition(b"\n")
            if head != ("<!-- organize-windows-dev-tools v1 " + digest(body) + " -->").encode():
                continue
            if old != new:
                before = plain(path)
                with open_script(path) as f:
                    if not os.path.samestat(before, os.fstat(f.fileno())) or f.read(len(old) + 1) != old:
                        continue
                    temp = stage(path, new)
                # Windows denies replacing an open target. Close the guarded
                # reader, then recheck identity and contents under the root mutex.
                if not os.path.samestat(before, plain(path)) or read_small(path) != old:
                    continue
                os.replace(temp, path)
            return path.name
        except (OSError, ValueError):
            continue
    raise ValueError("index-conflict")


def reviewed(rows, verified):
    by_name = {r["path"]: r for r in rows}
    pairs = {}
    for row in rows:
        key = row.get("reviewId")
        if key and key in verified:
            pair = {k: row[k] for k in ("path", "stamp", "original", "reviewId")}
            pair["kept"] = by_name[row["original"]]["stamp"]
            pairs[key] = pair
    return pairs


def check_pair(item):
    rel, keep = safe_relative(item["path"]), safe_relative(item["original"])
    stamp, kept = item["stamp"], item["kept"]
    match = COPY.fullmatch(rel.stem)
    if (not match or rel.with_name(match[1] + rel.suffix) != keep or COPY.fullmatch(keep.stem)
            or len(stamp) != 5 or len(kept) != 5 or stamp[:2] == kept[:2]
            or not stamp[2] or stamp[2] != kept[2] or stamp[-1] != kept[-1]
            or review_id(item["path"], stamp, item["original"], kept) != item["reviewId"]):
        raise ValueError("invalid-pair")
    return rel, keep


def event(folder, item, state, create=False):
    path = folder / ("." + item["reviewId"] + "." + state)
    data = encode({"reviewId": item["reviewId"], "status": state})
    if create:
        try:
            write_new(path, data)
        except FileExistsError:
            pass
    try:
        if read_small(path, 256) != data:
            raise ValueError("invalid-record")
        return True
    except FileNotFoundError:
        return False


def exists(path):
    try:
        plain(path)
        return True
    except FileNotFoundError:
        return False


def operate(root, folder, item, current, restore):
    rel, keep = check_pair(item)
    with ExitStack() as stack:
        pin_subdirs(stack, root, rel.parts[:-1])
        pin_subdirs(stack, folder, rel.parts[:-1], create=not restore)
        live, saved, original = root / rel, folder / rel, root / keep
        moved = event(folder, item, "moved")
        restoring = event(folder, item, "restoring")
        if restoring and not restore:
            raise ValueError("restore-started")
        src, dst = (saved, live) if restore else (live, saved)
        if exists(dst):
            ensure_absent(src)
            if not event(folder, item, "restoring" if restore else "moving"):
                raise ValueError("no-move-record")
            with pinned_script(dst, item["stamp"], False):
                if not restore:
                    with pinned_script(original, item["kept"], False):
                        pass
                event(folder, item, "restored" if restore else "moved", True)
            return "already-complete"
        if restore:
            if not moved and not event(folder, item, "moving"):
                raise ValueError("no-move-record")
            if event(folder, item, "restored"):
                raise ValueError("already-restored")
            event(folder, item, "restoring", True)
        else:
            if moved or current.get(item["reviewId"]) != item:
                raise ValueError("changed-or-in-use")
            event(folder, item, "moving", True)
        rename_checked(src, dst, None if restore else original, item)
        event(folder, item, "restored" if restore else "moved", True)
        return "restored" if restore else "archived"


def new_plan(root, current, stack):
    st = plain(root, True)
    plan = {"v": 1, "nonce": uuid.uuid4().hex, "root": [st.st_dev, st.st_ino],
            "items": list(current.values())}
    payload = encode(plan)
    if len(payload) > 4 * 1024 * 1024:
        raise ValueError("plan-too-large")
    job = digest(payload)[:32]
    archive = pin_subdirs(stack, root, [ARCHIVE], create=True)
    (archive / job).mkdir()
    folder = pin_subdirs(stack, archive, [job])
    write_new(folder / ".plan.json", payload)
    return job, folder, plan


def previous_plan(root, job, stack):
    if not isinstance(job, str) or not re.fullmatch("[0-9a-f]{32}", job):
        raise ValueError("invalid-job")
    folder = pin_subdirs(stack, root, (ARCHIVE, job))
    payload = read_small(folder / ".plan.json")
    if digest(payload)[:32] != job:
        raise ValueError("record-changed")
    plan = json.loads(payload)
    st = plain(root, True)
    if (not isinstance(plan, dict) or plan.get("v") != 1 or plan.get("root") != [st.st_dev, st.st_ino]
            or not isinstance(plan.get("items"), list)):
        raise ValueError("wrong-folder")
    return folder, plan


def run(root, action, verified=(), job=None, announce=None):
    root = boundary(root)
    result = {"moved": 0, "held": [], "job": job}
    if action == "list":
        return {"rows": inspect(root)}
    if action not in ("index", "archive", "resume", "restore"):
        raise ValueError("invalid-operation")
    with writer(root), ExitStack() as stack:
        items, current = [], {}
        if action == "archive":
            ids = set(verified)
            if not ids or not all(re.fullmatch("[0-9a-f]{64}", k) for k in ids):
                raise ValueError("review-required")
            current = reviewed(inspect(root), ids)
            result["held"].extend("changed-or-in-use" for _ in ids - current.keys())
            if not current:
                return result
            job, folder, plan = new_plan(root, current, stack)
            result["job"], items = job, plan["items"]
            if announce:
                announce(job)
        elif action in ("resume", "restore"):
            folder, plan = previous_plan(root, job, stack)
            items = plan["items"]
            if action == "resume":
                current = reviewed(inspect(root), {item["reviewId"] for item in items})
            else:
                items = reversed(items)
        for item in items:
            try:
                state = operate(root, folder, item, current, action == "restore")
                result["moved"] += int(state in {"archived", "restored"})
            except (ValueError, OSError, KeyError, TypeError) as exc:
                result["held"].append(reason(exc))
        rows = inspect(root)
        result["retained"] = len(rows)
        result["issues"] = [r["state"] for r in rows if r["state"] not in {"ok", "metadata-only"}]
        try:
            result["index"] = index_rows(root, rows)
        except (OSError, ValueError) as exc:
            result["held"].append("index-" + reason(exc))
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("list", "index", "archive", "resume", "restore"):
        command = commands.add_parser(name)
        command.add_argument("root", type=Path)
        if name == "archive":
            command.add_argument("--verified-unused", dest="verified", action="append", required=True)
        if name in {"resume", "restore"}:
            command.add_argument("job")
    args = parser.parse_args()
    try:
        result = run(**vars(args), announce=lambda job: print("job=" + job, file=sys.stderr, flush=True))
        print(json.dumps(result, ensure_ascii=False))
        return 1 if result.get("held") else 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps({"error": reason(exc)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
