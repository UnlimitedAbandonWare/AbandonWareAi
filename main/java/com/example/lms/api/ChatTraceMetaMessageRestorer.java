package com.example.lms.api;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.trace.SafeRedactor;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.nio.charset.StandardCharsets;
import java.time.LocalDateTime;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import com.example.lms.dto.RagEvidenceMetadata;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.core.type.TypeReference;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.regex.Pattern;

final class ChatTraceMetaMessageRestorer {

    private static final Logger log = LoggerFactory.getLogger(ChatTraceMetaMessageRestorer.class);
    private static final String TRACE_META_PREFIX = "?TRACE?";
    private static final String TRACE_META_PREFIX_B64 = "?TRACE64?";
    private static final String LEGACY_TRACE_META_PREFIX = "\u2394TRACE\u2394";
    private static final String LEGACY_TRACE_META_PREFIX_B64 = "\u2394TRACE64\u2394";
    private static final String TRACE_SNAPSHOT_META_PREFIX = "?TRACESNAP?";
    private static final int MAX_TRACE_META_B64_CHARS = 64_000;
    private static final String DURABLE_ENVELOPE_VERSION_V1 = "v1";
    private static final String DURABLE_ENVELOPE_VERSION_V2 = "v2";
    private static final String DURABLE_ENVELOPE_VERSION_V3 = "v3";
    static final String DURABLE_ENVELOPE_VERSION_V4 = "v4";
    static final int MAX_DETAIL_BYTES = 8_192;
    static final int MAX_EXECUTION_ENVELOPE_BYTES = 20_000;
    private static final int MAX_DETAIL_FIELDS = 96;
    private static final int MAX_PUBLIC_EVIDENCE_BYTES = 4_096;
    private static final int MAX_PUBLIC_EVIDENCE_ROWS = 16;
    // Two typed hops of four origins are bounded by 2,600 serialized bytes per row.
    private static final int MAX_WITNESS_BYTES = MAX_PUBLIC_EVIDENCE_ROWS * 2_600;
    private static final ObjectMapper EVIDENCE_MAPPER = new ObjectMapper();

    static String encodePublicEvidence(List<RagEvidenceMetadata> evidence) {
        if (evidence == null) return null;
        try {
            byte[] bytes = EVIDENCE_MAPPER.writeValueAsBytes(evidence);
            String encoded = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
            return decodePublicEvidence(encoded) == null ? null : encoded;
        } catch (Exception invalid) { return null; }
    }

    private static List<RagEvidenceMetadata> decodePublicEvidence(String encoded) {
        var decoded = readPublicEvidence(encoded);
        return decoded == null ? null : decoded.rows();
    }

    static int publicEvidenceWitnessOverhead(String encoded) {
        var decoded = readPublicEvidence(encoded);
        return decoded == null ? 0 : decoded.witnessOverhead();
    }

    private record DecodedEvidence(List<RagEvidenceMetadata> rows, int witnessOverhead) {}

    private static DecodedEvidence readPublicEvidence(String encoded) {
        if (encoded == null || encoded.length() > base64Size(MAX_PUBLIC_EVIDENCE_BYTES + MAX_WITNESS_BYTES)
                || !encoded.matches("[A-Za-z0-9_-]+")) return null;
        try {
            byte[] bytes = Base64.getUrlDecoder().decode(encoded);
            if (bytes.length > MAX_PUBLIC_EVIDENCE_BYTES + MAX_WITNESS_BYTES) return null;
            List<RagEvidenceMetadata> evidence = EVIDENCE_MAPPER.readValue(bytes, new TypeReference<>() {});
            if (evidence == null || evidence.size() > MAX_PUBLIC_EVIDENCE_ROWS) return null;
            Set<String> markers = new java.util.HashSet<>();
            for (var item : evidence) {
                if (item == null || item.marker() == null || !item.marker().matches("[A-Z]\\d{1,6}")
                        || !markers.add(item.marker()) || item.kind() == null
                        || (item.source() == null && item.attachment() == null && item.filePath() == null)) return null;
            }
            if (evidence.stream().allMatch(item -> item.graphEdgeWitnesses().isEmpty())) {
                return bytes.length <= MAX_PUBLIC_EVIDENCE_BYTES ? new DecodedEvidence(List.copyOf(evidence), 0) : null;
            }
            int full = EVIDENCE_MAPPER.writeValueAsBytes(evidence).length;
            int baseline = EVIDENCE_MAPPER.writeValueAsBytes(evidence.stream()
                    .map(RagEvidenceMetadata::withoutGraphEdgeWitnesses).toList()).length;
            int witnessBytes = full - baseline;
            if (witnessBytes < 0 || witnessBytes > MAX_WITNESS_BYTES || baseline > MAX_PUBLIC_EVIDENCE_BYTES
                    || bytes.length - witnessBytes > MAX_PUBLIC_EVIDENCE_BYTES) return null;
            return new DecodedEvidence(List.copyOf(evidence), base64Size(full) - base64Size(baseline));
        } catch (Exception invalid) { return null; }
    }

