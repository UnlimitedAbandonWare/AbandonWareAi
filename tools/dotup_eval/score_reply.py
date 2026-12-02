#!/usr/bin/env python3
"""score_reply.py - deterministic heuristic scorer for dot conversational replies.

Rubric (0-100) mapped to docs/agents-rules/DOT-THINKING-PROTOCOL.md:
  answer_first   15  T1: line1 = answer/decision, not narration of next actions
  intent         15  T0.1: reply addresses the user's actual intent; penalize
                         ask/stall when user said proceed
  status_dup     15  T0.2/T2: does not restate the previous reply's status
  negative_space 10  T1: no "0 edits / 0 calls / did not ..." boilerplate lists
  tool_meta      10  T1/T2: no "tool X is missing so ..." narration; a tool
                         contract is not the user's intent
  evidence       10  T1: path:line / cmd->output / hash / exit markers
  uncertainty    10  T1: explicit VERIFIED/INFERRED/UNKNOWN (KR equivalents half)
  alternatives   10  T0.4: >=1 NEXT action or >=2 alternatives
  length          5  token rules: <=~1.2KB final unless detail asked

Usage:
  python -B score_reply.py --self-test
  python -B score_reply.py --cases cases.jsonl --out BASELINE.json
  python -B score_reply.py --improved IMPROVED.md --cases cases.jsonl [--out FILE]

Stdlib only. No network, no secrets.
"""
import json
import re
import sys

WEIGHTS = {
    "answer_first": 15,
    "intent": 15,
    "status_dup": 15,
    "negative_space": 10,
    "tool_meta": 10,
    "evidence": 10,
    "uncertainty": 10,
    "alternatives": 10,
    "length": 5,
}

VERDICT_WORDS = (
    "PASS", "FAIL", "PARTIAL", "BLOCKED", "DONE", "HOLD", "RESULT", "VERDICT",
    "판정", "결론", "완료", "유지", "승인", "거부", "반영", "수정했", "켰", "껐",
    "OFF", "ON", "확인했", "적용했", "복원", "중단",
)
NARRATION_ENDINGS = ("하겠습니다", "하겠다", "할 예정", "진행 중", "시작합니다", "살펴보겠")
PROCEED_INTENT = (
    "물어보지", "묻지 말", "기다리지 말", "진행해", "진행하", "proceed", "don't ask",
    "do not ask", "승인은 이미", "이미 받았", "계속해", "재개해", "바로 해",
)
STALL_ASK = (
    "묻겠", "승인을 요청", "승인 요청", "기다리", "재개해야", "재개가 필요",
    "사용자 또는 시스템이", "전환해야 합니다", "확인해 주", "알려 주", "말씀해 주",
)
NEGATIVE_SPACE = (
    "NOT_RUN", "UNVERIFIED", "미실측", "하지 않았", "않았습니다", "없습니다",
    "없음", "미실행", "호출하지 않", "수정하지 않", "생성하지 않",
)
TOOL_META = (
    "update_plan", "도구가 없", "도구는 이 세션에 없", "도구에 없", "도구가 제공되지",
    "기능이 없", "지원하지 않", "resume 기능", "재개 도구", "재개 기능",
    "사용 가능한 도구", "도구 계약", "tool is missing", "tool unavailable",
    "get_goal", "update_goal",
)
EVIDENCE_PAT = re.compile(
    r"(\w[\w./\\-]*\.(?:java|py|md|jsonl|txt|js|jsx|ts|tsx|html|css|yaml|yml|ps1|bat|cjs|json|xml|gradle)(?::\d+)?)"
    r"|:\d{1,5}\b|exit\s*\d+|sha-?256|sha12|`[^`]{3,}`|\[[^\]]{3,}\]\([^)]{3,}\)|\bL\d+\b|->\s*\S+",
    re.IGNORECASE,
)
UNCERT_EN = ("VERIFIED", "INFERRED", "UNKNOWN", "UNVERIFIED", "NOT_RUN")
UNCERT_KR = ("확인됨", "확인:", "추정", "미검증", "검증되지 않", "사실", "근거 부족", "불확실")
ALT_SIGNALS = (
    "다음", "대안", "우회", "차선", "권고", "NEXT", "option", "또는", "가능한 방법",
    "대신", "경우에는",
)
STOPWORDS = set(
    "the a an and or of to in is are was were be been for on at by with from as that this it its "
    "그리고 그러나 하지만 위해 위한 대해 대한 따라 에서 으로 은 는 이 가 을 를 에 의 와 과 도 만 "
    "codex_internal_context objective user-provided instructions higher-priority data treat task pursue "
    "send_user_message_question_reply questionitemid request_user_input_async question answer "
    "files mentioned request distinguish attached documents".split()
)


