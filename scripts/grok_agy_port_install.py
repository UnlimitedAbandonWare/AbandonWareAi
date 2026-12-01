#!/usr/bin/env python3
"""AWX Grok Antigravity(agy) 자산 포트 설치/점검/제거.

Task: w18-grok-agy-port-installer (backup-first, scripts/grok_websearch_install.py 패턴).

  --check      설치 상태 점검 -> ALL_OK / FAIL:<항목> (exit 0/1, 기본)
  --dry-run    예정 작업만 나열, 아무것도 쓰지 않음 (exit 0)
  --apply      백업 우선 복사 + hooks/agy-workflow.json 등록 + uaw-grokbot.md 갱신
  --uninstall  설치 파일 제거(.bak 백업이 있으면 복원)
  --target-home <dir>   ~/.grok 대신 <dir>/.grok 를 대상으로 사용(임시 디렉터리 테스트)
  --json       결과를 JSON 한 덩어리로 출력

미러 대상(repo .grok -> 대상 .grok):
  rules/0*.md, agents/agy-*.md, roles/agy-*.toml, personas/agy-*.toml,
  commands/*.md, skills/agy-*/SKILL.md

갱신 규칙(~/.grok/rules/uaw-grokbot.md, .bak-YYYYMMDD 백업 후):
  gpt-6.1-sol -> gpt-6.2-sol, SOL 6.1 -> SOL 6.2, cap류 15 -> 999.
  grok-telegram/work cwd 규칙 등 나머지 문구는 보존한다.

auth.json, sessions, Codex 파일은 읽지도 쓰지도 않는다. config.toml 은 --check 에서
형식/deprecated privacy 여부만 읽고, 명시적 --sanitize-config 일 때만 .bak 백업 후 정리한다.
표준 라이브러리만 사용.
"""
from __future__ import annotations

import argparse
import io
import json
import re
import shutil
import sys
import time
import tomllib
from pathlib import Path

if sys.stdout and hasattr(sys.stdout, "buffer"):
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    except Exception:
        pass
if sys.stderr and hasattr(sys.stderr, "buffer"):
    try:
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    except Exception:
        pass

HOOK_NAME = "agy-workflow"
HOOK_TIMEOUT_S = 15

# (하위 디렉터리, glob) — skills 는 패턴 안에 부모 디렉터리가 들어간다.
ASSET_SPECS = (
    ("rules", "0*.md"),
    ("agents", "agy-*.md"),
    ("roles", "agy-*.toml"),
    ("personas", "agy-*.toml"),
    ("commands", "*.md"),
    ("skills", "agy-*/SKILL.md"),
)

UAW_RULE_REL = Path("rules") / "uaw-grokbot.md"
REPO_HOOK_DOC_REL = Path("hooks") / "agy-workflow-hooks.json"

PROTECTED_NAMES = ("auth.json", "config.toml", "sessions", "active_sessions.json")

# uaw-grokbot.md 갱신 치환 규칙: (패턴, 치환). 그룹1 접두사는 보존하고 숫자만 바꾼다.
_REFRESH_SUBS = (
    (re.compile(r"gpt-6\.1-sol"), "gpt-6.2-sol"),
    (re.compile(r"\bSOL 6\.1\b"), "SOL 6.2"),
    (re.compile(
        r"(?i)(?:\b(?:concurrency )?cap\b|\bmaxconcurrent\b|\bownmaxinflight\b"
        r"|\bmaxinflight\b|\bmax_concurrent\b|최대|상한)\s*[=:]?\s*15\b"),
     lambda m: m.group(0)[:-2] + "999"),
)


def _root() -> Path:
    return Path(__file__).resolve().parent.parent


def _repo_grok() -> Path:
    return _root() / ".grok"


def _grok_home(target_home: str | None = None) -> Path:
    base = Path(target_home) if target_home else Path.home()
    return base / ".grok"


def _hook_script() -> Path:
    return _root() / "scripts" / "grok_agy_hook.py"


def _hook_json(home: Path) -> Path:
    return home / "hooks" / (HOOK_NAME + ".json")


def _backup_path(path: Path) -> Path:
    return path.with_name(path.name + ".bak-" + time.strftime("%Y%m%d"))


def _command() -> str:
    # 인스톨러를 실행한 그 인터프리터 + 절대 경로 — PATH 조각 의존 제거
    return '"%s" -B "%s"' % (sys.executable, _hook_script())


