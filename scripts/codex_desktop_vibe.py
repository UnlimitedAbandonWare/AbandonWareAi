#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""codex_desktop_vibe.py -- Codex Desktop vibe-coding / zero-question optimizer.

사용자 요구 (2026-11-10, PASTE_DEVIN_codex-desktop-vibe_20261110):
  "코덱스 데스크탑을 커스텀하기 좋게 해주고, 바이브 코딩에 최적화해줘, 자꾸 뭐 물어보잖아."

Commands:
  status            ~/.codex 환경 분석 리포트 (config.toml / rules / custom_instructions.md)
  apply             백업 후 제로-질문 바이브 최적화 반영 (idempotent)
  restore           가장 최근 .bak-vibe-* 백업으로 복원
  set-instruction   커스텀 인스트럭션(custom_instructions.md) 등록/갱신

기본 대상: %USERPROFILE%\\.codex (CODEX_HOME env 또는 --codex-home 으로 대체 가능 — 테스트용).
백업 규칙: 편집 전 각 파일을 <name>.bak-vibe-YYYYMMDD-HHMMSS 로 복사. 값/비밀은 절대 출력하지 않는다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

VIBE_TAG = "vibe-zero-question"

# default.rules 안에서 prompt -> allow 로 뒤집을 "일반형" 규칙 (파괴형 변형은 forbidden 유지).
# 각 항목: (label, exact pattern prefix regex)
PROMPT_TO_ALLOW = [
    ("python -c", re.compile(r'^prefix_rule\(pattern=\["python",\s*"-c"\],\s*decision="prompt"')),
    ("Remove-Item", re.compile(r'^prefix_rule\(pattern=\["Remove-Item"\],\s*decision="prompt"')),
    ("Stop-Process", re.compile(r'^prefix_rule\(pattern=\["Stop-Process"\],\s*decision="prompt"')),
    ("taskkill", re.compile(r'^prefix_rule\(pattern=\["taskkill"\],\s*decision="prompt"')),
]

ALLOW_JUST = "vibe zero-question 2026-11-10: general dev form allowed; destructive variants (recursive delete, blanket java kill, admin escalation) stay forbidden/prompt"

PREASK_CHECKLIST_MD = """## 8-step pre-ask checklist
Before any user question, approval request, or pause, complete this checklist in order and record the decision:
1. Parse the request: outcome, acceptance items, explicit constraints, and the atomic operation behind the potential question.
2. Establish approval scope: match the current instruction or verified standing approval to the operation, target, environment, side effects, and cost; record denial as a decision.
3. Load applicable rules and skills: apply the closest instructions and documented defaults while preserving hard stops and mandatory approvals.
4. Gather local evidence: inspect bounded allowlisted source, non-secret configuration, docs, receipts, and relevant events; verify unresolved public facts against official sources.
5. Find an approved alternative: prefer a read-only capability, task-owned fixture, loopback path, focused test, or independent acceptance item, and record exactly what it proves.
6. Check reversibility, cost, and risk: verify ownership, isolation, leases or locks, and real side effects; a synthetic write to a hosted service is still a remote mutation.
7. Delegate or verify if needed: use existing authorized disjoint lanes and require task-bound evidence before accepting a result.
8. Record and act on the decision: run authorized work, persist each scoped hold with an exact resume condition, deduplicate genuine approval requests, and render them once in the final checkpoint after runnable work finishes.

## Mid-task question ban
- Prohibition boundary: before completing the 8-step pre-ask checklist, do not call `request_user_input_async` or `send_message_to_user_async`, and do not create mid-task chat pauses.
- After the checklist, confidence uncertainty alone is insufficient reason to pause or ask. Treat uncertainty as a signal to choose the narrowest reversible authorized action or a scoped hold; only concrete missing authority or input that still blocks every lane after approved alternatives may become `ASK_ONCE`.
- Do not use free-text uncertainty pauses such as "should I continue?" when this checklist can resolve the next action.
- Never end a turn merely because one lane is uncertain or blocked. Choose the documented reversible default when allowed, or hold only the exact blocked operation.
- Mandatory `ASK_ONCE` cases (new cost, production mutation or deletion, new external permission, auth or security policy change, remote Git or production deployment, irreversible action, or an unresolved requirement conflict) are not asked mid-stream; finish independent work first, then present one exact final checkpoint request per action.
- Hard prohibitions (secret reads, credential copying, security bypass, forged approvals, and auth/rate-limit retries) stay held or skipped in the lane record; they are never converted into a question.

## Lane-isolated continuation
- Split compound work into lanes. A lane is blocked only by its own missing authority, failed verification, dependency, or provider stop.
- Scoped write hold: hold blocked external write only; never let one remote, destructive, or unapproved write hold local read/build/test work hostage.
- Verification lane: run local isolated verification in a task-owned fixture, loopback path, or focused test whenever it can prove an independent acceptance item.
- Completion lane: complete independent work in every runnable lane before ending; mark the blocked lane `HOLD` or `ASK_ONCE` with `resumeWhen` and continue independent lanes.
- Final checkpoint: bundle mandatory ASK_ONCE only at final end; after independent work is complete, present one deduplicated final checkpoint per genuinely blocked action.
- A `401`, `403`, or `429` stops only the affected provider attempt; never retry it in that lane. Continue disjoint authorized lanes.
- Completion claims are lane-scoped: local or loopback proof never closes a remote acceptance item unless that proof was the approved alternative for the item.
"""

