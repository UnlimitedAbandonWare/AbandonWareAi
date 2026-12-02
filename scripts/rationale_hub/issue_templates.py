# -*- coding: utf-8 -*-
"""issue_templates - GitHub issue/comment 본문 렌더러 (순수 함수, awx.rationale.v1).

render_daily_issue(snapshot)      -> (title, body, labels)   일일 이슈
render_hourly_comment(snapshot, new_records) -> body         시간별 코멘트
render_record_issue(record)       -> (title, body, labels)   레코드별 이슈

본문 구성: 지표 표(커밋/백업/Devin/Codex) + 최근 레코드 10건(이유 120자 요약) + 체크리스트.
모든 문자열 값은 rat_core.redact를 통과하고, 완성 본문은 다시 한 번 redact 후
BODY_MAX(60,000자, GitHub 한도 65,536 미만)에서 "…(절단)"으로 잘린다.
네트워크/gh 호출 없음 - enqueue/flush는 rat_core 쪽 책임.
"""
from __future__ import annotations

try:
    import rat_core as core
except ImportError:  # pragma: no cover - 패키지 경로로 잡힐 때만
    from scripts.rationale_hub import rat_core as core

BODY_MAX = 60_000          # GitHub 본문 한도 65,536자 미만으로 여유 확보
TRUNC_MARK = "\n\n…(절단)"
RECENT_MAX = 10
WHY_SUMMARY = 120
TITLE_MAX = 180


# ---------------------------------------------------------------- primitives
def _clean(text) -> str:
    """한 문자열 값을 redact 통과시킨 뒤 돌려준다."""
    out, _ = core.redact(str(text or ""))
    return out


def _one_line(text) -> str:
    return " ".join(_clean(text).split())


def _short(text, n: int = WHY_SUMMARY) -> str:
    s = _one_line(text)
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def truncate(text: str, limit: int = BODY_MAX) -> str:
    """본문이 limit(기본 60,000자)를 넘으면 잘라 "…(절단)"을 붙인다."""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - len(TRUNC_MARK))].rstrip("\n") + TRUNC_MARK


def _finalize(text: str) -> str:
    """완성 본문에 redact를 한 번 더 통과시키고 길이를 자른다."""
    clean, _ = core.redact(text)
    return truncate(clean)


def _num(v):
    return "-" if v is None else v


# ---------------------------------------------------------------- sections
def _metrics_table(s: dict) -> str:
    g = s.get("git") or {}
    b = s.get("backups") or {}
    d = s.get("devin") or {}
    c = s.get("codex") or {}
    r = s.get("records") or {}
    gh = s.get("gh") or {}
    iq = r.get("issues") or {}
    rows = [
        "| 영역 | 지표 | 1h | 24h |",
        "|---|---|---:|---:|",
        f"| git | 커밋 | {_num(g.get('commits_1h'))} | {_num(g.get('commits_24h'))} |",
        f"| git | 이유 기록 | — | {_num(g.get('with_why_24h'))}/{_num(g.get('commits_24h'))} "
        f"(누락 {_num(g.get('why_missing_pct_24h'))}%) |",
        f"| git | note 커버리지 | — | {_num(g.get('note_coverage_pct_24h'))}% "
        f"(누적 {_num(g.get('notes_total'))}) |",
        f"| 백업 | 수 | {_num(b.get('backups_1h'))} | {_num(b.get('backups_24h'))} "
        f"(전체 {_num(b.get('backups_total'))}) |",
        f"| 백업 | 이유 누락 | — | 전체 {_num(b.get('why_missing_pct_all'))}% "
        f"/ 24h {_num(b.get('why_missing_pct_24h'))}% |",
        f"| Devin | run | {_num(d.get('runs_1h'))} | {_num(d.get('runs_24h'))} "
        f"(실행중 {_num(d.get('running_now'))}) |",
        f"| Devin | 실패/timeout | — | {_num(d.get('failed_24h'))} / {_num(d.get('timeout_24h'))} "
        f"(종료분 {_num(d.get('timeout_pct_of_finished_24h'))}%) |",
        f"| Devin | OK율·평균 | — | {_num(d.get('ok_pct_24h'))}% · {_num(d.get('avg_minutes_24h'))}분 |",
        f"| Codex | run | {_num(c.get('runs_1h'))} | {_num(c.get('runs_24h'))} "
        f"(실패 {_num(c.get('failed_24h'))}) |",
        f"| Codex | 평균·토큰 | — | {_num(c.get('avg_minutes_24h'))}분 · "
        f"in {_num(c.get('in_tokens_24h'))} / out {_num(c.get('out_tokens_24h'))} |",
        f"| 이슈 | 큐 pending/sent | — | {_num(iq.get('pending'))}/{_num(iq.get('sent'))} |",
        f"| gh | 인증 | — | {_num(gh.get('authenticated'))} ({_num(gh.get('reason'))}) |",
    ]
    return "\n".join(rows)


