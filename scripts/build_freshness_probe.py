#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_freshness_probe.py — 빌드 신선도 판정 (읽기 전용).

소스 최신 mtime vs 빌드 산출물(build/libs/*.jar, build/classes) 최신 mtime
vs 18180 리스너 JVM 시작 시각을 비교해 STALE_JAR / STALE_JVM / FRESH 를 출력한다.
기본 모드는 mtime/포트/프로세스 조회만 수행한다. --check-live-info는
리스너의 loopback /actuator/info에서 산출물과 다른 빌드 ID를 확인한다.

판정 우선순위:
  NO_ARTIFACT    : jar/classes 산출물이 하나도 없음
  STALE_JAR      : 소스 최신 mtime > 최신 산출물 mtime  → 재빌드 필요
  STALE_JVM      : JVM 시작 시각 < 최신 산출물 mtime    → 재시작 필요
  FRESH          : JVM >= 산출물 >= 소스
  JVM_DOWN       : 포트 리스너 없음(산출물 판정 결과를 artifactVerdict 에 별도 표기)
  INDETERMINATE  : 소스 루트 부재·조회 실패 등

exit code: 0=FRESH, 6=STALE_JAR/STALE_CLASSES, 7=STALE_JVM, 8=NO_ARTIFACT,
           9=JVM_DOWN, 2=INDETERMINATE
           10=STALE_BUILD_ID (--check-live-info)
"""
# [WHY 2026-11-10] import 비용 절감: 사용하는 함수 안에서 지연 import 한다.
# 모듈 상수와 _iso 외에는 os/sys 만 필요하다.
import os
import sys

# [WHY 2026-11-09] cp949 콘솔에서 판정 출력이 UnicodeEncodeError로 죽지 않게
# stdout/stderr을 UTF-8 replace로 고정한다.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

DEFAULT_SRC_ROOTS = ("src/main", "main/java", "main/resources")
SKIP_DIR_NAMES = {".git", "build", "node_modules", ".gradle"}
EXIT_BY_VERDICT = {
    "FRESH": 0,
    "STALE_JAR": 6,
    "STALE_CLASSES": 6,
    "STALE_JVM": 7,
    "NO_ARTIFACT": 8,
    "JVM_DOWN": 9,
    "STALE_BUILD_ID": 10,
    "INDETERMINATE": 2,
}
IDENTITY_KEYS = ("awx.build.id", "git.commit.id.abbrev")
METADATA_LIMIT = 64 * 1024


def _iso(ts_epoch):
    import datetime
    if ts_epoch is None:
        return None
    return datetime.datetime.fromtimestamp(
        ts_epoch, datetime.timezone.utc
    ).isoformat()


def newest_mtime(root):
    """루트 아래 최신 파일 mtime과 그 경로를 반환. 없으면 (None, None)."""
    best = None
    best_path = None
    count = 0
    if not os.path.isdir(root):
        return None, None, 0
    # os.walk(followlinks=False) 와 같은 의미: 심볼릭 링크 디렉터리는
    # 나열하되 내려가지 않는다. entry.stat() 은 링크를 따라가 getmtime 과
    # 같은 대상을 보되 디렉터리 열람에서 얻은 속성을 재사용한다.
    stack = [root]
    while stack:
        try:
            entries = os.scandir(stack.pop())
        except OSError:
            continue
        with entries:
            for entry in entries:
                try:
                    if entry.is_dir():
                        if entry.name in SKIP_DIR_NAMES \
                                or entry.is_symlink():
                            continue
                        stack.append(entry.path)
                        continue
                    m = entry.stat().st_mtime
                except OSError:
                    continue
                count += 1
                if best is None or m > best:
                    best = m
                    best_path = entry.path
    return best, best_path, count


def scan_sources(root, src_roots):
    """존재하는 소스 루트들을 스캔해 통합 최신 mtime을 반환."""
    per_root = []
    best = None
    best_path = None
    for rel in src_roots:
        m, p, c = newest_mtime(os.path.join(root, rel))
        per_root.append(
            {"root": rel, "exists": m is not None, "fileCount": c,
             "newestMtimeUtc": _iso(m), "newestFile": p}
        )
        if m is not None and (best is None or m > best):
            best, best_path = m, p
    return best, best_path, per_root


def _tree_files(root, skip_dirs=()):
    """Yield regular files without crossing reparse points."""
    import stat

    for entry in root.iterdir():
        info = entry.lstat()
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            continue
        if stat.S_ISDIR(info.st_mode) and entry.name not in skip_dirs:
            yield from _tree_files(entry, skip_dirs)
        elif stat.S_ISREG(info.st_mode):
            yield entry


def _file_sha256(path):
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as content:
        for chunk in iter(lambda: content.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stable_metadata(content):
    """Exclude generated timestamp fields and Java Properties.store comments."""
    import re

    volatile = re.compile(
        rb"\s*(?:[#!]|(?:(?:awx\.)?build\.time|git\.(?:build|commit)\.time|"
        rb"awx\.build\.id|bootBuildInfo\.time|(?:[\w.-]+\.)?timestamp)(?:\s|[=:]|$))")
    return b"\n".join(line for line in content.splitlines() if not volatile.match(line))


def _hash_tree(root, paths, normalize_metadata=False):
    import hashlib

    digest = hashlib.sha256()
    ignored = 0
    for path in sorted(paths, key=lambda path: path.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix()
        if normalize_metadata and path.name in {"bootBuildInfo", "git.properties", "build-info.properties"}:
            content = path.read_bytes()
            stable = _stable_metadata(content)
            ignored += stable != b"\n".join(content.splitlines())
            file_hash = hashlib.sha256(stable).hexdigest()
        else:
            file_hash = _file_sha256(path)
        digest.update(relative.encode("utf-8", errors="surrogateescape") + b"\0")
        digest.update(bytes.fromhex(file_hash))
    return {"fingerprint": digest.hexdigest(), "fileCount": len(paths), "ignoredVolatileCount": ignored}


def compute_input_fingerprint(root, src_roots=DEFAULT_SRC_ROOTS,
                              config_files=("build.gradle.kts", "settings.gradle.kts", "gradle.properties")):
    """Hash repo-relative source and Gradle input paths and contents, independent of mtime."""
    from pathlib import Path

    root = Path(root).resolve()
    paths = set()
    for entries, directories in ((src_roots, True), (config_files, False)):
        for name in entries:
            path = (root / name).resolve()
            if not path.is_relative_to(root) or SKIP_DIR_NAMES.intersection(path.relative_to(root).parts):
                continue
            if directories and path.is_dir():
                paths.update(_tree_files(path, SKIP_DIR_NAMES))
            elif not directories and path.is_file():
                paths.add(path)
    return _hash_tree(root, paths, normalize_metadata=True)


def jar_artifacts(build_dir):
    jars = []
    try:
        with os.scandir(os.path.join(build_dir, "libs")) as entries:
            for entry in sorted(entries, key=lambda item: item.name):
                if not entry.name.lower().endswith(".jar"):
                    continue
                try:
                    if entry.is_file():
                        mtime = entry.stat().st_mtime
                        jars.append({"path": entry.path, "mtimeUtc": _iso(mtime), "mtime": mtime})
                except OSError:
                    continue
    except OSError:
        pass
    return jars


def child_directories(parent, prefix=""):
    directories = []
    try:
        with os.scandir(parent) as entries:
            for entry in entries:
                try:
                    if entry.name.startswith(prefix) and entry.is_dir(follow_symlinks=False):
                        directories.append(entry.path)
                except OSError:
                    continue
    except OSError:
        pass
    return sorted(directories)


def _property_identity(content):
    import re

    values = {}
    if len(content) <= METADATA_LIMIT:
        for line in content.decode("utf-8-sig", errors="replace").splitlines():
            match = re.match(r"\s*([^\s=:]+)\s*[:=]?\s*(\S.*)$", line)
            if match:
                key = match[1].removeprefix("build.")
                value = match[2].strip()
                if key in IDENTITY_KEYS and value and value != "unknown":
                    values[key] = value
    return values


def read_jar_identity(jar):
    """Read only the identity keys from a JAR path or binary stream."""
    import zipfile

    try:
        with zipfile.ZipFile(jar) as bundle:
            identity = {}
            for prefix in ("BOOT-INF/classes/", ""):
                for name in ("git.properties", "META-INF/build-info.properties"):
                    try:
                        with bundle.open(prefix + name) as metadata:
                            values = _property_identity(metadata.read(METADATA_LIMIT + 1))
                    except KeyError:
                        continue
                    # The runtime's AwxBuildTag reads git.properties first.
                    for key, value in values.items():
                        identity.setdefault(key, value)
            return identity
    except (OSError, ValueError, EOFError, RuntimeError, zipfile.BadZipFile):
        return {}


def scan_artifacts(root, build_dirs=None, artifact_kind="auto"):
    """Compare JAR and class mtimes; discover split outputs if the default JAR is missing."""
    default = os.path.join(root, "build")
    if build_dirs:
        directories = list(dict.fromkeys(os.path.abspath(os.path.join(root, path)) for path in build_dirs))
        jars = [jar for directory in directories for jar in jar_artifacts(directory)]
    else:
        directories = [default]
        jars = jar_artifacts(default)
        default_has_jar = bool(jars)
        if not default_has_jar or artifact_kind == "classes":
            discovered = [path for path in child_directories(root, "build") if path != default]
            discovered.extend(child_directories(default))
            for directory in discovered:
                split_jars = jar_artifacts(directory)
                if split_jars or os.path.isdir(os.path.join(directory, "classes")):
                    directories.append(directory)
                    if not default_has_jar:
                        jars.extend(split_jars)
    newest_jar = max(jars, key=lambda j: j["mtime"]) if jars else None
    cm, cp, cc = None, None, 0
    class_build_dir = None
    for directory in directories:
        mtime, path, count = newest_mtime(os.path.join(directory, "classes"))
        cc += count
        if mtime is not None and (cm is None or mtime > cm):
            cm, cp, class_build_dir = mtime, path, directory
    jm = newest_jar["mtime"] if newest_jar else None
    mtimes = {"jar": jm, "classes": cm}
    if artifact_kind == "auto":
        art_best = max((mtime for mtime in mtimes.values() if mtime is not None), default=None)
    else:
        art_best = mtimes[artifact_kind]
    identity_kind = ("jar" if newest_jar else "classes") if artifact_kind == "auto" else artifact_kind
    identity = {"path": None, **dict.fromkeys(IDENTITY_KEYS)}
    artifact_path = None
    if identity_kind == "jar" and newest_jar:
        artifact_path = newest_jar["path"]
        identity.update(path=newest_jar["path"], **read_jar_identity(newest_jar["path"]))
    elif identity_kind == "classes" and class_build_dir:
        artifact_path = os.path.join(class_build_dir, "classes")
        metadata_path = os.path.join(class_build_dir, "generated", "awx-buildinfo", "git.properties")
        try:
            with open(metadata_path, "rb") as metadata:
                identity.update(path=metadata_path, **_property_identity(metadata.read(METADATA_LIMIT + 1)))
        except OSError:
            pass
    for j in jars:
        j.pop("mtime", None)
    return art_best, {
        "jars": jars,
        "classesDir": {"exists": cm is not None, "fileCount": cc,
                       "newestMtimeUtc": _iso(cm), "newestFile": cp},
        "artifactIdentity": identity,
        "mtimes": mtimes,
        "identityKind": identity_kind,
        "artifactPath": artifact_path,
    }


def read_live_build_id(port):
    """Return the build ID from a bounded, proxy-free loopback request."""
    import http.client
    import json
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open("http://127.0.0.1:%d/actuator/info" % port, timeout=3) as response:
            content = response.read(METADATA_LIMIT + 1)
        if len(content) > METADATA_LIMIT:
            return None
        info = json.loads(content)
    except (OSError, ValueError, http.client.HTTPException):
        return None
    if not isinstance(info, dict):
        return None
    value = info.get("awx.build.id")
    awx = info.get("awx")
    if isinstance(awx, dict):
        value = awx.get("buildId", value)
        if not value and isinstance(awx.get("build"), dict):
            value = awx["build"].get("id")
    return value.strip() if isinstance(value, str) and value.strip() not in ("", "unknown") else None


def listening_pids(port):
    """netstat -ano 에서 :port LISTENING PID 집합. 조회만 수행."""
    import subprocess
    try:
        out = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True,
            timeout=30,
        ).stdout
    except Exception:
        return []
    pids = []
    suffix = ":%d" % port
    for line in out.splitlines():
        parts = line.split()
        # TCP  <local>  <foreign>  LISTENING  <pid>
        if len(parts) >= 5 and parts[3] == "LISTENING" \
                and parts[1].endswith(suffix):
            try:
                pid = int(parts[4])
            except ValueError:
                continue
            if pid not in pids:
                pids.append(pid)
    return pids


def process_start(pid):
    """CIM CreationDate → (이름, epoch 초). 실패 시 (None, None)."""
    import datetime
    import re
    import subprocess
    ps = (
        "$p = Get-CimInstance Win32_Process -Filter 'ProcessId=%d';"
        "if ($p) { '{0}|{1}' -f $p.Name,"
        " $p.CreationDate.ToUniversalTime().ToString('o') }" % pid
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()
    except Exception:
        return None, None
    if "|" not in out:
        return None, None
    name, _, ts = out.partition("|")
    m = re.match(
        r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?", ts.strip())
    if not m:
        return name, None
    dt = datetime.datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S")
    frac = m.group(2) or ""
    micros = int(float("0" + frac) * 1_000_000) if frac else 0
    dt = dt.replace(microsecond=micros, tzinfo=datetime.timezone.utc)
    return name, dt.timestamp()


def _read_fingerprint_cache(path):
    import json
    import re

    try:
        with open(path, "rb") as cache:
            content = cache.read(METADATA_LIMIT + 1)
        entry = json.loads(content) if len(content) <= METADATA_LIMIT else None
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(entry, dict) or not isinstance(entry.get("recordedAtUtc"), str):
        return {}
    for key in ("fingerprint", "artifactSha256"):
        value = entry.get(key)
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
            return {}
    return entry


def _write_fingerprint_cache(path, entry):
    import json
    import tempfile

    temporary = None
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False,
                                         dir=os.path.dirname(path)) as output:
            temporary = output.name
            json.dump(entry, output)
        os.replace(temporary, path)
        temporary = None
    except OSError:
        return False
    finally:
        if temporary:
            try:
                os.unlink(temporary)
            except OSError:
                pass
    return True


def _artifact_reuse(root, src_roots, cache_path, artifact_path):
    from pathlib import Path

    result = {"fingerprint": None, "cachedFingerprint": None, "artifactSha256": None,
              "cachedArtifactSha256": None, "reuseAllowed": False, "reason": "cache-disabled"}
    if not cache_path:
        return result
    cache = _read_fingerprint_cache(cache_path)
    result.update(cachedFingerprint=cache.get("fingerprint"), cachedArtifactSha256=cache.get("artifactSha256"))
    try:
        inputs = compute_input_fingerprint(root, src_roots)
        if inputs["fileCount"]:
            result["fingerprint"] = inputs["fingerprint"]
        if artifact_path:
            artifact = Path(artifact_path)
            if artifact.is_dir():
                files = set(_tree_files(artifact))
                if files:
                    result["artifactSha256"] = _hash_tree(artifact, files)["fingerprint"]
            else:
                result["artifactSha256"] = _file_sha256(artifact)
    except (OSError, RuntimeError):
        return dict(result, reason="hash-unavailable")
    if not result["fingerprint"]:
        result["reason"] = "no-inputs"
    elif not result["artifactSha256"]:
        result["reason"] = "no-artifact-hash"
    elif not cache:
        result["reason"] = "cache-missing-or-invalid"
    elif result["fingerprint"] != result["cachedFingerprint"]:
        result["reason"] = "fingerprint-mismatch"
    elif result["artifactSha256"] != result["cachedArtifactSha256"]:
        result["reason"] = "artifact-hash-mismatch"
    else:
        result.update(reuseAllowed=True, reason="verified-cache-match")
    return result


def _artifact_verdict(source_mtime, artifact_mtime, label):
    if artifact_mtime is None:
        return "NO_" + label
    return "FRESH" if source_mtime is not None and source_mtime <= artifact_mtime else "STALE_" + label


def main():
    import argparse
    import datetime
    import json
    ap = argparse.ArgumentParser(description="demo-1 build freshness probe (read-only)")
    ap.add_argument("--root", default=".", help="프로젝트 루트")
    ap.add_argument("--port", type=int, default=18180, help="JVM 리스너 포트")
    ap.add_argument("--src-root", action="append", default=None,
                    help="소스 루트(반복 지정, 기본: src/main main/java main/resources)")
    ap.add_argument("--build-dir", action="append",
                    help="빌드 출력 디렉터리 (반복 지정, 상대 경로는 --root 기준)")
    ap.add_argument("--artifact-kind", choices=("auto", "jar", "classes"), default="auto",
                    help="artifact used for freshness (default: newest JAR or classes)")
    ap.add_argument("--fingerprint-cache", help="verified reuse cache path, relative to --root")
    ap.add_argument("--record-verified-fingerprint", action="store_true",
                    help="record the current input and artifact hashes after a FRESH verdict")
    ap.add_argument("--check-live-info", action="store_true",
                    help="리스너의 loopback /actuator/info 빌드 ID 비교")
    ap.add_argument("--json", action="store_true", help="JSON만 출력")
    ap.add_argument("--warn-only", "--exit-zero", dest="warn_only",
                    action="store_true",
                    help="판정과 무관하게 exit 0 반환 (비차단 경고 모드)")
    args = ap.parse_args()
    if args.record_verified_fingerprint and not args.fingerprint_cache:
        ap.error("--record-verified-fingerprint requires --fingerprint-cache")

    root = os.path.abspath(args.root)
    src_roots = args.src_root or list(DEFAULT_SRC_ROOTS)

    src_best, src_best_path, per_root = scan_sources(root, src_roots)
    art_best, art_info = scan_artifacts(root, args.build_dir, args.artifact_kind)
    artifact_identity = art_info.pop("artifactIdentity")
    mtimes = art_info.pop("mtimes")
    identity_kind = art_info.pop("identityKind")
    artifact_path = art_info.pop("artifactPath")
    jar_verdict = _artifact_verdict(src_best, mtimes["jar"], "JAR")
    classes_verdict = _artifact_verdict(src_best, mtimes["classes"], "CLASSES")
    pids = listening_pids(args.port)

    jvm = {"port": args.port, "listeningPids": pids, "pid": None,
           "processName": None, "startTimeUtc": None, "startEpoch": None}
    for pid in pids:
        name, ts = process_start(pid)
        jvm["pid"], jvm["processName"], jvm["startEpoch"] = pid, name, ts
        jvm["startTimeUtc"] = _iso(ts)
        if name and "java" in name.lower():
            break  # java 계열 우선

    # 판정
    artifact_verdict = None
    verdict = "INDETERMINATE"
    reason = ""
    if src_best is None:
        reason = "no source files found under %s" % ", ".join(src_roots)
    elif art_best is None:
        verdict = "NO_ARTIFACT"
        reason = {
            "auto": "no build/libs jar and no build/classes output",
            "jar": "no build/libs jar output",
            "classes": "no build/classes output",
        }[args.artifact_kind]
    else:
        stale_verdict = "STALE_CLASSES" if args.artifact_kind == "classes" else "STALE_JAR"
        artifact_verdict = stale_verdict if src_best > art_best else "FRESH"
        if artifact_verdict != "FRESH":
            verdict = artifact_verdict
            reason = "source newest (%s) > artifact newest (%s)" % (
                _iso(src_best), _iso(art_best))
        elif not pids or jvm["startEpoch"] is None:
            verdict = "JVM_DOWN" if not pids else "INDETERMINATE"
            reason = ("no listener on port %d" % args.port) if not pids \
                else "listener found but process start time unavailable"
        elif jvm["startEpoch"] < art_best:
            verdict = "STALE_JVM"
            reason = "jvm start (%s) < artifact newest (%s)" % (
                jvm["startTimeUtc"], _iso(art_best))
        else:
            verdict = "FRESH"
            reason = "jvm >= artifact >= source"

    if args.check_live_info and pids:
        live_build_id = read_live_build_id(args.port)
        jvm["buildId"] = live_build_id
        artifact_build_id = artifact_identity["awx.build.id"]
        if (artifact_build_id and live_build_id and artifact_build_id != live_build_id
                and (args.artifact_kind == "auto" or verdict not in {"STALE_JAR", "STALE_CLASSES"})):
            verdict = "STALE_BUILD_ID"
            reason = "live awx.build.id differs from artifact awx.build.id"

    now = _iso(datetime.datetime.now(datetime.timezone.utc).timestamp())
    cache_path = os.path.abspath(os.path.join(root, args.fingerprint_cache)) if args.fingerprint_cache else None
    reuse = _artifact_reuse(root, src_roots, cache_path, artifact_path)
    identity_verdict = jar_verdict if identity_kind == "jar" else classes_verdict
    if (args.record_verified_fingerprint and verdict == identity_verdict == "FRESH"
            and reuse["fingerprint"] and reuse["artifactSha256"]):
        if not _write_fingerprint_cache(cache_path, {
            "fingerprint": reuse["fingerprint"],
            "artifactSha256": reuse["artifactSha256"],
            "awxBuildId": artifact_identity["awx.build.id"],
            "recordedAtUtc": now,
        }):
            reuse["reason"] = "cache-write-failed"

    result = {
        "schema": "awx.build-freshness-probe.v1",
        "schemaVersion": "awx.build-freshness-probe.v1",
        "probedAtUtc": now,
        "root": root,
        "verdict": verdict,
        "artifactVerdict": artifact_verdict,
        "jarVerdict": jar_verdict,
        "classesVerdict": classes_verdict,
        "freshnessPassed": verdict == "FRESH",
        "artifactReuse": reuse,
        "reason": reason,
        "sourceNewest": _iso(src_best),
        "artifactNewest": _iso(art_best),
        "artifactIdentity": artifact_identity,
        "jvmPid": jvm["pid"],
        "warnOnly": bool(args.warn_only),
        "source": {"newestMtimeUtc": _iso(src_best),
                   "newestFile": src_best_path, "roots": per_root},
        "artifacts": {"newestMtimeUtc": _iso(art_best), **art_info},
        "jvm": {k: v for k, v in jvm.items() if k != "startEpoch"},
        "exitCode": EXIT_BY_VERDICT[verdict],
    }

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("VERDICT: %s" % verdict)
        print("reason : %s" % reason)
        print("source newest : %s  %s" % (_iso(src_best), src_best_path))
        print("artifact newest: %s" % _iso(art_best))
        print("jvm    : pid=%s name=%s start=%s" % (
            jvm["pid"], jvm["processName"], jvm["startTimeUtc"]))
    sys.exit(0 if args.warn_only else EXIT_BY_VERDICT[verdict])


if __name__ == "__main__":
    main()
