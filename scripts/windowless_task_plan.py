"""사용자가 내보낸 작업 XML을 검증하고 동작 두 줄의 차이만 출력한다. 파일을 쓰지 않는다."""

from __future__ import annotations

import argparse
import difflib
import hashlib
import os
from pathlib import Path
import re
import struct
import sys
import xml.etree.ElementTree as ET

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from windowless_task import JOBS, ROOT, command, interpreters, plain

NS = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def one(node, path):
    found = node.findall("/".join(NS + part for part in path.split("/")))
    if len(found) != 1:
        raise ValueError("xml-shape")
    return found[0]


def validate(task, name, executable, arguments):
    """단일 작업의 원본과 후보 모두 같은 조건으로 검사한다."""
    boot = name == "AWX-PostBootRecovery"
    if task.tag != NS + "Task" or one(task, "RegistrationInfo/URI").text != "\\" + name:
        raise ValueError("identity")
    actions, principals = one(task, "Actions"), one(task, "Principals")
    principal = one(principals, "Principal")
    user = one(principal, "UserId").text or ""
    if (len(actions) != 1 or len(principals) != 1 or not principal.get("id")
            or actions.get("Context") != principal.get("id")
            or not re.fullmatch(r"S-1-5-21-(?:[0-9]+-){3}[0-9]+", user)):
        raise ValueError("principal")
    expected = {
        "Principals/Principal/LogonType": "InteractiveToken",
        "Principals/Principal/RunLevel": "LeastPrivilege",
        "Settings/MultipleInstancesPolicy": "IgnoreNew",
        "Settings/ExecutionTimeLimit": "PT30M" if boot else "PT45M",
        "Settings/Enabled": "true",
        "Triggers/TimeTrigger/Enabled": "true",
        "Triggers/TimeTrigger/Repetition/Interval": "PT5M" if boot else "PT1M",
        "Actions/Exec/Command": str(executable),
        "Actions/Exec/Arguments": arguments,
    }
    if boot:
        logon = one(task, "Triggers/LogonTrigger/UserId").text or ""
        if not logon or (logon.upper().startswith("S-1-") and logon != user):
            raise ValueError("logon-user")
        expected["Triggers/LogonTrigger/Delay"] = "PT15S"
        expected["Triggers/LogonTrigger/Enabled"] = "true"
    if len(one(task, "Triggers")) != (2 if boot else 1) or len(one(actions, "Exec")) != 3:
        raise ValueError("ambiguous-action")
    if any(one(task, path).text != value for path, value in expected.items()):
        raise ValueError("settings-or-action")
    if Path(one(actions, "Exec/WorkingDirectory").text) != ROOT:
        raise ValueError("working-directory")


def candidate(name: str, raw: bytes, pin: str) -> tuple[bytes, str]:
    if len(raw) > 65536 or digest(raw) != pin or not raw.startswith(b"\xff\xfe"):
        raise ValueError("input-fingerprint")
    text = raw[2:].decode("utf-16-le")
    if "<!" in text or "\0" in text:
        raise ValueError("unsafe-xml")
    gui, child = interpreters()
    argv = command(name, child)
    script = plain(Path(argv[2]))
    entry = plain(ROOT / "scripts/windowless_task.py")
    original = f'-B "{script}" {argv[-1]}'
    wrapped = f'-I -S -B "{entry}" "{child}" {original}'
    validate(ET.fromstring(raw), name, child, original)
    before, after = [], []
    for tag, old, new in (("Command", str(child), str(gui)), ("Arguments", original, wrapped)):
        left = f"<{tag}>{old}</{tag}>"
        right = f"<{tag}>{new}</{tag}>"
        if text.count(left) != 1 or re.search(r'[&<>"]', str(entry) + str(child) + str(gui)):
            raise ValueError("unsupported-xml-form")
        text = text.replace(left, right, 1)
        before.append(left + "\n")
        after.append(right + "\n")
    proposed = b"\xff\xfe" + text.encode("utf-16-le")
    validate(ET.fromstring(proposed), name, gui, wrapped)
    delta = "".join(difflib.unified_diff(before, after, name + "/Exec", name + "/Exec.candidate"))
    return proposed, delta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=JOBS)
    parser.add_argument("xml", type=Path)
    parser.add_argument("sha256")
    args = parser.parse_args()
    try:
        if os.name != "nt" or not re.fullmatch(re.escape(args.name) + r"-before-\d{8}\.xml", args.xml.name):
            raise ValueError("not-export")
        with plain(args.xml).open("rb") as stream:
            out, delta = candidate(args.name, stream.read(65537), args.sha256)
        print("OFFLINE_ONLY HOLD principal-unverified", args.name, args.sha256, digest(out))
        if args.name == "AWX-PostBootRecovery":
            print("HOLD logon-identity-and-last-result-unverified")
        print(delta, end="")
    except (OSError, KeyError, ValueError, ET.ParseError, struct.error) as exc:
        print("HOLD", type(exc).__name__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
