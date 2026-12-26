"""orchestra_paste.py — render a paste-ready brief for the routed agent.

Reads a routed awx.orchestra-signal.v1 signal and writes
  var/orchestra/outbox/PASTE_<AGENT>_<topic>_<yyyymmdd>.txt
  or PASTE_AGY_<signal-id>_<topic>_<yyyymmdd>.txt for manual Antigravity handoff,
plus a `말로:` one-liner the user can type into that agent's chat.

This tool NEVER sends anything anywhere — it only writes the local file and
prints the 말로 line. Actual keys/passwords are never included; forbidden
list and cost order are embedded in every template.
"""
import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

from agy_native_policy import native_model_excluded
from night_learning_recall import recall
from orchestra_route import decide, next_agent, overlap_warnings
from orchestra_signal import (
    GIT_MEMORY_RESTORE_REQUIRED, NATIVE_WRITE_ROLES, git_memory_only, iter_signals, secret_free, validate_signal,
)

SCHEMA = "awx.orchestra-paste.v1"

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        pass
DEFAULT_STORE = "data/agent-handoff/orchestra"
DEFAULT_RULES = "scripts/fixtures/orchestra/route-rules.json"
DEFAULT_OUTDIR = "var/orchestra/outbox"
VOICE_DRAFT_SCHEMA = "awx.g2.voice-drafts.v1"
VOICE_DRAFT_LIMIT = 1024 * 1024

COST_ORDER_TEXT = "비용 순서: Codex 크레딧 → 외부 유료 → 무료 → Ollama 마지막"

FORBIDDEN = [
    "push/pull/commit, git add -A, reset/checkout/restore/stash/clean, git remote 변경",
    "전체 테스트 스위트·Gradle 실행, 서버 시작·재시작",
    ".env/.secrets/토큰 열람·출력, PROTO_OPEN·admin 강화",
    "DB 스키마 변경·데이터셋 삭제, chat.js 수정, 제품 소스 수정(비소유자)",
    "다른 세션 lease·hunk·ledger 수정, 전역 에이전트 설정 수정",
    "skip-permissions/full-access 모드 권장, gptpro_pack.py 직접 실행(사용자 전용)",
    "유료 API·웹서치 실제 호출(허용 예산 범위 밖), 다른 에이전트 창·방·DM 자동 게시",
    "native glm_worker 사용, mock을 라이브 PASS로 보고",
]


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_continuation(path, body):
    try:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(body)
    except FileExistsError:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 128 * 1024:
            raise ValueError("continuation-output-conflict") from None
        if path.read_text(encoding="utf-8", errors="replace") != body:
            raise ValueError("continuation-output-conflict") from None


def find_signal(root, store, ref, *, stored_only=False):
    if not stored_only:
        path = Path(ref)
        if path.is_file():
            return load_json(path)
    base = Path(root) / store
    for part in ("inbox", "outbox"):
        hits = sorted((base / part).glob("*/" + ref + ".json"))
        if hits:
            return load_json(hits[0])
    hit = base / "archive" / (ref + ".json")
    if hit.is_file():
        return load_json(hit)
    raise FileNotFoundError("signal-not-found:" + ref)


def slug(text):
    text = re.sub(r"[^0-9A-Za-z가-힣]+", "-", (text or "")[:40]).strip("-").lower()
    return text or "signal"


def files_block(sig):
    files = sig.get("files") or []
    if not files:
        return "(지정된 파일 없음 — 범위는 신호 summary/notes 참조)"
    return "\n".join("- " + f for f in files)


def signal_block(sig):
    return (
        f"## 신호\n"
        f"- id: {sig.get('id')} / parentId: {sig.get('parentId') or '-'}\n"
        f"- kind: {sig.get('kind')} / lane: {sig.get('lane')} / priority: {sig.get('priority')}\n"
        f"- evidenceTier: {sig.get('evidenceTier')} / status: {sig.get('status')}\n"
        f"- 요약: {sig.get('summary')}\n"
        f"- 예산: 라이브 호출 {sig.get('budget', {}).get('liveCalls', 0)}, "
        f"재시작 {sig.get('budget', {}).get('restarts', 0)}\n"
        f"\n## 대상 파일\n{files_block(sig)}\n"
    )