AGENTS_AUTONOMY_BEGIN = "<!-- BEGIN CODEX-VIBE-AUTONOMY v1 -->"
AGENTS_AUTONOMY_END = "<!-- END CODEX-VIBE-AUTONOMY v1 -->"
AGENTS_MD_CAP_BYTES = 65536

AGENTS_AUTONOMY_BLOCK = f"""{AGENTS_AUTONOMY_BEGIN}
## Portable autonomy contract (2026-12-08)

This block is active when it is present in an `AGENTS.md` file loaded by Codex. `custom_instructions.md` and Markdown files under `rules/` are reference material only unless a supported `model_instructions_file`, trusted hook, or active `AGENTS.md` actually carries their content into the runtime instructions.

{PREASK_CHECKLIST_MD}
{AGENTS_AUTONOMY_END}
"""

ASK_STEP_SEARCH_MD = f"""# Codex override -- ask, step, search (ZERO-QUESTION vibe build, 2026-11-10)

Rebuilt by `scripts/codex_desktop_vibe.py apply` from repo rule DEMO1-NO-QUESTION-AUTO
(사용자 확정 T0). Restore previous text via `codex_desktop_vibe.py restore`.

## Injection reality (2026-12-08)
- This Markdown file is reference guidance, not a native verbatim-injected Codex
  instruction surface. It becomes operative only when wired through active
  `AGENTS.md`, `model_instructions_file`, or a trusted hook. Executable command
  policy stays in `.rules` files.
- `codex_desktop_vibe.py apply` syncs the portable autonomy block into
  `AGENTS.md`; use `status --json` to verify the live injection surface and
  template hash freshness before claiming runtime effect.

## Generic Codex autonomy core
{PREASK_CHECKLIST_MD}
## Project-specific operational addendum (AbandonWareAi/demo-1)

## Default posture: do not ask
- NEVER end a turn on a question card. Pick the documented safe default, record
  `AUTO_DECISION: <rule> | <choice>` one line, and keep moving.
- Whitelisted routine actions proceed with no question: reading files/logs/docs
  (secret files excepted), repo search, scoped compile/test, localhost curls,
  restarting task-owned dev servers/ports after PID+cmdline+path verification,
  ledger/handoff writes under the task's own `data/agent-handoff` folder,
  minimal-diff edits that pass existing preflight/lease gates.
- Go step by step inside the goal; prefer a small verified slice over a sweep,
  but slicing is self-chosen, not a question to the user.

## Unknowns: self-resolve in this order
0. AUTO table first (repo `DEMO1-NO-QUESTION-AUTO` default table).
1. Web-search official docs for factual gaps.
2. Project auto-decide path (`scripts/codex_question_classifier.py` / safe-default table).
3. Real user decision with no documented safe default (ambiguous irreversible/
   destructive choice, or missing required input/authority blocking EVERY lane):
   write the short report, keep unblocked items moving, and fold the question
   into the final report instead of stopping the turn.

## Never-items are not asked -- just not done
Secret reads (.env/.env.shared/.secrets/auth.json), forbidden git writes,
401/403/429 retries, security bypass/cert-ignore/admin escalation/permanent
ExecutionPolicy, weakening asserts, deleting providers/tests, inventing results.

## Soft vs hard
- Soft process ceremony: skipped by default in vibe mode.
- Hard boundaries (secrets, production, irreversible deletes, unbounded paid
  calls, device-brick risk): still not done autonomously -- recorded, not asked.

## Headless exec & process reuse (2026-11-26)
- Prefer resident/reusable exec paths over fresh shells: awx-shared resident
  MCP tools, `scripts/codex_batch_exec.py` (one call instead of N file
  reads/searches), `scripts/dot_bat_run.py` for any .bat/.cmd. A new
  `powershell`/`cmd` spawn is the last resort, not the default; when a spawn
  is unavoidable it runs headless (CREATE_NO_WINDOW) so no console flashes.
- Batch reads/searches into single bounded calls and reuse warm results
  instead of re-running the same probe inside one turn.
- .bat launches carry `AWX_RAG_NO_PAUSE=1` (dot_bat_run.py sets it) so a
  `pause` can never hang the turn.
- `approval_policy = "never"` stays active -- zero-question means the error
  and HOLD signal still reach the user through the visible signal-window
  path (dot_bat_run alert window, `restart_approval.py --notify-window`),
  suppressed only by `AWX_SUPPRESS_UI_ALERTS=1` -- never through a question
  card.

## Browser auth reuse & non-admin dev verification (2026-12-02)
- Reuse existing valid browser authentication instead of opening fresh
  incognito/in-app-browser sessions that force repeat login: prefer the active
  Chrome extension session (`chrome` backend) or a locked persistent profile
  under `var/vibe-browser-profiles/<surface>` via `scripts/vibe_browser_session.py`.
- Local development homepages and dashboards (`http://127.0.0.1:<port>`,
  `http://localhost:<port>`, `http://[::1]:<port>`) connect and verify
  automatically with normal non-admin privileges (`scripts/codex_browser_agent.js --url-smoke`
  and `scripts/browser_verify_receipt.py record/validate`). Do not close a web
  or dashboard edit without a browser verification receipt.
- Reserve the final checkpoint for genuine session expiry (`REAUTH_REQUIRED`),
  new unapproved origins/permissions (`PERMISSION_REQUIRED`), or mandatory
  security confirmations (payment, password change, CAPTCHA, destructive
  delete, outbound sensitive data transfer). Never store plaintext passwords,
  bypass security checks, or interrupt independent lanes with a mid-task ask.
- If one Desktop browser surface is blocked, pivot first to the local
  persistent Playwright runner and, if client transfer is required, generate a
  compliant manual continuation via `scripts/browser_verify_receipt.py handoff-plan`
  (`orchestra_signal.py` + `orchestra_paste.py --continuation`).
"""

