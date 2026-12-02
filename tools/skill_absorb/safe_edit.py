# -*- coding: utf-8 -*-
"""safe_edit.py — 구조화 설정(JSON/TOML) 빌더 CLI. raw 편집 대신 이걸 쓴다 (structured-file-guard 가 강제).

출처: structured-file-guard 의 'builder-only' 철학(.model/.ui 는 빌더 스크립트로만). 여기선 범용 JSON/TOML 변경 빌더.
보장: (1) .bak-<tag>-<yyyymmdd-hhmmss> 자동 백업 (2) 쓰기 전 원본 파싱 검증 (3) 임시파일 → os.replace 원자적 교체
      (4) 교체 후 재파싱 검증, 실패 시 백업으로 롤백 (5) UTF-8, 기존 줄바꿈(CRLF/LF) 유지, JSON 들여쓰기 감지.
명령:
  validate <file>
  get-json <file> <a.b.c>
  set-json <file> <a.b.c> <json-literal> [--tag TAG]       # 예: set-json dispatch.config.json maxConcurrent 40
  del-json <file> <a.b.c> [--tag TAG]
  set-toml <file> <key> <toml-literal> [--table "a.b"] [--tag TAG]   # 최상위/테이블의 단순 key=value 만 (기존 줄 치환 or 추가)
JSON 키 경로의 '.' 포함 키는 지원하지 않음(필요하면 파일 전체를 python 으로 처리).
"""
import argparse
import datetime
import json
import os
import re
import shutil
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass


def stamp():
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def parse_check(path):
    ext = os.path.splitext(path)[1].lower()
    with open(path, "rb") as f:
        raw = f.read()
    if ext == ".json":
        json.loads(raw.decode("utf-8-sig"))
    elif ext == ".toml":
        import tomllib
        tomllib.loads(raw.decode("utf-8"))
    else:
        raise ValueError("지원 확장자: .json/.toml")


def detect_nl(raw):
    return "\r\n" if b"\r\n" in raw else "\n"


def backup(path, tag):
    b = "%s.bak-%s-%s" % (path, tag, stamp())
    shutil.copy2(path, b)
    return b


def atomic_write(path, text_bytes):
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".sa_tmp_", dir=d)
    with os.fdopen(fd, "wb") as f:
        f.write(text_bytes)
    os.replace(tmp, path)


def commit(path, new_bytes, tag):
    parse_check(path)  # 원본이 이미 깨져 있으면 여기서 중단(백업 전)
    b = backup(path, tag)
    try:
        atomic_write(path, new_bytes)
        parse_check(path)
    except Exception as e:
        shutil.copy2(b, path)
        print("ROLLBACK 복구 완료 (%s): %s" % (b, e), file=sys.stderr)
        return 1
    print("OK backup=%s" % b)
    return 0


def json_path_set(obj, keys, val, delete=False):
    cur = obj
    for k in keys[:-1]:
        if isinstance(cur, list):
            cur = cur[int(k)]
        else:
            cur = cur.setdefault(k, {})
    last = keys[-1]
    if delete:
        if isinstance(cur, list):
            cur.pop(int(last))
        else:
            cur.pop(last, None)
    elif isinstance(cur, list):
        cur[int(last)] = val
    else:
        cur[last] = val


def cmd_json(args, delete=False):
    with open(args.file, "rb") as f:
        raw = f.read()
    text = raw.decode("utf-8-sig")
    obj = json.loads(text)
    nl = detect_nl(raw)
    m = re.search(r"\n([ \t]+)\S", text)
    indent = m.group(1) if m else 2
    json_path_set(obj, args.path.split("."), None if delete else json.loads(args.value), delete)
    out = json.dumps(obj, ensure_ascii=False, indent=indent)
    if nl == "\r\n":
        out = out.replace("\n", "\r\n")
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    return commit(args.file, bom + out.encode("utf-8") + (nl.encode() if text.endswith("\n") else b""), args.tag)


def cmd_toml(args):
    with open(args.file, "rb") as f:
        raw = f.read()
    nl = detect_nl(raw)
    lines = raw.decode("utf-8").split(nl)
    tbl = args.table or ""
    cur, done, insert_at = "", False, None
    key_re = re.compile(r"^\s*(\"?%s\"?)\s*=" % re.escape(args.key))
    for i, ln in enumerate(lines):
        m = re.match(r"^\s*\[([^\[\]]+)\]\s*(#.*)?$", ln)
        if m:
            if cur == tbl and insert_at is None:
                insert_at = i
            cur = m.group(1).strip().strip("'\"")
            continue
        if cur == tbl and key_re.match(ln):
            lines[i] = "%s = %s" % (args.key, args.value)
            done = True
            break
    if not done:
        if tbl and tbl != cur and insert_at is None and not any(re.match(r"^\s*\[%s\]" % re.escape(tbl), l) for l in lines):
            lines += ["", "[%s]" % tbl, "%s = %s" % (args.key, args.value)]
        else:
            if insert_at is None:
                insert_at = len(lines) if (cur == tbl) else None
            if insert_at is None:
                print("테이블을 찾지 못함: " + tbl, file=sys.stderr)
                return 1
            while insert_at > 0 and lines[insert_at - 1] == "":
                insert_at -= 1
            lines.insert(insert_at, "%s = %s" % (args.key, args.value))
    return commit(args.file, nl.join(lines).encode("utf-8"), args.tag)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate"); v.add_argument("file")
    g = sub.add_parser("get-json"); g.add_argument("file"); g.add_argument("path")
    for name in ("set-json", "del-json", "set-toml"):
        p = sub.add_parser(name); p.add_argument("file")
        if name == "set-toml":
            p.add_argument("key"); p.add_argument("value"); p.add_argument("--table", default="")
        else:
            p.add_argument("path")
            if name == "set-json":
                p.add_argument("value")
        p.add_argument("--tag", default="safe-edit")
    a = ap.parse_args()
    try:
        if a.cmd == "validate":
            parse_check(a.file); print("VALID " + a.file); return 0
        if a.cmd == "get-json":
            with open(a.file, "r", encoding="utf-8-sig") as f:
                cur = json.load(f)
            for k in a.path.split("."):
                cur = cur[int(k)] if isinstance(cur, list) else cur[k]
            print(json.dumps(cur, ensure_ascii=False)); return 0
        if a.cmd == "set-json":
            return cmd_json(a)
        if a.cmd == "del-json":
            return cmd_json(a, delete=True)
        return cmd_toml(a)
    except Exception as e:
        print("ERROR %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
