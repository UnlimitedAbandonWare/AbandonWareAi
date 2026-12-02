# -*- coding: utf-8 -*-
"""pc_audit 공용 유틸 — stdlib 전용. 상주 데몬 없이 짧게 실행되고 종료한다."""
import ctypes
import glob
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
MUTEX_AUDIT = r"Global\DEMO1PcAudit"
MUTEX_JANITOR = r"Global\DEMO1PcJanitor"
MUTEX_EXIT = 43  # 단일 인스턴스 위반 종료 코드

_REDACT = re.compile(
    r"(?i)(token|api[-_]?key|secret|password|authorization|bearer|passwd|credential)"
    r"(\s*[:=]\s*|%20)([^\s&'\"]+)"
)


def now_kst() -> datetime:
    return datetime.now(KST)


def iso(dt: datetime | None = None) -> str:
    return (dt or now_kst()).isoformat(timespec="seconds")


def read_json(path: str, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, path)


def write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def append_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(text)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def redact(text: str) -> str:
    """명령줄/문자열에서 비밀 유사 값을 지운다. 길이 상한."""
    if not text:
        return ""
    out = _REDACT.sub(lambda m: m.group(1) + "=<red>", text)
    return out[:240]


class Mutex:
    """CreateMutexW 단일 인스턴스 가드. acquired=False면 다른 인스턴스가 실행 중."""

    def __init__(self, name: str):
        self.name = name
        self._handle = None
        self.acquired = False

    def acquire(self) -> bool:
        if os.name != "nt":
            self.acquired = True
            return True
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = k32.CreateMutexW(None, False, self.name)
        if not handle:
            self.acquired = False
            return False
        self._handle = handle
        # ERROR_ALREADY_EXISTS = 183
        self.acquired = ctypes.get_last_error() != 183
        return self.acquired

    def release(self) -> None:
        if self._handle:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.ReleaseMutex(self._handle)
            k32.CloseHandle(self._handle)
            self._handle = None

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False


def parse_kst_loose(text: str) -> datetime | None:
    """active.json 등의 KST 시각 문자열을 관대하게 파싱한다."""
    if not text or not isinstance(text, str):
        return None
    t = text.strip().replace(" KST", "+09:00").replace(" ", "T", 1)
    for cand in (t, t + "+09:00"):
        try:
            dt = datetime.fromisoformat(cand)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=KST)
            return dt
        except ValueError:
            continue
    return None


def session_stale(*, has_status: bool, last_event: "datetime | None",
                  has_live_lease: bool, now: "datetime | None" = None,
                  hours: float = 3.0) -> dict:
    """�ִ� ���� ���� ����(pc_audit�� relay status�� ����).

    �� ���Ǹ� �����ϸ� stale:
      - ledger�� STATUS/FOR_CODEX ����(has_status=False)
      - journal ������ �̺�Ʈ(���� ����)�� hours �ð� ���� ���
        (last_event=None�̸� ��� �������� quiet ó��)
      - Ȱ�� source-edit lease�� ����(has_live_lease=False, ����/���� ����)

    ���ڸ� �Ǵ� �̵�? ������ �ʴ´�; ������ dict�� ����.
    """
    now = now or now_kst()
    reasons = []
    if has_status:
        reasons.append("status-file-present")
    if has_live_lease:
        reasons.append("live-lease")
    if last_event is None:
        quiet = True
        age_h = None
        reasons.append("journal-missing")
    else:
        age_h = (now - last_event).total_seconds() / 3600.0
        quiet = age_h >= hours
        if not quiet:
            reasons.append("journal-fresh")
    stale = (not has_status) and quiet and (not has_live_lease)
    return {
        "stale": stale,
        "journalAgeHours": None if age_h is None else round(age_h, 2),
        "reasons": reasons,
    }


def live_lease_topics(locks_dir: str, now: "datetime | None" = None) -> set:
    """__patch_drop__/source-edit-locks/*.lock �� expiresAtUtc > now �� topic ����."""
    now = now or datetime.now(timezone.utc)
    live = set()
    for path in glob.glob(os.path.join(locks_dir, "*.lock", "lease.json")):
        lease = read_json(path)
        if not isinstance(lease, dict):
            continue
        raw = lease.get("expiresAtUtc")
        try:
            exp = datetime.fromisoformat(str(raw).replace("Z", "+00:00")) if raw else None
        except ValueError:
            exp = None
        if exp is not None and exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        topic = lease.get("taskId") or lease.get("ownerId") or os.path.basename(os.path.dirname(path))[:-5]
        if exp is None or exp > now:
            live.add(str(topic))
    return live


def task_has_live_lease(task: str, live_topics) -> bool:
    """lease topic�� task �̸��� prefix �������� live ����."""
    t = (task or "").lower()
    if not t:
        return False
    for topic in live_topics:
        topic = str(topic).lower()
        if t == topic or t.startswith(topic) or topic.startswith(t):
            return True
    return False
