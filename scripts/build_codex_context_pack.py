#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Codex 세션용 압축 컨텍스트 팩 생성기 (toolopt1101).

배경: Codex가 SKILL.md/AGENTS.md를 세션당 최대 120회 재읽는 측정치가 있다.
이 스크립트는 규칙 원본들을 한 번 읽어 핵심 줄(파일:줄 앵커 포함)만 모은
CONTEXT_PACK.md (<=200줄, <=12KB) 를 만든다. 팩 상단에는 생성시각과
원본별 sha256[:12] 표가 있어, --check 모드로 stale(exit 3) 여부를 판정한다.

용법:
    python -B scripts/build_codex_context_pack.py            # 생성
    python -B scripts/build_codex_context_pack.py --check    # 신선도 검사
"""
import argparse
import datetime
import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

MAX_LINES = 200
MAX_BYTES = 12 * 1024
LINE_CLIP = 140
STATUS_HEAD = 60

DIRECTIVE = (
    "Codex 규칙: 이 pack을 세션 시작 시 1회만 읽고, "
    "원본은 해당 앵커가 필요할 때만 열 것."
)

DEFAULT_OUT = "data/agent-handoff/toolopt1101-context-pack/CONTEXT_PACK.md"

# repo 원본: (레이블, 상대경로, 소비 모드)
REPO_SOURCES = [
    ("AGENTS.md", "AGENTS.md", "full"),
    (
        "docs/agents-rules/DEMO1-ROUTING-TABLE.md",
        "docs/agents-rules/DEMO1-ROUTING-TABLE.md",
        "full",
    ),
    ("docs/PROJECT_STATUS.md[:60]", "docs/PROJECT_STATUS.md", "head60"),
]

# 핵심 줄 선별 패턴: 제목/불릿/표/인용/번호/규칙블록 마커만 남긴다.
KEY_PAT = re.compile(
    r"^\s*(#{1,6}\s|[-*]\s|\|.*\||>\s|\d+[.)]\s|<!--\s*BEGIN)"
)


@dataclass
class SourceSpec:
    label: str  # 팩 표에 찍히는 이름
    path: Path  # 실제 파일
    mode: str  # full | head60 | frontmatter
    is_skill: bool = False


def iter_sources(root: Path, skills_dir: Path):
    specs = [
        SourceSpec(label, root / rel, mode) for label, rel, mode in REPO_SOURCES
    ]
    if skills_dir.is_dir():
        for p in sorted(skills_dir.glob("*/SKILL.md")):
            label = f"~/.codex/skills/{p.parent.name}/SKILL.md[frontmatter]"
            specs.append(SourceSpec(label, p, "frontmatter", is_skill=True))
    return specs


def _raw_lines(path: Path):
    return path.read_bytes().split(b"\n")


def consumed_bytes(spec: SourceSpec) -> bytes:
    """해시 대상 바이트 — 실제로 팩에 반영되는 구간만."""
    raw = _raw_lines(spec.path)
    if spec.mode == "head60":
        return b"\n".join(raw[:STATUS_HEAD])
    if spec.mode == "frontmatter":
        idx = [i for i, ln in enumerate(raw) if ln.strip() == b"---"][:2]
        if len(idx) < 2:
            return b""
        return b"\n".join(raw[idx[0] : idx[1] + 1])
    return b"\n".join(raw)


def sha12(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:12]


def _clip(text: str) -> str:
    text = text.strip()
    return text if len(text) <= LINE_CLIP else text[: LINE_CLIP - 1] + "…"


def extract_lines(spec: SourceSpec):
    """핵심 줄 추출: (파일 내 줄번호, 텍스트) 목록."""
    data = consumed_bytes(spec)
    text = data.decode("utf-8", "replace")
    lines = text.split("\n")
    if spec.is_skill:
        # 프런트매터 name/description만 꺼낸다.
        name = desc = ""
        base = None
        for i, ln in enumerate(lines):
            if ln.strip() == "---":
                continue
            m = re.match(r"^([A-Za-z_-]+):\s*(.*)$", ln.strip())
            if m:
                val = m.group(2).strip().strip('"').strip("'")
                if m.group(1) == "name":
                    name = val
                    base = i + 1
                elif m.group(1) == "description":
                    desc = val
        return [(base or 1, f"{name}: {desc}")] if name or desc else []
    offset = 0
    if spec.mode == "frontmatter":
        return []  # 위 분기에서만 처리
    return [
        (i + 1 + offset, ln)
        for i, ln in enumerate(lines)
        if KEY_PAT.match(ln)
    ]


def _skill_line(spec: SourceSpec):
    items = extract_lines(spec)
    return [(ln, txt) for ln, txt in items]


def render(root: Path, specs, caps) -> str:
    """caps: label -> 섹션당 최대 핵심 줄 수."""
    now = datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    out = [DIRECTIVE, "", "# Codex Context Pack (자동 생성)", f"- 생성: {now}",
           "- 빌더: `scripts/build_codex_context_pack.py` — `--check` 로 stale 판정(exit 3)",
           "", "## 원본 해시 (sha256[:12], 소비 바이트 기준)",
           "| source | sha256 | bytes |", "|---|---|---|"]
    bodies = {}
    for spec in specs:
        if not spec.path.is_file():
            bodies[spec.label] = (b"", [])
            continue
        data = consumed_bytes(spec)
        bodies[spec.label] = (data, extract_lines(spec))
        out.append(f"| {spec.label} | {sha12(data)} | {len(data)} |")
    for spec in specs:
        data, items = bodies[spec.label]
        out.append("")
        out.append(f"## {spec.label} ({len(items)} key lines)")
        cap = caps.get(spec.label, 999)
        if not spec.path.is_file():
            out.append("- MISSING")
            continue
        if spec.is_skill:
            for ln, txt in items:
                out.append(f"- {_clip(txt)}")
        else:
            for ln, txt in items[:cap]:
                out.append(f"- L{ln}: {_clip(txt)}")
            if len(items) > cap:
                out.append(f"- … +{len(items) - cap}줄 생략 (원본 참조)")
    return "\n".join(out) + "\n"


def build_pack(root: Path, skills_dir: Path, out: Path) -> Path:
    specs = iter_sources(root, skills_dir)
    caps = {s.label: 999 for s in specs}
    text = render(root, specs, caps)
    # 예산 초과 시 가장 큰 섹션부터 절반씩 줄인다(결정적).
    for _ in range(40):
        n_lines = len(text.splitlines())
        n_bytes = len(text.encode("utf-8"))
        if n_lines <= MAX_LINES and n_bytes <= MAX_BYTES:
            break
        sizes = {}
        for s in specs:
            if s.is_skill or not s.path.is_file():
                continue
            sizes[s.label] = min(len(extract_lines(s)), caps[s.label])
        if not sizes:
            break
        biggest = max(sizes, key=sizes.get)
        caps[biggest] = max(1, caps[biggest] // 2)
        text = render(root, specs, caps)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return out


ROW_PAT = re.compile(r"^\|\s*(.+?)\s*\|\s*([0-9a-f]{12})\s*\|\s*(\d+)\s*\|")


def parse_hashes(pack: Path):
    if not pack.is_file():
        return None
    table = {}
    for ln in pack.read_text(encoding="utf-8", errors="replace").splitlines():
        m = ROW_PAT.match(ln)
        if m:
            table[m.group(1)] = m.group(2)
    return table


def check_pack(root: Path, skills_dir: Path, pack: Path) -> int:
    stored = parse_hashes(pack)
    if stored is None:
        print("CHECK: pack missing -> STALE")
        return 3
    stale = []
    seen = set()
    for spec in iter_sources(root, skills_dir):
        seen.add(spec.label)
        if not spec.path.is_file():
            stale.append(f"{spec.label}: source missing")
            continue
        cur = sha12(consumed_bytes(spec))
        if stored.get(spec.label) != cur:
            stale.append(f"{spec.label}: {stored.get(spec.label)} != {cur}")
    for label in stored:
        if label not in seen:
            stale.append(f"{label}: no longer a source")
    if stale:
        for s in stale[:10]:
            print(f"CHECK stale: {s}")
        return 3
    print(f"CHECK: FRESH ({len(stored)} sources)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Codex 압축 컨텍스트 팩 생성/검사")
    ap.add_argument("--root", type=Path,
                    default=Path(__file__).resolve().parents[1])
    ap.add_argument("--skills-dir", type=Path,
                    default=Path.home() / ".codex" / "skills")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--check", action="store_true",
                    help="원본 변경 감지: fresh=exit 0, stale=exit 3")
    args = ap.parse_args(argv)
    out = args.out or (args.root / DEFAULT_OUT)
    if args.check:
        return check_pack(args.root, args.skills_dir, out)
    path = build_pack(args.root, args.skills_dir, out)
    t = path.read_text(encoding="utf-8")
    print(f"PACK: {path} lines={len(t.splitlines())} bytes={len(t.encode('utf-8'))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
