package com.example.lms.service.trace;

import com.example.lms.search.TraceStore;
import com.example.lms.trace.SafeRedactor;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

final class TraceHtmlOrchestrationModeCalloutRenderer {
    static final List<String> MODE_KEYS = List.of("orch.mode", "orch.modeLabel");

    static boolean isObservedMode(Object value) {
        return value instanceof String mode && List.of("NORMAL", "BYPASS", "STRIKE", "COMPRESSION").contains(mode);
    }

    private TraceHtmlOrchestrationModeCalloutRenderer() {
    }

    static String render(Map<String, Object> extraMeta) {
        if (extraMeta == null || extraMeta.isEmpty()) {
            return "";
        }

        String mode = observedMode(extraMeta);

        boolean strike = truthy(extraMeta.get("orch.strike"));
        boolean bypass = truthy(extraMeta.get("orch.bypass"));
        boolean compression = truthy(extraMeta.get("orch.compression"));
        boolean auxDown = truthy(extraMeta.get("orch.auxLlmDown"));
        boolean webRateLimited = truthy(extraMeta.get("orch.webRateLimited"));

        String reason = firstNonBlank(getString(extraMeta, "orch.reason"), getString(extraMeta, "bypassReason"));
        if (!isNonBlank(reason)) {
            Object reasonsObj = extraMeta.get("orch.reasons");
            if (reasonsObj instanceof java.util.Collection<?> col) {
                List<String> parts = new ArrayList<>();
                for (Object o : col) {
                    if (o == null) {
                        continue;
                    }
                    String s = String.valueOf(o).trim();
                    if (!s.isBlank()) {
                        parts.add(s);
                    }
                }
                if (!parts.isEmpty()) {
                    reason = String.join(", ", parts);
                }
            }
        }
        if (!isNonBlank(reason)) {
            reason = inferredRelaxedModeReason(extraMeta);
        }

        String accent = "#4a90e2";
        String stateClass = "";
        if (strike) {
            accent = "#d33";
            stateClass = " trace-orch-strike";
        } else if (bypass) {
            accent = "#f90";
            stateClass = " trace-orch-bypass";
        } else if (compression) {
            accent = "#c90";
            stateClass = " trace-orch-compression";
        }

        StringBuilder sb = new StringBuilder();
        sb.append(
                "<div class='trace-orch-callout").append(stateClass)
                .append("' style='margin:10px 0;padding:10px;border:1px solid #ddd;border-left:6px solid ")
                .append(accent)
                .append(";background:#fafafa;'>");
        sb.append("<div><b>Mode</b>: ").append(isNonBlank(mode) ? escape(mode) : "미관측").append("</div>");
        sb.append("<div style='margin-top:4px;font-size:12px;opacity:0.9;'>")
                .append("STRIKE=").append(strike)
                .append(", COMPRESSION=").append(compression)
                .append(", BYPASS=").append(bypass)
                .append(", webRateLimited=").append(webRateLimited)
                .append(", auxDown=").append(auxDown)
                .append("</div>");

        if (isNonBlank(reason)) {
            sb.append("<div style='margin-top:6px;'><b>Why</b>: ")
                    .append(escape(SafeRedactor.traceLabelOrFallback(reason, "reason")))
                    .append("</div>");
        }

        Integer thumbHits = toInt(extraMeta.get("uaw.thumb.recall.hits"));
        if (thumbHits != null && thumbHits > 0) {
            String entities = getString(extraMeta, "uaw.thumb.recall.entities");
            sb.append("<div style='margin-top:6px;'><b>UAW Thumbnail</b>: recall hits=")
                    .append(thumbHits);
            if (isNonBlank(entities)) {
                sb.append(" (").append(escape(SafeRedactor.safeMessage(entities, 240))).append(")");
            }
            sb.append("</div>");
        }

        String z = extremeZSummary(extraMeta);
        if (!z.isEmpty()) {
            sb.append("<div class='trace-extremez'><b>ExtremeZ observations</b>: ")
                    .append(escape(z));
            for (String[] field : new String[][] {
                    {"Z declared", "extremeZ.activated"},
                    {"trigger plan", "extremez.trigger.plan.primaryMode"},
                    {"handler skipped", "extremez.execute.skipped"},
                    {"handler reason", "extremez.execute.reason"},
                    {"handler raw", "extremez.execute.rawCount"},
                    {"handler output", "extremez.execute.refinedCount"},
                    {"handler returned", "extremeZ.outCount"},
                    {"AOP document growth", "extremez.activated"},
                    {"AOP skip", "extremez.skipReason"},
                    {"AOP reason", "extremez.activation.reason"},
                    {"AOP base", "extremez.base.count"},
                    {"AOP extra", "extremez.extra.count"},
                    {"AOP merged", "extremez.merged.count"}}) {
                if (!(extraMeta.get("extremez.aop.observation") instanceof Map<?, ?>)
                        || !field[0].startsWith("AOP ")) {
                    appendObservation(sb, field[0], extraMeta, field[1]);
                }
            }
            if (extraMeta.get("extremez.aop.observation") instanceof Map<?, ?> observation) {
                for (String[] field : new String[][] {
                        {"AOP sequential branches attempted", "branchesAttempted"},
                        {"AOP branches completed", "branchesCompleted"},
                        {"AOP branches failed", "branchesFailed"},
                        {"AOP fetch elapsed (ms)", "fetchElapsedMs"},
                        {"AOP fetch deadline reached", "deadlineReached"},
                        {"AOP RRF applied", "rrfApplied"},
                        {"AOP document growth", "documentGrowth"},
                        {"AOP skip", "skipReason"}, {"AOP base", "baseCount"},
                        {"AOP extra", "extraCount"}, {"AOP merged", "mergedCount"}}) {
                    appendObservation(sb, field[0], observation, field[1]);
                }
            }
            sb.append("<p>계획·trigger·handler 완료·AOP 문서 증가는 별도 관측입니다. ")
                    .append("서로 다른 producer의 값으로 실행 여부나 마지막 호출 순서를 추정하지 않습니다.</p></div>");
        }
        sb.append("</div>");
        return sb.toString();
    }

