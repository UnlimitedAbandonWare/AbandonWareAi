#!/usr/bin/env python3
"""Validate RAG knowledge documents under data/rag-kb before promotion or ingest.

Deterministic, offline, stdlib-only (PyYAML optional). Checks the front matter
schema, source hygiene, section sizes and the vector-poison-guard compatible
text rules so that an approved document is never quarantined at ingest time.

Usage:
  python -B scripts/rag_kb/kb_validate.py --file data/rag-kb/candidates/kb-x.md --stage candidate
  python -B scripts/rag_kb/kb_validate.py --dir data/rag-kb/approved --stage approved --json
  python -B scripts/rag_kb/kb_validate.py --file ... --write-hash   # fill source_sha256
Exit: 0 PASS, 1 FAIL, 3 usage error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KB_ROOT = ROOT / "data" / "rag-kb"

REQUIRED = [
    "doc_id", "title", "topic", "doc_kind", "language", "created", "last_verified",
    "version", "sources", "license_scope", "sharing", "verification_status",
    "confidence", "query_hints", "author",
]
REQUIRED_SECTIONS = ["문제와 배경", "핵심 개념", "원인과 해결 방법", "적용 조건과 제한", "실패 사례와 반례", "검증 결과"]
DOC_KINDS = {"technical", "experience"}
LICENSE = {"public-docs-summary", "own-repo", "own-experience"}
SHARING = {"public", "private"}
STATUS = {"candidate", "verified", "rejected"}
DOC_ID_RE = re.compile(r"^kb-[a-z0-9][a-z0-9-]{2,90}$")
MAX_SECTION_CHARS = 1400
MAX_LINES = 300

# Mirrors VectorPoisonGuard / redaction rules (main/java/.../guard/VectorPoisonGuard.java:70-90).
FORBIDDEN_PATTERNS = {
    "table": re.compile(r"\|\s*-{3,}"),
    "log_line": re.compile(r"(?m)^\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}(?:\.\d+)?\s+\b(?:TRACE|DEBUG|INFO|WARN|ERROR)\b"),
    "stacktrace": re.compile(r"(?m)^\s*at\s+[\w.$]+\([\w.$]+:\d+\)"),
    "orch_trace": re.compile(r"(?i)\bSearch Trace\b|\bRaw Snippets\b|\bFinal Context\b|\bOrchestration State\b|\borch\."),
    "report_marker": re.compile(r"(?i)source\s+difficulty\s+(?:report|scorecard)|\bscorecard\b|Claude\s+Sonnet"),
    "secret_like": re.compile(r"(?i)(sk-[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|xox[bap]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|Bearer\s+[A-Za-z0-9._-]{20,})"),
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "kr_rrn": re.compile(r"\b\d{6}-[1-4]\d{6}\b"),
    "private_path": re.compile(r"(?i)\b[A-Z]:\\Users\\|\.secrets[\\/]|auth\.json|\.env\b"),
}
BLOCKED_TOPIC = re.compile(r"(?i)\b(devin|cognition\s+ai|windsurf)\b")


def split_front_matter(text: str) -> tuple[str, str]:
    if not text.startswith("---"):
        raise ValueError("missing_front_matter")
    end = text.find("\n---", 3)
    if end < 0:
        raise ValueError("unterminated_front_matter")
    fm = text[3:end].strip("\r\n")
    body = text[end + 4:]
    return fm, body.lstrip("\r\n")


def parse_yaml(fm: str) -> dict:
    try:
        import yaml  # type: ignore
        data = yaml.safe_load(fm)
        if not isinstance(data, dict):
            raise ValueError("front_matter_not_mapping")
        return data
    except ImportError:  # minimal fallback: top-level scalars only
        data: dict = {}
        for line in fm.splitlines():
            m = re.match(r"^([a-z_]+):\s*(.*?)\s*(?:#.*)?$", line)
            if m:
                data[m.group(1)] = m.group(2).strip('"') or []
        return data


def body_sha256(body: str) -> str:
    norm = body.replace("\r\n", "\n").strip() + "\n"
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def sections(body: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    cur, buf = None, []
    for line in body.replace("\r\n", "\n").split("\n"):
        if line.startswith("## "):
            if cur is not None:
                out.append((cur, "\n".join(buf).strip()))
            cur, buf = line[3:].strip(), []
        elif cur is not None:
            buf.append(line)
    if cur is not None:
        out.append((cur, "\n".join(buf).strip()))
    return out


def strip_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def validate(path: Path, stage: str) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    raw = path.read_text(encoding="utf-8")
    try:
        fm_text, body = split_front_matter(raw)
        fm = parse_yaml(fm_text)
    except Exception as exc:  # noqa: BLE001
        return {"file": str(path.relative_to(ROOT)), "ok": False, "errors": [f"front_matter:{exc}"], "warnings": []}

    for key in REQUIRED:
        if key not in fm or fm.get(key) in (None, ""):
            errors.append(f"missing:{key}")
    doc_id = str(fm.get("doc_id", ""))
    if not DOC_ID_RE.match(doc_id):
        errors.append("bad_doc_id")
    if path.stem != doc_id:
        errors.append("filename_mismatch")
    if fm.get("doc_kind") not in DOC_KINDS:
        errors.append("bad_doc_kind")
    if fm.get("license_scope") not in LICENSE:
        errors.append("bad_license_scope")
    if fm.get("sharing") not in SHARING:
        errors.append("bad_sharing")
    status = fm.get("verification_status")
    if status not in STATUS:
        errors.append("bad_verification_status")

    srcs = fm.get("sources") or []
    if not isinstance(srcs, list):
        errors.append("sources_not_list")
        srcs = []
    repo_ev = fm.get("repo_evidence") or []
    if fm.get("doc_kind") == "technical" and len(srcs) < 1:
        errors.append("technical_needs_source")
    if fm.get("doc_kind") == "experience" and not (repo_ev or srcs):
        errors.append("experience_needs_evidence")
    for i, s in enumerate(srcs):
        url = str((s or {}).get("url", "")) if isinstance(s, dict) else str(s)
        if not url.startswith("https://") or "?" in url:
            errors.append(f"source_url_invalid:{i}")
    hints = fm.get("query_hints") or []
    if not isinstance(hints, list) or len(hints) < 2:
        errors.append("query_hints_lt_2")
    if BLOCKED_TOPIC.search(str(fm.get("title", "")) + " " + str(fm.get("topic", ""))):
        errors.append("blocked_topic_provider_product")

    try:
        conf = float(fm.get("confidence", 0))
    except (TypeError, ValueError):
        conf = -1
        errors.append("bad_confidence")

    if stage == "approved":
        if status != "verified":
            errors.append("approved_requires_verified")
        if conf < 0.7:
            errors.append("approved_requires_confidence_ge_0.7")
        if not str(fm.get("verified_by", "")).strip():
            errors.append("approved_requires_verified_by")
        if str(fm.get("verified_by", "")).strip() == str(fm.get("author", "")).strip():
            errors.append("verifier_equals_author")
        if fm.get("sharing") != "public":
            errors.append("approved_public_only")
    elif stage == "candidate" and status == "verified" and not str(fm.get("verified_by", "")).strip():
        errors.append("verified_without_verifier")

    clean_body = strip_comments(body)
    if clean_body.count("\n") + 1 > MAX_LINES:
        errors.append("too_many_lines")
    secs = sections(clean_body)
    names = [n for n, _ in secs]
    for req in REQUIRED_SECTIONS:
        if req not in names:
            errors.append(f"missing_section:{req}")
    for name, text in secs:
        if len(text) > MAX_SECTION_CHARS:
            errors.append(f"section_too_long:{name}:{len(text)}")
        if len(text) < 40:
            warnings.append(f"section_short:{name}")
    for label, pat in FORBIDDEN_PATTERNS.items():
        if pat.search(clean_body) or (label in {"secret_like", "kr_rrn", "private_path"} and pat.search(fm_text)):
            errors.append(f"forbidden:{label}")

    digest = body_sha256(clean_body)
    recorded = str(fm.get("source_sha256", "") or "")
    if stage == "approved" and recorded and recorded != digest:
        errors.append("source_sha256_mismatch")
    return {
        "file": str(path.relative_to(ROOT)).replace("\\", "/"),
        "docId": doc_id,
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "sections": len(secs),
        "bodySha256": digest,
        "status": status,
    }


def write_hash(path: Path) -> str:
    raw = path.read_text(encoding="utf-8")
    fm_text, body = split_front_matter(raw)
    digest = body_sha256(strip_comments(body))
    if re.search(r"(?m)^source_sha256:.*$", fm_text):
        fm_new = re.sub(r"(?m)^source_sha256:.*$", f'source_sha256: "{digest}"', fm_text)
    else:
        fm_new = fm_text + f'\nsource_sha256: "{digest}"'
    path.write_text("---\n" + fm_new + "\n---\n\n" + body, encoding="utf-8")
    return digest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--file", action="append", default=[])
    ap.add_argument("--dir")
    ap.add_argument("--stage", choices=["candidate", "approved"], default="candidate")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--write-hash", action="store_true")
    a = ap.parse_args(argv)
    files = [Path(f) if Path(f).is_absolute() else ROOT / f for f in a.file]
    if a.dir:
        d = Path(a.dir) if Path(a.dir).is_absolute() else ROOT / a.dir
        files += sorted(p for p in d.glob("kb-*.md"))
    if not files:
        print("no files", file=sys.stderr)
        return 3
    results = []
    for f in files:
        if a.write_hash:
            write_hash(f)
        results.append(validate(f, a.stage))
    ok = all(r["ok"] for r in results)
    if a.json:
        print(json.dumps({"ok": ok, "count": len(results), "results": results}, ensure_ascii=False, indent=1))
    else:
        for r in results:
            print(("PASS " if r["ok"] else "FAIL ") + r["file"] + ("" if r["ok"] else " " + ",".join(r["errors"])))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
