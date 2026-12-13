#!/usr/bin/env python3
"""
codex_ask_audit.py
==================
Codex 세션 rollout(.jsonl)에서 request_user_input* 선택 카드 호출을 읽기 전용으로
집계한다. 카드를 띄운 시각(KST), 세션, 질문 제목(200자), 옵션, 같은
questionItemId structured reply까지 걸린 시간(없으면 NO_REPLY)을 뽑고,
각 질문을 codex_question_classifier.classify 에 넣어 verdict/rule 을 붙인다.
분류기가 AUTO인데 카드를 띄운 경우는 AVOIDABLE_ASK 로 센다.

Usage:
  python -B scripts/codex_ask_audit.py [--days 3] [--rollout FILE.jsonl] [--json]

Exit codes: 0 정상, 2 사용법 오류. 표준 라이브러리만 사용, 네트워크 없음.
"""

import argparse
import glob
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from codex_question_classifier import LANE_ACTION_BY_VERDICT, classify  # noqa: E402


def _utf8_stdio():
    # [WHY 2026-11-09] cp949 콘솔(Windows 기본)에서 em-dash/한글 출력이
    # UnicodeEncodeError로 즉사하지 않게 stdout/stderr을 UTF-8 replace로 고정.
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


_utf8_stdio()

KST = timezone(timedelta(hours=9))

# 비밀값 가림 — 출력/evidence에 원문을 남기지 않는다.
SECRET_RE = re.compile(
    r"sk-[A-Za-z0-9_-]{6,}"
    r"|vck_[A-Za-z0-9]{6,}"
    r"|Bearer\s+[A-Za-z0-9._~+/=-]{8,}"
    r"|api[_-]?key\s*[=:]\s*\S+"
    r"|gAAAA[A-Za-z0-9_-]{6,}"
    r"|xox[baprs]-[A-Za-z0-9-]{6,}"
    r"|AIza[0-9A-Za-z_-]{10,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----",
    re.IGNORECASE,
)

CALL_NAME_RE = re.compile(r"^request_user_input")
CALL_ID_RE = re.compile(r"call_[A-Za-z0-9_-]+")

SEVERITY = {"AUTO": 0, "HOLD": 1, "ASK_ONCE": 2}


def redact(text):
    return SECRET_RE.sub("[REDACTED]", text or "")


def _parse_ts(value):
    if isinstance(value, (int, float)):
        try:
            seconds = value / 1000.0 if value > 1e12 else value
            return datetime.fromtimestamp(seconds, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None


def _kst(dt):
    return dt.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S")


def _session_id(path):
    name = os.path.basename(path)
    m = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
                  name)
    return m.group(1) if m else os.path.splitext(name)[0]


def _payload_texts(payload):
    """message payload의 content/message 문자열을 순서대로 돌려준다."""
    out = []
    content = payload.get("content")
    if isinstance(content, list):
        for c in content:
            if isinstance(c, dict) and c.get("text"):
                out.append(str(c["text"]))
    elif isinstance(content, str) and content:
        out.append(content)
    msg = payload.get("message")
    if isinstance(msg, str) and msg:
        out.append(msg)
    return out


def _decode_arguments(raw):
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}")
    except Exception:
        return {}


def _question_reply_items(text):
    """<send_user_message_question_reply> 뒤의 JSON 배열을 decoder로 추출.

    questionItemId 문자열 자체에 대괄호가 들어 있으므로 regex로 첫 `]`까지
    자르면 안 된다. JSONDecoder.raw_decode는 문자열 escape를 정확히 소비하고
    닫는 태그 앞에서 멈춘다.
    """
    tag = "<send_user_message_question_reply>"
    decoder = json.JSONDecoder()
    items = []
    pos = 0
    while True:
        start = text.find(tag, pos)
        if start < 0:
            break
        idx = start + len(tag)
        while idx < len(text) and text[idx].isspace():
            idx += 1
        parsed = None
        end = idx
        if idx < len(text) and text[idx] == "[":
            try:
                parsed, end = decoder.raw_decode(text, idx)
            except Exception:
                parsed = None
        if parsed is None:
            close = text.find("</send_user_message_question_reply>", idx)
            end = close if close >= 0 else len(text)
            try:
                parsed = json.loads(text[idx:end].strip())
            except Exception:
                parsed = []
        if isinstance(parsed, list):
            items.extend(x for x in parsed if isinstance(x, dict))
        pos = max(end, idx + 1)
    return items


