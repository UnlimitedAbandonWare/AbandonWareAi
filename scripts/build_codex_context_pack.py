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
import datetime
import hashlib
import importlib
import json
import os
import re
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

try:
    from skill_index_lite import (
        _ScanCache, _skill_paths, parse_frontmatter, trigger_from,
        MAX_FILES, MAX_SCAN_BYTES,
    )
except ModuleNotFoundError:
    from scripts.skill_index_lite import (
        _ScanCache, _skill_paths, parse_frontmatter, trigger_from,
        MAX_FILES, MAX_SCAN_BYTES,
    )

MAX_LINES = 200
MAX_BYTES = 12 * 1024
LINE_CLIP = 140
STATUS_HEAD = 60
REFRESH_LOCK_TIMEOUT = 10.0
GENERATION_SCHEMA = "awx.context-pack.generation.v2"

DIRECTIVE = (
    "Codex 규칙: 이 pack을 세션 시작 시 1회만 읽고, "
    "원본은 해당 앵커가 필요할 때만 열 것."
)
ROUTING_HINT = (
    'API 키와 연동 요청은 검색·위임 전에 공통 실행 규칙 '
    '`docs/agents-rules/DEMO1-LOCAL-QUICK-TASKS.md`를 적용한다.\n'
    '도구 선택은 `python -B scripts/dot_tool_pick.py "<요청>" --text`로 시작하고, '
    '추가 판단이 필요하면 `docs/agents-rules/DEMO1-ROUTING-TABLE.md`의 해당 절만 확인한다.\n'
    '기억·판단 조회는 `docs/kb/GITHUB_MEMORY_HUB.ko.md` 및 '
    '`python -B scripts/dev_knowledge_catalog.py conditional-recall --ask "<요청>" --json`을 우선 사용하고, '
    '커밋 이력이 필요할 때만 Git 로그를 조회한다.'
)

DEFAULT_OUT = "data/agent-handoff/toolopt1101-context-pack/CONTEXT_PACK.md"

# repo 원본: (레이블, 상대경로, 소비 모드)
REPO_SOURCES = [
    ("AGENTS.md", "AGENTS.md", "full"),
    ("docs/PROJECT_STATUS.md[:60]", "docs/PROJECT_STATUS.md", "head60"),
]

# repo .agents/skills/*/SKILL.md 는 per-file 섹션 대신 단일 digest 소스로 묶는다
# (28+ 스킬 × 섹션 헤더/해시행이면 200줄·12KB 예산 초과). 해시는 전체 스킬의
# 소비 프런트매터를 합산해 만들므로 추가·수정·삭제 모두 stale 로 잡힌다.
REPO_SKILLS_DIR = ".agents/skills"
REPO_SKILLS_LABEL = ".agents/skills/*/SKILL.md[frontmatter]"
USER_SKILLS_LABEL = "~/.codex/skills/*/SKILL.md[frontmatter]"
REPO_SKILL_MAX_ROWS = 60
PRIOR_CYCLE_HINT_BYTES = 320
PRIOR_CYCLE_ASK = (
    "verified regression pitfall tool reuse failed approach pattern acceptance "
    "context pack documentation reread"
)
PRIOR_CYCLE_TARGETS = (
    "scripts/build_codex_context_pack.py",
    "scripts/git_experience_recall.py",
    "scripts/codex_turn_start_cli.py",
)
DOC_PTR_RE = re.compile(
    r"(?<![\w./-])((?:docs|\.agents)/[\w./-]+\.md)"
)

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


def iter_sources(root: Path, skills_dir: Path, max_files=MAX_FILES):
    specs = [
        SourceSpec(label, root / rel, mode) for label, rel, mode in REPO_SOURCES
    ]
    repo_skills = root / REPO_SKILLS_DIR
    if repo_skills.is_dir():
        specs.append(
            SourceSpec(REPO_SKILLS_LABEL, repo_skills, "skilldir", is_skill=True)
        )
    if skills_dir.is_dir():
        specs.append(
            SourceSpec(USER_SKILLS_LABEL, skills_dir, "skilldir", is_skill=True)
        )
    return specs


def _raw_lines(path: Path):
    return path.read_bytes().split(b"\n")


