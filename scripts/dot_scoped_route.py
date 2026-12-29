"""Recognize scoped actions before general tool keyword ranking."""
from __future__ import annotations

import json
import re

if __package__:
    from .devin_offload_cli import RUN_ID_RE
else:
    from devin_offload_cli import RUN_ID_RE


_QUOTED = re.compile(r'''(?s)\x60{3}.*?(?:\x60{3}|$)|\x60[^\x60\r\n]*\x60|"[^"\r\n]*"|(?<!\w)'[^'\r\n]*'(?!\w)|“[^”]*”|‘[^’]*’''')
_EXAMPLE = re.compile(r"(?<!\w)(?:예시|예제|examples?)\s*[:：].*?(?:[.!?;](?=\s|$)|$)", re.I | re.M)
_BRANCH = re.compile(r"(?:\bbranch|--branch|\bref|브랜치)\s*(?:[=:]\s*)?[a-z0-9_./-]+", re.I)
_DEVIN = re.compile(r"\bdevin\b|데빈", re.I)
_DRAFT = re.compile(
    r"\b(?:draft|write|prepare|create)\b.{0,45}\b(?:brief|directive|instructions)\b"
    r"|(?:지시서|브리프)\s*(?:만|를|을)?\s*(?:써|작성|초안|만들)", re.I)
_DISPATCH = re.compile(
    r"\b(?:dispatch|submit|launch|delegate|queue|send|enqueue)\b"
    r"|(?:제출|위임|전송|실행|디스패치)\s*(?:해|하라|하자|하세요|진행)", re.I)
_DENY_DISPATCH = re.compile(
    r"\b(?:don't|do\s+not|never|must\s+not|no)\b[^.!?\n]{0,45}"
    r"\b(?:dispatch|submit|launch|delegate|queue|send|run|execute)\b"
    r"|(?:제출|위임|전송|실행|디스패치|dispatch|offload|submit|launch|delegate|queue|enqueue)"
    r"(?:은|는|을|를)?\s*(?:하지\s*(?:마|말|않)|금지|없이|빼고)", re.I)
_WRITE_DATA = re.compile(r"\b(?:git\s+)?(?:auto[- ]?)?commit\b|\bdevin\s+dispatch\b|커밋|데빈\s*지시", re.I)
_GITHUB_COMMIT = re.compile(r"(?<![a-z0-9])github(?![a-z0-9])|깃허브", re.I)
_READ = re.compile(r"\b(?:read|review|inspect|show|look\s+up|get|summari[sz]e|latest|report)\b|최신|읽|조회|확인|보고서", re.I)
_READ_RUN = re.compile(
    r"\b(?:results?|status|receipts?)\b|(?:결과|상태|완료)\s*(?:조회|확인|검사|보고)?", re.I)
# Accept a result workflow as a design subject only. Ambiguous requests
# and separate retrieval clauses keep the exact-ID requirement.
_RESULT_WORKFLOW = re.compile(
    r"(?:devin|데빈)\s*(?:배정\s*·\s*)?결과\s*(?:회수|수집)(?:와|과|·|\s+및)?\s*(?:(?:독립\s*)?검증\s*)?"
    r"(?:연계(?:를 위한)?\s*)?(?:기존\s*)?(?:스킬|워크플로우?|절차)(?:을|를)?\s*(?:개선|개량|설계|최적화)"
    r"(?:해\s*(?:줘|주세요))?"
    r"|\b(?:improve|redesign|design|optimi[sz]e)\s+(?:the\s+)?(?:skill\s+)?"
    r"(?:skills?|workflows?)\s+for\s+devin\s+results?(?:\s+and\s+verification)?", re.I)
_RUN_MARKER = re.compile(
    r"(?<![\w-])(?:--run-id|(?:sub[- ]?)?run[-_ ]?ids?|실행\s*ids?)"
    r"(?:는|가|를|은|의|만)?(?=\s|[:=]|$)\s*[:=]?\s*", re.I)