    static String observedMode(Map<String, Object> meta) {
        for (String key : MODE_KEYS) {
            Object value = meta.get(key);
            if (isObservedMode(value)) return (String) value;
        }
        return "";
    }

    static String extremeZSummary(Map<String, Object> meta) {
        if (meta == null || (!"EXTREMEZ".equals(meta.get("routing.executionPlan.primaryMode"))
                && meta.keySet().stream().noneMatch(k -> k != null && (k.startsWith("extremez.") || k.startsWith("extremeZ."))))) {
            return "";
        }
        String lower = observed(meta, "extremez.trigger.activate");
        String camel = observed(meta, "extremeZ.trigger.activated");
        String trigger = !"NOT_OBSERVED".equals(lower) && !"NOT_OBSERVED".equals(camel) && !lower.equals(camel)
                ? "UNKNOWN(alias_conflict)" : "NOT_OBSERVED".equals(lower) ? camel : lower;
        return "Z plan=" + observed(meta, "routing.executionPlan.primaryMode")
                + " / trigger=" + trigger + " / execute=" + observed(meta, "extremez.execute.activated");
    }

    private static void appendObservation(StringBuilder sb, String label, Map<?, ?> meta, String key) {
        sb.append("<div>").append(label).append('=').append(escape(observed(meta, key))).append("</div>");
    }

    private static String observed(Map<?, ?> meta, String key) {
        Object value = meta.get(key);
        if (value instanceof Boolean b) return b.toString();
        if (value instanceof Byte || value instanceof Short || value instanceof Integer || value instanceof Long) {
            long count = ((Number) value).longValue();
            if (count >= 0 && count <= 1_000_000) return Long.toString(count);
        }
        if (value instanceof String label && label.matches("[A-Za-z0-9_.:-]{1,80}")
                && label.equals(SafeRedactor.traceLabel(label))) return label;
        return "NOT_OBSERVED";
    }

    private static boolean truthy(Object v) {
        if (v instanceof Boolean b) {
            return b;
        }
        if (v == null) {
            return false;
        }
        String s = String.valueOf(v).trim();
        return "true".equalsIgnoreCase(s) || "1".equals(s) || "yes".equalsIgnoreCase(s);
    }

    private static Integer toInt(Object v) {
        if (v instanceof Number n) {
            double numeric = n.doubleValue();
            if (Double.isFinite(numeric)) {
                return n.intValue();
            }
            TraceStore.put("traceHtml.orchestrationMode.suppressed.toInt", true);
            TraceStore.put("traceHtml.orchestrationMode.suppressed.toInt.errorType", "invalid_number");
            return null;
        }
        if (v == null) {
            return null;
        }
        try {
            return Integer.parseInt(String.valueOf(v).trim());
        } catch (NumberFormatException e) {
            TraceStore.put("traceHtml.orchestrationMode.suppressed.toInt", true);
            TraceStore.put("traceHtml.orchestrationMode.suppressed.toInt.errorType", "invalid_number");
            return null;
        }
    }

    private static String inferredRelaxedModeReason(Map<String, Object> extraMeta) {
        List<String> filters = new ArrayList<>();
        if (truthy(extraMeta.get("vector.scopeFilter.relaxed"))) {
            filters.add("scope_filter");
        }
        if (truthy(extraMeta.get("vector.docTypeFilter.relaxed"))) {
            filters.add("doc_type_filter");
        }
        if (!filters.isEmpty()) {
            return "vector_filter_relaxed." + String.join(".", filters);
        }

        String marker = firstNonBlank(
                getString(extraMeta, "orch.mode"),
                getString(extraMeta, "orch.modeLabel"),
                getString(extraMeta, "plan.id"));
        if (isRelaxedModeMarker(marker)) {
            return "relaxed_mode_policy";
        }
        return "";
    }

    private static boolean isRelaxedModeMarker(String marker) {
        if (!isNonBlank(marker)) {
            return false;
        }
        String normalized = marker.trim().toLowerCase(java.util.Locale.ROOT);
        return normalized.contains("rulebreak")
                || normalized.contains("zero_break")
                || normalized.contains("zero-break")
                || normalized.contains("fullscale");
    }

    private static String getString(Map<String, Object> meta, String key) {
        Object v = meta == null ? null : meta.get(key);
        return v == null ? "" : String.valueOf(v);
    }

    private static boolean isNonBlank(String s) {
        return s != null && !s.isBlank() && !"null".equalsIgnoreCase(s.trim());
    }

    private static String firstNonBlank(String... ss) {
        if (ss == null) {
            return "";
        }
        for (String s : ss) {
            if (isNonBlank(s)) {
                return s;
            }
        }
        return "";
    }

    private static String escape(String s) {
        return (s == null ? "" : s)
                .replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;");
    }
}