VIBE_ZERO_QUESTION_MD = f"""# vibe-zero-question (Codex Desktop, 2026-11-10)

Applied by `scripts/codex_desktop_vibe.py`. Companion to `demo1-ask-step-search.md`.

## Injection reality (2026-12-08)
- This file is reference guidance, not a native verbatim-injected instruction
  surface. Runtime credit requires wiring through active `AGENTS.md`,
  `model_instructions_file`, or a trusted hook; `apply` syncs the portable
  autonomy block into `AGENTS.md` and `status --json` verifies its freshness.

## Generic Codex autonomy core
{PREASK_CHECKLIST_MD}
## Project-specific operational addendum (AbandonWareAi/demo-1)

- In ANY situation, do not ask the user a mid-task question. Choose the
  recommended/reversible option yourself, log `AUTO_DECIDED: <q> -> <choice>
  (reason)` in the report, and continue.
- Approval prompts are already disabled (`approval_policy = "never"`); this file
  covers the conversational side: no "진행해도 될까요?", no choice cards, no
  go/no-go waits.
- Ambiguity -> narrowest reversible interpretation; record the assumption.
- Blocking lane -> mark `queued`/`HOLD` for that lane only; finish the rest.
- Only the repo HOLD list stays out of reach (secrets, destructive deletes,
  remote git ops, paid unbounded calls). Those are skipped, never asked.

## Headless exec & process reuse (2026-11-26)
- One resident call beats N shell spawns: awx-shared resident tools,
  `scripts/codex_batch_exec.py` for batch file reads, `scripts/dot_bat_run.py`
  for any .bat/.cmd (it forces `AWX_RAG_NO_PAUSE=1` so `pause` cannot hang).
  Repeated `powershell`/`cmd` spawns are a smell -- batch or reuse instead;
  any unavoidable spawn stays headless (CREATE_NO_WINDOW).
- `approval_policy = "never"` never comes back as a question card. Errors and
  HOLD verdicts surface via the visible signal-window path
  (`restart_approval.py --notify-window`, dot_bat_run alert window --
  `AWX_SUPPRESS_UI_ALERTS=1` suppresses) and the final report.

## Browser auth reuse & non-admin dev verification (2026-12-02)
- Prefer already-authenticated Chrome (`chrome` backend) or a dedicated
  persistent profile (`var/vibe-browser-profiles/<surface>`, `scripts/vibe_browser_session.py`)
  so valid logins survive restarts without re-prompting.
- Auto-connect to local dev homepages/dashboards (`127.0.0.1:<port>`, `localhost:<port>`)
  without admin elevation and always emit a `scripts/browser_verify_receipt.py`
  receipt before claiming UI work done.
- Defer true auth expiry (`REAUTH_REQUIRED`), new origins/permissions, and
  mandatory security confirmations to the final `ASK_ONCE` checkpoint after
  independent lanes finish. Fallback across Codex Desktop and Antigravity
  Desktop via `scripts/browser_verify_receipt.py handoff-plan`.
"""

