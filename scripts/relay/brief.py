"""relay brief — render PASTE_<AGENT>_<topic>_<yyyymmdd>.txt for a queue item,
lint it with the existing scripts/brief_lint.py, hand off per adapter config.

Handoff kinds:
  file_drop    copy brief into the adapter dir (sha12 recorded)
  dispatch     record Preview command; a real run is human/config-gated only
  queue_append append one '- [ ]' line to data/agent-queue/devin.md
  none         record only
"""
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from . import core

try:
    import brief_lint  # scripts/ is on sys.path via core
except Exception:  # pragma: no cover
    brief_lint = None

GUARD_BUDGET_CLAUSE = (
    "Acceptance가 요구하지 않는 새 가드 추가 금지. 가드 예산: 지시서당 신규 가드 "
    "최대 1개, 초과분은 PROPOSAL 절로만."
)

STANDING_RULES = [
    "git push/pull/commit/add -A/reset 금지 (로컬 커밋도 이 지시서 범위 밖)",
    ".env/.secrets/토큰 열람·출력 금지",
    "메인 18180 재시작 금지, 라이브 LLM 호출 상한 0회",
    "Acceptance에 없는 항목은 NOT_RUN으로 보고",
    "수정 전 source_edit_session lease + work_journal/checkpoint 절차 준수",
]


def _slug(text: str, n: int = 40) -> str:
    words = re.sub(r"[^A-Za-z0-9가-힣_-]+", "-", (text or "")).strip("-").lower()
    return (words or "item")[:n].strip("-")


def _tag_for(cfg: dict, agent: str) -> str:
    adapter = (cfg.get("adapters") or {}).get(agent) or {}
    return adapter.get("brief_agent_tag") or agent.upper()


def render_brief(cfg: dict, rec: dict) -> str:
    """Render the directive text for one queue record."""
    agent = rec.get("owner") or "unassigned"
    tag = _tag_for(cfg, agent)
    targets = rec.get("targets") or ["(범위 확인 필요)"]
    evidence = rec.get("evidence") or ["(없음)"]
    lines = [
        "[ANTI-STOP] 이 지시서는 읽고 끝내는 게 아니라 아래 작업을 실제로 하고 Acceptance를 채워 보고해야 끝납니다.",
        f"@demo1-project-root @demo1-work-ledger — 참조 .agents/skills/demo1-relay-collector/SKILL.md",
        f"# RELAY {rec.get('id')} → {tag} ({rec.get('role')})",
        "",
        "## 0. 한 줄 목표",
        core.mask(str(rec.get("claim") or "(claim 없음)")),
        "",
        "## 1. 대상 / 근거",
        "대상:",
    ]
    lines += [f"- {t}" for t in targets[:8]]
    lines.append("근거:")
    lines += [f"- {e}" for e in evidence[:6]]
    lines += [
        f"- 원본 보고: {rec.get('raw_ref')}",
        f"- inbox 항목: {rec.get('source_item')} (source={rec.get('source_agent')}, severity={rec.get('severity')})",
        "",
        "## 상시 제약",
    ]
    lines += [f"- {r}" for r in STANDING_RULES]
    if tag == "CODEX":
        lines.append(f"- {GUARD_BUDGET_CLAUSE}")
    lines += [
        "",
        "## Acceptance",
        f"A1 {rec.get('id')} 의 claim을 검증하고 PASS/FAIL/NOT_RUN 근거를 보고",
        "A2 기존 회귀(관련 focused 테스트) PASS, 비밀값·push·18180 재시작 0",
        "",
        "## 보고 형식",
        "외부 API: <0회 | 호출 n회>",
        "상태: DONE | PARTIAL | HOLD",
        "A1~A2: PASS/FAIL/NOT_RUN + 근거",
        "",
        "[ANTI-STOP] Acceptance를 다 채우기 전에는 멈추지 마세요.",
        "",
    ]
    return "\n".join(lines)


def lint_pass(text: str, name: str):
    """Run existing brief_lint; return (ok, findings)."""
    if brief_lint is None:
        return None, [{"id": "lint-unavailable", "severity": "WARN"}]
    try:
        result = brief_lint.lint_text(text, name=name)
    except Exception as exc:  # noqa: BLE001
        return False, [{"id": "lint-error", "severity": "FAIL", "message": str(exc)[:120]}]
    return result.get("verdict") != "FAIL", result.get("findings", [])


