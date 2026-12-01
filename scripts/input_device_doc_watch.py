#!/usr/bin/env python3
"""input_device_doc_watch.py — 입력 기기 공식 문서 드리프트 감시 (stdlib only).

configs/input-devices.yaml 의 sources 목록에 적힌 공식 문서를 읽어
이벤트 값·UUID·SDK 버전 변화를 감지한다. config는 읽기만 한다(절대 갱신 안 함).
변화가 있으면 data/agent-queue/input-device-drift.md 에 diff + 제안 패치를 남기고
사람/Codex가 적용한다.

exit: 0 변화 없음 / 3 변화 감지 / 2 오류(네트워크 실패 포함). 재시도 없음.
"""
import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_YAML = ROOT / "configs" / "input-devices.yaml"
ARBITER_JS = ROOT / "main" / "resources" / "static" / "assets" / "display" / "display-input-arbiter.js"
R1_JS = ROOT / "main" / "resources" / "static" / "assets" / "display" / "display-remote-r1.js"
PROTO_DOC = ROOT / "docs" / "wiki" / "even-r1-input-protocol.md"


def drift_file(root):
    return root / "data" / "agent-queue" / "input-device-drift.md"


def state_file(root):
    return root / "var" / "input-device-doc-watch" / "state.json"
TIMEOUT = 15

SOURCES = [
    {"id": "even-hub-device-apis", "kind": "hub-events",
     "url": "https://hub.evenrealities.com/docs/build/device-apis"},
    {"id": "npm-even-hub-sdk", "kind": "npm-version",
     "url": "https://registry.npmjs.org/@evenrealities%2feven_hub_sdk"},
    {"id": "mentra-r1kt", "kind": "r1-protocol",
     "url": "https://raw.githubusercontent.com/Mentra-Community/MentraOS/dev/"
            "mobile/modules/bluetooth-sdk/android/src/main/java/com/mentra/"
            "bluetoothsdk/controllers/R1.kt"},
    {"id": "meta-display-help", "kind": "content-hash",
     "url": "https://www.meta.com/help/smart-glasses/"},
]


def default_fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "awx-input-doc-watch/1.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as res:  # noqa: S310 (고정 공식 URL만)
        return res.read().decode("utf-8", "replace")


# ── 로컬 기준값: 소스 파일에서 읽는다 (하드코딩 금지) ──
def local_baseline(root=ROOT):
    base = {}
    arbiter = (root / ARBITER_JS.relative_to(ROOT)).read_text(encoding="utf-8") \
        if (root / ARBITER_JS.relative_to(ROOT)).exists() else ""
    m = re.search(r"HUB_EVENT_ACTION\s*=\s*\{([^}]*)\}", arbiter)
    events = {}
    if m:
        for kv in re.finditer(r"(\d+)\s*:\s*(?:'([^']+)'|null)", m.group(1)):
            events[int(kv.group(1))] = kv.group(2)
    base["hub_events"] = events
    r1 = (root / R1_JS.relative_to(ROOT)).read_text(encoding="utf-8") \
        if (root / R1_JS.relative_to(ROOT)).exists() else ""
    base["uuids"] = sorted(set(re.findall(
        r"bae800[0-9a-f]{2}-4f05-4503-8e65-3af1f7329d1f", r1.lower())))
    doc = (root / PROTO_DOC.relative_to(ROOT)).read_text(encoding="utf-8") \
        if (root / PROTO_DOC.relative_to(ROOT)).exists() else ""
    m = re.search(r"even_hub_sdk (\d+\.\d+\.\d+)", doc)
    base["sdk_floor"] = m.group(1) if m else None
    return base


# ── 소스별 추출·비교 ──
HUB_EVENT_NAMES = {
    0: "CLICK_EVENT", 1: "SCROLL_TOP_EVENT", 2: "SCROLL_BOTTOM_EVENT",
    3: "DOUBLE_CLICK_EVENT", 9: "LONG_PRESS_EVENT", 10: "LONG_PRESS_RELEASE_EVENT",
}


def check_hub_events(text, baseline):
    """Even Hub 문서에서 이벤트 이름→값 추출. JS 렌더 페이지면 토큰 부재 → unverified."""
    found = {}
    for code, name in HUB_EVENT_NAMES.items():
        m = re.search(re.escape(name) + r"[^0-9a-zA-Z]{0,40}?(\d+)", text)
        if m:
            found[code] = int(m.group(1))
    if not found:
        return {"status": "unverified", "detail": "event tokens not in fetched page"}
    drifts = []
    for code, remote_val in found.items():
        if code not in baseline["hub_events"]:
            drifts.append(f"event code {code} ({HUB_EVENT_NAMES.get(code,'?')}) not in local table")
        elif remote_val != code:
            drifts.append(f"{HUB_EVENT_NAMES[code]} value {remote_val} != expected {code}")
    return {"status": "drift" if drifts else "ok", "detail": "; ".join(drifts) or "event values match",
            "observed": found}