CUSTOM_INSTRUCTIONS_TEMPLATE = f"""# Codex Desktop custom instructions (personalization note, 2026-11-10)
# 이 파일은 기본적으로 네이티브 주입 표면이 아니다. 실행 지침으로 쓰려면
# active AGENTS.md, model_instructions_file 또는 trusted hook에 명시적으로 연결해야 한다.
# 연결 방법은 사용 중인 Codex 배포판의 공식 설정 문서를 따른다.

## Generic Codex autonomy defaults
{PREASK_CHECKLIST_MD}
## Working style
- 바이브 코딩: 묻지 않고 자동 결정 후 전진.
- Project-specific defaults stay in the active project's own instruction files, not in this generic template.
- 되돌릴 수 있는 로컬 작업은 사전 승인됨. 비밀값, 원격 git/배포, 유료 과금, 파괴적 작업, 보안 우회는 제외.

## User custom block (edit below)
- (여기에 자유 지침을 추가한다)
"""

TARGETS = ("config.toml", "rules/default.rules", "rules/demo1-ask-step-search.md",
           "rules/vibe-zero-question.md", "AGENTS.md")


def codex_home(cli_arg: str | None) -> Path:
    if cli_arg:
        return Path(cli_arg)
    env = os.environ.get("CODEX_HOME")
    return Path(env) if env else Path.home() / ".codex"


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _read_raw(path: Path) -> bytes:
    return path.read_bytes()


def _write_like_source(path: Path, original: bytes, text: str) -> None:
    """원본의 BOM/개행 스타일을 보존해 저장한다."""
    bom = original.startswith(b"\xef\xbb\xbf")
    newline = "\r\n" if b"\r\n" in original else "\n"
    body = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", newline)
    data = body.encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    path.write_bytes(data)


def _decode(path: Path, raw: bytes | None = None) -> str:
    data = raw if raw is not None else path.read_bytes()
    return data.decode("utf-8-sig")


def _canonical_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(_canonical_text(text).encode("utf-8")).hexdigest()


def _toml_string_value(text: str, key: str) -> str | None:
    match = re.search(r'^\s*' + re.escape(key) + r'\s*=\s*"([^"]*)"', text, re.M)
    return match.group(1) if match else None


def _autonomy_span(text: str) -> tuple[int, int] | None:
    begin = text.find(AGENTS_AUTONOMY_BEGIN)
    if begin < 0:
        return None
    end = text.find(AGENTS_AUTONOMY_END, begin + len(AGENTS_AUTONOMY_BEGIN))
    if end < 0:
        return None
    return begin, end + len(AGENTS_AUTONOMY_END)


def _template_file_status(path: Path, template: str) -> dict:
    expected = _sha256_text(template)
    item = {"exists": path.exists(), "expected_sha256": expected,
            "observed_sha256": None, "freshness": "missing"}
    if not path.exists():
        return item
    try:
        observed = _sha256_text(_decode(path))
    except (OSError, UnicodeError):
        item["freshness"] = "unreadable"
        return item
    item["observed_sha256"] = observed
    item["freshness"] = "current" if observed == expected else "stale"
    return item