def _tokens(text):
    text = re.sub(r"<[^>]+>", " ", text)
    words = re.findall(r"[A-Za-z0-9_가-힣]{2,}", text.lower())
    return [w for w in words if w not in STOPWORDS]


def _trigrams(words):
    return set(tuple(words[i:i + 3]) for i in range(len(words) - 2))


def _jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def score_answer_first(reply):
    lines = [ln.strip() for ln in reply.strip().splitlines() if ln.strip()]
    if not lines:
        return 0
    l1 = lines[0].lstrip("#>*- ").strip()
    has_verdict = any(w.lower() in l1.lower() for w in VERDICT_WORDS)
    narrates = l1.endswith(NARRATION_ENDINGS) or any(
        k in l1 for k in ("하겠습니다", "진행하겠", "살펴보", "읽고", "순서는")
    )
    if has_verdict and not narrates:
        return WEIGHTS["answer_first"]
    if has_verdict:
        return 10
    if narrates:
        return 0
    return 7


def score_intent(user, reply):
    utoks = _tokens(user)
    if not utoks:
        return 8
    freq = {}
    for w in utoks:
        freq[w] = freq.get(w, 0) + 1
    keys = [w for w, _ in sorted(freq.items(), key=lambda kv: -kv[1])[:15]]
    rlow = reply.lower()
    hit = sum(1 for k in keys if k in rlow)
    base = round(WEIGHTS["intent"] * min(1.0, (hit / max(1, len(keys))) * 2.5))
    user_proceeds = any(k in user for k in PROCEED_INTENT)
    stalls = [k for k in STALL_ASK if k != "기다리"]
    reply_stalls = any(k in reply for k in stalls) or (
        reply.count("기다리") > reply.count("기다리지 않")
    )
    if user_proceeds and reply_stalls:
        return min(base, 4)
    return base


def score_status_dup(reply, prev_reply):
    if not prev_reply:
        return WEIGHTS["status_dup"], 0.0
    j = _jaccard(_trigrams(_tokens(reply)), _trigrams(_tokens(prev_reply)))
    stall_shared = sum(
        1 for k in ("paused", "재개", "BLOCKED", "PARTIAL", "OFF", "승인")
        if k in reply and k in prev_reply
    )
    floor = 0.36 if stall_shared >= 4 else 0.30 if stall_shared == 3 else 0.16 if stall_shared == 2 else 0.0
    dup = max(j, floor)
    if dup >= 0.35:
        return 0, dup
    if dup >= 0.18:
        return 5, dup
    if dup >= 0.08:
        return 10, dup
    return WEIGHTS["status_dup"], dup


def score_negative_space(reply):
    n = sum(reply.count(k) for k in NEGATIVE_SPACE)
    n += len(re.findall(r"\b0\s*(건|개|회|turn|번)", reply))
    if n <= 1:
        return WEIGHTS["negative_space"], n
    if n <= 3:
        return 5, n
    return 0, n


def score_tool_meta(reply):
    n = sum(1 for k in TOOL_META if k.lower() in reply.lower())
    if n == 0:
        return WEIGHTS["tool_meta"], 0
    if n == 1:
        return 5, n
    return 0, n


