#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rat_cli - command line of the rationale hub.

  record      --kind K --why TEXT [--files a b] [--backup P] [--brief B]      write a WHY record
  backup      --file F --why TEXT [--tag T]                                   copy F -> F.bak-<tag>-<ts> + WHY record
  compose     --subject S --why W [--out F]                                   commit message with trailers (feed to agent_git_vibe_commit.py --message-file)
  post-commit                                                                 hook entry: record + git note for HEAD (never fails)
  backfill-notes [--limit N]                                                  inferred notes for commits without one (flagged inferred)
  index-backups                                                               index every existing backup with an inferred/explicit WHY
  issue       --title T --body B [--labels a,b]                               queue an issue payload (sent by `flush`)
  flush                                                                       send queued issues if `gh auth status` is OK
  sync-ledger                                                                 commit unsynced records to local branch rationale/ledger
  collect                                                                     write the hourly snapshot now
  hourly                                                                      index-backups + collect + sync-ledger + daily issue comment + flush
  sample-tasks                                                                one scheduled-task health sample
  status                                                                      JSON summary
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rat_core as core  # noqa: E402
import collect  # noqa: E402

# Bound pending hourly notifications; snapshots remain the durable history.
HOURLY_COMMENT_LIMIT = 48
ISSUE_BODY_LIMIT = 60000
_BODY_META_KEYS = ("body_truncated", "body_original_chars", "body_omitted_chars", "body_full_path")


def _issue_body_artifact_path(body: str, item_id: str = "") -> Path:
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "-", item_id or "body").strip("-.") or "body"
    return core.STORE / "issues" / "truncated" / f"{stem[:80]}-{digest}.full.md"


def _body_truncation_marker(original_chars: int, omitted_chars: int, artifact: Path) -> str:
    return ("\n\n---\n"
            "[TRUNCATED: middle omitted; GitHub issue body safety limit is 60,000 chars]\n"
            f"Original redacted body: {original_chars} chars; omitted middle: {omitted_chars} chars.\n"
            f"Full redacted local copy: {artifact}\n"
            "---\n\n")


def _bound_issue_body(body: str, item_id: str = "") -> tuple[str, dict]:
    clean, _ = core.redact(body or "")
    if len(clean) <= ISSUE_BODY_LIMIT:
        return clean, {}
    artifact = _issue_body_artifact_path(clean, item_id)
    core.atomic_write(artifact, clean)
    upper = _body_truncation_marker(len(clean), len(clean), artifact)
    budget = ISSUE_BODY_LIMIT - len(upper)
    if budget < 1:
        raise ValueError("issue_body_truncation_marker_too_long")
    head_len = budget // 2
    tail_len = budget - head_len
    omitted = len(clean) - head_len - tail_len
    marker = _body_truncation_marker(len(clean), omitted, artifact)
    tail = clean[-tail_len:] if tail_len else ""
    bounded = clean[:head_len] + marker + tail
    if len(bounded) > ISSUE_BODY_LIMIT:
        tail_len = max(0, tail_len - (len(bounded) - ISSUE_BODY_LIMIT))
        omitted = len(clean) - head_len - tail_len
        marker = _body_truncation_marker(len(clean), omitted, artifact)
        tail = clean[-tail_len:] if tail_len else ""
        bounded = clean[:head_len] + marker + tail
    if len(bounded) > ISSUE_BODY_LIMIT:
        raise ValueError("issue_body_truncation_failed")
    return bounded, {"body_truncated": True, "body_original_chars": len(clean),
                     "body_omitted_chars": omitted, "body_full_path": str(artifact)}


def _stored_full_body(item: dict) -> str:
    artifact = item.get("body_full_path", "")
    if item.get("body_truncated") and artifact:
        try:
            base = (core.STORE / "issues" / "truncated").resolve()
            path = Path(artifact).resolve()
            if path.is_file() and path.is_relative_to(base):
                return path.read_text(encoding="utf-8")
        except (OSError, ValueError):
            pass
    return item.get("body", "")


def _apply_body_bound(item: dict, body: str, fallback_id: str = "") -> None:
    prior = {key: item.get(key) for key in _BODY_META_KEYS}
    bounded, info = _bound_issue_body(body, fallback_id or item.get("id", ""))
    item["body"] = bounded
    if info:
        for key in _BODY_META_KEYS:
            item.pop(key, None)
        item.update(info)
    elif not (prior.get("body_truncated") and "[TRUNCATED:" in bounded):
        for key in _BODY_META_KEYS:
            item.pop(key, None)