def common_tail(agent):
    return (
        f"\n## 공통 금지(모든 에이전트)\n"
        + "\n".join("- " + f for f in FORBIDDEN)
        + f"\n\n{COST_ORDER_TEXT}\n"
        + "실제 키·비밀번호는 절대 포함하지 않는다. mock·dry-run 결과를 '확인됨'으로 보고하지 않는다.\n"
        + f"응답 첫 줄 형식: `외부 API: n회, 웹서치 n회, 재시작 n`\n"
    )


def validate_continuation(agent, sig, parent):
    if agent not in ("agy", "codex"):
        raise ValueError("continuation-requires-agy-or-codex")
    errors = validate_signal(sig)
    if errors:
        raise ValueError("invalid-continuation-signal:" + ",".join(errors))
    if sig.get("continuation") is not True or sig["status"] == "dropped":
        raise ValueError("continuation-requires-active-development-signal")
    sender = "codex" if agent == "agy" else "agy"
    if sig["from"] != sender or sig["kind"] not in ("codex-brief", "patch-report", "verify-finding"):
        raise ValueError("continuation-requires-development-signal-from-previous-client")
    if "methodPolicy" in sig:
        raise ValueError("continuation-requires-normal-method-policy-route")
    if sig["parentId"] and (validate_signal(parent) or parent["id"] != sig["parentId"]
                            or parent["fromTask"] != sig["fromTask"]):
        raise ValueError("continuation-parent-task-mismatch")
    return sender


def check_current_continuation(root, store, sig):
    """Check explicit successor links, including registrations made with --parent."""
    children = sig.get("children", [])
    if (not isinstance(children, list) or len(children) > 50
            or any(not isinstance(sid, str) or not re.fullmatch(r"[0-9a-f]{12}", sid) for sid in children)
            or len(set(children)) != len(children)):
        raise ValueError("continuation-child-links-invalid")
    linked, siblings = {}, set()
    for child, path in iter_signals(Path(root) / store):
        if not isinstance(child, dict):
            continue
        sid = path.stem
        if child.get("parentId") == sig["id"]:
            if validate_signal(child) or child["id"] != sid or sid in linked:
                raise ValueError("continuation-child-link-mismatch")
            linked[sid] = child
        elif (child.get("id") != sig["id"] and child.get("continuation") is True
              and child.get("status") in ("new", "routed", "in-progress")
              and all(child.get(k) == sig[k] for k in ("parentId", "fromTask", "from"))):
            if validate_signal(child) or child["id"] != sid or sid in siblings:
                raise ValueError("continuation-sibling-link-mismatch")
            siblings.add(sid)
    if not set(children).issubset(linked):
        raise ValueError("continuation-child-link-mismatch")
    successors = sorted(sid for sid, child in linked.items()
                        if child.get("continuation") is True and child["fromTask"] == sig["fromTask"]
                        and child["from"] in ("agy", "codex") and child["status"] != "dropped")
    status = "superseded" if successors else "ambiguous" if siblings else sig["status"]
    return {"current": not successors and status in {"new", "routed", "in-progress"},
            "status": status, "successorIds": successors, "siblingIds": sorted(siblings), "signalId": sig["id"],
            "taskId": sig["fromTask"], "signalStore": Path(store).as_posix()}


