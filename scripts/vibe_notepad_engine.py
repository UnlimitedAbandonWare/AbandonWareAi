#!/usr/bin/env python3
"""vibe_notepad_engine.py - 메모장(MD/TXT) 플랫파일 미러 for the lmsdb store.

목적: H2(lmsdb.mv.db)는 Start-RAG 구동 중 락이 걸려 SQL/JDBC 없이 못 읽는다.
이 엔진은 DB 상태를 사람이 메모장으로 0.1초에 열어 보고 고칠 수 있는
var/vibe-notepad/ 아래 플랫파일로 내보내고(export), 메모장 편집분을 다시
SQL로 되돌려(apply) 놓는다. diff/status는 언제나 오프라인에서 동작한다.

Files (store dir = var/vibe-notepad/, --store 로 변경 가능):
    LENS_SETTINGS.md   nova_focus_profile channel='LENS_SETTINGS' 행의
                       settings_json 을 ```json 블록으로 렌더 (편집 -> apply)
    NOVA_FOCUS.md      nova_focus_profile 전체 행 (test-* 제외, 편집 -> apply)
    CHAT_CONFIG.txt    counts/health 요약 key=value (파생 뷰, apply 대상 아님)
    .export-manifest.json  파일별 sha256/source/시각 (diff 기준선)

Commands:
    export [--store DIR]            DB -> 메모장 플랫파일 (+ manifest)
    status [--store DIR]            파일 존재/크기/sha/나이 JSON
    diff [--store DIR]              메모장 파일이 export 이후 손으로
                                    바뀌었는지 + DB 최신값과 다른지 비교
    apply [--store DIR] [--i-mean-it]
                                    메모장 -> UPDATE SQL 생성(기본 dry-run).
                                    --i-mean-it 이면 db_agent.py apply 에 위임.

exit codes: 0 ok | 2 bad args | 3 source-unavailable(diff 비교 불가) | 5 실패.
stdout 은 한 줄 JSON (--pretty 로 들여쓰기). 비밀값 없음 - settings_json 만
다루고 password/token 계열은 원래 테이블에 없다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STORE = ROOT / "var" / "vibe-notepad"
MANIFEST_NAME = ".export-manifest.json"
DB_AGENT = ROOT / "scripts" / "db_agent.py"
PRESET_TIMEOUT = 120

# 섹션 레지스트리: 파일명 -> 읽어올 db_agent preset / 렌더 종류 / apply 대상 여부
SECTIONS = [
    {"file": "LENS_SETTINGS.md", "kind": "profiles-md",
     "presets": ("lens-settings",), "applies": True,
     "title": "LENS_SETTINGS"},
    {"file": "NOVA_FOCUS.md", "kind": "profiles-md",
     "presets": ("nova-focus",), "applies": True,
     "title": "NOVA_FOCUS"},
    {"file": "CHAT_CONFIG.txt", "kind": "kv-txt",
     "presets": ("counts",), "applies": False,
     "title": "CHAT_CONFIG"},
]


# ------------------------------------------------------------ DB fetch lane

# 프로파일 프리셋과 같은 SELECT 를 query --via file --vibe(사본 스냅샷,
# CSVWRITE UTF-8)로 읽는다 - live-http 레인의 한글 디코드 손상을 피하고
# settings_json 전체를 얻어 apply 가 무손실이 되게 한다.
PROFILE_SQL = {
    "lens-settings":
        "SELECT channel, owner_key, settings_version, settings_json "
        "FROM nova_focus_profile WHERE channel = 'LENS_SETTINGS' "
        "ORDER BY channel",
    "nova-focus":
        "SELECT channel, owner_key, settings_version, settings_json "
        "FROM nova_focus_profile WHERE channel NOT LIKE 'test-%' "
        "ORDER BY channel",
}


def _run_db_agent(argv_tail: list) -> dict | None:
    """db_agent 서브프로세스 -> 첫 번째 JSON 라인 payload or None."""
    argv = [sys.executable, "-B", str(DB_AGENT)] + argv_tail
    # 자식 stdout 이 파이프로 잡히면 cp949 로 떨어져 한글이 깨진다 - UTF-8 고정
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=PRESET_TIMEOUT,
                              cwd=str(ROOT), env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = (proc.stdout or b"").decode("utf-8", "replace")
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict) and payload.get("ok"):
                return payload
    return None


def _query_profiles(preset: str) -> dict | None:
    """query --via file --vibe 사본 스냅샷 -> preset 형태의 payload or None."""
    sql = PROFILE_SQL.get(preset)
    if not sql:
        return None
    payload = _run_db_agent(["query", "--sql", sql, "--via", "file",
                             "--vibe", "--max-rows", "500", "--no-save"])
    if not payload or payload.get("cmd") != "query":
        return None
    cols = [str(c).lower() for c in (payload.get("columns") or [])]
    profiles = []
    for row in payload.get("rows") or []:
        rec = {c: v for c, v in zip(cols, row)}
        try:
            sj = json.loads(rec.get("settings_json") or "{}")
        except (json.JSONDecodeError, TypeError):
            sj = {"_parseError": "not-json"}
        profiles.append({
            "channel": rec.get("channel"),
            "owner12": (str(rec.get("owner_key"))[:12]
                        if rec.get("owner_key") else None),
            "settingsVersion": rec.get("settings_version"),
            "settings": sj})
    return {"via": "file-vibe", "profiles": profiles}


def db_preset_fetcher(preset: str) -> dict | None:
    """db_agent 경유 preset 데이터 -> payload or None.

    프로파일 프리셋은 file-vibe 사본 스냅샷을 먼저 쓰고(무손실+깨짐 없음),
    안 되면 preset 자동 레인(live-http 폴백 포함)으로 내려간다. live 경로로
    얻은 nova-focus 행은 추출 필드만 있어 부분이므로 _partial 로 표시해
    apply 가 건너뛰게 한다."""
    snap = _query_profiles(preset)
    if snap is not None:
        return snap
    payload = _run_db_agent(["preset", preset, "--no-save"])
    if payload is None:
        return None
    if preset == "nova-focus":
        for p in payload.get("profiles") or []:
            p["_partial"] = True
    return payload


def default_fetcher(preset: str) -> dict | None:
    return db_preset_fetcher(preset)


# ------------------------------------------------------------ render / parse

def _iso(now: float | None = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now or time.time()))


def render_profiles_md(title: str, preset: str, via: str,
                       profiles: list, exported_at: str) -> str:
    """프로파일 행 목록 -> 메모장용 Markdown. ```json 블록만 편집하면 된다."""
    lines = [
        f"# vibe-notepad: {title}",
        f"# source: db preset {preset} (via {via or 'unknown'})",
        f"# exported: {exported_at}",
        "# edit: 아래 ```json 블록의 값만 고친 뒤 "
        "`python -B scripts/vibe_notepad_engine.py apply` 실행",
        "",
    ]
    for p in profiles or []:
        ch = p.get("channel") or "UNKNOWN"
        partial = " partial=true" if p.get("_partial") else ""
        meta = (f"## channel={ch} owner12={p.get('owner12') or '-'} "
                f"settingsVersion={p.get('settingsVersion')}{partial}")
        lines += [meta, "", "```json"]
        body = p.get("settings")
        if body is None:
            body = p.get("lensSettings")
        if body is None:
            body = {"enabled": p.get("enabled"),
                    "answerSelection": p.get("answerSelection")}
        lines.append(json.dumps(body, ensure_ascii=False, indent=2,
                                sort_keys=True))
        lines += ["```", ""]
    if not profiles:
        lines += ["_no rows_", ""]
    return "\n".join(lines)