def _normalize_pending_issue_bodies() -> dict:
    scanned = changed = 0
    for path in sorted((core.STORE / "issues" / "pending").glob("*.json")):
        scanned += 1
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        before_body = item.get("body", "")
        before_meta = {key: item.get(key) for key in _BODY_META_KEYS}
        _apply_body_bound(item, before_body, path.stem)
        after_meta = {key: item.get(key) for key in _BODY_META_KEYS}
        if item["body"] == before_body and before_meta == after_meta:
            continue
        clean, flags = core.redact_obj(item)
        clean["redacted"] = sorted(set(clean.get("redacted", []) + flags))
        core.atomic_write(path, json.dumps(clean, ensure_ascii=False, indent=2) + "\n")
        changed += 1
    return {"scanned": scanned, "changed": changed}


def _enqueue_issue_bounded(title: str, body: str, labels=core.LABELS, *, kind: str = "issue",
                           key: str = "", record: str = "") -> dict:
    bounded, info = _bound_issue_body(body)
    item = core.enqueue_issue(title, bounded, labels, kind=kind, key=key, record=record)
    if info:
        item.update(info)
        path = core.STORE / "issues" / "pending" / f"{item['id']}.json"
        core.atomic_write(path, json.dumps(item, ensure_ascii=False, indent=2) + "\n")
    return item


def _flush_issues_bounded() -> dict:
    normalized = _normalize_pending_issue_bodies()
    result = core.flush_issues()
    if normalized["changed"]:
        result["normalized_bodies"] = normalized["changed"]
    return result


class _CommentQueueFull(RuntimeError):
    """No same-day pair can be merged without changing its target issue."""


class _DailyParentUnavailable(RuntimeError):
    """A comment must not reach core.flush_issues without its indexed parent."""


def _queue_items(directory: str) -> list[tuple[Path, dict]]:
    return [(p, json.loads(p.read_text(encoding="utf-8")))
            for p in sorted((core.STORE / "issues" / directory).glob("*.json"))]


def _hourly_ids(item: dict) -> set[str]:
    return set(item.get("hourly_ids", [])) | {item.get("record", ""), item.get("title", "")}


def _merge_pending(target: tuple[Path, dict], sources: list[tuple[Path, dict]]) -> None:
    """Persist the merged same-day payload before removing any source files."""
    path, item = target
    if any(source[1]["key"] != item["key"] for source in sources):
        raise ValueError("daily_target_mismatch")
    bodies = [_stored_full_body(source[1]) for source in sources] + [_stored_full_body(item)]
    _apply_body_bound(item, "\n\n".join(dict.fromkeys(bodies)), item.get("id") or path.stem)
    item["hourly_ids"] = sorted(set().union(_hourly_ids(item), *(_hourly_ids(s[1]) for s in sources)) - {""})
    clean, _ = core.redact_obj(item)
    core.atomic_write(path, json.dumps(clean, ensure_ascii=False, indent=2) + "\n")
    for source, _ in sources:
        source.unlink()


def _coalesce_unpublished(items: list[tuple[Path, dict]], known: dict, sent: list[tuple[Path, dict]]) -> None:
    """Keep one pending issue per unpublished day, including legacy comments."""
    keys = {item["key"] for _, item in items if item.get("key", "").startswith("daily-")}
    for key in sorted(keys):
        group = [entry for entry in items if entry[1].get("key") == key]
        if key in known:
            # An indexed issue already exists; a retried creation is only an update.
            for path, item in group:
                if item.get("kind") == "issue":
                    item["kind"] = "comment"
                    core.atomic_write(path, json.dumps(item, ensure_ascii=False, indent=2) + "\n")
            continue
        if any(item.get("key") == key and item.get("kind") == "issue" for _, item in sent):
            raise _DailyParentUnavailable()
        parent = next((entry for entry in group if entry[1].get("kind") == "issue"), group[0])
        sources = [entry for entry in group if entry[0] != parent[0]]
        if sources or parent[1].get("kind") == "comment":
            parent[1].update(kind="issue", title=f"[rationale] 에이전트 흔적 {key[6:]}")
            _merge_pending(parent, sources)
            items[:] = [entry for entry in items if entry not in sources]