def _hook_doc() -> dict:
    """repo .grok/hooks/agy-workflow-hooks.json 를 토대로 절대 command 로 재작성.

    repo 원본이 없거나 깨지면 5 이벤트 기본 문서로 대체한다.
    """
    src = _repo_grok() / REPO_HOOK_DOC_REL
    doc = None
    try:
        if src.is_file():
            doc = json.loads(src.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = None
    if not isinstance(doc, dict) or not isinstance(doc.get("hooks"), dict):
        doc = {
            "description": "demo-1 Antigravity (agy) lifecycle hooks "
                           "(SessionStart/UserPromptSubmit/PreToolUse/PostToolUse/Stop)",
            "hooks": {event: [{"hooks": []}] for event in
                      ("SessionStart", "UserPromptSubmit", "PreToolUse",
                       "PostToolUse", "Stop")},
        }
    for groups in doc["hooks"].values():
        if not isinstance(groups, list):
            continue
        for group in groups:
            hooks = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(hooks, list):
                continue
            for hook in hooks:
                if isinstance(hook, dict) and "command" in hook:
                    hook["command"] = _command()
                    hook.setdefault("timeout", HOOK_TIMEOUT_S)
    return doc


def _command_matches(command: object) -> bool:
    """등록된 Windows argv 와 파일 실체를 실행 없이 비교."""
    if not isinstance(command, str) or not command or "\x00" in command:
        return False
    if sys.platform != "win32":
        return command == _command()

    import ctypes

    argc = ctypes.c_int()
    parse = ctypes.windll.shell32.CommandLineToArgvW
    parse.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]
    parse.restype = ctypes.POINTER(ctypes.c_wchar_p)
    argv = parse(command, ctypes.byref(argc))
    if not argv:
        return False
    try:
        args = [argv[i] for i in range(argc.value)]
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free.restype = ctypes.c_void_p
        free(ctypes.cast(argv, ctypes.c_void_p))

    try:
        return (len(args) == 3 and args[1] == "-B"
                and Path(args[0]).samefile(sys.executable)
                and Path(args[2]).samefile(_hook_script()))
    except (OSError, ValueError):
        return False


def _is_clutter_name(path: Path) -> bool:
    """Return True for backup/temp clutter that must never be synced or audited."""
    name = path.name.lower()
    if name.startswith((".", "~")) and name != ".gitkeep":
        return True
    if ".bak" in name or ".tmp" in name:
        return True
    return path.suffix.lower() in (".bak", ".tmp", ".orig", ".swp", ".swo")


def _asset_pairs() -> list:
    """[(repo_src, 대상_상대경로)] — 미러 대상 전체 목록(.bak/.tmp 제외)."""
    repo = _repo_grok()
    pairs = []
    for subdir, pattern in ASSET_SPECS:
        for src in sorted((repo / subdir).glob(pattern)):
            if not src.is_file():
                continue
            if _is_clutter_name(src) or any(_is_clutter_name(p) for p in src.relative_to(repo).parents):
                continue
            pairs.append((src, src.relative_to(repo)))
    return pairs


def _strip_privacy_from_toml_text(text: str) -> tuple[str, list[str]]:
    """Remove deprecated [privacy] table and privacy_banner_acked from config.toml text."""
    lines = text.splitlines(keepends=True)
    out = []
    removed = []
    in_privacy = False
    section_re = re.compile(r"^\s*\[([^\]]+)\]\s*(?:#.*)?$")
    for line in lines:
        m = section_re.match(line.rstrip("\r\n"))
        if m:
            section = m.group(1).strip().strip('"').strip("'").lower()
            if section == "privacy" or section.startswith("privacy."):
                in_privacy = True
                removed.append("[%s]" % m.group(1).strip())
                continue
            in_privacy = False
            out.append(line)
            continue
        if in_privacy:
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                key = stripped.split("=", 1)[0].strip()
                if key:
                    removed.append(key)
            continue
        if re.match(r"^\s*privacy_banner_acked\s*=", line):
            removed.append("privacy_banner_acked")
            continue
        out.append(line)
    cleaned = "".join(out)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    if cleaned and not cleaned.endswith("\n"):
        cleaned += "\n"
    return cleaned, removed


