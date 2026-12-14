(function () {
  'use strict';

  function el(id) {
    return document.getElementById(id);
  }

  function fmtNum(val, digits) {
    if (val === null || val === undefined || val === '') return '—';
    var n = Number(val);
    return Number.isFinite(n) ? n.toFixed(digits === undefined ? 2 : digits) : '—';
  }

  function addCell(tr, value, cls) {
    var td = document.createElement('td');
    if (cls) td.className = cls;
    td.textContent = (value === null || value === undefined || value === '') ? '—' : String(value);
    tr.appendChild(td);
    return td;
  }

  function setStatusBadge(text, state) {
    var badge = el('orchEvalBadge');
    if (!badge) return;
    badge.textContent = text;
    badge.className = 'badge' + (state ? ' ' + state : '');
  }

  function renderUnavailable(reason) {
    setStatusBadge('unmeasured', 'warn');
    var empty = el('orchEvalEmpty');
    var body = el('orchEvalContent');
    if (empty) {
      empty.style.display = 'block';
      empty.textContent = '정량 평가 스냅샷 미측정 (' + (reason || 'not_found') + ') — 데이터가 없을 때 가상의 수치나 그래프를 생성하지 않습니다.';
    }
    if (body) body.style.display = 'none';
  }

  function renderComboComparison(rows) {
    var tbody = el('orchComboRows');
    if (!tbody) return;
    tbody.textContent = '';
    (Array.isArray(rows) ? rows : []).forEach(function (row) {
      var tr = document.createElement('tr');
      addCell(tr, row.label || row.comboId);
      addCell(tr, fmtNum(row.fixedScore, 2), 'mono');
      addCell(tr, fmtNum(row.adaptiveScore, 2), 'mono');
      addCell(tr, row.verifiedAcceptRatePct == null ? '—' : fmtNum(row.verifiedAcceptRatePct, 2) + '%', 'mono');
      addCell(tr, fmtNum(row.durP50Sec, 1) + 's / ' + fmtNum(row.durP90Sec, 1) + 's', 'mono');
      addCell(tr, row.reworkRatePct == null ? '—' : fmtNum(row.reworkRatePct, 2) + '%', 'mono');
      addCell(tr, row.sampleCount, 'mono');
      addCell(tr, (row.inflationDetected ? '[INFLATION] ' : '') + (row.verdict || '—'), 'mono');
      tbody.appendChild(tr);
    });
  }

  function renderWeightsAndFormula(formula, comboD) {
    var meta = el('orchFormulaMeta');
    var tbody = el('orchWeightRows');
    if (meta && formula) {
      var anti = formula.antiOscillation || {};
      meta.textContent = 'Fixed=' + (formula.fixedVersion || '—')
        + ' | Adaptive=' + (formula.adaptiveVersion || '—')
        + ' | Situation=' + (formula.situation || '—')
        + ' | Reasons=' + ((formula.weightChangeReasons || []).join(', ') || 'default')
        + ' | Guards(minN=' + (anti.minVerifiedSamples ?? '—')
        + ', alpha=' + (anti.ewmaAlpha ?? '—')
        + ', maxStep=' + (anti.maxWeightStep ?? '—') + ')';
    }
    if (!tbody) return;
    tbody.textContent = '';
    var fw = (formula && formula.fixedWeights) || {};
    var aw = (formula && formula.adaptiveWeights) || {};
    var axes = (comboD && comboD.normalizedAxes) || {};
    var keys = ['completion_quality', 'performance_efficiency', 'collaboration_harmony', 'progress_improvement', 'stability_resilience'];
    keys.forEach(function (k) {
      var tr = document.createElement('tr');
      var fVal = fw[k];
      var aVal = aw[k];
      var delta = (Number.isFinite(Number(fVal)) && Number.isFinite(Number(aVal))) ? (Number(aVal) - Number(fVal)) : null;
      addCell(tr, k, 'mono');
      addCell(tr, fmtNum(fVal, 4), 'mono');
      addCell(tr, fmtNum(aVal, 4), 'mono');
      addCell(tr, delta === null ? '—' : (delta >= 0 ? '+' : '') + delta.toFixed(4), 'mono');
      addCell(tr, axes[k] === null || axes[k] === undefined ? 'UNMEASURED (—)' : fmtNum(axes[k], 2), 'mono');
      tbody.appendChild(tr);
    });
  }

  function renderFlowAndTrend(flow, cohort, trends, observed) {
    var flowBox = el('orchFlowSummary');
    if (flowBox) {
      var stages = (flow && Array.isArray(flow.stages)) ? flow.stages.join('  →  ') : '—';
      var regimes = (flow && flow.regimeBreakdown) ? JSON.stringify(flow.regimeBreakdown) : '{}';
      var lanes = (observed && observed.byLane) || {};
      flowBox.textContent = 'Pipeline: ' + stages
        + '\nCohort: total=' + ((cohort && cohort.totalObservations) ?? '—')
        + ', train=' + ((cohort && cohort.trainCount) ?? '—')
        + ', holdout=' + ((cohort && cohort.holdoutCount) ?? '—')
        + ', uncensored=' + ((cohort && cohort.uncensoredHoldoutCount) ?? '—')
        + ', unverifiedDoneQuarantined=' + ((flow && flow.unverifiedClaimsQuarantined) ?? '—')
        + ', censoredHolds=' + ((flow && flow.censoredHoldCount) ?? '—')
        + '\n전체 실측 판정 표본 · SOL ' + ((lanes.sol62 && lanes.sol62.sampleCount) ?? '—')
        + '건 · Devin ' + ((lanes.devinFree && lanes.devinFree.sampleCount) ?? '—') + '건'
        + '\n평가 시점의 Devin 가용 슬롯 ' + ((flow && flow.admittedDevinSlots) ?? '—')
        + '\nD 조합 모의 배정 ' + regimes;
    }
    var tbody = el('orchTrendRows');
    if (!tbody) return;
    tbody.textContent = '';
    var list = Array.isArray(trends) ? trends : [];
    if (!list.length) {
      var trEmpty = document.createElement('tr');
      addCell(trEmpty, '관측된 반복 코호트 추세 표본 부족 (—)');
      trEmpty.firstChild.colSpan = 5;
      tbody.appendChild(trEmpty);
      return;
    }
    list.forEach(function (w) {
      var tr = document.createElement('tr');
      addCell(tr, w.window, 'mono');
      addCell(tr, w.sampleCount, 'mono');
      addCell(tr, w.verifiedAcceptRatePct == null ? '—' : fmtNum(w.verifiedAcceptRatePct, 2) + '%', 'mono');
      addCell(tr, fmtNum(w.durP50Sec, 1) + 's / ' + fmtNum(w.durP90Sec, 1) + 's', 'mono');
      addCell(tr, w.reworkRatePct == null ? '—' : fmtNum(w.reworkRatePct, 2) + '%', 'mono');
      tbody.appendChild(tr);
    });
  }

  function renderExperimentsAndReceipts(combos, receipts) {
    var expBody = el('orchExperimentRows');
    if (expBody) {
      expBody.textContent = '';
      (Array.isArray(combos) ? combos : []).forEach(function (c) {
        var tr = document.createElement('tr');
        addCell(tr, c.comboId, 'mono');
        addCell(tr, c.knowledgeCategory || '—', 'mono');
        addCell(tr, c.verdict || '—', 'mono');
        addCell(tr, c.recheckTrigger || '—');
        expBody.appendChild(tr);
      });
    }
    var recBox = el('orchReceiptLinks');
    if (!recBox) return;
    recBox.textContent = '';
    var rList = Array.isArray(receipts) ? receipts : [];
    if (!rList.length) {
      var p = document.createElement('p');
      p.className = 'empty';
      p.textContent = '연결된 실행 영수증이 없습니다.';
      recBox.appendChild(p);
      return;
    }
    rList.forEach(function (r) {
      var det = document.createElement('details');
      det.style.marginBottom = '6px';
      var sum = document.createElement('summary');
      sum.className = 'mono';
      sum.style.cursor = 'pointer';
      sum.style.fontSize = '12px';
      sum.textContent = '[' + (r.lane || 'agent') + '] ' + (r.runId || '—') + ' (sha256=' + (r.sha256Prefix || '—') + ')';
      det.appendChild(sum);

      var info = document.createElement('div');
      info.className = 'mono';
      info.style.fontSize = '12px';
      info.style.padding = '6px 0 4px 14px';
      var pathSpan = document.createElement('span');
      pathSpan.textContent = 'artifact=' + (r.artifactRelPath || '—') + ' · ';
      info.appendChild(pathSpan);

      if (typeof r.traceFilterUrl === 'string' && /^\/admin\/trace-snapshots\?q=[\w.-]+$/.test(r.traceFilterUrl)) {
        var link = document.createElement('a');
        link.href = r.traceFilterUrl;
        link.textContent = '원본 Trace Snapshot 조회 ↗';
        link.style.color = '#2463eb';
        link.style.textDecoration = 'underline';
        info.appendChild(link);
      }
      det.appendChild(info);
      recBox.appendChild(det);
    });
  }

  async function loadOrchestrationEval() {
    if (!el('orchestration-eval')) return;
    try {
      var res = await fetch('/api/diagnostics/rag/learning-ops/orchestration-eval', {
        credentials: 'same-origin',
        headers: { 'Accept': 'application/json' }
      });
      if (!res.ok) {
        renderUnavailable('http_' + res.status);
        return;
      }
      var data = await res.json();
      if (!data || data.available !== true) {
        renderUnavailable(data && data.reason ? data.reason : 'unavailable');
        return;
      }
      var modeRaw = String(data.evidenceMode || 'holdout-replay');
      var modeLabel = (modeRaw === 'observed') ? 'observed' : 'holdout-replay (provisional)';
      setStatusBadge(modeLabel + ' · ' + ((data.cohortSummary && data.cohortSummary.totalObservations) || 0) + ' traces', 'ok');
      var empty = el('orchEvalEmpty');
      var body = el('orchEvalContent');
      if (empty) empty.style.display = 'none';
      if (body) body.style.display = 'grid';

      var cards = data.comboScorecards || {};
      renderComboComparison(data.comboComparisonTable);
      renderWeightsAndFormula(data.activeFormula, cards.D || cards.A);
      renderFlowAndTrend(data.orchestrationFlow, data.cohortSummary, data.trendSeries, data.observedCohortEvidence);
      renderExperimentsAndReceipts(data.comboComparisonTable, data.receiptLinks);
    } catch (err) {
      renderUnavailable('fetch_error');
    }
  }

  document.addEventListener('DOMContentLoaded', function () {
    var refreshBtn = el('refreshBtn');
    if (refreshBtn) {
      refreshBtn.addEventListener('click', loadOrchestrationEval);
    }
    loadOrchestrationEval();
  });
})();