def _limit_comments(items: list[tuple[Path, dict]], limit: int) -> None:
    """Merge oldest same-day comments; never combine different issue targets."""
    comments = sorted((entry for entry in items if entry[1].get("kind") == "comment"
                       and entry[1].get("key", "").startswith("daily-")),
                      key=lambda entry: (entry[1].get("created", ""), entry[0].name))
    while len(comments) > limit:
        pair = next(((old, newer) for i, old in enumerate(comments) for newer in comments[i + 1:]
                     if old[1]["key"] == newer[1]["key"]), None)
        if pair is None:
            raise _CommentQueueFull()
        old, newer = pair
        _merge_pending(newer, [old])
        comments.remove(old)
        items.remove(old)


def _enqueue_hourly(snap: dict | None) -> dict:
    """Deduplicate pending/sent hours and admit bounded daily notifications."""
    idx_p = core.STORE / "issues" / "index.json"
    known = json.loads(idx_p.read_text(encoding="utf-8")) if idx_p.exists() else {}
    items, sent = _queue_items("pending"), _queue_items("sent")
    _coalesce_unpublished(items, known, sent)
    _limit_comments(items, HOURLY_COMMENT_LIMIT)
    if snap is None:
        raise ValueError("snapshot_unavailable")
    day, hour = snap["ts"][:10], snap["hour"]
    key, marker, title = "daily-" + day, "hourly-" + hour, f"[rationale] {hour}"
    if any(item.get("key") == key and (_hourly_ids(item) & {marker, title}) for _, item in items + sent):
        return {"queued": "duplicate"}
    if key not in known and any(item.get("key") == key and item.get("kind") == "issue" for _, item in sent):
        raise _DailyParentUnavailable()
    body = core.redact(collect.render_md(snap))[0]
    if key not in known:
        parent = next((entry for entry in items if entry[1].get("key") == key), None)
        if parent:
            # Offline hours remain on the single daily issue until it is published.
            parent[1]["body"] = _stored_full_body(parent[1]) + "\n\n" + body
            parent[1]["hourly_ids"] = sorted((_hourly_ids(parent[1]) | {marker, title}) - {""})
            _merge_pending(parent, [])
            return {"queued": "updated"}
        _enqueue_issue_bounded(f"[rationale] 에이전트 흔적 {day}", body, key=key, record=marker)
        return {"queued": "issue"}
    _limit_comments(items, HOURLY_COMMENT_LIMIT - 1)
    _enqueue_issue_bounded(title, body, kind="comment", key=key, record=marker)
    return {"queued": "comment"}


def _flush_hourly() -> dict:
    """Guard core's create-on-missing-parent fallback before any publication."""
    idx_p = core.STORE / "issues" / "index.json"
    known = json.loads(idx_p.read_text(encoding="utf-8")) if idx_p.exists() else {}
    sent_keys = {item.get("key") for _, item in _queue_items("sent") if item.get("kind") == "issue"}
    for _, item in _queue_items("pending"):
        key = item.get("key", "")
        if not key.startswith("daily-"):
            continue
        if ((item.get("kind") == "comment" and key not in known)
                or (item.get("kind") == "issue" and (key in known or key in sent_keys))):
            raise _DailyParentUnavailable()
    return _flush_issues_bounded()


def pj(o) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(o, ensure_ascii=False, sort_keys=True))