def native_work_block(profile):
    work = {
        "coordinate": ("의존성을 정리하고 직접 처리할 범위를 먼저 선택합니다. "
                       "독립 작업은 기존 관리 큐 담당자에게 하나의 계획으로 인계합니다."),
        "direct": ("공식 세션에서 분석·수정·터미널 검증을 직접 맡습니다. "
                   "수정 전 대상 파일 해시와 작업 범위 리스를 확인합니다."),
        "measure": ("같은 입력과 수락 조건으로 읽기 전용 측정을 수행합니다. "
                    "파일 변경과 작업 위임을 보류합니다."),
    }
    role = profile["role"]
    work_role = {"main-orchestrator": "coordinate", "sub-dealer": "direct"}.get(role, role)
    pairing = ""
    if "requestedExecutorModel" in profile:
        pairing = (
            f"- 플래너 추론 강도 `{profile['requestedPlannerEffort']}` / 희망 실행자 "
            f"`{profile['requestedExecutorModel']}`. Hydrogen의 추론 강도는 작업 범위에 맞게 선택합니다.\n"
        )
    return (
        "\n## Antigravity 실행 요청\n"
        f"- 역할 `{profile['role']}` / 모드 `{profile['mode']}` / 희망 모델 `{profile['requestedModel']}`\n"
        f"{pairing}"
        f"- {work[work_role]}\n"
        "- 공식 모델 선택기와 현재 계정 가용성을 확인합니다. 모델을 사용할 수 없는 경우 사유를 기록하고 작업 소유권을 확인합니다.\n"
        "- 범위와 부모 신호를 기존 `orchestra_resume.py freeze` / `check` 절차로 연결합니다. "
        "로컬 검사와 결정론적 도구는 맡은 세션에서 실행합니다.\n"
        "- 실제 모델, 플래너·실행자, 실행 영수증 및 미관측 값을 구분해 반환합니다. "
        "적용 전에는 작성자와 다른 세션이 독립 검증합니다.\n"
    )


def check_native_scope(root, store, sig):
    from orchestra_resume import safe_file

    profile = sig["nativeProfile"]
    for name in sig["files"]:
        safe_file(Path(root).resolve(), name)
    if profile["role"] in NATIVE_WRITE_ROLES and any(
            row["type"] == "lease-overlap" or row.get("otherStatus") == "in-progress"
            or (row.get("otherNativeDirect") and row.get("otherStatus") in ("new", "routed"))
            for row in overlap_warnings(root, store, sig)):
        raise ValueError("native-continuation-scope-busy")


def _catalog_handoff_hint(root, sig):
    if root is None:
        return ""
    base = Path(root).resolve()
    if not (base / "docs" / "kb" / "historical-dev-knowledge-catalog.json").is_file():
        return ""
    try:
        try:
            import dev_knowledge_catalog as dkc
        except ImportError:
            from scripts import dev_knowledge_catalog as dkc
        ask_parts = [str(sig.get("summary") or "").strip(), *(str(f) for f in (sig.get("files") or [])[:4])]
        ask = " ".join(p for p in ask_parts if p).strip() or "Codex Desktop 기억 인계"
        res = dkc.query_catalog(base, ask=ask, targets=list(sig.get("files") or ()), limit=2, max_bytes=900)
        if res.get("status") == "ok" and res.get("entries"):
            return dkc.format_compact_digest(res, max_bytes=380)
    except Exception:
        return ""
    return ""


