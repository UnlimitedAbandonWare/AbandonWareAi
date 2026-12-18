package com.example.lms.service.trace;

import java.util.List;

import com.example.lms.trace.SafeRedactor;
import com.example.lms.trace.attribution.TraceAblationAttributionResult;

final class TraceHtmlAblationAttributionCalloutRenderer {

    private TraceHtmlAblationAttributionCalloutRenderer() {
    }

    static String renderSummary(java.util.Map<String, Object> summary) {
        String unavailable = unavailableState(summary.get("taa.outcome"));
        if (unavailable != null) return unavailable;
        if (!(summary.get("taa.version") instanceof String version)
                || !(summary.get("taa.outcome") instanceof String outcome)
                || !(summary.get("taa.outcome.risk") instanceof Number risk)
                || !Double.isFinite(risk.doubleValue()) || risk.doubleValue() < 0 || risk.doubleValue() > 1) {
            return stateNotice("NOT_OBSERVED · 저장된 기여분해 요약 없음");
        }
        return "<div class=\"trace-ablation-summary trace-ablation-saved\"><strong>Trace-Ablation Attribution</strong>"
                + "<div>outcome=" + escape(safeDisplay(outcome, 160))
                + " / risk=" + String.format(java.util.Locale.ROOT, "%.3f", risk.doubleValue())
                + " / v=" + escape(safeDisplay(version, 120)) + "</div>"
                + "<p>상세 trace 만료/요약만 복원: 저장된 관측 근거의 휴리스틱 위험·기여도입니다. "
                + "원인 확률이나 실제 재실행으로 측정한 품질 향상률이 아닙니다.</p>"
                + "<div>top=" + escape(safeDisplay(String.valueOf(summary.getOrDefault("taa.topContributor.id", "NOT_OBSERVED")), 80))
                + " / group=" + escape(safeDisplay(String.valueOf(summary.getOrDefault("taa.topContributor.group", "NOT_OBSERVED")), 80))
                + "</div></div>";
    }

    static String render(TraceAblationAttributionResult result) {
        if (result == null) {
            return "";
        }
        String unavailable = unavailableState(result.outcome());
        if (unavailable != null) return unavailable;
        if (result.contributors().isEmpty()) {
            return "";
        }

        StringBuilder sb = new StringBuilder();
        sb.append(
                "<div class=\"trace-ablation\" style=\"margin:8px 0 10px 0; padding:10px 12px; border-left:4px solid #4a90e2; background:#f7fbff; border-radius:6px;\">");
        sb.append("<div style=\"font-weight:700; margin-bottom:4px;\">Trace-Ablation Attribution</div>");
        sb.append("<div style=\"font-size:12px; color:#555; margin-bottom:8px;\">");
        sb.append("outcome=").append(escape(safeDisplay(result.outcome(), 160)));
        sb.append(" / risk=").append(String.format(java.util.Locale.ROOT, "%.3f", result.outcomeRisk()));
        sb.append(" / v=").append(escape(safeDisplay(result.version(), 120)));
        sb.append("</div>");

        sb.append("<p class=\"small text-muted\">관측 근거로 계산한 휴리스틱 위험·기여도입니다. ")
                .append("표시된 비율은 원인 확률이나 실제 재실행으로 측정한 품질 향상률이 아닙니다.</p>");
        int limit = Math.min(6, result.contributors().size());
        double displayedShare = result.contributors().subList(0, limit).stream()
                .mapToDouble(TraceAblationAttributionResult.Contributor::contribution)
                .sum();
        sb.append("<p class=\"trace-ablation-share small text-muted\">전체 기여도 중 화면에 표시된 ")
                .append(limit).append("개 합계 (반올림): ")
                .append(String.format(java.util.Locale.ROOT, "%.1f%%", displayedShare * 100)).append("</p>");
        sb.append("<div style=\"font-size:13px;\">");
        sb.append("<details class=\"trace-ablation-contributors\" open><summary style=\"cursor:pointer;\"><b>Top contributors</b></summary>");
        sb.append("<ol style=\"margin:8px 0 0 18px; padding:0;\">");

        for (int i = 0; i < limit; i++) {
            appendContributor(sb, result.contributors().get(i));
        }
        sb.append("</ol></details>");

        appendBeams(sb, result.beams());

        sb.append("</div></div>");
        return sb.toString();
    }

    private static String unavailableState(Object outcome) {
        if ("NO_TRACE".equals(outcome)) {
            return stateNotice("NO_TRACE · 분석에 필요한 트레이스 없음");
        }
        if ("ERROR".equals(outcome)) {
            return stateNotice("ERROR · 트레이스 기여도 계산 실패");
        }
        if ("NO_CANDIDATES".equals(outcome)) {
            return stateNotice("NO_CANDIDATES · 기여도를 계산할 관측 항목 없음");
        }
        return null;
    }

    private static String stateNotice(String message) {
        return "<div class=\"trace-ablation-summary trace-ablation-status\"><strong>Trace-Ablation Attribution</strong><p>"
                + escape(message) + "</p></div>";
    }

