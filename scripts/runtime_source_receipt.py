#!/usr/bin/env python3
"""runtime_source_receipt - link source -> owned build -> running listener -> served.

Read-only. For every declared source file, one JSON row joins four stages:

  source   sha256/size/mtime of the repo source (run_verified_command.source_identity)
  built    sha256/mtime of the owned build artifact
           (static: build/resources/main/..., java: build/classes/java/main/*.class,
           or the jar entry when the live classpath is a jar)
  running  18180-style listener: pid, creation time, main class, classpath origin
           (path tokens only -- a raw command line or environment is never stored)
  served   static assets only: GET http://<host>:<port>/<path> sha256

Verdict per file: MATCH / STALE_BUILD / STALE_RUNTIME / SERVED_MISMATCH /
CLASSPATH_MISMATCH / UNKNOWN (+reason; an unmeasured stage is never guessed PASS).

Rules:
  built.mtime > process creation            -> STALE_RUNTIME
  static: source.sha != built.sha           -> STALE_BUILD
  java:   source.mtime > class.mtime        -> STALE_BUILD
  served.sha != built.sha (or non-200)      -> SERVED_MISMATCH
  classpath copy/class sha != referent      -> CLASSPATH_MISMATCH
  multiple port owners / unmeasured stage   -> UNKNOWN

Usage:
  python -B scripts/runtime_source_receipt.py [--source rel/path ...]
      [--port 18180] [--host 127.0.0.1] [--output receipt.json]

stdlib only. Process data comes from one read-only powershell CIM query
(reused from runtime_launcher_classify); HTTP is GET-only.
"""
import argparse
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
import urllib.request
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rvc = _load("run_verified_command_rsr", "run_verified_command.py")
launcher = _load("runtime_launcher_classify_rsr", "runtime_launcher_classify.py")

DEFAULT_SOURCES = [
    "main/resources/static/assets/display/display-focus-controls.js",
    "main/resources/static/assets/display/display-snapshot.js",
    "main/java/com/example/lms/assist/NovaFocusService.java",
    "main/java/com/example/lms/assist/FastVisionService.java",
    "main/java/com/example/lms/assist/NovaFocusLensMode.java",
]

STATIC_PREFIX = "main/resources/static/"
RESOURCE_PREFIX = "main/resources/"
JAVA_PREFIX = "main/java/"

_SPLIT = re.compile(r'"([^"]+)"|([^\s"]+)')
_FQN = re.compile(r"^[a-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")
_SKIP_FQN_PREFIX = ("java.", "javax.", "jdk.", "sun.", "com.sun.", "org.gradle.",
                    "org.springframework.boot.loader.", "worker.org.gradle.")
_ARGFILE_MAX = 256 * 1024


def _iso_from_ns(ns):
    return datetime.fromtimestamp(ns / 1_000_000_000, tz=timezone.utc).isoformat()


def _flat_tokens(cmdline):
    return [a or b for a, b in _SPLIT.findall(cmdline or "")]


def extract_path_tokens(cmdline):
    """Path-shaped tokens only; strips -Dname= prefixes and never keeps values
    that look like key/secret material."""
    out, seen = [], set()
    # Mask before stripping property names or splitting classpaths.
    for token in _flat_tokens(launcher.mask(cmdline)):
        if "***" in token or re.match(r"(?i)^(?:-D|--)?[\w.-]*(?:api[._-]?key|secret|password|token|credential)=", token):
            continue
        for piece in token.split(";"):
            piece = piece.strip().strip('"')
            if not piece:
                continue
            if piece.startswith("-"):
                if "=" not in piece:
                    continue
                piece = piece.split("=", 1)[1].strip().strip('"')
            if not piece:
                continue
            if piece.startswith("@"):
                candidate = piece
            elif "/" in piece or "\\" in piece or piece.lower().endswith(".jar"):
                candidate = piece
            else:
                continue
            if (launcher.mask(candidate) != candidate or "://" in candidate
                    or re.search(r"(?i)(?:^|[/\\@])(?:\.env(?:\..*)?|\.secrets|auth\.json|credentials\.json)(?:[/\\]|$)", candidate)):
                continue
            key = candidate.lower()
            if key not in seen:
                seen.add(key)
                out.append(candidate)
    return out


