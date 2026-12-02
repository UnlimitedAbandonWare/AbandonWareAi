#!/usr/bin/env python3
"""Shadow reindex tool for the E1 embed path-guard task.

Never touches the operational index. Default mode is a dry-run plan; ``--apply``
writes at most ``--limit`` records (default 100, hard cap 100) into a shadow
directory; ``--verify`` re-reads the shadow and checks identity + dims
round-trip. All output is JSON; no secrets, no provider calls — vectors are
taken from the manifest when present, otherwise records are written with
``embed: "pending"`` so a later authorized fill can complete them.

Input: ``--manifest <file.jsonl>`` with one ``{"id","text","vector"?,"meta"?}``
per line, or ``--source-dir <dir>`` scanned for .txt/.md (id = sha256 relpath).
Fingerprint convention mirrors EmbeddingFingerprint:
``provider|model|dim`` plus ``|normalization=<mode>`` when the mode is not the
default ``slice_to_configured_dim``.

Exit codes: 0 ok, 1 verify failed, 2 usage/io error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

DEFAULT_SHADOW = "var/embed-shadow"
LIMIT_CAP = 100
DEFAULT_NORMALIZATION = "slice_to_configured_dim"


def norm(s: str | None) -> str:
    return (s or "").strip().lower()


def emb_id(provider: str, model: str, dim: int) -> str:
    return f"{norm(provider)}|{norm(model)}|{int(dim)}"


def fingerprint(provider: str, model: str, dim: int, normalization: str | None) -> str:
    mode = norm(normalization)
    base = emb_id(provider, model, dim)
    if not mode or mode == DEFAULT_NORMALIZATION:
        return base
    return f"{base}|normalization={mode}"


def load_docs(args) -> list[dict]:
    docs: list[dict] = []
    if args.manifest:
        path = Path(args.manifest)
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if "id" not in row or "text" not in row:
                raise ValueError(f"manifest line {i + 1}: id/text required")
            docs.append(row)
    elif args.source_dir:
        root = Path(args.source_dir)
        for p in sorted(root.rglob("*")):
            if p.suffix.lower() in (".txt", ".md") and p.is_file():
                rel = p.relative_to(root).as_posix()
                docs.append({
                    "id": hashlib.sha256(rel.encode()).hexdigest()[:16],
                    "text": p.read_text(encoding="utf-8", errors="replace"),
                    "_rel": rel,
                })
    return docs


def identity_from(args, doc: dict | None = None) -> dict:
    meta = (doc or {}).get("meta") or {}
    provider = meta.get("emb_provider") or args.provider or "unknown"
    model = meta.get("emb_model") or args.model or "unknown"
    dim = int(meta.get("emb_dim") or args.dim or 0)
    normz = meta.get("normalization") or args.normalization or DEFAULT_NORMALIZATION
    return {
        "emb_provider": provider,
        "emb_model": model,
        "emb_dim": dim,
        "emb_id": emb_id(provider, model, dim),
        "emb_fp": fingerprint(provider, model, dim, normz),
        "reindex_version": 1,
    }


def cmd_plan(docs: list[dict], args) -> dict:
    dims: dict[str, int] = {}
    missing_vec = 0
    fp_mismatch = 0
    expect_fp = args.expect_fp or None
    for d in docs:
        ident = identity_from(args, d)
        dims[str(ident["emb_dim"])] = dims.get(str(ident["emb_dim"]), 0) + 1
        vec = d.get("vector")
        if not vec:
            missing_vec += 1
        elif ident["emb_dim"] and len(vec) != ident["emb_dim"]:
            fp_mismatch += 1
        if expect_fp and ident["emb_fp"] != expect_fp:
            fp_mismatch += 1
    return {
        "mode": "dry-run",
        "docs": len(docs),
        "dims": dims,
        "missingVectors": missing_vec,
        "fingerprintOrDimMismatches": fp_mismatch,
        "shadowDir": args.shadow_dir,
        "wouldWrite": min(len(docs), min(args.limit, LIMIT_CAP)),
        "applied": False,
    }


def cmd_apply(docs: list[dict], args) -> dict:
    limit = min(args.limit, LIMIT_CAP)
    out = Path(args.shadow_dir)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for d in docs[:limit]:
        ident = identity_from(args, d)
        vec = d.get("vector")
        rec = {
            "id": d["id"],
            "textSha256": hashlib.sha256(d["text"].encode()).hexdigest(),
            "vector": vec,
            "embed": "stored" if vec else "pending",
            "meta": ident,
        }
        (out / f"{d['id']}.json").write_text(
            json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        written.append(d["id"])
    manifest = {"applied": len(written), "ids": written,
                "limit": limit, "cap": LIMIT_CAP}
    (out / "_manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8")
    return {"mode": "apply", "applied": len(written), "shadowDir": str(out)}


def cmd_verify(args) -> dict:
    out = Path(args.shadow_dir)
    fails: list[str] = []
    records = [p for p in sorted(out.glob("*.json")) if p.name != "_manifest.json"]
    manifest = {}
    mpath = out / "_manifest.json"
    if mpath.is_file():
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
    seen_ids = set()
    for p in records:
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - report and continue
            fails.append(f"{p.name}:unreadable:{type(exc).__name__}")
            continue
        rid = rec.get("id", "")
        if rid in seen_ids:
            fails.append(f"{rid}:duplicate")
        seen_ids.add(rid)
        meta = rec.get("meta") or {}
        vec = rec.get("vector")
        if args.expect_fp and meta.get("emb_fp") != args.expect_fp:
            fails.append(f"{rid}:fp_mismatch")
        if vec is not None and meta.get("emb_dim") and len(vec) != int(meta["emb_dim"]):
            fails.append(f"{rid}:dim_mismatch:{len(vec)}!={meta['emb_dim']}")
        if rec.get("embed") == "pending":
            fails.append(f"{rid}:embed_pending")
    expected = manifest.get("applied")
    if expected is not None and expected != len(records):
        fails.append(f"manifest_count:{expected}!={len(records)}")
    return {
        "mode": "verify",
        "records": len(records),
        "checkedIds": len(seen_ids),
        "failures": fails[:20],
        "failureCount": len(fails),
        "ok": not fails,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest")
    ap.add_argument("--source-dir")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--limit", type=int, default=100)
    ap.add_argument("--shadow-dir", default=DEFAULT_SHADOW)
    ap.add_argument("--provider", default="")
    ap.add_argument("--model", default="")
    ap.add_argument("--dim", type=int, default=0)
    ap.add_argument("--normalization", default="")
    ap.add_argument("--expect-fp", default="")
    args = ap.parse_args(argv)

    try:
        if args.verify:
            result = cmd_verify(args)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["ok"] else 1
        docs = load_docs(args)
        if not docs:
            print(json.dumps({"error": "no input docs", "applied": 0}))
            return 2
        result = cmd_apply(docs, args) if args.apply else cmd_plan(docs, args)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": type(exc).__name__, "detail": str(exc)[:200]}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
