"""Advisory _PACK_PRIORITY_PLAN.json builder; stdlib only, no pack mutation.

Sizes and budgets are uncompressed bytes (MB means MiB). A budget below the
included core originals is explicitly exceeded rather than replacing originals
with summaries. The caller retains responsibility for pack inclusion/security;
this module never opens source contents or changes the included file list.
"""
from __future__ import annotations

import json
import math
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

TIERS = ('core_source', 'structure_and_order', 'recent_changes',
         'errors_and_traces', 'test_results', 'agent_handoff')
PURPOSE_WEIGHTS = {
    'general': dict(zip(TIERS, (50, 15, 12, 10, 8, 5))),
    'architecture': dict(zip(TIERS, (55, 25, 8, 4, 4, 4))),
    'bugfix': dict(zip(TIERS, (45, 8, 15, 20, 10, 2))),
    'directive': dict(zip(TIERS, (45, 20, 10, 5, 5, 15))),
    'review': dict(zip(TIERS, (45, 10, 25, 8, 10, 2))),
}
KST = timezone(timedelta(hours=9))
MIB = 1024 * 1024
_PREFIXES = ('main/java', 'main/resources', 'src/test', 'configs',
             'scripts', 'docs', '.agents', 'data')
_BUILD_FILES = {'build.gradle', 'build.gradle.kts', 'settings.gradle',
                'settings.gradle.kts', 'gradle.properties', 'pom.xml',
                'package.json', 'tsconfig.json'}
_PRUNED = {'.git', '.secrets', 'node_modules', '__pycache__', '.gradle'}
_PRUNED_ROOT = {'build', 'dist', 'out', 'data', 'logs', '__patch_drop__',
                '.codex', '.devin', '.agents', 'app', 'project'}


def _path(value: str) -> str:
    """Normalize repo-relative input without permitting traversal/drive paths."""
    value = value.replace('\\', '/')
    parts = PurePosixPath(value).parts
    if not parts or value.startswith('/') or ':' in value or '..' in parts:
        raise ValueError('expected a repository-relative path')
    return '/'.join(parts)


def _under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + '/')


def _rank(path: str) -> int:
    for number, prefix in enumerate(_PREFIXES):
        if _under(path, prefix):
            return number
    if PurePosixPath(path).name in _BUILD_FILES or _under(path, 'gradle'):
        return 3
    if _under(path, 'frontend'):
        return 1
    return 5


def prioritize_changed_files(changed: list[str],
                             focus: list[str] | None = None) -> list[str]:
    """Rank source categories first, then focus matches and lexical path order.

Focus entries may be directories. They break ties within a category, so focused
handoff data cannot displace original source. Duplicates are normalized away.
"""
    focused = sorted({_path(path) for path in (focus or [])})
    paths = {_path(path) for path in changed}
    return sorted(paths, key=lambda path: (
        _rank(path), not any(_under(path, item) for item in focused), path))


def _test_match(target: str, candidate: str) -> bool:
    source, test = PurePosixPath(target), PurePosixPath(candidate)
    if source.suffix == '.java':
        if not _under(candidate, 'src/test') or not test.name.endswith('Test.java'):
            return False
        stem = source.stem
        return bool(re.fullmatch(re.escape(stem) + r'(?:[A-Z]\w*)?Test', test.stem))
    if source.suffix in {'.js', '.mjs', '.cjs', '.jsx', '.ts', '.tsx'}:
        if not test.name.endswith('.test.cjs'):
            return False
        name = test.name[:-len('.test.cjs')]
        return name == source.stem or name.startswith(source.stem + '-') or (
            name.startswith(source.stem + '_') or name.startswith(source.stem + '.'))
    return False


def _test_candidates(root: Path, java_only: bool):
    """Enumerate names only; skip linked trees and inactive/generated directories."""
    base = root / 'src/test' if java_only else root
    if not base.is_dir() or base.is_symlink():
        return
    for directory, dirs, files in os.walk(base, followlinks=False):
        excluded = _PRUNED | (_PRUNED_ROOT if Path(directory) == root else set())
        dirs[:] = sorted(name for name in dirs if name not in excluded
                         and not (Path(directory) / name).is_symlink())
        for name in sorted(files):
            if not (name.endswith('Test.java') or name.endswith('.test.cjs')):
                continue
            path = Path(directory) / name
            if path.is_file() and not path.is_symlink():
                resolved = path.resolve()
                if resolved.is_relative_to(root):
                    yield path.relative_to(root).as_posix()


def _compile_targets(targets: list[str]):
    compiled = []
    for index, target in enumerate(targets):
        src = PurePosixPath(target)
        stem = src.stem
        if src.suffix == '.java':
            pat = re.compile(re.escape(stem) + r'(?:[A-Z]\w*)?Test')
            mirror = PurePosixPath(target.replace('main/java/', 'src/test/java/', 1)).parent
            compiled.append((index, target, '.java', stem, pat, src.parent, mirror))
        else:
            compiled.append((index, target, src.suffix, stem, None, src.parent, src.parent))
    return compiled


