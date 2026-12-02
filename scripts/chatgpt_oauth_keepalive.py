"""Scheduled OAuth check and one-shot private Telegram alerts.

Default and --status show only the last redacted receipt. Schedule --run.
"""

import argparse
import http.client
import json
import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from queue import Empty, Queue
from threading import Thread


ROOT = Path(__file__).resolve().parents[1]
RECEIPT = ROOT / "var/chatgpt-oauth-keepalive.json"
BRIDGE_ROOT = Path(r"C:\Users\nninn\grokbot-tools\grok-telegram")
SCHEMA = "awx.chatgpt-oauth-keepalive.v1"
CHECK_SCHEMA = "awx.chatgpt-oauth-auth-check.v1"
HELPER_SCHEMA = "awx.chatgpt-oauth-refresh-verdict.v1"
REAUTH = {"credential_missing", "invalid_grant"}
ACCESS_BLOCKED = {"invalid_client", "unauthorized", "forbidden"}
TEMPORARY = {
    "credential_unreadable", "access_refresh_due", "rate_limited", "storage_blocked",
    "refresh_busy", "provider_error", "task_timeout", "schtasks_failed",
    "unverified_refresh", "unverified_success", "checker_timeout", "checker_unavailable",
    "checker_result_invalid", "unknown",
}
ALERTS = {
    "reauth_required": (
        "ChatGPT OAuth 연결을 복구하려면 다시 로그인해 주세요.",
        "ChatGPT OAuth 재로그인이 필요합니다.",
        "PC 바탕화면에서 ‘ChatGPT OAuth 재인증’을 열어 주세요.\n"
        "또는 프로젝트 폴더에서 다음 명령을 실행해 주세요.\n"
        "python -B scripts/chatgpt_oauth_flow.py --root . login",
    ),
    "access_blocked": (
        "ChatGPT OAuth 갱신이 인증 또는 접근 정책에 의해 차단됐습니다.",
        "ChatGPT OAuth 갱신 요청이 거부됐습니다.",
        "관리 화면에서 연결 설정과 접근 권한을 확인해 주세요.",
    ),
    "transient": (
        "ChatGPT OAuth 상태 확인 중 일시적 문제가 발생했습니다.",
        "일시적 문제로 ChatGPT OAuth 상태 확인을 마치지 못했습니다.",
        "잠시 후 연결 상태를 확인해 주세요.",
    ),
}
DELIVERY = {"sent", "recipient_refused", "transport_unavailable", "delivery_unconfirmed"}
RECEIPT_ALERTS = DELIVERY | {"silent", "attempted", "suppressed"}
REASONS = REAUTH | ACCESS_BLOCKED | TEMPORARY | {"none"}


@dataclass(frozen=True)
class Check:
    status: str
    reason: str


def read_object(path):
    with path.open("rb") as stream:
        raw = stream.read(8193)
    if len(raw) > 8192:
        raise ValueError("oversized_json")
    value = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("invalid_json_object")
    return value


def _file_version(path):
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def credential_revision(root):
    try:
        return (root / ".secrets/chatgpt_oauth_credentials.json").stat().st_mtime_ns
    except OSError:
        return None


def _fresh_helper_matches(path, previous_version, verdict, reason):
    try:
        version = _file_version(path)
        if version is None or version == previous_version:
            return False
        doc = read_object(path)
        return (version == _file_version(path) and doc.get("schemaVersion") == HELPER_SCHEMA
                and doc.get("verdict") == verdict and doc.get("reasonCode") == reason)
    except (OSError, ValueError):
        return False