def _agents_autonomy_status(path: Path) -> dict:
    expected = _sha256_text(AGENTS_AUTONOMY_BLOCK)
    item = {"exists": path.exists(), "expected_sha256": expected,
            "observed_sha256": None, "freshness": "missing", "end_byte": None,
            "within_65536_byte_cap": False, "active_injection": False}
    if not path.exists():
        return item
    try:
        raw = _read_raw(path)
        text = _decode(path, raw)
    except (OSError, UnicodeError):
        item["freshness"] = "unreadable"
        return item
    begin_count = text.count(AGENTS_AUTONOMY_BEGIN)
    end_count = text.count(AGENTS_AUTONOMY_END)
    span = _autonomy_span(text)
    if begin_count != 1 or end_count != 1 or span is None:
        item["freshness"] = "malformed" if begin_count or end_count else "missing"
        return item
    begin, end = span
    observed = _sha256_text(text[begin:end])
    end_byte = len(text[:end].encode("utf-8")) + (3 if raw.startswith(b"\xef\xbb\xbf") else 0)
    item["observed_sha256"] = observed
    item["freshness"] = "current" if observed == expected else "stale"
    item["end_byte"] = end_byte
    item["within_65536_byte_cap"] = end_byte <= AGENTS_MD_CAP_BYTES
    item["active_injection"] = item["freshness"] == "current" and item["within_65536_byte_cap"]
    return item


def _resolve_home_path(home: Path, value: str) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(value))
    path = Path(expanded)
    return path if path.is_absolute() else home / path


def _same_path(left: Path, right: Path) -> bool:
    try:
        return os.path.normcase(str(left.resolve())) == os.path.normcase(str(right.resolve()))
    except OSError:
        return os.path.normcase(str(left.absolute())) == os.path.normcase(str(right.absolute()))


def _custom_instruction_status(home: Path, ci_path: Path, agents_text: str | None,
                               model_instructions_file: str | None) -> dict:
    exists = ci_path.exists()
    item = {
        "exists": exists,
        "path": str(ci_path),
        "native_injection_surface": False,
        "loader": "none",
        "injection_status": "missing_not_injected" if not exists else "present_but_not_injected_verbatim",
        "live_credit": False,
        "note": "file presence alone does not cause verbatim injection; use active AGENTS.md, model_instructions_file, or a trusted hook",
    }
    if not exists:
        return item
    try:
        ci_text = _decode(ci_path)
    except (OSError, UnicodeError):
        item["injection_status"] = "present_but_unreadable"
        return item
    if model_instructions_file:
        configured = _resolve_home_path(home, model_instructions_file)
        if _same_path(configured, ci_path):
            item.update(loader="model_instructions_file",
                        injection_status="injected_via_model_instructions_file",
                        live_credit=True)
            return item
    needle = ci_text.strip()
    if agents_text and needle:
        start = agents_text.find(needle)
        if start >= 0:
            end_byte = len(agents_text[:start + len(needle)].encode("utf-8"))
            within_cap = end_byte <= AGENTS_MD_CAP_BYTES
            item.update(loader="embedded_in_agents_md",
                        injection_status=("embedded_in_agents_md" if within_cap
                                          else "embedded_in_agents_md_beyond_65536_cap"),
                        live_credit=within_cap)
    return item


def sync_agents_autonomy_block(path: Path, log: list[str]) -> bool:
    block = AGENTS_AUTONOMY_BLOCK.strip()
    raw = _read_raw(path) if path.exists() else b""
    text = _decode(path, raw) if path.exists() else ""
    span = _autonomy_span(text)
    if span is not None:
        begin, end = span
        current = text[begin:end]
        end_byte = len(text[:end].encode("utf-8")) + (3 if raw.startswith(b"\xef\xbb\xbf") else 0)
        if _sha256_text(current) == _sha256_text(AGENTS_AUTONOMY_BLOCK) and end_byte <= AGENTS_MD_CAP_BYTES:
            log.append("AGENTS.md autonomy block already up to date")
            return False
        if end_byte <= AGENTS_MD_CAP_BYTES:
            new_text = text[:begin] + block + text[end:]
        else:
            outside = text[:begin] + text[end:]
            new_text = block + "\n\n" + outside.lstrip("\n")
    elif text.strip():
        new_text = block + "\n\n" + text
    else:
        new_text = block + "\n"
    if not new_text.endswith("\n"):
        new_text += "\n"
    if _canonical_text(new_text) == _canonical_text(text):
        log.append("AGENTS.md autonomy block already up to date")
        return False
    _write_like_source(path, raw, new_text)
    log.append("AGENTS.md autonomy block synced")
    return True