def cmd_hourly() -> dict:
    """Attempt all six stages, retaining legacy values and safe per-stage status."""
    res: dict = {"steps": {}}
    snap = None

    def run(step, action):
        try:
            value = action()
            res[step] = value
            reported_error = isinstance(value, dict) and (value.get("error") or any(
                isinstance(item, str) and item.startswith("ERR ") for item in value.get("results", [])))
            res["steps"][step] = "error:reported_failure" if reported_error else "ok"
        except Exception as exc:  # Each boundary must allow independent later stages to run.
            res[step] = None
            res["steps"][step] = "error:" + type(exc).__name__  # Exception text may contain secrets.

    def snapshot_hour():
        nonlocal snap
        snap = collect.write_snapshot()
        return snap["hour"]

    run("index", lambda: core.index_backups(collect.BACKUP_DIRS, core.load_config_notes([collect.DISPATCH_CFG])))
    run("samples", collect.record_task_samples)
    run("snapshot", snapshot_hour)
    run("ledger", core.ledger_sync)
    run("enqueue", lambda: _enqueue_hourly(snap))
    run("flush", _flush_hourly)
    return core.redact_obj(res)[0]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    r = sp.add_parser("record")
    r.add_argument("--kind", default="edit")
    r.add_argument("--why", required=True)
    r.add_argument("--what", default="")
    r.add_argument("--files", nargs="*", default=[])
    r.add_argument("--backup", default="")
    r.add_argument("--brief", default="")
    r.add_argument("--agent", default="")
    r.add_argument("--session", default="")
    b = sp.add_parser("backup")
    b.add_argument("--file", required=True)
    b.add_argument("--why", required=True)
    b.add_argument("--tag", default="")
    b.add_argument("--brief", default="")
    b.add_argument("--agent", default="")
    c = sp.add_parser("compose")
    c.add_argument("--subject", required=True)
    c.add_argument("--why", required=True)
    c.add_argument("--verify", default="")
    c.add_argument("--constraint", default="")
    c.add_argument("--backup", default="")
    c.add_argument("--brief", default="")
    c.add_argument("--agent", default="")
    c.add_argument("--session", default="")
    c.add_argument("--out", default="")
    sp.add_parser("post-commit")
    bn = sp.add_parser("backfill-notes")
    bn.add_argument("--limit", type=int, default=200)
    sp.add_parser("index-backups")
    i = sp.add_parser("issue")
    i.add_argument("--title", required=True)
    i.add_argument("--body", required=True)
    i.add_argument("--labels", default=",".join(core.LABELS))
    sp.add_parser("flush")
    sp.add_parser("sync-ledger")
    sp.add_parser("collect")
    sp.add_parser("hourly")
    sp.add_parser("sample-tasks")
    sp.add_parser("status")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "record":
            pj(core.write_record(a.kind, a.why, what=a.what, files=a.files, backup_path=a.backup, brief=a.brief, agent=a.agent, session=a.session))
        elif a.cmd == "backup":
            pj(core.make_backup(Path(a.file), a.why, tag=a.tag, brief=a.brief, agent=a.agent))
        elif a.cmd == "compose":
            txt = core.compose_message(a.subject, a.why, agent=a.agent, session=a.session, brief=a.brief, backup=a.backup,
                                       verify=a.verify, constraint=a.constraint)
            if a.out:
                core.atomic_write(Path(a.out), txt)
                pj({"written": a.out, "chars": len(txt)})
            else:
                sys.stdout.reconfigure(encoding="utf-8")
                print(txt)
        elif a.cmd == "post-commit":
            rec = core.record_commit("HEAD")
            pj({"id": rec and rec["id"], "why_source": rec and rec["why_source"]})
            return 0
        elif a.cmd == "backfill-notes":
            done = skipped = 0
            pairs = {ln.split()[1][:12] for ln in core.git_out("notes", "--ref", core.NOTES_REF, "list").splitlines() if len(ln.split()) == 2}
            for sha in core.git_out("log", f"-{a.limit}", "--format=%H", "--no-merges").split():
                if sha[:12] in pairs:
                    skipped += 1
                    continue
                if core.record_commit(sha, infer=True):
                    done += 1
            pj({"noted": done, "already": skipped})
        elif a.cmd == "index-backups":
            pj(core.index_backups(collect.BACKUP_DIRS, core.load_config_notes([collect.DISPATCH_CFG])))
        elif a.cmd == "issue":
            pj(_enqueue_issue_bounded(a.title, a.body, a.labels.split(",")))
        elif a.cmd == "flush":
            pj(_flush_issues_bounded())
        elif a.cmd == "sync-ledger":
            pj(core.ledger_sync())
        elif a.cmd == "collect":
            s = collect.write_snapshot()
            pj({"hour": s["hour"], "git": s["git"], "backups": s["backups"]})
        elif a.cmd == "hourly":
            result = cmd_hourly()
            pj(result)
            return 2 if any(status != "ok" for status in result["steps"].values()) else 0
        elif a.cmd == "sample-tasks":
            pj(collect.record_task_samples())
        elif a.cmd == "status":
            pj({"store": str(core.STORE), "records": len(core.load_records()), "issues": core.issue_counts(),
                "gh": core.gh_authenticated()[1], "latest": (core.STORE / "latest.json").exists()})
    except Exception as e:  # noqa: BLE001
        if a.cmd == "post-commit":
            return 0  # a hook must never break a commit
        pj({"ok": False, "error": f"{type(e).__name__}: {e}"[:300]})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