    private static int base64Size(int bytes) {
        return (bytes * 4 + 2) / 3;
    }
    private static final Set<String> DETAIL_FLAGS = Set.of(
            "queryTransformer.bypassed", "qtx.stagePolicy.enabled", "qtx.stagePolicy.clamped",
            "qtx.suppressed.minLiveBudget", "qtx.timeoutMs.cappedByMinLiveBudget",
            "keywordSelection.cacheSeeded", "keywordSelection.noiseEscape",
            "keywordSelection.qtxGate.softAllow.used", "keywordSelection.qtxGate.softAllow.oneShotAttempted",
            "embed.normalizeApplied", "embed.matryoshka.sliced", "embed.failover.used",
            "vector.fp.bypassed", "vector.federated.timeout",
            "orch.strike", "orch.compression", "orch.bypass", "orch.auxDegraded", "orch.auxHardDown",
            "orch.webRateLimited", "orch.auxLlmDown", "orch.highRisk",
            "prompt.historyRendered", "prompt.lastAssistantRendered", "prompt.memoryPresent",
            "prompt.agentDebugEvidence.chatHarmony.applied", "prompt.builder.required.enforced",
            "prompt.context.refiner.activated", "prompt.context.refiner.failSoft", "prompt.learningDegraded",
            "llm.output.blank", "attachment.bind.attempted", "attachment.bind.applied",
            "rag.evidence.promotion.evidenceGatePassed", "rag.evidence.promotion.citationGateMinPassed",
            "finalAnswer.releaseAllowed", "finalAnswer.evidenceScopeBound", "executionMode.expanded",
            "ablation.finalized", "extremeZ.activated", "extremez.trigger.activate", "extremeZ.trigger.activated",
            "extremez.execute.activated", "extremez.execute.skipped", "extremez.activated");
    private static final Set<String> DETAIL_COUNTS = Set.of(
            "queryTransformer.bypassed.queryLength", "qtx.minLiveBudgetMs",
            "qtx.timeoutMs.before", "qtx.timeoutMs.after", "qtx.constraints.rejectedCount",
            "keywordSelection.maxMust", "keywordSelection.fallback.must.count",
            "keywordSelection.fallback.should.count", "keywordSelection.fallback.mustLimit",
            "embed.actualDim", "embed.sourceDim", "embed.targetDim", "embed.providerActualDim",
            "vector.fp.dropped", "vector.fp.wantLength",
            "prompt.webCount", "prompt.ragCount", "prompt.localDocsCount", "prompt.citableEvidenceCount",
            "prompt.memoryLen", "prompt.context.composer.input.ragCount", "prompt.localDocsRenderedCount",
            "prompt.ctx.len", "prompt.instr.len", "llm.call.approxInputTokens",
            "llm.output.contentLength", "memory.session.tokenEstimate", "fallbackCount",
            "attachment.bind.count", "attachment.sessionFilter.allowedCount",
            "rag.evidence.promotion.candidateCount", "rag.evidence.promotion.citableLocatorCount",
            "rag.evidence.promotion.promotedCount", "executionMode.queryCount", "executionMode.httpAttempts",
            "taa.candidate.count", "taa.beam.count", "extremez.execute.rawCount", "extremez.execute.refinedCount",
            "extremeZ.outCount", "extremez.base.count", "extremez.extra.count", "extremez.merged.count");
    private static final Set<String> DETAIL_NUMBERS = Set.of("prompt.context.refiner.phi", "orch.irregularity",
            "taa.outcome.risk", "ablation.score.final");
    private static final Set<String> DETAIL_LABELS = Set.of(
            "queryTransformer.reason", "qtx.bypass.reason", "qtx.constraints.reason",
            "keywordSelection.mode", "keywordSelection.reason", "keywordSelection.cacheSeeded.reason",
            "keywordSelection.fallback.intent", "embed.sliceMethod", "embed.sliceReason",
            "embed.failover.stage", "vector.fp.blockedReason", "vector.federated.cancelMode",
            "orch.mode", "orch.reason", "llm.output.doneReason", "llm.route",
            "observedProvider", "routeId", "fallbackReason", "observedReason",
            "attachment.bind.reason", "rag.evidence.promotion.disabledReason",
            "finalAnswer.releaseReason", "finalAnswer.evidenceReleaseState", "finalAnswer.retrievalExecution",
            "executionMode.requested", "executionMode.effective", "executionMode.reason",
            "taa.version", "taa.outcome", "taa.topContributor.id", "taa.topContributor.group",
            "routing.executionPlan.primaryMode", "extremez.trigger.plan.primaryMode", "extremez.execute.reason",
            "extremez.skipReason", "extremez.activation.reason");
    private static final int MAX_DURABLE_PROJECTION_BYTES = 2_048;
    // Reserve the bounded summary before optional detail can exhaust the existing 80-field cap.
    private static final Set<String> DETAIL_SUMMARY_PRIORITY = Set.of(
            "taa.version", "taa.outcome", "taa.outcome.risk", "taa.topContributor.id", "taa.topContributor.group",
            "taa.candidate.count", "taa.beam.count", "ablation.finalized", "ablation.score.final",
            "routing.executionPlan.primaryMode", "extremeZ.activated", "extremez.trigger.activate",
            "extremeZ.trigger.activated", "extremez.trigger.plan.primaryMode", "extremez.execute.activated",
            "extremez.execute.skipped", "extremez.execute.reason", "extremez.execute.rawCount",
            "extremez.execute.refinedCount", "extremeZ.outCount", "extremez.activated", "extremez.skipReason",
            "extremez.activation.reason", "extremez.base.count", "extremez.extra.count", "extremez.merged.count",
            "observedModel", "observedProvider", "observedReason", "routeId", "fallbackCount", "fallbackReason",
            "finalAnswer.releaseAllowed", "finalAnswer.releaseReason", "finalAnswer.evidenceReleaseState",
            "prompt.citableEvidenceCount", "orch.mode");
    private static final int MAX_DURABLE_PROJECTION_FIELDS = 16;
    private static final Pattern SAFE_LABEL = Pattern.compile("[A-Za-z0-9_.:-]{1,80}");
    private static final Pattern SAFE_HASH = Pattern.compile("hash:[0-9a-f]{12}");
    private static final Set<String> LABEL_FIELDS = Set.of(
            "reason",
            "method",
            "uiTraceHtmlKind",
            "harmonyDecision",
            "harmonyReason",
            "traceMemoryStage",
            "traceMemoryReason");
    private static final Set<String> COUNT_FIELDS = Set.of(
            "traceEntryCount",
            "uiTraceHtmlLength");
    private static final Set<String> BOOLEAN_FIELDS = Set.of("hasMlBreadcrumbs");

