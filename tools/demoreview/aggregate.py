"""Lane B aggregator: HOUR_SUMMARY.md + top items -> fix briefs (normal lane, QUEUED #5, max 3/hour).
usage: python -B aggregate.py <hour-dir> [--no-briefs]"""
import glob, hashlib, json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from awx_tick_lib import SRC, DL, COMMON, now, write_brief, lint, sha12
import compact as C
def fix_brief(fp, v):
    h8 = hashlib.sha256(fp.encode()).hexdigest()[:8]; out = f"data/agent-handoff/demoreview-fix/{h8}"
    name = f"PASTE_DEVIN_demoreview-fix-{h8}_20261101.txt"
    body = f"""@skill demo1-project-root
[ANTI-STOP] 끝까지 진행. 무관한 이상 콘텐츠는 한 줄 기록 후 계속.
상태: QUEUED #5 (demoreview 집계 → 수정안, user pt2u)
Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src
{COMMON}
DONE 형식: {out}/REPORT.md 첫 줄 'VERDICT: DONE|PARTIAL|BLOCKED' + file:line, 마지막 줄 'STATUS: DONE'. GROK_DOT_CHANNEL.md 에 'DONE demoreview-fix-{h8} <한줄>' 1줄(300자 이하).
목표: 감수 결함 [{v['sev']}] {fp} (×{v['seen']}) 의 원인 확정 + 최소 수정 STAGED.
- 수정 허용: {out}/REPORT.md, {out}/fix.patch
- 변경 금지: 원본 소스 직접 수정 금지(%TEMP% 사본 + 별도 build dir 에서만), 허용 목록 밖 전부
단계:
1. 근거: {v['evidence']} / 재현: {v['repro']}. data/agent-handoff/demoreview-memory/MEMORY.md 의 같은 fp 줄 확인.
2. 원인 file:line 확정(Self-Ask 3문항 + 반례 1개). 결함이 아니면 VERDICT: DONE + NOT_A_DEFECT 로 종료.
3. 결함이면 %TEMP% 사본에 최소 수정, 근접 테스트 1개 RED→GREEN, {out}/fix.patch(unified diff) STAGED. 적용은 dot/Codex 판정 후.
테스트 명령: 근접 테스트 1개(gradle --tests <Class>, 별도 build dir) (기대: 수정 전 FAIL, 수정 후 PASS)
"""
    p = os.path.join(DL, name)
    if os.path.exists(p): return None
    write_brief(name, body); ok, _ = lint(p); return f"{name} lint={'PASS' if ok else 'WARN'} sha={sha12(p)}"
def aggregate(hour_dir, briefs=True):
    stat, mem, b = C.compact(hour_dir)
    hour = os.path.basename(hour_dir).replace("demoreview-", "")
    shards = sorted(glob.glob(os.path.join(hour_dir, "shard-*")))
    rep = sum(1 for s in shards if glob.glob(os.path.join(s, "REPORT-h*.md")))
    items = mem["items"]; sev = {k: sum(1 for v in items.values() if v["sev"] == k) for k in ("HIGH", "MED", "LOW")}
    top = [(fp, v) for fp, v in sorted(items.items(), key=lambda kv: (-C.SEV.get(kv[1]["sev"], 0), -kv[1]["seen"]))
           if (v["sev"] == "HIGH") or (v["sev"] == "MED" and v["seen"] >= 3)][:3]
    made = [x for x in (fix_brief(fp, v) for fp, v in top) if x] if briefs else []
    md = [f"# HOUR_SUMMARY demoreview {hour} ({now():%H:%M} KST)",
          f"shards reported {rep}/{len(shards)} | findings lines {stat['lines']} (bad {stat['bad']})",
          f"new {stat['new']} | repeat {stat['repeat']} | resolved {stat['resolved']} | contradictions {stat['contradiction']}",
          f"open by severity HIGH {sev['HIGH']} MED {sev['MED']} LOW {sev['LOW']} | MEMORY.md {b} B",
          "## top", *[f"- [{v['sev']}] {fp} ×{v['seen']}" for fp, v in top], "## fix briefs queued", *(made or ["- none"])]
    open(os.path.join(hour_dir, "HOUR_SUMMARY.md"), "w", encoding="utf-8").write("\n".join(md) + "\n")
    return stat, sev, rep, len(shards), made
if __name__ == "__main__":
    print(aggregate(sys.argv[1], "--no-briefs" not in sys.argv))