    private static void appendContributor(StringBuilder sb, TraceAblationAttributionResult.Contributor contributor) {
        if (contributor == null) {
            return;
        }
        int pct = (int) Math.round(contributor.contribution() * 100.0);
        sb.append("<li style=\"margin:6px 0;\">");
        sb.append("<details>");
        sb.append("<summary style=\"cursor:pointer;\">");
        sb.append("<span style=\"display:inline-block; min-width:42px; font-weight:700;\">").append(pct)
                .append("%</span>");
        sb.append("<span style=\"color:#666;\">[").append(escape(safeDisplay(contributor.group(), 120)))
                .append("]</span> ");
        sb.append(escape(safeDisplay(contributor.title(), 240)));
        sb.append("</summary>");

        if (contributor.evidence() != null && !contributor.evidence().isEmpty()) {
            sb.append("<div style=\"margin-top:6px;\"><b>evidence</b>");
            sb.append(renderSimpleList(contributor.evidence()));
            sb.append("</div>");
        }
        if (contributor.recommendations() != null && !contributor.recommendations().isEmpty()) {
            sb.append("<div style=\"margin-top:6px;\"><b>fix hints</b>");
            sb.append(renderSimpleList(contributor.recommendations()));
            sb.append("</div>");
        }
        sb.append("</details>");
        sb.append("</li>");
    }

    private static void appendBeams(StringBuilder sb, List<TraceAblationAttributionResult.Beam> beams) {
        if (beams == null || beams.isEmpty()) {
            return;
        }
        sb.append("<details style=\"margin-top:10px;\">");
        sb.append("<summary style=\"cursor:pointer;\"><b>Self-Ask beams</b></summary>");
        sb.append(
                "<div style=\"margin-top:6px; font-size:12px; color:#666;\">beam search over evidence-weighted hypotheses</div>");
        int limit = Math.min(2, beams.size());
        for (int i = 0; i < limit; i++) {
            appendBeam(sb, i, beams.get(i));
        }
        sb.append("</details>");
    }

    private static void appendBeam(StringBuilder sb, int index, TraceAblationAttributionResult.Beam beam) {
        if (beam == null) {
            return;
        }
        sb.append(
                "<div style=\"margin-top:8px; padding:8px; border:1px solid #e6eef8; border-radius:6px; background:#fff;\">");
        sb.append("<div style=\"font-weight:700;\">beam #").append(index + 1).append("</div>");
        sb.append("<div style=\"font-size:12px; color:#666;\">score=").append(beam.score())
                .append(", weight=").append(beam.weight()).append("</div>");
        if (beam.steps() != null && !beam.steps().isEmpty()) {
            sb.append("<ul style=\"margin:8px 0 0 18px;\">");
            for (TraceAblationAttributionResult.QaStep step : beam.steps()) {
                appendQaStep(sb, step);
            }
            sb.append("</ul>");
        }
        sb.append("</div>");
    }

    private static void appendQaStep(StringBuilder sb, TraceAblationAttributionResult.QaStep step) {
        if (step == null) {
            return;
        }
        String explanation = fixedBeamExplanation(step.question());
        String question = explanation == null ? safeDiagnostic("selfAsk.question", step.question()) : step.question();
        String answer = explanation == null ? safeDiagnostic("selfAsk.answer", step.answer()) : explanation;
        sb.append("<li>");
        sb.append("<b>Q</b> ").append(escape(question)).append("<br/>");
        sb.append("<b>A</b> ").append(escape(answer));
        sb.append("</li>");
    }

    // These question labels are authored by TraceAblationAttributionService.
    // Render fixed explanations because the original answers may interpolate trace values.
    private static String fixedBeamExplanation(String question) {
        if (question == null) return null;
        return switch (question) {
            case "왜 web이 failsoft로 떨어졌나?" -> "검색 결과 부족에 따른 완화 경로의 사용 흔적이 관측됐습니다.";
            case "왜 Brave 결과가 skip 되었나?", "Tavily result await was skipped", "SerpApi result await was skipped"
                    -> "해당 제공자의 결과를 기다리지 않은 기록이 있습니다.";
            case "왜 keywordSelection이 fallback_blank가 되었나?" -> "키워드 선택 응답이 비어 대체 키워드를 사용한 흔적이 있습니다.";
            case "왜 queryTransformer가 차단되었나?" -> "질의 변환 단계 차단 기록이 있습니다.";
            case "왜 COMPRESSION 모드가 되었나?" -> "실행 상태의 이상 신호에 따라 압축 모드가 선택된 기록이 있습니다.";
            case "왜 guard가 escalation 했나?" -> "응답 검증 단계의 상향 처리 신호가 기록됐습니다.";
            case "왜 vector 결과가 노이즈인가?" -> "벡터 검색 후보에서 확인되지 않은 항목의 비중이 높게 관측됐습니다.";
            case "왜 web 증거 다양성이 낮나?" -> "상위 웹 검색 결과가 일부 도메인이나 문서 유형에 집중됐습니다.";
            default -> null;
        };
    }

    private static String renderSimpleList(List<String> items) {
        if (items == null || items.isEmpty()) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        sb.append("<ul style=\"margin:6px 0 0 18px; padding:0;\">");
        int limit = Math.min(8, items.size());
        for (int i = 0; i < limit; i++) {
            String item = items.get(i);
            if (item == null || item.isBlank()) {
                continue;
            }
            sb.append("<li>").append(escape(safeDiagnostic("traceAblation.listItem", item))).append("</li>");
        }
        if (items.size() > limit) {
            sb.append("<li>(").append(items.size() - limit).append(" more)</li>");
        }
        sb.append("</ul>");
        return sb.toString();
    }

    private static String safeDiagnostic(String key, Object value) {
        Object safe = SafeRedactor.diagnosticValue(key, value, 800);
        return safeValue(safe);
    }

    private static String safeDisplay(String value, int maxLength) {
        return SafeRedactor.safeMessage(value, maxLength);
    }

    private static String safeValue(Object value) {
        if (value == null) {
            return "null";
        }
        String s = String.valueOf(value).replace("\n", " ").trim();
        return s.length() > 800 ? s.substring(0, 800) + "..." : s;
    }

    private static String escape(String s) {
        return s == null ? "" : s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
    }
}