def sanitize_config_toml(home: Path, *, backup: bool = True, dry_run: bool = False) -> dict:
    """Non-secret hygiene helper: strip deprecated [privacy] section with backup.

    Never reads auth.json, sessions, or Codex files, and never logs config values.
    Clean config.toml files without deprecated [privacy] keys stay untouched.
    """
    cfg = home / "config.toml"
    if not cfg.exists():
        return {"kind": "config-hygiene", "dst": str(cfg), "action": "skip-missing",
                "changed": False, "removedKeys": [], "ok": True}
    raw = cfg.read_text(encoding="utf-8-sig")
    cleaned, removed = _strip_privacy_from_toml_text(raw)
    if not removed:
        try:
            tomllib.loads(raw)
        except tomllib.TOMLDecodeError as exc:
            return {"kind": "config-hygiene", "dst": str(cfg), "action": "invalid-toml",
                    "changed": False, "removedKeys": [], "ok": False,
                    "error": type(exc).__name__}
        return {"kind": "config-hygiene", "dst": str(cfg), "action": "same",
                "changed": False, "removedKeys": [], "ok": True}
    try:
        tomllib.loads(cleaned)
    except tomllib.TOMLDecodeError as exc:
        return {"kind": "config-hygiene", "dst": str(cfg), "action": "invalid-cleaned-toml",
                "changed": False, "removedKeys": removed, "ok": False,
                "error": type(exc).__name__}
    if dry_run:
        return {"kind": "config-hygiene", "dst": str(cfg), "action": "update",
                "changed": False, "removedKeys": removed, "ok": True}
    bak_used = None
    if backup:
        bak = _backup_path(cfg)
        shutil.copy2(cfg, bak)
        bak_used = str(bak)
    cfg.write_text(cleaned, encoding="utf-8")
    tomllib.loads(cfg.read_text(encoding="utf-8-sig"))
    out = {"kind": "config-hygiene", "dst": str(cfg), "action": "update",
           "changed": True, "removedKeys": removed, "ok": True}
    if bak_used:
        out["backup"] = bak_used
    return out


def _uaw_refresh(text: str) -> str:
    for pattern, repl in _REFRESH_SUBS:
        text = pattern.sub(repl, text)
    return text


def _uaw_is_stale(text: str) -> bool:
    return _uaw_refresh(text) != text


def _plan(home: Path) -> list:
    """dry-run/apply 공용 계획. action: install|update|same|skip-missing."""
    items = []
    for src, rel in _asset_pairs():
        dst = home / rel
        if not dst.exists():
            action = "install"
        elif dst.read_bytes() == src.read_bytes():
            action = "same"
        else:
            action = "update"
        items.append({"kind": "asset", "src": str(src), "dst": str(dst),
                      "action": action})

    hook = _hook_json(home)
    doc_bytes = (json.dumps(_hook_doc(), ensure_ascii=False, indent=2) + "\n"
                 ).encode("utf-8")
    if not hook.exists():
        haction = "install"
    elif hook.read_bytes() == doc_bytes:
        haction = "same"
    else:
        haction = "update"
    items.append({"kind": "hook", "src": str(_repo_grok() / REPO_HOOK_DOC_REL),
                  "dst": str(hook), "action": haction})

    uaw = home / UAW_RULE_REL
    if not uaw.exists():
        uaction = "skip-missing"
    else:
        text = uaw.read_text(encoding="utf-8")
        uaction = "update" if _uaw_is_stale(text) else "same"
    items.append({"kind": "uaw-rule", "src": None, "dst": str(uaw),
                  "action": uaction})
    return items


def _emit(payload: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))


def _dry_run(home: Path, as_json: bool) -> int:
    items = _plan(home)
    todo = [i for i in items if i["action"] in ("install", "update")]
    if not as_json:
        for i in items:
            print("%s %-7s %s" % (i["action"].upper(), i["kind"], i["dst"]))
        print("DRY-RUN: %d planned, %d already in sync" % (len(todo),
                                                         len(items) - len(todo)))
    _emit({"mode": "dry-run", "home": str(home), "ok": True,
           "planned": todo, "in_sync": [i for i in items
                                        if i["action"] == "same"],
           "skipped": [i for i in items if i["action"] == "skip-missing"]},
          as_json)
    return 0


