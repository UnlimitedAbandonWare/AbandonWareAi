"""Lane B memory compactor: merge an hour's shard FINDINGS into rolling MEMORY.md (<=6KB) + CONTEXT_PACK.md.
usage: python -B compact.py <hour-dir>   state: data/agent-handoff/demoreview-memory/memory.json"""
import glob, json, os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from awx_tick_lib import SRC, now
MEMD = os.path.join(SRC, r"data\agent-handoff\demoreview-memory")
SEV = {"HIGH": 3, "MED": 2, "LOW": 1}
def norm(fp): return re.sub(r"\s+", " ", fp.strip().lower())[:120]
def compact(hour_dir, limit=6144):
    os.makedirs(MEMD, exist_ok=True)
    sp = os.path.join(MEMD, "memory.json")
    mem = json.load(open(sp, encoding="utf-8")) if os.path.exists(sp) else {"items": {}, "resolved": 0, "hours": []}
    hour = os.path.basename(hour_dir).replace("demoreview-", "")
    seen_now, stat = {}, {"new": 0, "repeat": 0, "resolved": 0, "contradiction": 0, "lines": 0, "bad": 0}
    for f in glob.glob(os.path.join(hour_dir, "shard-*", "FINDINGS-h*.txt")):
        for l in open(f, encoding="utf-8", errors="replace"):
            if not l.strip(): continue
            try: d = json.loads(l)
            except Exception: stat["bad"] += 1; continue
            stat["lines"] += 1; fp = norm(d.get("fp") or f"{d.get('surface','')}:{d.get('title','')}")
            st = (d.get("status") or "OPEN").upper()
            if fp in seen_now and seen_now[fp] != st: stat["contradiction"] += 1; mem["items"].get(fp, {})["contradiction"] = True
            seen_now[fp] = st
            it = mem["items"].get(fp)
            if st == "RESOLVED":
                if it: mem["items"].pop(fp); mem["resolved"] += 1; stat["resolved"] += 1
                continue
            if it:
                if it.get("last") != hour: it["seen"] += 1; stat["repeat"] += 1
                it["last"] = hour; it["sev"] = max(it["sev"], d.get("sev", "LOW"), key=lambda s: SEV.get(s, 0))
                it["evidence"] = (d.get("evidence") or it["evidence"])[:160]
            else:
                mem["items"][fp] = {"sev": d.get("sev", "LOW"), "title": (d.get("title") or fp)[:100], "surface": d.get("surface", ""),
                                    "evidence": (d.get("evidence") or "")[:160], "repro": (d.get("repro") or "")[:120],
                                    "first": hour, "last": hour, "seen": 1}
                stat["new"] += 1
    # age out: LOW not seen for 3 hours
    hrs = (mem["hours"] + [hour])[-24:]; mem["hours"] = sorted(set(hrs))
    recent = set(mem["hours"][-3:])
    for fp in [k for k, v in mem["items"].items() if v["sev"] == "LOW" and v["last"] not in recent]: mem["items"].pop(fp)
    json.dump(mem, open(sp, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    rank = sorted(mem["items"].items(), key=lambda kv: (-SEV.get(kv[1]["sev"], 0), kv[1]["first"] != hour, -kv[1]["seen"]))
    head = [f"# demoreview MEMORY (rolling, {now():%Y-%m-%d %H:%M} KST, hour {hour})",
            f"open={len(mem['items'])} new={stat['new']} repeat={stat['repeat']} resolved_total={mem['resolved']} contradictions={stat['contradiction']}",
            "규칙: 아래 fp 는 재조사 금지, 재현 여부만 갱신. NEW=이번 시간 처음. ⚠=shard 간 상충.", ""]
    body, size = [], len("\n".join(head).encode())
    for fp, v in rank:
        tag = ("NEW " if v["first"] == hour else "") + ("⚠ " if v.get("contradiction") else "")
        line = f"- [{v['sev']}] {tag}{fp} ×{v['seen']} | {v['evidence']} | repro: {v['repro']}"
        if size + len(line.encode()) + 40 > limit: body.append(f"- … {len(rank)-len(body)} more in memory.json"); break
        body.append(line); size += len(line.encode()) + 1
    md = "\n".join(head + body) + "\n"
    open(os.path.join(MEMD, "MEMORY.md"), "w", encoding="utf-8").write(md)
    idx = os.path.join(SRC, r"docs\agent-context-packs\DOC-PRIORITY-INDEX.md")
    idx_t = open(idx, encoding="utf-8", errors="replace").read()[:2200] if os.path.exists(idx) else ""
    pack = (md.encode()[:3300].decode("utf-8", "ignore") + "\n\n## 문서 우선순위 (docopt DOC-PRIORITY-INDEX 발췌)\n" + idx_t +
            "\n\n## 검색 가이드: docs/agent-context-packs/RETRIEVAL-GUIDE.md (필요할 때만)\n")
    open(os.path.join(MEMD, "CONTEXT_PACK.md"), "w", encoding="utf-8").write(pack.encode()[:6144].decode("utf-8", "ignore"))
    open(os.path.join(hour_dir, "COMPACTED"), "w").write(now().isoformat())
    return stat, mem, len(md.encode())
if __name__ == "__main__":
    s, m, b = compact(sys.argv[1]); print(json.dumps({"stat": s, "open": len(m["items"]), "memoryBytes": b}, ensure_ascii=False))