def render_continuation(agent, sig, parent=None, *, signal_store=DEFAULT_STORE, root=None, state_out=None):
    """Render a manual development handoff using an existing Orchestra signal."""
    sender = validate_continuation(agent, sig, parent)
    if root is not None:
        current = check_current_continuation(root, signal_store, sig)
        if state_out is not None:
            state_out.update(current)
    if "nativeProfile" in sig:
        if root is None:
            raise ValueError("native-continuation-root-required")
        if not current["current"]:
            raise ValueError("native-continuation-not-current")
        check_native_scope(root, signal_store, sig)

    context = "\n".join(
        f"- {field}: {json.dumps(sig[field], ensure_ascii=False)}"
        for field in ("fromTask", "toTask", "lastCheckpoint", "ownedChanges", "openItems", "findings")
        if sig[field]
    )
    practice = recall(root, context=f"{sig.get('summary') or ''}\n{sig['notes']}") if root is not None else None
    cat_hint = _catalog_handoff_hint(root, sig)
    body = (
        "[개발 작업 수동 인계]\n" + signal_block(sig)
        + f"\n## 작업 연결\n- 이전 환경 {sender} / 받을 환경 {agent}\n{context}\n"
        + f"- signalStore: {json.dumps(signal_store, ensure_ascii=False)}\n"
        + "- Codex / Antigravity / Skydive: run --check-current before resuming. If current=false, use this for review only. "
        + "Match original task/run IDs and input hashes. Reuse valid checks and never resubmit a pending run.\n"
        + (native_work_block(sig["nativeProfile"]) if agent == "agy" and "nativeProfile" in sig else "")
        + "\n## 재개 기록\n" + sig["notes"].strip() + "\n"
        + "\n## 외부 보조 기억 진입점\n"
        + "- Hub/인계: `docs/kb/GITHUB_MEMORY_HUB.ko.md` · `docs/kb/CODEX_DESKTOP_MEMORY_HANDOFF.ko.md`\n"
        + "- 조건부 검색(~7ms): `python -B scripts/dev_knowledge_catalog.py conditional-recall --ask \"<요청>\" --json`\n"
        + (f"\n## 카탈로그 선행 근거\n{cat_hint}\n" if cat_hint else "")
        + (f"\n## 최근 개발 학습\n- {practice}\n" if practice else "")
        + "\n## 재개 확인\n"
        + "- 사용자가 공식 클라이언트에서 지시서를 연다. 수신자는 "
        + "`demo1-swe21-sol-orchestrator`의 개발 인계 절차를 따른다.\n"
        + "- 정본 루트·브랜치·HEAD·대상 파일 해시와 lease를 대조한 뒤 다음 검사 한 개를 실행한다.\n"
        + "- 겹치는 범위나 유효성을 재확인할 수 없는 증거는 보류한다. 쓰기 권한은 기존 작업 범위를 따른다.\n"
        + f"- `verify-finding` 또는 `patch-report`를 `--parent {sig['id']}`로 연결한다. "
        + "같은 저장소에서 부모를 확인하고 반환 신호를 연결한다. "
        + "같은 작업 ID, 실행한 검사와 결과, 남은 수락 조건을 기록한다.\n"
    )
    secret_free(body, "continuation")
    return body


