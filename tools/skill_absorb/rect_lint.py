# -*- coding: utf-8 -*-
"""rect_lint.py — ui_lint.cjs 스타일 '수학' 레이아웃 린트(범용, stdlib).

출처: msw-ui-system/scripts/ui_lint.cjs (월드 rect 계산 → 캔버스 오버플로/겹침/예약영역 검사: L012~L017 류).
입력 JSON: {"canvas":[W,H], "reserved":[{"id":"r1","rect":[x0,y0,x1,y1]}],
            "nodes":[{"id":"a","rect":[x0,y0,x1,y1],"parent":"p?","group":"g?","min_size":[w,h]?}]}
규칙: R001 캔버스 이탈(tol 1px) / R002 비정상 크기(<=0) / R003 같은 부모 형제 겹침 / R004 예약영역 침범 / R005 min_size 미달 / R006 NaN
적용성: demo-1 MRBD(600x600 렌즈) 레이아웃 JSON 이 있을 때만 의미. 현재 demo-1 포맷 연결은 NOT_VERIFIED (mrbd_visual_gate.py 와 별개).
종료코드: 0 = 오류 없음, 1 = error 있음. --json 으로 기계가독 출력.
"""
import json
import math
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass
TOL = 1.0


def ov(a, b):
    return min(a[2], b[2]) - max(a[0], b[0]) > TOL and min(a[3], b[3]) - max(a[1], b[1]) > TOL


def lint(layout):
    W, H = layout.get("canvas", [0, 0])
    canvas = [0, 0, W, H] if layout.get("canvas_origin", "topleft") == "topleft" else [-W / 2, -H / 2, W / 2, H / 2]
    out = []
    nodes = layout.get("nodes", [])
    for n in nodes:
        r = n.get("rect") or []
        nid = n.get("id", "?")
        if len(r) != 4 or any((not isinstance(v, (int, float))) or math.isnan(v) for v in r):
            out.append(("error", "R006", nid, "rect 가 숫자 4개가 아님"))
            continue
        if r[2] - r[0] <= 0 or r[3] - r[1] <= 0:
            out.append(("error", "R002", nid, "폭/높이 <= 0"))
        if r[0] < canvas[0] - TOL or r[1] < canvas[1] - TOL or r[2] > canvas[2] + TOL or r[3] > canvas[3] + TOL:
            out.append(("error", "R001", nid, "캔버스 이탈 %s vs %s" % (r, canvas)))
        ms = n.get("min_size")
        if ms and (r[2] - r[0] < ms[0] or r[3] - r[1] < ms[1]):
            out.append(("warning", "R005", nid, "min_size %s 미달" % ms))
        for z in layout.get("reserved", []):
            if ov(r, z["rect"]):
                out.append(("error", "R004", nid, "예약영역 %s 침범" % z.get("id")))
    valid = [n for n in nodes if len(n.get("rect") or []) == 4]
    for i, a in enumerate(valid):
        for b in valid[i + 1:]:
            if a.get("parent") == b.get("parent") and a.get("group") == b.get("group") and a.get("id") != b.get("parent") \
                    and b.get("id") != a.get("parent") and ov(a["rect"], b["rect"]):
                out.append(("warning", "R003", "%s|%s" % (a.get("id"), b.get("id")), "형제 겹침"))
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__); return 3
    with open(args[0], "r", encoding="utf-8") as f:
        res = lint(json.load(f))
    if "--json" in sys.argv:
        print(json.dumps([dict(zip(("severity", "rule", "node", "message"), r)) for r in res], ensure_ascii=False))
    else:
        for s, r, n, m in res:
            print("[%-7s] %s %s: %s" % (s.upper(), r, n, m))
        print("RECT_LINT errors=%d warnings=%d" % (sum(1 for r in res if r[0] == "error"), sum(1 for r in res if r[0] == "warning")))
    return 1 if any(r[0] == "error" for r in res) else 0


if __name__ == "__main__":
    sys.exit(main())