    private ChatTraceMetaMessageRestorer() {
    }

    static Optional<ChatApiController.MessageDto> restore(
            Long turnId,
            String content,
            LocalDateTime timestamp,
            boolean exposeTrace) {
        if (content == null || !exposeTrace) {
            return Optional.empty();
        }
        if (content.startsWith(TRACE_SNAPSHOT_META_PREFIX)) {
            Optional<SnapshotPointer> pointer = parseSnapshotPointer(content, turnId);
            if (pointer.isEmpty()) {
                return Optional.empty();
            }
            return Optional.of(new ChatApiController.MessageDto(
                    turnId,
                    "system",
                    traceSnapshotCard(pointer.get().snapshotId(), pointer.get().projection()),
                    timestamp));
        }
        String html = legacyTraceHtml(content);
        return html == null ? Optional.empty() : Optional.of(new ChatApiController.MessageDto(turnId, "system",
                "traceHtml=" + SafeRedactor.diagnosticText("traceHtml", html, 12000), timestamp));
    }

    static boolean hasLegacyTrace(String content) {
        return legacyTraceHtml(content) != null;
    }

    private static String legacyTraceHtml(String content) {
        if (content == null) return null;
        int prefixLength = 0;
        boolean base64 = false;
        for (String prefix : List.of(TRACE_META_PREFIX, LEGACY_TRACE_META_PREFIX,
                TRACE_META_PREFIX_B64, LEGACY_TRACE_META_PREFIX_B64)) {
            if (content.startsWith(prefix)) {
                prefixLength = prefix.length();
                base64 = prefix.equals(TRACE_META_PREFIX_B64) || prefix.equals(LEGACY_TRACE_META_PREFIX_B64);
                break;
            }
        }
        if (prefixLength == 0 || content.length() > prefixLength + MAX_TRACE_META_B64_CHARS) return null;
        try {
            String payload = content.substring(prefixLength).strip();
            String html = base64 ? StandardCharsets.UTF_8.newDecoder()
                    .decode(java.nio.ByteBuffer.wrap(Base64.getDecoder().decode(payload))).toString().strip() : payload;
            return html.startsWith("<") && html.indexOf(0) < 0 && html.indexOf('\uFFFD') < 0 ? html : null;
        } catch (IllegalArgumentException | java.nio.charset.CharacterCodingException invalid) {
            return null;
        }
    }