def _apply(home: Path, as_json: bool) -> int:
    items = _plan(home)
    done, backups, fails = [], [], []
    for item in items:
        if item["action"] in ("same", "skip-missing"):
            continue
        dst = Path(item["dst"])
        try:
            if dst.exists():
                backup = _backup_path(dst)
                shutil.copy2(dst, backup)
                backups.append(str(backup))
                if not as_json:
                    print("backup: %s -> %s" % (dst, backup))
            dst.parent.mkdir(parents=True, exist_ok=True)
            if item["kind"] == "asset":
                shutil.copy2(item["src"], dst)
            elif item["kind"] == "hook":
                dst.write_text(json.dumps(_hook_doc(), ensure_ascii=False,
                                          indent=2) + "\n", encoding="utf-8")
                json.loads(dst.read_text(encoding="utf-8"))  # 재파싱 검증
            elif item["kind"] == "uaw-rule":
                dst.write_text(_uaw_refresh(dst.read_text(encoding="utf-8")),
                               encoding="utf-8")
            done.append({"kind": item["kind"], "dst": item["dst"],
                         "action": item["action"]})
            if not as_json:
                print("%s: %s" % (item["action"], dst))
        except (OSError, ValueError) as exc:
            fails.append({"dst": item["dst"], "error": str(exc)[:120]})
            if not as_json:
                print("FAIL %s: %s" % (dst, str(exc)[:120]))
    ok = not fails
    if not as_json:
        print("APPLIED %d, backups %d" % (len(done), len(backups)) if ok
              else "FAIL: %d errors" % len(fails))
    _emit({"mode": "apply", "home": str(home), "ok": ok, "applied": done,
           "backups": backups, "fails": fails}, as_json)
    return 0 if ok else 1


def _uninstall(home: Path, as_json: bool) -> int:
    removed, restored, kept, fails = [], [], [], []
    for src, rel in _asset_pairs():
        dst = home / rel
        if not dst.exists():
            continue
        try:
            if dst.read_bytes() == src.read_bytes():
                dst.unlink()
                removed.append(str(dst))
            else:
                kept.append(str(dst))  # 로컬 변경분은 손대지 않음
        except OSError as exc:
            fails.append({"dst": str(dst), "error": str(exc)[:120]})

    hook = _hook_json(home)
    if hook.exists():
        try:
            expected = json.dumps(_hook_doc(), ensure_ascii=False, indent=2) + "\n"
            if hook.read_text(encoding="utf-8") == expected:
                hook.unlink()
                removed.append(str(hook))
            else:
                kept.append(str(hook))
        except (OSError, ValueError) as exc:
            fails.append({"dst": str(hook), "error": str(exc)[:120]})

    uaw = home / UAW_RULE_REL
    backups = sorted(uaw.parent.glob(uaw.name + ".bak-*")) if uaw.parent.is_dir() else []
    if backups:
        try:
            shutil.copy2(backups[-1], uaw)
            restored.append(str(uaw))
        except OSError as exc:
            fails.append({"dst": str(uaw), "error": str(exc)[:120]})
    ok = not fails
    if not as_json:
        for path in removed:
            print("removed: %s" % path)
        for path in kept:
            print("kept(local-changes): %s" % path)
        for path in restored:
            print("restored: %s" % path)
        print("UNINSTALLED %d" % len(removed) if ok
              else "FAIL: %d errors" % len(fails))
    _emit({"mode": "uninstall", "home": str(home), "ok": ok,
           "removed": removed, "kept": kept, "restored": restored,
           "fails": fails}, as_json)
    return 0 if ok else 1