def check_oauth(root, refresh):
    """Use one checker call and its private, per-invocation verdict file."""
    helper_receipt = root / "var/chatgpt-oauth-refresh-limited.verdict.json"
    try:
        before = _file_version(helper_receipt) if refresh else None
        with tempfile.TemporaryDirectory(prefix="awx-oauth-check-") as directory:
            verdict_path = Path(directory) / "verdict.json"
            args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                    "-File", str(root / "scripts/chatgpt_oauth_auth_check.ps1"),
                    "-Root", str(root), "-NoAsk", "-VerdictPath", str(verdict_path)]
            if refresh:
                args.extend(("-WithRefresh", "-RefreshTimeoutSeconds", "60"))
            result = subprocess.run(args, cwd=root, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=80)
            try:
                doc = read_object(verdict_path)
            except (OSError, ValueError):
                return Check("transient", "checker_result_invalid")
    except subprocess.TimeoutExpired:
        return Check("transient", "checker_timeout")
    except OSError:
        return Check("transient", "checker_unavailable")

    code = result.returncode
    if (doc.get("schemaVersion") != CHECK_SCHEMA or type(doc.get("exitCode")) is not int
            or doc["exitCode"] != code):
        return Check("transient", "checker_result_invalid")
    verdict, reason = doc.get("verdict"), doc.get("reasonCode")
    if not isinstance(reason, str):
        return Check("transient", "checker_result_invalid")
    if code == 0 and verdict == "OK" and reason == "none":
        return Check("healthy", "none")
    if code == 2 and verdict == "AUTH_REQUIRED" and reason == "credential_missing":
        return Check("reauth_required", reason)
    if refresh and code == 3 and verdict in ("AUTH_REQUIRED", "REFRESH_FAILED"):
        # The checker may report a previous helper verdict if the helper failed before writing.
        if _fresh_helper_matches(helper_receipt, before, verdict, reason):
            if verdict == "AUTH_REQUIRED" and reason in REAUTH:
                return Check("reauth_required", reason)
            if verdict == "AUTH_REQUIRED" and reason in ACCESS_BLOCKED:
                return Check("access_blocked", reason)
            if reason in TEMPORARY:
                return Check("transient", reason)
        if verdict == "AUTH_REQUIRED" or reason == "rate_limited":
            return Check("transient", "unverified_refresh")
    if ((code, verdict, reason) in ((2, "AUTH_REQUIRED", "credential_unreadable"),
                                    (3, "REFRESH_DUE", "access_refresh_due"))
            or (code == 3 and verdict == "REFRESH_FAILED" and reason in TEMPORARY)):
        return Check("transient", reason)
    return Check("transient", "checker_result_invalid")


def send_paired_dm(store_dir, text, make_transport):
    """Require one locally confirmed private pairing before loading transport."""
    try:
        ids = read_object(store_dir / "allowlist.json").get("ids")
        pairing = read_object(store_dir / "pending.json")
    except (OSError, ValueError):
        return "recipient_refused"
    if not isinstance(ids, list) or len(ids) != 1:
        return "recipient_refused"
    user_id = ids[0]
    # Grok's pairing records fromId only after a private update, then requires local confirmation.
    if (type(user_id) is not int or not 0 < user_id < 2**63
            or type(pairing.get("fromId")) is not int or pairing["fromId"] != user_id
            or pairing.get("matched") is not True or pairing.get("confirmed") is not True
            or pairing.get("chatId", user_id) != user_id
            or pairing.get("private", True) is not True
            or pairing.get("chatType", "private") != "private"):
        return "recipient_refused"
    try:
        transport = make_transport(user_id)
    except Exception:
        return "transport_unavailable"
    if transport is None:
        return "recipient_refused"
    try:
        transport.send(user_id, text)
    except Exception:
        return "delivery_unconfirmed"
    return "sent"


def bridge_alert(text):
    store = os.environ.get("GROK_TELEGRAM_STORE_DIR", "").strip()
    local = os.environ.get("LOCALAPPDATA")
    if not store and not local:
        return "transport_unavailable"
    store_dir = Path(store) if store else Path(local) / "GrokTelegramBridge"
    if not store_dir.is_absolute():
        return "recipient_refused"

    def make_transport(user_id):
        sys.path.insert(0, str(BRIDGE_ROOT))
        try:
            from bridge.config import Config, ENV_TOKEN
            from bridge.transport import LiveTelegramTransport
        finally:
            sys.path.pop(0)
        # Bind the send to the bot stored with the pairing, including when an env token exists.
        bridge_env = {key: value for key, value in os.environ.items() if key != ENV_TOKEN}
        config = Config.from_env(bridge_env)
        if (not config.live_approved or config.store_dir != store_dir.resolve()
                or config.allowlist != {user_id}):
            return None
        if not config.token_present():
            raise RuntimeError("bridge_token_unavailable")
        return LiveTelegramTransport(config.get_token)

    return send_paired_dm(store_dir, text, make_transport)