    record SnapshotPointer(String snapshotId, Map<String, String> projection,
                           Long assistantMessageId, boolean legacyFallbackAllowed,
                           Map<String, Object> diagnostics, List<RagEvidenceMetadata> evidence,
                           List<com.example.lms.dto.ChatStreamEvent.PlanStageSnapshot> planStages,
                           AnswerExecutionTrace executionTrace) {
        SnapshotPointer(String snapshotId, Map<String, String> projection, Long assistantMessageId,
                        boolean legacyFallbackAllowed, Map<String, Object> diagnostics) {
            this(snapshotId, projection, assistantMessageId, legacyFallbackAllowed,
                    diagnostics, null, List.of(), null);
        }
    }

    static Optional<SnapshotPointer> parseSnapshotPointer(String content, Long messageId) {
        if (content == null || !content.startsWith(TRACE_SNAPSHOT_META_PREFIX)) {
            return Optional.empty();
        }
        String pointer = content.substring(TRACE_SNAPSHOT_META_PREFIX.length()).trim();
        int firstDelimiter = pointer.indexOf('|');
        String snapshotId = firstDelimiter < 0 ? pointer : pointer.substring(0, firstDelimiter);
        if (!isSafeTraceSnapshotId(snapshotId)) {
            log.debug("[AWX][trace] trace snapshot pointer skipped reason=invalid_id messageId={}", messageId);
            return Optional.empty();
        }
        Map<String, String> projection = firstDelimiter < 0
                ? Map.of()
                : parseDurableProjection(pointer, firstDelimiter, messageId);
        if (firstDelimiter >= 0 && projection.isEmpty()) return Optional.empty();
        int secondDelimiter = firstDelimiter < 0 ? -1 : pointer.indexOf('|', firstDelimiter + 1);
        String version = secondDelimiter < 0 ? "" : pointer.substring(firstDelimiter + 1, secondDelimiter);
        Long assistantMessageId = null;
        if (projection.containsKey("assistantMessageId")) {
            assistantMessageId = Long.parseLong(projection.get("assistantMessageId"));
        }
        boolean legacyFallbackAllowed = firstDelimiter < 0
                || (DURABLE_ENVELOPE_VERSION_V1.equals(version) && !projection.isEmpty());
        Map<String, Object> diagnostics = new LinkedHashMap<>();
        Map<String, String> summary = new LinkedHashMap<>();
        projection.forEach((key, value) -> {
            if (key.startsWith("diag.")) diagnostics.put(key.substring(5), decodeDiagnostic(key.substring(5), value));
            else if (!Set.of("publicEvidence", "publicPlanStages", "publicExecution").contains(key)) summary.put(key, value);
        });
        return Optional.of(new SnapshotPointer(snapshotId, Map.copyOf(summary), assistantMessageId,
                legacyFallbackAllowed, Map.copyOf(diagnostics), decodePublicEvidence(projection.get("publicEvidence")),
                ChatPlanSignalProjection.decodeStages(projection.get("publicPlanStages")),
                AnswerExecutionTrace.decode(projection.get("publicExecution"))));
    }