def _checklist(s: dict) -> list[str]:
    g = s.get("git") or {}
    b = s.get("backups") or {}
    d = s.get("devin") or {}
    c = s.get("codex") or {}
    r = s.get("records") or {}
    gh = s.get("gh") or {}
    iq = r.get("issues") or {}
    items = []
    miss = (g.get("commits_24h") or 0) - (g.get("with_why_24h") or 0)
    if miss > 0:
        items.append(f"- [ ] 커밋 이유 누락 {miss}건 ({_num(g.get('why_missing_pct_24h'))}%) — "
                     "커밋 메시지에 `이유:`/`Why:` trailer 추가")
    if (b.get("why_tag_only") or 0) > 0:
        items.append(f"- [ ] 백업 이유 tag-only {b['why_tag_only']}건 — config `_note_*`로 보강")
    if (b.get("why_missing_all") or 0) > 0:
        items.append(f"- [ ] 백업 이유 완전 누락 {b['why_missing_all']}건")
    if (d.get("timeout_24h") or 0) > 0:
        items.append(f"- [ ] Devin TIMEOUT 24h {d['timeout_24h']}건 "
                     f"(종료분의 {_num(d.get('timeout_pct_of_finished_24h'))}%) — 지시서 범위·시간 재조정")
    if (c.get("failed_24h") or 0) > 0:
        items.append(f"- [ ] Codex 실패 24h {c['failed_24h']}건 원인 분석")
    if (r.get("unsynced") or 0) > 0:
        items.append(f"- [ ] ledger 미동기화 레코드 {r['unsynced']}건 — ledger_sync 확인")
    if (iq.get("pending") or 0) > 0:
        if gh.get("authenticated"):
            items.append(f"- [ ] pending 이슈 {iq['pending']}건 — flush 대기")
        else:
            items.append(f"- [ ] gh 미인증 — 로그인 후 pending 이슈 {iq['pending']}건 발송 "
                         f"({_num(gh.get('reason'))})")
    lk = g.get("index_lock") or {}
    if lk.get("present"):
        items.append(f"- [ ] git index.lock {_num(lk.get('age_h'))}h 보존 중 — writer active 확인")
    for t in [t for t in (s.get("tasks") or []) if (t.get("fail_pct") or 0) > 0][:5]:
        items.append(f"- [ ] 예약 작업 `{_clean(t.get('name'))}` 실패율 {_num(t.get('fail_pct'))}% "
                     f"({_num(t.get('failed_runs_seen'))}/{_num(t.get('distinct_runs_seen'))})")
    return items or ["- [x] 관측된 이상 없음"]


def _record_line(rec: dict) -> str:
    rid = _clean(rec.get("id") or "?")
    ts = str(rec.get("ts") or "")[:16].replace("T", " ")
    kind = _clean(rec.get("kind") or "?")
    agent = _clean(rec.get("agent") or "unknown")
    why = _short(rec.get("why") or "") or "_(이유 미기록)_"
    inf = " (추정)" if rec.get("inferred") else ""
    return f"- `{rid}` {ts} [{kind}] {agent}{inf} — {why}"


def _records_section(records) -> list[str]:
    recs = list(records or [])
    shown = recs[-RECENT_MAX:]
    head = f"### 최근 레코드 {len(recs)}건" + (f" (최신 {len(shown)}건만 표시)" if len(recs) > len(shown) else "")
    return [head] + ([_record_line(x) for x in shown] or ["- _(없음)_"])


def _tasks_section(s: dict, limit: int = 10) -> list[str]:
    fails = [t for t in (s.get("tasks") or []) if (t.get("fail_pct") or 0) > 0][:limit]
    if not fails:
        return ["### 예약 작업", "- 실패 관측 없음"]
    L = ["### 예약 작업 실패 상위"]
    for t in fails:
        L.append(f"- `{_clean(t.get('name'))}`: {_num(t.get('failed_runs_seen'))}/{_num(t.get('distinct_runs_seen'))} "
                 f"실패 ({_num(t.get('fail_pct'))}%), 마지막 run {_clean(t.get('last_run'))} "
                 f"result={_num(t.get('last_result'))}")
    return L


