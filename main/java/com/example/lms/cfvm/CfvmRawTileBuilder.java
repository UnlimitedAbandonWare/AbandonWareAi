package com.example.lms.cfvm;

import com.example.lms.search.TraceStore;
import com.example.lms.trace.SafeRedactor;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Builds a compact, redacted CFVM raw-tile manifest from the process-local
 * matrix buffer without storing raw trace payloads.
 */
@Component
public class CfvmRawTileBuilder {
    public static final String DISABLED_REASON = "no_raw_matrix_entries";

    public Map<String, Object> build(String patternHex, RawMatrixBuffer buffer) {
        String patternId = SafeRedactor.traceLabelOrFallback(patternHex, "unknown");
        List<RawMatrixBuffer.Entry> entries = buffer == null ? List.of() : buffer.snapshot();
        int bufferSize = entries.size();
        JevSignal jev = jevSignal();
        if (entries.isEmpty()) {
            traceDisabled(patternId, bufferSize);
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("kind", "cfvm_raw_tile");
            out.put("patternId", patternId);
            out.put("enabled", false);
            out.put("disabledReason", DISABLED_REASON);
            out.put("bufferSize", bufferSize);
            jev.applyTo(out);
            out.put("rawPayloadStored", false);
            return out;
        }

        double[] weights = buffer.getWeights();
        List<Map<String, Object>> slots = compactSlots(entries, weights);
        int dominantSlot = dominantSlot(weights, slots.size());
        TraceStore.put("cfvm.rawTile.enabled", true);
        TraceStore.put("cfvm.rawTile.disabledReason", null);
        TraceStore.put("cfvm.rawTile.patternId", patternId);
        TraceStore.put("cfvm.rawTile.bufferSize", bufferSize);
        TraceStore.put("cfvm.rawTile.slotCount", slots.size());
        TraceStore.put("cfvm.rawTile.dominantSlot", dominantSlot);
        TraceStore.put("cfvm.rawTile.condensed", true);
        TraceStore.put("cfvm.rawTile.rawPayloadStored", false);

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("kind", "cfvm_raw_tile");
        out.put("patternId", patternId);
        out.put("enabled", true);
        out.put("bufferSize", bufferSize);
        out.put("slotCount", slots.size());
        out.put("dominantSlot", dominantSlot);
        out.put("slots", slots);
        jev.applyTo(out);
        out.put("rawPayloadStored", false);
        return out;
    }

    private static JevSignal jevSignal() {
        Object reason = TraceStore.get("cfvm.jev.reasonCode");
        Object choiceCount = TraceStore.get("cfvm.jev.choiceCount");
        if (reason == null && choiceCount == null) {
            TraceStore.put("cfvm.rawTile.jevSignalIntegrated", false);
            return JevSignal.ABSENT;
        }
        JevSignal signal = new JevSignal(
                reason == null ? null : SafeRedactor.traceLabelOrFallback(reason, "unknown"),
                choiceCount instanceof Number number ? number.intValue() : null);
        TraceStore.put("cfvm.rawTile.jevSignalIntegrated", true);
        if (signal.reasonCode != null) {
            TraceStore.put("cfvm.rawTile.jevReasonCode", signal.reasonCode);
        }
        if (signal.choiceCount != null) {
            TraceStore.put("cfvm.rawTile.jevChoiceCount", signal.choiceCount);
        }
        return signal;
    }

    private record JevSignal(String reasonCode, Integer choiceCount) {
        static final JevSignal ABSENT = new JevSignal(null, null);

        void applyTo(Map<String, Object> out) {
            out.put("jevSignalIntegrated", reasonCode != null || choiceCount != null);
            if (reasonCode != null) {
                out.put("jevReasonCode", reasonCode);
            }
            if (choiceCount != null) {
                out.put("jevChoiceCount", choiceCount);
            }
        }
    }

    private static void traceDisabled(String patternId, int bufferSize) {
        TraceStore.put("cfvm.rawTile.enabled", false);
        TraceStore.put("cfvm.rawTile.disabledReason", DISABLED_REASON);
        TraceStore.put("cfvm.rawTile.patternId", patternId);
        TraceStore.put("cfvm.rawTile.bufferSize", bufferSize);
        TraceStore.put("cfvm.rawTile.slotCount", 0);
        TraceStore.put("cfvm.rawTile.condensed", false);
        TraceStore.put("cfvm.rawTile.rawPayloadStored", false);
    }

    private static List<Map<String, Object>> compactSlots(List<RawMatrixBuffer.Entry> entries, double[] weights) {
        List<Map<String, Object>> slots = new ArrayList<>(entries.size());
        for (int i = 0; i < entries.size(); i++) {
            RawMatrixBuffer.Entry entry = entries.get(i);
            Map<String, Object> slot = new LinkedHashMap<>();
            slot.put("slot", i);
            slot.put("patternId", Long.toHexString(entry.patternId()));
            slot.put("traceSize", Math.max(0L, entry.traceSize()));
            slot.put("signatureLength", Math.max(0L, entry.signatureLength()));
            slot.put("weight", weightAt(weights, i));
            slots.add(slot);
        }
        return List.copyOf(slots);
    }

    private static int dominantSlot(double[] weights, int slotCount) {
        if (weights == null || weights.length == 0 || slotCount <= 0) {
            return -1;
        }
        int end = Math.min(weights.length, slotCount);
        int best = 0;
        double bestWeight = weightAt(weights, 0);
        for (int i = 1; i < end; i++) {
            double candidate = weightAt(weights, i);
            if (candidate > bestWeight) {
                best = i;
                bestWeight = candidate;
            }
        }
        return best;
    }

    private static double weightAt(double[] weights, int index) {
        if (weights == null || index < 0 || index >= weights.length) {
            return 0.0d;
        }
        double weight = weights[index];
        return Double.isFinite(weight) ? weight : 0.0d;
    }
}
