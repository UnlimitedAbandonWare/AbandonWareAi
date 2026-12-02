"""Render escaped, script-free local HTML for synthetic observations.

Used by answer_quality_eval.py report. No active links, remote assets or scripts.
"""
from __future__ import annotations

from html import escape

from .core import canonical, digest, require


def _cell(value: object) -> str:
    return escape("— (null)" if value is None else str(value), quote=True)


def _metric_states(row: dict) -> str:
    semantic = row.get('semantic', {})
    states = [f"semantic: {semantic.get('executionStatus', 'NOT_RUN')} / {semantic.get('reasonCode', 'not_observed')}"]
    for name, metric in sorted(row.get('metrics', {}).items()):
        states.append(f"{name}: {metric.get('executionStatus', 'NOT_RUN')} / score={metric.get('score')} / "
                      f"{metric.get('reasonCode', 'not_observed')}")
    if row.get('renderObservation'):
        states.append('render observation: ' + str(row['renderObservation']))
    return '\n'.join(states)


def _filters(rows: list, cases: dict, result: dict) -> tuple[str, str, list]:
    """Use native select/:has filters with hashed CSS tokens; no executable content."""
    labels = ('Surface', 'Tag', 'Split', 'Model', 'Candidate', 'Reason', 'Judge', 'Observation')
    values = []
    for row in rows:
        case = cases.get(row.get('caseId'), {})
        model = (row.get('receipt') or {}).get('identity', {}).get('resolvedModel', 'not_observed')
        reasons = sorted({m.get('reasonCode', 'not_observed') for m in row.get('metrics', {}).values()})
        values.append([[row.get('surface', 'unknown')], case.get('tags') or ['none'],
                       [row.get('split', 'unknown')], [model], [row.get('candidateId', 'unknown')],
                       reasons or ['not_observed'], [row.get('judgeMode', result.get('judgeMode', 'not_run'))],
                       [row.get('observationLayer', result.get('observationLayer', 'data_only'))]])
    controls, rules = [], []
    for index, label in enumerate(labels):
        choices = sorted({value for fields in values for value in fields[index]})
        options = ['<option value="all">All</option>']
        for value in choices:
            token = digest(value)[:16]
            option_id = f'filter-{index}-{token}'
            options.append(f'<option id="{option_id}" value="{token}">{_cell(value)}</option>')
            rules.append(f'body:has(#{option_id}:checked) tr[data-f{index}]:not([data-f{index}~="{token}"])'
                         '{display:none}')
        controls.append(f'<label>{label} <select>{"".join(options)}</select></label>')
    attrs = [' '.join(f'data-f{index}="{" ".join(digest(v)[:16] for v in field)}"'
                      for index, field in enumerate(fields)) for fields in values]
    return '<nav aria-label="Case filters">' + ' '.join(controls) + '</nav>', ''.join(rules), attrs


def _details(row: dict, case: dict) -> str:
    values = {'Question': case.get('question'), 'Reference': case.get('reference'),
              'Contexts': case.get('retrievedContexts'), 'Permitted history': case.get('permittedHistory'),
              'Turn observation': row.get('turnObservation'), 'Objective': row.get('objective'),
              'Semantic': row.get('semantic')}
    return '<details><summary>Case evidence</summary>' + ''.join(
        f'<p>{_cell(name)}</p><pre>{_cell(canonical(value).decode("utf-8"))}</pre>'
        for name, value in values.items()) + '</details>'


