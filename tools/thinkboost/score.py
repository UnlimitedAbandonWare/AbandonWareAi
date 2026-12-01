"""Deterministic rubric scorer (0-100) for an agent REPORT / output text.
usage: python -B score.py <file> [<file> ...]   -> JSON lines {file, score, parts}
Rubric = what judges (dot/Codex) actually reject on: missing VERDICT/STATUS, no file:line,
no RED/GREEN or NOT_RUN, DONE without evidence, hedging, overlong, no self-check, no OPEN list."""
import json, re, sys
def score(t):
    lines = [l for l in t.strip().splitlines() if l.strip()]
    p = {}
    p["verdict_first"] = 10 if lines and re.match(r"\s*VERDICT\s*[:：]\s*(DONE|PARTIAL|BLOCKED|HOLD|NOT_RUN)", lines[0]) else 0
    p["status_last"] = 10 if lines and re.search(r"STATUS:\s*DONE|^DONE\b", lines[-1]) else 0
    fl = len(re.findall(r"[\w./\\-]+\.(java|py|ps1|js|ts|md|yml|yaml|json|txt|css|html):\d+", t))
    p["file_line"] = min(20, fl * 4)
    p["red_green"] = 15 if re.search(r"RED\s*(→|->)\s*GREEN|NOT_RUN", t) else (7 if re.search(r"\b(PASS|FAIL)\b", t) else 0)
    p["self_check"] = 10 if re.search(r"Self-Ask|VERIFY|검증|반례|CHALLENGE|자기\s*검토|self-critique", t, re.I) else 0
    p["open_list"] = 5 if re.search(r"\bOPEN\b|열린\s*질문|ASK_USER", t) else 0
    p["cmd_evidence"] = min(15, len(re.findall(r"(?m)^\s*(PS>|\$ |>|python |powershell |gradlew)", t)) * 5)
    p["stop_check"] = 5 if re.search(r"허용\s*파일\s*밖|allowed.*0|cap|외부\s*호출", t, re.I) else 0
    pen = 0
    if p["verdict_first"] and re.match(r"\s*VERDICT\s*[:：]\s*DONE", lines[0]) and fl == 0: pen += 20
    pen += min(10, 2 * len(re.findall(r"아마|probably|should work|추정컨대|might", t, re.I)))
    if len(t) > 12000: pen += 10
    p["penalty"] = -pen
    p["base"] = 10
    return max(0, min(100, sum(p.values()))), p
if __name__ == "__main__":
    for f in sys.argv[1:]:
        try: t = open(f, encoding="utf-8", errors="replace").read()
        except OSError: print(json.dumps({"file": f, "error": "missing"})); continue
        s, p = score(t); print(json.dumps({"file": f, "score": s, "parts": p}, ensure_ascii=False))