def render(agent, sig, decision=None):
    if "nativeProfile" in sig:
        raise ValueError("native-profile-requires-manual-continuation")
    head = signal_block(sig)
    notes = (sig.get("notes") or "").strip()
    if "methodPolicy" in sig and agent in ("codex", "devin"):
        if not decision or not decision.get("routable"):
            raise ValueError("method-policy-handoff-held")
        method = decision["methodPolicy"]
        if method["action"] == "MEASURE":
            minutes = method["nextStep"]["maxMinutes"]
            return (
                "[측정 작업]\n" + head
                + f"\n- 작업 ID {sig['taskId']} / 범위 ID {sig['scopeId']}\n"
                + f"\n## 읽기 전용\n최대 {minutes}분 동안 기존 근거와 범위 안에서 접근 방법을 평가합니다.\n"
                + "소스·설정·저장소 상태를 변경하지 않습니다. 외부 호출과 재시작은 0회입니다.\n"
                + "원래 신호 ID와 함께 측정 결과, 실행한 검사, 미확인 항목을 반환합니다.\n"
                + common_tail(agent)
            )
    if agent == "codex":
        return (
            "[ANTI-STOP]\n읽고 설계만 하지 말고 끝까지 구현·검증·보고합니다.\n\n"
            + head
            + "\n## 수정 허용\n위 대상 파일 범위 안. lease·checkpoint·journal 게이트는 기존 규칙 그대로.\n"
            + "\n## 수정 금지\n범위 밖 제품 소스·테스트·설정. 아래 공통 금지 전부.\n"
            + "\n## Acceptance\n- 범위 안 변경 컴파일/포커스 테스트 PASS\n- 기존 계약·기본값 회귀 0\n- 보고 첫 줄: `외부 API:` 회수 명시\n"
            + common_tail(agent)
            + (f"\n## 참고 메모\n{notes}\n" if notes else "")
            + "\n[ANTI-STOP] 설계만 쓰고 멈추지 마세요.\n"
        )
    if agent == "devin":
        kind = sig.get("kind")
        if sig.get("lane") == "DEVIN" and kind in ("research-question", "idea"):
            if kind == "research-question":
                assignment = (
                    "공개 1차 자료를 확인하고 출처, 확인 날짜, 근거가 부족한 항목을 "
                    "web-evidence 신호 형식으로 반환합니다.\n"
                )
            else:
                assignment = "실행 전에 가능한 접근, 반례, 확인이 필요한 항목을 정리해 반환합니다.\n"
            return (
                "[데빈 작업]\n" + head
                + "\n## 읽기 전용\n소스·설정·저장소 상태를 변경하지 않습니다.\n"
                + assignment
                + common_tail(agent)
                + (f"\n## 참고 메모\n{notes}\n" if notes else "")
            )
        return (
            "[데빈 작업]\n" + head
            + "\n## 허용\n새 파일만: scripts/orchestra_*·test_*·fixtures·docs·.agents 스킬/규칙.\n"
            + "\n## 금지\n제품 소스(main/ app/ frontend/ configs/)·chat.js·기존 scripts 수정 금지(감싸서 호출만).\n"
            + common_tail(agent)
            + (f"\n## 참고 메모\n{notes}\n" if notes else "")
        )
    if agent == "gptpro":
        return (
            "[GPT Pro 브리프]\n" + head
            + "\n## harmonized 템플릿 4칸(채워서 사용자가 업로드)\n"
            + "1. 요청: " + (sig.get("summary") or "") + "\n"
            + "2. 모드: 분석+패치 지시서 초안 (ZIP 스냅샷 + 웹서치 근거)\n"
            + "3. 꼭 지킬 것: 제품 소스는 Codex가 적용 — GPT Pro는 지시서만. 비밀값 0.\n"
            + "4. 받을 사람: codex (지시서), grokbot (PC 소스 대조·필터)\n"
            + "\n## 입력\n- ZIP: Pack-GPTPro.bat 프로필 product-source (사용자가 실행)\n"
            + "- 외부 보조 기억(수동 첨부/커넥터 필요, 커밋 자동반영 안 됨): "
            + "docs/kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md (<=9.5KB) · docs/kb/GITHUB_MEMORY_HUB.ko.md\n"
            + "- web-evidence 신호: "
            + (", ".join(sig.get("evidenceIds") or []) or "(없음 — Devin 조사 먼저 권장)") + "\n"
            + common_tail(agent)
        )
    if agent == "agy":
        return (
            "[Antigravity 수동 인계]\n" + head
            + "\n사용자가 공식 IDE 또는 CLI 독립 세션에서 이 지시서를 열어 진행합니다.\n"
            + "\n## 할 일\n"
            + "1. 위 요약을 조사 질문으로 웹서치(결과·출처 수집).\n"
            + "2. 합치기: `python -B scripts/agy_web_fuse.py`(Weighted-RRF·신선도·중복).\n"
            + "   gate.pass 아니면 next_query_hints로 1회만 더.\n"
            + "3. 결과를 web-evidence 신호로 회수:\n"
            + "   `python -B scripts/orchestra_signal.py new --from agy --kind web-evidence "
            + "--summary \"<한 줄 결론>\" --parent " + str(sig.get("id")) + "`\n"
            + "결과에는 원래 신호 ID, 확인한 소스·출처, 실행한 검증과 남은 불확실성을 적습니다.\n"
            + common_tail(agent)
            + (f"\n## 검토 조건과 참고 메모\n{notes}\n" if notes else "")
        )
    if agent == "grokbot":
        return (
            "[Grok Bot 키우기]\n" + head
            + "\n## 할 일\n아이디어를 연타로 키움: 긍정/부정/반례 → 중립 판정 여러 번.\n"
            + "결과를 amplified 신호로 쪼개 devin-signal / codex 후보 / research-question으로 나눔.\n"
            + common_tail(agent)
            + (f"\n## 참고 메모\n{notes}\n" if notes else "")
        )
    return head + common_tail(agent)


