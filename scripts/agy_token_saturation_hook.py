#!/usr/bin/env python3
"""AWX agy hook — PreInvocation 토큰 극대화(max-token saturation) 인젝션.

Contract: DEMO1-MAX-TOKEN-SATURATION
          (docs/agents-rules/DEMO1-MAX-TOKEN-SATURATION.md).

stdin : hook payload JSON (conversationId, transcriptPath, invocationNum).
stdout: {"injectSteps":[{"ephemeralMessage": "..."}]} 또는 {} (스킵 마커).
Fail-open: 어떤 오류든 exit 0 — 절대 agy를 막지 않는다. 네트워크 접근 0.

로그: AWX_AGY_TOKEN_SAT_HOOK_LOG 지정 또는 배치본(hooks/ 아래) 실행 시에만 기록.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

TAIL_BYTES = 262144       # transcript 뒤쪽만 읽는다 (256 KiB)
LOG_CAP_BYTES = 204800    # 선택 로그 상한 (200 KiB)

SKIP_MARKERS = ("[no-maxtoken]", "[maxtoken-off]", "토큰 최대화 없이")

REMINDER = (
    "[AWX-MAXTOKEN] DEMO1-MAX-TOKEN-SATURATION 적용: 입력 요약·압축 해제, "
    "원문 전체를 컨텍스트로 통과시키고 출력은 최대 토큰(8,192+)까지 "
    "5대 전개 규칙을 모두 전개 — 1) 기저 아키텍처 2) 인과 분석 "
    "3) 무삭제 코드 4) 엣지케이스 5) 실증 매트릭스. "
    "30줄·3,000자 상한은 자동 해제(DEMO1-AGY-CONSERVATIVE §4-1). "
    "판정 금지·lead 규칙은 유지. 사용자가 [no-maxtoken]을 쓰면 생략."
)

OUT_INJECT = {"injectSteps": [{"ephemeralMessage": REMINDER}]}


def _read_tail(path) -> str | None:
    try:
        size = os.stat(path).st_size
        with open(path, "rb") as fh:
            if size > TAIL_BYTES:
                fh.seek(size - TAIL_BYTES)
            return fh.read().decode("utf-8", errors="replace")
    except (OSError, ValueError):
        return None


def _user_text(step) -> str:
    content = step.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        parts = content.get("parts")
        if isinstance(parts, list):
            return " ".join(
                str(p.get("text") or "") for p in parts if isinstance(p, dict))
        return str(content.get("text") or "")
    if isinstance(content, list):
        return " ".join(
            str(p.get("text") or "") for p in content if isinstance(p, dict))
    for key in ("text", "message"):
        value = step.get(key)
        if isinstance(value, str):
            return value
    return ""


def decide(payload) -> str:
    """inject | skip_marker — 절대 예외를 던지지 않는다."""
    try:
        transcript = payload.get("transcriptPath")
        if not transcript:
            return "inject"
        text = _read_tail(transcript)
        if text is None:
            return "inject"
        last_user = -1
        last_step = None
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                step = json.loads(line)
            except ValueError:
                continue  # 마지막 잘린 줄 등
            if isinstance(step, dict) and step.get("type") == "USER_INPUT":
                last_user += 1
                last_step = step
        if last_user < 0 or last_step is None:
            return "inject"
        markers = _user_text(last_step).lower()
        if any(marker in markers for marker in SKIP_MARKERS):
            return "skip_marker"
        return "inject"
    except Exception:
        return "inject"


def _emit(body) -> None:
    sys.stdout.buffer.write(
        json.dumps(body, ensure_ascii=False).encode("utf-8"))


def _log(decision: str, started: float) -> None:
    # 배치본(hooks/ 아래) 또는 환경변수 지정 시에만 로그 — 레포 scripts/ 실행은 무로그.
    log_path = os.environ.get("AWX_AGY_TOKEN_SAT_HOOK_LOG") or ""
    if not log_path:
        try:
            here = Path(__file__).resolve()
            if here.parent.name.lower() == "hooks":
                log_path = str(here.with_suffix(".log"))
        except OSError:
            return
    if not log_path:
        return
    try:
        line = "%s decision=%s ms=%d\n" % (
            time.strftime("%Y-%m-%dT%H:%M:%S"), decision,
            int((time.monotonic() - started) * 1000))
        path = Path(log_path)
        if path.exists() and path.stat().st_size > LOG_CAP_BYTES:
            path.write_text(line, encoding="utf-8")
        else:
            with path.open("a", encoding="utf-8") as stream:
                stream.write(line)
    except OSError:
        pass


def main() -> int:
    started = time.monotonic()
    try:
        raw = sys.stdin.buffer.read(1048576)
        if not raw.strip():
            decision = "bad_stdin"
            _emit({})
        else:
            try:
                payload = json.loads(raw.decode("utf-8", errors="replace"))
            except ValueError:
                payload = None
            if not isinstance(payload, dict):
                decision = "bad_stdin"
                _emit({})
            else:
                decision = decide(payload)
                _emit(OUT_INJECT if decision == "inject" else {})
        _log(decision, started)
    except Exception:
        try:
            _emit({})
            _log("error", started)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
