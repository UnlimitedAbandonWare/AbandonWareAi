package com.example.lms.cfvm;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Production synergy bridge combining {@link SimHash64} locality-sensitive
 * near-duplicate detection with {@link DecisionEvidenceReconstructionValidator}
 * structural relation auditing.
 */
public final class DecisionEvidenceSynergyVerifier {

    private static final int DEFAULT_NEAR_DUP_BITS = 6;

    private DecisionEvidenceSynergyVerifier() {
    }

    public record SynergyAuditResult(
            boolean passed,
            double reconstructionRate,
            int totalEvidenceCount,
            int distinctContentCount,
            int nearDuplicateCount,
            List<String> reasonCodes) {
    }

    public static SynergyAuditResult verifyCitedExcerpts(
            String decisionKey,
            Map<String, String> markerToExcerpt,
            Set<String> citedMarkers,
            int minDistinctContentSources) {
        if (decisionKey == null || decisionKey.isBlank()
                || markerToExcerpt == null || markerToExcerpt.isEmpty()
                || citedMarkers == null || citedMarkers.isEmpty()) {
            return new SynergyAuditResult(false, 0.0, 0, 0, 0, List.of("empty_decision_or_citations"));
        }

        List<Map<String, Object>> evidenceRows = new ArrayList<>();
        for (Map.Entry<String, String> entry : markerToExcerpt.entrySet()) {
            String marker = entry.getKey();
            String excerpt = entry.getValue();
            if (marker == null || marker.isBlank() || excerpt == null || excerpt.isBlank()) continue;
            evidenceRows.add(Map.of(
                    "evidenceId", marker,
                    "simHash64", Long.toUnsignedString(SimHash64.localitySensitive64(excerpt), 16)));
        }

        List<Map<String, Object>> relationRows = new ArrayList<>();
        Set<String> relationIds = new LinkedHashSet<>();
        List<Long> citedHashes = new ArrayList<>();
        int nearDupes = 0;
        int idx = 0;
        for (String marker : citedMarkers) {
            String relId = "rel-" + (idx++) + "-" + marker;
            relationIds.add(relId);
            relationRows.add(Map.of(
                    "relationId", relId,
                    "decisionId", decisionKey,
                    "evidenceId", marker));
            String excerpt = markerToExcerpt.get(marker);
            if (excerpt != null && !excerpt.isBlank()) {
                long fp = SimHash64.localitySensitive64(excerpt);
                boolean dup = citedHashes.stream()
                        .anyMatch(prior -> SimHash64.hammingDistance(prior, fp) <= DEFAULT_NEAR_DUP_BITS);
                if (dup) {
                    nearDupes++;
                } else {
                    citedHashes.add(fp);
                }
            }
        }

        Map<String, Object> decisionRow = new LinkedHashMap<>();
        decisionRow.put("decisionId", decisionKey);
        decisionRow.put("relationIds", List.copyOf(relationIds));
        decisionRow.put("evidenceRequired", true);
        decisionRow.put("lineageRequired", false);

        Map<String, Object> finalResponseRow = Map.of(
                "decisionId", decisionKey,
                "responseId", "resp-" + decisionKey,
                "contentHash", Long.toUnsignedString(SimHash64.hash(decisionKey), 16),
                "evidenceIds", List.copyOf(citedMarkers));

        DecisionEvidenceReconstructionValidator.Summary summary = DecisionEvidenceReconstructionValidator.audit(
                List.of(decisionRow),
                evidenceRows,
                relationRows,
                List.of(),
                List.of(finalResponseRow),
                true);

        List<String> reasons = new ArrayList<>(summary.reasonCodes());
        reasons.remove("reconstructable");
        int distinctCount = citedHashes.size();
        if (distinctCount < Math.max(1, minDistinctContentSources)) {
            reasons.add("insufficient_distinct_simhash_sources");
        }
        boolean passed = reasons.isEmpty()
                && summary.checkedDecisionCount() == 1L
                && summary.reconstructableCount() == 1L
                && Double.compare(summary.reconstructionRate(), 1.0) == 0;
        return new SynergyAuditResult(
                passed,
                summary.reconstructionRate(),
                citedMarkers.size(),
                distinctCount,
                nearDupes,
                List.copyOf(reasons));
    }
}