    static Map<String, String> projectDiagnostics(Map<String, Object> source) {
        Map<String, String> out = new LinkedHashMap<>();
        if (source == null) return out;
        var mode = ChatStreamSignalBuilder.executionModeSnapshot(source);
        if (mode != null) {
            out.put("diag.executionMode.requested", "s:" + mode.requested());
            if (mode.effective() != null) out.put("diag.executionMode.effective", "s:" + mode.effective());
            if (mode.reason() != null) out.put("diag.executionMode.reason", "s:" + mode.reason());
            if (mode.queryCount() != null) out.put("diag.executionMode.queryCount", "n:" + mode.queryCount());
            if (mode.httpAttempts() != null) out.put("diag.executionMode.httpAttempts", "n:" + mode.httpAttempts());
            if (mode.expanded() != null) out.put("diag.executionMode.expanded", "b:" + mode.expanded());
        }
        source.keySet().stream().filter(java.util.Objects::nonNull)
                .filter(key -> !key.startsWith("executionMode."))
                .sorted(java.util.Comparator.<String, Boolean>comparing(key -> !DETAIL_SUMMARY_PRIORITY.contains(key))
                        .thenComparing(java.util.Comparator.naturalOrder())).forEach(key -> {
            Object safe = SafeRedactor.diagnosticValue(key, source.get(key));
            String encoded = encodeDiagnostic(key, safe);
            if (encoded != null && out.size() < 80) out.put("diag." + key, encoded);
        });
        return out;
    }

    private static String encodeDiagnostic(String key, Object value) {
        if (SafeRedactor.isLoadoutDiagnostic(key, value)) {
            if (value instanceof java.util.List<?> list)
                return "l:" + String.join(",", list.stream().map(String.class::cast).toList());
            if (value instanceof Boolean) return "b:" + value;
            if (value instanceof Number number) return "n:" + number.longValue();
            if (value instanceof String) return "s:" + value;
        }
        if ("observedModel".equals(key) && value instanceof String model
                && model.matches("[A-Za-z0-9][A-Za-z0-9._:/+@-]{0,199}")) return "s:" + model;
        if (DETAIL_FLAGS.contains(key) && value instanceof Boolean) return "b:" + value;
        if (DETAIL_COUNTS.contains(key) && (value instanceof Byte || value instanceof Short
                || value instanceof Integer || value instanceof Long)) {
            long number = ((Number) value).longValue();
            return number >= 0 && number <= 1_000_000 ? "n:" + number : null;
        }
        if (DETAIL_NUMBERS.contains(key) && (value instanceof Float || value instanceof Double)) {
            double number = ((Number) value).doubleValue();
            if (("taa.outcome.risk".equals(key) || "ablation.score.final".equals(key))
                    && (number < 0 || number > 1)) return null;
            return Double.isFinite(number) && Math.abs(number) <= 1_000_000 ? "f:" + number : null;
        }
        if (DETAIL_LABELS.contains(key) && value instanceof String s
                && (SAFE_LABEL.matcher(s).matches() || SAFE_HASH.matcher(s).matches())
                && s.equals(SafeRedactor.traceLabel(s))) return "s:" + s;
        return null;
    }

    private static Object decodeDiagnostic(String key, String encoded) {
        boolean loadoutList = "prompt.loadout.skills".equals(key) || "prompt.loadout.reasons".equals(key);
        if (encoded == null || encoded.length() < (loadoutList ? 2 : 3)
                || encoded.length() > (loadoutList ? 512 : "observedModel".equals(key) ? 202 : 82)) return null;
        try {
            String value = encoded.substring(2);
            Object decoded = switch (encoded.substring(0, 2)) {
                case "b:" -> "true".equals(value) ? Boolean.TRUE : "false".equals(value) ? Boolean.FALSE : null;
                case "n:" -> Long.valueOf(value);
                case "f:" -> Double.valueOf(value);
                case "s:" -> value;
                case "l:" -> loadoutList ? value.isEmpty() ? java.util.List.of()
                        : java.util.List.of(value.split(",", -1)) : null;
                default -> null;
            };
            return decoded != null && encoded.equals(encodeDiagnostic(key, decoded)) ? decoded : null;
        } catch (IllegalArgumentException invalid) {
            return null;
        }
    }