def _check(home: Path, as_json: bool) -> int:
    fails = []
    log = []

    def note(ok, msg, tag=None):
        log.append(("OK " if ok else "FAIL ") + msg)
        if not ok:
            fails.append(tag or msg.split(":")[0])

    script = _hook_script()
    note(script.exists(), "hook script: %s" % script, "hook-script-missing")

    srcs = _asset_pairs()
    missing, diff = [], []
    for src, rel in srcs:
        dst = home / rel
        if not dst.exists():
            missing.append(str(rel))
        elif dst.read_bytes() != src.read_bytes():
            diff.append(str(rel))
    note(not missing and not diff,
         "assets: %d/%d in sync%s" % (
             len(srcs) - len(missing) - len(diff), len(srcs),
             (" missing=%s diff=%s" % (missing, diff)) if (missing or diff) else ""),
         "assets-not-synced")

    cfg = _hook_json(home)
    doc = None
    if cfg.exists():
        try:
            doc = json.loads(cfg.read_text(encoding="utf-8"))
            note(True, "hook json: %s" % cfg)
        except (OSError, ValueError) as exc:
            note(False, "hook json invalid: %s" % str(exc)[:80],
                 "hook-json-invalid")
    else:
        note(False, "hook json missing: %s" % cfg, "hook-json-missing")

    expected = _hook_doc().get("hooks", {})
    if isinstance(doc, dict):
        have = doc.get("hooks")
        if not isinstance(have, dict):
            note(False, "hook json shape: hooks 맵 없음", "hook-json-shape")
        else:
            absent = [e for e in expected if e not in have]
            note(not absent, "hook events: %s present%s" % (
                "/".join(expected),
                (" missing=%s" % absent) if absent else ""), "hook-event-missing")
            cmds = [h.get("command", "") for groups in have.values()
                    for g in (groups if isinstance(groups, list) else [])
                    for h in (g.get("hooks", []) if isinstance(g, dict) else [])
                    if isinstance(h, dict)]
            bad = [c for c in cmds if not _command_matches(c)]
            note(bool(cmds) and not bad,
                 "hook commands -> grok_agy_hook.py%s" % (
                     (" bad=%s" % bad) if bad else ""), "hook-command-mismatch")

    note(Path(sys.executable).exists(), "interpreter: %s" % sys.executable,
         "interpreter-missing")

    uaw = home / UAW_RULE_REL
    if uaw.exists():
        try:
            stale = _uaw_is_stale(uaw.read_text(encoding="utf-8"))
            note(not stale, "uaw-grokbot.md: %s" % ("fresh" if not stale else "stale"),
                 "uaw-grokbot-stale")
        except (OSError, ValueError) as exc:
            note(False, "uaw-grokbot.md read error: %s" % str(exc)[:60],
                 "uaw-grokbot-read")
    else:
        log.append("INFO uaw-grokbot.md absent: %s (refresh 건너뜀)" % uaw)
    cfg_toml = home / "config.toml"
    if cfg_toml.exists():
        try:
            raw_cfg = cfg_toml.read_text(encoding="utf-8-sig")
            tomllib.loads(raw_cfg)
            _, deprecated_keys = _strip_privacy_from_toml_text(raw_cfg)
            note(not deprecated_keys,
                 "config.toml: %s" % ("clean" if not deprecated_keys else "deprecated privacy key present"),
                 "config-privacy-deprecated")
        except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
            note(False, "config.toml invalid: %s" % type(exc).__name__, "config-toml-invalid")
    log.append("INFO protected untouched: %s" % ", ".join(PROTECTED_NAMES))

    if not as_json:
        for line in log:
            print(line)
        print("FAIL: " + ",".join(fails) if fails else "ALL_OK")
    ok = not fails
    _emit({"mode": "check", "home": str(home), "ok": ok, "fails": fails},
          as_json)
    return 0 if ok else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="설치 상태 점검(기본)")
    mode.add_argument("--dry-run", action="store_true", help="계획만 출력, 쓰지 않음")
    mode.add_argument("--apply", action="store_true", help="백업 우선 설치")
    mode.add_argument("--uninstall", action="store_true", help="설치 제거/백업 복원")
    parser.add_argument("--sanitize-config", action="store_true",
                        help="config.toml 에서 비권장 [privacy] 키만 백업 후 제거(비밀/인증/Codex 비접촉)")
    parser.add_argument("--target-home", default=None,
                        help="~/.grok 대신 <dir>/.grok 대상 사용(테스트)")
    parser.add_argument("--json", action="store_true", help="JSON 출력")
    args = parser.parse_args(argv)

    home = _grok_home(args.target_home)
    if args.sanitize_config and not (args.apply or args.uninstall or args.check):
        res = sanitize_config_toml(home, backup=True, dry_run=bool(args.dry_run))
        if not args.json:
            print("CONFIG-HYGIENE %s: %s (removed=%s)" % (
                res.get("action"), res.get("dst"), ",".join(res.get("removedKeys") or []) or "none"))
        _emit({"mode": "sanitize-config", "home": str(home), **res}, args.json)
        return 0 if res.get("ok") else 1
    if args.apply:
        if args.sanitize_config:
            hygiene = sanitize_config_toml(home, backup=True, dry_run=False)
            if not hygiene.get("ok"):
                _emit({"mode": "apply", "home": str(home), "ok": False, "configHygiene": hygiene}, args.json)
                return 1
        return _apply(home, args.json)
    if args.uninstall:
        return _uninstall(home, args.json)
    if args.dry_run:
        return _dry_run(home, args.json)
    return _check(home, args.json)


if __name__ == "__main__":
    sys.exit(main())