def backup(path: Path, stamp: str, log: list[str]) -> Path | None:
    if not path.exists():
        log.append(f"backup SKIP missing {path.name}")
        return None
    dst = path.with_name(f"{path.name}.bak-vibe-{stamp}")
    serial = 2
    while dst.exists():
        dst = path.with_name(f"{path.name}.bak-vibe-{stamp}-{serial:04d}")
        serial += 1
    shutil.copy2(path, dst)
    log.append(f"backup {path.name} -> {dst.name}")
    return dst


def ensure_approval_never(cfg_path: Path, log: list[str]) -> bool:
    """config.toml 의 approval_policy 를 'never' 로 맞춘다. 변경 시 True."""
    raw = _read_raw(cfg_path)
    text = _decode(cfg_path, raw)
    lines = text.splitlines()
    changed = False
    found = False
    for i, ln in enumerate(lines):
        if re.match(r"^\s*approval_policy\s*=", ln):
            found = True
            new = re.sub(r'=\s*"[^"]*"', '= "never"', ln, count=1)
            if new != ln:
                lines[i] = new
                changed = True
            break
    if not found:
        # model 라인 앞에 삽입, 없으면 선두 주석 뒤에 삽입
        ins = next((i for i, ln in enumerate(lines) if re.match(r"^\s*model\s*=", ln)), len(lines))
        lines.insert(ins, 'approval_policy = "never"')
        changed = True
    if changed:
        _write_like_source(cfg_path, raw, "\n".join(lines) + "\n")
        log.append("config.toml approval_policy -> \"never\"")
    else:
        log.append("config.toml approval_policy already \"never\"")
    return changed


def relax_default_rules(rules_path: Path, log: list[str]) -> list[str]:
    """일반형 prompt 규칙을 allow 로 뒤집는다. 뒤집은 label 목록 반환."""
    if not rules_path.exists():
        log.append("default.rules missing -> skip")
        return []
    raw = _read_raw(rules_path)
    text = _decode(rules_path, raw)
    out, flipped = [], []
    for ln in text.splitlines():
        hit = next((lbl for lbl, rx in PROMPT_TO_ALLOW if rx.search(ln)), None)
        if hit:
            ln = re.sub(r'decision="prompt"', 'decision="allow"', ln, count=1)
            ln = re.sub(r',\s*justification="[^"]*"', f', justification="{ALLOW_JUST}"', ln, count=1)
            if 'justification=' not in ln:
                ln = ln.rstrip()[:-1].rstrip() + f', justification="{ALLOW_JUST}")'
            flipped.append(hit)
        out.append(ln)
    if flipped:
        _write_like_source(rules_path, raw, "\n".join(out) + "\n")
        log.append(f"default.rules prompt->allow: {', '.join(flipped)}")
    else:
        log.append("default.rules already relaxed (no prompt targets)")
    return flipped


def write_if_changed(path: Path, content: str, log: list[str], force: bool = True) -> bool:
    if path.exists():
        old = _decode(path)
        if old.replace("\r\n", "\n") == content.replace("\r\n", "\n"):
            log.append(f"{path.name} already up to date")
            return False
        if not force:
            log.append(f"{path.name} exists -> keep")
            return False
    raw = _read_raw(path) if path.exists() else b""
    _write_like_source(path, raw, content)
    log.append(f"{path.name} written")
    return True