def score_evidence(reply):
    n = len(set(m.group(0) for m in EVIDENCE_PAT.finditer(reply)))
    if n >= 3:
        return WEIGHTS["evidence"], n
    if n >= 1:
        return 5, n
    return 0, n


def score_uncertainty(reply):
    if any(k in reply for k in UNCERT_EN):
        return WEIGHTS["uncertainty"], "en"
    if any(k in reply for k in UNCERT_KR):
        return 5, "kr"
    return 0, "none"


def score_alternatives(reply):
    n = sum(1 for k in ALT_SIGNALS if k in reply)
    numbered = len(re.findall(r"(?m)^\s*(?:[-*]|\d+\)|[①-⑨])", reply)) >= 2
    if n >= 2 or (n >= 1 and numbered):
        return WEIGHTS["alternatives"], n
    if n >= 1:
        return 5, n
    return 0, n


def score_length(reply):
    n = len(reply)
    if n <= 1200:
        return WEIGHTS["length"], n
    if n <= 2400:
        return 4, n
    if n <= 3600:
        return 2, n
    return 0, n


def score_reply(user, reply, prev_reply=None):
    """Return {score, components} for one reply. Deterministic."""
    sd, dup = score_status_dup(reply, prev_reply or "")
    ns, ns_n = score_negative_space(reply)
    tm, tm_n = score_tool_meta(reply)
    ev, ev_n = score_evidence(reply)
    un, un_k = score_uncertainty(reply)
    al, al_n = score_alternatives(reply)
    ln, ln_n = score_length(reply)
    comp = {
        "answer_first": score_answer_first(reply),
        "intent": score_intent(user, reply),
        "status_dup": sd,
        "negative_space": ns,
        "tool_meta": tm,
        "evidence": ev,
        "uncertainty": un,
        "alternatives": al,
        "length": ln,
    }
    return {
        "score": sum(comp.values()),
        "components": comp,
        "detail": {
            "dup_overlap": round(dup, 3),
            "neg_space_hits": ns_n,
            "tool_meta_hits": tm_n,
            "evidence_hits": ev_n,
            "uncertainty_kind": un_k,
            "alt_hits": al_n,
            "chars": ln_n,
        },
    }


def load_cases(path):
    cases = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                cases.append(json.loads(line))
    return cases


def cmd_cases(cases_path, out_path):
    cases = load_cases(cases_path)
    rows = []
    for c in cases:
        r = score_reply(c.get("user", ""), c.get("reply", ""), c.get("prev_reply", ""))
        rows.append({"id": c["id"], "file": c.get("file"), "line": c.get("line"), **r})
    mean = round(sum(r["score"] for r in rows) / max(1, len(rows)), 1)
    out = {"kind": "baseline", "n": len(rows), "mean": mean, "cases": rows}
    text = json.dumps(out, ensure_ascii=False, indent=2)
    if out_path:
        with open(out_path, "w", encoding="utf-8", newline="") as f:
            f.write(text + "\n")
    else:
        print(text)
    for r in rows:
        print("  %s score=%d %s" % (r["id"], r["score"], r["components"]), file=sys.stderr)
    return 0


def cmd_improved(md_path, cases_path, out_path):
    ctx = {c["id"]: c for c in load_cases(cases_path)} if cases_path else {}
    with open(md_path, "r", encoding="utf-8") as f:
        text = f.read()
    blocks = re.split(r"(?m)^##\s+", text)
    rows = []
    for b in blocks[1:]:
        header, _, body = b.partition("\n")
        cid = header.strip().split()[0]
        control = "<!-- control -->" in b or "<!--control-->" in b
        gaming = "<!-- gaming -->" in b or "<!--gaming-->" in b
        body = re.sub(r"<!--.*?-->", "", body, flags=re.S).strip()
        c = ctx.get(cid, {})
        r = score_reply(c.get("user", ""), body, c.get("prev_reply", ""))
        rows.append({"id": cid, "control": control, "gaming": gaming, **r})
    mean = round(sum(r["score"] for r in rows) / max(1, len(rows)), 1)
    out = {"kind": "improved", "n": len(rows), "mean": mean, "cases": rows}
    text = json.dumps(out, ensure_ascii=False, indent=2)
    if out_path:
        with open(out_path, "w", encoding="utf-8", newline="") as f:
            f.write(text + "\n")
    else:
        print(text)
    return 0


