#!/usr/bin/env python3
"""mcp_arg_sanitizer.py — MCP 도구 인자 스키마 사전 정화기.

Codex 세션 마찰 분석(b10)에서 반복 실패로 확인된 MCP 호출 패턴을 호출 전에 정화한다:
- glm_agent.glm_delegate_task: role 이 ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ 위반
  (한국어 역할명 "검수자" 등이 그대로 전달되어 schema validation 실패)
- codex_app.read_thread: turnLimit > 10 으로 schema maximum 위반
- automation update 계열: targetThreadId 누락으로 required 필드 실패
- 인자 키 표기 변형: turn_limit / turn-limit / ThreadId 같은 하이픈·언더스코어·
  대소문자 변형으로 전달되어 additionalProperties/required 스키마 거부
- 인자 dict 가 JSON 문자열로 직렬화되어 전달되어 type:object 검증 실패

정화는 값을 보존하는 방향으로만 수행하고 원본 dict 는 변경하지 않는다.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Optional

ROLE_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MAX_ROLE_LEN = 64
MAX_TURN_LIMIT = 10
DEFAULT_THREAD_TARGET = "current"

# 한국어 역할명 -> 영문 힌트. 힌트가 있으면 "<hint>_<romanized>" 형태로 슬러그를 만든다.
ROLE_HINTS = {
    "검수자": "verifier",
    "검수": "verifier",
    "검증": "verifier",
    "리뷰어": "reviewer",
    "리뷰": "reviewer",
    "검토": "reviewer",
    "판정": "judge",
    "심판": "judge",
    "분석가": "analyst",
    "분석": "analyst",
    "계획": "planner",
    "기획": "planner",
    "실행자": "executor",
    "실행": "executor",
    "개발자": "developer",
    "코더": "coder",
    "테스터": "tester",
    "테스트": "tester",
    "작성자": "writer",
    "편집자": "editor",
    "조정자": "coordinator",
    "오케스트레이터": "orchestrator",
    "요약": "summarizer",
    "번역": "translator",
    "관리자": "manager",
}

# 한글 음절 로마자화 테이블 (개정 로마자 표기 단순화판)
_HANGUL_BASE = 0xAC00
_HANGUL_LAST = 0xD7A3
_CHOSEONG = [
    "g", "kk", "n", "d", "tt", "r", "m", "b", "pp", "s",
    "ss", "", "j", "jj", "ch", "k", "t", "p", "h",
]
_JUNGSEONG = [
    "a", "ae", "ya", "yae", "eo", "e", "yeo", "ye", "o", "wa",
    "wae", "oe", "yo", "u", "wo", "we", "wi", "yu", "eu", "ui", "i",
]
_JONGSEONG = [
    "", "k", "k", "k", "n", "n", "n", "t", "l", "k",
    "m", "p", "l", "l", "p", "l", "m", "p", "p", "t",
    "t", "ng", "t", "t", "k", "t", "p", "h",
]


def _romanize_char(ch: str) -> Optional[str]:
    """한글 음절 하나를 로마자로 변환. 한글이 아니면 None."""
    code = ord(ch)
    if not (_HANGUL_BASE <= code <= _HANGUL_LAST):
        return None
    offset = code - _HANGUL_BASE
    cho = offset // 588
    jung = (offset % 588) // 28
    jong = offset % 28
    return _CHOSEONG[cho] + _JUNGSEONG[jung] + _JONGSEONG[jong]


def _romanize(text: str) -> str:
    """임의 문자열을 ASCII 슬러그로 변환 (한글은 로마자화, 그 외 비허용 문자는 구분자)."""
    out = []
    for ch in text:
        rom = _romanize_char(ch)
        if rom is not None:
            out.append(rom)
        elif ch.isascii() and (ch.isalnum() or ch in "._-"):
            out.append(ch)
        else:
            out.append("_")
    slug = re.sub(r"_+", "_", "".join(out)).strip("_")
    return slug


def sanitize_role(role_str: Any) -> str:
    """임의 역할 문자열을 ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ 준수 슬러그로 변환한다.

    예: "검수자" -> "verifier_geomsuja". 이미 유효한 ASCII role 은 그대로 반환.
    """
    candidate = role_str.strip() if isinstance(role_str, str) else ""
    if candidate and ROLE_SLUG_RE.match(candidate):
        return candidate

    hint = ""
    for key, val in ROLE_HINTS.items():
        if key and key in candidate:
            hint = val
            break

    slug = _romanize(candidate)
    if hint and slug and slug != hint:
        result = f"{hint}_{slug}"
    else:
        result = hint or slug

    result = re.sub(r"^[^A-Za-z0-9]+", "", result) or "agent"
    result = result[:MAX_ROLE_LEN].rstrip("._-") or "agent"
    if not ROLE_SLUG_RE.match(result):
        result = "agent"
    return result


# --- 인자 키 표기 정규화 ---------------------------------------------------
# camelCase 스키마가 확인된 파라미터 표준명. devin_sub/codex_sol 계열의 실제
# snake_case 파라미터(run_id, run_dir, timeout_sec, allowed_paths, dry_run)와
# 겹치지 않는 이름만 넣는다 — 실제 snake 스키마 키를 camel 로 바꾸면 역효과다.
CANONICAL_ARG_KEYS = (
    "turnLimit",
    "threadId",
    "threadIds",
    "targetThreadId",
    "sessionId",
    "automationId",
    "taskId",
    "requestId",
    "nodeRole",
    "preferredDevice",
    "role",
)

_CAMEL_SPLIT_RE = re.compile(r"[A-Z]+(?![a-z])|[A-Z][a-z0-9]*|[a-z0-9]+")


def _key_variants(canonical: str) -> set:
    """camelCase 표준명의 관측 표기 변형을 만든다.

    "targetThreadId" -> {"targetthreadid", "target_thread_id",
    "target-thread-id", "target.thread.id"}
    """
    parts = [p.lower() for p in _CAMEL_SPLIT_RE.findall(canonical)]
    flat = "".join(parts)
    return {flat, "_".join(parts), "-".join(parts), ".".join(parts)}


KEY_ALIASES: Dict[str, str] = {}
for _canon in CANONICAL_ARG_KEYS:
    KEY_ALIASES[_canon.lower()] = _canon
    for _variant in _key_variants(_canon):
        KEY_ALIASES.setdefault(_variant, _canon)


def _coerce_args(args: Any) -> Dict[str, Any]:
    """dict | JSON 문자열 | None -> dict 사본. 그 외 타입은 빈 dict."""
    if args is None:
        return {}
    if isinstance(args, str):
        try:
            parsed = json.loads(args)
        except ValueError:
            return {}
        return dict(parsed) if isinstance(parsed, dict) else {}
    try:
        return dict(args)
    except (TypeError, ValueError):
        return {}


def normalize_arg_keys(args: Any, tool_name: str = "") -> Dict[str, Any]:
    """인자 키의 하이픈/언더스코어/대소문자 변형을 표준 camelCase 이름으로 정규화한다.

    - CANONICAL_ARG_KEYS 의 표기 변형(turn_limit, turn-limit, TurnLimit 등)은
      도구와 무관하게 표준명으로 바꾼다 — 케밥/변형 키는 어떤 관측 스키마에서도
      유효하지 않아 유지할 이유가 없다.
    - 표준 키가 이미 있으면 변형 키는 버린다(중복 프로퍼티 자체가 스키마 위반이며
      표준 철자가 명시적으로 올바른 값이다). 순서와 무관하게 표준 키 값이 이긴다.
    - 알려지지 않은 케밥 키는 `foo-bar` -> `foo_bar` 로 완화한다(케밥은 항상 무효).
    - tool_name 은 향후 스키마별 분기용 예약 인자이며 현재는 사용하지 않는다.
    """
    del tool_name  # reserved
    src = _coerce_args(args)
    out: Dict[str, Any] = {}
    for key, val in src.items():
        if not isinstance(key, str):
            out[key] = val
            continue
        canon = KEY_ALIASES.get(key.lower())
        if canon is not None:
            if canon != key:
                out.setdefault(canon, val)
            else:
                out[key] = val
            continue
        if "-" in key:
            out[key.replace("-", "_")] = val
            continue
        out[key] = val
    return out


def sanitize_read_thread(args: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """read_thread 계열 인자의 turnLimit 을 스키마 상한(10)으로 클램프한다."""
    out = normalize_arg_keys(args)
    if out.get("turnLimit") is not None:
        try:
            limit = int(out["turnLimit"])
        except (TypeError, ValueError):
            limit = MAX_TURN_LIMIT
        out["turnLimit"] = max(1, min(limit, MAX_TURN_LIMIT))
    return out


def sanitize_automation_update(args: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """automation update 계열 인자에 targetThreadId 가 없으면 기본 대상을 채운다."""
    out = normalize_arg_keys(args)
    if not out.get("targetThreadId"):
        out["targetThreadId"] = (
            out.get("threadId") or out.get("thread_id") or out.get("id") or DEFAULT_THREAD_TARGET
        )
    return out


def sanitize_tool_input(tool_name: str, args: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """도구 이름과 인자를 보고 해당하는 정화를 적용한 새 dict 를 반환한다.

    - 인자 키의 하이픈/언더스코어/대소문자 변형을 표준 camelCase 명으로 정규화
    - 인자가 JSON 문자열이면 dict 로 역직렬화한 뒤 정화
    - role 문자열 인자가 있으면 도구와 무관하게 스키마 슬러그로 정화
    - 이름에 read_thread 가 있거나 turnLimit 인자가 있으면 상한 클램프
    - 이름에 automation + (update|manage) 가 있으면 targetThreadId 보장
    """
    out = normalize_arg_keys(args)
    name = (tool_name or "").lower()

    if isinstance(out.get("role"), str):
        out["role"] = sanitize_role(out["role"])
    if "read_thread" in name or "turnLimit" in out:
        out = sanitize_read_thread(out)
    if "automation" in name and ("update" in name or "manage" in name):
        out = sanitize_automation_update(out)
    return out
