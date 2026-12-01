#!/usr/bin/env python3
"""verify_mobile_sol62_search_bundle -- one-shot static/contract/settings/live
verification bundle for the m4f20 mobile SOL62 search fleet (worker-20).

Covers the brief's five fix surfaces plus contract-suite presence:

  C1 chat_js_frozen          main/resources/static/js/chat.js sha256 equals the
                             git HEAD blob (no uncommitted drift); the
                             documented frozen prefix 4225D9447524 is reported
                             as secondary evidence.
  C2 css_hit_area            chat-workspace.css .composer-search full-area
                             checkbox hit-target (user-select:none,
                             touch-action:manipulation, tap-highlight,
                             input inset:0/100%x100%/opacity:0/z-index/cursor)
                             with :checked/:focus-visible span rules intact.
  C3 yaml_java_defaults      ChatDefaultsProperties.java +
                             application-llm.yaml carry
                             googleSearchRescueEnabled=true,
                             alwaysSearchNaverBrave=true, defaults-version '2',
                             search-mode 'AUTO'.
  C4 settings_chat_ui        settings.html data-preference selects + help ids,
                             settings-page.js names/fieldValue boolean coercion,
                             chat-ui.html toggles, chat-settings-bridge.js
                             KEYS/BOOLEAN_KEYS/control-map registration.
  C5 migration_service       ChatPreferencePolicyMigrationService exists with
                             dryRun/apply/rollback, ApplicationReadyEvent hook,
                             chatPolicy idempotency marker; ChatPreferenceService
                             accepts alwaysSearchNaverBrave; test file present.
  C6 contract_suite          presence (and with --run-contracts, execution) of
                             test_settings_defaults_static_check.py,
                             chat_wait_progress_contract_tests.cjs,
                             chat_model_picker_behavior_tests.cjs,
                             chat_mobile_search_settings_contract_tests.cjs.
  C7 live_preferences        (--live only) GET /api/settings/preferences:
                             HTTP 200, contract shape, migrated defaults
                             (alwaysSearchNaverBrave present, defaultsVersion>=2).

Every check returns items with status PASS / FAIL / PENDING / HEURISTIC /
SKIP. Missing files are PENDING (in-flight fleet slices), never invented.
Nothing here writes outside --out; the live probe is a read-only GET with a
bounded timeout and never touches paid/external APIs.

Exit code: 0 when no FAIL; 1 when any check FAILs (or any check is
PENDING/HEURISTIC under --strict-pending); 2 on internal error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "awx.verify-mobile-sol62-search-bundle.v1"

CHAT_JS = "main/resources/static/js/chat.js"
# Documented frozen-baseline prefix recorded by
# scripts/settings_defaults_static_check.py (S6, 2026-10 baseline). HEAD has
# legitimately moved since, so it is secondary evidence only.
DOCUMENTED_CHAT_JS_PREFIX = "4225D9447524"

CSS = "main/resources/static/css/chat-workspace.css"
DEFAULTS_PROPS = "main/java/com/example/lms/config/ChatDefaultsProperties.java"
LLM_YAML = "main/resources/application-llm.yaml"
PREF_SERVICE = "main/java/com/example/lms/service/ChatPreferenceService.java"
MIGRATION_SVC = ("main/java/com/example/lms/service/"
                 "ChatPreferencePolicyMigrationService.java")
MIGRATION_TEST = ("src/test/java/com/example/lms/service/"
                  "ChatPreferencePolicyMigrationServiceTest.java")
DEFAULTS_TEST = ("src/test/java/com/example/lms/config/"
                 "ChatDefaultsPropertiesTest.java")
SETTINGS_HTML = "main/resources/templates/settings.html"
CHAT_UI_HTML = "main/resources/templates/chat-ui.html"
SETTINGS_PAGE_JS = "main/resources/static/js/settings-page.js"
SETTINGS_BRIDGE_JS = "main/resources/static/js/chat-settings-bridge.js"

CONTRACT_SUITES = [
    ("scripts/test_settings_defaults_static_check.py", "python"),
    ("scripts/chat_wait_progress_contract_tests.cjs", "node"),
    ("scripts/chat_model_picker_behavior_tests.cjs", "node"),
    ("scripts/chat_mobile_search_settings_contract_tests.cjs", "node"),
]

DEFAULT_LIVE_URL = "http://127.0.0.1:18180/api/settings/preferences"
LIVE_TIMEOUT_SEC = 8

_STATUS_ORDER = {"FAIL": 0, "PENDING": 1, "HEURISTIC": 2, "SKIP": 3, "PASS": 4}


def _worst(statuses):
    return min(statuses, key=lambda s: _STATUS_ORDER.get(s, 1),
               default="PENDING")


def _item(item_id, status, detail, evidence=None):
    it = {"id": item_id, "status": status, "detail": detail}
    if evidence is not None:
        it["evidence"] = evidence
    return it


def _check(check_id, items):
    return {"id": check_id, "status": _worst([i["status"] for i in items]),
            "detail": "; ".join(f"{i['id']}={i['status']}" for i in items),
            "items": items}


def _read(root, rel):
    try:
        return (Path(root) / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _sha256_file(path):
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest().upper()
    except OSError:
        return None


def _git_head_blob_sha(root, rel):
    """sha256 of `git show HEAD:rel` bytes, or None when git/path unavailable."""
    exe = shutil.which("git") or "git"
    try:
        proc = subprocess.run([exe, "show", f"HEAD:{rel}"], cwd=root,
                              capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return hashlib.sha256(proc.stdout).hexdigest().upper()


def _find_lines(text, needle):
    return [i + 1 for i, l in enumerate(text.splitlines()) if needle in l]


def _contains_item(item_id, text, needle, rel):
    if text is None:
        return _item(item_id, "PENDING", f"{rel} missing")
    lines = _find_lines(text, needle)
    if lines:
        return _item(item_id, "PASS",
                     f"{rel}:{lines[0]} contains {needle!r}")
    return _item(item_id, "FAIL", f"{rel} lacks {needle!r}")


# ------------------------------------------------------------------- checks

def check_chat_js_frozen(root, expected_sha=None):
    """chat.js byte-identity vs git HEAD blob (uncommitted-drift detector).

    `expected_sha` injects a reference hash for tests/offline use; otherwise
    the git HEAD blob is the reference. When neither is resolvable the check
    falls back to the documented frozen prefix and reports HEURISTIC.
    """
    actual = _sha256_file(Path(root) / CHAT_JS)
    if actual is None:
        return _check("chat_js_frozen", [
            _item("chat_js_present", "PENDING", f"{CHAT_JS} missing")])
    items = []
    if expected_sha is None:
        expected_sha = _git_head_blob_sha(root, CHAT_JS)
    ev = {"workingSha256": actual, "referenceSha256": expected_sha,
          "documentedPrefix": DOCUMENTED_CHAT_JS_PREFIX,
          "documentedPrefixMatch": actual.startswith(
              DOCUMENTED_CHAT_JS_PREFIX)}
    if expected_sha is None:
        ok = actual.startswith(DOCUMENTED_CHAT_JS_PREFIX)
        items.append(_item(
            "chat_js_unchanged",
            "PASS" if ok else "HEURISTIC",
            "git HEAD blob unresolvable; compared vs documented prefix "
            f"{DOCUMENTED_CHAT_JS_PREFIX} -> {'match' if ok else 'MISMATCH'}",
            ev))
    else:
        full = len(expected_sha) == 64
        ok = (actual == expected_sha) if full else actual.startswith(
            expected_sha)
        items.append(_item(
            "chat_js_unchanged", "PASS" if ok else "FAIL",
            f"chat.js sha256 {actual[:12]}... vs reference "
            f"{expected_sha[:12]}... ({'exact' if full else 'prefix'} "
            "compare)", ev))
    return _check("chat_js_frozen", items)


def check_css_hit_area(root):
    text = _read(root, CSS)
    if text is None:
        return _check("css_hit_area", [
            _item("css_present", "PENDING", f"{CSS} missing")])
    items = []
    for needle in ("user-select: none", "touch-action: manipulation",
                   "-webkit-tap-highlight-color"):
        items.append(_contains_item("chip_" + needle.split(":")[0].strip()
                                    .replace("-", "_"), text, needle, CSS))
    input_rule = re.search(
        r"\.chat-workspace\s+\.composer-search\s*>\s*input\s*\{[^}]*\}",
        text)
    if input_rule:
        rule = input_rule.group(0)
        required = ("position: absolute", "inset: 0", "width: 100%",
                    "height: 100%", "opacity: 0", "z-index",
                    "cursor: pointer")
        missing = [r for r in required if r not in rule]
        items.append(_item(
            "input_full_area", "PASS" if not missing else "FAIL",
            f"{CSS}:{text[:input_rule.start()].count(chr(10)) + 1} "
            "composer-search>input rule " +
            ("covers the whole chip" if not missing
             else f"missing {missing}")))
    else:
        items.append(_item("input_full_area", "FAIL",
                           f"{CSS} lacks .composer-search > input rule"))
    items.append(_contains_item("checked_span", text,
                                ".composer-search > input:checked + span",
                                CSS))
    items.append(_contains_item("focus_span", text,
                                ".composer-search > input:focus-visible + span",
                                CSS))
    return _check("css_hit_area", items)


def check_yaml_java_defaults(root):
    java = _read(root, DEFAULTS_PROPS)
    yaml = _read(root, LLM_YAML)
    items = [
        _contains_item("java_rescue_default_true", java,
                       "googleSearchRescueEnabled = true", DEFAULTS_PROPS),
        _contains_item("java_naver_brave_default_true", java,
                       "alwaysSearchNaverBrave = true", DEFAULTS_PROPS),
        _contains_item("java_values_rescue", java,
                       'values.put("googleSearchRescueEnabled"',
                       DEFAULTS_PROPS),
        _contains_item("java_values_naver_brave", java,
                       'values.put("alwaysSearchNaverBrave"', DEFAULTS_PROPS),
        _contains_item("yaml_rescue_env_default_true", yaml,
                       "google-search-rescue-enabled: "
                       "${CHAT_GOOGLE_SEARCH_RESCUE_ENABLED:true}",
                       LLM_YAML),
        _contains_item("yaml_naver_brave_env_default_true", yaml,
                       "always-search-naver-brave: "
                       "${CHAT_ALWAYS_SEARCH_NAVER_BRAVE:true}",
                       LLM_YAML),
        _contains_item("yaml_defaults_version_2", yaml,
                       "defaults-version: '2'", LLM_YAML),
        _contains_item("yaml_search_mode_auto", yaml,
                       "search-mode: 'AUTO'", LLM_YAML),
    ]
    return _check("yaml_java_defaults", items)


def check_settings_chat_ui_controls(root):
    s_html = _read(root, SETTINGS_HTML)
    s_js = _read(root, SETTINGS_PAGE_JS)
    c_html = _read(root, CHAT_UI_HTML)
    bridge = _read(root, SETTINGS_BRIDGE_JS)
    items = [
        _contains_item("settings_rescue_select", s_html,
                       'data-preference="googleSearchRescueEnabled"',
                       SETTINGS_HTML),
        _contains_item("settings_naver_brave_select", s_html,
                       'data-preference="alwaysSearchNaverBrave"',
                       SETTINGS_HTML),
        _contains_item("settings_rescue_help", s_html,
                       'id="rescue-help"', SETTINGS_HTML),
        _contains_item("settings_naver_brave_help", s_html,
                       'id="naver-brave-help"', SETTINGS_HTML),
        _contains_item("page_js_names", s_js,
                       "alwaysSearchNaverBrave", SETTINGS_PAGE_JS),
        _contains_item("chat_ui_rescue_toggle", c_html,
                       'id="googleSearchRescueToggle"', CHAT_UI_HTML),
        _contains_item("chat_ui_naver_brave_toggle", c_html,
                       'id="alwaysSearchNaverBraveToggle"', CHAT_UI_HTML),
        _contains_item("chat_ui_composer_search_label", c_html,
                       'class="composer-search"', CHAT_UI_HTML),
    ]
    if bridge is None:
        items.append(_item("bridge_naver_brave_key", "PENDING",
                           f"{SETTINGS_BRIDGE_JS} missing"))
    elif "alwaysSearchNaverBrave" in bridge:
        line = _find_lines(bridge, "alwaysSearchNaverBrave")[0]
        items.append(_item("bridge_naver_brave_key", "PASS",
                           f"{SETTINGS_BRIDGE_JS}:{line} registers "
                           "alwaysSearchNaverBrave"))
    else:
        items.append(_item(
            "bridge_naver_brave_key", "FAIL",
            f"{SETTINGS_BRIDGE_JS} KEYS/BOOLEAN_KEYS/control-map lack "
            "alwaysSearchNaverBrave -> PATCH validation and the "
            "#alwaysSearchNaverBraveToggle wiring reject it"))
    return _check("settings_chat_ui_controls", items)


def check_migration_service(root):
    svc = _read(root, MIGRATION_SVC)
    pref = _read(root, PREF_SERVICE)
    items = []
    if svc is None:
        items.append(_item("service_present", "PENDING",
                           f"{MIGRATION_SVC} missing"))
    else:
        for needle in ("class ChatPreferencePolicyMigrationService",
                       "dryRun()", "apply()", "rollback()",
                       "ApplicationReadyEvent", "chatPolicy",
                       "POLICY_VERSION"):
            items.append(_contains_item(
                "svc_" + re.sub(r"\W+", "_", needle).strip("_").lower(),
                svc, needle, MIGRATION_SVC))
    items.append(_contains_item("pref_service_keys", pref,
                                '"alwaysSearchNaverBrave"', PREF_SERVICE))
    items.append(_item(
        "migration_test_present", "PASS" if
        (Path(root) / MIGRATION_TEST).is_file() else "PENDING",
        f"{MIGRATION_TEST} "
        + ("present" if (Path(root) / MIGRATION_TEST).is_file()
           else "missing")))
    return _check("migration_service", items)


def check_contract_suite(root, run=False, runner=None):
    items = []
    for rel, kind in CONTRACT_SUITES:
        path = Path(root) / rel
        if not path.is_file():
            items.append(_item(
                Path(rel).name, "PENDING",
                f"{rel} missing (in-flight fleet slice)"))
            continue
        if not run:
            items.append(_item(Path(rel).name, "PASS",
                               f"{rel} present (execution skipped; use "
                               "--run-contracts)"))
            continue
        run_fn = runner or _run_suite
        code, out = run_fn(root, rel, kind)
        ok = code == 0
        items.append(_item(
            Path(rel).name, "PASS" if ok else "FAIL",
            f"{rel} exit {code}", {"tail": out[-800:]}))
    return _check("contract_suite", items)


def _run_suite(root, rel, kind):
    exe = sys.executable if kind == "python" else (shutil.which("node")
                                                 or "node")
    cmd = [exe, "-B", str(Path(root) / rel)] if kind == "python" \
        else [exe, "--test", str(Path(root) / rel)]
    try:
        proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True,
                              timeout=300)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, str(exc)


def _http_get_json(url, timeout=LIVE_TIMEOUT_SEC):
    """-> (status:int|None, body:dict|None, error:str|None). Read-only GET."""
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(1 << 20)
            return resp.status, json.loads(raw.decode("utf-8")), None
    except urllib.error.HTTPError as exc:
        return exc.code, None, f"HTTP {exc.code}"
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        return None, None, str(exc)


def check_live_preferences(url=DEFAULT_LIVE_URL, fetcher=None):
    fetcher = fetcher or _http_get_json
    status, body, err = fetcher(url)
    items = []
    if status is None:
        items.append(_item("http_200", "PENDING",
                           f"GET {url} unreachable: {err}"))
        return _check("live_preferences", items)
    items.append(_item("http_200", "PASS" if status == 200 else "FAIL",
                       f"GET {url} -> HTTP {status}"))
    if not isinstance(body, dict):
        items.append(_item("contract_shape", "FAIL",
                           "response body is not a JSON object"))
        return _check("live_preferences", items)
    shape_keys = ("overrides", "effective", "factoryDefaults", "sources",
                  "defaultsVersion")
    missing = [k for k in shape_keys if k not in body]
    items.append(_item(
        "contract_shape", "PASS" if not missing else "FAIL",
        "shape keys present" if not missing else f"missing {missing}"))
    effective = body.get("effective") or {}
    factory = body.get("factoryDefaults") or {}
    for key in ("alwaysSearchNaverBrave", "googleSearchRescueEnabled"):
        present = key in effective and key in factory
        items.append(_item(
            f"live_{key}", "PASS" if present else "FAIL",
            f"{key} effective={effective.get(key)!r} "
            f"factory={factory.get(key)!r}"))
    version = body.get("defaultsVersion")
    try:
        migrated = int(str(version)) >= 2
    except (TypeError, ValueError):
        migrated = False
    items.append(_item(
        "live_defaults_version_2", "PASS" if migrated else "FAIL",
        f"defaultsVersion={version!r} (need >= 2; a stale pre-migration "
        "server still serves '1')"))
    return _check("live_preferences", items)


# ---------------------------------------------------------------------- cli

def _parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="m4f20 mobile SOL62 search verification bundle")
    p.add_argument("--root", default=str(Path(__file__).resolve().parents[1]),
                   help="repo root (default: parent of scripts/)")
    p.add_argument("--static", action="store_true",
                   help="run all offline checks (default mode)")
    p.add_argument("--live", action="store_true",
                   help="also GET the live /api/settings/preferences contract")
    p.add_argument("--url", default=DEFAULT_LIVE_URL,
                   help="live preferences endpoint")
    p.add_argument("--run-contracts", action="store_true",
                   help="execute present contract suites (python -B / "
                        "node --test)")
    p.add_argument("--strict-pending", action="store_true",
                   help="exit 1 when any check is PENDING or HEURISTIC")
    p.add_argument("--json", action="store_true",
                   help="print the full JSON result")
    p.add_argument("--out", default=None,
                   help="write the JSON result to this path")
    return p.parse_args(argv)


def run_bundle(root, live=False, url=DEFAULT_LIVE_URL, run_contracts=False,
               fetcher=None, runner=None, chat_js_expected=None):
    checks = [
        check_chat_js_frozen(root, expected_sha=chat_js_expected),
        check_css_hit_area(root),
        check_yaml_java_defaults(root),
        check_settings_chat_ui_controls(root),
        check_migration_service(root),
        check_contract_suite(root, run=run_contracts, runner=runner),
    ]
    if live:
        checks.append(check_live_preferences(url=url, fetcher=fetcher))
    return {
        "schema": SCHEMA,
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(
            timespec="seconds"),
        "root": str(root),
        "mode": {"live": live, "runContracts": run_contracts},
        "verdict": _worst([c["status"] for c in checks]),
        "checks": checks,
    }


def main(argv=None):
    args = _parse_args(argv)
    try:
        result = run_bundle(args.root, live=args.live, url=args.url,
                            run_contracts=args.run_contracts)
    except Exception as exc:  # noqa: BLE001 - top-level guard, honest exit 2
        print(f"verify_mobile_sol62_search_bundle internal error: {exc}",
              file=sys.stderr)
        return 2
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=2, ensure_ascii=False),
                       encoding="utf-8")
    lines = [f"verdict={result['verdict']}"]
    for c in result["checks"]:
        lines.append(f"  {c['id']}: {c['status']} ({c['detail']})")
        for it in c["items"]:
            mark = {"PASS": ".", "FAIL": "!", "PENDING": "?",
                    "HEURISTIC": "~", "SKIP": "-"}.get(it["status"], " ")
            lines.append(f"    [{mark}] {it['id']}: {it['detail']}")
    text = "\n".join(lines)
    print(text)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    verdict = result["verdict"]
    if verdict == "FAIL":
        return 1
    if args.strict_pending and verdict in ("PENDING", "HEURISTIC"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