def _question_item_call_id(question_item_id):
    """questionItemId에서 request_user_input* call_id를 collision-safe하게 추출."""
    parsed = None
    raw = ""
    if isinstance(question_item_id, (list, tuple)):
        parsed = question_item_id
    elif isinstance(question_item_id, str):
        raw = question_item_id.strip()
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = None
    else:
        return None
    if isinstance(parsed, (list, tuple)) and len(parsed) >= 2:
        tool = str(parsed[0])
        cid = str(parsed[1])
        if tool.startswith("request_user_input") and cid.startswith("call_"):
            return cid
        return None
    m = re.search(r"request_user_input[^\r\n]*?(call_[A-Za-z0-9_-]+)", raw)
    if m:
        return m.group(1)
    m = CALL_ID_RE.search(raw)
    return m.group(0) if m else None


def scan_rollout(path):
    """rollout jsonl 하나 -> 카드 dict 리스트 (시간순).

    wait_min은 questionItemId가 같은 structured reply만 측정한다. 일반 다음 턴
    사용자 메시지는 reply가 아니며, task_complete 이후면 idle_gap_min으로 분리한다.
    """
    calls = {}          # call_id -> card dict (순서 유지)
    outputs = {}        # call_id -> output snippet
    user_ts = []        # 모든 사용자 메시지 시각 (다음 턴 감지용)
    reply_ts = {}       # call_id -> structured question reply 시각 목록
    task_complete_ts = []
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return []
    with fh:
        for line in fh:
            if ("request_user_input" not in line
                    and '"role":"user"' not in line
                    and '"role": "user"' not in line
                    and "send_user_message_question_reply" not in line
                    and "task_complete" not in line):
                continue
            try:
                j = json.loads(line)
            except Exception:
                continue
            p = j.get("payload") or {}
            ts = _parse_ts(j.get("timestamp"))
            if j.get("type") == "event_msg":
                event_ts = ts or _parse_ts(p.get("completed_at"))
                if p.get("type") == "task_complete" and event_ts:
                    task_complete_ts.append(event_ts)
                elif p.get("type") == "item_completed" and event_ts:
                    item = p.get("item") or {}
                    item_type = re.sub(
                        r"[_\s-]", "", str(item.get("type", "")).lower())
                    if item_type == "usermessage":
                        user_ts.append(event_ts)
                        for text in _payload_texts(item):
                            for reply in _question_reply_items(text):
                                cid = _question_item_call_id(
                                    reply.get("questionItemId"))
                                if cid:
                                    reply_ts.setdefault(cid, []).append(event_ts)
                continue
            if j.get("type") != "response_item":
                continue
            if p.get("type") == "function_call" and CALL_NAME_RE.match(
                    str(p.get("name", ""))):
                cid = p.get("call_id") or p.get("id") or ""
                qs = _decode_arguments(p.get("arguments", "{}")).get("questions", [])
                questions = []
                for q in qs:
                    full = redact(str(q.get("title", "")))
                    title = full[:200]
                    options = [redact(str(o))[:160]
                               for o in q.get("options", [])]
                    verdict = classify(full)
                    questions.append({
                        "title": title,
                        "options": options,
                        "verdict": verdict["verdict"],
                        "rule": verdict["rule"],
                        "laneAction": verdict.get(
                            "laneAction",
                            LANE_ACTION_BY_VERDICT.get(verdict["verdict"],
                                                       "HOLD_LANE")),
                    })
                worst = "AUTO"
                for q in questions:
                    if SEVERITY[q["verdict"]] > SEVERITY[worst]:
                        worst = q["verdict"]
                calls[cid] = {
                    "file": os.path.basename(path),
                    "session": _session_id(path),
                    "ts_utc": j.get("timestamp"),
                    "ts_kst": _kst(ts) if ts else "?",
                    "_ts": ts,
                    "call_id": cid,
                    "questions": questions,
                    "verdict": worst,
                    "laneAction": LANE_ACTION_BY_VERDICT.get(worst, "HOLD_LANE"),
                    "wait_min": None,
                    "replied": False,
                    "reply_kind": "none",
                    "idle_gap_min": None,
                    "task_complete_next_turn_gap_min": None,
                    "output": "",
                }
            elif p.get("type") == "function_call_output":
                cid = p.get("call_id") or ""
                if cid:
                    outputs[cid] = redact(str(p.get("output", "")))[:120]
            elif p.get("type") == "message" and p.get("role") == "user":
                if ts:
                    user_ts.append(ts)
                    for text in _payload_texts(p):
                        for item in _question_reply_items(text):
                            cid = _question_item_call_id(item.get("questionItemId"))
                            if cid:
                                reply_ts.setdefault(cid, []).append(ts)
    cards = []
    for cid, card in calls.items():
        card["output"] = outputs.get(cid, "")
        card_ts = card["_ts"]
        strict = [t for t in reply_ts.get(cid, []) if card_ts and t > card_ts]
        if strict:
            first = min(strict)
            card["wait_min"] = round((first - card_ts).total_seconds() / 60.0, 1)
            card["replied"] = True
            card["reply_kind"] = "questionItemId"
            card["reply_ts_kst"] = _kst(first)
        elif card_ts:
            complete = [t for t in task_complete_ts if t > card_ts]
            if complete:
                completed = min(complete)
                next_turn = [t for t in user_ts if t > completed]
                if next_turn:
                    first_turn = min(next_turn)
                    gap = round((first_turn - completed).total_seconds() / 60.0, 1)
                    card["idle_gap_min"] = gap
                    card["task_complete_next_turn_gap_min"] = gap
                    card["task_complete_ts_kst"] = _kst(completed)
                    card["next_turn_ts_kst"] = _kst(first_turn)
        card.pop("_ts", None)
        cards.append(card)
    cards.sort(key=lambda c: c["ts_utc"] or "")
    return cards