def extract_main_class(cmdline):
    candidates = [t for t in _flat_tokens(cmdline)
                  if _FQN.match(t) and not t.startswith(_SKIP_FQN_PREFIX)]
    if not candidates:
        return None
    for token in candidates:
        if token.rsplit(".", 1)[-1].endswith("Application"):
            return token
    return candidates[-1]


def _resolve_token(raw, root):
    if raw.startswith("@"):
        raw = raw[1:]
    path = Path(raw)
    try:
        return path.resolve() if path.is_absolute() else (root / path).resolve()
    except OSError:
        return None


def expand_argfiles(tokens, root, depth=0):
    """@argfile tokens are replaced by the file's own path tokens (bounded)."""
    out = []
    for token in tokens:
        if token.startswith("@") and depth < 2:
            path = _resolve_token(token, root)
            if path is None or not path.is_file() or path.stat().st_size > _ARGFILE_MAX:
                out.append({"token": token, "scope": "argfile-unreadable"})
                continue
            inner = extract_path_tokens(path.read_text(encoding="utf-8", errors="replace"))
            out.append({"token": token, "scope": "argfile"})
            out.extend(expand_argfiles(inner, root, depth + 1))
        else:
            out.append(token)
    return out


def classify_tokens(tokens, root):
    """Return (origin, token_rows, jars). origin is the strongest build-classpath
    marker found: classes-dir > jar > resources-dir > argfile > unknown."""
    rows, jars, marks = [], [], set()
    for token in expand_argfiles(tokens, root):
        if isinstance(token, dict):
            rows.append(token)
            if token.get("scope") == "argfile":
                marks.add("argfile")
            continue
        resolved = _resolve_token(token, root)
        if resolved is None:
            continue
        try:
            rel = resolved.relative_to(root).as_posix()
        except ValueError:
            rows.append({"token": resolved.name, "scope": "external"})
            if resolved.name.lower().endswith(".jar"):
                jars.append(resolved)
            continue
        rows.append({"token": rel, "scope": "repo"})
        low = rel.lower()
        if "build/classes/java/main" in low:
            marks.add("classes-dir")
        elif "build/resources/main" in low:
            marks.add("resources-dir")
        elif low.endswith(".jar"):
            marks.add("jar")
            jars.append(resolved)
    for origin in ("classes-dir", "jar", "resources-dir", "argfile"):
        if origin in marks:
            return origin, rows[:40], jars
    return "unknown", rows[:40], jars


def default_listener_probe(port):
    """Read-only: listener owner + ancestor chain via runtime_launcher_classify."""
    snap = launcher.collect(port)
    owners = snap.get("owners") or []
    if isinstance(owners, int):
        owners = [owners]
    procs = {int(p["pid"]): p for p in snap.get("procs") or []}
    if not owners:
        return None
    owner_pids = [int(o) for o in owners]
    holder = procs.get(owner_pids[0])
    if holder is None:
        return {"pid": owner_pids[0], "name": None, "createdAtEpochMs": None,
                "commandLine": None, "ancestors": [], "ownerPids": owner_pids}
    chain = launcher.chain_of(owner_pids[0], procs)
    return {"pid": holder["pid"], "name": holder.get("name"),
            "createdAtEpochMs": holder.get("ms"), "commandLine": holder.get("cmd"),
            "ownerPids": owner_pids,
            "ancestors": [{"pid": p["pid"], "name": p.get("name"),
                           "createdAtEpochMs": p.get("ms"),
                           "commandLine": p.get("cmd")} for p in chain[1:]]}