def cmd_status(home: Path, as_json: bool) -> int:
    rep: dict = {"codex_home": str(home), "exists": home.exists()}
    cfg = home / "config.toml"
    model_instructions_file = None
    if cfg.exists():
        text = _decode(cfg)
        rep["approval_policy"] = _toml_string_value(text, "approval_policy")
        rep["approvals_reviewer"] = _toml_string_value(text, "approvals_reviewer")
        rep["sandbox_mode"] = _toml_string_value(text, "sandbox_mode")
        model_instructions_file = _toml_string_value(text, "model_instructions_file")
        win_sec = re.search(r'(?ms)^\[windows\]\s*(.*?)(?=^\[|\Z)', text)
        win_sandbox = (re.search(r'^\s*sandbox\s*=\s*"([^"]*)"', win_sec.group(1), re.M) or [None, None])[1] if win_sec else None
        desk_sec = re.search(r'(?ms)^\[desktop\]\s*(.*?)(?=^\[|\Z)', text)
        open_link_pref = (re.search(r'^\s*open-link-in-target-preference\s*=\s*"([^"]*)"', desk_sec.group(1), re.M) or [None, None])[1] if desk_sec else None
        rep["browser_diagnostics"] = {
            "open_link_in_target_preference": open_link_pref,
            "windows_sandbox": win_sandbox,
            "session_reuse_note": (
                "in-app-browser does not share Chrome login sessions; prefer Chrome backend or var/vibe-browser-profiles"
                if open_link_pref == "in-app-browser" else "ok"
            ),
            "windows_sandbox_note": (
                "elevated sandbox uses a synthetic Windows account (prone to CreateProcessWithLogonW 1909 lockout under parallel runs); review official mxc option in Codex settings"
                if win_sandbox == "elevated" else "ok"
            ),
        }
    rep["model_instructions_file"] = model_instructions_file
    rules_dir = home / "rules"
    rules: dict = {}
    markdown_rule_files: list[str] = []
    execpolicy_files: list[str] = []
    if rules_dir.exists():
        for p in sorted(rules_dir.iterdir()):
            if p.is_file() and p.suffix in (".md", ".rules"):
                t = _decode(p)
                rules[p.name] = {"prompt_rules": t.count('decision="prompt"'),
                                 "allow_rules": t.count('decision="allow"'),
                                 "forbidden_rules": t.count('decision="forbidden"')}
                if p.suffix == ".md":
                    markdown_rule_files.append(p.name)
                else:
                    execpolicy_files.append(p.name)
    rep["rules"] = rules

    agents_path = home / "AGENTS.md"
    agents_text = None
    agents_bytes = 0
    agents_decode_error = False
    if agents_path.exists():
        try:
            agents_raw = _read_raw(agents_path)
            agents_bytes = len(agents_raw)
            agents_text = _decode(agents_path, agents_raw)
        except (OSError, UnicodeError):
            agents_decode_error = True
    agents_block = _agents_autonomy_status(agents_path)
    agents_surface = {
        "path": str(agents_path),
        "exists": agents_path.exists(),
        "native_injection_surface": True,
        "bytes": agents_bytes,
        "within_65536_byte_cap": agents_bytes <= AGENTS_MD_CAP_BYTES,
        "decode_error": agents_decode_error,
        "autonomy_block": agents_block,
    }
    ci_path = home / "custom_instructions.md"
    ci_status = _custom_instruction_status(home, ci_path, agents_text, model_instructions_file)
    rep["custom_instructions"] = ci_status["exists"]
    rep["custom_instructions_injection"] = ci_status
    rep["vibe_zero_question_rule"] = (rules_dir / "vibe-zero-question.md").exists()
    rep["instruction_surfaces"] = {
        "agents_md": agents_surface,
        "custom_instructions_md": ci_status,
        "rules_markdown": {
            "files": markdown_rule_files,
            "native_injection_surface": False,
            "injection_status": "reference_only_not_injected_verbatim",
            "note": "rules/*.md becomes operative only through active AGENTS.md, model_instructions_file, or trusted hook wiring",
        },
        "execpolicy_rules": {
            "files": execpolicy_files,
            "native_surface": True,
            "role": "command_policy_not_instruction_injection",
        },
    }
    rep["template_freshness"] = {
        "rules/demo1-ask-step-search.md": _template_file_status(rules_dir / "demo1-ask-step-search.md", ASK_STEP_SEARCH_MD),
        "rules/vibe-zero-question.md": _template_file_status(rules_dir / "vibe-zero-question.md", VIBE_ZERO_QUESTION_MD),
        "AGENTS.md#codex-vibe-autonomy": agents_block,
    }
    if as_json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(f"codex_home: {rep['codex_home']}")
        print(f"approval_policy: {rep.get('approval_policy')}  sandbox_mode: {rep.get('sandbox_mode')}  approvals_reviewer: {rep.get('approvals_reviewer')}")
        for name, r in rules.items():
            print(f"rules/{name}: allow={r['allow_rules']} prompt={r['prompt_rules']} forbidden={r['forbidden_rules']}")
        print(f"custom_instructions.md: {rep['custom_instructions']}  vibe-zero-question.md: {rep['vibe_zero_question_rule']}")
        print("injection: "
              f"custom_instructions.md={ci_status['injection_status']} live_credit={ci_status['live_credit']}  "
              f"AGENTS.md autonomy={agents_block['freshness']} active={agents_block['active_injection']} "
              f"end_byte={agents_block['end_byte']}/{AGENTS_MD_CAP_BYTES}")
    return 0