# ---------------------------------------------------------------------------
# 자유 문장 질문 스캔 (2026-10-07): request_user_input 카드를 거치지 않은
# 어시스턴트 메시지 속 URL·계정 요구도 분류기에 태운다 — AUTO면
# AVOIDABLE_ASK_FREE_TEXT로 집계한다. 카드 제목과 동일 문장(에코)은 제외.
# ---------------------------------------------------------------------------
ASK_FREE_TEXT_RE = re.compile(
    r"알려\s*주세요|알려주세요|있으면\s*알려|입력해\s*주세요|로그인해\s*주세요|"
    r"공유해\s*주세요|제공해\s*주세요|보내\s*주세요|보내주세요|알려\s*주실|"
    r"알려주실|답변해\s*주세요|선택해\s*주세요|알려\s*주시|주시겠"
    r"|please\s+(?:tell|share|provide|enter|type|let\s+me\s+know)"
    r"|could\s+you\s+(?:tell|share|provide|give)",
    re.IGNORECASE)
FREE_TEXT_MAX = 1200


def _norm(text):
    return re.sub(r"\s+", " ", (text or "").strip()).lower()


def _assistant_texts(payload):
    """response_item payload가 role=assistant 메시지면 본문 텍스트 리스트."""
    if (payload.get("type") != "message"
            or payload.get("role") != "assistant"):
        return []
    return _payload_texts(payload)


def _strip_valid_json_spans(text):
    decoder = json.JSONDecoder()
    out = []
    i = 0
    while i < len(text):
        if text[i] in "[{":
            try:
                _, end = decoder.raw_decode(text, i)
            except Exception:
                pass
            else:
                out.append(" ")
                i = end
                continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _strip_blockquotes(text):
    out = []
    in_quote = False
    for line in (text or "").splitlines():
        if re.match(r"\s*>", line):
            in_quote = True
            continue
        if in_quote and line.strip():
            continue
        in_quote = False
        out.append(line)
    return "\n".join(out)


def _strip_unscannable_text(text):
    body = re.sub(r"```.*?```", " ", text or "", flags=re.DOTALL)
    body = re.sub(r"`[^`]*`", " ", body, flags=re.DOTALL)
    body = _strip_blockquotes(body)
    body = re.sub(
        r"<send_user_message_question_reply>.*?</send_user_message_question_reply>",
        " ", body, flags=re.IGNORECASE | re.DOTALL)
    return _strip_valid_json_spans(body)