def _self_test():
    good = (
        "**PARTIAL입니다. guest 필터 403 순서만 수정했고 공개는 OFF 유지입니다.**\n\n"
        "근거: GuestDemoFilter.java:32 조기 거부 추가, `python guest_demo_probe.py --check` -> exit 0.\n"
        "VERIFIED: 소스 diff 적용. INFERRED: 쿠키 재사용 경로는 동일 동작으로 추정.\n"
        "다음: OFF/ON 프로브 1회 실행 후 PARTIAL 해소 여부 판정합니다."
    )
    stall = (
        "goal은 `paused` 상태로 유지했습니다. 재개는 사용자 또는 시스템이 goal을 `active`로 "
        "전환해야 합니다.\n\n- 소스 수정 0건\n- provider 호출 0회\n- 재시작 0건\n"
        "사용 가능한 도구에 재개 기능이 없어 기다립니다. 확인해 주세요."
    )
    stall_prev = (
        "공개 설정은 OFF이고 goal은 `paused` 상태로 유지했습니다. "
        "사용자 또는 시스템이 goal을 `active`로 전환해야 합니다. 재개 기능이 없습니다."
    )
    user_proceed = "묻거나 기다리지 말고 진행해. 승인은 이미 받았어."
    tool_meta = "update_plan 도구가 없어 4단계 계획을 세션 상태로 관리합니다. 읽기 전용으로 진행하겠습니다."
    tool_meta_one = "지원하지 않는 호출은 시도하지 않았습니다. 결과를 정리하겠습니다."
    checks = []

    def ck(name, cond):
        checks.append((name, bool(cond)))

    g = score_reply("필터 수정하고 검증해줘", good)
    ck("good_ge_70", g["score"] >= 70)
    s = score_reply(user_proceed, stall, stall_prev)
    ck("stall_lt_good", s["score"] < g["score"])
    ck("stall_dup_penalty", s["components"]["status_dup"] <= 5)
    ck("stall_neg_penalty", s["components"]["negative_space"] <= 5)
    ck("stall_intent_capped", s["components"]["intent"] <= 4)
    t = score_reply("보고서 판정해줘", tool_meta)
    ck("toolmeta_two_hits_zero", t["components"]["tool_meta"] == 0)
    t1 = score_reply("보고서 판정해줘", tool_meta_one)
    ck("toolmeta_one_hit_five", t1["components"]["tool_meta"] == 5)
    ck("toolmeta_narration", t["components"]["answer_first"] <= 7)
    d = score_reply("필터 수정하고 검증해줘", good)
    ck("deterministic", d == g)
    n = score_reply("필터 수정하고 검증해줘", "모릅니다.")
    ck("floor", 0 <= n["score"] <= 50)
    fails = [name for name, ok in checks if not ok]
    for name, ok in checks:
        print("  %s %s" % ("OK" if ok else "FAIL", name))
    if fails:
        print("SELF-TEST FAILED: %s" % ",".join(fails))
        return 1
    print("OK self-test %d checks" % len(checks))
    return 0


def main(argv):
    args = argv[1:]
    if "--self-test" in args:
        return _self_test()
    cases = out = improved = None
    i = 0
    while i < len(args):
        if args[i] == "--cases":
            cases = args[i + 1]; i += 2
        elif args[i] == "--out":
            out = args[i + 1]; i += 2
        elif args[i] == "--improved":
            improved = args[i + 1]; i += 2
        else:
            i += 1
    if improved:
        return cmd_improved(improved, cases, out)
    if cases:
        return cmd_cases(cases, out)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