def consumed_bytes(spec: SourceSpec, raw=None) -> bytes:
    """해시 대상 바이트 — 실제로 팩에 반영되는 구간만."""
    if spec.mode == "skilldir":
        return b""
    raw = _raw_lines(spec.path) if raw is None else raw.split(b"\n")
    if spec.mode == "head60":
        return b"\n".join(raw[:STATUS_HEAD])
    if spec.mode == "frontmatter":
        first = next(
            (i for i, ln in enumerate(raw) if ln.lstrip(b"\xef\xbb\xbf").strip()),
            None,
        )
        if first is None or raw[first].lstrip(b"\xef\xbb\xbf").strip() != b"---":
            return b""
        end = next(
            (i for i in range(first + 1, len(raw)) if raw[i].strip() == b"---"),
            None,
        )
        if end is None:
            return b""
        body = b"\n".join(raw[first : end + 1])
        return body[3:] if body.startswith(b"\xef\xbb\xbf") else body
    return b"\n".join(raw)


def sha12(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:12]


def _clip(text: str) -> str:
    text = text.strip()
    return text if len(text) <= LINE_CLIP else text[: LINE_CLIP - 1] + "…"


def _normalized_line_key(text: str) -> str:
    text = DOC_PTR_RE.sub("<ptr>", text)
    text = re.sub(r"[`'\"]", "", text)
    return re.sub(r"\s+", " ", text).strip().casefold()


def _dedupe_rule_items(items):
    seen, unique = set(), []
    for line_no, text in items:
        key = _normalized_line_key(text)
        if key in seen:
            continue
        seen.add(key)
        unique.append((line_no, text))
    return unique, len(items) - len(unique)


def _compact_doc_pointers(items):
    first_seen, out = {}, []
    for line_no, text in items:
        def replace(match):
            ref = match.group(1)
            if ref not in first_seen:
                first_seen[ref] = line_no
                return ref
            return f"↩L{first_seen[ref]}"
        out.append((line_no, DOC_PTR_RE.sub(replace, text)))
    return out


def _effective_items(specs, bodies):
    views, skill_seen = {}, set()
    for spec in specs:
        record = bodies.get(spec.label)
        raw_items = record.get("items", []) if record is not None else []
        if spec.is_skill:
            unique, deduped = [], 0
            for line_no, text in raw_items:
                key = re.sub(r"\s+", " ", text).strip().casefold()
                if key in skill_seen:
                    deduped += 1
                    continue
                skill_seen.add(key)
                unique.append((line_no, text))
            views[spec.label] = {"items": unique, "deduped": deduped,
                                 "total": len(raw_items), "kind": "skill"}
            continue
        unique, deduped = _dedupe_rule_items(raw_items)
        views[spec.label] = {"items": _compact_doc_pointers(unique),
                             "deduped": deduped, "total": len(raw_items),
                             "kind": "rule"}
    return views


def _dedupe_suffix(kind: str, count: int) -> str:
    if not count:
        return ""
    noun = "duplicate skill row" if kind == "skill" else "duplicate line"
    return f", deduped {count} {noun}" + ("" if count == 1 else "s")


def _experience_recall_module():
    for name in ("git_experience_recall", "scripts.git_experience_recall"):
        try:
            return importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name != name:
                return None
    return None


def _catalog_module():
    for name in ("dev_knowledge_catalog", "scripts.dev_knowledge_catalog"):
        try:
            return importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name != name:
                return None
    return None


def prior_cycle_tool_hints(root: Path, max_bytes=PRIOR_CYCLE_HINT_BYTES):
    lines: list[str] = []
    cat_mod = _catalog_module()
    if cat_mod is not None:
        try:
            q = cat_mod.query_catalog(
                root, ask=PRIOR_CYCLE_ASK, targets=list(PRIOR_CYCLE_TARGETS),
                limit=2, max_bytes=max(256, max_bytes * 2),
            )
            if q.get("status") == "ok" and q.get("entries"):
                cat_digest = cat_mod.format_compact_digest(q, max_bytes=max_bytes)
                lines.extend(line for line in cat_digest.splitlines() if line.strip())
        except Exception:
            pass
    if not lines:
        mod = _experience_recall_module()
        if mod is not None:
            try:
                used = sum(len(ln.encode("utf-8")) + 1 for ln in lines)
                rem = max_bytes - used
                if rem >= 96:
                    result = mod.recall(
                        root, ask=PRIOR_CYCLE_ASK, targets=list(PRIOR_CYCLE_TARGETS),
                        limit=3, max_bytes=max(700, rem * 2), include_stale=False,
                    )
                    entries = [
                        row for row in result.get("entries", [])
                        if row.get("verified")
                        and row.get("sourceFreshness") not in {"drifted", "deleted"}
                    ][: max(1, 2 - len(lines))]
                    if entries:
                        digest = mod.format_compact_digest({"entries": entries}, rem)
                        lines.extend(line for line in digest.splitlines() if line.strip())
            except Exception:
                pass
    return lines[:2]


