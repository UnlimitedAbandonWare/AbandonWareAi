package com.example.lms.trace;

import com.example.lms.debug.buildinfo.AwxBuildTag;
import com.example.lms.search.TraceStore;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.time.Instant;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * Zero-bloat recorder for decisive runtime state, policy, constraint, and artifact transitions.
 *
 * <p>Records only secret-free, typed transition metadata (hashes, reason codes, build version,
 * and rollback anchors). Never accepts raw user prompts, credentials, or arbitrary exception text.
 */
public final class DecisiveChangeRecorder {

    public static final String SCHEMA_VERSION = "awx.decisive-change.v1";
    private static final Logger DECISIVE_LOG = LoggerFactory.getLogger("DECISIVE_CHANGE_JSON");
    private static final ObjectMapper MAPPER = new ObjectMapper();
    private static final int MAX_RECENT_EVENTS = 128;
    private static final Object RING_LOCK = new Object();
    private static final Deque<DecisiveEvent> RECENT_RING = new ArrayDeque<>(MAX_RECENT_EVENTS);

    public enum EventType {
        CONSTRAINT_ENFORCED,
        CONSTRAINT_BYPASSED_SAFELY,
        TOOL_ROUTE_CHANGED,
        ARTIFACT_PUBLISHED,
        ARTIFACT_HYDRATED_FROM_DISK,
        ARTIFACT_TAMPER_REJECTED,
        ARTIFACT_EXPIRED_OR_QUARANTINED,
        OWNERSHIP_GUARD_REJECTED,
        MANIFEST_CONTRACT_DRIFT
    }

    public record DecisiveEvent(
            String schemaVersion,
            String eventId,
            long atEpochMs,
            String atUtc,
            String sourceVersion,
            String eventType,
            String component,
            String subjectRefHash,
            String requestIdHash,
            String fromState,
            String toState,
            String reasonCode,
            String rollbackHint) {}

    private DecisiveChangeRecorder() {}

    public static String activeRequestIdOrEmpty() {
        if (!TraceContext.isAttached()) {
            return "";
        }
        Map<String, String> mdc = TraceContext.snapshotMdc();
        String id = mdc.get("x-request-id");
        if (id == null || id.isBlank()) id = mdc.get("traceId");
        if (id == null || id.isBlank()) id = mdc.get("trace");
        return id == null ? "" : id.trim();
    }

    public static DecisiveEvent record(
            EventType eventType,
            String component,
            String rawSubjectRef,
            String fromState,
            String toState,
            String reasonCode,
            String rollbackHint) {
        long nowMs = System.currentTimeMillis();
        String reqId = activeRequestIdOrEmpty();
        DecisiveEvent event = new DecisiveEvent(
                SCHEMA_VERSION,
                UUID.randomUUID().toString().substring(0, 12),
                nowMs,
                Instant.ofEpochMilli(nowMs).toString(),
                SafeRedactor.safeMessage(AwxBuildTag.tag(), 80),
                eventType == null ? "UNKNOWN" : eventType.name(),
                SafeRedactor.traceLabelOrFallback(component, "unknown"),
                rawSubjectRef == null || rawSubjectRef.isBlank() ? "" : SafeRedactor.hashValue(rawSubjectRef),
                reqId == null || reqId.isBlank() ? "" : SafeRedactor.hashValue(reqId),
                SafeRedactor.traceLabelOrFallback(fromState, "none"),
                SafeRedactor.traceLabelOrFallback(toState, "none"),
                SafeRedactor.traceLabelOrFallback(reasonCode, "unspecified"),
                SafeRedactor.safeMessage(rollbackHint == null ? "" : rollbackHint, 120));

        synchronized (RING_LOCK) {
            while (RECENT_RING.size() >= MAX_RECENT_EVENTS) {
                RECENT_RING.pollFirst();
            }
            RECENT_RING.addLast(event);
        }
        try {
            TraceStore.inc("decisive.change.recordedCount");
            TraceStore.put("decisive.change.lastType", event.eventType());
            TraceStore.put("decisive.change.lastReason", event.reasonCode());
        } catch (Throwable ignored) {
            // Never disrupt caller execution if TraceStore is unavailable.
        }
        try {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("schemaVersion", event.schemaVersion());
            row.put("eventId", event.eventId());
            row.put("atEpochMs", event.atEpochMs());
            row.put("atUtc", event.atUtc());
            row.put("sourceVersion", event.sourceVersion());
            row.put("eventType", event.eventType());
            row.put("component", event.component());
            row.put("subjectRefHash", event.subjectRefHash());
            row.put("requestIdHash", event.requestIdHash());
            row.put("fromState", event.fromState());
            row.put("toState", event.toState());
            row.put("reasonCode", event.reasonCode());
            row.put("rollbackHint", event.rollbackHint());
            DECISIVE_LOG.info(MAPPER.writeValueAsString(row));
        } catch (Throwable ignored) {
            // Sidecars and primary state remain authoritative if NDJSON logging fails.
        }
        return event;
    }

    public static List<DecisiveEvent> recentSnapshot(int limit) {
        int cap = Math.max(0, Math.min(MAX_RECENT_EVENTS, limit));
        if (cap == 0) {
            return List.of();
        }
        synchronized (RING_LOCK) {
            List<DecisiveEvent> copy = new ArrayList<>(RECENT_RING);
            int from = Math.max(0, copy.size() - cap);
            List<DecisiveEvent> slice = new ArrayList<>(copy.subList(from, copy.size()));
            java.util.Collections.reverse(slice);
            return List.copyOf(slice);
        }
    }

    public static void clearForTests() {
        synchronized (RING_LOCK) {
            RECENT_RING.clear();
        }
    }
}