_RUN_TOKEN = re.compile(r"""[^\s,;()\[\]\x60"“”'‘’]+""")
_RUN_VALUE = re.compile(
    r"([A-Za-z0-9][A-Za-z0-9_-]{0,100})(?:[은는이가을를와과의]|으로|에서|하고|랑|도|만|에)?")
_RUN_STOP = re.compile(
    r"(?:only|and|check|verify|report|format|status|result|for|please|then|read|collect|lookup|compare|"
    r"결과|상태|보고서|조회|확인|검증|형식|검사|그리고|및)(?:[을를는은의])?", re.I)
_REPORT_FORMAT = re.compile(
    r"\breport(?:\.md)?\s+(?:format|gate)\b|\bformat\s+(?:of\s+)?(?:the\s+)?report\b|\bhandoff\s+report\s+check\b"
    r"|--report\b|(?:보고서|report)\s*(?:의\s*)?형식", re.I)
_REPORT_PATH = re.compile(r"""[^\s,;()\[\]\x60"“”'‘’]+[/\\]report\.md(?:[을를의은는])?(?=$|[\s,;.!?)\]\x60"“”'‘’])""", re.I)
_SAFE_REPORT = re.compile(r"data/agent-handoff/(?:codex-autonomy/)?devin-[A-Za-z0-9_.-]+/report\.md", re.I)
_PLAN = re.compile(r"\bplan\b|계획", re.I)
_VALIDATE = re.compile(r"\b(?:validat\w*|check|verify|plan-check)\b|검증|검사|점검", re.I)
_JSON_PATH = re.compile(r"""[^\s,;()\[\]\x60"“”'‘’]+\.json(?:[을를의은는])?(?=$|[\s,;.!?)\]\x60"“”'‘’])""", re.I)
_PLAN_PATH = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9_.-]*/)*[A-Za-z0-9][A-Za-z0-9_.-]*\.json", re.I)
_PRIVATE_PATH = re.compile(r"auth|creds?|credentials?|secrets?|token|password|oauth|keyring|openssl", re.I)
_PLAN_COUNT = re.compile(r"\b(\d{1,8})\s+(?:independent\s+|small\s+|pinned\s+)*(?:tasks?|workers?)\b|(\d{1,8})\s*(?:개|기|건)(?:의)?\s*(?:작업|태스크|워커)?", re.I)
_FLEET_SIGNAL = re.compile(r"\b(?:dependenc(?:y|ies)|dependent|existing|pinned|fleet)\b|의존|기존|고정|핀", re.I)
_PLAN_FLEET_FIELDS = {"dependsOn", "depends_on", "after", "on_failure", "on_finding",
                      "existing_run_id", "executionContracts", "requireNativeDevin", "baseCommit"}
_FLEET_DOCUMENT_FIELDS = {"workspaceRoot", "campaign", "campaignId", "waveId", "existing_run_id",
                          "baseCommit", "pinned"}
_MAX_PLAN_BYTES = 1024 * 1024


def action_text(ask: str) -> str:
    """Suppress quoted payloads and literal branch names during intent matching."""
    without_quotes = _EXAMPLE.sub(" ", _QUOTED.sub(" ", ask))
    without_quotes = re.sub(r"(?<![\w.-])(?:https?://)?github\.com/[^\s]+", " github ", without_quotes, flags=re.I)
    without_quotes = re.sub(r"(?<!\S)[\w.-]+(?:[/\\][\w.-]+)+", " ", without_quotes)
    return _BRANCH.sub(" ", _JSON_PATH.sub(" ", _REPORT_PATH.sub(" ", without_quotes)))