def render(result: dict, summary: dict) -> str:
    """Build a readable offline report; private/unverified rows are rejected."""
    rows = result.get("rows", [])
    for row in rows:
        require(row.get("dataClass") == "synthetic_public", "report_provenance")
    cases = {case['caseId']: case for case in result.get('scoringInputs', {}).get('cases', [])}
    filters, filter_css, attributes = _filters(rows, cases, result)
    indexed = list(zip(rows, attributes))
    sections = []
    for surface in ("llm", "rag", "display"):
        selected = [(row, attrs) for row, attrs in indexed if row.get("surface") == surface]
        if not selected:
            continue
        body = "".join(f"<tr {attrs}>" + "".join(f"<td>{_cell(value)}</td>" for value in (
            row.get("caseId"), row.get("candidateId"), row.get("split"), row.get("qualityVerdict"),
            row.get("objective", {}).get("score"), row.get("semantic", {}).get("score"),
            _metric_states(row), row.get("actualOutput"))) + '<td>' + _details(row, cases.get(row.get('caseId'), {}))
            + '</td></tr>' for row, attrs in selected)
        sections.append(f'<details open><summary>{surface.upper()} ({len(selected)})</summary><table>'
                        '<thead><tr><th>Case</th><th>Candidate</th><th>Split</th><th>Verdict</th>'
                        '<th>Objective</th><th>Semantic</th><th>Execution / reason</th><th>Synthetic answer</th><th>Evidence</th></tr></thead>'
                        f'<tbody>{body}</tbody></table></details>')
    counts = " ".join(f"{_cell(key)}: {_cell(value)}" for key, value in sorted(summary.items())
                      if isinstance(value, (str, int, float)) or value is None)
    return ('<!doctype html><html lang="ko"><meta charset="utf-8">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; '
            'img-src \'none\'; connect-src \'none\'; base-uri \'none\'; form-action \'none\'">'
            '<title>합성 답변 평가</title><style>body{font:16px system-ui;margin:2rem;background:#f8fafc;color:#172033}'
            'table{border-collapse:collapse;width:100%}td,th{padding:.6rem;border:1px solid #cbd5e1;text-align:left}'
            'td{white-space:pre-wrap;overflow-wrap:anywhere}details{margin:1rem 0}summary{font-weight:bold}'
            '.notice{padding:1rem;background:#fff3cd}nav label{display:inline-block;margin:.3rem}pre{white-space:pre-wrap}'
            + filter_css + '</style>'
            f'<h1>합성 답변 평가 — {_cell(result.get("runId"))}</h1>'
            f'<p class="notice">generation=fixture · judge={_cell(result.get("judgeMode", "mock"))} · '
            f'observation={_cell(result.get("observationLayer", "data_only"))} · deviceObserved=false · calibration=UNVALIDATED</p>'
            '<p>이 수치는 고정 fixture 계산 검사입니다. 실제 Jev 품질 개선이나 실장비 검증을 뜻하지 않습니다. '
            '누락된 지표는 NOT_RUN이며 점수로 대체하지 않습니다.</p>'
            f'<p>Scored at: {_cell(result.get("createdAtUtc", "not_observed"))}</p>'
            '<details><summary>Source / dataset / rubric identity</summary><pre>'
            + _cell(canonical(result.get('identity', {})).decode('utf-8')) + '</pre></details>'
            f'<p>{counts}</p>{filters}{"".join(sections)}'
            '<details><summary>Comparison / episode stability</summary><pre>'
            + _cell(canonical({key: result[key] for key in ('pairResults', 'worstRegressions',
                'hardGateRegressions', 'episodeStability', 'coverageChange') if key in result}).decode('utf-8'))
            + '</pre></details>'
            '<details><summary>Summary</summary><pre>' + _cell(canonical(summary).decode('utf-8')) + '</pre></details></html>')


def render_browser(result: dict) -> str:
    """Show browser evidence without assigning semantic scores or device success."""
    rows = []
    for observed in result['observations']:
        require(observed.get('dataClass') == 'synthetic_public', 'report_provenance')
        rows.append({'caseId': observed['caseId'], 'candidateId': observed['candidateId'],
                     'surface': 'display', 'split': 'fixture', 'dataClass': 'synthetic_public',
                     'actualOutput': observed['finalViewport'], 'qualityVerdict': observed['verdict']['status'],
                     'objective': {'score': None}, 'semantic': {'score': None, 'executionStatus': 'NOT_RUN',
                                                              'reasonCode': 'browser_only_no_semantic_judge'},
                     'renderObservation': observed['verdict'], 'metrics': {}})
    summary = {'observations': len(rows), 'renderPass': sum(row['qualityVerdict'] == 'PASS' for row in rows),
               'renderFail': sum(row['qualityVerdict'] == 'FAIL' for row in rows),
               'expectationMatches': sum(o.get('expectationMatched') is True for o in result['observations'])}
    return render({'runId': result['runId'], 'judgeMode': 'not_run', 'observationLayer': 'browser_render',
                   'identity': {'renderer': result.get('rendererAssets'), 'runnerHash': result.get('runnerHash')},
                   'rows': rows}, summary)