_PROF_HEAD_RE = re.compile(r"^##\s+channel=(\S+)(.*)$")
_META_KV_RE = re.compile(r"(\w+)=([^\s]+)")


def parse_profiles_md(text: str) -> list:
    """render_profiles_md 산출물 -> [{channel, owner12, settingsVersion,
    settings}] 목록. 손 편집된 json 도 그대로 읽는다(깨진 블록은 건너뜀)."""
    out = []
    channel, meta, in_json, buf = None, {}, False, []

    def flush():
        nonlocal buf
        if channel is None:
            buf = []
            return
        raw = "\n".join(buf).strip()
        settings = None
        if raw:
            try:
                settings = json.loads(raw)
            except json.JSONDecodeError:
                settings = {"_parseError": "not-json", "_raw": raw[:120]}
        out.append({"channel": channel, "owner12": meta.get("owner12"),
                    "settingsVersion": _to_int(meta.get("settingsVersion")),
                    "partial": meta.get("partial") == "true",
                    "settings": settings})
        buf = []

    for line in (text or "").splitlines():
        m = _PROF_HEAD_RE.match(line)
        if m:
            flush()
            channel = m.group(1)
            meta = {k: v for k, v in _META_KV_RE.findall(m.group(2) or "")}
            in_json = False
            continue
        if line.strip().startswith("```json"):
            in_json, buf = True, []
            continue
        if in_json and line.strip().startswith("```"):
            in_json = False
            continue
        if in_json:
            buf.append(line)
    flush()
    return out