def extract_lines(spec: SourceSpec, data=None):
    """핵심 줄 추출: (파일 내 줄번호, 텍스트) 목록."""
    data = consumed_bytes(spec) if data is None else data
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


def _repo_skill_line(path: Path, data: bytes) -> str:
    """소비된 프런트매터 바이트 -> INDEX-LITE 형식 'name | trigger' 한 줄."""
    text = (
        data.decode("utf-8", "replace")
        .lstrip("\ufeff")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )
    fm = parse_frontmatter(text)
    name = fm.get("name") or path.parent.name
    trigger = trigger_from(fm.get("description", ""))
    return f"{name} | {trigger}" if trigger else name


def _prepare_skilldir(spec: SourceSpec, scan):
    """repo .agents/skills 디렉터리를 하나의 digest 레코드로 소비한다."""
    chunks, items, total = [], [], 0
    for path in _skill_paths(spec.path, scan.max_files):
        def decode(raw):
            fm_spec = SourceSpec(spec.label, path, "frontmatter")
            data = consumed_bytes(fm_spec, raw)
            digest = hashlib.sha256(data).hexdigest()
            return {"sha256": digest, "sha": digest[:12], "bytes": len(data),
                    "line": _repo_skill_line(path, data)}
        rec = scan.get(path, "skill-digest", decode)
        chunks.append(path.parent.name.encode("utf-8") + b"\x00"
                      + rec["sha256"].encode("ascii"))
        total += rec["bytes"]
        if len(items) < REPO_SKILL_MAX_ROWS:
            items.append((1, rec["line"]))
    skipped = len(chunks) - len(items)
    if skipped:
        items.append((0, f"… +{skipped}개 스킬 생략 (INDEX-LITE.md 참조)"))
    digest = hashlib.sha256(b"\n".join(chunks)).hexdigest()
    return {"sha256": digest, "sha": digest[:12], "bytes": total, "items": items}


def _prepare(specs, scan):
    bodies = {}
    for spec in specs:
        if spec.mode == "skilldir":
            bodies[spec.label] = (
                _prepare_skilldir(spec, scan) if spec.path.is_dir() else None
            )
            continue
        if not spec.path.is_file():
            bodies[spec.label] = None
            continue
        def decode(raw):
            data = consumed_bytes(spec, raw)
            digest = hashlib.sha256(data).hexdigest()
            return {'sha256': digest, 'sha': digest[:12], 'bytes': len(data),
                    'items': extract_lines(spec, data)}
        bodies[spec.label] = scan.get(spec.path, spec.mode, decode)
    scan.save()
    return bodies


