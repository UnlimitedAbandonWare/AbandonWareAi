#!/usr/bin/env python3
"""wearable_signal_router.py — 웨어러블 디스플레이 신호 라우터 (MRBD vs G2).

레이벤메타 디스플레이(MRBD, 600x600 RGB)와 이븐리얼리티 G2(576x288 Green Mono)를
분리된 디바이스 레인으로 인식하고, 신호/작업 텍스트 하나를 올바른 디바이스·
시그널·스킬·정확한 명령으로 라우팅한다. dot_tool_pick.py 가 도구 전반을 고를
때 이 스크립트가 두 안경 레인의 적재적소 신호 전달을 전담한다.

Usage:
    python -B scripts/wearable_signal_router.py "<signal or ask>"   # JSON route
    python -B scripts/wearable_signal_router.py "g2 재시작" --text   # 한 줄 모드
    python -B scripts/wearable_signal_router.py --device mrbd "캡션" # 디바이스 강제
    python -B scripts/wearable_signal_router.py --list               # 신호 표
    python -B scripts/wearable_signal_router.py --verify             # 참조 파일 검증

Exit codes: 0 ok (또는 --verify 전부 존재) / 2 usage / 3 --verify 누락 있음.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

SCHEMA = "awx.wearable-signal-router.v1"
SCRIPTS = Path(__file__).resolve().parent
DEFAULT_ROOT = SCRIPTS.parent
INDEX_DOC = "docs/display/WEARABLE_DISPLAY_SIGNAL_INDEX.md"

# --- 디바이스 레인: 사양·자산·게이트는 docs/display/WEARABLE_DISPLAY_SIGNAL_INDEX.md
# 와 쌍을 이룬다. 스펙 값은 mutable-spec 정책상 변수 — 변경 시 양쪽을 같이 고친다.
DEVICES = {
    "mrbd": {
        "name": "Meta Ray-Ban Display (MRBD)",
        "resolution": "600x600",
        "color": "RGB",
        "keywords": ["mrbd", "meta display", "meta-display", "메타 디스플레이",
                     "레이벤", "ray-ban", "rayban", "600x600", "receiver.js",
                     "메타디스플레이", "메타 안경", "meta lens"],
        "assets": ["main/resources/static/assets/display/meta/receiver.js",
                   "main/resources/static/assets/display/meta/index.html",
                   "main/resources/static/assets/display/meta/boot.js"],
        "docs": ["docs/meta-display-integration.md",
                 "docs/meta-display-verification.md",
                 "docs/META_DISPLAY_CUE_LLM_SPEC.md",
                 "docs/agents-rules/DEMO1-META-DISPLAY.md",
                 "docs/agents-rules/DEMO1-LENS-VISUAL-VERIFY.md",
                 "docs/agents-rules/DEMO1-MRBD-VISUAL-GATE.md"],
        "signals": {
            "restart-verify": {
                "skill": "demo1-dev-reload",
                "primary": ".\\Close-Meta-Display.bat; .\\Start-Meta-Display.bat; .\\Verify-Meta-Display.bat",
                "fallbacks": [".\\Debug-Meta-Display.bat",
                              ".\\Start-RAG.bat",
                              ".\\ForceRestart-RAG.bat"],
                "check": ["Close-Meta-Display.bat", "Start-Meta-Display.bat",
                          "Verify-Meta-Display.bat"],
                "note": "순서 고정 Close→Start→Verify, 18180 재기동은 FREE",
            },
            "lens-caption": {
                "skill": "demo1-meta-display-simple-caption",
                "primary": "Get-Content .agents\\skills\\demo1-meta-display-simple-caption\\SKILL.md",
                "fallbacks": [],
                "check": [],
                "note": "렌즈에 보일 문구·줄 예산 결정",
            },
            "visual-gate": {
                "skill": None,
                "primary": "python -B scripts/mrbd_visual_gate.py --label <topic>",
                "fallbacks": ["node tools\\lens_visual_check\\lens_visual_check.cjs"],
                "check": ["scripts/mrbd_visual_gate.py",
                          "tools/lens_visual_check/lens_visual_check.cjs"],
                "note": "600x600 PNG+results.json 없으면 최대 PARTIAL",
            },
            "sync-client": {
                "skill": "demo1-meta-display-sync-client",
                "primary": "Get-Content .agents\\skills\\demo1-meta-display-sync-client\\SKILL.md",
                "fallbacks": [],
                "check": [],
                "note": "렌즈 힌트 싱크 클라이언트",
            },
            "resume-intake": {
                "skill": "demo1-meta-display-resume",
                "primary": "Get-Content .agents\\skills\\demo1-meta-display-resume\\SKILL.md",
                "fallbacks": [],
                "check": [],
                "note": "Meta Display 태스크 E0 intake/재개",
            },
            "docs-index": {
                "skill": None,
                "primary": "Get-Content " + INDEX_DOC.replace("/", "\\"),
                "fallbacks": ["Get-Content docs\\meta-display-integration.md"],
                "check": [INDEX_DOC, "docs/meta-display-integration.md"],
                "note": "디바이스 문서 체계 인덱스",
            },
        },
    },
    "g2": {
        "name": "Even Realities G2",
        "resolution": "576x288",
        "color": "Green Mono",
        "keywords": ["g2", "even realities", "even-realities", "이븐",
                     "이븐리얼리티", "576x288", "green mono", "even hub",
                     "evenhub", "9898", "g2 안경"],
        "assets": ["main/resources/static/assets/display/display-g2-qr.js"],
        "docs": ["docs/hardware/EVEN_REALITIES_G2_SPEC_GUIDE.md",
                 "docs/kb/2026-11-04-g2-display-576x288.md",
                 "docs/kb/2026-11-04-g2-render-guidelines.md",
                 "docs/kb/2026-11-04-g2-troubleshooting-matrix.md",
                 "docs/kb/2026-11-04-g2-agent-quickref.md"],
        "signals": {
            "restart-verify": {
                "skill": "demo1-g2-display-verification",
                "primary": ".\\Close-G2-Display.bat; .\\Start-G2-Display.bat; .\\Verify-G2-Display.bat",
                "fallbacks": [".\\Debug-G2-Display.bat",
                              "powershell -NoProfile -File scripts\\g2_stage_status_v2.ps1"],
                "check": ["Close-G2-Display.bat", "Start-G2-Display.bat",
                          "Verify-G2-Display.bat", "scripts/g2_stage_status_v2.ps1"],
                "note": "순서 고정 Close→Start→Verify",
            },
            "lens-caption": {
                "skill": "demo1-g2-display-simple-caption",
                "primary": "Get-Content .agents\\skills\\demo1-g2-display-simple-caption\\SKILL.md",
                "fallbacks": [],
                "check": [],
                "note": "576x288 Green Mono 렌즈 문구·줄 예산",
            },
            "visual-gate": {
                "skill": "demo1-g2-simulator-automation",
                "primary": "Get-Content .agents\\skills\\demo1-g2-simulator-automation\\SKILL.md",
                "fallbacks": [".\\Verify-G2-Display.bat",
                              "powershell -NoProfile -File scripts\\g2_stage_status_v2.ps1"],
                "check": ["Verify-G2-Display.bat", "scripts/g2_stage_status_v2.ps1"],
                "note": "Even Hub Simulator 자동화(포트 9898) 헤드리스 시각 검증",
            },
            "sync-client": {
                "skill": "demo1-g2-display-sync-client",
                "primary": "Get-Content .agents\\skills\\demo1-g2-display-sync-client\\SKILL.md",
                "fallbacks": [],
                "check": [],
                "note": "G2 렌즈 힌트/답변 싱크 클라이언트",
            },
            "resume-intake": {
                "skill": "demo1-g2-display-resume",
                "primary": "Get-Content .agents\\skills\\demo1-g2-display-resume\\SKILL.md",
                "fallbacks": [],
                "check": [],
                "note": "G2 디스플레이 태스크 E0 intake/재개",
            },
            "docs-index": {
                "skill": None,
                "primary": "Get-Content " + INDEX_DOC.replace("/", "\\"),
                "fallbacks": ["Get-Content docs\\hardware\\EVEN_REALITIES_G2_SPEC_GUIDE.md"],
                "check": [INDEX_DOC, "docs/hardware/EVEN_REALITIES_G2_SPEC_GUIDE.md"],
                "note": "디바이스 문서 체계 인덱스",
            },
        },
    },
}

# --- 시그널 키워드: 소문자 substring 매치. 순서 = 우선순위 (먼저 매칭이 이김).
SIGNAL_KEYWORDS = [
    ("restart-verify", ["재시작", "재기동", "restart", "verify", "검증",
                        "기동", "부팅", "켜기", "health", "헬스", "안 떠",
                        "안나옴", "안 나옴"]),
    ("lens-caption", ["캡션", "caption", "렌즈", "lens", "문구", "자막",
                      "표시할 내용", "줄 예산", "line budget", "텍스트 표시"]),
    ("visual-gate", ["visual", "실화면", "스크린샷", "screenshot", "게이트",
                     "렌더", "render", "600x600", "576x288", "화면 확인"]),
    ("sync-client", ["sync", "싱크", "힌트 동기", "hint sync", "동기화"]),
    ("resume-intake", ["resume", "재개", "intake", "e0", "이어하기"]),
    ("docs-index", ["docs", "문서", "index", "인덱스", "spec", "스펙",
                    "매핑", "라우팅 표", "문서 체계"]),
]

DEFAULT_SIGNAL = "docs-index"


def _norm(text: str) -> str:
    return (text or "").lower()


def _resolve_path(root: Path, p: str) -> Path:
    path = Path(p)
    return path if path.is_absolute() else (root / p)


def _skill_md(root: Path, name: str) -> Path:
    return root / ".agents" / "skills" / name / "SKILL.md"


def detect_device(text: str) -> tuple:
    """키워드 점수로 디바이스 추정. (device_id, score, 양쪽점수 dict)"""
    t = _norm(text)
    scores = {}
    for dev_id, dev in DEVICES.items():
        scores[dev_id] = sum(1 for kw in dev["keywords"] if kw in t)
    best = max(scores, key=lambda k: scores[k])
    if scores[best] == 0:
        return None, 0, scores
    # 동점이면 모호 — 어느 한 쪽을 임의로 고르지 않는다.
    tied = [d for d, s in scores.items() if s == scores[best]]
    if len(tied) > 1:
        return None, scores[best], scores
    return best, scores[best], scores


def detect_signal(text: str) -> str:
    t = _norm(text)
    for sig_id, keywords in SIGNAL_KEYWORDS:
        if any(kw in t for kw in keywords):
            return sig_id
    return DEFAULT_SIGNAL


def route(root: Path, ask: str, device: str | None = None) -> dict:
    if not isinstance(ask, str):
        ask = ""
    dev_id, dev_score, dev_scores = (None, 0, {})
    ambiguous = False
    if device:
        dev_id = device if device in DEVICES else None
    else:
        dev_id, dev_score, dev_scores = detect_device(ask)
        ambiguous = dev_id is None and any(dev_scores.values())
    sig_id = detect_signal(ask)

    if dev_id is None:
        # 디바이스 불명: 두 레인 요약 + 인덱스 문서로 보낸다 (실행 아님, 추천).
        return {
            "schemaVersion": SCHEMA,
            "ask": ask[:200],
            "device": None,
            "ambiguous": ambiguous,
            "deviceScores": dev_scores,
            "signal": sig_id,
            "lanes": {d: {"name": DEVICES[d]["name"],
                          "resolution": DEVICES[d]["resolution"],
                          "color": DEVICES[d]["color"]} for d in DEVICES},
            "primary": "Get-Content " + INDEX_DOC.replace("/", "\\"),
            "fallbacks": ["python -B scripts/wearable_signal_router.py --list"],
            "check": [INDEX_DOC],
            "verifiedExisting": _resolve_path(root, INDEX_DOC).is_file(),
            "executionStatus": "NOT_RUN",
            "syntaxHint": "wearable_signal_router.py [--device mrbd|g2] \"<signal>\"",
        }

    dev = DEVICES[dev_id]
    sig = dev["signals"][sig_id]
    missing = [p for p in sig["check"]
               if not _resolve_path(root, p).is_file()]
    skill_name = sig["skill"]
    skill_ok = True
    skill_info = None
    if skill_name:
        md = _skill_md(root, skill_name)
        try:
            exists = md.is_file()
        except OSError:
            exists = False
        skill_ok = exists
        skill_info = {"name": skill_name,
                      "path": ".agents/skills/%s/SKILL.md" % skill_name,
                      "exists": exists}
    return {
        "schemaVersion": SCHEMA,
        "ask": ask[:200],
        "device": dev_id,
        "deviceSpec": {"name": dev["name"], "resolution": dev["resolution"],
                       "color": dev["color"]},
        "ambiguous": ambiguous,
        "signal": sig_id,
        "signalNote": sig["note"],
        "skill": skill_info,
        "primary": sig["primary"],
        "fallbacks": sig["fallbacks"],
        "assets": dev["assets"],
        "docs": dev["docs"],
        "missingPaths": missing,
        "verifiedExisting": skill_ok and not missing,
        # 추천만 한다 — 실행 결과가 아니므로 항상 NOT_RUN.
        "executionStatus": "NOT_RUN",
        "syntaxHint": sig["primary"],
    }


def cmd_list() -> int:
    print("| signal | MRBD primary | G2 primary |")
    print("|---|---|---|")
    seen = []
    for dev_id in DEVICES:
        for sig_id in DEVICES[dev_id]["signals"]:
            if sig_id not in seen:
                seen.append(sig_id)
    for sig_id in seen:
        mrbd = DEVICES["mrbd"]["signals"][sig_id]["primary"].replace("|", "\\|")
        g2 = DEVICES["g2"]["signals"][sig_id]["primary"].replace("|", "\\|")
        print("| %s | `%s` | `%s` |" % (sig_id, mrbd, g2))
    return 0


def cmd_verify(root: Path) -> int:
    rows = []
    ok = True
    for dev_id, dev in DEVICES.items():
        paths = set(dev["assets"]) | set(dev["docs"]) | {INDEX_DOC}
        for sig in dev["signals"].values():
            paths.update(sig["check"])
            sk = sig["skill"]
            if sk:
                md = _skill_md(root, sk)
                try:
                    exists = md.is_file()
                except OSError:
                    exists = False
                rows.append({"device": dev_id,
                             "path": ".agents/skills/%s/SKILL.md" % sk,
                             "exists": exists})
                ok = ok and exists
        for p in sorted(paths):
            try:
                exists = _resolve_path(root, p).is_file()
            except OSError:
                exists = False
            rows.append({"device": dev_id, "path": p, "exists": exists})
            ok = ok and exists
    out = {"schemaVersion": SCHEMA, "action": "verify",
           "allOk": ok, "checks": rows}
    print(json.dumps(out, ensure_ascii=True, indent=1))
    return 0 if ok else 3


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("ask", nargs="?", default="")
    ap.add_argument("--device", choices=sorted(DEVICES), default=None,
                    help="디바이스 레인 강제 (mrbd|g2)")
    ap.add_argument("--text", action="store_true", help="한 줄 출력")
    ap.add_argument("--list", action="store_true", help="신호×디바이스 표")
    ap.add_argument("--verify", action="store_true",
                    help="매핑된 파일/스킬 존재 검증")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()

    if args.list:
        return cmd_list()
    if args.verify:
        return cmd_verify(root)
    if not args.ask:
        ap.error("signal 텍스트가 필요하다 (또는 --list/--verify)")
        return 2
    out = route(root, args.ask, device=args.device)
    if args.text:
        sk = (out.get("skill") or {}).get("name") or "none"
        print("device=%s | signal=%s | skill=%s | run: %s" % (
            out.get("device"), out.get("signal"), sk,
            out.get("primary")))
    else:
        print(json.dumps(out, ensure_ascii=True, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