def check_npm_version(text, baseline, state):
    try:
        latest = json.loads(text).get("dist-tags", {}).get("latest")
    except ValueError:
        return {"status": "error", "detail": "npm registry JSON parse failed"}
    if not latest:
        return {"status": "error", "detail": "dist-tags.latest missing"}
    seen = state.get("npm-even-hub-sdk", {}).get("latest")
    drift = None
    if seen and seen != latest:
        drift = f"sdk version {seen} -> {latest}"
    elif baseline.get("sdk_floor") and latest != baseline["sdk_floor"]:
        drift = (f"sdk latest {latest} differs from doc floor {baseline['sdk_floor']} "
                 "(verify eventSource/event values before applying)")
    return {"status": "drift" if drift else "ok", "detail": drift or f"latest={latest}",
            "observed": latest}


R1_TOKENS = ["0x03", "0x04", "0x05", "0x80", "bae80001", "0xFC", "0x11"]


def check_r1_protocol(text, baseline):
    """MentraOS R1.kt에서 제스처 바이트·UUID 토큰 존재 확인."""
    low = text.lower()
    missing = [t for t in R1_TOKENS if t.lower() not in low]
    if "r1" not in low:
        return {"status": "error", "detail": "fetched file does not look like R1.kt"}
    if missing:
        return {"status": "drift",
                "detail": "missing protocol tokens in R1.kt: " + ", ".join(missing)}
    return {"status": "ok", "detail": "gesture bytes + UUID tokens present"}


def check_content_hash(text, baseline, state, source_id):
    h = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    seen = state.get(source_id, {}).get("sha16")
    if seen and seen != h:
        return {"status": "drift", "detail": f"content hash {seen} -> {h}", "observed": h}
    return {"status": "ok", "detail": f"sha16={h}", "observed": h}


CHECKERS = {
    "hub-events": check_hub_events,
    "npm-version": check_npm_version,
    "r1-protocol": check_r1_protocol,
    "content-hash": check_content_hash,
}


def load_state(root=ROOT):
    try:
        return json.loads(state_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(state, root=ROOT):
    p = state_file(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def write_drift(rows, root=ROOT):
    p = drift_file(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# input-device drift (자동 감지, 자동 적용 안 함)", ""]
    lines += [f"- `{r['id']}`: {r['detail']}" for r in rows]
    lines += ["", "## 제안 패치 (사람/Codex가 검토 후 적용)"]
    for r in rows:
        if r["id"] == "npm-even-hub-sdk":
            lines.append("- docs/wiki/even-r1-input-protocol.md 의 SDK 버전 바닥 갱신 검토")
        elif r["id"] == "even-hub-device-apis":
            lines.append("- display-input-arbiter.js HUB_EVENT_ACTION 값 재확인")
        elif r["id"] == "mentra-r1kt":
            lines.append("- display-remote-r1.js 제스처 바이트/UUID 재확인")
        else:
            lines.append("- Meta 공식 도움말 재확인 후 configs/input-devices.yaml 검토")
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run(fetcher=None, root=ROOT, quiet=False):
    fetch = fetcher or default_fetch
    baseline = local_baseline(root)
    state = load_state(root)
    results, errors, drifts = [], [], []
    for src in SOURCES:
        sid, kind = src["id"], src["kind"]
        try:
            text = fetch(src["url"])
        except Exception as exc:  # 네트워크 실패 = 오류 (재시도 없음)
            errors.append({"id": sid, "status": "error",
                           "detail": f"fetch failed: {type(exc).__name__}: {exc}"})
            continue
        if kind == "hub-events":
            r = check_hub_events(text, baseline)
        elif kind == "npm-version":
            r = check_npm_version(text, baseline, state)
            if r.get("observed"):
                state.setdefault(sid, {})["latest"] = r["observed"]
        elif kind == "r1-protocol":
            r = check_r1_protocol(text, baseline)
        else:
            r = check_content_hash(text, baseline, state, sid)
            if r.get("observed"):
                state.setdefault(sid, {})["sha16"] = r["observed"]
        r["id"] = sid
        results.append(r)
        if r["status"] == "drift":
            drifts.append(r)
        elif r["status"] == "error":
            errors.append(r)
    if not quiet:
        for r in results + errors:
            print(f"[doc-watch] {r['id']}: {r['status']} - {r['detail']}")
    if errors:
        return 2
    save_state(state, root)
    if drifts:
        write_drift(drifts, root)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(run())