def _request_sentences(text):
    """backticks/blockquotes/JSON을 제거한 뒤 ask 표현이 있는 문장만 추출."""
    body = _strip_unscannable_text(text)
    sentences = []
    seen = set()
    for match in ASK_FREE_TEXT_RE.finditer(body):
        starts = [body.rfind(ch, 0, match.start())
                  for ch in ".!?。！？\r\n"]
        start = max(starts) + 1
        ends = [body.find(ch, match.end())
                for ch in ".!?。！？\r\n"]
        ends = [x for x in ends if x >= 0]
        end = min(ends) + 1 if ends else len(body)
        sentence = re.sub(r"\s+", " ", body[start:end]).strip()
        key = _norm(sentence)
        if sentence and key not in seen:
            seen.add(key)
            sentences.append(sentence)
    return sentences


def scan_free_text(path, card_texts=None):
    """rollout jsonl -> 어시스턴트/free-text 질문 dict 리스트.

    일반 assistant 본문은 phase=final_answer만 스캔하고,
    send_message_to_user_async는 사용자 주의를 끄는 async 메시지로 함께
    추적한다. 분류 입력은 보고서 전체가 아니라 매칭된 요청 문장이다.
    """
    card_norm = {_norm(t) for t in (card_texts or [])}
    asks, seen_norm = [], set()
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return []
    with fh:
        for line in fh:
            if ('"assistant"' not in line
                    and "send_message_to_user_async" not in line):
                continue
            try:
                j = json.loads(line)
            except Exception:
                continue
            if j.get("type") != "response_item":
                continue
            p = j.get("payload") or {}
            ts = _parse_ts(j.get("timestamp"))
            events = []
            if p.get("type") == "message" and p.get("role") == "assistant":
                phase = p.get("phase")
                if phase != "final_answer":
                    continue
                events.extend({
                    "text": text,
                    "source": "assistant_final_answer",
                    "phase": phase,
                    "call_id": None,
                } for text in _assistant_texts(p))
            elif (p.get("type") == "function_call"
                    and p.get("name") == "send_message_to_user_async"):
                args = _decode_arguments(p.get("arguments", "{}"))
                message = args.get("message")
                if isinstance(message, str) and message:
                    events.append({
                        "text": message,
                        "source": "send_message_to_user_async",
                        "phase": args.get("phase") or "async",
                        "call_id": p.get("call_id") or p.get("id"),
                    })
            for event in events:
                for sentence in _request_sentences(event["text"]):
                    n = _norm(sentence)
                    if n in card_norm or n in seen_norm:
                        continue
                    seen_norm.add(n)
                    verdict = classify(sentence)
                    lane = verdict.get(
                        "laneAction",
                        LANE_ACTION_BY_VERDICT.get(verdict["verdict"], "HOLD_LANE"))
                    asks.append({
                        "file": os.path.basename(path),
                        "session": _session_id(path),
                        "ts_kst": _kst(ts) if ts else "?",
                        "kind": "FREE_TEXT",
                        "source": event["source"],
                        "phase": event["phase"],
                        "call_id": event["call_id"],
                        "verdict": verdict["verdict"],
                        "rule": verdict["rule"],
                        "laneAction": lane,
                        "avoidable": verdict["verdict"] == "AUTO",
                        "matched_sentence": redact(sentence)[:240],
                        "preview": redact(sentence)[:140],
                    })
    return asks


def scan_async_messages(path):
    """send_message_to_user_async 호출 자체를 읽기 전용으로 집계."""
    out = []
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return []
    with fh:
        for line in fh:
            if "send_message_to_user_async" not in line:
                continue
            try:
                j = json.loads(line)
            except Exception:
                continue
            if j.get("type") != "response_item":
                continue
            p = j.get("payload") or {}
            if (p.get("type") != "function_call"
                    or p.get("name") != "send_message_to_user_async"):
                continue
            args = _decode_arguments(p.get("arguments", "{}"))
            message = str(args.get("message") or "")
            ts = _parse_ts(j.get("timestamp"))
            out.append({
                "file": os.path.basename(path),
                "session": _session_id(path),
                "ts_kst": _kst(ts) if ts else "?",
                "call_id": p.get("call_id") or p.get("id"),
                "phase": args.get("phase") or "async",
                "ask_sentence_count": len(_request_sentences(message)),
                "preview": redact(re.sub(r"\s+", " ", message))[:140],
            })
    return out