def append_devin_queue(root: Path, line: str) -> bool:
    """Append one '- [ ]' line after the last queue item under '## 큐'."""
    try:
        import devin_queue  # reuse load/save (scripts/ on sys.path)
    except Exception:
        devin_queue = None
    path = Path(root) / core.QUEUE_MD
    if not path.is_file():
        return False
    if devin_queue is not None:
        lines, newline, start = devin_queue.load(path)
    else:
        text = path.read_text(encoding="utf-8-sig")
        newline = "\r\n" if "\r\n" in text else "\n"
        lines = text.splitlines()
        start = 0
    item_re = re.compile(r"^\s*-\s*\[[ x~]\]")
    last = -1
    for i in range(start, len(lines)):
        if item_re.match(lines[i]):
            last = i
    if last < 0:
        lines.append(line)
    else:
        lines.insert(last + 1, line)
    if devin_queue is not None:
        devin_queue.save(path, lines, newline)
    else:
        path.write_bytes((newline.join(lines) + newline).encode("utf-8"))
    return True


def do_handoff(root: Path, cfg: dict, rec: dict, brief_path: Path) -> dict:
    agent = rec.get("owner") or ""
    adapter = (cfg.get("adapters") or {}).get(agent) or {}
    handoff = adapter.get("handoff") or {"kind": "none"}
    kind = handoff.get("kind", "none")
    out = {"kind": kind, "ok": False}
    if kind == "file_drop":
        dest_dir = Path(os.path.expandvars(handoff.get("dir", "")))
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / brief_path.name
            shutil.copy2(brief_path, dest)
            out.update(ok=True, dest=str(dest), sha12=core.sha12(dest))
        except OSError as exc:
            out.update(error=str(exc)[:160])
    elif kind == "queue_append":
        try:
            digest = core.sha12(brief_path)
        except OSError:
            digest = "?"
        src = rec.get("source_agent") or "relay"
        line = f"- [ ] {brief_path.name} | {digest} | P2 | relay:{src} | open"
        ok = append_devin_queue(root, line)
        out.update(ok=ok, queue=core.QUEUE_MD, line=line)
    elif kind == "dispatch":
        script = handoff.get("script", "")
        preview = handoff.get("preview_flag", "-Preview")
        out.update(
            ok=True,
            dispatch="manual",
            preview_command=f'powershell -NoProfile -ExecutionPolicy Bypass -File "{script}" -Brief "{brief_path}" {preview}',
            dispatch_command=f'powershell -NoProfile -ExecutionPolicy Bypass -File "{script}" -Brief "{brief_path}"',
        )
        if handoff.get("auto_run") and script and Path(script).is_file():
            try:
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                     "-File", script, "-Brief", str(brief_path), preview],
                    capture_output=True, text=True, timeout=60,
                )
                out["preview_exit"] = proc.returncode
                out["preview_out"] = core.mask(proc.stdout[-400:]) if proc.stdout else ""
            except (OSError, subprocess.TimeoutExpired) as exc:
                out["preview_exit"] = None
                out["preview_error"] = str(exc)[:160]
    else:
        out.update(ok=True, note="handoff:none")
    return out


def cmd_brief(root: Path, cfg: dict, item_id: str) -> tuple[dict, int]:
    state = core.state_dir(root)
    queue = core.read_jsonl(state / core.QUEUE)
    rec = next((r for r in queue if r.get("id") == item_id
                or r.get("source_item") == item_id), None)
    if rec is None:
        return {"schema": "awx.relay-brief.v1", "ok": False, "reason": "queue-item-not-found",
                "id": item_id}, 2
    text = render_brief(cfg, rec)
    tag = _tag_for(cfg, rec.get("owner") or "")
    day = dt.datetime.now(core.KST).strftime("%Y%m%d")
    name = f"PASTE_{tag}_{_slug(str(rec.get('claim')))}_{day}.txt"
    outdir = state / core.BRIEFS
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / name
    path.write_text(text, encoding="utf-8")

    ok, findings = lint_pass(text, str(path))
    result = {
        "schema": "awx.relay-brief.v1",
        "id": rec["id"],
        "brief": str(path),
        "lint": "PASS" if ok else ("FAIL" if ok is False else "SKIPPED"),
        "lint_findings": [f.get("id") for f in findings if f.get("severity") == "FAIL"],
    }
    if not ok:
        result["handoff"] = {"kind": "blocked", "reason": "lint-fail"}
        return result, 1
    rec["brief"] = core.rel_to_root(root, path)
    rec["state"] = "DISPATCHED"
    rec["updatedAtKst"] = core.kst_now()
    result["handoff"] = do_handoff(root, cfg, rec, path)
    rec["handoff"] = result["handoff"]
    core.write_jsonl(state / core.QUEUE, queue)
    return result, 0
