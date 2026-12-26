"""Read-only, bounded inspection. Never load a discovered module or command."""
import ast
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import msvcrt
import os
import re
import stat
import subprocess
from pathlib import Path

ARCHIVE = "정리보관"
win = c.WinDLL("kernel32", use_last_error=True)
win.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
win.CreateFileW.restype = w.HANDLE
win.CloseHandle.argtypes = [w.HANDLE]
INVALID = w.HANDLE(-1).value
POWERSHELL = {".ps1", ".psm1", ".psd1"}
PYTHON = {".py", ".pyw"}
SCRIPTS = POWERSHELL | PYTHON | {".cmd", ".bat"}
METADATA = {".exe", ".lnk", ".com", ".msi", ".url"}
TOOL_CONFIG = re.compile(r"(?:^|[._-])(?:mcp|agents?)(?:[._-]|$)", re.I)
SKIP = {".git", ".svn", ".hg", "__pycache__", "node_modules", "venv", ".venv", "env",
        ".ssh", ".aws", ".gnupg", ".config", ".codex", ".azure", ".kube", ".secrets",
        "windows", "program files", "program files (x86)", "programdata", "$recycle.bin",
        "system volume information", "dropbox", "google drive", "icloud drive", "sharepoint"}
PRIVATE = re.compile(r"passwd|password|auth|credential|cookie|private|secret|token|api[-_]?key|"
                     r"(^|[._ -])(env|key|login|vault|personal|profile)([._ -]|$)|비밀|개인|인증", re.I)