def requested_actions(text):
    """Drop prohibited clauses before ranking while retaining the following request."""
    clauses = re.split(r"(?<=[.!?;,])\s+|(?<=말고)|(?<=않고)|\s+(?:but|instead)\s+", text)
    active = [part for part in clauses if not re.search(
        r"하지\s*(?:마|말|않)|하지도\s*마|(?:확인|조회|검증|실행|검색|제출|위임|커밋)(?:은|는)?\s*금지"
        r"|\b(?:do not|don't|must not|never)\b|^\s*not\b", part, re.I)]
    return text if len(active) == len(clauses) else " ".join(active).strip(" .,;")


def _value(token):
    return token.strip("\"'“”‘’\x60").replace("\\", "/").rstrip("을를의은는")


def _excluded_ids(ask):
    """Subtract explicit exceptions even if the ID also occurs in the requested list."""
    excluded = {match[1] for match in re.finditer(
        r"(?<![\w-])(" + RUN_ID_RE.pattern + r")(?:은|는|이|가|을|를)?\s*"
        r"(?:말고|제외|빼|(?:조회|확인|검사)(?:는|은)?\s*하지\s*(?:마|말|않))", ask)}
    for match in re.finditer(r"(?<![\w-])(?:except|excluding|exclude|skip|omit|ignore|without|not|don't|never)(?![\w-])"
                             r"[^.!?;\n]*?(?=[.!?;\n]|,\s*(?:check|read|show|include)\b|$)", ask, re.I):
        for token in _RUN_TOKEN.findall(match[0]):
            if RUN_ID_RE.fullmatch(token):
                excluded.add(token)
    return excluded


def _run_ids(ask):
    # Validate complete tokens so a clipped ID or a path cannot match a prefix.
    ids, invalid = [], 0
    ask = _QUOTED.sub(lambda m: m[0] if RUN_ID_RE.fullmatch(_value(m[0])) else " ", ask)
    ask = re.sub(r"\s+not\s+(?=(?:--)?run[-_ ]?ids?\b)", ", not ", ask, flags=re.I)
    ask = _EXAMPLE.sub(" ", ask)
    excluded = _excluded_ids(ask)
    ask = requested_actions(ask)
    # "ID A 말고 B" retains the field name but excludes its first value.
    ask = re.sub(r"(?<![\w-])" + RUN_ID_RE.pattern + r"(?:은|는|이|가)?\s*(?:말고|제외하고|빼고)\s*", "", ask)
    markers = list(_RUN_MARKER.finditer(ask))
    if not markers:
        markers = list(re.finditer(r"\bdevin\s+(?:results?|status)\s+(?:for\s+)?|데빈\s*(?:실행\s*)?(?:결과|상태)\s+", ask, re.I))
    for i, marker in enumerate(markers):
        tail = ask[marker.end():markers[i+1].start() if i+1 < len(markers) else len(ask)]
        if re.search(r"\s중(?:에서)?\s+", tail):
            tail = re.split(r"\s중(?:에서)?\s+", tail, 1)[1]
        for token in _RUN_TOKEN.finditer(tail):
            tok = token[0].rstrip(".!?")
            if tok.lower() == "and" or tok in ("및", "그리고", "와", "과"):
                continue
            if _RUN_STOP.fullmatch(tok):
                break
            m = _RUN_VALUE.fullmatch(tok)
            if m and RUN_ID_RE.fullmatch(m[1]):
                ids.append(m[1])
            elif not ids or re.search(r"[-0-9/\\]", tok) or tail[token.end():].lstrip().startswith(","):
                invalid += 1
            else:
                break
    return [rid for rid in dict.fromkeys(ids) if rid not in excluded], invalid


def _report_path(ask):
    ask = requested_actions(_EXAMPLE.sub(" ", ask))
    paths = [_value(match[0]) for match in _REPORT_PATH.finditer(ask)]
    if len(paths) != 1 or not _SAFE_REPORT.fullmatch(paths[0]):
        return None
    return paths[0]


def _hold(intent, reason):
    return {"intent": intent, "reason": reason, "action": "provide-scope", "status": "held"}


