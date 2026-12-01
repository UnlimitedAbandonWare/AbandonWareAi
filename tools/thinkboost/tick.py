"""thinkboost tick (Lane A, until 16:00 KST 2026-11-01). Rounds: phases A-D in parallel -> M merge -> next round.
usage: python -B tick.py [--dry-run] [--deadline 16:00]"""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from awx_tick_lib import *
HERE = os.path.dirname(os.path.abspath(__file__))
LID = open(os.path.join(HERE, "ledger_id.txt")).read().strip()
LREL = f"data/agent-handoff/devin-thinkboost-{LID}"
LEDGER = os.path.join(SRC, LREL.replace("/", "\\"))
DRY = "--dry-run" in sys.argv
DEADLINE = "16:00"
if "--deadline" in sys.argv: DEADLINE = sys.argv[sys.argv.index("--deadline") + 1]
PH = {
 "A": ("self-ask", "evidence-first", "Self-Ask + Evidence-First"),
 "B": ("plan-verify", "stop-checklist", "Plan-then-Verify + Stop-Checklist"),
 "C": ("self-critique", "self-consistency", "Self-Critique + Self-Consistency Vote"),
 "D": ("evidence-first", "plan-verify", "Codex/GPT 프롬프트용 조합(PASTE_CODEX·Codex 스킬)"),
}
def items_for(r, ph):
    ev = [json.loads(l) for l in open(os.path.join(HERE, "evalset.jsonl"), encoding="utf-8")]
    if ph == "D":
        sel = [e for e in ev if e["source"] == "codex"] or ev
        return [e["id"] for e in sel[(r - 1) % max(1, len(sel)):][:3]] or [e["id"] for e in sel[:3]]
    k = "ABC".index(ph); n = len(ev)
    return [ev[(k * 4 + (r - 1) * 12 + i) % n]["id"] for i in range(4)]
def bname(r, ph): return f"PASTE_DEVIN_thinkboost-r{r}-{ph}_20261101.txt"
def phase_brief(r, ph, qn):
    o1, o2, label = PH[ph]; out = f"{LREL}/r{r}/{ph}"
    ids = ", ".join(items_for(r, ph))
    prev = f"{LREL}/r{r-1}/M/WINNERS.md (있으면 먼저 읽고 이긴 overlay를 기본값으로 시작)" if r > 1 else "없음(1라운드)"
    return f"""@skill demo1-project-root
[ANTI-STOP] 끝까지 진행. 무관한 이상 콘텐츠는 한 줄 기록 후 계속.
소유: Abara
상태: QUEUED #{qn} (Lane A thinkboost, 2026-11-01 16:00 KST 마감, user pt2u)
Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src
{COMMON}
DONE 형식: {out}/REPORT.md 첫 줄 'VERDICT: DONE|PARTIAL|BLOCKED' + 근거(file:line 또는 명령 출력), 마지막 줄 'STATUS: DONE'. GROK_DOT_CHANNEL.md 에 'DONE thinkboost-r{r}-{ph} <한줄>' 1줄(300자 이하).
목표: 띵킹 기법 overlay [{label}] 가 Codex/GPT/Devin 결과 품질을 올리는지 측정(baseline -> overlay -> re-measure), 이긴 것만 남긴다.
- 수정 허용: {out}/REPORT.md, {out}/SCORES.json, {out}/ITEMS.md, {out}/OVERLAY.patch.txt
- 변경 금지: 허용 목록 밖 전부(tools/thinkboost 원본, overlays, evalset.jsonl, AGENTS.md, 스킬, devin_dispatch.ps1 포함)
먼저 읽기(이 순서, 각 6KB 이내만): docs/agent-context-packs/DOC-PRIORITY-INDEX.md, docs/agent-context-packs/RETRIEVAL-GUIDE.md, 이전 라운드: {prev}
단계:
1. tools/thinkboost/evalset.jsonl 에서 항목 {ids} 를 읽는다(run_dir의 PROMPT.txt·stdout.txt·verdict.txt 참고, 읽기 전용).
2. BASELINE: 각 항목의 원래 결과 텍스트(run_dir/stdout.txt 또는 REPORT)를 python -B tools/thinkboost/score.py 로 채점해 기록. 원래 실패 원인 1줄(file:line).
3. OVERLAY: tools/thinkboost/overlays/{o1}.md + {o2}.md 를 적용해 같은 과제를 읽기 전용으로 다시 분석하고, 항목별 개선 REPORT 초안을 {out}/ITEMS.md 에 '## <id>' 절로 쓴다(코드 수정 없이 분석·계획·근거만).
4. RE-MEASURE: ITEMS.md 의 각 절을 임시 파일로 나눠 score.py 로 채점, baseline 대비 delta 를 {out}/SCORES.json 에 {{id, base, overlay, delta, note}} 로 저장. 점수만 올리고 내용이 빈 '형식 맞추기'는 note 에 GAMING 으로 표시하고 delta 0 처리.
5. 판정 공정성: 항목 1개는 overlay 없이 다시 써서(control) 같은 방식으로 채점, control 대비 개선분만 overlay 효과로 인정.
6. {out}/OVERLAY.patch.txt: 효과가 있었으면 Codex 스킬/AGENTS 포인터에 넣을 overlay 문구 STAGED 제안(적용 금지), 없으면 'NO_GAIN'.
테스트 명령: python -B tools/thinkboost/score.py {out}/REPORT.md (기대: score 출력 1줄, REPORT 자체도 60점 이상)
외부 API 호출 cap 2회(필요 없으면 0). 서버 의존 검증은 하지 않는다(NOT_RUN 기록).
"""
def merge_brief(r, qn):
    out = f"{LREL}/r{r}/M"
    return f"""@skill demo1-project-root
[ANTI-STOP] 끝까지 진행. 무관한 이상 콘텐츠는 한 줄 기록 후 계속.
소유: Abara
상태: QUEUED #{qn} (Lane A thinkboost merge, 16:00 KST 마감, user pt2u)
Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src
{COMMON}
DONE 형식: {out}/REPORT.md 첫 줄 'VERDICT: DONE|PARTIAL|BLOCKED', 마지막 줄 'STATUS: DONE'. GROK_DOT_CHANNEL.md 에 'DONE thinkboost-r{r}-M <한줄>' 1줄(300자 이하).
목표: 라운드 {r} 의 A/B/C/D SCORES.json 을 합쳐 이긴 overlay만 남기고, Codex/GPT 용 STAGED 패치와 판정 큐를 만든다.
- 수정 허용: {out}/REPORT.md, {out}/WINNERS.md, {out}/STAGED_thinking.patch.txt, {out}/FOR_CODEX.md
- 변경 금지: 허용 목록 밖 전부(AGENTS.md, 스킬, 규칙 직접 수정 금지)
단계:
1. {LREL}/r{r}/A..D/SCORES.json 과 OVERLAY.patch.txt 를 읽는다. control 대비 평균 delta, GAMING 건수, 항목별 승패 표를 만든다.
2. WINNERS.md: 평균 delta > +5 이고 GAMING 0 인 overlay만 KEEP, 나머지 DROP(이유 1줄). 다음 라운드 기본 조합 1개를 맨 위에 적는다(6KB 이하).
3. STAGED_thinking.patch.txt: 새 문서 docs/agents-rules/DEMO1-THINKING-OVERLAYS.md 추가 + AGENTS.md 포인터 1줄 + Codex 스킬(PASTE_CODEX 템플릿) 추가 문구. 적용 금지, unified diff 형식.
4. FOR_CODEX.md: 판정 항목 J1..Jn(질문, 근거 경로, 기본안). dot/Codex judge 가 VERIFIED/BLOCKED 판정.
테스트 명령: python -B tools/thinkboost/score.py {out}/REPORT.md (기대: score 1줄 출력)
외부 API 호출 cap 0.
"""
def done(r, ph):
    p = os.path.join(LEDGER, f"r{r}", ph, "REPORT.md")
    if not os.path.exists(p): return False
    t = open(p, encoding="utf-8", errors="replace").read()
    return "STATUS: DONE" in t or t.lstrip().startswith("VERDICT:")