def _to_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return v


def render_kv_txt(title: str, pairs: list, exported_at: str,
                  note: str | None = None) -> str:
    """[(k, v)] -> key = value 플랫 텍스트. 파생 뷰 표기 포함."""
    lines = [
        f"# vibe-notepad: {title}",
        f"# exported: {exported_at}",
        f"# {note or 'derived view - edits are NOT applied back to the DB'}",
        "",
    ]
    for k, v in pairs:
        lines.append(f"{k} = {_kv_val(v)}")
    lines.append("")
    return "\n".join(lines)


def _kv_val(v) -> str:
    if v is None:
        return "-"
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def parse_kv_txt(text: str) -> dict:
    out = {}
    for line in (text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, _, v = s.partition("=")
        out[k.strip()] = v.strip()
    return out


def render_skeleton(title: str, kind: str, exported_at: str) -> str:
    """DB를 못 읽을 때의 스켈레톤 - 파일은 항상 생겨야 메모장 워크플로가 산다."""
    head = [f"# vibe-notepad: {title}",
            f"# exported: {exported_at}",
            "# status: source-unavailable (DB preset unreachable; "
            "re-run export when the server answers)", ""]
    if kind == "profiles-md":
        head += ["_no rows - source unavailable_", ""]
    else:
        head += ["# key = value pairs appear here after a live export", ""]
    return "\n".join(head)


# ------------------------------------------------------------ file helpers

def _sha256(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _store(store_dir) -> Path:
    p = Path(store_dir) if store_dir else DEFAULT_STORE
    if not p.is_absolute():
        p = ROOT / p
    return p


def _load_manifest(store: Path) -> dict:
    p = store / MANIFEST_NAME
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"files": {}}


def _save_manifest(store: Path, manifest: dict) -> None:
    (store / MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")


def _section_text(sec: dict, fetcher, exported_at: str) -> tuple[str, str]:
    """섹션 하나를 렌더 -> (text, source). source: db | skeleton."""
    payloads = {}
    for preset in sec["presets"]:
        data = fetcher(preset) if fetcher else None
        if data is None:
            return render_skeleton(sec["title"], sec["kind"], exported_at), \
                "skeleton"
        payloads[preset] = data
    if sec["kind"] == "profiles-md":
        payload = payloads[sec["presets"][0]]
        return render_profiles_md(sec["title"], sec["presets"][0],
                                  payload.get("via"),
                                  payload.get("profiles") or [],
                                  exported_at), "db"
    # kv-txt: counts 요약을 key=value 로 푼다
    counts = payloads.get("counts") or {}
    pairs = [("db.tables", counts.get("tableCount"))]
    for t in counts.get("tables") or []:
        pairs.append((f"table.{t.get('name')}.rows", t.get("rowCount")))
    return render_kv_txt(sec["title"], pairs, exported_at), "db"


# ------------------------------------------------------------ commands

def export(store_dir=None, fetcher=None, source: str = "auto") -> dict:
    """DB -> 플랫파일. fetcher=None 이면 실제 db_agent 프리셋 레인."""
    store = _store(store_dir)
    fetch = fetcher or default_fetcher
    exported_at = _iso()
    store.mkdir(parents=True, exist_ok=True)
    files, degraded = [], False
    manifest = _load_manifest(store)
    for sec in SECTIONS:
        text, src = _section_text(sec, fetch, exported_at)
        if src == "skeleton":
            degraded = True
            existing = store / sec["file"]
            if existing.is_file():
                # 실데이터 파일이 이미 있으면 스켈레톤으로 덮지 않는다
                text = existing.read_text(encoding="utf-8")
                src = "kept-existing"
        dest = store / sec["file"]
        dest.write_text(text, encoding="utf-8")
        files.append({"file": sec["file"], "source": src,
                      "bytes": dest.stat().st_size,
                      "sha256": _sha256(text)})
        manifest["files"][sec["file"]] = {
            "sha256": _sha256(text), "source": src,
            "exportedAt": exported_at, "applies": sec["applies"]}
    manifest["exportedAt"] = exported_at
    _save_manifest(store, manifest)
    return {"cmd": "export", "store": _rel(store), "degraded": degraded,
            "files": files, "exitCode": 0}


def status(store_dir=None) -> dict:
    store = _store(store_dir)
    manifest = _load_manifest(store)
    now = time.time()
    files = []
    for sec in SECTIONS:
        p = store / sec["file"]
        entry = {"file": sec["file"], "present": p.is_file()}
        if p.is_file():
            text = p.read_text(encoding="utf-8")
            entry.update({"bytes": p.stat().st_size,
                          "sha256": _sha256(text),
                          "ageSec": max(0, int(now - p.stat().st_mtime))})
        m = manifest.get("files", {}).get(sec["file"]) or {}
        entry["manifestSource"] = m.get("source")
        entry["applies"] = sec["applies"]
        files.append(entry)
    return {"cmd": "status", "store": _rel(store), "files": files,
            "exitCode": 0}


def diff(store_dir=None, fetcher=None) -> dict:
    """export 기준선(manifest sha) 대비 손편집 여부 + 가능하면 DB 최신값과 비교."""
    store = _store(store_dir)
    manifest = _load_manifest(store)
    fetch = fetcher or default_fetcher
    exported_at = _iso()
    files, compared = [], 0
    for sec in SECTIONS:
        p = store / sec["file"]
        entry = {"file": sec["file"], "present": p.is_file()}
        m = manifest.get("files", {}).get(sec["file"]) or {}
        if not p.is_file():
            entry["state"] = "missing"
        else:
            cur = _sha256(p.read_text(encoding="utf-8"))
            base = m.get("sha256")
            entry["state"] = ("unchanged" if base == cur
                              else "modified-since-export")
            # 가능하면 DB 최신 렌더와 의미 비교 (시각 줄 제외한 파싱 비교)
            if fetch:
                try:
                    fresh, fsrc = _section_text(sec, fetch, exported_at)
                except Exception:
                    fresh, fsrc = None, "error"
                if fresh is not None and fsrc == "db":
                    compared += 1
                    cur_text = p.read_text(encoding="utf-8")
                    entry["matchesDb"] = _semantic_eq(
                        sec["kind"], cur_text, fresh)
                else:
                    entry["matchesDb"] = None
        files.append(entry)
    code = 0 if any(f.get("state") for f in files) else 3
    return {"cmd": "diff", "store": _rel(store), "dbCompared": compared,
            "files": files, "exitCode": code}


def _semantic_eq(kind: str, a: str, b: str) -> bool:
    """내보내기 시각/주석이 달라도 내용이 같으면 True."""
    if kind == "profiles-md":
        return _norm_profiles(a) == _norm_profiles(b)
    return parse_kv_txt(a) == parse_kv_txt(b)


def _norm_profiles(text: str):
    rows = parse_profiles_md(text)
    for r in rows:
        r.pop("owner12", None)
    return rows


def settings_update_sql(channel: str, settings: dict) -> str:
    """프로파일 한 행 -> UPDATE 문 (json 은 compact, 작은따옴표 이스케이프)."""
    js = json.dumps(settings, ensure_ascii=False, separators=(",", ":"),
                    sort_keys=True)
    js = js.replace("'", "''")
    ch = (channel or "").replace("'", "''")
    return ("UPDATE nova_focus_profile SET settings_json = '" + js +
            "', settings_version = settings_version + 1 WHERE channel = '" +
            ch + "';")


def apply(store_dir=None, i_mean_it: bool = False) -> dict:
    """메모장 편집분 -> UPDATE SQL 파일. --i-mean-it 이면 db_agent apply 위임."""
    store = _store(store_dir)
    exported_at = _iso()
    statements, skipped = [], []
    for sec in SECTIONS:
        if not sec["applies"]:
            skipped.append(sec["file"])
            continue
        p = store / sec["file"]
        if not p.is_file():
            continue
        for row in parse_profiles_md(p.read_text(encoding="utf-8")):
            st = row.get("settings")
            tag = f"{sec['file']}:{row.get('channel')}"
            if row.get("partial"):
                # live-http 추출 필드만 있는 부분 export - 덮어쓰면 sj 손실
                skipped.append(tag + ":partial-live-export")
                continue
            if (not isinstance(st, dict) or "_parseError" in (st or {})
                    or "�" in json.dumps(st, ensure_ascii=False)):
                skipped.append(tag)
                continue
            statements.append(settings_update_sql(row["channel"], st))
    out_dir = store / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    sql_path = out_dir / ("apply-" +
                          time.strftime("%Y%m%d-%H%M%S") + ".sql")
    sql_text = ("-- vibe-notepad apply " + exported_at + "\n" +
                "-- generated by vibe_notepad_engine.py (dry-run default)\n" +
                "\n".join(statements) + "\n")
    sql_path.write_text(sql_text, encoding="utf-8")
    result = {"cmd": "apply", "store": _rel(store), "dryRun": not i_mean_it,
              "statements": len(statements), "skipped": skipped,
              "sqlFile": _rel(sql_path), "exitCode": 0}
    if i_mean_it and statements:
        argv = [sys.executable, "-B", str(DB_AGENT), "apply",
                "--file", str(sql_path), "--i-mean-it",
                "--allow-tables", "nova_focus_profile", "--no-save"]
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        try:
            proc = subprocess.run(argv, capture_output=True,
                                  timeout=PRESET_TIMEOUT, cwd=str(ROOT),
                                  env=env)
            result["dbAgentExit"] = proc.returncode
            out = (proc.stdout or b"").decode("utf-8", "replace")
            result["dbAgentTail"] = out.strip().splitlines()[-1][:400] \
                if out.strip() else ""
            result["exitCode"] = 0 if proc.returncode == 0 else 5
        except (OSError, subprocess.TimeoutExpired) as e:
            result["exitCode"] = 5
            result["reason"] = f"db_agent-spawn-failed:{e}"[:200]
    return result


def _rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except (OSError, ValueError):
        return str(p)


# ------------------------------------------------------------ cli

def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        description="vibe notepad flat-file mirror of the lmsdb store "
                    "(export/diff/apply/status). One-line JSON on stdout.")
    p.add_argument("--pretty", action="store_true")
    sub = p.add_subparsers(dest="cmd")

    def add(name, **kw):
        sp = sub.add_parser(name, **kw)
        sp.add_argument("--store", default=None,
                        help="store dir (default var/vibe-notepad)")
        sp.add_argument("--pretty", action="store_true")
        return sp

    add("export", help="DB -> var/vibe-notepad flat files")
    add("status", help="flat file presence/sha/age")
    add("diff", help="manual edits since export + drift vs DB")
    ap = add("apply", help="flat files -> UPDATE sql (dry-run default)")
    ap.add_argument("--i-mean-it", action="store_true",
                    help="delegate the generated sql to db_agent.py apply")

    args = p.parse_args(argv)
    if args.cmd is None:
        p.error("a subcommand is required: export|status|diff|apply")
    fn = {"export": lambda: export(args.store),
          "status": lambda: status(args.store),
          "diff": lambda: diff(args.store),
          "apply": lambda: apply(args.store, i_mean_it=args.i_mean_it),
          }[args.cmd]
    res = fn()
    pretty = args.pretty
    res.setdefault("ok", res.get("exitCode", 0) == 0)
    if pretty:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(res, ensure_ascii=False, separators=(",", ":")))
    return res.get("exitCode", 0)


if __name__ == "__main__":
    sys.exit(main())