def _plan_route(root, ask, text):
    intent = "devin-plan-validate"
    paths = [_value(match[0]) for match in _JSON_PATH.finditer(ask)]
    widths = {int(first or second) for first, second in _PLAN_COUNT.findall(text)}
    if any(width < 1 or width > 20 for width in widths):
        return _hold(intent, "plan-task-count-out-of-range")
    if not paths and len(widths) == 1 and not re.search(r"--plan|\bjson\b", ask, re.I):
        many = max(widths) > 3 or _FLEET_SIGNAL.search(text)
        template = ('devin_fleet_orchestrate.py validate --plan "<plan.json>" --max-workers 20 --auto-route'
                    if many else 'devin_offload_cli.py plan-check --plan "<plan.json>"')
        return {**_hold(intent, "plan-file-required"), "command": "python -B scripts/" + template}
    if len(paths) != 1 or not _PLAN_PATH.fullmatch(paths[0]) or _PRIVATE_PATH.search(paths[0]):
        return _hold(intent, "one-safe-plan-file-required")
    root = root.resolve()
    path = root / paths[0]
    try:
        if path.resolve(strict=True) != path or not path.is_file():
            return _hold(intent, "plan-file-unavailable")
        with path.open("rb") as stream:
            data = stream.read(_MAX_PLAN_BYTES + 1)
        if len(data) > _MAX_PLAN_BYTES:
            return _hold(intent, "plan-file-oversized")
        document = json.loads(data.decode("utf-8-sig"))
    except (OSError, ValueError, RuntimeError):
        return _hold(intent, "plan-file-unreadable")
    tasks = document.get("tasks") if isinstance(document, dict) else document
    if not isinstance(tasks, list) or any(not isinstance(task, dict) for task in tasks):
        return _hold(intent, "plan-task-list-invalid")
    if not 1 <= len(tasks) <= 20:
        return _hold(intent, "plan-task-count-out-of-range")
    if widths and widths != {len(tasks)}:
        return _hold(intent, "plan-task-count-mismatch")
    fleet = (len(tasks) > 3 or bool(_FLEET_SIGNAL.search(text))
             or isinstance(document, dict) and bool(_FLEET_DOCUMENT_FIELDS.intersection(document))
             or any(_PLAN_FLEET_FIELDS.intersection(task) or task.get("model") not in (None, "", "auto")
                    or task.get("executor") for task in tasks))
    command = (f'python -B scripts/devin_fleet_orchestrate.py validate --plan "{paths[0]}" --max-workers 20 --auto-route'
               if fleet else f'python -B scripts/devin_offload_cli.py plan-check --plan "{paths[0]}"')
    return {"intent": intent, "command": command}