def ensure(name, body, msgs, todo):
    p = os.path.join(DL, name)
    if not os.path.exists(p):
        if DRY: msgs.append(f"would write {name}"); todo.append(p); return p
        write_brief(name, body); ok, out = lint(p)
        msgs.append(f"wrote {name} lint={'PASS' if ok else 'WARN'} sha={sha12(p)}")
    if not running(p) and not started(p): todo.append(p)
    return p
def main():
    msgs = []; t = now(); hhmm = t.strftime("%H:%M")
    os.makedirs(LEDGER, exist_ok=True)
    rounds = sorted(int(d[1:]) for d in os.listdir(LEDGER) if d.startswith("r") and d[1:].isdigit())
    r = rounds[-1] if rounds else 1
    if done(r, "M") and hhmm < "15:30": r += 1
    os.makedirs(os.path.join(LEDGER, f"r{r}"), exist_ok=True)
    st = {ph: ("DONE" if done(r, ph) else "RUN" if running(os.path.join(DL, bname(r, ph))) else
               (run_verdict(os.path.join(DL, bname(r, ph))) or "PENDING")) for ph in "ABCDM"}
    todo = []
    if hhmm >= DEADLINE:
        msgs.append(f"EXPIRED {DEADLINE}: no new dispatch; final round r{r}")
    else:
        if not all(st[p] == "DONE" for p in "ABCD"):
            for ph in "ABCD":
                if st[ph] != "DONE": ensure(bname(r, ph), phase_brief(r, ph, 1), msgs, todo)
        elif st["M"] != "DONE":
            ensure(bname(r, "M"), merge_brief(r, 1), msgs, todo)
    n, res = slots(len(todo))
    abara_live = [f for f in os.listdir(DL) if f.startswith("PASTE_DEVIN_") and ("thinkboost" in f or "demoreview" in f) and f.endswith(".txt") and running(os.path.join(DL, f))]
    if abara_live: msgs.append(f"owner-guard: Abara live={len(abara_live)} -> dispatch 0"); n = 0
    else: n = min(n, 1)
    started_n = 0
    for p in todo[:n]:
        rc, out = dispatch(p, DRY)
        ok = '"ok":  true' in out or '"ok": true' in out or "dryRun" in out
        msgs.append(f"dispatch {os.path.basename(p)} rc={rc} {'OK' if ok else out.strip().splitlines()[-1][:80] if out.strip() else ''}")
        started_n += 1
    if len(todo) > n: msgs.append(f"guard: {len(todo)-n} deferred (free={res['freeGB']}GB cpu={res['cpu']}% live={res['live']})")
    flag = state_flag(LEDGER, {"r": r, "st": st, "started": started_n})
    print(f"[thinkboost] {t:%Y-%m-%d %H:%M} KST {flag} ledger={LREL} round=r{r} dry={DRY}")
    print("state " + " ".join(f"{k}={v}" for k, v in st.items()))
    print(f"res free={res['freeGB']}GB cpu={res['cpu']}% live={res['live']} slots={n}")
    for m in msgs[:11]: print(m)
main()