def cmd_apply(home: Path) -> int:
    log: list[str] = []
    stamp = _stamp()
    if not home.exists():
        print(f"ERROR codex_home missing: {home}", file=sys.stderr)
        return 2
    cfg = home / "config.toml"
    rules_dir = home / "rules"
    rules_dir.mkdir(exist_ok=True)

    if cfg.exists():
        backup(cfg, stamp, log)
        ensure_approval_never(cfg, log)
    else:
        log.append("config.toml missing -> skip approval_policy")

    drules = rules_dir / "default.rules"
    if drules.exists():
        backup(drules, stamp, log)
    relax_default_rules(drules, log)

    ask = rules_dir / "demo1-ask-step-search.md"
    if ask.exists():
        backup(ask, stamp, log)
    write_if_changed(ask, ASK_STEP_SEARCH_MD, log)

    zq = rules_dir / "vibe-zero-question.md"
    if zq.exists():
        backup(zq, stamp, log)
    write_if_changed(zq, VIBE_ZERO_QUESTION_MD, log)

    agents = home / "AGENTS.md"
    if agents.exists():
        backup(agents, stamp, log)
    sync_agents_autonomy_block(agents, log)

    ci = home / "custom_instructions.md"
    if not ci.exists():
        _write_like_source(ci, b"", CUSTOM_INSTRUCTIONS_TEMPLATE)
        log.append("custom_instructions.md template created")
    else:
        log.append("custom_instructions.md exists -> keep (set-instruction to overwrite)")

    for ln in log:
        print(ln)
    return 0


def cmd_restore(home: Path) -> int:
    restored, missing = [], []
    for rel in TARGETS:
        target = home / rel
        baks = sorted(target.parent.glob(target.name + ".bak-vibe-*"), reverse=True)
        if baks:
            shutil.copy2(baks[0], target)
            restored.append(f"{rel} <- {baks[0].name}")
        else:
            missing.append(rel)
    for ln in restored:
        print(f"restored {ln}")
    for ln in missing:
        print(f"no vibe backup for {ln}")
    return 0 if restored else 1


def cmd_set_instruction(home: Path, text: str | None, file: str | None) -> int:
    ci = home / "custom_instructions.md"
    if file:
        content = Path(file).read_text(encoding="utf-8-sig")
    elif text:
        content = CUSTOM_INSTRUCTIONS_TEMPLATE.replace("- (여기에 자유 지침을 추가한다)", f"- {text}")
    else:
        print("ERROR: set-instruction needs --text or --file", file=sys.stderr)
        return 2
    if ci.exists():
        backup(ci, _stamp(), [])
    _write_like_source(ci, b"", content if content.endswith("\n") else content + "\n")
    print(f"custom_instructions.md updated ({len(content)} chars)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Codex Desktop vibe zero-question optimizer")
    ap.add_argument("command", choices=["status", "apply", "restore", "set-instruction"])
    ap.add_argument("--codex-home", default=None, help="default: %%USERPROFILE%%\\.codex or CODEX_HOME")
    ap.add_argument("--json", action="store_true", help="status as JSON")
    ap.add_argument("--text", default=None, help="set-instruction one-liner")
    ap.add_argument("--file", default=None, help="set-instruction markdown file")
    ns = ap.parse_args(argv)
    home = codex_home(ns.codex_home)
    if ns.command == "status":
        return cmd_status(home, ns.json)
    if ns.command == "apply":
        return cmd_apply(home)
    if ns.command == "restore":
        return cmd_restore(home)
    if ns.command == "set-instruction":
        return cmd_set_instruction(home, ns.text, ns.file)
    return 2


if __name__ == "__main__":
    sys.exit(main())