def default_http_get(url, timeout=10):
    req = urllib.request.Request(url, method="GET",
                                 headers={"User-Agent": "runtime-source-receipt/1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read()


def _file_stage(path):
    stat = path.stat()
    data = path.read_bytes()
    return {"status": "measured", "sha256": hashlib.sha256(data).hexdigest(),
            "sha12": hashlib.sha256(data).hexdigest()[:12].upper(),
            "bytes": stat.st_size, "mtimeNs": stat.st_mtime_ns,
            "mtimeUtc": _iso_from_ns(stat.st_mtime_ns)}


def _jar_entry_stage(jars, entry_name):
    for jar in jars:
        try:
            with zipfile.ZipFile(jar) as zf:
                names = ("BOOT-INF/classes/" + entry_name, entry_name)
                matches = [i for i in zf.infolist() if i.filename in names]
                if not matches:
                    continue
                if len(matches) != 1:
                    return None
                info = matches[0]
                prefix = info.filename.removesuffix(".class") + "$"
                nested = {}
                for member in zf.infolist():
                    name = member.filename
                    if name.startswith(prefix) and name.endswith(".class") and "/" not in name[len(prefix):]:
                        key = name.rsplit("/", 1)[-1]
                        if key in nested:
                            return None
                        nested[key] = hashlib.sha256(zf.read(member)).hexdigest()
                digest = hashlib.sha256(zf.read(info)).hexdigest()
                stamp = datetime(*info.date_time, tzinfo=timezone.utc).isoformat()
                return {"status": "measured", "form": "jar-entry",
                        "jar": str(jar), "entry": info.filename, "nested": nested,
                        "sha256": digest, "sha12": digest[:12].upper(),
                        "bytes": info.file_size,
                        "mtimeUtc": stamp + " (jar-local)",
                        "mtimeNs": None}
        except (OSError, zipfile.BadZipFile):
            continue
    return None


def _kind_of(rel):
    if rel.startswith(STATIC_PREFIX):
        return "static"
    if rel.startswith(RESOURCE_PREFIX):
        return "resource"
    if rel.startswith(JAVA_PREFIX):
        return "java"
    return "other"


def _classpath_dirs(token_rows, root, suffix):
    """Repo classpath tokens ending with e.g. resources/main or classes/java/main."""
    out = []
    for row in token_rows:
        if row.get("scope") != "repo":
            continue
        if row["token"].lower().endswith(suffix):
            out.append((row["token"], root / row["token"]))
    return out


def _classpath_copy(dirs, inner_rel, compare_sha=None):
    """Hash the file the JVM actually loads from a classpath dir token."""
    for token, directory in dirs:
        path = directory / inner_rel
        if not path.is_file():
            continue
        data = path.read_bytes()
        row = {"dir": token, "sha256": hashlib.sha256(data).hexdigest(),
               "sha12": hashlib.sha256(data).hexdigest()[:12].upper()}
        if compare_sha is not None:
            row["equal"] = row["sha256"] == compare_sha
        return row
    return {"status": "absent-on-classpath", "inner": inner_rel}


def build_receipt(root, sources, port, *, host="127.0.0.1", listener_probe=None,
                  http_get=None, timeout=10):
    root = Path(root).resolve()
    listener_probe = listener_probe or default_listener_probe
    http_get = http_get or default_http_get

    probe_result = listener_probe(port)
    if isinstance(probe_result, list):
        listener_items = [item for item in probe_result if item]
    else:
        listener_items = [probe_result] if probe_result else []
    listener_raw = listener_items[0] if listener_items else None
    owner_pids = []
    for item in listener_items:
        pids = item.get("ownerPids") or []
        if not pids and item.get("pid") is not None:
            pids = [item["pid"]]
        for pid in pids:
            if pid not in owner_pids:
                owner_pids.append(pid)
    listener_count = max(len(listener_items), len(owner_pids))

    cmds = []
    if listener_raw:
        cmds.append(listener_raw.get("commandLine"))
        cmds.extend(a.get("commandLine") for a in listener_raw.get("ancestors") or [])
    tokens = []
    for cmd in cmds:
        tokens.extend(extract_path_tokens(cmd))
    origin, token_rows, jars = classify_tokens(tokens, root)
    # Do not use an ancestor's JAR or a path in an unrelated JVM option.
    args = _flat_tokens(launcher.mask(cmds[0])) if cmds and cmds[0] else []
    at = args.index("-jar") + 1 if "-jar" in args else len(args)
    target = _resolve_token(args[at], root) if at < len(args) else None
    runtime_jars = [j for j in jars if j == target and j.is_relative_to(root)]
    res_dirs = _classpath_dirs(token_rows, root, "resources/main")
    cls_dirs = _classpath_dirs(token_rows, root, "classes/java/main")
    main_class = next((m for m in (extract_main_class(c) for c in cmds) if m), None)

    listener = None
    proc_ns = None
    if listener_raw and listener_raw.get("createdAtEpochMs") is not None:
        proc_ns = int(listener_raw["createdAtEpochMs"]) * 1_000_000
    if listener_raw:
        listener = {"pid": listener_raw.get("pid"), "name": listener_raw.get("name"),
                    "createdAtUtc": _iso_from_ns(proc_ns) if proc_ns else None,
                    "createdAtEpochMs": listener_raw.get("createdAtEpochMs"),
                    "mainClass": main_class, "classpathOrigin": origin,
                    "classpathTokens": token_rows,
                    "ancestorPids": [a.get("pid") for a in listener_raw.get("ancestors") or []],
                    "listenerCount": listener_count,
                    "otherPids": [p for p in owner_pids if p != listener_raw.get("pid")]}

    get_count = 0
    rows = []
    for rel in sources:
        rel = rel.replace("\\", "/")
        kind = _kind_of(rel)
        src_path = root / rel
        stages = {}

        if src_path.is_file():
            stages["source"] = _file_stage(src_path)
        else:
            stages["source"] = {"status": "unknown", "reason": "source_absent"}

        built = {"status": "unknown", "reason": "unmapped-source-kind"}
        class_rel = None
        if kind in ("static", "resource"):
            built_path = root / "build/resources/main" / rel[len(RESOURCE_PREFIX):]
            built = _file_stage(built_path) if built_path.is_file() else \
                {"status": "unknown", "reason": "built_absent",
                 "path": ("build/resources/main/" + rel[len(RESOURCE_PREFIX):])}
            if isinstance(built, dict):
                built.setdefault("path", "build/resources/main/" + rel[len(RESOURCE_PREFIX):])
        elif kind == "java":
            class_rel = rel[len(JAVA_PREFIX):][:-len(".java")] + ".class"
            class_path = root / "build/classes/java/main" / class_rel
            entry = _jar_entry_stage(runtime_jars, class_rel) if origin == "jar" else None
            if class_path.is_file():
                built = _file_stage(class_path)
                built["form"] = "class-file"
                built["path"] = "build/classes/java/main/" + class_rel
            else:
                built = entry or {"status": "unknown", "reason": "class_or_jar_entry_absent",
                                  "path": "build/classes/java/main/" + class_rel}
            if entry:
                built["runtimeJarEntry"] = {k: entry[k] for k in
                                            ("jar", "entry", "sha256", "sha12", "mtimeUtc", "nested")}
        stages["built"] = built

        if listener is None:
            stages["running"] = {"status": "unknown", "reason": "listener_absent"}
        elif proc_ns is None:
            stages["running"] = {"status": "unknown", "reason": "creation_time_absent",
                                 "pid": listener.get("pid")}
        elif listener_count > 1:
            stages["running"] = {"status": "unknown", "reason": "multiple_listeners",
                                 "pid": listener.get("pid"),
                                 "listenerCount": listener_count,
                                 "otherPids": listener.get("otherPids")}
        elif origin == "unknown":
            stages["running"] = {"status": "unknown", "reason": "classpath_origin_unknown",
                                 "pid": listener.get("pid"), "createdAtUtc": listener["createdAtUtc"]}
        else:
            stale = (stages["built"].get("mtimeNs") is not None
                     and stages["built"]["mtimeNs"] > proc_ns)
            stages["running"] = {"status": "measured", "pid": listener["pid"],
                                 "createdAtUtc": listener["createdAtUtc"],
                                 "classpathOrigin": origin,
                                 "builtAfterProcessCreation": bool(stale)}
            if kind == "java" and cls_dirs:
                inner = rel[len(JAVA_PREFIX):][:-len(".java")] + ".class"
                stages["running"]["classpathClass"] = _classpath_copy(
                    cls_dirs, inner, stages["built"].get("sha256"))
            elif kind == "java" and origin == "jar":
                # Only a local build can independently corroborate the live archive.
                proof = {"status": "absent-on-classpath", "inner": class_rel}
                if entry and built.get("form") == "class-file":
                    nested = {p.name: _file_stage(p)["sha256"]
                              for p in class_path.parent.glob(class_path.stem + "$*.class")}
                    proof.update(status="measured", equal=(
                        entry["sha256"] == built["sha256"] and entry["nested"] == nested))
                stages["running"]["classpathClass"] = proof

        if kind == "static":
            url = "http://%s:%d/%s" % (host, port, rel[len(STATIC_PREFIX):])
            try:
                get_count += 1
                status, body = http_get(url, timeout)
                served = {"status": "measured", "url": url, "httpStatus": status,
                          "bytes": len(body)}
                if status == 200:
                    served["sha256"] = hashlib.sha256(body).hexdigest()
                    served["sha12"] = hashlib.sha256(body).hexdigest()[:12].upper()
            except Exception as failure:  # connection refused / timeout / reset
                served = {"status": "unknown", "reason": type(failure).__name__, "url": url}
            if res_dirs:
                served["classpathCopy"] = _classpath_copy(
                    res_dirs, rel[len(RESOURCE_PREFIX):], served.get("sha256"))
            stages["served"] = served
        else:
            stages["served"] = {"status": "skipped", "reason": "not-http-served"}

        rows.append({"source": rel, "kind": kind, "stages": stages,
                     "verdict": _verdict(stages, kind)})

    summary = {}
    for row in rows:
        summary[row["verdict"]] = summary.get(row["verdict"], 0) + 1
    return {"schema": "awx.runtime-source-receipt.v1", "runId": str(uuid.uuid4()),
            "generatedAtUtc": rvc.stamp(), "root": str(root), "host": host, "port": port,
            "listener": listener, "files": rows, "summary": summary,
            "calls": {"httpGet": get_count, "processQuery": 1 if listener_raw is not None or True else 0,
                      "model": 0, "paidApi": 0}}


def _verdict(stages, kind):
    src, built, running, served = (stages["source"], stages["built"],
                                   stages["running"], stages["served"])
    if (built.get("status") == "measured" and running.get("status") == "measured"
            and running.get("builtAfterProcessCreation")):
        return "STALE_RUNTIME"
    if src.get("status") == "measured" and built.get("status") == "measured":
        if kind in ("static", "resource") and src["sha256"] != built["sha256"]:
            return "STALE_BUILD"
        if kind == "java" and built.get("mtimeNs") is not None \
                and src["mtimeNs"] > built["mtimeNs"]:
            return "STALE_BUILD"
    if (served.get("status") == "measured" and built.get("status") == "measured"
            and served.get("sha256") != built.get("sha256")):
        return "SERVED_MISMATCH"
    cp_probes = (running.get("classpathClass"), served.get("classpathCopy"))
    if any(isinstance(p, dict) and p.get("equal") is False for p in cp_probes):
        return "CLASSPATH_MISMATCH"
    if any(isinstance(p, dict) and p.get("status") == "absent-on-classpath"
           for p in cp_probes):
        return "UNKNOWN"
    checked = [src, built, running] + ([served] if kind == "static" else [])
    if any(s.get("status") == "unknown" for s in checked):
        return "UNKNOWN"
    return "MATCH"


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", action="append", default=None,
                    help="repo-relative source path; repeatable")
    ap.add_argument("--port", type=int, default=18180)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--timeout", type=float, default=10)
    ap.add_argument("--output", help="write the JSON receipt here (UTF-8)")
    args = ap.parse_args(argv)

    receipt = build_receipt(Path(args.root), args.source or list(DEFAULT_SOURCES),
                            args.port, host=args.host, timeout=args.timeout)
    text = json.dumps(receipt, ensure_ascii=False, indent=2)
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    for row in receipt["files"]:
        print("%-14s %s" % (row["verdict"], row["source"]))
    print("summary=%s listener=%s" % (
        json.dumps(receipt["summary"], sort_keys=True),
        ("pid=%s origin=%s" % (receipt["listener"]["pid"], receipt["listener"]["classpathOrigin"]))
        if receipt["listener"] else "none"))
    if args.output:
        print("wrote %s" % args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