def ollama_choice(model, port, options):
    """One bounded loopback request. Ollama may only select reviewed Korean text."""
    result = Queue(maxsize=1)

    def request():
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        choice = None
        try:
            body = json.dumps({"model": model, "stream": False, "think": False,
                               "format": {"type": "integer", "enum": [1, 2]},
                               "options": {"num_predict": 8, "num_ctx": 2048, "temperature": 0},
                               "prompt": f"더 자연스러운 문장 번호를 선택하세요. 1. {options[0]} 2. {options[1]}"})
            connection.request("POST", "/api/generate", body, {"Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status == 200:
                answer = json.loads(response.read(2049))
                choice = answer.get("response", "").strip()
        except (OSError, ValueError, AttributeError, http.client.HTTPException):
            pass
        finally:
            connection.close()
            result.put_nowait(choice)

    Thread(target=request, daemon=True).start()
    try:
        choice = result.get(timeout=15)
    except Empty:
        return None
    return {"1": options[0], "2": options[1]}.get(choice)


def alert_message(status, phrase=None):
    first, second, guidance = ALERTS[status]
    if phrase is not None:
        try:
            suggested = phrase((first, second))
        except Exception:
            suggested = None
        if suggested in (first, second):
            first = suggested
    return f"{first}\n{guidance}"


def read_receipt(path):
    try:
        doc = read_object(path)
    except FileNotFoundError:
        return None
    if doc.get("schemaVersion") != SCHEMA:
        raise ValueError("invalid_receipt")
    status, reason, alert, at = (doc.get(key) for key in ("status", "reason", "alert", "atUtc"))
    latched, last = doc.get("refreshSuppressed"), doc.get("alertedCategories")
    if (status not in ("healthy", *ALERTS) or not isinstance(reason, str) or reason not in REASONS
            or not isinstance(alert, str) or alert not in RECEIPT_ALERTS or type(latched) is not bool
            or not isinstance(last, list) or any(item not in tuple(ALERTS) for item in last)
            or not isinstance(at, str) or len(at) != 25):
        raise ValueError("invalid_receipt")
    at = datetime.strptime(at, "%Y-%m-%dT%H:%M:%S%z").astimezone(timezone.utc)
    revision = doc.get("credentialRevision")
    if revision is not None and (type(revision) is not int or revision <= 0):
        raise ValueError("invalid_receipt")
    receipt = {"schemaVersion": SCHEMA, "status": status, "reason": reason, "alert": alert,
               "refreshSuppressed": latched, "alertedCategories": last,
               "atUtc": at.isoformat(timespec="seconds")}
    if revision is not None:
        receipt["credentialRevision"] = revision
    return receipt


def write_receipt(path, state):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8",
                                     prefix=f".{path.name}.", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(state, stream, ensure_ascii=True, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def receipt_lock(path):
    # Keep the lock file so all scheduled processes lock the same file.
    with path.with_suffix(".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def run_once(path, probe, send, phrase=None, credential_revision=lambda: None):
    with receipt_lock(path):
        previous = read_receipt(path) or {}
        latched = previous.get("refreshSuppressed", False)
        alerted = set(previous.get("alertedCategories", ()))
        revision = credential_revision()
        old_revision = previous.get("credentialRevision")
        newer_credentials = revision is not None and (
            revision > old_revision if old_revision is not None
            else "reauth_required" in alerted
        )
        if latched and newer_credentials:
            latched, alerted = False, set()
        check = probe(not latched)
        alert = "suppressed"
        if check.status == "healthy":
            latched, alerted, alert = False, set(), "silent"
        elif not latched:
            latched = check.status in ("reauth_required", "access_blocked") or check.reason == "rate_limited"
            if check.status not in alerted:
                alerted.add(check.status)
                alert = "attempted"
        state = {"schemaVersion": SCHEMA, "status": check.status, "reason": check.reason,
                 "refreshSuppressed": latched, "alertedCategories": sorted(alerted),
                 "alert": alert, "atUtc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        observed_revision = revision if revision is not None else old_revision
        if observed_revision is not None:
            state["credentialRevision"] = observed_revision
        write_receipt(path, state)
        if alert == "attempted":
            try:
                outcome = send(alert_message(check.status, phrase))
                state["alert"] = outcome if outcome in DELIVERY else "delivery_unconfirmed"
            except Exception:
                state["alert"] = "delivery_unconfirmed"
            write_receipt(path, state)
        return state


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="show last receipt without checking or sending (default)")
    mode.add_argument("--run", action="store_true", help="run one scheduled OAuth check")
    parser.add_argument("--ollama-model", help="optional local model for selecting alert phrasing")
    parser.add_argument("--ollama-port", type=int, help="port of the already running local Ollama service")
    args = parser.parse_args(argv)
    phrase = None
    if args.ollama_model and args.ollama_port and 0 < args.ollama_port < 65536:
        phrase = partial(ollama_choice, args.ollama_model, args.ollama_port)

    try:
        if args.run:
            state = run_once(RECEIPT, lambda refresh: check_oauth(ROOT, refresh), bridge_alert, phrase,
                             credential_revision=lambda: credential_revision(ROOT))
        else:
            state = read_receipt(RECEIPT)
    except (OSError, ValueError):
        print('{"status":"receipt_or_lock_unavailable"}')
        return 1
    if args.run and state["status"] == "healthy":
        # The existing keepalive schedule can consume verified decisions without a generation call.
        try:
            from model_successor import launch_codex_default

            launch_codex_default(ROOT)
        except ImportError:
            pass
    print(json.dumps(state or {"status": "not_run"}, ensure_ascii=True, sort_keys=True))
    return 0 if not args.run or state["status"] == "healthy" else 1


if __name__ == "__main__":
    raise SystemExit(main())