def find_rollouts(days, sessions_dir=None):
    root = sessions_dir or os.path.expanduser(r"~\.codex\sessions")
    cut = time.time() - days * 86400
    return sorted(f for f in glob.glob(os.path.join(root, "**", "rollout-*.jsonl"),
                                       recursive=True)
                  if os.path.getmtime(f) >= cut)


def summarize(cards):
    waits = [c["wait_min"] for c in cards if c["wait_min"] is not None]
    idle_gaps = [c["idle_gap_min"] for c in cards
                 if c.get("idle_gap_min") is not None]
    avg_wait = round(sum(waits) / len(waits), 1) if waits else None
    avg_idle = round(sum(idle_gaps) / len(idle_gaps), 1) if idle_gaps else None
    return {
        "cards": len(cards),
        "avoidable": sum(1 for c in cards if c["verdict"] == "AUTO"),
        "ask_once": sum(1 for c in cards if c["verdict"] == "ASK_ONCE"),
        "hold": sum(1 for c in cards if c["verdict"] == "HOLD"),
        "no_reply": sum(1 for c in cards if not c["replied"]),
        "avg_wait_min": avg_wait,
        "replied": len(waits),
        "strict_replies": len(waits),
        "avg_strict_wait_min": avg_wait,
        "idle_gaps": len(idle_gaps),
        "task_complete_next_turn_gaps": len(idle_gaps),
        "avg_idle_gap_min": avg_idle,
        "free_text_asks": 0,
        "avoidable_free_text": 0,
        "async_messages": 0,
        "async_asks": 0,
    }


def _card_rule_ids(card):
    return sorted({q.get("rule") for q in card.get("questions", [])
                   if q.get("rule")})


def _card_ref(card):
    return {
        "session": card.get("session"),
        "call_id": card.get("call_id"),
        "ts_kst": card.get("ts_kst"),
        "verdict": card.get("verdict"),
        "rule_ids": _card_rule_ids(card),
        "laneAction": card.get("laneAction"),
        "wait_min": card.get("wait_min"),
        "replied": card.get("replied"),
        "idle_gap_min": card.get("idle_gap_min"),
        "title": _title_of(card)[:200],
    }


def _lane_breakdown(counter):
    lanes = ("CONTINUE_LANE", "DEFER_ASK_ONCE", "HOLD_LANE")
    out = {lane: counter.get(lane, 0) for lane in lanes}
    if counter.get("UNKNOWN"):
        out["UNKNOWN"] = counter["UNKNOWN"]
    return out


def build_structured_metrics(cards, free_asks):
    avoidable_cards = [_card_ref(c) for c in cards if c.get("verdict") == "AUTO"]
    mandatory_cards = [_card_ref(c) for c in cards if c.get("verdict") != "AUTO"]
    rule_ids = sorted(
        {rule for c in cards for rule in _card_rule_ids(c)}
        | {a.get("rule") for a in free_asks if a.get("rule")})
    card_lanes = Counter(c.get("laneAction") or "UNKNOWN" for c in cards)
    free_lanes = Counter(a.get("laneAction") or "UNKNOWN" for a in free_asks)
    total_lanes = card_lanes + free_lanes
    card_lane_out = _lane_breakdown(card_lanes)
    free_lane_out = _lane_breakdown(free_lanes)
    total_lane_out = _lane_breakdown(total_lanes)
    return {
        "avoidable_cards": avoidable_cards,
        "mandatory_cards": mandatory_cards,
        "rule_ids": rule_ids,
        "laneActionBreakdown": total_lane_out,
        "lane_action_breakdown": {
            "cards": card_lane_out,
            "free_text": free_lane_out,
            "total": total_lane_out,
        },
        "metrics": {
            "cards": {
                "total": len(cards),
                "avoidable": len(avoidable_cards),
                "mandatory": len(mandatory_cards),
            },
            "free_text": {
                "total": len(free_asks),
                "avoidable": sum(1 for a in free_asks if a.get("avoidable")),
                "mandatory": sum(1 for a in free_asks if not a.get("avoidable")),
            },
            "rule_ids": rule_ids,
            "laneActionBreakdown": total_lane_out,
        },
    }