def render(root: Path, specs, caps, bodies=None, *, views=None, hints=None) -> str:
    """caps: label -> 섹션당 최대 핵심 줄 수."""
    now_dt = datetime.datetime.now().astimezone()
    now = now_dt.strftime("%Y-%m-%d %H:%M:%S %z")
    now_utc = now_dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if bodies is None:
        bodies = _prepare(specs, _ScanCache(root, 'context-render', enabled=False))
    if views is None:
        views = _effective_items(specs, bodies)
    if hints is None:
        hints = prior_cycle_tool_hints(root)
    gen64 = source_generation_sha256(specs, bodies)
    out = [DIRECTIVE, ROUTING_HINT, "", "# Codex Context Pack (자동 생성)", f"- 생성: {now}",
           f"- generatedAtUtc: {now_utc}", f"- generationSha256: {gen64}",
           "- 빌더: `scripts/build_codex_context_pack.py` — `--check` 로 stale 판정(exit 3)",
           "", "## Compact freshness hashes (sha256[:12], consumed bytes)",
           "| source | sha256 | bytes |", "|---|---|---|"]
    for spec in specs:
        record = bodies[spec.label]
        if record is None:
            continue
        out.append(f"| {spec.label} | {record['sha']} | {record['bytes']} |")
    out.extend(["", "## Prior-cycle verified tool hints (fresh only)"])
    if hints:
        out.extend(f"- {line}" for line in hints)
    else:
        out.append('- none fresh; scoped recall: `python -B scripts/dev_knowledge_catalog.py conditional-recall --ask "<task>" --json`')
    for spec in specs:
        record = bodies[spec.label]
        view = views.get(spec.label, {"items": [], "deduped": 0, "kind": "skill" if spec.is_skill else "rule"})
        items = view["items"]
        out.append("")
        out.append(f"## {spec.label} ({len(items)} key lines{_dedupe_suffix(view['kind'], view['deduped'])})")
        cap = caps.get(spec.label, 999)
        if record is None:
            out.append("- MISSING")
            continue
        if spec.is_skill:
            for ln, txt in items[:cap]:
                out.append(f"- {_clip(txt)}")
            if len(items) > cap:
                out.append(f"- … +{len(items) - cap}개 생략 (원본 참조)")
        else:
            for ln, txt in items[:cap]:
                out.append(f"- L{ln}: {_clip(txt)}")
            if len(items) > cap:
                out.append(f"- … +{len(items) - cap}줄 생략 (원본 참조)")
    payload = "\n".join(out) + "\n"
    out.insert(7, "- bodySha256: " + hashlib.sha256(payload.encode("utf-8")).hexdigest())
    return "\n".join(out) + "\n"


def _render_within_budget(root: Path, specs, bodies) -> str:
    caps = {s.label: 999 for s in specs}
    views = _effective_items(specs, bodies)
    hints = prior_cycle_tool_hints(root)
    text = render(root, specs, caps, bodies, views=views, hints=hints)
    # 예산 초과 시 비스킬 섹션을 먼저 줄이고, 그래도 넘치면 스킬 섹션까지 줄인다(결정적).
    for _ in range(80):
        n_lines = len(text.splitlines())
        n_bytes = len(text.encode("utf-8"))
        if n_lines <= MAX_LINES and n_bytes <= MAX_BYTES:
            break
        sizes = {}
        for s in specs:
            if bodies[s.label] is None:
                continue
            shown = min(len(views[s.label]["items"]), caps[s.label])
            if not s.is_skill and shown > 1:
                sizes[s.label] = shown
        if not sizes:
            for s in specs:
                if bodies[s.label] is None:
                    continue
                shown = min(len(views[s.label]["items"]), caps[s.label])
                if shown > 0:
                    sizes[s.label] = shown
        if not sizes:
            break
        biggest = max(sizes, key=sizes.get)
        caps[biggest] = sizes[biggest] // 2
        text = render(root, specs, caps, bodies, views=views, hints=hints)
    return text