COPY = re.compile(r"(.+?)(?:\s*-\s*(?:copy|복사본)(?:\s*\(\d+\))?| \((?:copy|복사본|\d+)\))$", re.I)
GROUPS = [
    ("MCP·에이전트", r"mcp|agent|codex|devin|에이전트"),
    ("백업·복구", r"backup|restore|recover|백업|복구"),
    ("빌드·검사", r"build|gradle|check|test|lint|verify|빌드|검사"),
    ("로그·진단", r"logs?|diagnos|report|trace|doctor|로그|진단"),
    ("서버 시작·종료", r"start|stop|launch|restart|serve|서버|기동|종료"),
]
# Only Python supplies the program text. Script bytes travel through stdin as data.
PS_PARSE = r"""
$ErrorActionPreference='Stop'
[Console]::InputEncoding=[Text.Encoding]::UTF8
foreach ($text in (ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd()))) {
    $tokens=$null
    $errors=$null
    $tree=[System.Management.Automation.Language.Parser]::ParseInput($text,[ref]$tokens,[ref]$errors)
    $dynamic=$tree.FindAll({param($n) $n -is [System.Management.Automation.Language.CommandAst] -and
        (!$n.GetCommandName() -or $n.GetCommandName() -in 'Invoke-Expression','iex','Start-Process')},$true)
    if ($errors.Count) { 'parse-error' } elseif ($dynamic.Count) { 'dynamic' } else { 'ok' }
}
"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def safe_name(name):
    return (name.casefold() not in SKIP and name.casefold() != ARCHIVE
            and not name.casefold().startswith(("onedrive", ".env", "icloud", "google 드라이브"))
            and not PRIVATE.search(name))


def plain(path, directory=False):
    st = path.lstat()
    # Reparse points, offline and cloud recall attributes are never followed.
    if st.st_file_attributes & (0x400 | 0x1000 | 0x40000 | 0x400000):
        raise ValueError("linked-or-cloud")
    if directory:
        if not stat.S_ISDIR(st.st_mode):
            raise ValueError("not-directory")
    elif not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise ValueError("linked-or-special")
    return st


def excluded_tree(folder):
    for marker in (".git", ".hg", ".svn", "pyvenv.cfg"):
        try:
            (folder / marker).lstat()
            return True
        except FileNotFoundError:
            pass
    return False


def fingerprint(path, data):
    s = plain(path)
    return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, digest(data)]


def open_script(path, moving=False):
    # CRT open collapses sharing violations and access denials to errno 13.
    # OPEN_REPARSE_POINT also prevents following a swapped final component.
    h = win.CreateFileW(str(path), 0x80000000 | (0x10000 if moving else 0), 1, None, 3, 0x00200000, None)
    if h == INVALID:
        raise c.WinError(c.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        win.CloseHandle(h)
        raise
    return os.fdopen(fd, "rb")


def read_script(path):
    st = plain(path)
    if st.st_size > 1024 * 1024:
        raise ValueError("large")
    with open_script(path) as stream:
        if not os.path.samestat(st, os.fstat(stream.fileno())):
            raise ValueError("changed")
        data = stream.read(1024 * 1024 + 1)
    stamp = fingerprint(path, data)
    if stamp[:4] != [st.st_dev, st.st_ino, len(data), st.st_mtime_ns]:
        raise ValueError("changed")
    encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    return data.decode(encoding), stamp


def python_info(text, row):
    tree = ast.parse(text)
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(n.name.split(".")[0] for n in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                modules.add(node.module.split(".")[0])
            modules.update(n.name for n in node.names)
        elif isinstance(node, ast.Call):
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            if name in {"exec", "eval", "run", "Popen", "system", "import_module", "__import__",
                        "run_path", "run_module", "chdir", "getcwd"}:
                row["state"] = "dynamic"
    if "__file__" in text:
        row["environment"] += " · __file__"
    if "__main__" in text:
        row["environment"] += " · __main__"
    if re.search(r"\.(?:toml|ini|ya?ml|json)\b", text, re.I):
        row["environment"] += " · 설정 의존"
    return modules


def parse_powershell(entries):
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    for i in range(0, len(entries), 24):
        group = entries[i:i+24]
        try:
            proc = subprocess.run([str(exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", PS_PARSE],
                                  input=json.dumps([text for _, text in group]), encoding="utf-8",
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=18,
                                  creationflags=subprocess.CREATE_NO_WINDOW, cwd=exe.parent, check=True)
            states = proc.stdout.splitlines()
            if len(states) != len(group) or set(states) - {"parse-error", "dynamic", "ok"}:
                raise ValueError("parser")
        except (OSError, ValueError, subprocess.SubprocessError):
            states = ["parser-unavailable"] * len(group)
        for (row, _), state in zip(group, states):
            row["state"] = state


def describe(path, rel, row, texts, imports, ps):
    ext = path.suffix.lower()
    row["environment"] = ("PowerShell" if ext in POWERSHELL else "Python" if ext in PYTHON
                          else "cmd" if ext in SCRIPTS else "경로만 확인")
    plain(path)
    if ext not in SCRIPTS:
        row["state"] = "metadata-only"
        return
    text, row["stamp"] = read_script(path)
    texts[rel] = text.casefold()
    if ext in PYTHON:
        imports[rel] = python_info(text, row)
    elif ext in POWERSHELL:
        if "$psscriptroot" in texts[rel]:
            row["environment"] += " · PSScriptRoot"
        if re.search(r"Import-Module|RootModule|\$PROFILE|^\s*\.\s+", text, re.I | re.M):
            row["environment"] += " · 모듈/프로필/점 호출"
        ps.append((row, text))
    elif re.search(r"%[^%]+%|![^!]+!", text):
        row["state"] = "dynamic"


def inspect(root):
    rows, texts, imports, ps = {}, {}, {}, []
    pending = [root]
    while pending:
        folder = pending.pop()
        try:
            plain(folder, True)
            if excluded_tree(folder):
                continue
            children = sorted(folder.iterdir(), key=lambda p: p.name.casefold())
        except (OSError, ValueError):
            path = folder.relative_to(root).as_posix()
            rows[path] = {"path": path, "category": "기타·용도 미확인", "state": "unreadable",
                          "references": [], "environment": "폴더"}
            continue
        for p in children:
            if not safe_name(p.name):
                continue
            rel = p.relative_to(root).as_posix()
            ext = p.suffix.lower()
            row = dict(path=rel, references=[], state="ok", environment="경로만 확인",
                       category=next((g for g, pat in GROUPS if re.search(pat, rel, re.I)), "기타·용도 미확인"))
            try:
                attrs = p.lstat().st_file_attributes
                if attrs & stat.FILE_ATTRIBUTE_DIRECTORY:
                    plain(p, True)
                    pending.append(p)
                    continue
                config = ext in {".json", ".yaml", ".yml", ".toml"} and TOOL_CONFIG.search(p.name)
                if (ext not in SCRIPTS | METADATA and not config
                        and p.name.lower() not in ("tasks.json", "launch.json")):
                    continue
                describe(p, rel, row, texts, imports, ps)
            except (OSError, ValueError, SyntaxError, RecursionError) as error:
                row["state"] = error_code(error)
            rows[rel] = row
    parse_powershell(ps)
    connect(rows, texts, imports)
    return list(rows.values())


def error_code(error):
    if getattr(error, "winerror", None) in (32, 33):
        return "locked"
    if isinstance(error, PermissionError):
        return "access-denied"
    if isinstance(error, OSError):
        return "unreadable"
    if type(error) is ValueError and str(error) in {"large", "changed", "linked-or-cloud", "linked-or-special"}:
        return str(error)
    return "parse-error"


def connect(rows, texts, imports):
    called = set()
    for source, text in texts.items():
        imported = {name.casefold() for name in imports.get(source, ())}
        for target in rows:
            if target == source:
                continue
            p = Path(target)
            if p.name.casefold() in text or (p.suffix.lower() in PYTHON and p.stem.casefold() in imported):
                rows[source]["references"].append(target)
                called.add(target)
    groups = {}
    for row in rows.values():
        if row.get("stamp"):
            groups.setdefault(row["stamp"][-1], []).append(row["path"])
    by_name = {name.casefold(): name for name in rows}
    for row in rows.values():
        if row["state"] != "ok":
            continue
        rel = row["path"]
        same = groups[row["stamp"][-1]]
        if len(same) > 1:
            row["identical"] = [name for name in same if name != rel]
        p = Path(rel)
        match = COPY.fullmatch(p.stem)
        if not match or not row["stamp"][2]:
            continue
        name = p.with_name(match[1] + p.suffix).as_posix()
        original = by_name.get(name.casefold())
        if original not in same or COPY.fullmatch(Path(original).stem):
            row["state"] = "original-uncertain"
            continue
        keep = rows[original]
        row["original"] = original
        if rel in called or keep["state"] != "ok" or keep["stamp"][:2] == row["stamp"][:2]:
            row["state"] = "referenced-or-uncertain"
            continue
        row["state"] = "review-required"
        row["reviewId"] = review_id(rel, row["stamp"], original, keep["stamp"])


def review_id(rel, stamp, original, kept):
    return digest(json.dumps([rel, stamp, original, kept], ensure_ascii=True).encode())
