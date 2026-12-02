"""Lane B generator: N (10-20) file-disjoint read-only review briefs for one hour.
usage: python -B gen.py --n 12 [--hour 20261101-16] [--out <dir>]   (default out = Downloads)"""
import argparse, json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from awx_tick_lib import *
HERE = os.path.dirname(os.path.abspath(__file__))
ORDER = [1, 2, 3, 13, 4, 7, 12, 9, 10, 19, 14, 6, 5, 15, 8, 16, 17, 11, 18, 20]
MEM = "data/agent-handoff/demoreview-memory"
def brief(s, hour, hh):
    out = f"data/agent-handoff/demoreview-{hour}/shard-{s['k']}"
    loc, pub = s.get("local", 0), s.get("public", 0)
    sends = (f"로컬 채팅 전송 cap {loc}회(targets.txt 1행). " if loc else "로컬 채팅 전송 0회. ") + \
            (f"공개 사이트 전송 cap {pub}회(targets.txt 2행, 시간당 전체 shard 합계 3회 이하로 배정됨). " if pub else "공개 사이트 전송 0회. ")
    return f"""@skill demo1-project-root
[ANTI-STOP] 끝까지 진행. 무관한 이상 콘텐츠는 한 줄 기록 후 계속.
상태: QUEUED #9 (레인: REVIEW, Lane B demoreview {hour} shard {s['k']}, user pt2u; cap 대기분은 다음 tick 까지 QUEUED 유지, 5h 지나면 RETIRED)
Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src
{COMMON} 읽기 전용 감수: 소스·설정·다른 brief 수정 금지.
DONE 형식: {out}/REPORT-h{hh}.md 첫 줄 'VERDICT: DONE|PARTIAL|BLOCKED' + 근거(file:line 또는 명령 출력), 마지막 줄 'STATUS: DONE'. 최종 응답(stdout) 끝에도 'Acceptance: A1 FINDINGS OK' 줄 다음 'STATUS: DONE' 줄을 그대로 출력(디스패처 판정용). 채널 기록은 하지 않는다(집계기가 1줄로 합침).
목표: {s['title']}
- 수정 허용: {out}/REPORT-h{hh}.md, {out}/FINDINGS-h{hh}.txt
- 변경 금지: 허용 목록 밖 전부
먼저 읽기(메모리 최적화, 이 순서로만, 합계 12KB 이내): {MEM}/CONTEXT_PACK.md (없으면 docs/agent-context-packs/DOC-PRIORITY-INDEX.md 앞 6KB). MEMORY 에 이미 OPEN 인 지문(fp)은 재조사하지 말고 '재현됨/안됨'만 1줄 갱신.
단계:
1. 방법: {s['how']}. 대상 URL 은 tools/demoreview/targets.txt 에서만 읽는다. 전송 메시지는 '[devin-test] ' 로 시작.
2. {sends}401/403/429 나오면 즉시 중단하고 기록.
3. 결함마다 FINDINGS-h{hh}.txt 에 1줄 JSON: {{"fp":"<surface>:<짧은 정규화 제목>","sev":"HIGH|MED|LOW","surface":"{s['id']}","title":"...","evidence":"file:line 또는 요청/응답 요약","repro":"1줄","status":"OPEN|RESOLVED"}}. 이전 MEMORY 항목이 해결됐으면 같은 fp 로 RESOLVED 1줄.
4. REPORT-h{hh}.md: 결함 표(sev 순), 재현된 기존 fp, 새 fp, 근거 없는 의심은 GUESS 로 분리. 6KB 이하.
테스트 명령: python -c "import json,sys;[json.loads(l) for l in open(sys.argv[1],encoding='utf-8') if l.strip()];print('FINDINGS OK')" {out}/FINDINGS-h{hh}.txt (기대: FINDINGS OK)
소유: Abara
"""
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--n", type=int, default=12)
    ap.add_argument("--hour", default=now().strftime("%Y%m%d-%H")); ap.add_argument("--out", default=DL)
    a = ap.parse_args(); n = max(1, min(20, a.n)); hh = a.hour[-2:]
    sh = {s["k"]: s for s in json.load(open(os.path.join(HERE, "shards.json"), encoding="utf-8"))}
    os.makedirs(a.out, exist_ok=True); paths = []
    for k in ORDER[:n]:
        p = os.path.join(a.out, f"PASTE_DEVIN_demoreview-{a.hour}-s{k:02d}_20261101.txt")
        if not os.path.exists(p):
            with open(p, "w", encoding="utf-8", newline="\r\n") as f: f.write(brief(sh[k], a.hour, hh))
        if os.path.abspath(a.out) == os.path.abspath(DL): os.makedirs(os.path.join(SRC, "data", "agent-handoff", f"demoreview-{a.hour}", f"shard-{k}"), exist_ok=True)
        paths.append(p)
    print("\n".join(paths)); return paths
if __name__ == "__main__": main()