    static boolean isSafeTraceSnapshotId(String snapshotId) {
        if (snapshotId == null || snapshotId.isBlank() || snapshotId.length() > 160) {
            return false;
        }
        for (int i = 0; i < snapshotId.length(); i++) {
            char ch = snapshotId.charAt(i);
            boolean ok = (ch >= 'a' && ch <= 'z')
                    || (ch >= 'A' && ch <= 'Z')
                    || (ch >= '0' && ch <= '9')
                    || ch == '-' || ch == '_' || ch == '.' || ch == ':';
            if (!ok) {
                return false;
            }
        }
        return true;
    }

    private static Map<String, String> parseDurableProjection(String pointer, int firstDelimiter, Long turnId) {
        int secondDelimiter = pointer.indexOf('|', firstDelimiter + 1);
        String version = secondDelimiter < 0 ? "" : pointer.substring(firstDelimiter + 1, secondDelimiter);
        if (secondDelimiter < 0
                || pointer.indexOf('|', secondDelimiter + 1) >= 0
                || !(DURABLE_ENVELOPE_VERSION_V1.equals(version)
                || DURABLE_ENVELOPE_VERSION_V2.equals(version)
                || isDetailVersion(version))) {
            traceSnapshotEnvelopeSkipped(turnId, "invalid_envelope");
            return Map.of();
        }
        String encoded = pointer.substring(secondDelimiter + 1);
        boolean detail = isDetailVersion(version);
        int maxBytes = DURABLE_ENVELOPE_VERSION_V4.equals(version) ? MAX_EXECUTION_ENVELOPE_BYTES
                : detail ? MAX_DETAIL_BYTES : MAX_DURABLE_PROJECTION_BYTES;
        int wireCap = DURABLE_ENVELOPE_VERSION_V4.equals(version) ? maxBytes + base64Size(MAX_WITNESS_BYTES) + 1 : maxBytes;
        if (encoded.isBlank() || encoded.length() > base64Size(wireCap)) {
            traceSnapshotEnvelopeSkipped(turnId, "invalid_size");
            return Map.of();
        }
        try {
            byte[] decoded = Base64.getUrlDecoder().decode(encoded);
            if (decoded.length == 0 || decoded.length > wireCap) {
                traceSnapshotEnvelopeSkipped(turnId, "invalid_size");
                return Map.of();
            }
            String text = new String(decoded, StandardCharsets.UTF_8);
            if (text.indexOf('\r') >= 0 || text.indexOf('\uFFFD') >= 0) {
                traceSnapshotEnvelopeSkipped(turnId, "invalid_encoding");
                return Map.of();
            }
            Map<String, String> projection = new LinkedHashMap<>();
            for (String line : text.split("\\n", -1)) {
                if (line.isEmpty()) {
                    continue;
                }
                if (projection.size() >= (detail ? MAX_DETAIL_FIELDS : MAX_DURABLE_PROJECTION_FIELDS)) {
                    traceSnapshotEnvelopeSkipped(turnId, "too_many_fields");
                    return Map.of();
                }
                int equals = line.indexOf('=');
                if (equals <= 0 || line.indexOf('=', equals + 1) >= 0) {
                    traceSnapshotEnvelopeSkipped(turnId, "invalid_field");
                    return Map.of();
                }
                String key = line.substring(0, equals);
                String value = line.substring(equals + 1);
                if (projection.containsKey(key) || !isValidDurableField(key, value, version)) {
                    traceSnapshotEnvelopeSkipped(turnId, "invalid_field");
                    return Map.of();
                }
                projection.put(key, value);
            }
            int witnessOverhead = DURABLE_ENVELOPE_VERSION_V4.equals(version)
                    ? publicEvidenceWitnessOverhead(projection.get("publicEvidence")) : 0;
            if (decoded.length - witnessOverhead > maxBytes) {
                traceSnapshotEnvelopeSkipped(turnId, "invalid_size");
                return Map.of();
            }
            if (!"durable_fallback".equals(projection.get("storageMode"))
                    || !projection.containsKey("reason")
                    || !projection.containsKey("method")
                    || !projection.containsKey("pathHash")
                    || ((DURABLE_ENVELOPE_VERSION_V2.equals(version) || detail)
                    && !projection.containsKey("assistantMessageId"))) {
                traceSnapshotEnvelopeSkipped(turnId, "missing_required_field");
                return Map.of();
            }
            return Map.copyOf(projection);
        } catch (IllegalArgumentException e) {
            traceSnapshotEnvelopeSkipped(turnId, "invalid_base64");
            return Map.of();
        }
    }