def _atomic_write_bytes(path: Path, data: bytes):
    """Replace path with data in one os.replace; failure never truncates path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode='wb', dir=str(path.parent), prefix=f'.{path.name}.', delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def build_pack(root: Path, skills_dir: Path, out: Path, *, cache=True,
               max_files=MAX_FILES, max_bytes=MAX_SCAN_BYTES) -> Path:
    specs = iter_sources(root, skills_dir, max_files)
    if len(specs) > max_files:
        raise ValueError('scan max-files exceeded')
    scan = _ScanCache(root, 'context-pack-sha256:' + str(skills_dir.resolve()),
                      cache, max_files, max_bytes)
    bodies = _prepare(specs, scan)
    text = _render_within_budget(root, specs, bodies)
    _atomic_write_bytes(out, text.encode("utf-8"))
    return out


ROW_PAT = re.compile(r"^\|\s*(.+?)\s*\|\s*([0-9a-f]{12})\s*\|\s*(\d+)\s*\|")


def parse_hashes(pack: Path):
    raw = _read_pack(pack)
    return None if raw is None else _parse_hash_table(raw)


def _read_pack(pack):
    try:
        return pack.read_bytes()
    except FileNotFoundError:
        return None


def _parse_hash_table(raw):
    table = {}
    for ln in raw.decode("utf-8", errors="replace").splitlines():
        m = ROW_PAT.match(ln)
        if m:
            table[m.group(1)] = m.group(2)
    return table


def _check_result(stale, count, json_output):
    if json_output:
        print(json.dumps({'schemaVersion': 1, 'check': 'STALE' if stale else 'FRESH',
                          'sources': count, 'stale': stale}))
    elif stale:
        for item in stale[:10]:
            print(f'CHECK stale: {item}')
    else:
        print(f'CHECK: FRESH ({count} sources)')
    return 3 if stale else 0


def _scan_source_bodies(root: Path, skills_dir: Path, *, cache=False,
                        max_files=MAX_FILES, max_bytes=MAX_SCAN_BYTES):
    specs = iter_sources(root, skills_dir, max_files)
    if len(specs) > max_files:
        raise ValueError('scan max-files exceeded')
    scan = _ScanCache(root, 'context-pack-sha256:' + str(skills_dir.resolve()),
                      cache, max_files, max_bytes)
    return specs, _prepare(specs, scan)


def source_generation_sha256(specs, bodies) -> str:
    """Canonical 64-hex digest for the sorted allowlisted source generation."""
    rows = [GENERATION_SCHEMA.encode('utf-8')]
    for spec in sorted(specs, key=lambda s: s.label):
        record = bodies.get(spec.label)
        if record is None:
            rows.append(spec.label.encode('utf-8') + b'\x00MISSING\x000')
        else:
            rows.append(
                spec.label.encode('utf-8')
                + b'\x00' + record['sha256'].encode('ascii')
                + b'\x00' + str(int(record.get('bytes') or 0)).encode('ascii')
            )
    return hashlib.sha256(b'\n'.join(rows)).hexdigest()


def source_generation_digest(specs, bodies) -> str:
    """Short 12-hex generation identifier derived from canonical sha256."""
    return source_generation_sha256(specs, bodies)[:12]


def _stale_from_bodies(specs, bodies, stored: dict):
    stale = []
    seen = set()
    for spec in specs:
        seen.add(spec.label)
        if bodies[spec.label] is None:
            stale.append(f"{spec.label}: source missing")
            continue
        cur = bodies[spec.label]['sha']
        if stored.get(spec.label) != cur:
            stale.append(f"{spec.label}: {stored.get(spec.label)} != {cur}")
    for label in stored:
        if label not in seen:
            stale.append(f"{label}: no longer a source")
    return stale


def _scan_and_stale(root: Path, skills_dir: Path, stored: dict, *, cache=True,
                    max_files=MAX_FILES, max_bytes=MAX_SCAN_BYTES):
    # cache stays in the signature for compatibility, but freshness decisions
    # always read source bytes; metadata-only reuse cannot see same-mtime edits.
    specs, bodies = _scan_source_bodies(
        root, skills_dir, cache=False, max_files=max_files, max_bytes=max_bytes
    )
    return _stale_from_bodies(specs, bodies, stored), specs, bodies


def _stale_sources(root: Path, skills_dir: Path, stored: dict, *, cache=True,
                   max_files=MAX_FILES, max_bytes=MAX_SCAN_BYTES):
    """현재 원본 해시와 pack 해시표를 대조해 stale 항목 문자열 목록을 돌려준다."""
    stale, _, _ = _scan_and_stale(
        root, skills_dir, stored, cache=cache,
        max_files=max_files, max_bytes=max_bytes
    )
    return stale


_GENERATED_UTC_RE = re.compile(r"^-\s*generatedAtUtc:\s*(\S+)", re.M)
_PACK_BODY_SHA_RE = re.compile(rb"^- bodySha256: ([0-9a-f]{64})\n", re.M)
_PACK_GENERATION_RE = re.compile(rb"^- generationSha256: ([0-9a-f]{64})$", re.M)


def _stale_pack(raw, generation):
    stored = _PACK_GENERATION_RE.search(raw)
    if stored is None or stored[1].decode('ascii') != generation:
        return ['pack generation differs']
    marker = _PACK_BODY_SHA_RE.search(raw)
    if marker is None:
        return ['pack body hash missing']
    body = raw[:marker.start()] + raw[marker.end():]
    if hashlib.sha256(body).hexdigest().encode('ascii') != marker[1]:
        return ['pack body hash differs']
    return []


def _pack_file_meta(pack: Path, raw: bytes) -> dict:
    payload_sha = hashlib.sha256(raw).hexdigest()
    text = raw.decode('utf-8', errors='replace')
    m = _GENERATED_UTC_RE.search(text)
    gen_utc = m.group(1) if m else None
    age_min = None
    if gen_utc:
        try:
            dt = datetime.datetime.fromisoformat(gen_utc.replace('Z', '+00:00'))
            age_min = round(max(0.0, (datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds() / 60.0), 1)
        except ValueError:
            age_min = None
    if age_min is None:
        try:
            age_min = round(max(0.0, (time.time() - pack.stat().st_mtime) / 60.0), 1)
        except OSError:
            age_min = None
    return {'payloadSha256': payload_sha, 'generatedAtUtc': gen_utc, 'ageMin': age_min}


def pack_digest(root: Path, skills_dir: Path, pack: Path, *, cache=True,
                max_files=MAX_FILES, max_bytes=MAX_SCAN_BYTES) -> dict:
    """In-process no-write pack staleness digest.

    반환: {'check': 'FRESH'|'STALE'|'MISSING', 'sources': int,
           'stale': [...], 'staleTop': [...앞 3개 라벨], 'generation': sha12,
           'generationSha256': sha64, 'payloadSha256': sha64|None,
           'generatedAtUtc': str|None, 'ageMin': float|None}
    cache는 호환용 인수다. 판정은 항상 원본 바이트를 직접 읽고 캐시 파일도 쓰지 않는다.
    """
    raw = _read_pack(pack)
    if raw is None:
        return {'check': 'MISSING', 'sources': 0,
                'stale': ['pack missing'], 'staleTop': ['pack missing'],
                'generation': None, 'generationSha256': None,
                'payloadSha256': None, 'generatedAtUtc': None, 'ageMin': None}
    stored = _parse_hash_table(raw)
    stale, specs, bodies = _scan_and_stale(
        root, skills_dir, stored, cache=cache,
        max_files=max_files, max_bytes=max_bytes
    )
    gen64 = source_generation_sha256(specs, bodies)
    stale.extend(_stale_pack(raw, gen64))
    meta = _pack_file_meta(pack, raw)
    top = [item.split(':', 1)[0] for item in stale[:3]]
    return {'check': 'STALE' if stale else 'FRESH', 'sources': len(stored),
            'stale': stale, 'staleTop': top,
            'generation': gen64[:12], 'generationSha256': gen64, **meta}


def startup_digest(root: Path, skills_dir: Path, pack: Path, *,
                   max_files=MAX_FILES, max_bytes=MAX_SCAN_BYTES) -> dict:
    """Startup-safe alias: byte-reading digest with zero cache/lock/pack writes."""
    return pack_digest(root, skills_dir, pack, cache=False,
                       max_files=max_files, max_bytes=max_bytes)


def check_pack(root: Path, skills_dir: Path, pack: Path, *, cache=True,
               max_files=MAX_FILES, max_bytes=MAX_SCAN_BYTES, json_output=False) -> int:
    digest = pack_digest(root, skills_dir, pack, cache=cache,
                         max_files=max_files, max_bytes=max_bytes)
    if digest['check'] == 'MISSING':
        if json_output:
            return _check_result(['pack missing'], 0, True)
        print("CHECK: pack missing -> STALE")
        return 3
    return _check_result(digest['stale'], digest['sources'], json_output)


class _FileLock:
    """Small cross-platform byte-range lock; process death releases it."""

    def __init__(self, path: Path, timeout=REFRESH_LOCK_TIMEOUT):
        self.path = Path(path)
        self.timeout = float(timeout)
        self.handle = None
        self._locked = False

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.path, 'a+b')
        self.handle.seek(0, os.SEEK_END)
        if self.handle.tell() == 0:
            self.handle.write(b'\0')
            self.handle.flush()
        self.handle.seek(0)
        deadline = time.time() + self.timeout
        if os.name == 'nt':
            import msvcrt
            while True:
                try:
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
                    self._locked = True
                    break
                except OSError:
                    if time.time() >= deadline:
                        self.handle.close()
                        self.handle = None
                        raise TimeoutError(f'context pack refresh lock timeout: {self.path}')
                    time.sleep(0.05)
        else:
            import fcntl
            while True:
                try:
                    fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self._locked = True
                    break
                except BlockingIOError:
                    if time.time() >= deadline:
                        self.handle.close()
                        self.handle = None
                        raise TimeoutError(f'context pack refresh lock timeout: {self.path}')
                    time.sleep(0.05)
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if self.handle is not None and self._locked:
                self.handle.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        finally:
            if self.handle is not None:
                self.handle.close()
            self.handle = None
            self._locked = False
        return False


def _refresh_snapshot(root: Path, skills_dir: Path, out: Path, *,
                      max_files=MAX_FILES, max_bytes=MAX_SCAN_BYTES):
    specs, bodies = _scan_source_bodies(
        root, skills_dir, cache=False, max_files=max_files, max_bytes=max_bytes
    )
    raw = _read_pack(out)
    generation = source_generation_sha256(specs, bodies)
    if raw is None:
        check = 'MISSING'
        stored = {}
        stale = ['pack missing']
    else:
        stored = _parse_hash_table(raw)
        stale = _stale_from_bodies(specs, bodies, stored)
        stale.extend(_stale_pack(raw, generation))
        check = 'STALE' if stale else 'FRESH'
    return {
        'check': check,
        'sources': len(stored),
        'stale': stale,
        'staleTop': [item.split(':', 1)[0] for item in stale[:3]],
        'generation': generation[:12],
        'generationSha256': generation,
        'payloadSha256': hashlib.sha256(raw).hexdigest() if raw is not None else None,
        'specs': specs,
        'bodies': bodies,
    }


def _existing_pack_metrics(out: Path):
    try:
        data = out.read_bytes()
    except OSError:
        return 0, 0
    return len(data.decode('utf-8', 'replace').splitlines()), len(data)


def refresh_pack(root: Path, skills_dir: Path, out: Path, *, cache=True,
                 max_files=MAX_FILES, max_bytes=MAX_SCAN_BYTES,
                 dry_run=False, lock_timeout=REFRESH_LOCK_TIMEOUT) -> dict:
    """Refresh out only when the whitelisted source generation changed.

    The digest pre-scan is byte-based and never writes cache files. A writer
    then serializes through <out>.lock, re-checks inside the lock, and replaces
    the pack with one atomic os.replace. dry_run is advisory and creates no
    pack, lock, cache, or temporary file.
    """
    del cache  # refresh correctness requires byte reads; cache is compatibility-only.
    snapshot = _refresh_snapshot(root, skills_dir, out,
                                 max_files=max_files, max_bytes=max_bytes)
    def result_from(state, action):
        lines, byte_count = _existing_pack_metrics(out)
        return {
            'path': str(out),
            'action': action,
            'written': False,
            'changed': bool(state['stale']),
            'wouldWrite': bool(state['stale']),
            'check': state['check'],
            'sources': state['sources'],
            'stale': state['stale'],
            'staleTop': state['staleTop'],
            'generation': state['generation'],
            'generationSha256': state['generationSha256'],
            'payloadSha256': state['payloadSha256'],
            'lines': lines,
            'bytes': byte_count,
        }

    if not snapshot['stale']:
        return result_from(snapshot, 'unchanged')
    if dry_run:
        result = result_from(snapshot, 'would-write')
        result['dryRun'] = True
        return result

    lock_path = out.with_name(out.name + '.lock')
    try:
        lock_ctx = _FileLock(lock_path, timeout=lock_timeout)
        with lock_ctx:
            # A concurrent winner may already have written this generation.
            snapshot = _refresh_snapshot(root, skills_dir, out,
                                         max_files=max_files, max_bytes=max_bytes)
            if not snapshot['stale']:
                return result_from(snapshot, 'unchanged')
            gen_before = snapshot['generationSha256']
            text = _render_within_budget(root, snapshot['specs'], snapshot['bodies'])
            data = text.encode('utf-8')
            recheck_specs, recheck_bodies = _scan_source_bodies(
                root, skills_dir, cache=False, max_files=max_files, max_bytes=max_bytes
            )
            if source_generation_sha256(recheck_specs, recheck_bodies) != gen_before:
                return result_from(snapshot, 'SOURCE_DRIFT_ABORT')
            _atomic_write_bytes(out, data)
            result = result_from(snapshot, 'written')
            result['written'] = True
            result['lines'] = len(text.splitlines())
            result['bytes'] = len(data)
            result['generationSha256'] = gen_before
            result['payloadSha256'] = hashlib.sha256(data).hexdigest()
            return result
    except TimeoutError:
        return result_from(snapshot, 'LOCKED')


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Codex 압축 컨텍스트 팩 생성/검사")
    ap.add_argument("--root", type=Path,
                    default=Path(__file__).resolve().parents[1])
    ap.add_argument("--skills-dir", type=Path,
                    default=Path.home() / ".codex" / "skills")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--check", action="store_true",
                    help="원본 변경 감지: fresh=exit 0, stale=exit 3")
    ap.add_argument("--write", action="store_true",
                    help="팩 생성(기본 동작)의 명시적 별칭 — 이전 문서/힌트의 "
                         "`--write` 호출과 호환")
    ap.add_argument('--digest', '--startup-digest', dest='digest', action='store_true',
                    help='한 줄 no-write digest: PACK-DIGEST FRESH|STALE|MISSING sources=N staleTop=... (exit = --check와 동일)')
    ap.add_argument('--refresh', '--refresh-if-stale', dest='refresh', action='store_true',
                    help='digest가 바뀐 경우에만 single-writer atomic refresh (기본 쓰기 동작의 명시적 별칭)')
    ap.add_argument('--dry-run', '--no-write', dest='dry_run', action='store_true',
                    help='refresh advisory preview; pack/lock/cache/temp 파일을 쓰지 않음')
    ap.add_argument('--lock-timeout', type=float, default=REFRESH_LOCK_TIMEOUT,
                    help='refresh writer lock wait seconds (default: %(default)s)')
    ap.add_argument('--json', action='store_true', help='versioned machine-readable result')
    ap.add_argument('--no-cache', action='store_true', help='read sources without cache I/O')
    ap.add_argument('--max-files', type=int, default=MAX_FILES,
                    help='maximum scanned source files (default: %(default)s)')
    ap.add_argument('--max-bytes', type=int, default=MAX_SCAN_BYTES,
                    help='maximum total source bytes (default: %(default)s)')
    args = ap.parse_args(argv)
    out = args.out or (args.root / DEFAULT_OUT)
    options = {'cache': not args.no_cache, 'max_files': args.max_files,
               'max_bytes': args.max_bytes}
    try:
        if args.digest:
            digest_options = dict(options)
            digest_options['cache'] = False
            digest = pack_digest(args.root, args.skills_dir, out, **digest_options)
            if args.json:
                print(json.dumps({'schemaVersion': 1, 'digest': digest}))
            else:
                top = ','.join(digest['staleTop']) if digest['staleTop'] else '-'
                print(f"PACK-DIGEST {digest['check']} sources={digest['sources']} staleTop={top}")
            return 0 if digest['check'] == 'FRESH' else 3
        if args.check:
            return check_pack(args.root, args.skills_dir, out, json_output=args.json, **options)
        result = refresh_pack(args.root, args.skills_dir, out,
                              dry_run=args.dry_run,
                              lock_timeout=args.lock_timeout, **options)
        if args.json:
            payload = {'schemaVersion': 1, 'wrote': str(out),
                       'written': result['written'], 'action': result['action'],
                       'lines': result['lines'], 'bytes': result['bytes'],
                       'generation': result['generation'],
                       'check': result['check'], 'staleTop': result['staleTop']}
            if args.dry_run:
                payload['dryRun'] = True
            print(json.dumps(payload))
        else:
            print(f"PACK: {out} lines={result['lines']} bytes={result['bytes']} action={result['action']}")
        return 0
    except (OSError, ValueError) as error:
        if args.json:
            print(json.dumps({'schemaVersion': 1, 'error': str(error)}))
        else:
            print(f'ERROR: {error}', file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