def scoped_route(root, ask, text, *, explicit_commit=False, denied_commit=False):
    has_devin = bool(_DEVIN.search(text))
    if has_devin and not _RUN_MARKER.search(text) and _DRAFT.search(text) and (
            _DENY_DISPATCH.search(text) or not _DISPATCH.search(text)):
        return {"intent": "devin-brief-draft", "reason": "user asked for directive text",
                "action": "draft-brief", "status": "no-tool-needed"}
    unquoted = text
    text = requested_actions(text)
    if not text and unquoted:
        return {"intent": None, "reason": "no affirmative action", "action": "none", "status": "no-tool-needed"}
    has_devin = bool(_DEVIN.search(text))
    if re.search(r"(?:브라우저에서|browser로).*(?:UI|ui|화면).*(?:확인|검증|테스트|검사)", text):
        return {"intent": "browser-verify", "routeMode": "browser", "action": "browser_verify",
                "status": "read-only", "reason": "browser verification requested"}
    if _GITHUB_COMMIT.search(text) and _READ.search(text) and not _RUN_MARKER.search(text) and not _REPORT_FORMAT.search(text):
        if not explicit_commit or denied_commit:
            return {"intent": "github-commit-read", "reason": "read GitHub commit metadata for the report",
                    "action": "read-github-commit", "status": "read-only"}
    if _PLAN.search(text) and _VALIDATE.search(text) and (has_devin or _JSON_PATH.search(ask) or _PLAN_COUNT.search(text)):
        return _plan_route(root, ask, text)

    named_run = bool(_RUN_MARKER.search(text))
    run_read = bool(_READ_RUN.search(text) and
                    (named_run or has_devin and not _DISPATCH.search(text)))
    format_read = bool(_REPORT_FORMAT.search(text))
    if (run_read and not named_run and not format_read and not _REPORT_PATH.search(ask)
            and _RESULT_WORKFLOW.fullmatch(text.rstrip(".!? "))):
        return {"intent": None, "reason": "workflow design", "action": "use-request-context",
                "status": "no-tool-needed"}
    if named_run and not format_read and re.search(r"조회|확인|\b(?:check|lookup)\b", text):
        run_read = True
    if not run_read and not format_read and _REPORT_PATH.search(ask) and _READ.search(text):
        path = _report_path(ask)
        if not path:
            return _hold("handoff-report-read", "one-safe-report-path-required")
        return {"intent": "handoff-report-read", "target": path, "action": "read-file",
                "status": "read-only", "reason": "read only the named report file"}
    if format_read and re.search(r"형식만|format\s+only|only\s+(?:the\s+)?report\s+format", text):
        run_read = False
    if re.fullmatch(r"handoff\s+report\s+gate", ask.strip(), re.I):
        return {**_hold("handoff-report", "one-safe-report-path-required"),
                "command": 'python -B scripts/devin_report_gate.py --report "<report.md>"'}
    if run_read or format_read:
        return _read_checks(ask, text, run_read, format_read)
    if named_run:
        return _hold("devin-result", "explicit-result-read-required")
    if ((has_devin and (_DENY_DISPATCH.search(text) or re.search(r"조회만|확인만|read[- ]only", text)))
            or _DENY_DISPATCH.search(unquoted) and re.fullmatch(r"(?:조회|확인)만(?:\s*해\s*줘)?[.!]?", text)):
        return _hold("devin-read-only", "dispatch-denied")
    if has_devin and re.search(r"지시서|\bbrief\b", text) and not _DISPATCH.search(text):
        return _hold("devin-brief", "explicit-dispatch-required")
    if has_devin and re.search(r"(?:위임|제출|전송|디스패치)\s*(?:해|하자|하라|하세요)", text):
        return {"intent": "devin-dispatch", "command": "python -B scripts/devin_runner.py dispatch <brief-path>"}
    if _WRITE_DATA.search(ask) and not _WRITE_DATA.search(unquoted) and not explicit_commit:
        return {"intent": "quoted-action-data", "reason": "quoted text contains an action name",
                "action": "use-request-context", "status": "no-tool-needed"}
    return None


def _read_checks(ask, text, run_read, format_read):
    checks, holds = [], []
    invalid = 0
    if run_read:
        ids, invalid = _run_ids(ask)
        if ids:
            checks.append({"intent": "devin-result",
                           "command": "python -B scripts/devin_runner.py result " + " ".join(ids)})
        else:
            held = _hold("devin-result", "valid-named-run-ids-required")
            # Legacy aliases are display-only. The reader rejects them before any native call.
            alias = re.search(r"\brun[-_ ]?id\s+([a-z]+(?:-[a-z]+)+)(?:\s+only)?$", text)
            if alias and "handoff report" in text and not format_read:
                held["command"] = "python -B scripts/devin_runner.py result " + alias[1]
            holds.append(held)
    if format_read:
        path = _report_path(ask)
        if path:
            checks.append({"intent": "handoff-report",
                           "command": f'python -B scripts/devin_report_gate.py --report "{path}"'})
        else:
            holds.append(_hold("handoff-report", "one-safe-report-path-required"))
    return {**(checks or holds)[0], "checks": checks[1:], "heldIds": invalid, "holds": holds}