    private static boolean isValidDurableField(String key, String value, String version) {
        if ("publicExecution".equals(key)) {
            // Keep a valid legacy summary/evidence record usable even if the optional receipt is corrupt.
            return DURABLE_ENVELOPE_VERSION_V4.equals(version) && value.length() <= 10_923
                    && value.matches("[A-Za-z0-9_-]+");
        }
        if ("publicEvidence".equals(key)) {
            return isDetailVersion(version) && decodePublicEvidence(value) != null;
        }
        if ("publicPlanStages".equals(key)) {
            return isDetailVersion(version) && !ChatPlanSignalProjection.decodeStages(value).isEmpty();
        }
        if (key.startsWith("diag.")) {
            return isDetailVersion(version) && decodeDiagnostic(key.substring(5), value) != null;
        }
        if ("assistantMessageId".equals(key)) {
            if (!DURABLE_ENVELOPE_VERSION_V2.equals(version) && !isDetailVersion(version)) return false;
            try {
                return Long.parseLong(value) > 0L;
            } catch (NumberFormatException ignored) {
                return false;
            }
        }
        if ("storageMode".equals(key)) {
            return "durable_fallback".equals(value);
        }
        if ("pathHash".equals(key)) {
            return "none".equals(value) || SAFE_HASH.matcher(value).matches();
        }
        if (LABEL_FIELDS.contains(key)) {
            return SAFE_LABEL.matcher(value).matches() || SAFE_HASH.matcher(value).matches();
        }
        if (COUNT_FIELDS.contains(key)) {
            try {
                long parsed = Long.parseLong(value);
                return parsed >= 0L && parsed <= 1_000_000L;
            } catch (NumberFormatException ignored) {
                return false;
            }
        }
        return BOOLEAN_FIELDS.contains(key) && ("true".equals(value) || "false".equals(value));
    }

    private static boolean isDetailVersion(String version) {
        return DURABLE_ENVELOPE_VERSION_V3.equals(version) || DURABLE_ENVELOPE_VERSION_V4.equals(version);
    }

    private static void traceSnapshotEnvelopeSkipped(Long turnId, String reason) {
        log.debug("[AWX][trace] trace snapshot fallback skipped reason={} messageId={}", reason, turnId);
    }

    private static String traceSnapshotCard(String snapshotId, Map<String, String> durableProjection) {
        String safeId = escapeHtmlAttr(snapshotId);
        String hrefId = java.net.URLEncoder.encode(snapshotId, java.nio.charset.StandardCharsets.UTF_8);
        StringBuilder card = new StringBuilder(512);
        card.append("<div class=\"search-trace trace-snapshot-card\" data-trace-snapshot-id=\"")
                .append(safeId)
                .append("\">")
                .append("<strong>Trace snapshot</strong>")
                .append("<a href=\"/api/diagnostics/trace/snapshots/")
                .append(hrefId)
                .append("/html\" target=\"_blank\" rel=\"noopener noreferrer\">Open live trace snapshot</a>");
        if (durableProjection != null && !durableProjection.isEmpty()) {
            card.append("<div class=\"trace-snapshot-fallback\" data-storage-mode=\"durable_fallback\">");
            durableProjection.forEach((key, value) -> card.append("<span data-trace-field=\"")
                    .append(escapeHtmlAttr(key))
                    .append("\">")
                    .append(escapeHtmlAttr(key))
                    .append('=')
                    .append(escapeHtmlAttr(value))
                    .append("</span>"));
            card.append("</div>");
        }
        return card.append("</div>").toString();
    }

    private static String escapeHtmlAttr(String value) {
        if (value == null) {
            return "";
        }
        return value.replace("&", "&amp;")
                .replace("\"", "&quot;")
                .replace("<", "&lt;")
                .replace(">", "&gt;");
    }
}