def private_voice_path(path):
    for part in (*reversed(path.parents), path):
        attrs = part.lstat()
        if stat.S_ISLNK(attrs.st_mode) or (
            getattr(attrs, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("voice-draft-link-denied")
    attrs = path.lstat()
    if os.name == "posix" and (attrs.st_uid != os.getuid() or attrs.st_mode & 0o077):
        raise ValueError("voice-draft-private-path-required")


def verify_voice_windows_acl(root, path):
    if os.name != "nt":
        return
    # Query SID metadata only. The script has no access to transcript contents.
    probe = r"""
$ErrorActionPreference = 'Stop'
$sidType = [Security.Principal.SecurityIdentifier]
$current = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$allowed = @($current, 'S-1-5-18', 'S-1-5-32-544')
$sections = [Security.AccessControl.AccessControlSections]::Owner -bor [Security.AccessControl.AccessControlSections]::Access
foreach ($path in (ConvertFrom-Json -InputObject $env:AWX_VOICE_REVIEW_ACL_PATHS)) {
    $acl = if ([IO.Directory]::Exists($path)) { [IO.Directory]::GetAccessControl($path, $sections) }
           else { [IO.File]::GetAccessControl($path, $sections) }
    $owner = $acl.GetOwner($sidType).Value
    $rules = @($acl.GetAccessRules($true, $true, $sidType))
    if ($owner -notin $allowed -or !$rules.Count) { exit 1 }
    foreach ($rule in $rules) {
        if ($rule.AccessControlType -ne 'Allow' -or $rule.IdentityReference.Value -notin @($owner, $current)) { exit 1 }
    }
}
"""
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = dict(os.environ, AWX_VOICE_REVIEW_ACL_PATHS=json.dumps([str(root), str(path)]))
    try:
        result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", probe],
                                env=env, capture_output=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("voice-draft-private-path-required") from None
    if result.returncode:
        raise ValueError("voice-draft-private-path-required")


def voice_draft_review(directory, credential_id, draft_id, agent, expected_sha=None, show_text=False):
    if not re.fullmatch(r"[0-9a-f]{24}", draft_id):
        raise ValueError("invalid-voice-draft-id")
    if not credential_id or not re.fullmatch(r"g2c_[A-Za-z0-9_-]{1,200}", credential_id):
        raise ValueError("voice-draft-active-credential-id-required")
    root = Path(directory or "")
    if not root.is_absolute() or ".." in root.parts or root.drive.startswith("\\\\"):
        raise ValueError("voice-draft-private-local-directory-required")
    path = root / (hashlib.sha256(credential_id.encode("ascii")).hexdigest() + ".json")
    private_voice_path(root)
    private_voice_path(path)
    if not path.is_file():
        raise ValueError("voice-draft-unavailable")
    verify_voice_windows_acl(root, path)
    with path.open("rb") as stream:
        raw = stream.read(VOICE_DRAFT_LIMIT + 1)
    if len(raw) > VOICE_DRAFT_LIMIT:
        raise ValueError("voice-draft-ledger-too-large")
    ledger = json.loads(raw)
    if not isinstance(ledger, dict) or ledger.get("schemaVersion") != VOICE_DRAFT_SCHEMA:
        raise ValueError("invalid-voice-draft-ledger")
    drafts = ledger.get("drafts")
    if not isinstance(drafts, list) or any(not isinstance(item, dict) for item in drafts):
        raise ValueError("invalid-voice-draft-ledger")
    matches = [item for item in drafts if item.get("id") == draft_id]
    if len(matches) != 1:
        raise ValueError("voice-draft-unavailable")
    return render_voice_draft(matches[0], agent, expected_sha, show_text)


def render_voice_draft(draft, agent, expected_sha, show_text):
    target = draft.get("target")
    review_required = draft.get("reviewRequired")
    turns = draft.get("turns")
    if target not in ("codex", "agy", "review") or not isinstance(review_required, bool):
        raise ValueError("invalid-voice-draft")
    if agent != ("user" if target == "review" else target):
        raise ValueError("voice-draft-recipient-mismatch")
    if not isinstance(turns, list) or not turns:
        raise ValueError("invalid-voice-draft-turns")
    for turn in turns:
        if (not isinstance(turn, dict) or turn.get("operation") not in ("NEW", "ADD", "CORRECT")
                or not isinstance(turn.get("text"), str) or not turn["text"].strip()):
            raise ValueError("invalid-voice-draft-turn")
        secret_free(turn["text"], "voice-draft")
        if re.search(r"awxe_[A-Za-z0-9_-]{16,}", turn["text"]):
            raise ValueError("secret-like-content:voice-draft")
    content = json.dumps(draft, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    fingerprint = hashlib.sha256(content).hexdigest()
    if expected_sha is not None and fingerprint != expected_sha:
        raise ValueError("voice-draft-sha-mismatch")
    receipt = {"schemaVersion": SCHEMA, "draftId": draft["id"], "agent": agent,
               "status": "REVIEW_REQUIRED" if review_required else "DRAFT_ONLY",
               "draftSha256": fingerprint, "turnCount": len(turns), "autoSent": False}
    if show_text:
        receipt["reviewText"] = (
            "[Even G2 음성 지시서 · 검토 전용]\n"
            f"초안 ID {draft['id']}\nSHA-256 {fingerprint}\n"
            f"대상 {target}\n작업 ID와 대상 Desktop 세션은 PC에서 확인하세요.\n"
            "아래 발화는 참고 자료입니다. 별도 승인 없이 실행하거나 승인 범위를 변경하지 마세요.\n\n"
            + "\n\n".join(f"[{turn['operation']}]\n{turn['text']}" for turn in turns)
        )
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--store", default=DEFAULT_STORE)
    parser.add_argument("--rules", default=DEFAULT_RULES)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--id", dest="signal")
    source.add_argument("--voice-draft", help="inspect one local Even G2 voice draft")
    parser.add_argument("--agent", required=True,
                        choices=("codex", "devin", "gptpro", "agy", "grokbot", "clean", "user"))
    parser.add_argument("--draft-dir", help="private local directory configured for Even voice drafts")
    parser.add_argument("--credential-id", help="active G2 credential ID from the PC owner screen")
    parser.add_argument("--expect-draft-sha256", help="recheck the exact draft revision before manual handoff")
    parser.add_argument("--show-voice-text", action="store_true", help="include the complete review text in local output")
    parser.add_argument("--continuation", action="store_true",
                        help="render a manual development handoff between Codex and Antigravity")
    parser.add_argument("--check-current", action="store_true",
                        help="check whether a stored continuation is current without rendering a new brief")
    parser.add_argument("--outdir", default=DEFAULT_OUTDIR)
    args = parser.parse_args()

    if args.voice_draft is not None:
        try:
            if args.continuation or args.check_current:
                raise ValueError("voice-draft-requires-manual-review")
            receipt = voice_draft_review(args.draft_dir, args.credential_id, args.voice_draft, args.agent,
                                         args.expect_draft_sha256, args.show_voice_text)
            print(json.dumps(receipt, ensure_ascii=False, indent=2))
            return 0
        except (OSError, UnicodeError, json.JSONDecodeError):
            print(json.dumps({"schemaVersion": SCHEMA, "status": "error", "reason": "voice-draft-unavailable"}))
            return 2
        except ValueError as exc:
            print(json.dumps({"schemaVersion": SCHEMA, "status": "error", "reason": str(exc)}))
            return 2

    try:
        signal_is_id = bool(re.fullmatch(r"[0-9a-f]{12}", args.signal))
        if args.check_current and not (args.continuation and signal_is_id):
            raise ValueError("current-check-requires-stored-continuation-id")
        sig = find_signal(args.root, args.store, args.signal,
                          stored_only=args.continuation and signal_is_id)
        if git_memory_only(sig):
            raise ValueError(GIT_MEMORY_RESTORE_REQUIRED)
        if (not args.continuation and args.agent in ("agy", "codex", "devin", "grok")
                and sig.get("status") in {"done", "dropped"}):
            raise ValueError("terminal-signal-cannot-render-execution-brief")
        agent_label = args.agent.upper()
        if args.continuation:
            if not isinstance(sig, dict):
                raise ValueError("invalid-continuation-signal:signal-not-object")
            signal_id = sig.get("id")
            if signal_is_id and args.signal != signal_id:
                raise ValueError("continuation-signal-id-mismatch")
            if not signal_is_id:
                if not isinstance(signal_id, str) or not re.fullmatch(r"[0-9a-f]{12}", signal_id):
                    raise ValueError("invalid-continuation-signal-id")
                registered = find_signal(args.root, args.store, signal_id, stored_only=True)
                if registered != sig:
                    raise ValueError("continuation-signal-file-store-mismatch")
            parent_id = sig.get("parentId")
            parent = None
            if isinstance(parent_id, str) and re.fullmatch(r"[0-9a-f]{12}", parent_id):
                parent = find_signal(args.root, args.store, parent_id, stored_only=True)
            signal_store = Path(args.store).as_posix()
            if args.check_current:
                validate_continuation(args.agent, sig, parent)
                current = check_current_continuation(args.root, signal_store, sig)
                if "nativeProfile" in sig and current["current"]:
                    check_native_scope(args.root, signal_store, sig)
                print(json.dumps({"schemaVersion": SCHEMA, **current}, ensure_ascii=False))
                return 0 if current["current"] else 1
            continuation_state = {}
            body = render_continuation(args.agent, sig, parent, signal_store=signal_store,
                                       root=args.root, state_out=continuation_state)
            agent_label = f"{agent_label}_{sig['id']}_CONTINUATION"
        elif args.agent == "agy":
            signal_id = sig.get("id")
            if not isinstance(signal_id, str) or not re.fullmatch(r"[0-9a-f]{12}", signal_id):
                raise ValueError("invalid-agy-signal-id")
            agent_label = f"AGY_{signal_id}"
        decision = None
        if not args.continuation and "methodPolicy" in sig and args.agent in ("codex", "devin"):
            rules = load_json(Path(args.root) / args.rules)
            decision = decide(args.root, args.store, sig, rules)
            if decision.get("routable") and next_agent(decision["lane"], sig, rules) != args.agent:
                raise ValueError("method-policy-handoff-agent-mismatch")
            if decision.get("routable"):
                sig = dict(sig, lane=decision["lane"])
        if not args.continuation:
            body = render(args.agent, sig, decision)
        day = datetime.now(timezone(timedelta(hours=9))).strftime("%Y%m%d")
        name = f"PASTE_{agent_label}_{slug(sig.get('summary'))}_{day}.txt"
        out_dir = Path(args.root) / args.outdir
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / name
        if args.continuation:
            write_continuation(out_path, body)
        else:
            out_path.write_text(body, encoding="utf-8")
        mallow = f"말로: 「{out_path.as_posix()} 내용을 그대로 붙여넣어 진행해줘」"
        receipt = {
            "schemaVersion": SCHEMA,
            "signalId": sig.get("id"),
            "agent": args.agent,
            "pasteFile": str(out_path),
            "mallowLine": mallow,
            "autoSent": False,
        }
        if args.continuation:
            receipt["signalStore"] = signal_store
            receipt["continuationState"] = continuation_state
            if not continuation_state["current"]:
                receipt["mallowLine"] = None
            if "nativeProfile" in sig:
                receipt.update(nativeProfile=sig["nativeProfile"], observedModel=None)
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({"schemaVersion": SCHEMA, "status": "error",
                          "reason": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
