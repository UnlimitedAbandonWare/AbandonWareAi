#!/usr/bin/env python3
"""Promote, reject or retract RAG knowledge documents (data/rag-kb) with an append-only ledger.

Promotion requires an independent verification receipt written by a worker other than the
author: data/rag-kb/verification/<doc_id>.json
  {"doc_id", "author", "candidate_sha256", "verifier", "verdict": "pass"|"fail", "confidence": 0..1,
   "checked_claims": int, "unsupported_claims": [..], "source_checks": [{"url","supports"}],
   "verified_at"}

Usage:
  python -B scripts/rag_kb/kb_promote.py status
  python -B scripts/rag_kb/kb_promote.py promote --doc-id kb-x [--dry-run]
  python -B scripts/rag_kb/kb_promote.py reject  --doc-id kb-x --reason "..."
  python -B scripts/rag_kb/kb_promote.py retract --doc-id kb-x --reason "..."
  python -B scripts/rag_kb/kb_promote.py restore --doc-id kb-x --reason "..."
Exit: 0 ok, 1 refused, 3 usage.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import hashlib
import tempfile
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kb_validate  # noqa: E402

ROOT = kb_validate.ROOT
KB = kb_validate.KB_ROOT
LEDGER = KB / "ledger.jsonl"
MIN_CONFIDENCE = 0.7


def now() -> str:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).isoformat(timespec="seconds")


def ledger(event: dict) -> None:
    event = {"at": now(), **event}
    with LEDGER.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")


def read_doc(path: Path) -> tuple[dict, str]:
    fm_text, body = kb_validate.split_front_matter(path.read_text(encoding="utf-8"))
    return yaml.safe_load(fm_text), body


def write_doc(path: Path, fm: dict, body: str) -> None:
    text = "---\n" + yaml.safe_dump(fm, allow_unicode=True, sort_keys=False, width=200) + "---\n\n" + body.lstrip("\n")
    path.write_text(text, encoding="utf-8", newline="\n")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def preserve_review(doc: Path, receipt: Path) -> None:
    """One immutable local snapshot per reviewed file. Never index the backup tree."""
    root = ROOT / "var" / "rag-kb" / "backups" / doc.stem
    version = digest(doc)
    target = root / version
    root.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=root) as staging:
            pair = Path(staging) / version
            pair.mkdir()
            for item in (doc, receipt):
                (pair / item.name).write_bytes(item.read_bytes())
            pair.rename(target)
    if digest(target / doc.name) != version or digest(target / receipt.name) != digest(receipt):
        raise ValueError("review_backup_conflict")


def review_errors(src: Path, rec: dict, fm: dict, *, approved: bool = False) -> list[str]:
    errors = []
    if rec.get("approved_sha256" if approved else "candidate_sha256") != digest(src):
        errors.append("candidate_changed")
    if not fm.get("author") or rec.get("author") != fm.get("author"):
        errors.append("author_mismatch")
    if fm.get("doc_kind") != "technical" or fm.get("repo_evidence") or fm.get("sharing") != "public":
        errors.append("internal_evidence")
    if fm.get("license_scope") != "public-docs-summary":
        errors.append("license_scope")
    urls = {s["url"] for s in fm.get("sources", []) if isinstance(s, dict) and s.get("url")}
    checks = {s.get("url") for s in rec.get("source_checks", []) if isinstance(s, dict)
              and str(s.get("supports") or "").strip()}
    if not urls or urls != checks or rec.get("unsupported_claims") != []:
        errors.append("source_review_incomplete")
    if not MIN_CONFIDENCE <= float(rec.get("confidence", 0)) <= 1:
        errors.append("invalid_confidence")
    try:
        day = dt.date.fromisoformat(str(rec.get("verified_at"))[:10])
        if not dt.date.fromisoformat(str(fm["created"])[:10]) <= day <= dt.date.fromisoformat(now()[:10]):
            errors.append("review_date_out_of_range")
        if approved and (str(fm.get("last_verified")) != day.isoformat()
                         or fm.get("confidence") != round(float(rec.get("confidence", 0)), 2)):
            errors.append("review_changed")
    except (ValueError, KeyError):
        errors.append("invalid_review_date")
    return errors


def promote(doc_id: str, dry_run: bool) -> int:
    src = KB / "candidates" / f"{doc_id}.md"
    rec_path = KB / "verification" / f"{doc_id}.json"
    if not src.exists():
        print(json.dumps({"ok": False, "reason": "candidate_missing", "docId": doc_id}))
        return 1
    if not rec_path.exists():
        print(json.dumps({"ok": False, "reason": "verification_receipt_missing", "docId": doc_id}))
        return 1
    rec = json.loads(rec_path.read_text(encoding="utf-8"))
    fm, body = read_doc(src)
    author = str(fm.get("author", "")).strip()
    verifier = str(rec.get("verifier", "")).strip()
    conf = float(rec.get("confidence", 0) or 0)
    blockers = review_errors(src, rec, fm)
    blockers += kb_validate.validate(src, "candidate")["errors"]
    if fm.get("doc_id") != doc_id or fm.get("verification_status") != "candidate":
        blockers.append("candidate_identity")
    if any((KB / d / src.name).exists() for d in ["approved", "retracted"]):
        blockers.append("already_approved_or_retracted")
    if rec.get("doc_id") != doc_id:
        blockers.append("receipt_doc_mismatch")
    if rec.get("verdict") != "pass":
        blockers.append("verdict_not_pass")
    if not verifier or verifier.casefold() == author.casefold():
        blockers.append("verifier_not_independent")
    if rec.get("unsupported_claims"):
        blockers.append("unsupported_claims_present")
    if int(rec.get("checked_claims", 0) or 0) < 3:
        blockers.append("too_few_checked_claims")
    if blockers:
        print(json.dumps({"ok": False, "docId": doc_id, "blockers": blockers}))
        return 1
    fm["verification_status"] = "verified"
    fm["confidence"] = round(conf, 2)
    fm["verified_by"] = verifier
    fm["last_verified"] = str(rec.get("verified_at", ""))[:10] or dt.date.today().isoformat()
    fm["source_sha256"] = kb_validate.body_sha256(kb_validate.strip_comments(body))
    dst = KB / "approved" / f"{doc_id}.md"
    for other in dst.parent.glob("kb-*.md"):
        other_fm, other_body = read_doc(other)
        if (kb_validate.body_sha256(kb_validate.strip_comments(other_body)) == fm["source_sha256"]
                or other_fm.get("title") == fm.get("title")):
            print(json.dumps({"ok": False, "reason": "duplicate_approved"}))
            return 1
    with tempfile.TemporaryDirectory(dir=KB) as folder:
        tmp = Path(folder) / dst.name
        write_doc(tmp, fm, body)
        result = kb_validate.validate(tmp, "approved")
        if not result["ok"]:
            print(json.dumps({"ok": False, "docId": doc_id, "blockers": result["errors"]}, ensure_ascii=False))
            return 1
        if dry_run:
            print(json.dumps({"ok": True, "dryRun": True, "docId": doc_id}))
            return 0
        if rec.get("candidate_sha256") != digest(src) or json.loads(rec_path.read_text(encoding="utf8")) != rec:
            return 1
        rec["approved_sha256"] = digest(tmp)
        receipt = Path(folder) / rec_path.name
        receipt.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf8")
        preserve_review(tmp, receipt)
        receipt.replace(rec_path)
        tmp.rename(dst)
    src.unlink()
    ledger({"event": "promote", "docId": doc_id, "author": author, "verifier": verifier,
            "confidence": fm["confidence"], "bodySha256": result["bodySha256"]})
    print(json.dumps({"ok": True, "docId": doc_id, "approved": str(dst.relative_to(ROOT)).replace("\\", "/")}))
    return 0


def move(doc_id: str, frm: str, to: str, event: str, reason: str, dry_run: bool = False) -> int:
    src = KB / frm / f"{doc_id}.md"
    if not src.exists():
        print(json.dumps({"ok": False, "reason": f"{frm}_missing", "docId": doc_id}))
        return 1
    dst_dir = KB / to
    if (dst_dir / src.name).exists():
        print(json.dumps({"ok": False, "reason": "destination_exists"}))
        return 1
    dst = dst_dir / f"{doc_id}.md"
    if event == "restore":
        receipt = KB / "verification" / f"{doc_id}.json"
        if not receipt.is_file():
            return 1
        rec = json.loads(receipt.read_text(encoding="utf8"))
        fm, _ = read_doc(src)
        if (rec.get("doc_id") != doc_id or rec.get("verdict") != "pass"
                or rec.get("verifier") != fm.get("verified_by") or rec.get("checked_claims", 0) < 3
                or str(rec.get("verifier", "")).casefold() == str(fm.get("author", "")).casefold()
                or review_errors(src, rec, fm, approved=True)):
            return 1
        if not kb_validate.validate(src, "approved")["ok"]:
            return 1
    if dry_run:
        print(json.dumps({"ok": True, "dryRun": True, "docId": doc_id}))
        return 0
    if event == "restore":
        preserve_review(src, receipt)
    dst_dir.mkdir(parents=True, exist_ok=True)
    # Keep the exact reviewed bytes intact. State and reason belong to the directory and ledger.
    src.rename(dst)
    ledger({"event": event, "docId": doc_id, "reason": reason})
    print(json.dumps({"ok": True, "docId": doc_id, "event": event}))
    return 0


def status() -> int:
    out = {sub: sorted(p.stem for p in (KB / sub).glob("kb-*.md"))
           for sub in ("candidates", "approved", "retracted", "rejected")}
    out["verificationReceipts"] = sorted(p.stem for p in (KB / "verification").glob("kb-*.json"))
    out["counts"] = {k: len(v) for k, v in out.items()}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["status", "promote", "reject", "retract", "restore"])
    ap.add_argument("--doc-id")
    ap.add_argument("--reason", default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        return status()
    if not a.doc_id or not kb_validate.DOC_ID_RE.fullmatch(a.doc_id):
        return 3
    if a.cmd == "promote":
        return promote(a.doc_id, a.dry_run)
    if not a.reason or len(a.reason) > 160 or any(c in a.reason for c in "\n\r"):
        print(json.dumps({"ok": False, "reason": "reason_required"}))
        return 3
    if a.cmd == "reject":
        return move(a.doc_id, "candidates", "rejected", "reject", a.reason, a.dry_run)
    if a.cmd == "restore":
        return move(a.doc_id, "retracted", "approved", "restore", a.reason, a.dry_run)
    return move(a.doc_id, "approved", "retracted", "retract", a.reason, a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