# ---------------------------------------------------------------- renderers
def render_daily_issue(snapshot: dict, records: list[dict] | None = None) -> tuple[str, str, list[str]]:
    """일일 이슈 (title, body, labels). records=None이면 로컬 store에서 최근 10건을 읽는다."""
    s = snapshot or {}
    day = str(s.get("ts") or "")[:10] or "(날짜 미상)"
    title = _clean(f"[rationale] 에이전트 흔적 {day}")[:TITLE_MAX]
    if records is None:
        try:
            records = core.load_records(RECENT_MAX)
        except Exception:  # noqa: BLE001 - store 부재는 렌더링을 막지 않는다
            records = []
    L = [f"## 에이전트 흔적 일일 {day}", "",
         f"생성 시각: {_clean(s.get('ts')) or '-'} · hour={_clean(s.get('hour')) or '-'} · "
         f"브랜치 `{_clean((s.get('git') or {}).get('branch')) or '-'}`@{_clean((s.get('git') or {}).get('head')) or '-'}",
         "", "### 지표 요약", _metrics_table(s), "", "### 체크리스트", *_checklist(s),
         "", *_records_section(records), "", *_tasks_section(s)]
    return title, _finalize("\n".join(L) + "\n"), list(core.LABELS)


def render_hourly_comment(snapshot: dict, new_records: list[dict] | None = None) -> str:
    """시간별 코멘트 본문. new_records는 그 시간대에 생긴 레코드 목록."""
    s = snapshot or {}
    recs = list(new_records or [])
    shown = recs[-RECENT_MAX:]
    L = [f"### {_clean(s.get('hour')) or '-'} 시간별 업데이트 (KST {_clean(s.get('ts')) or '-'})", "",
         _metrics_table(s), "",
         f"#### 새 레코드 {len(recs)}건" + (f" (최신 {len(shown)}건만 표시)" if len(recs) > len(shown) else "")]
    L += [_record_line(x) for x in shown] or ["- _(없음)_"]
    L += ["", "#### 체크", *_checklist(s)]
    return _finalize("\n".join(L) + "\n")


def render_record_issue(record: dict) -> tuple[str, str, list[str]]:
    """레코드 한 건의 이슈 (title, body, labels). kind=backup이면 backup 라벨 추가."""
    rec = record or {}
    kind = _clean(rec.get("kind") or "record")
    labels = [lb for lb in core.LABELS if lb != "backup" or kind == "backup"]
    subj = _short(rec.get("what") or rec.get("why") or "", 60) or _clean(rec.get("id") or "?")
    title = _clean(f"[{kind}] {subj}")[:TITLE_MAX]
    L = [f"## {kind} 레코드 `{_clean(rec.get('id') or '?')}`", "",
         f"- 시각(KST): {_clean(rec.get('ts')) or '-'}",
         f"- 에이전트/세션: {_clean(rec.get('agent') or 'unknown')} / {_clean(rec.get('session') or '-')}",
         f"- 이유 출처: {_clean(rec.get('why_source')) or '-'}{' (추정)' if rec.get('inferred') else ''}"]
    if rec.get("commit"):
        L.append(f"- 커밋: `{_clean(rec['commit'])}`")
    if rec.get("backup_path"):
        L.append(f"- 백업: `{_clean(rec['backup_path'])}` (sha12 {_clean(rec.get('sha_backup') or '-')})")
    if rec.get("brief"):
        L.append(f"- 지시서: {_clean(rec['brief'])}")
    files = rec.get("files") or []
    if files:
        L.append(f"- 대상 파일({len(files)}): " + ", ".join(f"`{_clean(f)}`" for f in files[:20]))
    L += ["", "### WHY", _clean(rec.get("why")) or "_(이유 미기록)_"]
    if rec.get("what"):
        L += ["", "### WHAT", _clean(rec["what"])]
    checks = []
    if not str(rec.get("why") or "").strip():
        checks.append("- [ ] 이유 미기록 — 커밋 메시지/노트로 보강")
    if rec.get("why_source") in ("filename-tag", "none"):
        checks.append("- [ ] 이유가 추정/태그뿐 — `_note_*` 또는 명시 기록 보강")
    if rec.get("backup_path"):
        checks.append("- [ ] 백업 원본 존재·복원 가능 여부 확인")
    if rec.get("commit"):
        checks.append("- [ ] `git notes --ref rationale` 커버리지 확인")
    checks.append("- [x] ledger sync 완료" if rec.get("synced") else "- [ ] ledger sync 상태 확인")
    L += ["", "### 체크리스트", *(checks or ["- [x] 확인 항목 없음"])]
    return title, _finalize("\n".join(L) + "\n"), labels