def find_paired_tests(root: Path, targets: list[str], max_tests: int = 24) -> list[str]:
    """Find Java class tests and JS stem[-variant].test.cjs without reading files.

    Exact Java package mirrors and adjacent JS tests rank before basename fallbacks.
    Missing roots/no supported targets return []; the nonnegative limit is global.
    """
    if isinstance(max_tests, bool) or not isinstance(max_tests, int) or max_tests < 0:
        raise ValueError('max_tests must be a nonnegative integer')
    targets = prioritize_changed_files(targets)
    supported = {'.java', '.js', '.mjs', '.cjs', '.jsx', '.ts', '.tsx'}
    targets = [p for p in targets if PurePosixPath(p).suffix in supported]
    if not targets or not max_tests:
        return []
    root = Path(root).resolve()
    specs = _compile_targets(targets)
    matches = []
    java_only = all(item[2] == '.java' for item in specs)
    for candidate in _test_candidates(root, java_only):
        cand = PurePosixPath(candidate)
        is_java_test = _under(candidate, 'src/test') and cand.name.endswith('Test.java')
        is_js_test = cand.name.endswith('.test.cjs')
        js_name = cand.name[:-len('.test.cjs')] if is_js_test else ''
        scores = []
        for index, target, suffix, stem, pat, t_parent, m_parent in specs:
            if target == candidate:
                scores.append((index, 0))
            elif suffix == '.java':
                if is_java_test and pat.fullmatch(cand.stem):
                    scores.append((index, 0 if cand.parent in (t_parent, m_parent) else 1))
            elif is_js_test and (js_name == stem or js_name.startswith((stem + '-', stem + '_', stem + '.'))):
                scores.append((index, 0 if cand.parent == t_parent else 1))
        if scores:
            matches.append((min(scores), candidate))
    return [path for _, path in sorted(matches)[:max_tests]]


def _tier(path: str) -> str:
    """Classify original paths before evidence names; summaries stay supplemental."""
    if _rank(path) <= 4:
        return 'core_source'
    lower = path.lower()
    if _under(path, '.agents') or 'handoff' in lower or 'agent/' in lower:
        return 'agent_handoff'
    if any(word in lower for word in ('test-result', 'test_results', 'surefire',
                                       'junit', 'test-summary', '/tests/')):
        return 'test_results'
    if any(word in lower for word in ('error', 'trace', '/logs/', '/debug/')):
        return 'errors_and_traces'
    if any(word in lower for word in ('changes', '.diff', '.patch')):
        return 'recent_changes'
    return 'structure_and_order'


def _allocations(total: int, weights: dict, core_bytes: int) -> dict:
    # Reserve all originals first; distribute the remainder by purpose weights.
    remaining = total - core_bytes
    result = {tier: remaining * weights[tier] // 100 for tier in TIERS}
    residue = remaining - sum(result.values())
    order = sorted(TIERS, key=lambda t: (-(remaining * weights[t] % 100), TIERS.index(t)))
    for tier in order[:residue]:
        result[tier] += 1
    result['core_source'] += core_bytes
    return result


def _inventory(included: list[tuple[str, int]]) -> dict:
    files = {}
    for raw_path, size in included:
        path = _path(raw_path)
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ValueError('included sizes must be nonnegative integer bytes')
        if path in files and files[path] != size:
            raise ValueError('conflicting sizes for included path')
        files[path] = size
    return dict(sorted(files.items()))


def build_priority_plan(root: Path, profile: str, purpose: str,
                        included: list[tuple[str, int]], changed: list[str],
                        focus: list[str], *, budget_mb: float | None = None,
                        kst_now: str = '') -> tuple[str, dict]:
    """Return pretty UTF-8-ready JSON and its parsed metadata; never write files.

Unknown purposes raise ValueError. Default budget: brief=6 MiB, others=64 MiB.
Explicit kst_now is retained verbatim, avoiding clock/mtime dependence. Budgets
describe payload allocations, excluding this JSON's serialization overhead.
"""
    if purpose not in PURPOSE_WEIGHTS:
        raise ValueError('unknown purpose: ' + purpose)
    budget = (6 if profile == 'brief' else 64) if budget_mb is None else budget_mb
    if isinstance(budget, bool) or not math.isfinite(budget) or budget < 0:
        raise ValueError('budget_mb must be finite and nonnegative')
    files = _inventory(included)
    grouped = {tier: [p for p in files if _tier(p) == tier] for tier in TIERS}
    sizes = {tier: sum(files[p] for p in grouped[tier]) for tier in TIERS}
    requested = int(budget * MIB)
    effective = max(requested, sizes['core_source'])
    weights = dict(PURPOSE_WEIGHTS[purpose])
    allocations = _allocations(effective, weights, sizes['core_source'])
    dirty = prioritize_changed_files(changed, focus)
    focused = prioritize_changed_files(focus)
    plan = {
        'schemaVersion': 1, 'fileName': '_PACK_PRIORITY_PLAN.json',
        'profile': profile, 'purpose': purpose,
        'generatedAtKst': kst_now or datetime.now(KST).isoformat(timespec='seconds'),
        'budgetBytes': requested, 'effectiveBudgetBytes': effective,
        'budgetExceededBytes': effective - requested,
        'includedBytes': sum(files.values()), 'tierWeights': weights,
        'byteAllocations': allocations,
        'tiers': {t: {'weight': weights[t], 'allocatedBytes': allocations[t],
                      'includedBytes': sizes[t], 'files': grouped[t]} for t in TIERS},
        'pairedTests': find_paired_tests(root, (dirty + focused)[:120]),
        'prioritizedDirtyFiles': dirty, 'focus': focused,
        'sourcePolicy': {'summariesReplaceCoreSources': False,
                         'preserveCoreOriginals': True,
                         'coreOriginalFiles': grouped['core_source'],
                         'coreOriginalBytes': sizes['core_source'],
                         'budgetPolicy': 'reserve originals; report budget excess'},
    }
    kwargs = {'separators': (',', ':')} if len(files) + len(dirty) > 500 else {'indent': 2}
    return json.dumps(plan, ensure_ascii=False, **kwargs) + '\n', plan