def _title_of(card):
    if not card["questions"]:
        return ""
    return re.sub(r"\s+", " ", card["questions"][0]["title"])


def render_table(cards, summary, window_desc, free_asks=None):
    lines = ["# codex ask audit — %s" % window_desc,
             "KST                  session  verdict   rule        wait_min  title"]
    for c in cards:
        rule = ",".join(sorted({q["rule"] for q in c["questions"]})) or "-"
        wait = ("%.1f" % c["wait_min"]) if c["wait_min"] is not None else "NO_REPLY"
        title = _title_of(c)
        lines.append("%-20s %-8s %-9s %-11s %-9s %s" % (
            c["ts_kst"], c["session"], c["verdict"], rule[:11], wait,
            title[:70]))
    for a in free_asks or []:
        mark = "AVOIDABLE_ASK_FREE_TEXT" if a["avoidable"] else "free-text"
        lines.append("%-20s %-8s %-9s %-11s %-9s %s" % (
            a["ts_kst"], a["session"], mark, a["rule"][:11], "-",
            a["preview"][:70]))
    lines.append(
        "SUMMARY cards={cards} AVOIDABLE={avoidable} ASK_ONCE={ask_once} "
        "HOLD={hold} NO_REPLY={no_reply} avg_wait={avg}m replies={replied} "
        "FREE_TEXT={free_text_asks} "
        "AVOIDABLE_FREE_TEXT={avoidable_free_text} "
        "ASYNC_MSG={async_messages} IDLE_GAPS={idle_gaps}".format(
            avg=summary["avg_wait_min"], **summary))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Codex request_user_input card audit")
    ap.add_argument("--days", type=float, default=3,
                    help="rollout mtime window in days (default 3)")
    ap.add_argument("--rollout", help="scan a single rollout jsonl")
    ap.add_argument("--sessions-dir", help="override ~/.codex/sessions")
    ap.add_argument("--json", action="store_true", help="emit JSON")
    args = ap.parse_args(argv)
    _utf8_stdio()

    if args.rollout:
        files = [args.rollout]
        window = "rollout=%s" % args.rollout
    else:
        files = find_rollouts(args.days, args.sessions_dir)
        window = "days=%s files=%d" % (args.days, len(files))

    notice = None
    if args.rollout and not os.path.isfile(args.rollout):
        notice = "rollout file not found: %s" % args.rollout
    elif not files:
        notice = "no rollout files matched (%s)" % window

    cards = []
    for f in files:
        cards.extend(scan_rollout(f))
    cards.sort(key=lambda c: c["ts_utc"] or "")
    # 카드 질문과 같은 문장은 에코 — 자유 문장 집계에서 제외한다.
    card_texts = [q["title"] for c in cards for q in c["questions"]]
    free_asks = []
    async_messages = []
    for f in files:
        free_asks.extend(scan_free_text(f, card_texts))
        async_messages.extend(scan_async_messages(f))
    free_asks.sort(key=lambda a: a["ts_kst"])
    summary = summarize(cards)
    summary["free_text_asks"] = len(free_asks)
    summary["avoidable_free_text"] = sum(
        1 for a in free_asks if a["avoidable"])
    summary["async_messages"] = len(async_messages)
    summary["async_asks"] = sum(
        1 for a in free_asks if a.get("source") == "send_message_to_user_async")
    structured = build_structured_metrics(cards, free_asks)

    if args.json:
        payload = {"window": window, "notice": notice, "cards": cards,
                   "free_text_asks": free_asks,
                   "async_messages": async_messages,
                   "summary": summary}
        payload.update(structured)
        print(json.dumps(payload, ensure_ascii=False, indent=1))
    else:
        if notice:
            print("NOTICE: %s" % notice)
        print(render_table(cards, summary, window, free_asks))
    return 0


if __name__ == "__main__":
    sys.exit(main())
